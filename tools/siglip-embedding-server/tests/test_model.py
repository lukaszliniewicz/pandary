from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from siglip_embedding_server.model import (
    IMAGE_TOKENS,
    SiglipEmbedder,
    preprocess_image,
)


class FakeNode:
    def __init__(self, name: str) -> None:
        self.name = name


class FakeSession:
    def __init__(self, output: np.ndarray, input_names: tuple[str, ...]) -> None:
        self._output = output
        self._input_names = input_names
        self.feeds: dict[str, np.ndarray] | None = None

    def run(
        self, output_names: list[str] | None, input_feed: dict[str, np.ndarray]
    ) -> list[np.ndarray]:
        self.feeds = input_feed
        return [self._output]

    def get_inputs(self) -> list[FakeNode]:
        return [FakeNode(name) for name in self._input_names]

    def get_outputs(self) -> list[FakeNode]:
        return [FakeNode("pooler_output")]


class FakeEncoding:
    def __init__(self, ids: list[int]) -> None:
        self.ids = ids
        self.attention_mask = [1] * len(ids)


class FakeTokenizer:
    def __init__(self) -> None:
        self.seen: list[str] = []

    def encode_batch(self, inputs: list[str]) -> list[FakeEncoding]:
        self.seen.extend(inputs)
        return [FakeEncoding([1, 2]) for _ in inputs]


def embedder(
    vision_output: np.ndarray | None = None,
    text_output: np.ndarray | None = None,
    *,
    text_inputs: tuple[str, ...] = ("input_ids",),
) -> tuple[SiglipEmbedder, FakeSession, FakeSession, FakeTokenizer]:
    vision = FakeSession(
        vision_output if vision_output is not None else np.array([[0.0, 5.0]]),
        ("pixel_values",),
    )
    text = FakeSession(
        text_output if text_output is not None else np.array([[3.0, 4.0]]),
        text_inputs,
    )
    tokenizer = FakeTokenizer()
    return (
        SiglipEmbedder(vision, text, tokenizer, model_id="test-model"),
        vision,
        text,
        tokenizer,
    )


def test_preprocess_image_shape_and_scaling() -> None:
    white = preprocess_image(Image.new("RGB", (2, 2), (255, 255, 255)))
    black = preprocess_image(Image.new("RGB", (2, 2), (0, 0, 0)))
    assert white.shape == (3, 224, 224)
    assert np.allclose(white, 1.0)
    assert np.allclose(black, -1.0)


def test_embed_images_normalises_and_counts_tokens() -> None:
    model, vision, _text, _tokenizer = embedder()
    result = model.embed_images([Image.new("RGB", (2, 2))])
    assert result[0].vector == [0.0, 1.0]
    assert result[0].tokens == IMAGE_TOKENS
    assert vision.feeds is not None
    assert vision.feeds["pixel_values"].shape == (1, 3, 224, 224)


def test_embed_texts_lowercases_and_normalises() -> None:
    model, _vision, text, tokenizer = embedder()
    result = model.embed_texts(["Hello World"])
    assert tokenizer.seen == ["hello world"]
    assert result[0].vector == pytest.approx([0.6, 0.8])
    assert result[0].tokens == 2
    assert text.feeds is not None
    assert set(text.feeds) == {"input_ids"}


def test_attention_mask_is_sent_only_when_declared() -> None:
    model, _vision, text, _tokenizer = embedder(text_inputs=("input_ids", "attention_mask"))
    model.embed_texts(["one"])
    assert text.feeds is not None
    assert set(text.feeds) == {"input_ids", "attention_mask"}


def test_zero_vector_is_rejected() -> None:
    model, _vision, _text, _tokenizer = embedder(text_output=np.array([[0.0, 0.0]]))
    with pytest.raises(ValueError, match="zero-length"):
        model.embed_texts(["one"])


def test_missing_pooler_output_is_rejected() -> None:
    class NoPooler(FakeSession):
        def get_outputs(self) -> list[FakeNode]:
            return [FakeNode("last_hidden_state")]

    model = SiglipEmbedder(
        FakeSession(np.array([[1.0]]), ("pixel_values",)),
        NoPooler(np.array([[1.0]]), ("input_ids",)),
        FakeTokenizer(),
        model_id="test-model",
    )
    with pytest.raises(ValueError, match="pooler_output"):
        model.embed_texts(["one"])


def test_empty_inputs_return_no_embeddings() -> None:
    model, _vision, _text, _tokenizer = embedder()
    assert model.embed_texts([]) == []
    assert model.embed_images([]) == []
