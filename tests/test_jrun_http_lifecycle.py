import json
import time

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

import deploy.explorer.gateway as gateway
from deploy.explorer.jrun_http_lifecycle import parse_status


class JsonStream(httpx.AsyncByteStream):
    def __init__(self, value):
        self.value = json.dumps(value).encode()

    async def __aiter__(self):
        yield self.value


class Service:
    def __init__(self, name="custom-backend"):
        self.name, self.id, self.phase = name, None, "Stopped"
        self.submits, self.kills, self.tasks = [], [], {}
        self.kill_error = None
        self.submit_error = None
        self.runtime = None
        self.nonce = None

    def table(self):
        text = "NAME                    STATUS    SUBMITTED       LINK\n----------------\n"
        if self.id:
            text += (
                f"{self.name}   {self.phase}   2026-11-11T00:00:00  "
                f"\x1b]8;;https://platform.test/job?id={self.id}&clusterName=test\x1b\\url\x1b]8;;\x1b\\\n"
            )
        return text

    def handle(self, request):
        if request.url.host == "jrun.test":
            if request.url.path == "/status":
                return httpx.Response(
                    200, json={"exit_code": 0, "stdout": self.table(), "stderr": ""}
                )
            if request.url.path == "/submit":
                content = request.content.decode().split("\r\n\r\n", 1)[1].rsplit("\r\n--", 1)[0]
                data = yaml.safe_load(content)
                self.submits.append(data)
                self.nonce = data["job"]["envs"]["SAFELENS_BACKEND_INSTANCE_ID"]
                self.id, self.phase = f"platform-{len(self.submits)}", "Running"
                if self.submit_error in {"timeout", "http502", "exit"}:
                    self.id, self.phase = None, "Stopped"
                    if self.submit_error == "timeout":
                        raise httpx.ReadTimeout("uncertain submit")
                    if self.submit_error == "http502":
                        return httpx.Response(502, json={"detail": "Aborted"})
                    return httpx.Response(
                        200, json={"exit_code": 1, "stdout": "", "stderr": "Aborted"}
                    )
                if self.submit_error == "timeout-created":
                    raise httpx.ReadTimeout("submitted but response lost")
                if self.submit_error == "start-failed":
                    self.phase = "Failed"
                return httpx.Response(
                    200, json={"exit_code": 0, "stdout": "sensitive rendered config", "stderr": ""}
                )
            if request.url.path == "/kill":
                self.kills.append(json.loads(request.content))
                if self.kill_error == "timeout":
                    raise httpx.ReadTimeout("uncertain kill")
                if self.kill_error == "exit":
                    return httpx.Response(
                        200, json={"exit_code": 1, "stdout": "", "stderr": "secret"}
                    )
                if self.kill_error != "delayed":
                    self.phase = "Stopped"
                return httpx.Response(
                    200, json={"exit_code": 0, "stdout": f"Stopped {self.name}\n", "stderr": ""}
                )
        if request.url.path == "/api/health":
            return httpx.Response(
                200 if self.phase == "Running" else 503,
                headers={"content-type": "application/json"},
                stream=JsonStream({"status": "ok" if self.phase == "Running" else "offline"}),
            )
        if request.url.path == "/api/runtime":
            if self.runtime is None:
                return httpx.Response(404, json={"detail": "Not Found"})
            return httpx.Response(200, json={**self.runtime, "instanceId": self.nonce})
        if request.url.path == "/api/runtime/drain":
            return httpx.Response(200, json={"busy": False, "instanceId": self.nonce})
        if request.url.path == "/api/jobs/prompt":
            task_id = f"inference-{len(self.tasks) + 1}"
            self.tasks[task_id] = "loading"
            return httpx.Response(202, json={"id": task_id, "status": "idle"})
        if request.url.path.startswith("/api/jobs/"):
            task_id = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"id": task_id, "status": self.tasks[task_id]})
        if request.url.path in {"/api/prompt/options", "/api/runs"}:
            return httpx.Response(200, stream=JsonStream({}))
        raise AssertionError(str(request.url))


@pytest.fixture
def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("SAFELENS_CONTROL_ROOT", str(tmp_path))
    monkeypatch.setenv("SAFELENS_BACKEND_JOB_NAME", "custom-backend")
    (tmp_path / "jrun-http.json").write_text(
        json.dumps({"transport": "http", "service_url": "http://jrun.test", "idle_timeout": 60})
    )
    config = tmp_path / "job.yaml"
    config.write_text("job:\n  name: $SAFELENS_BACKEND_JOB_NAME\n  image: backend:test\n")
    service = Service()
    original = httpx.AsyncClient
    monkeypatch.setattr(
        gateway.httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(service.handle), **kw),
    )
    deployment = gateway.Deployment()
    deployment.config = config
    deployment.health_ttl = 0
    deployment.http_lifecycle.poll_interval = 0.001
    deployment.command = lambda args: pytest.fail("HTTP mode must never call jrun/airsctl")
    return deployment, service


def old_activity(deployment):
    deployment.http_lifecycle.save(http_last_activity=time.time() - 1000)


