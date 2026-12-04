import asyncio
import itertools
from types import SimpleNamespace

from fastapi.testclient import TestClient

import SafeLens.explorer_api as api
from deploy.explorer.gateway import Deployment, create_gateway


def test_warmup_returns_202_and_coalesces_without_submitting_inference(tmp_path, monkeypatch):
    monkeypatch.setenv("SAFELENS_CONTROL_ROOT", str(tmp_path))
    d = Deployment()
    started = []

    async def unhealthy():
        return False

    gate = asyncio.Event()

    async def start():
        started.append(True)
        await gate.wait()

    d.healthy, d.start = unhealthy, start
    with TestClient(create_gateway(d)) as client:
        assert client.post("/api/deployment/start").status_code == 202
        task = d.task
        assert client.post("/api/deployment/start").status_code == 202
        assert d.task is task
        assert client.get("/api/deployment").json()["phase"] == "starting"
        client.portal.call(gate.set)
    assert len(started) == 1


def test_sse_sends_comments_when_progress_is_unchanged(tmp_path, monkeypatch):
    application = api.create_app(tmp_path)
    snapshot = api.JobSnapshot(
        id="one",
        kind="prompt-run",
        status="loading",
        stage="forward",
        progress=30,
        detail="busy",
        createdAt="now",
        updatedAt="now",
        request={},
        result=None,
        error=None,
    )
    monkeypatch.setattr(
        api, "_manager_for_job", lambda *args: SimpleNamespace(get=lambda _id: snapshot)
    )
    clock = itertools.count(0, 11)
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    endpoint = next(
        route.endpoint
        for route in application.routes
        if getattr(route, "path", "") == "/api/jobs/{job_id}/events"
    )

    async def connected():
        return False

    async def run():
        response = await endpoint("one", SimpleNamespace(is_disconnected=connected))
        first = await anext(response.body_iterator)
        second = await asyncio.wait_for(anext(response.body_iterator), 2)
        assert first.startswith("event: job")
        assert second == ": keep-alive\n\n"
        await response.body_iterator.aclose()

    asyncio.run(run())
