from __future__ import annotations

import asyncio
import base64
import io
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from siglip_embedding_server.app import create_app
from siglip_embedding_server.config import Settings
from siglip_embedding_server.model import Embedding

HEIC_BYTES = base64.b64decode(
    "AAAAHGZ0eXBoZWljAAAAAG1pZjFoZWljbWlhZgAAAXxtZXRhAAAAAAAAACFoZGxyAAAAAAAAAABwaWN0"
    "AAAAAAAAAAAAAAAAAAAAACJpbG9jAAAAAERAAAEAAQAAAAABoAABAAAAAAAAACQAAAAjaWluZgAAAAAAAQAAAB"
    "VpbmZlAgAAAAABAABodmMxAAAAAA5waXRtAAAAAAABAAAA/GlwcnAAAADcaXBjbwAAAHVodmNDAQNwAAAAkA"
    "AAAAAAHvAA/P34+AAADwNgAAEAGEABDAH//wNwAAADAJAAAAMAAAMAHroCQGEAAQApQgEBA3AAAAMAkAAAAw"
    "AAAwAeoCCBBZbqrprm4CGgwIAAAAyAAAADAIRiAAEABkQBwXPBiQAAABNjb2xybmNseAABAA0ABoAAAAAUaXNw"
    "ZQAAAAAAAABAAAAAQAAAAChjbGFwAAAAAgAAAAEAAAACAAAAAf///8IAAAAC////wgAAAAIAAAAQcGl4aQAAAA"
    "ADCAgIAAAAGGlwbWEAAAAAAAAAAQABBYECAwWEAAAALG1kYXQAAAAgKAGvBBISzOD46cJoP/Es0ct5P2irK+NJ"
    "n3exGJKp/6A="
)


@dataclass
class FakeEmbedder:
    model_id: str = "siglip2-base-patch16-224"
    dimensions: int = 768

    def embed_texts(self, texts: Sequence[str]) -> list[Embedding]:
        return [
            Embedding(vector=[float(len(text)), 0.0], tokens=max(1, len(text.split())))
            for text in texts
        ]

    def embed_images(self, images: Sequence[Image.Image]) -> list[Embedding]:
        return [
            Embedding(vector=[float(image.width), float(image.height)], tokens=196)
            for image in images
        ]


def client(tmp_path: Path, **settings: Any) -> TestClient:
    resolved = Settings(model_dir=tmp_path, **settings)
    return TestClient(create_app(settings=resolved, embedder=FakeEmbedder()))


def data_url(data: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def error_code(response: Any) -> str:
    return str(response.json()["error"]["code"])


def test_models_lists_one_model(tmp_path: Path) -> None:
    response = client(tmp_path).get("/v1/models")
    assert response.status_code == 200
    payload = response.json()
    assert payload["object"] == "list"
    assert [entry["id"] for entry in payload["data"]] == ["siglip2-base-patch16-224"]


def test_healthz(tmp_path: Path) -> None:
    response = client(tmp_path).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "model": "siglip2-base-patch16-224"}