def test_file_job_name_overrides_old_container_env_and_renders_yaml(configured):
    d, service = configured
    name = "flagsafe-interpeterbility-backend"
    settings = {"service_url": "http://jrun.test", "job_name": name, "idle_timeout": 43200}
    from deploy.explorer.jrun_http_lifecycle import HttpLifecycle

    d.http_lifecycle = HttpLifecycle(d, settings)
    service.name = name
    d.http_lifecycle.poll_interval = 0.001
    assert d.job_name == name
    assert d.idle_seconds == 43200
    with TestClient(gateway.create_gateway(d)) as client:
        assert client.post("/api/jobs/prompt", json={"prompt": "hello"}).status_code == 202
    assert service.submits[0]["job"]["name"] == name


def test_invalid_file_job_name_is_rejected(configured):
    from deploy.explorer.jrun_http_lifecycle import HttpLifecycle

    d, _ = configured
    with pytest.raises(ValueError, match="job_name"):
        HttpLifecycle(d, {"job_name": "bad name/with spaces"})


def test_submit_busy_complete_idle_kill_by_env_name_and_restart(configured):
    d, service = configured
    with TestClient(gateway.create_gateway(d)) as client:
        result = client.post("/api/jobs/prompt", json={"prompt": "hello"})
        assert result.status_code == 202
        assert len(service.submits) == 1
        assert service.submits[0]["job"]["name"] == "custom-backend"
        old_activity(d)
        client.portal.call(d.reap_idle)
        assert not service.kills  # queued/running inference is not an idle backend
        service.tasks[result.json()["id"]] = "ready"
        old_activity(d)
        client.portal.call(d.reap_idle)
        assert not service.kills  # count from observed completion, not submission
        old_activity(d)
        client.portal.call(d.reap_idle)
        assert service.kills == [{"name_or_id": "custom-backend"}]
        assert d.state["phase"] == "idle"
        assert client.post("/api/jobs/prompt", json={"prompt": "again"}).status_code == 202
        assert len(service.submits) == 2
        assert d.state["job_id"] == "platform-2"
        assert "sensitive rendered config" not in json.dumps(d.state)


@pytest.mark.parametrize("error", ["timeout", "exit", "delayed"])
def test_kill_attempt_not_replayed_on_timeout_failure_or_delayed_stop(configured, error):
    d, service = configured
    with TestClient(gateway.create_gateway(d)) as client:
        response = client.post("/api/jobs/prompt", json={})
        service.tasks[response.json()["id"]] = "ready"
        old_activity(d)
        client.portal.call(d.reap_idle)
        old_activity(d)
        service.kill_error = error
        if error == "delayed":
            client.portal.call(d.reap_idle)
        else:
            with pytest.raises(RuntimeError):
                client.portal.call(d.reap_idle)
        assert d.state["http_kill_attempted"]
        client.portal.call(d.reap_idle)
        assert len(service.kills) == 1
        assert client.post("/api/jobs/prompt", json={}).status_code == 503
        assert len(service.submits) == 1
        service.phase = "Stopped"
        client.portal.call(d.reap_idle)
        assert d.state["phase"] == "idle"


def test_heartbeats_do_not_reset_idle_clock(configured):
    d, service = configured
    with TestClient(gateway.create_gateway(d)) as client:
        client.post("/api/jobs/prompt", json={})
        old_activity(d)
        before = d.state["http_last_activity"]
        assert client.get("/api/deployment").status_code == 200
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/prompt/options").status_code == 200
        assert client.get("/api/runs").status_code == 200
        assert d.state["http_last_activity"] == before


def test_runtime_busy_and_instance_identity_guard(configured):
    d, service = configured
    with TestClient(gateway.create_gateway(d)) as client:
        client.post("/api/jobs/prompt", json={})
        service.runtime = {"busy": True, "idleSeconds": 1000}
        old_activity(d)
        client.portal.call(d.reap_idle)
        assert not service.kills
        service.runtime = {"busy": False, "idleSeconds": 1000}
        old_activity(d)
        client.portal.call(d.reap_idle)  # first observes completion
        assert not service.kills
        old_activity(d)
        client.portal.call(d.reap_idle)
        assert service.kills == [{"name_or_id": d.job_name}]


def test_replacement_job_is_not_killed(configured):
    d, service = configured
    with TestClient(gateway.create_gateway(d)) as client:
        client.post("/api/jobs/prompt", json={})
        service.id = "replacement"
        old_activity(d)
        with pytest.raises(RuntimeError, match="identity changed"):
            client.portal.call(d.reap_idle)
        assert not service.kills


def test_legacy_inference_tracking_persists_across_frontend_restart(configured):
    d, service = configured
    with TestClient(gateway.create_gateway(d)) as client:
        client.post("/api/jobs/prompt", json={})
        old_activity(d)
    restarted = gateway.Deployment()
    restarted.health_ttl = 0
    with TestClient(gateway.create_gateway(restarted)) as client:
        client.portal.call(restarted.reap_idle)
        assert not service.kills
        assert restarted.state["http_tasks"]


