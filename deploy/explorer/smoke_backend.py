"""Offline model/hooks test; --cuda additionally exercises the allocated GPU."""

import argparse

import torch
from transformers import GPT2Config, GPT2LMHeadModel

from SafeLens.steering import ContrastiveSteeringVector
from SafeLens.utils.model_wrapper import HuggingFaceModelWrapper


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cuda", action="store_true")
    args = parser.parse_args()
    device = "cuda" if args.cuda else "cpu"
    print(f"torch={torch.__version__} CUDA runtime={torch.version.cuda} device={device}")
    if args.cuda:
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA unavailable in this job")
        print("GPU:", torch.cuda.get_device_name(0))
    model = (
        GPT2LMHeadModel(GPT2Config(vocab_size=64, n_positions=32, n_embd=16, n_layer=2, n_head=2))
        .to(device)
        .eval()
    )
    wrapper = HuggingFaceModelWrapper(name="gpt2", device=device)
    wrapper.model = model
    tokens = torch.tensor([[1, 2, 3, 4]], device=device)
    with torch.no_grad():
        _, cache = wrapper.run_with_cache(
            {"input_ids": tokens}, layers=["blocks.0.hook_resid_post"]
        )
        activation = cache["blocks.0.hook_resid_post"]
        assert tuple(activation.shape) == (1, 4, 16)
        baseline = model(tokens).logits
        direction = ContrastiveSteeringVector(
            layer="blocks.0.hook_resid_post", vector=torch.arange(16, device=device).float() / 16
        )
        handle = direction.apply(wrapper)
        try:
            steered = model(tokens).logits
        finally:
            handle.remove()
        assert torch.isfinite(steered).all()
        assert not torch.allclose(baseline, steered)
    print("OFFLINE_MODEL_HOOK_STEERING_OK")


if __name__ == "__main__":
    main()
