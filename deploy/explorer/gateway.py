"""Persistent local gateway: start one Jiuding GPU backend on demand."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import shutil
import subprocess
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

TERMINAL = {"failed", "stopped", "succeeded", "completed", "cancelled", "canceled", "terminated"}
HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}


def _proxy_cookies():
    # Pool connections, not users' cookies. Forward only each request's headers.
    from http.cookiejar import CookieJar

    class NoCookies(CookieJar):
        def set_cookie(self, cookie, *args, **kwargs):
            pass

    return NoCookies()


class Deployment:
    def __init__(self):
        self.root = Path(os.environ.get("SAFELENS_CONTROL_ROOT", "/control"))
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_file = self.root / "deployment.json"
        self.config = Path(
            os.environ.get("SAFELENS_JRUN_CONFIG", "/opt/safelens/deploy/explorer/jrun.yaml")
        )
        self.upstream = os.environ.get("SAFELENS_TUNNEL_URL", "http://127.0.0.1:7861")
        self.job_name = os.environ.get(
            "SAFELENS_BACKEND_JOB_NAME", "flagsafe-interpeterbility-backend"
        )
        self.timeout = float(os.environ.get("SAFELENS_STARTUP_TIMEOUT", "1800"))
        self.task: asyncio.Task | None = None
        self.state = self.read_state()
        self.idle_seconds = float(os.environ.get("SAFELENS_IDLE_TIMEOUT", "43200"))
        self.lifecycle_lock = asyncio.Lock()
        self.http_client = None
        self.health_ttl = float(os.environ.get("SAFELENS_HEALTH_TTL", "2"))
        self.health_lock = asyncio.Lock()
        self.health_checked_at = 0.0
        self.health_value = False
        from deploy.explorer.jrun_http_lifecycle import create_http_lifecycle

        self.http_lifecycle = create_http_lifecycle(self)

    def read_state(self):
        if self.state_file.exists():
            return json.loads(self.state_file.read_text())
        return {"phase": "idle", "job_id": None, "message": "GPU backend will start on demand."}

    def update(self, phase, message, **fields):
        self.state.update(phase=phase, message=message, updated_at=time.time(), **fields)
        temp = self.state_file.with_suffix(".tmp")
        temp.write_text(json.dumps(self.state))
        temp.replace(self.state_file)

    async def healthy(self):
        def cached():
            return (
                self.health_checked_at
                and time.monotonic() - self.health_checked_at < self.health_ttl
            )

        if cached():
            return self.health_value
        async with self.health_lock:
            if cached():
                return self.health_value
            try:
                if self.http_client is not None:
                    response = await self.http_client.get(self.upstream + "/api/health", timeout=3)
                else:
                    async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
                        response = await client.get(self.upstream + "/api/health")
                self.health_value = (
                    response.status_code == 200 and response.json().get("status") == "ok"
                )
            except (httpx.HTTPError, ValueError):
                self.health_value = False
            self.health_checked_at = time.monotonic()
            return self.health_value

    def command(self, arguments):
        env = os.environ.copy()
        if self.state.get("backend_instance_id"):
            env["SAFELENS_BACKEND_INSTANCE_ID"] = self.state["backend_instance_id"]
        for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            env.pop(key, None)
        result = subprocess.run(
            arguments,
            cwd=self.root,
            env=env,
            input="y\n" if arguments[:2] == ["jrun", "submit"] else "",
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode:
            # jrun may echo job environment variables. Never publish its raw output.
            raise RuntimeError(
                f"Deployment command failed (exit {result.returncode}); "
                "check jrun credentials, airsctl and queue configuration."
            )
        return result.stdout

    def tracked_job(self):
        tracker = self.root / ".jrun" / "jobs.json"
        if tracker.exists():
            jobs = json.loads(tracker.read_text()).get("jobs", {})
            matches = [
                (key, value) for key, value in jobs.items() if value.get("name") == self.job_name
            ]
            if matches:
                return matches[-1][0]
        return self.state.get("job_id") or os.environ.get("SAFELENS_EXISTING_JOB_ID")

    def job_status(self, job_id):
        code = (
            "import json,sys; from jrun.platform import PlatformClient; "
            "info=PlatformClient().get_job_info(sys.argv[1]); "
            "print(json.dumps({'status': (info or {}).get('status')}))"
        )
        import sys

        payload = self.command([sys.executable, "-c", code, job_id])
        status = json.loads(payload).get("status")
        if not status:
            raise RuntimeError(
                "Cannot verify the existing backend job; refusing duplicate submission."
            )
        return status

    async def start(self):
        if self.http_lifecycle is not None:
            return await self.http_lifecycle.start()
        # One task per gateway plus a persistent file lock to serialize restarts
        # or multiple processes sharing the same control volume.
        with (self.root / "deployment.lock").open("a") as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(1)
            try:
                self.state = self.read_state()
                if await self.healthy():
                    self.update("ready", "GPU backend is ready.")
                    return
                self.update("checking", "Checking the existing GPU backend.")
                if not (self.root / ".jrun").exists():
                    await asyncio.to_thread(self.command, ["jrun", "init"])
                job_id = self.tracked_job()
                if job_id:
                    status = await asyncio.to_thread(self.job_status, job_id)
                    if status.lower() in TERMINAL:
                        job_id = None
                if not job_id:
                    if self.state.get("submission_uncertain"):
                        raise RuntimeError(
                            "An earlier submission was interrupted without a tracked job ID. "
                            "Verify the dedicated experiment before clearing deployment.json."
                        )
                    if shutil.which("airsctl") is None:
                        raise RuntimeError(
                            "Linux airsctl is missing; "
                            "mount the platform CLI directory at /platform-bin."
                        )
                    missing = [
                        key
                        for key in (
                            "FRP_SERVER_ADDR",
                            "FRP_TOKEN",
                            "FRP_SECRET_KEY",
                            "SAFELENS_BACKEND_IMAGE",
                            "SAFELENS_QUEUE",
                            "SAFELENS_ACCELERATOR_MODEL",
                            "SAFELENS_ARTIFACT_ROOT",
                        )
                        if not os.environ.get(key)
                    ]
                    if missing:
                        raise RuntimeError(
                            "Deployment is not configured: set " + ", ".join(missing)
                        )
                    self.update(
                        "submitting",
                        "Submitting the GPU backend job.",
                        submission_uncertain=True,
                        backend_instance_id=uuid.uuid4().hex,
                    )
                    await asyncio.to_thread(
                        self.command,
                        [
                            "jrun",
                            "submit",
                            str(self.config),
                            "--yes",
                            "--overwrite",
                            "--status",
                            "Failed",
                            "--status",
                            "Stopped",
                            "--status",
                            "Succeeded",
                            "--status",
                            "Completed",
                            "--status",
                            "Cancelled",
                            "--status",
                            "Canceled",
                            "--status",
                            "Terminated",
                        ],
                    )
                    job_id = self.tracked_job()
                    if not job_id:
                        raise RuntimeError("Submission returned no tracked backend job ID.")
                    self.update(
                        "starting",
                        "Waiting for the GPU backend and tunnel.",
                        job_id=job_id,
                        managed_job_id=job_id,
                        submission_uncertain=False,
                    )
                deadline = time.monotonic() + self.timeout
                while time.monotonic() < deadline:
                    if await self.healthy():
                        self.update("ready", "GPU backend is ready.", job_id=job_id)
                        return
                    status = await asyncio.to_thread(self.job_status, job_id)
                    if status.lower() in TERMINAL:
                        raise RuntimeError(f"Backend job ended with status {status}.")
                    self.update(
                        "waiting",
                        f"Backend job: {status}; waiting for API and tunnel.",
                        job_id=job_id,
                        platform_status=status,
                    )
                    await asyncio.sleep(5)
                raise RuntimeError(
                    "Backend startup timed out; the existing job will be reused on retry."
                )
            except Exception as exc:
                self.update("error", str(exc))
                raise

    async def ensure(self):
        if self.http_lifecycle is not None:
            return await self.http_lifecycle.ensure()
        if await self.healthy():
            if self.state.get("phase") != "ready":
                self.update("ready", "GPU backend is ready.")
            return
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.start())
        await asyncio.shield(self.task)

    async def runtime_request(self, method, path, **kwargs):
        if self.http_client is not None:
            response = await self.http_client.request(
                method, self.upstream + path, timeout=10, **kwargs
            )
            response.raise_for_status()
            return response.json()
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            response = await client.request(method, self.upstream + path, **kwargs)
            response.raise_for_status()
            return response.json()

    async def finish_stop(self):
        if self.http_lifecycle is not None:
            return await self.http_lifecycle.finish_stop()
        job_id = self.state.get("managed_job_id")
        if not job_id:
            return False
        status = await asyncio.to_thread(self.job_status, job_id)
        if status.lower() not in TERMINAL:
            return False
        self.update(
            "idle",
            "Idle backend stopped; the next operation will start it.",
            managed_job_id=None,
            job_id=None,
            submission_uncertain=False,
        )
        self.task = None
        self.health_checked_at = 0
        return True

    async def reap_idle(self):
        if self.http_lifecycle is not None:
            return await self.http_lifecycle.reap_idle()
        if self.idle_seconds <= 0:
            return
        async with self.lifecycle_lock:
            with (self.root / "deployment.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return
                try:
                    self.state = self.read_state()
                    job_id = self.state.get("managed_job_id")
                    nonce = self.state.get("backend_instance_id")
                    # Never stop a healthy but unowned manually launched job.
                    if not job_id or not nonce or job_id != self.tracked_job():
                        return
                    if self.state.get("phase") == "stopping":
                        await self.finish_stop()
                        return
                    runtime = await self.runtime_request("GET", "/api/runtime")
                    if (
                        runtime.get("instanceId") != nonce
                        or runtime.get("busy", True)
                        or runtime.get("idleSeconds", 0) < self.idle_seconds
                    ):
                        return
                    drained = await self.runtime_request(
                        "POST", "/api/runtime/drain", json={"idleSeconds": self.idle_seconds}
                    )
                    if drained.get("instanceId") != nonce or drained.get("busy", True):
                        return
                    self.update("stopping", "Stopping the idle GPU backend.")
                    await asyncio.to_thread(self.command, ["jrun", "job", "stop", job_id])
                    status = await asyncio.to_thread(self.job_status, job_id)
                    if status.lower() in TERMINAL:
                        self.update(
                            "idle",
                            "Idle backend stopped; the next operation will start it.",
                            managed_job_id=None,
                            job_id=None,
                            submission_uncertain=False,
                        )
                    else:
                        self.update(
                            "stopping",
                            "Stop requested; waiting for the platform to release the job.",
                        )
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)

    async def watch_idle(self):
        while True:
            await asyncio.sleep(min(30, max(1, self.idle_seconds / 4)))
            try:
                await self.reap_idle()
            except (httpx.HTTPError, RuntimeError, OSError, ValueError) as exc:
                # Missing runtime support / unknown platform state fails closed.
                # The drain lease expires if stopping fails or we crash.
                if self.http_lifecycle is not None:
                    old_error = self.state.get("idle_error")
                    self.update(
                        self.state["phase"],
                        self.state["message"],
                        idle_error=str(exc)
                        if isinstance(exc, RuntimeError)
                        else type(exc).__name__,
                    )
                    if old_error != self.state["idle_error"]:
                        import logging

                        logging.getLogger("uvicorn.error").warning(
                            "Idle recycle deferred: %s", self.state["idle_error"]
                        )
                continue


def create_gateway(deployment=None):
    deployment = deployment or Deployment()

    @asynccontextmanager
    async def lifespan(_app):
        deployment.http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(3600, connect=10), trust_env=False, cookies=_proxy_cookies()
        )
        task = asyncio.create_task(deployment.watch_idle()) if deployment.idle_seconds > 0 else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            await deployment.http_client.aclose()
            deployment.http_client = None

    app = FastAPI(title="SafeLens local deployment gateway", lifespan=lifespan)

    @app.post("/api/deployment/start")
    async def start_deployment():
        async with deployment.lifecycle_lock:
            lifecycle = getattr(deployment, "http_lifecycle", None)
            if lifecycle is not None:
                lifecycle.touch()
            if deployment.state.get("phase") == "stopping" or deployment.state.get(
                "http_kill_attempted"
            ):
                return JSONResponse({"backendHealthy": False, "phase": "stopping"}, 202)
            if await deployment.healthy():
                return JSONResponse({"backendHealthy": True}, 200)
            if deployment.task is None or deployment.task.done():
                deployment.update(
                    "starting",
                    "Starting the backend asynchronously; waiting for the GPU job and tunnel.",
                )
                deployment.task = asyncio.create_task(deployment.start())
                # start() records diagnostics; consume its exception even if
                # the browser disappears while the container is booting.
                deployment.task.add_done_callback(
                    lambda task: task.exception() if not task.cancelled() else None
                )
            return JSONResponse({"backendHealthy": False, "phase": "starting"}, 202)

    @app.get("/api/deployment")
    async def deployment_status():
        healthy = await deployment.healthy()
        status = {**deployment.state, "backendHealthy": healthy}
        if deployment.http_lifecycle is not None:
            status.update(
                submitTransport="http",
                backendJobName=deployment.job_name,
                idleTimeoutSeconds=deployment.idle_seconds,
                idleForSeconds=max(
                    0, time.time() - deployment.state.get("http_last_activity", time.time())
                ),
                trackedPendingTasks=len(deployment.state.get("http_tasks", {})),
                managedByGateway=bool(deployment.state.get("http_owned")),
            )
        if not healthy and status.get("phase") == "ready":
            status.update(
                phase="offline",
                message="GPU backend is disconnected; the next operation will check its job.",
            )
        return status

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "DELETE", "HEAD"])
    async def proxy(path: str, request: Request):
        # Serialize request submission with idle shutdown. The backend drain
        # lease independently protects direct clients and async job queues.
        async with deployment.lifecycle_lock:
            return await proxy_unlocked(path, request)

    async def proxy_unlocked(path: str, request: Request):
        if (
            path == "jobs/prompt"
            and request.method == "POST"
            and request.query_params.get("submit_only") == "1"
        ):
            from deploy.explorer.http_submit_test import submit_once

            return await submit_once(deployment)
        if deployment.http_lifecycle is not None and deployment.http_lifecycle.meaningful(
            request.method, path
        ):
            deployment.http_lifecycle.touch()
        if deployment.state.get("phase") == "stopping":
            try:
                stopped = await deployment.finish_stop()
            except (RuntimeError, OSError, ValueError):
                stopped = False
            if not stopped:
                return JSONResponse(
                    {
                        "detail": {
                            "code": "backend_stopping",
                            "message": "GPU job is stopping; retry after release.",
                        }
                    },
                    503,
                )
        healthy = await deployment.healthy()
        if healthy and deployment.state.get("phase") != "ready":
            deployment.update("ready", "GPU backend is ready.")
        if not healthy and request.method == "GET":
            if path == "prompt/options":
                from SafeLens.explorer_api import _default_allowed_models

                return {
                    "models": json.loads(os.environ["SAFELENS_MODELS"])
                    if os.environ.get("SAFELENS_MODELS")
                    else list(_default_allowed_models()),
                    "templates": ["plain", "chat"],
                    "maxNewTokens": 512,
                }
            if path == "datasets":
                from SafeLens.dataset_eval import dataset_catalog

                return dataset_catalog()
            if path == "runs":
                return {
                    "schemaVersion": "1.0",
                    "source": "local-workspace",
                    "rootName": "remote",
                    "runs": [],
                    "diagnostics": [],
                }
            return JSONResponse(
                {"detail": {"code": "backend_offline", "message": deployment.state["message"]}}, 503
            )
        if not healthy or (
            deployment.http_lifecycle is not None
            and request.method == "POST"
            and path.startswith("jobs/")
        ):
            try:
                await deployment.ensure()
            except Exception:
                return JSONResponse(
                    {
                        "detail": {
                            "code": "backend_deployment_failed",
                            "message": deployment.state["message"],
                        }
                    },
                    503,
                )
        owns_client = deployment.http_client is None
        client = deployment.http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(3600, connect=10), trust_env=False
        )
        headers = {
            key: value for key, value in request.headers.items() if key.lower() not in HOP_HEADERS
        }
        upstream_request = client.build_request(
            request.method,
            deployment.upstream + "/api/" + path,
            params=request.query_params,
            headers=headers,
            content=await request.body(),
        )
        track_task = (
            deployment.http_lifecycle is not None
            and request.method == "POST"
            and path.startswith("jobs/")
        )
        if track_task:
            deployment.http_lifecycle.reserve_task()
        try:
            response = await client.send(upstream_request, stream=True)
        except httpx.HTTPError:
            deployment.health_checked_at = 0
            if owns_client:
                await client.aclose()
            # Do not replay a POST: the backend may have accepted it already.
            return JSONResponse(
                {
                    "detail": {
                        "code": "backend_unreachable",
                        "message": "Backend connection failed; inspect job status before retrying.",
                    }
                },
                502,
            )

        if track_task:
            from fastapi.responses import Response

            try:
                content = await response.aread()
                deployment.http_lifecycle.observe_task(response.status_code, content)
                return Response(
                    content,
                    status_code=response.status_code,
                    headers={
                        key: value
                        for key, value in response.headers.items()
                        if key.lower() not in HOP_HEADERS | {"content-encoding"}
                    },
                )
            finally:
                await response.aclose()
                if owns_client:
                    await client.aclose()

        async def body():
            try:
                async for chunk in response.aiter_raw():
                    yield chunk
            finally:
                await response.aclose()
                if owns_client:
                    await client.aclose()

        return StreamingResponse(
            body(),
            status_code=response.status_code,
            headers={
                key: value
                for key, value in response.headers.items()
                if key.lower() not in HOP_HEADERS
            },
        )

    return app
