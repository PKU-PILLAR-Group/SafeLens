"""Migrate the active FlagSafe job template to jrun's dedicated auto placement."""

import os
import shutil
import tempfile
import time
from pathlib import Path

import yaml


def main():
    path = Path(os.environ.get("SAFELENS_JRUN_CONFIG", "/opt/safelens/deploy/explorer/jrun.yaml"))
    data = yaml.safe_load(path.read_text())
    resources = data["job"]["resource_config"]
    if resources.get("queue_category") not in (None, "dedicated"):
        raise SystemExit(
            "This config already selects shared queues. Review queue_category manually."
        )
    if not resources.get("accelerator_model") or not resources.get("accelerator_count"):
        raise SystemExit("Configure accelerator_model and accelerator_count before enabling auto.")
    if resources.get("queue_name") == "auto" and resources.get("queue_category") == "dedicated":
        print("Dedicated auto placement is already enabled.")
        return
    if path.is_mount():
        raise SystemExit("Update the host-side source of the mounted jrun.yaml.")
    resources.update(queue_name="auto", queue_category="dedicated")
    backup = path.with_name(f"{path.name}.before-auto-queue-{time.time_ns()}")
    shutil.copy2(path, backup)
    temp = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            yaml.safe_dump(data, output, sort_keys=False, allow_unicode=True)
        shutil.copymode(path, temp)
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)
    print(f"Enabled dedicated auto placement. Backup: {backup}")


if __name__ == "__main__":
    main()
