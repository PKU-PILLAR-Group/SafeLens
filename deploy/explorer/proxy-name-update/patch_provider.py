"""Change the STCP provider name without changing endpoint or credentials."""

import re
import sys
from pathlib import Path


def patch(source, name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name):
        raise ValueError("Invalid FRP proxy name")
    lines = source.splitlines(keepends=True)
    result = []
    section = ""
    names = 0
    proxies = 0
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("["):
            section = stripped
            if section == "[[proxies]]":
                proxies += 1
        if section == "[[proxies]]" and re.match(r"^\s*name\s*=", line):
            ending = "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""
            indent = line[: len(line) - len(line.lstrip())]
            line = f'{indent}name = "{name}"{ending}'
            names += 1
        result.append(line)
    if proxies != 1 or names != 1:
        raise ValueError("Expected exactly one STCP proxy; config unchanged")
    updated = "".join(result)
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib
    # The file uses Go environment templates in numeric fields. Replace only
    # that numeric expression for local structural validation, not on disk.
    numeric = re.sub(r"(?m)^(\s*serverPort\s*=).*", r"\g<1> 3000", updated)
    document = tomllib.loads(numeric)
    if document["proxies"][0].get("type") != "stcp":
        raise ValueError("Expected STCP provider; config unchanged")
    return updated


if __name__ == "__main__":
    target = Path("/opt/safelens/deploy/explorer/frpc-provider.toml")
    name = sys.argv[1]
    updated = patch(target.read_text(), name)
    target.write_text(updated)
    print("Provider proxy name:", name)
