"""Idempotent runtime-only patch for the already running v7/v8 frontend."""

from pathlib import Path

path = Path("/opt/safelens/deploy/explorer/gateway.py")
source = path.read_text()
if "from deploy.explorer.http_submit_test import submit_once" in source:
    print("Submit-only test patch already installed")
else:
    choices = (
        "    async def proxy_unlocked(path: str, request: Request):\n",
        "    async def proxy(path: str, request: Request):\n",
    )
    anchor = next((item for item in choices if item in source), None)
    if anchor is None:
        raise SystemExit("Unknown gateway version: left unchanged")
    patch = (
        '        if (path == "jobs/prompt" and request.method == "POST"\n'
        '                and request.query_params.get("submit_only") == "1"):\n'
        "            from deploy.explorer.http_submit_test import submit_once\n"
        "            return await submit_once(deployment)\n"
    )
    updated = source.replace(anchor, anchor + patch, 1)
    compile(updated, str(path), "exec")
    backup = path.with_name("gateway.py.before-http-submit-test")
    if not backup.exists():
        backup.write_text(source)
    path.write_text(updated)
    print("Installed; restart the frontend container to load the patch")
