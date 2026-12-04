import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from deploy.explorer import http_submit_test as probe
from deploy.explorer.gateway import Deployment, create_gateway


def test_frontend_http_submission_renders_env_and_never_uses_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("SAFELENS_CONTROL_ROOT", str(tmp_path))
    monkeypatch.setenv("SAFELENS_JRUN_SUBMIT_URL", "http://jrun-server:8000/submit")
    monkeypatch.setenv("TEST_MODEL", "org/model")
    monkeypatch.setenv("FRP_TOKEN", "very-private-value")
    config = tmp_path / "jrun.yaml"
    config.write_text("job:\n  image: $TEST_MODEL\n  envs:\n    FRP_TOKEN: $FRP_TOKEN\n")
    deployment = Deployment()
    deployment.config = config
    deployment.command = lambda args: pytest.fail("HTTP test must not execute CLI")

    async def healthy():
        pytest.fail("Submit-only test must not wait for FRP")

    deployment.healthy = healthy
    requests = []

    def handle(request):
        requests.append(request)
        assert request.url == "http://jrun-server:8000/submit"
        assert b'name="file"; filename="Single.yaml"' in request.content
        assert b"application/x-yaml" in request.content
        assert b"image: org/model" in request.content
        assert b"$TEST_MODEL" not in request.content
        return httpx.Response(
            200,
            json={
                "job_id": "job-test",
                "message": "very-private-value",
                "configuration": "must not echo",
            },
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        probe.httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handle), **kw),
    )
    with TestClient(create_gateway(deployment)) as client:
        response = client.post("/api/jobs/prompt?submit_only=1", json={"prompt": "hello"})
        assert response.status_code == 202
        data = response.json()
        assert data["httpAccepted"]
        assert data["inferenceStarted"] is False
        assert data["platformJobVerified"] is False
        assert data["serviceResponse"]["job_id"] == "job-test"
        assert "very-private-value" not in response.text
        assert "configuration" not in data["serviceResponse"]
        assert client.post("/api/jobs/prompt?submit_only=1", json={}).status_code == 409
    assert len(requests) == 1


def test_missing_env_does_not_submit_or_mark_attempt(monkeypatch, tmp_path):
    monkeypatch.setenv("SAFELENS_CONTROL_ROOT", str(tmp_path))
    monkeypatch.delenv("MISSING_TEST_VALUE", raising=False)
    deployment = Deployment()
    deployment.config = tmp_path / "jrun.yaml"
    deployment.config.write_text("job:\n  image: $MISSING_TEST_VALUE\n")
    with TestClient(create_gateway(deployment)) as client:
        response = client.post("/api/jobs/prompt?submit_only=1", json={})
        assert response.status_code == 422
        assert "MISSING_TEST_VALUE" in response.text
    assert not (tmp_path / "http-submit-test-receipt.json").exists()


@pytest.mark.parametrize("failure", ["timeout", "rejected"])
def test_uncertain_or_failed_submission_can_be_retried(monkeypatch, tmp_path, failure):
    monkeypatch.setenv("SAFELENS_CONTROL_ROOT", str(tmp_path))
    monkeypatch.setenv("SAFELENS_JRUN_SUBMIT_URL", "http://jrun-server:8000/submit")
    deployment = Deployment()
    deployment.config = tmp_path / "jrun.yaml"
    deployment.config.write_text("job:\n  image: test\n")
    attempts = []

    def handle(request):
        attempts.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("test")
        return httpx.Response(200, json={"success": False})

    original = httpx.AsyncClient
    monkeypatch.setattr(
        probe.httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handle), **kw),
    )
    with TestClient(create_gateway(deployment)) as client:
        assert client.post("/api/jobs/prompt?submit_only=1", json={}).status_code == 502
        assert client.post("/api/jobs/prompt?submit_only=1", json={}).status_code == 502
    assert len(attempts) == 2


def test_render_keeps_remote_references_and_quotes(monkeypatch, tmp_path):
    monkeypatch.setenv("TEST_JSON", '{"org/model":"/models/a"}')
    config = tmp_path / "jrun.yaml"
    config.write_text('job:\n  envs:\n    MODELS: $TEST_JSON\n  commands: ["echo $$REMOTE"]\n')
    result = yaml.safe_load(probe.render_config(config))
    assert result["job"]["envs"]["MODELS"] == '{"org/model":"/models/a"}'
    assert result["job"]["commands"] == ["echo $$REMOTE"]
