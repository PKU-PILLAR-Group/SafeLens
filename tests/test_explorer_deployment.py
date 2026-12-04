"""Deployment reuse, duplicate prevention, and gateway streaming contracts."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

SPEC = importlib.util.spec_from_file_location(
    "deployment_gateway", Path(__file__).parents[1] / "deploy/explorer/gateway.py"
)
gateway = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gateway)


def make_deployment(monkeypatch, tmp_path):
    monkeypatch.setenv("SAFELENS_CONTROL_ROOT", str(tmp_path))
    for key in (
        "FRP_SERVER_ADDR",
        "FRP_TOKEN",
        "FRP_SECRET_KEY",
        "SAFELENS_BACKEND_IMAGE",
        "SAFELENS_QUEUE",
        "SAFELENS_ACCELERATOR_MODEL",
        "SAFELENS_ARTIFACT_ROOT",
    ):
        monkeypatch.setenv(key, "test-config")
    deployment = gateway.Deployment()
    (tmp_path / ".jrun").mkdir()
    return deployment


def test_concurrent_requests_submit_exactly_one_backend(monkeypatch, tmp_path):
    deployment = make_deployment(monkeypatch, tmp_path)
    monkeypatch.setattr(gateway.shutil, "which", lambda binary: "/platform-bin/airsctl")
    ready = False
    submitted = []

    async def healthy():
        return ready

    def command(args):
        nonlocal ready
        submitted.append(args)
        (tmp_path / ".jrun/jobs.json").write_text(
            json.dumps({"jobs": {"job-one": {"name": deployment.job_name}}})
        )
        ready = True
        return ""

    deployment.healthy = healthy
    deployment.command = command

    async def run():
        await asyncio.gather(*(deployment.ensure() for _ in range(8)))

    asyncio.run(run())
    assert len(submitted) == 1
    assert deployment.state["phase"] == "ready"
    assert deployment.state["job_id"] == "job-one"
    assert deployment.read_state()["submission_uncertain"] is False


def test_restart_reuses_existing_running_job(monkeypatch, tmp_path):
    deployment = make_deployment(monkeypatch, tmp_path)
    (tmp_path / ".jrun/jobs.json").write_text(
        json.dumps({"jobs": {"existing": {"name": deployment.job_name}}})
    )
    calls = 0

    async def healthy():
        nonlocal calls
        calls += 1
        return calls >= 3

    deployment.healthy = healthy
    deployment.job_status = lambda job: "Running"
    deployment.command = lambda args: pytest.fail("Must not submit an existing running job")
    asyncio.run(deployment.ensure())
    assert deployment.state["job_id"] == "existing"


def test_ambiguous_submission_does_not_submit_again(monkeypatch, tmp_path):
    deployment = make_deployment(monkeypatch, tmp_path)
    deployment.update("submitting", "interrupted", submission_uncertain=True)

    async def unhealthy():
        return False

    deployment.healthy = unhealthy
    deployment.command = lambda args: pytest.fail("Ambiguous submit must not be repeated")
    with pytest.raises(RuntimeError, match="interrupted"):
        asyncio.run(deployment.ensure())


def test_opening_page_does_not_deploy_gpu(monkeypatch, tmp_path):
    deployment = make_deployment(monkeypatch, tmp_path)

    async def unhealthy():
        return False

    deployment.healthy = unhealthy
    deployment.command = lambda args: pytest.fail("Read-only bootstrap must not deploy")
    with TestClient(gateway.create_gateway(deployment)) as client:
        assert client.get("/api/deployment").json()["backendHealthy"] is False
        assert client.get("/api/prompt/options").json()["models"]
        assert client.get("/api/runs").json()["runs"] == []
        assert client.get("/api/datasets").status_code == 200


def test_gateway_preserves_request_and_sse(monkeypatch, tmp_path):
    deployment = make_deployment(monkeypatch, tmp_path)

    async def healthy():
        return True

    deployment.healthy = healthy
    seen = []

    class RawStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"data: ready\n\n"

    def handle(request):
        seen.append(request)
        return httpx.Response(
            202, headers={"content-type": "text/event-stream"}, stream=RawStream()
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        gateway.httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handle), **kw),
    )
    with TestClient(gateway.create_gateway(deployment)) as client:
        response = client.post("/api/jobs/prompt?x=1", json={"model": "test"})
        assert response.status_code == 202
        assert response.text == "data: ready\n\n"
        assert response.headers["content-type"].startswith("text/event-stream")
    assert seen[0].url.query == b"x=1"
    assert json.loads(seen[0].content) == {"model": "test"}
