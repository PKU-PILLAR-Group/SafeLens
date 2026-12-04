"""Supervise the API and an frpc provider in the same Jiuding job."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    os.chdir(Path(__file__).resolve().parents[2])
    for variable in ("FRP_SERVER_ADDR", "FRP_TOKEN", "FRP_SECRET_KEY"):
        if not os.environ.get(variable):
            raise SystemExit(f"Set {variable} before starting the backend")
    port = int(os.environ.get("SAFELENS_BACKEND_PORT", "7861"))
    config = os.environ.get("FRPC_CONFIG", "")
    if not config or not Path(config).is_file():
        raise SystemExit("FRPC_CONFIG must point to the provider frpc TOML file")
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
        if os.environ.get("SAFELENS_REQUIRE_CUDA", "0") == "1":
            import torch

            if not torch.cuda.is_available():
                raise RuntimeError("CUDA is unavailable: check the allocated GPU and host driver.")
            torch.empty(1, device="cuda")
        if os.environ.get("SAFELENS_BACKEND_SSHD", "0") == "1":
            # A platform may already have started sshd. Only manage our own copy.
            ssh_port = int(os.environ.get("SAFELENS_SSHD_PORT", "22"))
            try:
                with socket.create_connection(("127.0.0.1", ssh_port), timeout=1):
                    ssh_running = True
            except OSError:
                ssh_running = False
            if not ssh_running:
                Path("/run/sshd").mkdir(parents=True, exist_ok=True)
                subprocess.run(["/usr/bin/ssh-keygen", "-A"], check=True)
                subprocess.run(["/usr/sbin/sshd", "-t"], check=True)
                processes.append(
                    subprocess.Popen(
                        [
                            "/usr/sbin/sshd",
                            "-D",
                            "-e",
                            "-p",
                            str(ssh_port),
                        ]
                    )
                )
        processes.append(
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "deploy.explorer.backend:app",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--workers",
                    "1",
                ]
            )
        )
        processes.append(
            subprocess.Popen(
                [
                    os.environ.get("FRPC_BIN", "frpc"),
                    "-c",
                    config,
                ]
            )
        )
        while not stopping and all(process.poll() is None for process in processes):
            time.sleep(0.5)
        return next(
            (process.returncode or 1 for process in processes if process.poll() is not None), 1
        )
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
