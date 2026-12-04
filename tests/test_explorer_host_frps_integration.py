"""Opt-in local frp binary smoke test; no Docker/platform/GPU needed."""

import http.server
import json
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import pytest


@pytest.mark.skipif(
    not os.environ.get("FRP_BIN_DIR"), reason="Set FRP_BIN_DIR to trusted frp 0.65.0 binaries"
)
def test_real_stcp_visitor_through_external_frps(tmp_path):
    binaries = Path(os.environ["FRP_BIN_DIR"])
    template = Path(__file__).parents[1] / "deploy/explorer/frpc-frontend.toml"

    def port():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    server_port, visitor_port = port(), port()
    token, secret = secrets.token_hex(16), secrets.token_hex(16)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            payload = json.dumps({"status": "ok"}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    api = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=api.serve_forever, daemon=True)
    thread.start()
    (tmp_path / "server.toml").write_text(
        f'bindAddr="127.0.0.1"\nbindPort={server_port}\nauth.method="token"\nauth.token="{token}"\ntransport.tls.force=true\n'
    )
    (tmp_path / "provider.toml").write_text(
        f'serverAddr="127.0.0.1"\nserverPort={server_port}\nauth.method="token"\nauth.token="{token}"\ntransport.tls.enable=true\nloginFailExit=false\n[[proxies]]\nname="safelens-api"\ntype="stcp"\nsecretKey="{secret}"\nlocalIP="127.0.0.1"\nlocalPort={api.server_port}\n'
    )
    (tmp_path / "visitor.toml").write_text(
        template.read_text().replace("bindPort = 7861", f"bindPort = {visitor_port}")
    )
    env = {
        **os.environ,
        "FRP_TOKEN": token,
        "FRP_SECRET_KEY": secret,
        "FRP_VISITOR_SERVER_ADDR": "127.0.0.1",
        "FRP_VISITOR_SERVER_PORT": str(server_port),
        "FRP_VISITOR_PROTOCOL": "tcp",
    }
    processes, logs = [], []
    try:
        for binary, name in (("frps", "server"), ("frpc", "provider"), ("frpc", "visitor")):
            log = (tmp_path / f"{name}.log").open("w")
            logs.append(log)
            processes.append(
                subprocess.Popen(
                    [str(binaries / binary), "-c", str(tmp_path / f"{name}.toml")],
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
            )
        deadline = time.monotonic() + 15
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.monotonic() < deadline:
            try:
                with client.open(
                    f"http://127.0.0.1:{visitor_port}/api/health", timeout=1
                ) as response:
                    assert json.load(response) == {"status": "ok"}
                break
            except (OSError, ValueError):
                time.sleep(0.2)
        else:
            pytest.fail(
                "STCP smoke failed: "
                + "\n".join(
                    (tmp_path / f"{name}.log").read_text()
                    for name in ("server", "provider", "visitor")
                )
            )
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        for log in logs:
            log.close()
        api.shutdown()
        api.server_close()
