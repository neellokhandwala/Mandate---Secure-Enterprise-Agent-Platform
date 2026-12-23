# One image definition for every Python service; PACKAGE selects the uv workspace member.
FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    HF_HOME=/models \
    PATH=/app/.venv/bin:$PATH

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages packages
COPY services services

ARG PACKAGE
RUN uv sync --frozen --no-dev --package ${PACKAGE}

# Pre-download the local embedding model into the image (agent-api only) so runtime needs no internet.
ARG PRELOAD_MODEL=""
COPY .env.example .env.example
RUN if [ -n "$PRELOAD_MODEL" ]; then \
      EMBEDDING_MODEL="$PRELOAD_MODEL" python -c "from agent_api.rag.embed import get_embedder; get_embedder().embed_query('warmup')"; \
    fi

COPY alembic.ini ./
COPY migrations migrations
COPY scripts scripts
COPY config config
COPY eval eval

RUN useradd --create-home --uid 10001 mandate && chown -R mandate /app /models 2>/dev/null || true
USER mandate
