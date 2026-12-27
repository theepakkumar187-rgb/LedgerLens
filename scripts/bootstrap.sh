#!/usr/bin/env bash
# One-time developer toolchain setup for macOS (Apple Silicon or Intel), no Homebrew required.
#
# Installs, into your user account only:
#   - uv (Astral installer) and a uv-managed Python 3.12
#   - Node.js 22 (official tarball, checksum verified) into ~/.local/share/ledgerlens/node
#   - pnpm via corepack (version pinned in web/package.json "packageManager")
#   - Postgres 16 + pgvector ONLY if Docker is not usable (pgserver wheel, linked to .local/pg)
# Then installs project dependencies (uv sync, pnpm install), Playwright Chromium, and .env.
#
# Re-running is safe. Needs outbound HTTPS to astral.sh, github.com, pypi.org,
# files.pythonhosted.org, nodejs.org and registry.npmjs.org.
#
# Usage: scripts/bootstrap.sh [--skip-playwright] [--local-postgres]

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NODE_MAJOR=22
NODE_HOME="$HOME/.local/share/ledgerlens/node"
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

log "Checking network access"
for url in https://pypi.org/simple/ https://registry.npmjs.org/ https://nodejs.org/dist/ https://astral.sh/uv/install.sh; do
  if ! curl -fsSI -m 15 "$url" >/dev/null; then
    fail "Cannot reach $url. Check your network or proxy settings, then re-run."
  fi
done

# ---------------------------------------------------------------- uv + Python 3.12
log "uv and Python 3.12"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
uv --version
uv python install 3.12

# ---------------------------------------------------------------- Node 22 + pnpm
log "Node.js $NODE_MAJOR"
if command -v node >/dev/null 2>&1 && [[ "$(node -p 'process.versions.node.split(".")[0]')" == "$NODE_MAJOR" ]] \
  && command -v corepack >/dev/null 2>&1; then
  echo "Using existing $(command -v node) ($(node -v))"
else
  if [[ ! -x "$NODE_HOME/bin/node" ]]; then
    base="https://nodejs.org/dist/latest-v${NODE_MAJOR}.x"
    sums="$(curl -fsSL "$base/SHASUMS256.txt")"
    file="$(printf '%s\n' "$sums" | awk -v a="$NODE_ARCH" '$2 ~ ("node-v.*-" a ".tar.gz$") {print $2; exit}')"
    expected="$(printf '%s\n' "$sums" | awk -v f="$file" '$2 == f {print $1}')"
    [[ -n "$file" && -n "$expected" ]] || fail "Could not find a Node $NODE_MAJOR tarball for $NODE_ARCH"
    dl_dir="$ROOT/.local/downloads"
    mkdir -p "$dl_dir" "$NODE_HOME"
    curl -fSL "$base/$file" -o "$dl_dir/$file"
    actual="$(shasum -a 256 "$dl_dir/$file" | awk '{print $1}')"
    [[ "$actual" == "$expected" ]] || fail "Checksum mismatch for $file"
    tar -xzf "$dl_dir/$file" -C "$NODE_HOME" --strip-components=1
  fi
  export PATH="$NODE_HOME/bin:$PATH"
  echo "Installed Node $(node -v) in $NODE_HOME"
fi

log "pnpm (corepack)"
export COREPACK_ENABLE_DOWNLOAD_PROMPT=0
corepack enable pnpm 2>/dev/null || corepack enable --install-directory "$HOME/.local/bin" pnpm
(cd "$ROOT/web" && pnpm --version)

# ---------------------------------------------------------------- Postgres
docker_bin="$(command -v docker 2>/dev/null || true)"
[[ -z "$docker_bin" && -x /Applications/Docker.app/Contents/Resources/bin/docker ]] \
  && docker_bin=/Applications/Docker.app/Contents/Resources/bin/docker
if [[ "$FORCE_LOCAL_PG" == 0 && -n "$docker_bin" ]] && "$docker_bin" info >/dev/null 2>&1; then
  log "Docker is available: Postgres, MinIO and Mailpit will run via 'make up'"
elif [[ -x /Applications/Postgres.app/Contents/Versions/16/bin/pg_ctl ]]; then
  log "Using Postgres.app 16 for the no-Docker path"
else
  log "Postgres 16 + pgvector without Docker (pgserver wheel)"
  pg_venv="$ROOT/.local/pgserver-venv"
  [[ -d "$pg_venv" ]] || uv venv --python 3.12 "$pg_venv"
  uv pip install --python "$pg_venv/bin/python" "pgserver>=0.1.4"
  pg_root="$("$pg_venv/bin/python" -c 'import pathlib, pgserver; print(pathlib.Path(pgserver.__file__).parent / "pginstall")')"
  [[ -x "$pg_root/bin/pg_ctl" ]] || fail "pgserver did not provide pg_ctl at $pg_root/bin"
  ln -sfn "$pg_root" "$ROOT/.local/pg"
  "$ROOT/.local/pg/bin/postgres" --version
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
cat <<EOF
Add these to your shell profile (~/.zprofile) if they are not there yet:
  export PATH="\$HOME/.local/bin:\$PATH"
  export PATH="$NODE_HOME/bin:\$PATH"

Next steps:
  make up        # start Postgres (+ MinIO and Mailpit with Docker)
  make lint
  make test
  make dev       # API on :8000, web on :5173

Commit the generated lock files (backend/uv.lock, web/pnpm-lock.yaml).
EOF
