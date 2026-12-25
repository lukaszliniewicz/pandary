FROM ghcr.io/astral-sh/uv:0.11.29@sha256:eb2843a1e56fd9e30c7276ce1a52cba86e64c7b385f5e3279a0e08e02dd058fc AS uv
FROM python:3.14-slim@sha256:a7fb1e634c4a578f9e0bd6327f11a3cde11b7a9395f48e24360c0988bcc5c2bc

COPY --from=uv /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

RUN apt-get update \
    && apt-get install --no-install-recommends -y ffmpeg tzdata \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10001 pandary \
    && useradd --uid 10001 --gid pandary --create-home pandary

COPY pyproject.toml uv.lock README.md .python-version ./
COPY packages/printer-catalog ./packages/printer-catalog
COPY services/api ./services/api
COPY --chmod=0755 infra/docker/pandary-drop-privileges /usr/local/bin/pandary-drop-privileges
COPY --chmod=0755 infra/docker/pandary-container-entrypoint /usr/local/bin/pandary-container-entrypoint

RUN uv sync --locked --no-dev --all-packages \
    && mkdir -p /var/lib/pandary/media \
    && chown -R pandary:pandary /app /var/lib/pandary

USER pandary

EXPOSE 8000

CMD ["uvicorn", "pandary.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--timeout-graceful-shutdown", "20"]
