"""Migrate the HTTP gateway name/idle policy without losing deployment settings."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import sys
import time
from pathlib import Path

import yaml

JOB_NAME = "flagsafe-interpeterbility-backend"
IDLE_SECONDS = 12 * 60 * 60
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


def configure(root, config, check_job, fallback_name):
    root, config = Path(root), Path(config)
    settings_path, state_path = root / "jrun-http.json", root / "deployment.json"
    settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    if not isinstance(settings, dict) or not isinstance(state, dict):
        raise ValueError("Invalid control JSON; unchanged")
    document = yaml.safe_load(config.read_text())
    if not isinstance(document, dict) or not isinstance(document.get("job"), dict):
        raise ValueError("Invalid jrun YAML; unchanged")
    old_name = state.get("http_job_name") or settings.get("job_name") or fallback_name
    migrating = old_name != JOB_NAME
    if migrating:
        job = check_job(old_name)
        if job is not None and job.status not in TERMINAL:
            raise ValueError(
                f"Old job {old_name} is {job.status}; "
                "stop it on the platform after work completes, then rerun"
            )
        if state.get("http_owned") and (job is None or job.id != state.get("http_job_id")):
            raise ValueError(
                "Cannot verify the old owned job identity; inspect platform status before migration"
            )
        if job is None and (
            state.get("http_submit_pending")
            or state.get("http_submit_uncertain")
            or state.get("http_untracked_submission")
            or state.get("http_kill_attempted")
        ):
            raise ValueError(
                "Old submission/kill is unresolved; inspect platform status before migration"
            )
    # A variable template already resolves to the configured name in the new
    # lifecycle, so read-only mounts do not need rewriting in that case.
    rewrite_yaml = document["job"].get("name") not in {JOB_NAME, "$SAFELENS_BACKEND_JOB_NAME"}
    if rewrite_yaml and (
        not os.access(config, os.W_OK) or os.statvfs(config).f_flag & os.ST_RDONLY
    ):
        raise ValueError(
            f"Read-only YAML: change job.name in its host mount to {JOB_NAME}, then rerun"
        )
    stamp = str(time.time_ns())
    for path in (settings_path, state_path, config):
        if path.exists():
            shutil.copy2(path, root / (path.name + ".before-light-launch-" + stamp))
    if rewrite_yaml:
        document["job"]["name"] = JOB_NAME
        config.write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True))
    settings.update(transport="http", job_name=JOB_NAME, idle_timeout=IDLE_SECONDS)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n")
    if migrating and state_path.exists():
        state_path.write_text(
            json.dumps(
                {
                    "phase": "idle",
                    "job_id": None,
                    "message": "Backend is ready for on-demand submission under the new job name.",
                    "updated_at": time.time(),
                }
            )
        )
    return {"job_name": JOB_NAME, "idle_timeout": IDLE_SECONDS, "migrated": migrating}


def main():
    # This script can be copied to /tmp while imports remain in /opt/safelens.
    sys.path.insert(0, "/opt/safelens")
    import httpx

    from deploy.explorer.http_submit_test import service_url
    from deploy.explorer.jrun_http_lifecycle import parse_status

    root = Path(os.environ.get("SAFELENS_CONTROL_ROOT", "/control"))
    root.mkdir(parents=True, exist_ok=True)
    settings_file = root / "jrun-http.json"
    settings = json.loads(settings_file.read_text()) if settings_file.exists() else {}
    base = (
        settings.get("service_url")
        or os.environ.get("SAFELENS_JRUN_SERVICE_URL")
        or service_url(root)
    )
    base = base.rstrip("/").removesuffix("/submit")

    def check(name):
        response = httpx.get(base + "/status", timeout=20, trust_env=False)
        response.raise_for_status()
        data = response.json()
        if type(data.get("exit_code")) is not int or data["exit_code"] != 0:
            raise ValueError("jrun /status failed; no configuration changed")
        return parse_status(data["stdout"], name)

    with (root / "deployment.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = configure(
            root,
            os.environ.get("SAFELENS_JRUN_CONFIG", "/opt/safelens/deploy/explorer/jrun.yaml"),
            check,
            os.environ.get("SAFELENS_BACKEND_JOB_NAME", "safelens-explorer-api"),
        )
    print(json.dumps(result))
    print("Configuration saved with backups in control root. Restart frontend immediately.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc)) from None
