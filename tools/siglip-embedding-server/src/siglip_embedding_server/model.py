from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import onnxruntime as ort
from PIL import Image
from tokenizers import Padding, Tokenizer, Truncation

MAX_TEXT_TOKENS = 64
IMAGE_SIZE = 224
IMAGE_MEAN = 0.5
IMAGE_STD = 0.5
PATCH_SIZE = 16
# 224 / 16 = 14 patches per side, reported as prompt tokens for one image.
IMAGE_TOKENS = (IMAGE_SIZE // PATCH_SIZE) ** 2
DIMENSIONS = 768


class NodeArg(Protocol):
    @property
    def name(self) -> str: ...


class InferenceSession(Protocol):
    def run(
        self,
        output_names: list[str] | None,
        input_feed: dict[str, np.ndarray],
    ) -> Sequence[object]: ...

    def get_inputs(self) -> Sequence[NodeArg]: ...

    def get_outputs(self) -> Sequence[NodeArg]: ...


class Encoding(Protocol):
    @property
    def ids(self) -> list[int]: ...

    @property
    def attention_mask(self) -> list[int]: ...


class TextTokenizer(Protocol):
    def encode_batch(self, inputs: list[str]) -> Sequence[Encoding]: ...


@dataclass(frozen=True, slots=True)
class Embedding:
    vector: list[float]
    tokens: int


class Embedder(Protocol):
    model_id: str
    dimensions: int

    def embed_texts(self, texts: Sequence[str]) -> list[Embedding]: ...

    def embed_images(self, images: Sequence[Image.Image]) -> list[Embedding]: ...


def preprocess_image(image: Image.Image) -> np.ndarray:
    """RGB, 224x224 bilinear, rescaled to [0, 1] and normalised with mean=std=0.5."""
    resized = image.convert("RGB").resize((IMAGE_SIZE, IMAGE_SIZE), Image.Resampling.BILINEAR)
    array = np.asarray(resized, dtype=np.float32) / 255.0
    normalised = (array - IMAGE_MEAN) / IMAGE_STD
    return np.transpose(normalised, (2, 0, 1))


def _padding_id(model_dir: Path, raw_tokenizer: dict[str, Any]) -> int:
    config = json.loads((model_dir / "tokenizer_config.json").read_text(encoding="utf-8"))
    configured = config.get("pad_token_id")
    if isinstance(configured, int):
        return configured
    pad_token = config.get("pad_token")
    model = raw_tokenizer.get("model")
    vocab = model.get("vocab") if isinstance(model, dict) else None
    if isinstance(pad_token, str) and isinstance(vocab, dict):
        value = vocab.get(pad_token)
        if isinstance(value, int):
            return value
    return 0


def load_tokenizer(model_dir: Path) -> TextTokenizer:
    raw = json.loads((model_dir / "tokenizer.json").read_text(encoding="utf-8"))
    tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    tokenizer.truncation = Truncation(max_length=MAX_TEXT_TOKENS)
    tokenizer.padding = Padding(length=MAX_TEXT_TOKENS, pad_id=_padding_id(model_dir, raw))
    return tokenizer.compile()


class SiglipEmbedder:
    model_id: str
    dimensions = DIMENSIONS

    def __init__(
        self,
        vision_session: InferenceSession,
        text_session: InferenceSession,
        tokenizer: TextTokenizer,
        *,
        model_id: str,
    ) -> None:
        self._vision = vision_session
        self._text = text_session
        self._tokenizer = tokenizer
        self.model_id = model_id

    @classmethod
    def from_directory(
        cls,
        model_dir: Path,
        *,
        threads: int,
        model_id: str,
    ) -> SiglipEmbedder:
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        providers = ["CPUExecutionProvider"]
        vision = ort.InferenceSession(
            str(model_dir / "onnx" / "vision_model.onnx"),
            sess_options=options,
            providers=providers,
        )
        text = ort.InferenceSession(
            str(model_dir / "onnx" / "text_model.onnx"),
            sess_options=options,
            providers=providers,
        )
        return cls(vision, text, load_tokenizer(model_dir), model_id=model_id)

    def embed_images(self, images: Sequence[Image.Image]) -> list[Embedding]:
        if not images:
            return []
        batch = np.stack([preprocess_image(image) for image in images])
        pooled = self._pooled(self._run(self._vision, {"pixel_values": batch}))
        return [
            Embedding(vector=vector.tolist(), tokens=IMAGE_TOKENS)
            for vector in self._normalise(pooled)
        ]

    def embed_texts(self, texts: Sequence[str]) -> list[Embedding]:
        if not texts:
            return []
        encodings = self._tokenizer.encode_batch([text.lower() for text in texts])
        feeds: dict[str, np.ndarray] = {
            "input_ids": np.array([encoding.ids for encoding in encodings], dtype=np.int64)
        }
        input_names = {node.name for node in self._text.get_inputs()}
        if "attention_mask" in input_names:
            feeds["attention_mask"] = np.array(
                [encoding.attention_mask for encoding in encodings], dtype=np.int64
            )
        pooled = self._pooled(self._run(self._text, feeds))
        return [
            Embedding(
                vector=vector.tolist(),
                tokens=min(sum(encoding.attention_mask), MAX_TEXT_TOKENS),
            )
            for vector, encoding in zip(self._normalise(pooled), encodings, strict=True)
        ]

    @staticmethod
    def _run(session: InferenceSession, feeds: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        names = [node.name for node in session.get_outputs()]
        values = session.run(None, feeds)
        return {name: np.asarray(value) for name, value in zip(names, values, strict=True)}

    @staticmethod
    def _pooled(outputs: dict[str, np.ndarray]) -> np.ndarray:
        value = outputs.get("pooler_output")
        if value is None:
            raise ValueError("The ONNX graph did not return pooler_output")
        pooled = np.asarray(value, dtype=np.float32)
        if pooled.ndim != 2:
            raise ValueError(f"pooler_output must be 2-D, got shape {pooled.shape}")
        return pooled

    @staticmethod
    def _normalise(vectors: np.ndarray) -> np.ndarray:
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if np.any(norms == 0):
            raise ValueError("The model returned a zero-length embedding")
        return np.asarray(vectors / norms, dtype=np.float32)
