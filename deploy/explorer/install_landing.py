"""Add root landing routes without resetting existing proxy/body-size settings."""

import subprocess
from pathlib import Path

ROUTES = """    location = / {
        try_files /landing.html =404;
    }
    location = /index {
        try_files /landing.html =404;
    }

"""


def updated(source):
    if "try_files /landing.html =404;" in source:
        return source
    if "location = / " in source or "location = /{" in source or "location = /index " in source:
        raise ValueError(
            "Custom exact root/index location found; review it before enabling landing"
        )
    anchor = "    location /api/ {"
    if source.count(anchor) != 1:
        raise ValueError("Unknown nginx config; unchanged")
    return source.replace(anchor, ROUTES + anchor, 1)


def main():
    web = Path("/usr/share/nginx/html")
    for name in ("landing.html", "landing.css", "landing.js", "safelens-mark.svg", "index.html"):
        if not (web / name).is_file():
            raise SystemExit(f"Missing {web / name}; copy the complete web directory first")
    paths = [
        Path("/opt/safelens/deploy/explorer/nginx.conf.template"),
        Path("/etc/nginx/conf.d/explorer.conf"),
    ]
    original = {p: p.read_text() for p in paths}
    replacements = {p: updated(s) for p, s in original.items()}
    for p in paths:
        backup = p.with_name(p.name + ".before-landing")
        if not backup.exists():
            backup.write_text(original[p])
        p.write_text(replacements[p])
    try:
        subprocess.run(["/usr/sbin/nginx", "-t"], check=True)
    except BaseException:
        for p, s in original.items():
            p.write_text(s)
        raise
    subprocess.run(["/usr/sbin/nginx", "-s", "reload"], check=True)
    print("Landing enabled at /; Explorer available at /try; proxy settings preserved")


if __name__ == "__main__":
    main()
