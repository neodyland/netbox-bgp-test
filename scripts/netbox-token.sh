#!/usr/bin/env bash
# Ensure .env contains a valid NetBox v2 API token.
#
# - If NETBOX_TOKEN is already present and works, do nothing.
# - If it is missing or rejected (e.g. after 'make clean'), create a new token.
# - Force rotation with: FORCE=1 make token
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
    echo ".env not found - run 'make init' first." >&2
    exit 1
fi

set -a
# shellcheck disable=SC1091
. ./.env
set +a
url="${NETBOX_URL:-http://127.0.0.1:8000}"
existing="$(grep -E '^NETBOX_TOKEN=' .env | cut -d= -f2- || true)"

if [[ -n "${existing}" && "${FORCE:-0}" != "1" ]]; then
    code="$(curl -sS -o /dev/null -w '%{http_code}' \
        -H "Authorization: Bearer ${existing}" "${url}/api/" 2>/dev/null || true)"
    if [[ "${code}" == "200" ]]; then
        echo "Existing NetBox API token is valid - keeping it."
        exit 0
    fi
    echo "Existing NetBox API token is not valid; creating a new one."
fi

token_line="$(
    docker compose exec -T netbox \
        /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell -c '
from django.contrib.auth import get_user_model
from users.models import Token

user = get_user_model().objects.get(username="admin")
Token.objects.filter(user=user, description="lab-automation").delete()
token = Token(user=user, description="lab-automation")
token.save()
print(f"NETBOX_TOKEN=nbt_{token.key}.{token.token}")
' 2>/dev/null | tr -d '\r' | grep '^NETBOX_TOKEN=' | tail -n 1
)"

if [[ -z "${token_line}" ]]; then
    echo "Failed to create a NetBox API token." >&2
    exit 1
fi

if grep -q '^NETBOX_TOKEN=' .env; then
    sed -i "s|^NETBOX_TOKEN=.*|${token_line}|" .env
else
    printf '\n%s\n' "${token_line}" >>.env
fi

echo "NetBox API token written to .env (NETBOX_TOKEN)."
