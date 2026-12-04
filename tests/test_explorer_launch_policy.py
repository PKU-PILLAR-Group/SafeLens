import json
from types import SimpleNamespace

import pytest

from deploy.explorer.configure_light_launch import JOB_NAME, configure
from deploy.explorer.gateway import Deployment


def test_default_name_and_twelve_hour_retention(monkeypatch, tmp_path):
    monkeypatch.setenv("SAFELENS_CONTROL_ROOT", str(tmp_path))
    monkeypatch.delenv("SAFELENS_BACKEND_JOB_NAME", raising=False)
    monkeypatch.delenv("SAFELENS_IDLE_TIMEOUT", raising=False)
    assert Deployment().job_name == JOB_NAME
    assert Deployment().idle_seconds == 43200


def test_migration_preserves_configuration_and_requires_terminal_old_job(tmp_path):
    root = tmp_path
    config = root / "job.yaml"
    config.write_text("job:\n  name: old\n  image: backend:custom\n  envs:\n    HF_HOME: /models\n")
    settings = {
        "transport": "http",
        "service_url": "http://private:8090",
        "idle_timeout": 900,
        "adopt_existing": True,
    }
    (root / "jrun-http.json").write_text(json.dumps(settings))
    state = {"phase": "ready", "http_owned": True, "http_job_name": "old", "http_job_id": "id1"}
    (root / "deployment.json").write_text(json.dumps(state))
    with pytest.raises(ValueError, match="stop it"):
        configure(root, config, lambda name: SimpleNamespace(status="running", id="id1"), "old")
    assert json.loads((root / "jrun-http.json").read_text()) == settings
    configure(root, config, lambda name: SimpleNamespace(status="stopped", id="id1"), "old")
    updated = json.loads((root / "jrun-http.json").read_text())
    assert updated == {**settings, "idle_timeout": 43200, "job_name": JOB_NAME}
    assert "/models" in config.read_text() and "backend:custom" in config.read_text()
    assert JOB_NAME in config.read_text()
    assert json.loads((root / "deployment.json").read_text())["phase"] == "idle"
    assert list(root.glob("deployment.json.before-light-launch-*"))


def test_same_name_update_keeps_ownership_and_template(tmp_path):
    config = tmp_path / "job.yaml"
    config.write_text("job:\n  name: $SAFELENS_BACKEND_JOB_NAME\n  image: backend:custom\n")
    (tmp_path / "jrun-http.json").write_text(json.dumps({"job_name": JOB_NAME}))
    state = {"http_job_name": JOB_NAME, "http_owned": True, "http_job_id": "running-id"}
    (tmp_path / "deployment.json").write_text(json.dumps(state))
    result = configure(
        tmp_path, config, lambda _: pytest.fail("No rename, no platform query needed"), "old"
    )
    assert result["migrated"] is False
    assert json.loads((tmp_path / "deployment.json").read_text()) == state
    assert "$SAFELENS_BACKEND_JOB_NAME" in config.read_text()


def test_migration_refuses_missing_owned_job(tmp_path):
    config = tmp_path / "job.yaml"
    config.write_text("job:\n  name: old\n")
    (tmp_path / "deployment.json").write_text(
        json.dumps({"http_owned": True, "http_job_id": "old-id"})
    )
    with pytest.raises(ValueError, match="identity"):
        configure(tmp_path, config, lambda _: None, "old")
