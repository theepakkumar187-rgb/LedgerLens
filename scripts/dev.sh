#!/usr/bin/env bash
# `make dev`: API (reload), worker and web together. Ctrl+C stops all three.
#
# If the API port is taken (another app on 8000 is common), the next free port up to +20 is used
# and the web proxy and mock sign-in follow it. Vite picks the next free web port by itself
# (it prints the URL); the API accepts any loopback origin in local mode.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-5173}"
UV="${UV:-uv}"
PNPM="${PNPM:-pnpm}"

in_use() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

requested="$API_PORT"
for _ in $(seq 0 20); do
  in_use "$API_PORT" || break
  API_PORT=$((API_PORT + 1))
done
if in_use "$API_PORT"; then
  echo "No free API port between $requested and $API_PORT; set API_PORT=... and retry." >&2
  exit 1
fi
[[ "$API_PORT" != "$requested" ]] && echo "Port $requested is in use; the API uses $API_PORT."

api_env=()
web_env=(API_PROXY_TARGET="http://127.0.0.1:$API_PORT")
if [[ "$API_PORT" != "8000" ]]; then
  api_env=(OIDC_ISSUER="http://localhost:$API_PORT/mock-oidc" API_BASE_URL="http://localhost:$API_PORT")
  web_env+=(VITE_OIDC_AUTHORITY="http://localhost:$API_PORT/mock-oidc")
fi

"$ROOT/scripts/env_check.sh"
echo "API    http://localhost:$API_PORT   (health /health/ready, docs /api/v1/docs)"
echo "Web    http://localhost:$WEB_PORT   (if taken, Vite uses the next free port and prints it)"
echo "Sign in as admin, owner.it, finance, viewer.it or viewer.ops. Ctrl+C stops everything."

trap 'trap - INT TERM EXIT; kill 0 2>/dev/null' INT TERM EXIT
(cd "$ROOT/backend" && env ${api_env[@]+"${api_env[@]}"} "$UV" run uvicorn ledgerlens.api.app:app \
  --reload --host 127.0.0.1 --port "$API_PORT") &
(cd "$ROOT/backend" && "$UV" run python -m ledgerlens.worker) &
(cd "$ROOT/web" && env ${web_env[@]+"${web_env[@]}"} "$PNPM" dev --port "$WEB_PORT") &
wait
