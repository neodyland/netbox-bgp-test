#!/usr/bin/env bash
# Create .env from .env.example with freshly generated secrets.
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
    echo ".env already exists - leaving it untouched."
    exit 0
fi

cp .env.example .env

# Replace every placeholder with independent random values.
python3 - <<'PY'
import secrets
from pathlib import Path

path = Path(".env")
text = path.read_text()
for placeholder in ("__GENERATE_HEX_50__", "__GENERATE_HEX_24__"):
    while placeholder in text:
        size = 25 if "50" in placeholder else 12
        text = text.replace(placeholder, secrets.token_hex(size), 1)
path.write_text(text)
PY

chmod 600 .env
echo "Created .env with random NetBox/DB/Redis secrets."
echo "NetBox admin login: admin / $(grep '^NETBOX_ADMIN_PASSWORD=' .env | cut -d= -f2-)"
