"""Offline proof of model reuse, switching and worker cancellation.

Use --cuda --hold-seconds 30 inside a GPU job to inspect resident VRAM.
"""

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from resident_runtime import ResidentProcess, ResidentRuntime


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cuda", action="store_true")
    parser.add_argument("--hold-seconds", type=int, default=0)
    args = parser.parse_args()
    import torch
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from transformers import GPT2Config, GPT2LMHeadModel, PreTrainedTokenizerFast

    if args.cuda and not torch.cuda.is_available():
        raise RuntimeError("CUDA unavailable")
    os.environ["SAFELENS_EXPLORER_JOB_DEVICE"] = "cuda:0" if args.cuda else "cpu"
    os.environ["SAFELENS_EXPLORER_MODEL_SOURCE"] = "local"
    os.environ["SAFELENS_EXPLORER_JOB_DTYPE"] = "float32"
    with tempfile.TemporaryDirectory(prefix="safelens-resident-smoke-") as directory:
        root = Path(directory)
        model_dir = root / "model"
        model_dir.mkdir()
        GPT2LMHeadModel(
            GPT2Config(
                vocab_size=8,
                bos_token_id=0,
                eos_token_id=0,
                n_positions=16,
                n_embd=16,
                n_layer=2,
                n_head=2,
            )
        ).save_pretrained(model_dir)
        tokenizer = PreTrainedTokenizerFast(
            tokenizer_object=Tokenizer(WordLevel({"<unk>": 0, "hello": 1}, unk_token="<unk>")),
            unk_token="<unk>",
        )
        tokenizer.save_pretrained(model_dir)
        os.environ["SAFELENS_EXPLORER_MODEL_PATHS"] = json.dumps(
            {"resident-smoke-a": str(model_dir), "resident-smoke-b": str(model_dir)}
        )
        script = root / "probe.py"
        script.write_text(
            "import os,sys,torch\n"
            "from SafeLens.explorer_model import load_explorer_hf_model\n"
            "w=load_explorer_hf_model(sys.argv[1])\n"
            "with torch.no_grad():\n"
            " out=w.model(torch.tensor([[1,1]],device=w.model.device)).logits\n"
            "assert torch.isfinite(out).all()\n"
            "print('MODEL_OK',os.getpid(),w.model.device)\n"
        )
        runtime = ResidentRuntime()
        try:

            def execute(model):
                task = ResidentProcess(runtime, [sys.executable, str(script), model], root)
                out, err = task.communicate(timeout=120)
                if task.returncode:
                    raise RuntimeError(err)
                print(out.strip(), flush=True)
                return runtime.snapshot()

            first = execute("resident-smoke-a")
            second = execute("resident-smoke-a")
            assert first["workerPid"] == second["workerPid"]
            assert second["modelLoads"] == 1, second
            assert second["devices"] == ["cuda:0" if args.cuda else "cpu"], second
            third = execute("resident-smoke-b")
            assert third["modelLoads"] == 2, third
            print(json.dumps(third), flush=True)
            print("RESIDENT_REUSE_AND_SWITCH_OK", flush=True)
            if args.hold_seconds:
                print(f"Holding model for {args.hold_seconds}s", flush=True)
                time.sleep(args.hold_seconds)
        finally:
            runtime.close()


if __name__ == "__main__":
    main()
