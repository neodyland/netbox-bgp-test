#!/usr/bin/env bash
# Wait until the NetBox HTTP endpoint answers.
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
    set -a
    # shellcheck disable=SC1091
    . ./.env
    set +a
fi

url="${NETBOX_URL:-http://127.0.0.1:8000}"
deadline=$((SECONDS + 600))

printf 'Waiting for NetBox at %s ' "$url"
while (( SECONDS < deadline )); do
    if curl -fsS -o /dev/null "${url}/login/"; then
        echo " OK"
        exit 0
    fi
    printf '.'
    sleep 3
done

echo
echo "NetBox did not become ready in time. Check: docker compose logs netbox" >&2
exit 1
