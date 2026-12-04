"""Run the existing dataset API inside the shared resident GPU worker."""

import json
import sys
import threading
from pathlib import Path

from SafeLens.dataset_eval import run_dataset_test
from SafeLens.explorer_api import DatasetTestRequest


def main():
    payload = json.loads(Path(sys.argv[1]).read_text())
    result = run_dataset_test(
        DatasetTestRequest.model_validate(payload["request"]),
        threading.Event(),
        lambda *args: None,
        allowed_models=tuple(payload["allowedModels"]),
    )
    Path(sys.argv[2]).write_text(json.dumps(result))


if __name__ == "__main__":
    main()
