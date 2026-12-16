# Both phases start from this image. Harbor uploads tests only to the fresh verifier.
FROM node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS cli
RUN npm install -g @openai/codex@0.177.3 && test "$(codex --version)" = "codex-cli 0.177.3"

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
RUN apt-get update && apt-get install -y --no-install-recommends curl git procps ripgrep unzip \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir python-docx \
    'https://github.com/harveyai/harvey-labs/releases/download/v1.4.0/lab_core-1.4.0-py3-none-any.whl#sha256=11a49fc43257b489d67886344ae519b9e991c2197859d208d8974d90fb25eeda' \
    && sh "$(python -c 'import lab_core, pathlib; print(pathlib.Path(lab_core.__file__).parent / "sandbox/install_pandoc.sh")')"
COPY --from=cli /usr/local/bin/node /usr/local/bin/node
COPY --from=cli /usr/local/lib/node_modules/@openai /usr/local/lib/node_modules/@openai
RUN ln -s /usr/local/lib/node_modules/@openai/codex/bin/codex.js /usr/local/bin/codex \
    && useradd --create-home agent
WORKDIR /workspace
ENV WORKSPACE_DIR=/workspace DOCUMENTS_DIR=/workspace/documents OUTPUT_DIR=/workspace/output
RUN mkdir output scratch && chown agent:agent output scratch
COPY documents/ documents/
RUN chmod -R a=rX documents
