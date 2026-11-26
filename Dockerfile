FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /usr/local/bin/uv
ARG SERVICE
ENV SERVICE=$SERVICE PYTHONPATH=/app/shared:/app/services/$SERVICE PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY shared ./shared
COPY services/$SERVICE ./services/$SERVICE
# The largest legal WebSocket message is 1280 bytes. uvicorn's defaults, 16 MiB and compressed, let an unknown caller fill memory.
CMD exec .venv/bin/uvicorn $(echo $SERVICE | tr - _):app --host 0.0.0.0 --port ${PORT:-8080} --ws-max-size 4096 --ws-per-message-deflate false
