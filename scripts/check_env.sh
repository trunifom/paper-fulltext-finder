#!/usr/bin/env bash
set -Eeuo pipefail

echo "=== Umgebungscheck fulltext-retriever ==="
echo "Datum      : $(date '+%Y-%m-%d %H:%M:%S')"
echo "OS         : $(uname -s)"
echo "Bash       : ${BASH_VERSION:-unbekannt}"

for tool in python3 python py uv git qpdf tesseract; do
    if command -v "${tool}" >/dev/null 2>&1; then
        printf '  [OK]   %-10s -> %s\n' "${tool}" "$(command -v "${tool}")"
    else
        printf '  [MISS] %-10s\n' "${tool}"
    fi
done

if [[ -f ".env" ]]; then
    echo "  [OK]   .env vorhanden"
else
    echo "  [WARN] .env fehlt (cp .env.example .env)"
fi

if [[ -f "config/settings.toml" ]]; then
    echo "  [OK]   config/settings.toml vorhanden"
else
    echo "  [WARN] config/settings.toml fehlt (cp config/settings.example.toml config/settings.toml)"
fi

echo "=== Ende ==="
