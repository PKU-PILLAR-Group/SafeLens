"""Supervise the UI/gateway/visitor; use the host's shared frps by default."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path


def host_address():
    """Resolve Docker's host alias, then the Linux bridge gateway."""
    try:
        return socket.gethostbyname("host.docker.internal")
    except OSError:
        pass
    routes = Path("/proc/net/route")
    if routes.exists():
        for line in routes.read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) > 3 and fields[1] == "00000000" and int(fields[3], 16) & 2:
                return socket.inet_ntoa(bytes.fromhex(fields[2])[::-1])
    raise ValueError("Cannot find Docker host; set FRP_VISITOR_SERVER_ADDR explicitly")


def configure_tunnel(environ=None):
    env = os.environ if environ is None else environ
    config = Path(env.get("SAFELENS_CONTROL_ROOT", "/control")) / "frp-frontend.json"
    settings = json.loads(config.read_text()) if config.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError("frp-frontend.json must be an object")
    mode = settings.get("mode", env.get("SAFELENS_FRP_MODE", "external"))
    if mode not in {"embedded", "external"}:
        raise ValueError("SAFELENS_FRP_MODE must be embedded or external")
    missing = [key for key in ("FRP_TOKEN", "FRP_SECRET_KEY") if not env.get(key)]
    address = settings.get("visitor_server_addr", env.get("FRP_VISITOR_SERVER_ADDR", "auto"))
    if address == "auto":
        address = "127.0.0.1" if mode == "embedded" or missing else host_address()
    if (
        not isinstance(address, str)
        or not address
        or any(c.isspace() or c in '\\"' for c in address)
    ):
        raise ValueError(
            "Invalid FRP visitor server address; use a hostname or IP without scheme/port"
        )
    if "/" in address:
        raise ValueError("FRP visitor server address must not include http:// or a path")
    raw_port = settings.get(
        "visitor_server_port",
        env.get("FRP_VISITOR_SERVER_PORT", 7861 if mode == "external" else 7000),
    )
    if isinstance(raw_port, bool) or not str(raw_port).isdigit() or not 1 <= int(raw_port) <= 65535:
        raise ValueError("FRP visitor server port must be an integer from 1 to 65535")
    protocol = settings.get("visitor_protocol", env.get("FRP_VISITOR_PROTOCOL", "tcp"))
    if protocol not in {"tcp", "websocket", "wss"}:
        raise ValueError("FRP visitor protocol must be tcp, websocket or wss")
    env["FRP_VISITOR_SERVER_ADDR"] = address
    env["FRP_VISITOR_SERVER_PORT"] = str(raw_port)
    env["FRP_VISITOR_PROTOCOL"] = protocol
    return mode, missing


def service_commands(mode, missing, manage_sshd, ssh_port):
    commands = [
        ["/usr/sbin/nginx", "-g", "daemon off;"],
        [
            sys.executable,
            "-m",
            "uvicorn",
            "deploy.explorer.gateway:create_gateway",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            "7862",
            "--workers",
            "1",
        ],
    ]
    if manage_sshd:
        commands.insert(0, ["/usr/sbin/sshd", "-D", "-e", "-p", str(ssh_port)])
    if not missing:
        if mode == "embedded":
            commands.insert(0, ["/usr/local/bin/frps", "-c", "/etc/frp/frps.toml"])
        commands.append(["/usr/local/bin/frpc", "-c", "/etc/frp/frpc-frontend.toml"])
    return commands


def main():
    # A platform may start us from a workspace directory rather than WORKDIR.
    os.chdir(Path(__file__).resolve().parents[2])
    try:
        mode, missing = configure_tunnel()
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    if not missing:
        print(
            f"FRP mode={mode}; visitor server={os.environ['FRP_VISITOR_SERVER_ADDR']}:"
            f"{os.environ['FRP_VISITOR_SERVER_PORT']}; "
            f"protocol={os.environ['FRP_VISITOR_PROTOCOL']}",
            flush=True,
        )
    manage_sshd = os.environ.get("SAFELENS_MANAGE_SSHD", "auto") != "0"
    ssh_port = int(os.environ.get("SAFELENS_SSHD_PORT", "22"))
    if manage_sshd:
        try:
            with socket.create_connection(("127.0.0.1", ssh_port), timeout=1):
                manage_sshd = False
        except OSError:
            pass
    if manage_sshd:
        Path("/run/sshd").mkdir(parents=True, exist_ok=True)
        subprocess.run(["/usr/bin/ssh-keygen", "-A"], check=True)
        subprocess.run(["/usr/sbin/sshd", "-t"], check=True)
    if missing:
        print(
            "FRP tunnel disabled: set "
            + ", ".join(missing)
            + ". SSH and the frontend remain available.",
            flush=True,
        )
    else:
        binaries = ["/usr/local/bin/frpc"]
        if mode == "embedded":
            binaries.append("/usr/local/bin/frps")
        for binary in binaries:
            if not os.access(binary, os.X_OK):
                raise SystemExit(
                    f"Missing executable {binary}. Rebuild/use the complete v7 frontend image."
                )
    template = Path("deploy/explorer/nginx.conf.template").read_text()
    Path("/etc/nginx/conf.d/explorer.conf").write_text(
        template.replace(
            "${EXPLORER_API_UPSTREAM}", os.environ.get("EXPLORER_API_UPSTREAM", "127.0.0.1:7862")
        )
    )
    processes = []
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True
        for process in processes:
            if process.poll() is None:
                process.terminate()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        for command in service_commands(mode, missing, manage_sshd, ssh_port):
            processes.append(subprocess.Popen(command))
        while not stopping and all(process.poll() is None for process in processes):
            time.sleep(0.5)
        return 1
    finally:
        stop()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
