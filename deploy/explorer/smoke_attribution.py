"""Offline Captum test using a tiny random model, never downloads weights."""

from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from transformers import GPT2Config, GPT2LMHeadModel, PreTrainedTokenizerFast

from SafeLens.attribution import attribute_response_token_input
from SafeLens.utils import HuggingFaceModelWrapper


def main():
    wrapper = HuggingFaceModelWrapper(name="gpt2", device="cpu")
    wrapper.model = GPT2LMHeadModel(
        GPT2Config(
            vocab_size=8,
            n_positions=16,
            n_embd=16,
            n_layer=2,
            n_head=2,
            bos_token_id=0,
            eos_token_id=0,
        )
    ).eval()
    wrapper.tokenizer = PreTrainedTokenizerFast(
        tokenizer_object=Tokenizer(WordLevel({"<unk>": 0, "hello": 1}, unk_token="<unk>")),
        unk_token="<unk>",
        pad_token="<unk>",
    )
    attribute_response_token_input(
        wrapper,
        "hello",
        response="hello",
        target_response_index=0,
        n_steps=4,
        internal_batch_size=1,
        baseline="pad_token",
        prepend_bos=False,
    )
    print("CAPTUM_ATTRIBUTION_OK")


if __name__ == "__main__":
    main()
