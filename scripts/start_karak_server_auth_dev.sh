#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

export AUTH_JWT_ALGORITHM="${AUTH_JWT_ALGORITHM:-HS256}"
export AUTH_JWT_SECRET="${AUTH_JWT_SECRET:-shmc-local-dev-jwt-secret-not-for-production}"
export AUTH_ISSUER="${AUTH_ISSUER:-shmc-local-dev}"
export AUTH_AUDIENCE="${AUTH_AUDIENCE:-shmc-api}"

PYTHON_BIN="${KARAK_PYTHON:-$PROJECT_ROOT/.venv/bin/python}"
if [[ -z "${KARAK_LOCAL_DEV_JWT:-}" ]]; then
    export KARAK_LOCAL_DEV_JWT="$("$PYTHON_BIN" -c 'from app.core.local_dev_auth import ensure_local_dev_jwt; print(ensure_local_dev_jwt())')"
fi

echo "Karak API auth is enabled."
echo "Local registered-user JWT is available to Karak browser pages."
echo "Generate an admin token manually with:"
echo "  python -m shmc_auth_client.local_jwt --project KARAK --admin"

exec "$PROJECT_ROOT/scripts/start_karak_server.sh" "$@"
