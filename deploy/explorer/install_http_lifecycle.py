"""Surgical v8 runtime upgrade; do not overwrite local submission changes."""

import ast
import shutil
import sys
from pathlib import Path


def block(source, parent, name):
    tree = ast.parse(source)
    owner = next(n for n in tree.body if getattr(n, "name", None) == parent)
    node = next(n for n in owner.body if getattr(n, "name", None) == name)
    return "".join(source.splitlines(keepends=True)[node.lineno - 1 : node.end_lineno])


def install(target, template, dry_run=False):
    source, reference = target.read_text(), template.read_text()
    if "self.http_lifecycle = create_http_lifecycle(self)" in source:
        return False
    updated = source
    init = block(updated, "Deployment", "__init__")
    extra = (
        '\n        if not hasattr(self, "http_client"):\n            self.http_client = None\n'
        "        from deploy.explorer.jrun_http_lifecycle import create_http_lifecycle\n"
        "        self.http_lifecycle = create_http_lifecycle(self)\n"
    )
    updated = updated.replace(init, init.rstrip("\n") + extra, 1)
    for name in ("start", "ensure", "finish_stop", "reap_idle"):
        old = block(updated, "Deployment", name)
        first, rest = old.split("\n", 1)
        new = (
            first
            + "\n        if self.http_lifecycle is not None:\n"
            + f"            return await self.http_lifecycle.{name}()\n"
            + rest
        )
        updated = updated.replace(old, new, 1)
    old = block(updated, "Deployment", "watch_idle")
    updated = updated.replace(old, block(reference, "Deployment", "watch_idle"), 1)
    anchor = '        if deployment.state.get("phase") == "stopping":\n'
    touch = (
        "        if deployment.http_lifecycle is not None and "
        "deployment.http_lifecycle.meaningful(request.method, path):\n"
        "            deployment.http_lifecycle.touch()\n"
    )
    if updated.count(anchor) != 1:
        raise ValueError("Unknown gateway stopping guard; no files changed")
    updated = updated.replace(anchor, touch + anchor, 1)
    anchor = (
        "        if not healthy:\n            try:\n                await deployment.ensure()\n"
    )
    if updated.count(anchor) != 1:
        raise ValueError("Unknown deployment ensure block; no files changed")
    updated = updated.replace(
        anchor,
        "        if not healthy or (deployment.http_lifecycle is not None and "
        'request.method == "POST" and path.startswith("jobs/")):\n'
        "            try:\n                await deployment.ensure()\n",
        1,
    )
    anchor = (
        "        try:\n            response = await client.send(upstream_request, stream=True)\n"
    )
    reserve = (
        "        track_task = (deployment.http_lifecycle is not None and "
        'request.method == "POST" and path.startswith("jobs/"))\n'
        "        if track_task:\n            deployment.http_lifecycle.reserve_task()\n"
    )
    if updated.count(anchor) != 1:
        raise ValueError("Unknown gateway forwarding block; no files changed")
    updated = updated.replace(anchor, reserve + anchor, 1)
    if "        owns_client = deployment.http_client is None\n" not in updated:
        anchor = (
            "        headers = {key: value for key, value in request.headers.items() "
            "if key.lower() not in HOP_HEADERS}\n"
        )
        if updated.count(anchor) != 1:
            raise ValueError("Unknown request headers block; no files changed")
        updated = updated.replace(
            anchor, "        owns_client = deployment.http_client is None\n" + anchor, 1
        )
    start = reference.index(
        "        if track_task:\n            from fastapi.responses import Response"
    )
    end = reference.index("        async def body():\n", start)
    anchor = "        async def body():\n"
    if updated.count(anchor) != 1:
        raise ValueError("Unknown gateway streaming block; no files changed")
    updated = updated.replace(anchor, reference[start:end] + anchor, 1)
    start = reference.index(
        "        if deployment.http_lifecycle is not None:\n            status.update("
    )
    end = reference.index('        if not healthy and status.get("phase")', start)
    anchor = '        status = {**deployment.state, "backendHealthy": healthy}\n'
    if updated.count(anchor) != 1:
        raise ValueError("Unknown deployment status handler; no files changed")
    updated = updated.replace(anchor, anchor + reference[start:end], 1)
    compile(updated, str(target), "exec")
    if dry_run:
        return True
    backup = target.with_name("gateway.py.before-http-lifecycle")
    if not backup.exists():
        backup.write_text(source)
    target.write_text(updated)
    return True


if __name__ == "__main__":
    target = (
        Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/opt/safelens/deploy/explorer/gateway.py")
    )
    template = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).with_name("gateway.py")
    try:
        dependencies = [
            template.with_name(name) for name in ("jrun_http_lifecycle.py", "http_submit_test.py")
        ]
        if any(not item.is_file() for item in dependencies):
            raise ValueError(
                "Missing companion runtime files; copy the complete runtime directory first"
            )
        install(target, template, dry_run=True)
        for item in dependencies:
            destination = target.with_name(item.name)
            if item.resolve() != destination.resolve():
                backup = destination.with_name(destination.name + ".before-http-lifecycle")
                if destination.exists() and not backup.exists():
                    shutil.copyfile(destination, backup)
                shutil.copyfile(item, destination)
        changed = install(target, template)
    except (OSError, ValueError, StopIteration) as exc:
        raise SystemExit(f"Gateway left unchanged: {exc}") from None
    print(
        "HTTP lifecycle installed; configure jrun-http.json and restart frontend"
        if changed
        else "Already installed"
    )
