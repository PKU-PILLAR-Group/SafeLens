"""Opt-in HTTP jrun lifecycle: /submit, /status and /kill by exact job name.

No CLI/airsctl dependency. Failed submits may be retried by the next request;
uncertain kills are not replayed. Busy model jobs are checked independently of browser
connections. Service stdout is parsed, never published (it can contain secrets).
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import math
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlsplit

import httpx
import yaml

from deploy.explorer.http_submit_test import render_config, service_url

TERMINAL = {
    "failed",
    "stopped",
    "succeeded",
    "succeed",
    "success",
    "completed",
    "cancelled",
    "canceled",
    "terminated",
}
ACTIVE = {"running", "pending", "starting", "queued", "submitted", "scheduling", "initializing"}
STOPPING = {"stopping", "terminating", "canceling", "cancelling"}
TASK_TERMINAL = {"ready", "error", "cancelled", "canceled"}
OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


@dataclass(frozen=True)
class Job:
    status: str
    id: str | None


def parse_status(stdout, name):
    plain = ANSI.sub("", OSC.sub("", stdout))
    if not re.search(r"\bNAME\s+STATUS\b", plain) and not re.search(
        r"no (?:tracked )?jobs", plain, re.I
    ):
        raise RuntimeError("Unrecognized /status table; refusing to submit or kill")
    matches = []
    for raw in stdout.splitlines():
        line = ANSI.sub("", OSC.sub("", raw)).strip()
        fields = line.split()
        if len(fields) < 2 or fields[0] != name:
            continue
        status = fields[1].lower()
        if status not in ACTIVE | TERMINAL | STOPPING:
            raise RuntimeError("Unknown platform job status; refusing lifecycle changes")
        urls = re.findall(r"\x1b\]8;;(https?://[^\x07\x1b]+)", raw)
        urls += re.findall(r"https?://\S+", line)
        ids = {
            value for url in urls for value in parse_qs(urlsplit(url).query).get("id", []) if value
        }
        if len(ids) > 1:
            raise RuntimeError("Ambiguous job identity in /status")
        matches.append(Job(status, next(iter(ids), None)))
    if len(matches) > 1:
        raise RuntimeError("Multiple jobs have the configured name; refusing name-based kill")
    return matches[0] if matches else None


def create_http_lifecycle(deployment):
    path = deployment.root / "jrun-http.json"
    settings = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError("jrun-http.json must be an object")
    mode = settings.get("transport", os.environ.get("SAFELENS_JRUN_TRANSPORT", "cli"))
    if mode == "cli":
        return None
    if mode != "http":
        raise ValueError("SAFELENS_JRUN_TRANSPORT must be cli or http")
    return HttpLifecycle(deployment, settings)


class HttpLifecycle:
    def __init__(self, deployment, settings):
        self.d = deployment
        # File configuration also supports updating an existing container whose
        # creation-time environment cannot be changed by docker restart.
        job_name = settings.get("job_name", deployment.job_name)
        if not isinstance(job_name, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", job_name
        ):
            raise ValueError("job_name must be a nonempty platform job name")
        deployment.job_name = job_name
        url = (
            settings.get("service_url")
            or os.environ.get("SAFELENS_JRUN_SERVICE_URL")
            or service_url(deployment.root)
        )
        self.base = url.rstrip("/")
        if self.base.endswith("/submit"):
            self.base = self.base[:-7]
        parsed = urlsplit(self.base)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Invalid jrun HTTP service URL")
        raw_seconds = settings.get("idle_timeout", deployment.idle_seconds)
        if isinstance(raw_seconds, bool):
            raise ValueError("idle_timeout must be seconds, not a boolean")
        seconds = float(raw_seconds)
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("idle_timeout must be a finite nonnegative number of seconds")
        deployment.idle_seconds = seconds
        self.adopt = settings.get("adopt_existing", False)
        if not isinstance(self.adopt, bool):
            raise ValueError("adopt_existing must be a boolean")
        self.poll_interval = 5
        if "http_last_activity" not in self.d.state:
            self.d.update(
                self.d.state["phase"],
                self.d.state["message"],
                http_last_activity=time.time(),
                http_tasks={},
            )
        if (
            self.d.state.get("phase") == "error"
            and (
                self.d.state.get("http_submit_uncertain") or self.d.state.get("http_submit_pending")
            )
            and not self.d.state.get("http_kill_attempted")
        ):
            self.d.update(
                "idle",
                "Previous submission failed; a new request may retry.",
                http_submit_uncertain=False,
                http_submit_pending=False,
            )

    @asynccontextmanager
    async def control_lock(self, wait=True):
        with (self.d.root / "deployment.lock").open("a") as lock:
            acquired = False
            try:
                while not acquired:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        acquired = True
                    except BlockingIOError:
                        if not wait:
                            yield False
                            return
                        await asyncio.sleep(0.1)
                self.d.state = self.d.read_state()
                yield True
            finally:
                if acquired:
                    fcntl.flock(lock, fcntl.LOCK_UN)

    def save(self, **fields):
        self.d.update(self.d.state["phase"], self.d.state["message"], **fields)

    def touch(self):
        self.save(http_last_activity=time.time())

    @staticmethod
    def meaningful(method, path):
        if path in {
            "health",
            "deployment",
            "runs",
            "prompt/options",
            "datasets",
        } or path.startswith("runtime"):
            return False
        if method in {"GET", "HEAD"} and path.startswith("jobs/"):
            return False
        return True

    def reserve_task(self):
        self.save(http_untracked_submission=True)

    def observe_task(self, status_code, content):
        if 400 <= status_code < 500 and status_code != 408:
            self.save(http_untracked_submission=False)
            return
        if not 200 <= status_code < 300:
            return
        try:
            data = json.loads(content)
        except (ValueError, TypeError):
            return
        if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"]:
            return
        tasks = dict(self.d.state.get("http_tasks", {}))
        if data.get("status") not in TASK_TERMINAL:
            tasks[data["id"]] = True
        self.save(http_tasks=tasks, http_untracked_submission=False, http_last_activity=time.time())

    async def service(self, method, path, **kwargs):
        owns = self.d.http_client is None
        client = self.d.http_client or httpx.AsyncClient(trust_env=False)
        try:
            response = await client.request(
                method,
                self.base + path,
                timeout=120 if method == "POST" else 15,
                follow_redirects=False,
                **kwargs,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or type(payload.get("exit_code")) is not int:
                raise RuntimeError(f"jrun {path} returned an unknown response format")
            if payload["exit_code"] != 0:
                raise RuntimeError(
                    f"jrun {path} failed (exit {payload['exit_code']}); inspect jrun-server logs"
                )
            return payload
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(
                f"jrun {path} returned HTTP {exc.response.status_code}; inspect jrun-server logs"
            ) from exc
        except httpx.TimeoutException as exc:
            raise RuntimeError(
                f"jrun {path} request timed out; inspect jrun-server status"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise RuntimeError(
                f"jrun {path} request or response parsing failed; inspect jrun-server logs"
            ) from exc
        finally:
            if owns:
                await client.aclose()

    async def status(self):
        result = await self.service("GET", "/status")
        if not isinstance(result.get("stdout"), str):
            raise RuntimeError("jrun /status has no stdout table")
        return parse_status(result["stdout"], self.d.job_name)

    def own(self, job, *, submitted=False):
        old = self.d.state.get("http_job_id")
        if old and job.id != old and not submitted:
            raise RuntimeError(
                "The job behind this name changed; refusing to adopt/stop the replacement"
            )
        if submitted or self.adopt or self.d.state.get("http_owned"):
            if not self.d.state.get("http_owned") and not submitted:
                self.save(backend_instance_id=None)
            self.save(
                http_owned=True,
                http_job_name=self.d.job_name,
                http_job_id=job.id,
                job_id=job.id,
                http_submit_pending=False,
                http_submit_uncertain=False,
            )
        else:
            self.save(job_id=job.id, http_unmanaged_ready=True)

    async def start(self):
        async with self.control_lock():
            try:
                job = await self.status()
                if self.d.state.get("http_owned") and (
                    job is None or job.id != self.d.state.get("http_job_id")
                ):
                    raise RuntimeError(
                        "Owned job is missing or replaced in /status; "
                        "verify the platform before resubmitting"
                    )
                if job and job.status in STOPPING:
                    raise RuntimeError(
                        "Platform job is still stopping; wait for release before retrying"
                    )
                if job and job.status in ACTIVE:
                    self.own(job, submitted=bool(self.d.state.get("http_submit_pending")))
                else:
                    # A new user request may retry any failed submission,
                    # including old persisted pending/uncertain markers. The
                    # status check above still reuses an active matching job.
                    self.save(http_submit_uncertain=False, http_submit_pending=False)
                    # A healthy backend not tracked by this service is reusable,
                    # but not owned and never automatically killed.
                    if (
                        not job or job.id != self.d.state.get("http_last_stopped_id")
                    ) and await self.d.healthy():
                        self.d.update(
                            "ready",
                            "Existing backend reused (not managed by this jrun service).",
                            http_unmanaged_ready=True,
                        )
                        return
                    nonce = uuid.uuid4().hex
                    content = render_config(
                        self.d.config,
                        {
                            "SAFELENS_BACKEND_INSTANCE_ID": nonce,
                            "SAFELENS_BACKEND_JOB_NAME": self.d.job_name,
                        },
                    )
                    document = yaml.safe_load(content)
                    if document.get("job", {}).get("name") != self.d.job_name:
                        raise RuntimeError("YAML job.name must equal configured backend job_name")
                    document["job"].setdefault("envs", {})["SAFELENS_BACKEND_INSTANCE_ID"] = nonce
                    content = yaml.safe_dump(document, sort_keys=False).encode()
                    self.d.update(
                        "submitting",
                        "Submitting through the jrun HTTP service.",
                        backend_instance_id=nonce,
                        http_submit_uncertain=True,
                        http_tasks={},
                        http_untracked_submission=False,
                        http_previous_job_id=job.id if job else None,
                        http_job_id=None,
                        http_owned=False,
                        http_unmanaged_ready=False,
                        http_last_activity=time.time(),
                        submission_uncertain=False,
                    )
                    logging.getLogger("uvicorn.error").info(
                        "HTTP jrun /submit: %s", self.d.job_name
                    )
                    await self.service(
                        "POST",
                        "/submit",
                        files={"file": ("Single.yaml", content, "application/x-yaml")},
                    )
                    self.save(http_submit_pending=True, http_submit_uncertain=False)
                deadline = time.monotonic() + self.d.timeout
                while time.monotonic() < deadline:
                    job = await self.status()
                    if job and job.status in ACTIVE:
                        self.own(job, submitted=bool(self.d.state.get("http_submit_pending")))
                        if await self.d.healthy():
                            self.d.update("ready", "Backend and tunnel ready (HTTP jrun).")
                            return
                    elif (
                        job
                        and job.status in TERMINAL
                        and job.id != self.d.state.get("http_previous_job_id")
                    ):
                        raise RuntimeError(f"Backend job ended with status {job.status}")
                    self.d.update("waiting", "Waiting for the HTTP-submitted job and FRP API.")
                    await asyncio.sleep(self.poll_interval)
                raise RuntimeError(
                    "Backend startup timed out; a new request may retry after checking status"
                )
            except Exception as exc:
                # Retry is explicit (the next request), never a background loop.
                # A timeout can have created a job before its tracker is visible;
                # the caller opts into that risk instead of a persistent lockout.
                self.d.update(
                    "error", str(exc), http_submit_uncertain=False, http_submit_pending=False
                )
                raise

    async def ensure(self):
        if self.d.state.get("phase") == "stopping":
            if not await self.finish_stop():
                raise RuntimeError("Backend is stopping; wait for platform release")
        if await self.d.healthy() and (
            self.d.state.get("http_job_id") or self.d.state.get("http_unmanaged_ready")
        ):
            if self.d.state.get("phase") != "ready":
                self.d.update("ready", "Backend ready (HTTP jrun).")
            return
        if self.d.task is None or self.d.task.done():
            self.d.task = asyncio.create_task(self.start())
        await asyncio.shield(self.d.task)

    async def finish_stop(self):
        job = await self.status()
        expected = self.d.state.get("http_job_id")
        if job is None or job.id != expected:
            raise RuntimeError(
                "Cannot confirm the stopped job identity; refusing another submit/kill"
            )
        if job.status not in TERMINAL:
            if (
                self.d.state.get("http_kill_attempted")
                and time.time() - self.d.state.get("http_kill_requested_at", time.time()) > 180
            ):
                raise RuntimeError(
                    "Kill was requested but platform release is not confirmed; "
                    "inspect jrun-server (no automatic replay)"
                )
            return False
        self.d.update(
            "idle",
            "Idle backend released; the next operation will submit a new job.",
            job_id=None,
            managed_job_id=None,
            http_owned=False,
            http_job_id=None,
            http_submit_pending=False,
            http_submit_uncertain=False,
            http_kill_attempted=False,
            http_untracked_submission=False,
            http_tasks={},
            http_last_stopped_id=job.id,
            idle_error=None,
        )
        logging.getLogger("uvicorn.error").info(
            "HTTP jrun release confirmed: %s (%s)", self.d.job_name, job.id
        )
        self.d.task = None
        self.d.health_checked_at = 0
        return True

    async def backend_idle(self):
        try:
            state = await self.d.runtime_request("GET", "/api/runtime")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            state = None
        if state is not None:
            if not isinstance(state, dict) or type(state.get("busy")) is not bool:
                raise RuntimeError("Invalid backend busy state; refusing to kill")
            nonce = self.d.state.get("backend_instance_id")
            if nonce and state.get("instanceId") != nonce:
                raise RuntimeError("Backend instance differs from the owned job; refusing to kill")
            if state["busy"]:
                self.touch()
                return False, False
            if not nonce:
                self.save(backend_instance_id=state.get("instanceId"))
            if self.d.state.get("http_tasks") or self.d.state.get("http_untracked_submission"):
                self.save(
                    http_tasks={}, http_untracked_submission=False, http_last_activity=time.time()
                )
                return False, False
            idle = state.get("idleSeconds")
            if (
                type(idle) not in {float, int}
                or not math.isfinite(idle)
                or idle < self.d.idle_seconds
            ):
                return False, False
            return True, True
        # Legacy API: check every tracked async job, not just open HTTP requests.
        if self.d.state.get("http_untracked_submission"):
            raise RuntimeError(
                "An inference submission has no confirmed task ID; idle kill is disabled"
            )
        tasks = dict(self.d.state.get("http_tasks", {}))
        completed = False
        for task_id in list(tasks):
            result = await self.d.runtime_request("GET", "/api/jobs/" + quote(task_id, safe=""))
            if result.get("id") != task_id or result.get("status") not in TASK_TERMINAL | {
                "idle",
                "loading",
            }:
                raise RuntimeError("Unknown async task state; refusing to kill")
            if result["status"] in TASK_TERMINAL:
                tasks.pop(task_id)
                completed = True
            else:
                self.save(http_tasks=tasks, http_last_activity=time.time())
                return False, False
        self.save(http_tasks=tasks)
        if completed:
            # Conservatively start the idle clock when completion is observed.
            self.touch()
            return False, False
        return time.time() - self.d.state["http_last_activity"] >= max(
            30, self.d.idle_seconds
        ), False

    async def reap_idle(self):
        if self.d.idle_seconds <= 0:
            return
        async with self.d.lifecycle_lock:
            async with self.control_lock(wait=False) as acquired:
                if not acquired:
                    return
                if self.d.state.get("http_kill_attempted"):
                    await self.finish_stop()
                    return
                if self.d.state.get("http_submit_pending") or self.d.state.get(
                    "http_submit_uncertain"
                ):
                    job = await self.status()
                    if job and job.status in ACTIVE and await self.d.healthy():
                        self.own(job, submitted=bool(self.d.state.get("http_submit_pending")))
                        self.d.update(
                            "ready", "Backend ready after HTTP submission reconciliation."
                        )
                        self.touch()
                    return
                if not self.d.state.get("http_owned"):
                    if not self.adopt:
                        return
                    job = await self.status()
                    if not job or job.status not in ACTIVE or not job.id:
                        return
                    self.own(job)
                    self.touch()  # Adoption starts a new idle interval.
                    return
                if self.d.state.get("http_job_name") != self.d.job_name:
                    raise RuntimeError(
                        "Configured job name changed; refusing to kill a differently owned job"
                    )
                job = await self.status()
                if not job or not job.id or job.id != self.d.state.get("http_job_id"):
                    raise RuntimeError("Job identity changed or missing; refusing name-based kill")
                if job.status in TERMINAL:
                    await self.finish_stop()
                    return
                if self.d.state.get("http_tasks") or self.d.state.get("http_untracked_submission"):
                    idle, _ = await self.backend_idle()
                    if not idle:
                        return
                if (
                    time.time() - self.d.state.get("http_last_activity", time.time())
                    < self.d.idle_seconds
                ):
                    return
                idle, drain = await self.backend_idle()
                if not idle:
                    return
                if drain:
                    state = await self.d.runtime_request(
                        "POST", "/api/runtime/drain", json={"idleSeconds": self.d.idle_seconds}
                    )
                    if state.get("busy", True) or state.get("instanceId") != self.d.state.get(
                        "backend_instance_id"
                    ):
                        return
                # Re-read immediately before using a name: never kill a known replacement.
                latest = await self.status()
                if latest != job:
                    raise RuntimeError("Job changed during idle check; refusing to kill")
                self.d.update(
                    "stopping",
                    "Releasing the idle job through jrun /kill.",
                    http_kill_attempted=True,
                    http_kill_requested_at=time.time(),
                    idle_error=None,
                )
                logging.getLogger("uvicorn.error").info(
                    "HTTP jrun /kill: %s (%s)", self.d.job_name, job.id
                )
                await self.service("POST", "/kill", json={"name_or_id": self.d.job_name})
                await self.finish_stop()
