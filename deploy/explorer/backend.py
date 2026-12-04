"""API-only ASGI factory for the separated Explorer deployment."""

import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path

from fastapi.responses import JSONResponse

import SafeLens.explorer_api as api
from deploy.explorer.resident_runtime import ResidentProcess, ResidentRuntime, SubprocessAdapter


def dataset_runner(root, runtime, allowed_models):
    def run(payload, cancel_event, progress):
        directory = root / ".jobs"
        directory.mkdir(parents=True, exist_ok=True)
        prefix = uuid.uuid4().hex
        input_path, output_path = (
            directory / (prefix + ".dataset.json"),
            directory / (prefix + ".result.json"),
        )
        input_path.write_text(
            json.dumps(
                {"request": payload.model_dump(mode="json"), "allowedModels": allowed_models}
            )
        )
        try:
            command = [
                sys.executable,
                str(Path(__file__).with_name("resident_dataset.py")),
                str(input_path),
                str(output_path),
            ]
            process = ResidentProcess(runtime, command, Path.cwd())
            progress(10, "dataset", "Queued on the shared resident GPU worker.")
            out, err = api._communicate_cancellable(process, cancel_event)
            if process.returncode:
                raise RuntimeError((err or out or "Dataset worker failed")[-2000:])
            return json.loads(output_path.read_text())
        finally:
            input_path.unlink(missing_ok=True)
            output_path.unlink(missing_ok=True)

    return run


class RuntimeActivity:
    def __init__(self, runtime, managers):
        self.runtime, self.managers = runtime, managers
        self.lock = threading.RLock()
        self.last_activity = time.time()
        self.requests = 0
        self.was_busy = False
        self.drain_until = 0

    def snapshot(self):
        with self.lock:
            jobs = 0
            for manager in self.managers:
                with manager._lock:
                    jobs += sum(
                        job.snapshot.status in {"idle", "loading"}
                        or job_id == manager._active_job_id
                        for job_id, job in manager._jobs.items()
                    )
            worker = self.runtime.snapshot()
            busy = bool(jobs or self.requests or worker["pendingWorkers"])
            if busy or self.was_busy:
                # Count idle time from task completion, not submission.
                self.last_activity = time.time()
            self.was_busy = busy
            return {
                **worker,
                "busy": busy,
                "activeOrQueuedJobs": jobs,
                "idleSeconds": max(0, time.time() - self.last_activity),
                "draining": time.time() < self.drain_until,
                "instanceId": os.environ.get("SAFELENS_BACKEND_INSTANCE_ID"),
            }


def _meaningful_request(method, path):
    if path.startswith("/api/runtime") or path in {
        "/api/health",
        "/api/deployment",
        "/api/prompt/options",
        "/api/runs",
        "/api/datasets",
    }:
        return False
    if method in {"GET", "HEAD"} and path.startswith("/api/jobs/"):
        return False
    return path.startswith("/api/")


def app():
    root = Path(os.environ.get("SAFELENS_EXPLORER_ARTIFACT_ROOT", "/data"))
    root.mkdir(parents=True, exist_ok=True)
    runtime = ResidentRuntime()
    original_subprocess = api.subprocess
    adapter = SubprocessAdapter(runtime)
    api.subprocess = adapter
    managers = []
    manager_class = api.ExplorerJobManager

    def recording_manager(*args, **kwargs):
        manager = manager_class(*args, **kwargs)
        managers.append(manager)
        return manager

    # Keep the installed SafeLens wheel unchanged. Record this app's existing
    # queues so even cancelled-but-still-running jobs prevent idle shutdown.
    api.ExplorerJobManager = recording_manager
    try:
        configured = os.environ.get("SAFELENS_MODELS")
        models = json.loads(configured) if configured else None
        if models is not None and (
            not isinstance(models, list)
            or not models
            or any(not isinstance(x, str) for x in models)
        ):
            raise ValueError("SAFELENS_MODELS must be a nonempty JSON array of model names")
        application = api.create_app(
            root,
            serve_web=False,
            allowed_models=tuple(models) if models else None,
            dataset_test_runner=dataset_runner(
                root, runtime, models or list(api._default_allowed_models())
            ),
        )
    except BaseException:
        runtime.close()
        api.subprocess = original_subprocess
        raise
    finally:
        api.ExplorerJobManager = manager_class
    activity = RuntimeActivity(runtime, managers)
    application.state.resident_runtime = runtime
    application.state.runtime_activity = activity

    @application.middleware("http")
    async def track_activity(request, call_next):
        meaningful = _meaningful_request(request.method, request.url.path)
        with activity.lock:
            if (
                time.time() < activity.drain_until
                and request.method in {"POST", "PUT", "PATCH"}
                and not request.url.path.startswith("/api/runtime")
            ):
                return JSONResponse({"detail": "Backend is draining; retry after restart"}, 503)
            if meaningful:
                activity.requests += 1
                activity.last_activity = time.time()
        try:
            return await call_next(request)
        finally:
            if meaningful:
                with activity.lock:
                    activity.requests -= 1
                    activity.last_activity = time.time()

    @application.get("/api/runtime")
    def runtime_status():
        return activity.snapshot()

    @application.post("/api/runtime/drain")
    def drain(payload: dict):
        seconds = payload.get("idleSeconds", 900)
        if not isinstance(seconds, (int, float)) or seconds < 1:
            return JSONResponse({"detail": "idleSeconds must be positive"}, 422)
        with activity.lock:
            state = activity.snapshot()
            if state["busy"] or state["idleSeconds"] < seconds:
                return JSONResponse({"detail": "Backend is busy or not idle long enough"}, 409)
            # Expiring lease recovers even if a frontend crashes before stopping.
            activity.drain_until = time.time() + 180
            return activity.snapshot()

    @application.post("/api/runtime/resume")
    def resume():
        with activity.lock:
            activity.drain_until = 0
            return activity.snapshot()

    @application.on_event("shutdown")
    def stop_worker():
        runtime.close()
        if api.subprocess is adapter:
            api.subprocess = original_subprocess

    return application
