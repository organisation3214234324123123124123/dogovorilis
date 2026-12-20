# syntax=docker/dockerfile:1
FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev
ARG WITH_VOICE=0
RUN if [ "$WITH_VOICE" = 1 ]; then uv pip install -r requirements-voice.txt; fi

FROM python:3.12-slim
ARG APP_VERSION=dev
ARG WITH_VOICE=0
RUN if [ "$WITH_VOICE" = 1 ]; then apt-get update && apt-get install -y --no-install-recommends libgomp1; fi
ENV APP_VERSION=${APP_VERSION} \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
RUN useradd --system --create-home --uid 10001 app
WORKDIR /app
COPY --from=builder --chown=app:app /app /app
RUN chmod +x /app/entrypoint.sh
USER app
RUN mkdir -p /home/app/models
EXPOSE 8000
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