def test_text_embedding_response_shape(tmp_path: Path) -> None:
    response = client(tmp_path).post(
        "/v1/embeddings", json={"model": "custom-alias", "input": "two words"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["object"] == "list"
    assert payload["model"] == "custom-alias"
    assert payload["usage"] == {"prompt_tokens": 2, "total_tokens": 2}
    assert payload["data"] == [{"object": "embedding", "index": 0, "embedding": [9.0, 0.0]}]


def test_model_defaults_to_server_model(tmp_path: Path) -> None:
    response = client(tmp_path).post("/v1/embeddings", json={"input": "one"})
    assert response.json()["model"] == "siglip2-base-patch16-224"


def test_mixed_batch_preserves_order(tmp_path: Path, png_bytes: bytes) -> None:
    response = client(tmp_path).post(
        "/v1/embeddings",
        json={"input": ["abc", data_url(png_bytes), "de"]},
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert [entry["index"] for entry in data] == [0, 1, 2]
    assert data[0]["embedding"] == [3.0, 0.0]
    assert data[1]["embedding"] == [2.0, 3.0]
    assert data[2]["embedding"] == [2.0, 0.0]


def test_unsupported_image_type(tmp_path: Path, png_bytes: bytes) -> None:
    response = client(tmp_path).post(
        "/v1/embeddings", json={"input": data_url(png_bytes, mime="image/bmp")}
    )
    assert response.status_code == 415
    assert error_code(response) == "unsupported_image_type"


@pytest.mark.parametrize("mime", ["image/heic", "image/heif"])
def test_rejects_heic_heif_image_data_url(tmp_path: Path, mime: str) -> None:
    response = client(tmp_path).post(
        "/v1/embeddings", json={"input": data_url(HEIC_BYTES, mime=mime)}
    )
    assert response.status_code == 415
    assert error_code(response) == "unsupported_image_type"
    assert mime in response.json()["error"]["message"]


def test_invalid_base64(tmp_path: Path) -> None:
    response = client(tmp_path).post(
        "/v1/embeddings", json={"input": "data:image/png;base64,not base64!"}
    )
    assert response.status_code == 400


def test_undecodable_image(tmp_path: Path) -> None:
    response = client(tmp_path).post("/v1/embeddings", json={"input": data_url(b"not an image")})
    assert response.status_code == 400
    assert response.json()["error"]["type"] == "invalid_request_error"


def test_too_many_inputs(tmp_path: Path) -> None:
    response = client(tmp_path, max_batch=2).post("/v1/embeddings", json={"input": ["a", "b", "c"]})
    assert response.status_code == 400
    assert error_code(response) == "batch_too_large"


def test_empty_input(tmp_path: Path) -> None:
    response = client(tmp_path).post("/v1/embeddings", json={"input": []})
    assert response.status_code == 400


def test_non_string_input(tmp_path: Path) -> None:
    response = client(tmp_path).post("/v1/embeddings", json={"input": [1, 2]})
    assert response.status_code == 400


def test_invalid_json(tmp_path: Path) -> None:
    response = client(tmp_path).post(
        "/v1/embeddings",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert error_code(response) == "invalid_json"


def test_content_length_limit(tmp_path: Path) -> None:
    response = client(tmp_path, max_body_bytes=10).post(
        "/v1/embeddings", json={"input": "this body is longer than ten bytes"}
    )
    assert response.status_code == 413
    assert error_code(response) == "request_too_large"


def test_image_byte_limit(tmp_path: Path, png_bytes: bytes) -> None:
    response = client(tmp_path, max_image_bytes=10).post(
        "/v1/embeddings", json={"input": data_url(png_bytes)}
    )
    assert response.status_code == 413
    assert error_code(response) == "image_too_large"


def test_image_pixel_limit(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (100, 100)).save(buffer, format="PNG")
    response = client(tmp_path, max_image_pixels=100).post(
        "/v1/embeddings", json={"input": data_url(buffer.getvalue())}
    )
    assert response.status_code == 413
    assert error_code(response) == "image_too_large"


@pytest.mark.parametrize("value", [None, 17, {"text": "x"}])
def test_input_must_be_string_or_list(tmp_path: Path, value: object) -> None:
    response = client(tmp_path).post("/v1/embeddings", json={"input": value})
    assert response.status_code == 400


def _run_asgi_chunked_post(
    application: Any, chunks: list[bytes]
) -> tuple[int, dict[str, Any], int]:
    remaining = list(chunks)
    received = 0

    async def receive() -> dict[str, Any]:
        nonlocal received
        if remaining:
            received += 1
            chunk = remaining.pop(0)
            return {"type": "http.request", "body": chunk, "more_body": bool(remaining)}
        return {"type": "http.request", "body": b"", "more_body": False}

    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/v1/embeddings",
        "raw_path": b"/v1/embeddings",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 1234),
        "server": ("127.0.0.1", 8000),
    }
    asyncio.run(application(scope, receive, send))
    status = next(message["status"] for message in sent if message["type"] == "http.response.start")
    body = b"".join(
        message.get("body", b"") for message in sent if message["type"] == "http.response.body"
    )
    return status, json.loads(body), received


def test_chunked_body_limit_stops_reading_without_content_length(tmp_path: Path) -> None:
    application = create_app(
        settings=Settings(model_dir=tmp_path, max_body_bytes=32),
        embedder=FakeEmbedder(),
    )
    chunks = [b"x" * 20 for _ in range(10)]
    status, payload, received = _run_asgi_chunked_post(application, chunks)
    assert status == 413
    assert payload["error"]["code"] == "request_too_large"
    assert received == 2


def test_chunked_body_under_limit_is_accepted(tmp_path: Path) -> None:
    application = create_app(settings=Settings(model_dir=tmp_path), embedder=FakeEmbedder())
    chunks = [b'{"input":', b'"one two"}']
    status, payload, received = _run_asgi_chunked_post(application, chunks)
    assert status == 200
    assert payload["usage"]["prompt_tokens"] == 2
    assert received == 2
