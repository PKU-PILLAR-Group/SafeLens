import json
from pathlib import Path

import pytest

from deploy.explorer import run_frontend as frontend


def env_for(tmp_path, **values):
    return {
        "SAFELENS_CONTROL_ROOT": str(tmp_path),
        "FRP_TOKEN": "test",
        "FRP_SECRET_KEY": "secret",
        **values,
    }


def test_default_external_only_starts_visitor(monkeypatch, tmp_path):
    monkeypatch.setattr(frontend, "host_address", lambda: "172.18.0.1")
    env = env_for(
        tmp_path,
        FRP_SERVER_ADDR="remote-ingress.example",
        FRP_SERVER_PORT="80",
        FRP_PROTOCOL="websocket",
    )
    mode, missing = frontend.configure_tunnel(env)
    assert mode == "external" and not missing
    assert env["FRP_VISITOR_SERVER_ADDR"] == "172.18.0.1"
    assert env["FRP_VISITOR_SERVER_PORT"] == "7861"
    assert env["FRP_VISITOR_PROTOCOL"] == "tcp"
    assert env["FRP_SERVER_PORT"] == "80" and env["FRP_PROTOCOL"] == "websocket"
    commands = frontend.service_commands(mode, missing, True, 22)
    assert any(c[0] == "/usr/local/bin/frpc" for c in commands)
    assert not any(c[0] == "/usr/local/bin/frps" for c in commands)


def test_persistent_file_overrides_old_container_env(monkeypatch, tmp_path):
    monkeypatch.setattr(frontend, "host_address", lambda: "172.20.0.1")
    (tmp_path / "frp-frontend.json").write_text(
        json.dumps(
            {
                "mode": "external",
                "visitor_server_addr": "auto",
                "visitor_server_port": 7861,
                "visitor_protocol": "tcp",
            }
        )
    )
    env = env_for(
        tmp_path,
        SAFELENS_FRP_MODE="embedded",
        FRP_VISITOR_SERVER_ADDR="127.0.0.1",
        FRP_VISITOR_SERVER_PORT="7000",
    )
    mode, _ = frontend.configure_tunnel(env)
    assert mode == "external"
    assert (
        env["FRP_VISITOR_SERVER_ADDR"] == "172.20.0.1" and env["FRP_VISITOR_SERVER_PORT"] == "7861"
    )


def test_explicit_visitor_address_does_not_use_provider_address(tmp_path):
    env = env_for(
        tmp_path,
        FRP_VISITOR_SERVER_ADDR="host.docker.internal",
        FRP_VISITOR_SERVER_PORT="7861",
        FRP_SERVER_ADDR="public-provider.example",
    )
    frontend.configure_tunnel(env)
    assert env["FRP_VISITOR_SERVER_ADDR"] == "host.docker.internal"
    assert env["FRP_SERVER_ADDR"] == "public-provider.example"


def test_legacy_embedded_can_still_be_selected(tmp_path):
    env = env_for(tmp_path, SAFELENS_FRP_MODE="embedded")
    mode, missing = frontend.configure_tunnel(env)
    assert env["FRP_VISITOR_SERVER_ADDR"] == "127.0.0.1"
    assert env["FRP_VISITOR_SERVER_PORT"] == "7000"
    assert any(
        c[0] == "/usr/local/bin/frps" for c in frontend.service_commands(mode, missing, False, 22)
    )


def test_missing_credentials_still_allow_ui_without_host_resolution(monkeypatch, tmp_path):
    monkeypatch.setattr(
        frontend, "host_address", lambda: pytest.fail("Disabled FRP does not need a host route")
    )
    env = {"SAFELENS_CONTROL_ROOT": str(tmp_path)}
    mode, missing = frontend.configure_tunnel(env)
    assert set(missing) == {"FRP_TOKEN", "FRP_SECRET_KEY"}
    commands = frontend.service_commands(mode, missing, False, 22)
    assert not any(c[0] in {"/usr/local/bin/frpc", "/usr/local/bin/frps"} for c in commands)
    assert any(c[0] == "/usr/sbin/nginx" for c in commands)


@pytest.mark.parametrize("port", [True, 0, 65536, "invalid", 7861.5])
def test_invalid_port_is_rejected(tmp_path, port):
    with pytest.raises(ValueError, match="port"):
        frontend.configure_tunnel(
            env_for(tmp_path, FRP_VISITOR_SERVER_ADDR="host.example", FRP_VISITOR_SERVER_PORT=port)
        )


def test_auto_host_prefers_docker_host_alias(monkeypatch):
    monkeypatch.setattr(frontend.socket, "gethostbyname", lambda _: "172.19.0.1")
    assert frontend.host_address() == "172.19.0.1"


def test_auto_host_falls_back_to_bridge_route(monkeypatch):
    def no_alias(_):
        raise OSError("not defined")

    monkeypatch.setattr(frontend.socket, "gethostbyname", no_alias)
    original = Path.read_text
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda p, *a, **kw: (
            "Iface Destination Gateway Flags\neth0 00000000 010013AC 0003\n"
            if str(p) == "/proc/net/route"
            else original(p, *a, **kw)
        ),
    )
    assert frontend.host_address() == "172.19.0.1"


def test_installer_preserves_jrun_and_backs_up_old_embedded_config(tmp_path):
    from deploy.explorer.install_host_frps import install

    source = Path(__file__).parents[1] / "deploy/explorer"
    target = tmp_path / "target"
    target.mkdir()
    (target / "run_frontend.py").write_text("# old supervisor")
    (target / "jrun.yaml").write_text("KEEP ALL QUEUE AND MODEL SETTINGS")
    visitor = tmp_path / "frpc-frontend.toml"
    visitor.write_text("# old port 7000")
    control = tmp_path / "control"
    control.mkdir()
    (control / "frp-frontend.json").write_text(json.dumps({"mode": "embedded", "custom": "keep"}))
    backup = install(source, target, visitor, control)
    settings = json.loads((control / "frp-frontend.json").read_text())
    assert settings == {
        "mode": "external",
        "visitor_server_addr": "auto",
        "visitor_server_port": 7861,
        "visitor_protocol": "tcp",
        "custom": "keep",
    }
    assert (backup / "run_frontend.py").read_text() == "# old supervisor"
    assert (backup / "frpc-frontend.toml").read_text() == "# old port 7000"
    assert (target / "jrun.yaml").read_text() == "KEEP ALL QUEUE AND MODEL SETTINGS"
