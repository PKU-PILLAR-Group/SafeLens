"""Temporary frontend -> jrun HTTP service submission probe. No CLI/polling."""

import fcntl
import json
import os
import re
import socket
import struct
import uuid
from pathlib import Path

import httpx
import yaml
from fastapi.responses import JSONResponse


def service_url(root):
    override = root / "jrun-submit-url.txt"
    if override.exists():
        return override.read_text().strip()
    if os.environ.get("SAFELENS_JRUN_SUBMIT_URL"):
        return os.environ["SAFELENS_JRUN_SUBMIT_URL"]
    # Linux Docker bridge: the host publishes jrun-server at 0.0.0.0:8090.
    for line in Path("/proc/net/route").read_text().splitlines()[1:]:
        fields = line.split()
        if fields[1] == "00000000" and int(fields[3], 16) & 2:
            host = socket.inet_ntoa(struct.pack("<I", int(fields[2], 16)))
            return f"http://{host}:8090/submit"
    raise ValueError("Set SAFELENS_JRUN_SUBMIT_URL or /control/jrun-submit-url.txt")


def render_config(path, overrides=None):
    environment = {**os.environ, **(overrides or {})}

    def resolve(value):
        if isinstance(value, dict):
            return {k: resolve(v) for k, v in value.items()}
        if isinstance(value, list):
            return [resolve(v) for v in value]
        if isinstance(value, str):

            def replace(match):
                # Leave escaped remote references for the service's jrun.
                if match.group(0) == "$$":
                    return "$$"
                name = match.group(1)
                if name == "CONFIG_DIR":
                    return str(path.parent)
                if name == "SAFELENS_BACKEND_INSTANCE_ID" and not environment.get(name):
                    return instance_id
                if name not in environment:
                    raise ValueError(f"Frontend environment variable is missing: {name}")
                return environment[name]

            return re.sub(r"\$\$|\$([A-Za-z_]\w*)", replace, value)
        return value

    instance_id = uuid.uuid4().hex
    return yaml.safe_dump(resolve(yaml.safe_load(path.read_text())), sort_keys=False).encode()


def safe_receipt(response):
    try:
        data = response.json()
    except ValueError:
        data = {}
    fields = {
        key: data[key]
        for key in (
            "job_id",
            "jobId",
            "task_id",
            "taskId",
            "id",
            "status",
            "success",
            "exit_code",
            "message",
            "detail",
        )
        if isinstance(data, dict) and key in data and isinstance(data[key], (str, int, bool))
    }
    secrets = [
        v
        for k, v in os.environ.items()
        if v
        and any(
            marker in k.upper() for marker in ("TOKEN", "SECRET", "PASSWORD", "AIRS_AK", "AIRS_SK")
        )
    ]
    for key, value in fields.items():
        if isinstance(value, str):
            for secret in secrets:
                value = value.replace(secret, "[REDACTED]")
            fields[key] = value[:1000]
    exit_failed = (
        isinstance(data, dict) and type(data.get("exit_code")) is int and data["exit_code"] != 0
    )
    rejected = (
        fields.get("success") is False
        or str(fields.get("status", "")).lower() in {"error", "failed"}
        or exit_failed
    )
    return fields, rejected


async def submit_once(deployment):
    root = deployment.root
    receipt_path = root / "http-submit-test-receipt.json"
    with (root / "http-submit-test.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return JSONResponse({"detail": "Submission test already running; do not resubmit"}, 409)
        if receipt_path.exists():
            previous = json.loads(receipt_path.read_text())
            if previous.get("httpAccepted") is True:
                return JSONResponse(
                    {
                        "detail": "An earlier submission was accepted; do not duplicate it",
                        "previous": previous,
                    },
                    409,
                )
        try:
            content = render_config(deployment.config)
            url = service_url(root)
            if not url.startswith(("http://", "https://")):
                raise ValueError("Submission service URL must be HTTP/HTTPS")
        except (ValueError, OSError, yaml.YAMLError) as exc:
            return JSONResponse({"detail": str(exc)}, 422)
        receipt = {
            "mode": "submit-only",
            "phase": "submitting",
            "inferenceStarted": False,
            "platformJobVerified": False,
        }
        receipt_path.write_text(json.dumps(receipt))
        receipt_path.chmod(0o600)
        try:
            async with httpx.AsyncClient(
                timeout=120, trust_env=False, follow_redirects=False
            ) as client:
                response = await client.post(
                    url, files={"file": ("Single.yaml", content, "application/x-yaml")}
                )
            fields, rejected = safe_receipt(response)
            accepted = 200 <= response.status_code < 300 and not rejected
            receipt.update(
                phase="service-replied",
                serviceHttpStatus=response.status_code,
                httpAccepted=accepted,
                serviceResponse=fields,
            )
            receipt_path.write_text(json.dumps(receipt))
            return JSONResponse(receipt, 202 if accepted else 502)
        except httpx.HTTPError:
            receipt.update(
                phase="uncertain", detail="HTTP request failed; inspect jrun-server before retrying"
            )
            receipt_path.write_text(json.dumps(receipt))
            return JSONResponse(receipt, 502)
