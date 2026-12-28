# syntax=docker/dockerfile:1
#
# The knowledge-base image. It runs as two processes:
#
#   docker run knowledge-base api      answers questions
#   docker run knowledge-base worker   processes uploaded files
#
# The search and detection models are inside, so nothing is downloaded when it
# runs and file text never leaves the machine to be indexed.

ARG PYTHON_VERSION=3.12

# ---- build: the locked dependencies, the models and the package -------------
FROM python:${PYTHON_VERSION}-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first: this layer is reused until the lock file changes.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
# The model next: reused until the module that names it changes.
COPY src/knowledge_base/infra/embedding.py /tmp/model/embedding.py
RUN PYTHONPATH=/tmp/model .venv/bin/python -c "from embedding import Embedder; Embedder('/models')"
COPY README.md LICENSE ./
COPY src/ src/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

# ---- run: non-root, without pip ----------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS run
RUN pip uninstall --yes --root-user-action=ignore pip \
    && useradd --uid 65532 --no-create-home --shell /usr/sbin/nologin nonroot
WORKDIR /app
COPY --from=build /models /models
COPY --from=build /app/.venv .venv
# PROFILE (default local) picks resources/config/configuration-<profile>.yaml.
COPY resources/config/ resources/config/
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1
USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["python", "-m", "knowledge_base"]
CMD ["api"]
