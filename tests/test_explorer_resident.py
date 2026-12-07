"""Resident lifecycle and idle-stop safety; no network/model downloads."""

import asyncio
import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from deploy.explorer import backend
from deploy.explorer.gateway import Deployment
from deploy.explorer.resident_runtime import ResidentProcess, ResidentRuntime


def test_worker_reuse_cancel_and_restart(tmp_path):
    script = tmp_path / "probe.py"
    script.write_text("import os,sys,time\nprint(os.getpid())\ntime.sleep(float(sys.argv[1]))\n")
    runtime = ResidentRuntime(install_cache=False)
    try:

        def task(delay="0"):
            return ResidentProcess(runtime, [sys.executable, str(script), delay], tmp_path)

        first = task()
        first_out, _ = first.communicate(timeout=10)
        second = task()
        assert second.communicate(timeout=10)[0] == first_out
        blocked = task("30")
        deadline = time.monotonic() + 5
        while runtime.active != blocked.id and time.monotonic() < deadline:
            time.sleep(0.01)
        with pytest.raises(subprocess.TimeoutExpired):
            blocked.communicate(timeout=0.01)
        blocked.terminate()
        blocked.communicate(timeout=5)
        assert blocked.returncode == -15
        restarted = task()
        assert restarted.communicate(timeout=10)[0] != first_out
    finally:
        runtime.close()


def test_activity_counts_queued_and_cancelled_running_tasks():
    runtime = SimpleNamespace(snapshot=lambda: {"pendingWorkers": 0})
    manager = SimpleNamespace(
        _lock=threading.Lock(),
        _active_job_id="one",
        _jobs={"one": SimpleNamespace(snapshot=SimpleNamespace(status="cancelled"))},
    )
    activity = backend.RuntimeActivity(runtime, [manager])
    activity.last_activity = time.time() - 1000
    assert activity.snapshot()["busy"]
    manager._active_job_id = None
    assert not activity.snapshot()["busy"]
    assert activity.snapshot()["idleSeconds"] < 1


def test_health_and_job_polling_are_not_activity():
    assert not backend._meaningful_request("GET", "/api/health")
    assert not backend._meaningful_request("GET", "/api/jobs/abc/events")
    assert not backend._meaningful_request("GET", "/api/runtime")
    assert backend._meaningful_request("POST", "/api/jobs/prompt")


def test_drain_lease_blocks_new_submissions(monkeypatch, tmp_path):
    monkeypatch.setenv("SAFELENS_EXPLORER_ARTIFACT_ROOT", str(tmp_path))
    monkeypatch.setenv("SAFELENS_GEMMA_SAE_PRELOAD", "0")
    app = backend.app()
    with TestClient(app) as client:
        activity = app.state.runtime_activity
        activity.last_activity = time.time() - 100
        assert client.post("/api/runtime/drain", json={"idleSeconds": 10}).status_code == 200
        assert client.post("/api/jobs/prompt", json={"prompt": "test"}).status_code == 503
        assert client.get("/api/health").status_code == 200
        assert client.post("/api/runtime/resume").status_code == 200
        assert not client.get("/api/runtime").json()["draining"]


@pytest.mark.parametrize(
    "busy,owned,nonce,idle,expected",
    [
        (True, True, "ours", 1000, False),
        (False, False, "ours", 1000, False),
        (False, True, "other", 1000, False),
        (False, True, "ours", 1, False),
        (False, True, "ours", 1000, True),
    ],
)
def test_idle_stop_is_owned_idle_and_not_busy(
    monkeypatch, tmp_path, busy, owned, nonce, idle, expected
):
    monkeypatch.setenv("SAFELENS_CONTROL_ROOT", str(tmp_path))
    monkeypatch.setenv("SAFELENS_IDLE_TIMEOUT", "900")
    deployment = Deployment()
    deployment.update(
        "ready",
        "test",
        job_id="job-one",
        backend_instance_id="ours",
        managed_job_id="job-one" if owned else None,
    )
    deployment.tracked_job = lambda: "job-one"
    stopped = []
    deployment.command = lambda args: stopped.append(args)
    deployment.job_status = lambda job: "Stopped"

    async def runtime_request(method, path, **kwargs):
        return {"instanceId": nonce, "busy": busy, "idleSeconds": idle}

    deployment.runtime_request = runtime_request
    asyncio.run(deployment.reap_idle())
    assert bool(stopped) == expected
    if expected:
        assert stopped == [["jrun", "job", "stop", "job-one"]]
        assert deployment.state["phase"] == "idle"


