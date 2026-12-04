import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import deploy.explorer.gateway as gateway
import SafeLens.explorer_api as api
from deploy.explorer.gateway import Deployment


def sample(run_id="prompt-ref"):
    return {
        "runId": run_id,
        "sampleId": "sample",
        "modelName": "test/model",
        "modelSource": "test",
        "prompt": "hello",
        "tokens": [{"index": 0, "tokenId": 1, "text": "hello"}],
        "layers": [0],
        "attentionHeads": [{"id": "real-attention"}],
        "mlpNeurons": [],
        "residualCells": [],
        "logitLens": [],
        "attentionCells": [],
        "mlpCells": [],
        "attributionMethods": [],
        "marker": "full-source",
    }


def test_canonical_reference_loads_one_artifact_without_global_scan(tmp_path, monkeypatch):
    full = sample()
    path = tmp_path / "generated" / "prompt-ref.explorer.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"schema_version": "1.0", "samples": [full]}))
    monkeypatch.setattr(
        api, "_scan_artifacts", lambda *a, **k: pytest.fail("Must not scan every artifact")
    )
    slim = {k: full[k] for k in api._JOB_RUN_IDENTITY_FIELDS}
    slim.update(_workspaceReference=True, _workspaceGenerated=True)
    payload = api.AttributionRunRequest(run=slim, response="hello", targetResponseIndex=0)
    hydrated = api._hydrate_workspace_job_payload(payload, root=tmp_path, max_file_bytes=100000)
    assert hydrated.run["marker"] == "full-source"
    assert hydrated.run["attentionHeads"] == full["attentionHeads"]


def test_missing_reference_is_not_enqueued_as_an_incomplete_run(tmp_path):
    full = sample()
    slim = {k: full[k] for k in api._JOB_RUN_IDENTITY_FIELDS}
    slim["_workspaceReference"] = True
    with pytest.raises(HTTPException) as exc:
        api._hydrate_workspace_job_payload(
            api.AttributionRunRequest(run=slim, response="hello", targetResponseIndex=0),
            root=tmp_path,
            max_file_bytes=100000,
        )
    assert exc.value.status_code == 404
    assert exc.value.detail["code"] == "source_run_unavailable"


def test_changed_reference_is_rejected(tmp_path):
    full = sample()
    path = tmp_path / "source.explorer.json"
    path.write_text(json.dumps({"schema_version": "1.0", "samples": [full]}))
    slim = {k: full[k] for k in api._JOB_RUN_IDENTITY_FIELDS}
    slim.update(_workspaceReference=True, prompt="modified")
    with pytest.raises(HTTPException) as exc:
        api._hydrate_workspace_job_payload(
            api.AttributionRunRequest(run=slim, response="hello", targetResponseIndex=0),
            root=tmp_path,
            max_file_bytes=100000,
        )
    assert exc.value.status_code == 409


def test_local_payload_without_reference_keeps_legacy_fallback(tmp_path):
    payload = api.AttributionRunRequest(run=sample(), response="hello", targetResponseIndex=0)
    assert (
        api._hydrate_workspace_job_payload(payload, root=tmp_path, max_file_bytes=100000) is payload
    )


def test_health_probes_share_client_and_coalesce_concurrent_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("SAFELENS_CONTROL_ROOT", str(tmp_path))
    deployment = Deployment()
    count = 0

    async def handle(request):
        nonlocal count
        count += 1
        await asyncio.sleep(0.01)
        return httpx.Response(200, json={"status": "ok"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            deployment.http_client = client
            assert all(await asyncio.gather(*(deployment.healthy() for _ in range(20))))
            assert count == 1
            deployment.health_checked_at = 0
            assert await deployment.healthy()
            assert count == 2

    asyncio.run(run())


def test_shared_gateway_pool_does_not_share_cookies_between_users(tmp_path, monkeypatch):
    monkeypatch.setenv("SAFELENS_CONTROL_ROOT", str(tmp_path))
    deployment = Deployment()

    async def healthy():
        return True

    deployment.healthy = healthy
    seen = []

    class RawStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"ok"

    def handle(request):
        seen.append(request.headers.get("cookie"))
        return httpx.Response(
            200, headers={"set-cookie": "session=alice; Path=/"}, stream=RawStream()
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        gateway.httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handle), **kw),
    )
    with TestClient(gateway.create_gateway(deployment)) as client:
        assert client.get("/api/example").status_code == 200
        client.cookies.clear()  # Simulate a different browser/user on the next request.
        assert client.get("/api/example").status_code == 200
        assert client.get("/api/example", headers={"Cookie": "own=bob"}).status_code == 200
    assert seen == [None, None, "own=bob"]
