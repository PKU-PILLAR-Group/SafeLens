"""Check the built frontend image offline, without credentials or services."""

import subprocess
from pathlib import Path


def main():
    for filename in (
        "/usr/local/bin/frps",
        "/usr/local/bin/frpc",
        "/usr/sbin/sshd",
        "/etc/frp/frps.toml",
        "/etc/frp/frpc-frontend.toml",
        "/usr/share/nginx/html/index.html",
        "/opt/safelens/deploy/explorer/jrun.yaml",
    ):
        if not Path(filename).is_file():
            raise RuntimeError(f"Missing frontend image file: {filename}")
    for executable in ("/usr/local/bin/frps", "/usr/local/bin/frpc"):
        subprocess.run([executable, "--version"], check=True)
    subprocess.run(["/usr/sbin/nginx", "-t"], check=True)
    subprocess.run(["/usr/sbin/sshd", "-t"], check=True)
    import fastapi
    import httpx
    import jrun
    import uvicorn
    from gateway import create_gateway

    from SafeLens.explorer_api import create_app

    assert all((fastapi, httpx, uvicorn, jrun, create_app, create_gateway))
    print("FRONTEND_IMAGE_OK: frps/frpc, SSH, nginx, web, gateway and jrun present")


if __name__ == "__main__":
    main()
