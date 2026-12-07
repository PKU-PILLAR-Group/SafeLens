"""Load the same model and tokenizer that the resident prompt worker uses."""

import sys

from SafeLens.explorer_model import load_explorer_hf_model

if __name__ == "__main__":
    wrapper = load_explorer_hf_model(sys.argv[1])
    if wrapper.tokenizer is None:
        raise RuntimeError("The selected model's tokenizer could not be loaded")
