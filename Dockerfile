FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /opt/verifier

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir . \
    && groupadd --gid 1001 verifier \
    && useradd --uid 1001 --gid 1001 --create-home --shell /usr/sbin/nologin verifier

USER 1001:1001
ENTRYPOINT ["architecture-verifier-action"]
