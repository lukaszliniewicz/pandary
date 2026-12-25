# SigLIP embedding server

A small OpenAI-compatible embedding server for SigLIP 2 base, used by Pandary as a
local text-and-image embedding endpoint. It serves the ONNX export from
[onnx-community/siglip2-base-patch16-224-ONNX](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX)
(Apache-2.0) with onnxruntime.

## Endpoints

- `GET /healthz` returns `{"status": "ok", "model": ...}`.
- `GET /v1/models` lists the one configured model id.
- `POST /v1/embeddings` accepts `{"model": ..., "input": ...}` where `input` is a
  string or a list of up to 32 strings. A string starting with `data:image/` is a
  base64 image data URL (PNG, JPEG, WebP, GIF or AVIF, all decoded by Pillow);
  anything else is text. HEIC/HEIF data URLs return 415 until a decoder whose
  licence is decided later is added. The response is the OpenAI embedding envelope
  with 768-dimensional L2-normalised vectors.

Images are decoded in memory, never written to disk, and never logged.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `SIGLIP_MODEL_DIR` | `/models` | Mounted directory holding (or receiving) the model files |
| `SIGLIP_MODEL_ID` | `siglip2-base-patch16-224` | Model id reported by `/v1/models` |
| `SIGLIP_THREADS` | `4` | onnxruntime intra-op threads |
| `SIGLIP_HOST` | `0.0.0.0` | Bind address |
| `SIGLIP_PORT` | `8090` | Bind port |
| `SIGLIP_MAX_BATCH` | `32` | Maximum inputs per request |
| `SIGLIP_MAX_BODY_BYTES` | `33554432` | Maximum request body |
| `SIGLIP_MAX_IMAGE_BYTES` | `10485760` | Maximum decoded image size |
| `SIGLIP_MAX_IMAGE_PIXELS` | `40000000` | Maximum decoded image area |
| `SIGLIP_ALLOW_DOWNLOAD` | `1` | Set `0` to require pre-provisioned model files |

## Model files

The model is not baked into the image. On first start the server downloads the
pinned revision into `SIGLIP_MODEL_DIR` and verifies every file against the
SHA-256 pins in `src/siglip_embedding_server/downloads.py`. A partial `.part`
download resumes with an HTTP Range request where supported and stays on disk
across network errors; files retry with backoff before failing. A present file that
does not match a pin is never replaced: the server fails closed. For an offline
install, pre-provision the directory and set `SIGLIP_ALLOW_DOWNLOAD=0`.

Pinned revision: `dedd1e35000301332db9d8d769b3c0f9d5af72ad`.

## Build and run

```sh
docker build -t pandary-siglip-embedding .
docker run -d --name pandary-siglip-embedding --restart unless-stopped \
  -p 172.17.0.1:8090:8090 -v pandary-siglip-models:/models \
  pandary-siglip-embedding
```

That address lets containers on the same Linux host reach the server through
`host.docker.internal`. For Docker Desktop, a different bridge address or a client
outside Docker, see
[SigLIP 2 base with the bundled server](../../docs/model-providers.md#siglip-2-base-with-the-bundled-server).

## Development

```sh
uv sync --locked
uv run pytest
uv run ruff check .
uv run mypy
uv run basedpyright
```
