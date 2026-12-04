"""Switch only the frontend visitor to shared host frps; do not manage frps."""

import argparse
import ast
import json
import os
import shutil
import time
from pathlib import Path


def install(source, target, visitor_config, control, host="auto", port=7861):
    source, target, visitor_config, control = map(Path, (source, target, visitor_config, control))
    if not 1 <= port <= 65535:
        raise ValueError("Port must be from 1 to 65535")
    if not host or "/" in host or any(c.isspace() or c in '\\"' for c in host):
        raise ValueError("Host must be auto, an IP or a hostname without scheme/port")
    ast.parse((source / "run_frontend.py").read_text())
    template = (source / "frpc-frontend.toml").read_text()
    if not all(
        key in template
        for key in ("FRP_VISITOR_SERVER_ADDR", "FRP_VISITOR_SERVER_PORT", "FRP_VISITOR_PROTOCOL")
    ):
        raise ValueError("Incorrect visitor template; unchanged")
    settings_path = control / "frp-frontend.json"
    settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError("frp-frontend.json must be an object")
    settings.update(
        mode="external", visitor_server_addr=host, visitor_server_port=port, visitor_protocol="tcp"
    )
    stamp = str(time.time_ns())
    backup = target / ("before-host-frps-" + stamp)
    backup.mkdir()
    for original in (target / "run_frontend.py", visitor_config, settings_path):
        if original.exists():
            shutil.copy2(original, backup / original.name)
    control.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / "run_frontend.py", target / "run_frontend.py")
    shutil.copy2(source / "frpc-frontend.toml", visitor_config)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n")
    return backup


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="auto", help="Docker host address or auto")
    parser.add_argument("--port", type=int, default=7861)
    args = parser.parse_args()
    try:
        backup = install(
            Path(__file__).resolve().parent,
            "/opt/safelens/deploy/explorer",
            "/etc/frp/frpc-frontend.toml",
            os.environ.get("SAFELENS_CONTROL_ROOT", "/control"),
            args.host,
            args.port,
        )
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    print(f"External host frps configured on {args.host}:{args.port}; backup={backup}")
    print(
        "Restart frontend to stop embedded frps and start the updated visitor. "
        "Host frps is not modified."
    )
