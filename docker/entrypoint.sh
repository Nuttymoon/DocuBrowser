#!/usr/bin/env bash
# DocuBrowse container entrypoint.
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

export DOCUBROWSE_HEADLESS="${DOCUBROWSE_HEADLESS:-1}"
export DOCUBROWSE_PORT="${DOCUBROWSE_PORT:-8643}"
export DOCUBROWSE_DB="${DOCUBROWSE_DB:-/data/db/du-docs.db}"
export DOCUBROWSE_WORK_DIR="${DOCUBROWSE_WORK_DIR:-/data/db}"
export DOCUBROWSE_DOC_DIR="${DOCUBROWSE_DOC_DIR:-/data/docs}"
export OLLAMA_HOST="${OLLAMA_HOST:-http://ollama:11434}"

mkdir -p "$(dirname "$DOCUBROWSE_DB")" "$DOCUBROWSE_WORK_DIR"

cmd="${1:-serve}"
shift || true

case "$cmd" in
  serve)
    # Create an empty DB on first boot so doc_search.py can start.
    if [[ ! -f "$DOCUBROWSE_DB" ]]; then
      echo "==> Initializing empty database at $DOCUBROWSE_DB"
      python3 - <<PY
from docubrowse_db import ensure_db
ensure_db("${DOCUBROWSE_DB}")
print("Created ${DOCUBROWSE_DB}")
PY
    fi
    echo "==> Starting DocuBrowse on port ${DOCUBROWSE_PORT}"
    echo "    DB:     ${DOCUBROWSE_DB}"
    echo "    Docs:   ${DOCUBROWSE_DOC_DIR}"
    echo "    Ollama: ${OLLAMA_HOST}"
    exec python3 /app/doc_search.py "$DOCUBROWSE_DB" "$DOCUBROWSE_PORT"
    ;;
  scan|rescan|embed|status|purge)
    exec python3 /app/docubrowser.py "$cmd" "$@"
    ;;
  shell)
    exec bash "$@"
    ;;
  *)
    exec "$cmd" "$@"
    ;;
esac
