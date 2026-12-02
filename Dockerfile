FROM python:3.12-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN groupadd --gid 10001 lernnest \
    && useradd --uid 10001 --gid 10001 --create-home lernnest \
    && install -d -o lernnest -g lernnest -m 0700 /data

FROM base AS dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM dependencies AS provider-base
RUN install -d -o lernnest -g lernnest -m 0700 /cli-auth
COPY scripts/install-cli.py /tmp/install-cli.py
COPY --chown=10001:10001 lernnest/__init__.py lernnest/schema.py lernnest/provider.py lernnest/provider_login.py lernnest/archive.py lernnest/material.py ./lernnest/
EXPOSE 8000
CMD ["uvicorn", "lernnest.provider:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM provider-base AS provider-codex
RUN python /tmp/install-cli.py codex
ENV CODEX_HOME=/cli-auth PATH=/opt/lernnest-cli/bin:/opt/lernnest-cli/codex-path:$PATH
USER 10001:10001

FROM provider-base AS provider-claude
RUN python /tmp/install-cli.py claude
ENV CLAUDE_CONFIG_DIR=/cli-auth PATH=/opt/lernnest-cli/bin:$PATH
USER 10001:10001

FROM dependencies AS web
COPY --chown=10001:10001 lernnest ./lernnest
ENV DATA_DIR=/data
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "lernnest.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
