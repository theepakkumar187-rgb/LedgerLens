# Workspace-local toolchain environment. Source it from the repo root or anywhere:
#   source scripts/dev_env.sh
# Everything (uv, Python 3.12, Node 22, pnpm, Postgres, caches) lives in the gitignored .local/
# folder, so nothing is written to $HOME. The Makefile sets the same variables automatically.

if [ -n "${BASH_SOURCE:-}" ]; then
  _ll_src="${BASH_SOURCE[0]}"
elif [ -n "${ZSH_VERSION:-}" ]; then
  # shellcheck disable=SC2296
  _ll_src="${(%):-%x}"
else
  _ll_src="$0"
fi
LEDGERLENS_ROOT="$(cd "$(dirname "$_ll_src")/.." && pwd)"
unset _ll_src
export LEDGERLENS_ROOT

_ll_local="$LEDGERLENS_ROOT/.local"
mkdir -p "$_ll_local/tmp" "$_ll_local/bin"

export PATH="$_ll_local/bin:$_ll_local/node/bin:$_ll_local/pg/bin:$PATH"
export TMPDIR="$_ll_local/tmp"
export UV_CACHE_DIR="$_ll_local/cache/uv"
export UV_PYTHON_INSTALL_DIR="$_ll_local/python"
export XDG_CONFIG_HOME="$_ll_local/config"
export XDG_DATA_HOME="$_ll_local/share"
export XDG_CACHE_HOME="$_ll_local/cache"
export COREPACK_HOME="$_ll_local/corepack"
export COREPACK_ENABLE_DOWNLOAD_PROMPT=0
export XDG_STATE_HOME="$_ll_local/state"
export npm_config_cache="$_ll_local/cache/npm"
export npm_config_store_dir="$_ll_local/pnpm-store"
export PNPM_HOME="$_ll_local/pnpm-home"
export PLAYWRIGHT_BROWSERS_PATH="$_ll_local/ms-playwright"
export SSL_CERT_FILE="${SSL_CERT_FILE:-/etc/ssl/cert.pem}"
export NODE_EXTRA_CA_CERTS="${NODE_EXTRA_CA_CERTS:-/etc/ssl/cert.pem}"
unset _ll_local
