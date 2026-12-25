from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from PIL import Image

from .config import Settings
from .downloads import ensure_model_files
from .errors import RequestError
from .inputs import decode_data_url, decode_image, is_image_input, parse_inputs
from .model import Embedder, SiglipEmbedder

LOGGER = logging.getLogger(__name__)


async def read_bounded_body(request: Request, max_bytes: int) -> bytes:
    """Read a request body while stopping as soon as the byte limit is exceeded."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise RequestError(
                413,
                f"Request body exceeds the {max_bytes}-byte limit.",
                code="request_too_large",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def create_app(
    settings: Settings | None = None,
    embedder: Embedder | None = None,
) -> FastAPI:
    resolved = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if app.state.embedder is None:
            ensure_model_files(resolved.model_dir, allow_download=resolved.allow_download)
            app.state.embedder = SiglipEmbedder.from_directory(
                resolved.model_dir,
                threads=resolved.threads,
                model_id=resolved.model_id,
            )
        yield

    app = FastAPI(
        title="SigLIP embedding server",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.embedder = embedder

    @app.exception_handler(RequestError)
    async def request_error_handler(_request: Request, error: RequestError) -> JSONResponse:
        return JSONResponse(status_code=error.status_code, content=error.payload())

    @app.middleware("http")
    async def enforce_body_limit(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.method in {"POST", "PUT", "PATCH"}:
            raw_length = request.headers.get("content-length")
            if raw_length is not None:
                try:
                    length = int(raw_length)
                except ValueError:
                    error = RequestError(400, "Content-Length must be an integer.")
                    return JSONResponse(status_code=400, content=error.payload())
                if length > resolved.max_body_bytes:
                    error = RequestError(
                        413,
                        f"Request body is {length} bytes; the limit is {resolved.max_body_bytes}.",
                        code="request_too_large",
                    )
                    return JSONResponse(status_code=413, content=error.payload())
        return await call_next(request)

    @app.get("/healthz")
    async def healthz(request: Request) -> dict[str, str]:
        current: Embedder = request.app.state.embedder
        return {"status": "ok", "model": current.model_id}

    @app.get("/v1/models")
    async def list_models(request: Request) -> dict[str, Any]:
        current: Embedder = request.app.state.embedder
        return {
            "object": "list",
            "data": [
                {
                    "id": current.model_id,
                    "object": "model",
                    "created": 0,
                    "owned_by": "local",
                }
            ],
        }

    @app.post("/v1/embeddings")
    async def create_embeddings(request: Request) -> dict[str, Any]:
        current: Embedder = request.app.state.embedder
        raw = await read_bounded_body(request, resolved.max_body_bytes)
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise RequestError(
                400, "Request body must be valid JSON.", code="invalid_json"
            ) from error
        if not isinstance(payload, dict):
            raise RequestError(400, "Request body must be a JSON object.")

        model_value = payload.get("model")
        if model_value is not None and not isinstance(model_value, str):
            raise RequestError(400, "model must be a string.", param="model")
        model = model_value or current.model_id

        values = parse_inputs(payload.get("input"), max_batch=resolved.max_batch)
        images: list[Image.Image] = []
        texts: list[str] = []
        layout: list[tuple[str, int]] = []
        for value in values:
            if is_image_input(value):
                data = decode_data_url(value, max_bytes=resolved.max_image_bytes)
                images.append(decode_image(data, max_pixels=resolved.max_image_pixels))
                layout.append(("image", len(images) - 1))
            else:
                texts.append(value)
                layout.append(("text", len(texts) - 1))

        image_embeddings = current.embed_images(images) if images else []
        text_embeddings = current.embed_texts(texts) if texts else []
        ordered = [
            image_embeddings[index] if kind == "image" else text_embeddings[index]
            for kind, index in layout
        ]
        total_tokens = sum(item.tokens for item in ordered)
        LOGGER.info(
            "Embedded %d inputs (%d images, %d texts)",
            len(ordered),
            len(images),
            len(texts),
        )
        return {
            "object": "list",
            "data": [
                {"object": "embedding", "index": index, "embedding": item.vector}
                for index, item in enumerate(ordered)
            ],
            "model": model,
            "usage": {"prompt_tokens": total_tokens, "total_tokens": total_tokens},
        }

    return app