def test_prompt_requests_reuse_model_and_save_artifacts(monkeypatch, tmp_path):
    pytest.importorskip("torch")
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from transformers import GPT2Config, GPT2LMHeadModel, PreTrainedTokenizerFast

    model_dir = tmp_path / "weights"
    GPT2LMHeadModel(
        GPT2Config(
            vocab_size=8,
            n_positions=32,
            n_embd=16,
            n_layer=2,
            n_head=2,
            bos_token_id=0,
            eos_token_id=0,
        )
    ).save_pretrained(model_dir)
    PreTrainedTokenizerFast(
        tokenizer_object=Tokenizer(WordLevel({"<unk>": 0, "hello": 1}, unk_token="<unk>")),
        unk_token="<unk>",
        bos_token="<unk>",
        eos_token="<unk>",
    ).save_pretrained(model_dir)
    model = "sshleifer/tiny-gpt2"
    monkeypatch.setenv("SAFELENS_EXPLORER_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    monkeypatch.setenv("SAFELENS_EXPLORER_MODEL_PATHS", json.dumps({model: str(model_dir)}))
    monkeypatch.setenv("SAFELENS_EXPLORER_MODEL_SOURCE", "local")
    monkeypatch.setenv("SAFELENS_EXPLORER_JOB_DEVICE", "cpu")
    monkeypatch.setenv("SAFELENS_GEMMA_SAE_PRELOAD", "0")
    app = backend.app()
    with TestClient(app) as client:
        warmup = client.post("/api/model-warmup", json={"model": model})
        assert warmup.status_code == 202
        warmup_path = "/api/model-warmup/" + warmup.json()["id"]
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            status = client.get(warmup_path).json()
            if status["phase"] != "loading":
                break
            time.sleep(0.05)
        assert status == {"phase": "ready", "model": model}
        state = client.get("/api/runtime").json()
        assert state["modelLoads"] == 1
        pid = state["workerPid"]
        assert not (tmp_path / "artifacts" / "generated").exists()
        for _ in range(2):
            submitted = client.post(
                "/api/jobs/prompt", json={"prompt": "hello", "model": model, "maxNewTokens": 1}
            ).json()
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                job = client.get("/api/jobs/" + submitted["id"]).json()
                if job["status"] in {"ready", "error"}:
                    break
                time.sleep(0.05)
            assert job["status"] == "ready", job.get("error", job)
            state = client.get("/api/runtime").json()
            assert state["modelLoads"] == 1
            assert state["devices"] == ["cpu"]
            if pid:
                assert state["workerPid"] == pid
            pid = state["workerPid"]
        assert len(list((tmp_path / "artifacts" / "generated").glob("*.json"))) == 2


@pytest.mark.parametrize(
    "env,expected",
    [
        ({"HF_HOME": "/shared/hf"}, "/shared/hf/hub"),
        ({"HF_HOME": "/shared/hf", "HF_HUB_CACHE": "/shared/hub"}, "/shared/hub"),
        (
            {"HF_HUB_CACHE": "/shared/hub", "SAFELENS_EXPLORER_MODEL_CACHE": "/shared/custom"},
            "/shared/custom",
        ),
    ],
)
def test_cache_configuration_precedence(monkeypatch, env, expected):
    import os

    cleaned = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {"HF_HOME", "HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE", "SAFELENS_EXPLORER_MODEL_CACHE"}
    }
    cleaned.update(env)
    result = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "from SafeLens.explorer_model import DEFAULT_EXPLORER_MODEL_CACHE; "
            "print(DEFAULT_EXPLORER_MODEL_CACHE)",
        ],
        env=cleaned,
        text=True,
    )
    assert result.strip() == expected
