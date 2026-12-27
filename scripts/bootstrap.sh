#!/usr/bin/env bash
# One-time developer toolchain setup for macOS (Apple Silicon or Intel), no Homebrew required.
#
# Installs everything inside the gitignored .local/ folder of this repository (nothing is
# written to $HOME), using the environment from scripts/dev_env.sh:
#   - uv (Astral installer) in .local/bin and a uv-managed Python 3.12 in .local/python
#   - Node.js 22 (official tarball, SHA-256 verified) in .local/node
#   - pnpm via corepack (version pinned in web/package.json "packageManager") in .local/bin
#   - Postgres 16 + pgvector ONLY if Docker is not usable (pgserver wheel, linked to .local/pg)
# Then installs project dependencies (uv sync, pnpm install), Playwright Chromium into
# .local/ms-playwright, and copies .env.example to .env.
#
# Re-running is safe: finished steps are skipped. Needs outbound HTTPS to astral.sh,
# github.com, pypi.org, files.pythonhosted.org, nodejs.org and registry.npmjs.org.
#
# Usage: scripts/bootstrap.sh [--skip-playwright] [--local-postgres]

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/dev_env.sh
source "$ROOT/scripts/dev_env.sh"

LOCAL="$ROOT/.local"
NODE_MAJOR=22
NODE_HOME="$LOCAL/node"
SKIP_PLAYWRIGHT=0
FORCE_LOCAL_PG=0

for arg in "$@"; do
  case "$arg" in
    --skip-playwright) SKIP_PLAYWRIGHT=1 ;;
    --local-postgres) FORCE_LOCAL_PG=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
fail() { printf '\033[1;31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }

[[ "$(uname -s)" == "Darwin" ]] || echo "Note: written for macOS; continuing anyway."

case "$(uname -m)" in
  arm64) NODE_ARCH="darwin-arm64" ;;
  x86_64) NODE_ARCH="darwin-x64" ;;
  *) fail "Unsupported CPU architecture $(uname -m)" ;;
esac

mkdir -p "$LOCAL/bin" "$LOCAL/downloads" "$LOCAL/tmp"

log "Checking network access"
for url in https://pypi.org/simple/ https://registry.npmjs.org/ https://nodejs.org/dist/ https://astral.sh/uv/install.sh; do
  if ! curl -fsSI -m 15 "$url" >/dev/null; then
    fail "Cannot reach $url. Check your network or proxy settings, then re-run."
  fi
done

# ---------------------------------------------------------------- uv + Python 3.12
log "uv and Python 3.12"
if [[ ! -x "$LOCAL/bin/uv" ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$LOCAL/bin" UV_NO_MODIFY_PATH=1 sh
fi
"$LOCAL/bin/uv" --version
"$LOCAL/bin/uv" python install 3.12

# ---------------------------------------------------------------- Node 22 + pnpm
log "Node.js $NODE_MAJOR"
if [[ -x "$NODE_HOME/bin/node" ]] \
  && [[ "$("$NODE_HOME/bin/node" -p 'process.versions.node.split(".")[0]')" == "$NODE_MAJOR" ]]; then
  echo "Using $NODE_HOME ($("$NODE_HOME/bin/node" -v))"
else
  base="https://nodejs.org/dist/latest-v${NODE_MAJOR}.x"
  sums="$(curl -fsSL "$base/SHASUMS256.txt")"
  file="$(printf '%s\n' "$sums" | awk -v a="$NODE_ARCH" '$2 ~ ("node-v.*-" a ".tar.gz$") {print $2; exit}')"
  expected="$(printf '%s\n' "$sums" | awk -v f="$file" '$2 == f {print $1}')"
  [[ -n "$file" && -n "$expected" ]] || fail "Could not find a Node $NODE_MAJOR tarball for $NODE_ARCH"
  curl -fSL "$base/$file" -o "$LOCAL/downloads/$file"
  actual="$(shasum -a 256 "$LOCAL/downloads/$file" | awk '{print $1}')"
  [[ "$actual" == "$expected" ]] || fail "Checksum mismatch for $file"
  rm -rf "$NODE_HOME"
  mkdir -p "$NODE_HOME"
  tar -xzf "$LOCAL/downloads/$file" -C "$NODE_HOME" --strip-components=1
  echo "Installed Node $("$NODE_HOME/bin/node" -v) in $NODE_HOME"
fi

log "pnpm (corepack)"
if [[ ! -x "$LOCAL/bin/pnpm" ]]; then
  "$NODE_HOME/bin/corepack" enable --install-directory "$LOCAL/bin" pnpm
fi
(cd "$ROOT/web" && pnpm --version)

# ---------------------------------------------------------------- Postgres
docker_bin="$(command -v docker 2>/dev/null || true)"
[[ -z "$docker_bin" && -x /Applications/Docker.app/Contents/Resources/bin/docker ]] \
  && docker_bin=/Applications/Docker.app/Contents/Resources/bin/docker
if [[ "$FORCE_LOCAL_PG" == 0 && -n "$docker_bin" ]] && "$docker_bin" info >/dev/null 2>&1; then
  log "Docker is available: Postgres, MinIO and Mailpit will run via 'make up'"
else
  log "Postgres 16 + pgvector without Docker (pgserver wheel)"
  pg_venv="$LOCAL/pgserver-venv"
  [[ -x "$pg_venv/bin/python" ]] || uv venv --python 3.12 "$pg_venv"
  uv pip install --python "$pg_venv/bin/python" "pgserver>=0.1.4"
  pg_root="$("$pg_venv/bin/python" -c 'import pathlib, pgserver; print(pathlib.Path(pgserver.__file__).parent / "pginstall")')"
  [[ -x "$pg_root/bin/pg_ctl" ]] || fail "pgserver did not provide pg_ctl at $pg_root/bin"
  ln -sfn "$pg_root" "$LOCAL/pg"
  "$LOCAL/pg/bin/pg_ctl" --version
  [[ -f "$LOCAL/pg/lib/postgresql/vector.dylib" || -f "$LOCAL/pg/lib/postgresql/vector.so" ]] \
    || fail "pgserver Postgres does not include pgvector"
fi

# ---------------------------------------------------------------- Project dependencies
log "Backend dependencies (uv sync)"
(cd "$ROOT/backend" && uv sync)

log "Web dependencies (pnpm install)"
(cd "$ROOT/web" && pnpm install)

if [[ "$SKIP_PLAYWRIGHT" == 0 ]]; then
  log "Playwright Chromium"
  (cd "$ROOT/web" && pnpm exec playwright install chromium)
fi

if [[ ! -f "$ROOT/.env" ]]; then
  cp "$ROOT/.env.example" "$ROOT/.env"
  echo "Created .env from .env.example"
fi

log "Done"
echo "Everything is installed under $LOCAL. The Makefile finds it automatically."
echo "For direct uv/pnpm/psql use in your shell: source scripts/dev_env.sh"
echo
echo "Next steps:"
echo "  make up        # start Postgres (+ MinIO and Mailpit with Docker)"
echo "  make lint"
echo "  make test"
echo "  make dev       # API on :8000, web on :5173"
