FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

# NOTE: for real execution, install the official Antigravity CLI in the
# image (or mount it) and authenticate it once, per Google's docs:
#   curl -fsSL https://antigravity.google/cli/install.sh | bash
# The gateway never handles Antigravity credentials itself.

RUN useradd --create-home gateway \
    && mkdir -p /app/data \
    && chown -R gateway:gateway /app
USER gateway

EXPOSE 8765
CMD ["agw-server", "--host", "0.0.0.0", "--port", "8765", "--config", "/app/config.yaml"]