def test_runtime_nonce_mismatch_does_not_kill(configured):
    d, service = configured
    with TestClient(gateway.create_gateway(d)) as client:
        client.post("/api/jobs/prompt", json={})
        service.runtime = {"busy": False, "idleSeconds": 1000}
        service.nonce = "other-instance"
        old_activity(d)
        with pytest.raises(RuntimeError, match="instance differs"):
            client.portal.call(d.reap_idle)
        assert not service.kills


def test_parser_exact_names_and_ansi_links():
    s = Service("custom-backend-other")
    s.id, s.phase = "unrelated", "Running"
    assert parse_status(s.table(), "custom-backend") is None
    s.name = "custom-backend"
    assert parse_status(s.table(), s.name).id == "unrelated"
    with pytest.raises(RuntimeError, match="Multiple"):
        parse_status(s.table() + s.table(), s.name)


def test_disabled_idle_timeout_never_kills(configured):
    d, service = configured
    d.idle_seconds = 0
    with TestClient(gateway.create_gateway(d)) as client:
        client.post("/api/jobs/prompt", json={})
        old_activity(d)
        client.portal.call(d.reap_idle)
        assert not service.kills


@pytest.mark.parametrize("failure", ["timeout", "http502", "exit", "start-failed"])
def test_failed_submit_can_be_retried_by_the_next_request(configured, failure):
    d, service = configured
    service.submit_error = failure
    with TestClient(gateway.create_gateway(d)) as client:
        assert client.post("/api/jobs/prompt", json={}).status_code == 503
        assert not d.state["http_submit_uncertain"]
        assert not d.state["http_submit_pending"]
        assert len(service.submits) == 1
        service.submit_error = None
        assert client.post("/api/jobs/prompt", json={}).status_code == 202
        assert len(service.submits) == 2


def test_retry_reuses_active_job_when_timed_out_submit_created_it(configured):
    d, service = configured
    service.submit_error = "timeout-created"
    with TestClient(gateway.create_gateway(d)) as client:
        assert client.post("/api/jobs/prompt", json={}).status_code == 503
        assert not d.state["http_submit_uncertain"]
        service.submit_error = None
        assert client.post("/api/jobs/prompt", json={}).status_code == 202
        assert len(service.submits) == 1


def test_old_persisted_protection_is_ignored_on_retry(configured):
    d, service = configured
    d.http_lifecycle.save(http_submit_uncertain=True, http_submit_pending=True)
    with TestClient(gateway.create_gateway(d)) as client:
        assert client.post("/api/jobs/prompt", json={}).status_code == 202
        assert len(service.submits) == 1
        assert not d.state["http_submit_uncertain"]


def test_restart_clears_legacy_failed_submit_message(configured):
    d, service = configured
    d.update(
        "error",
        "Earlier HTTP submission is uncertain; verify jrun-server before retrying",
        http_submit_uncertain=True,
        http_submit_pending=False,
    )
    restarted = gateway.Deployment()
    assert restarted.state["phase"] == "idle"
    assert not restarted.state["http_submit_uncertain"]
    assert "uncertain" not in restarted.state["message"]


def test_successful_but_untracked_inference_prevents_legacy_idle_kill(configured):
    d, service = configured
    with TestClient(gateway.create_gateway(d)) as client:
        client.post("/api/jobs/prompt", json={})
        d.http_lifecycle.save(http_tasks={}, http_untracked_submission=True)
        old_activity(d)
        with pytest.raises(RuntimeError, match="no confirmed task ID"):
            client.portal.call(d.reap_idle)
        assert not service.kills


def test_adoption_requires_explicit_opt_in(configured):
    d, service = configured
    service.id, service.phase = "existing", "Running"
    with TestClient(gateway.create_gateway(d)) as client:
        old_activity(d)
        client.portal.call(d.reap_idle)
        assert not d.state.get("http_owned")
        assert not service.kills
        d.http_lifecycle.adopt = True  # Operator explicitly adopts the dedicated job.
        client.portal.call(d.reap_idle)
        assert d.state["http_owned"]
        assert d.state["http_job_id"] == "existing"
        assert not service.kills
        old_activity(d)
        client.portal.call(d.reap_idle)
        assert service.kills == [{"name_or_id": "custom-backend"}]


def test_yaml_name_must_match_target_environment(configured):
    d, service = configured
    d.config.write_text("job:\n  name: other-job\n  image: backend:test\n")
    with TestClient(gateway.create_gateway(d)) as client:
        result = client.post("/api/jobs/prompt", json={})
        assert result.status_code == 503
        assert not service.submits


def test_query_name_does_not_allow_killing_a_prefix_match():
    s = Service("custom-backend-2")
    s.id, s.phase = "unrelated", "Running"
    assert parse_status(s.table(), "custom-backend") is None


def test_lost_service_tracking_does_not_create_duplicate_job(configured):
    d, service = configured
    with TestClient(gateway.create_gateway(d)) as client:
        assert client.post("/api/jobs/prompt", json={}).status_code == 202
        service.id, service.phase = (
            None,
            "Stopped",
        )  # Service lost its tracker, not proof of platform release.
        response = client.post("/api/jobs/prompt", json={})
        assert response.status_code == 503
        assert len(service.submits) == 1
