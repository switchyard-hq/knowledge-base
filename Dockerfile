# syntax=docker/dockerfile:1
#
# The knowledge-base image. It runs as two processes:
#
#   docker run knowledge-base api      answers questions
#   docker run knowledge-base worker   processes uploaded files
#
# and one job: check-all has every file processed again.
#
# The search model is inside, so nothing is downloaded when it
# runs and file text never leaves the machine to be indexed.

ARG PYTHON_VERSION=3.12

# ---- build: the locked dependencies, the models and the package -------------
FROM python:${PYTHON_VERSION}-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first: this layer is reused until the lock file changes.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project --no-build
# The model next: reused until the module that names it changes.
COPY src/knowledge_base/infra/embedding.py /tmp/model/embedding.py
RUN PYTHONPATH=/tmp/model .venv/bin/python -c "from embedding import Embedder; Embedder('/models')"
COPY src/ src/
ENV PYTHONPATH=/app/src
RUN .venv/bin/python -m compileall -q src
# Leave out what is never loaded: phone area names, the descriptions of every
# AWS service but S3 and SQS, the model downloader's accelerator, setuptools,
# the model runtime's C library (Python has its own build of it), and the
# libraries' tests and C sources. Then prove that everything still loads.
RUN cd .venv/lib/python3.12/site-packages \
    && rm -rf phonenumbers/geodata hf_xet hf_xet-* setuptools setuptools-* \
        onnxruntime/capi/libonnxruntime.so* \
    && find botocore/data -mindepth 1 -maxdepth 1 -type d ! -name s3 ! -name sqs -exec rm -rf {} + \
    && find . -type d -name tests -prune -exec rm -rf {} + \
    && find . -type f \( -name '*.pyx' -o -name '*.pxd' -o -name '*.c' -o -name '*.cpp' -o -name '*.h' -o -name '*.hpp' -o -name '*.pyi' \) -delete \
    && chmod -R a+rX /models \
    && HF_HUB_OFFLINE=1 /app/.venv/bin/python -c "import boto3, knowledge_base.bootstrap as b; \
b.Embedder('/models').embed_question('ready?'); b.PersonalDataDetector([]).find('+1 212 555 0187'); \
[boto3.client(name, region_name='us-east-1') for name in ('s3', 'sqs')]"

# ---- run: non-root, without pip ----------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS run
RUN pip uninstall --yes --root-user-action=ignore pip \
    && useradd --uid 65532 --no-create-home --shell /usr/sbin/nologin nonroot
WORKDIR /app
COPY --from=build /models /models
COPY --from=build /app/.venv .venv
COPY --from=build /app/src src
# PROFILE (default local) picks resources/config/configuration-<profile>.yaml.
COPY resources/config/ resources/config/
ENV PATH=/app/.venv/bin:$PATH PYTHONPATH=/app/src PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1
USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["python", "-m", "knowledge_base"]
CMD ["api"]
