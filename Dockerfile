# DocuBrowse FOSS — container image (search API + CLI tools).
#
# Ollama is expected as a separate service (see docker-compose.example.yml).
# Default security remains loopback-only unless DOCUBROWSE_TRUSTED_CIDRS is set.
#
# Build:
#   docker build -t docubrowse:local .
#
# SPDX-License-Identifier: GPL-3.0-or-later

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DOCUBROWSE_HEADLESS=1 \
    DOCUBROWSE_PORT=8643 \
    DOCUBROWSE_DB=/data/db/du-docs.db \
    DOCUBROWSE_WORK_DIR=/data/db \
    DOCUBROWSE_DOC_DIR=/data/docs \
    OLLAMA_HOST=http://ollama:11434

# Calibre is large; install only the CLI tools used for ebook extraction.
# libvisio-tools (vsd2xml) is optional — omit to keep the image smaller.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        calibre \
        curl \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /data/db /data/docs \
    && useradd --system --create-home --home-dir /home/docubrowse --shell /usr/sbin/nologin docubrowse \
    && chown -R docubrowse:docubrowse /app /data

COPY docker/entrypoint.sh /entrypoint.sh
COPY docker/docubrowser /usr/local/bin/docubrowser
RUN chmod 755 /entrypoint.sh /usr/local/bin/docubrowser

USER docubrowse
EXPOSE 8643

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${DOCUBROWSE_PORT}/api/status" || exit 1

ENTRYPOINT ["/entrypoint.sh"]
CMD ["serve"]
