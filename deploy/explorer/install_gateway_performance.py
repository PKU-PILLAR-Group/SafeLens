"""Patch v8 gateway performance only; preserve local submission/CLI changes."""

import ast
import sys
from pathlib import Path


def section(source, name, parent=None):
    tree = ast.parse(source)
    nodes = tree.body
    if parent:
        node = next(
            n
            for n in nodes
            if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == parent
        )
        nodes = node.body
    node = next(
        n
        for n in nodes
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    )
    start = min([node.lineno] + [d.lineno for d in node.decorator_list])
    return "".join(source.splitlines(keepends=True)[start - 1 : node.end_lineno])


def install(target, template):
    source, reference = target.read_text(), template.read_text()
    if "self.health_ttl" in source and "owns_client = deployment.http_client is None" in source:
        return False
    updated = source
    if "def _proxy_cookies():" not in updated:
        updated = updated.replace(
            "class Deployment:\n",
            section(reference, "_proxy_cookies") + "\n\nclass Deployment:\n",
            1,
        )
    for method in ("healthy", "runtime_request"):
        old = section(updated, method, "Deployment")
        updated = updated.replace(old, section(reference, method, "Deployment"), 1)
    old = section(updated, "lifespan", "create_gateway")
    updated = updated.replace(old, section(reference, "lifespan", "create_gateway"), 1)
    anchor = "        self.lifecycle_lock = asyncio.Lock()\n"
    if updated.count(anchor) != 1:
        raise ValueError("Unknown gateway initializer; no files changed")
    updated = updated.replace(
        anchor,
        anchor + "        self.http_client = None\n"
        '        self.health_ttl = float(os.environ.get("SAFELENS_HEALTH_TTL", "2"))\n'
        "        self.health_lock = asyncio.Lock()\n"
        "        self.health_checked_at = 0.0\n"
        "        self.health_value = False\n",
        1,
    )
    replacements = [
        (
            "        client = httpx.AsyncClient("
            "timeout=httpx.Timeout(3600, connect=10), trust_env=False)\n",
            "        owns_client = deployment.http_client is None\n"
            "        client = deployment.http_client or httpx.AsyncClient("
            "timeout=httpx.Timeout(3600, connect=10), trust_env=False)\n",
        ),
        (
            "        except httpx.HTTPError:\n            await client.aclose()\n",
            "        except httpx.HTTPError:\n            deployment.health_checked_at = 0\n"
            "            if owns_client:\n                await client.aclose()\n",
        ),
        (
            "                await response.aclose()\n                await client.aclose()\n",
            "                await response.aclose()\n"
            "\x20               if owns_client:\n                    await client.aclose()\n",
        ),
    ]
    for old, new in replacements:
        if updated.count(old) != 1:
            raise ValueError("Unknown gateway forwarding block; no files changed")
        updated = updated.replace(old, new, 1)
    updated = updated.replace(
        "        self.task = None\n        return True\n",
        "        self.task = None\n        self.health_checked_at = 0\n        return True\n",
        1,
    )
    compile(updated, str(target), "exec")
    backup = target.with_name("gateway.py.before-performance")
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
        changed = install(target, template)
    except (OSError, ValueError, StopIteration) as exc:
        raise SystemExit(f"Gateway left unchanged: {exc}") from None
    print("Patched; restart the frontend to load changes" if changed else "Already patched")
