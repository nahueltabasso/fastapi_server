FROM python:3.14.10-slim-trixie as builder

ARG DEBIAN_FRONTEND=noninteractive

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/opt/project/server/.venv/bin:$PATH" \
    PYTHONPATH=/opt/project/server/src

WORKDIR /opt/project/server

RUN apt-get update \
    && apt-get install --no-install-recommends -y curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /usr/local/bin/uv

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

EXPOSE 8000


# Dev Stage
FROM builder as dev

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project
COPY . .
CMD ["uvicorn", "fastapi_base.main:create_app", "--factory", "--reload", "--host", "0.0.0.0"]


# Prod Stage
FROM builder as prod

RUN useradd --system --no-create-home --uid 10001 app
COPY . . 
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev
USER app
CMD ["uvicorn", "fastapi_base.main:create_app", "--factory", "--host", "0.0.0.0", "--workers", "1"]