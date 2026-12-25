# Pandary contracts

The checked-in OpenAPI document is generated from the FastAPI application. The Web
and Android clients currently use handwritten/adapted contracts backed by server and
client contract tests; generated clients remain a possible later consolidation.

Prerequisites: Python 3.14 and the locked workspace dependencies installed with
`uv sync --locked --all-packages` from the repository root.

Regenerate it from the repository root:

    uv run --locked --all-packages python scripts/export_openapi.py

`sh scripts/verify.sh`, which a release also runs, fails when a server contract change is not
accompanied by the updated document.
