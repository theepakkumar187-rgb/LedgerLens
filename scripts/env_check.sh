#!/usr/bin/env bash
# Says which AI mode .env selects and warns about settings that silently keep Claude off.
# Never prints secret values. Used by `make dev` and `make env-check`.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$ROOT/.env"

value() {
  # Last assignment wins, like the settings loader; strips quotes and trailing comments.
  local key="$1"
  [[ -f "$ENV_FILE" ]] || return 0
  grep -E "^[[:space:]]*${key}=" "$ENV_FILE" | tail -1 | cut -d= -f2- \
    | sed -e 's/[[:space:]]#.*$//' -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/" -e 's/[[:space:]]*$//'
}

if [[ ! -f "$ENV_FILE" ]]; then
  echo "env-check: no .env yet; copy .env.example to .env (scripts/bootstrap.sh does this)."
  exit 0
fi

provider="${MODEL_PROVIDER:-$(value MODEL_PROVIDER)}"
provider="${provider:-auto}"
key_set=no
[[ -n "${ANTHROPIC_API_KEY:-$(value ANTHROPIC_API_KEY)}" ]] && key_set=yes

case "$provider:$key_set" in
  auto:yes | anthropic:yes)
    echo "AI mode: live Claude API (ANTHROPIC_API_KEY is set, MODEL_PROVIDER=$provider)." ;;
  auto:no)
    echo "AI mode: recorded responses (no ANTHROPIC_API_KEY). Set the key in .env for live Claude." ;;
  anthropic:no)
    echo "WARNING: MODEL_PROVIDER=anthropic but ANTHROPIC_API_KEY is empty: model calls will fail." ;;
  recorded:yes)
    echo "WARNING: ANTHROPIC_API_KEY is set but MODEL_PROVIDER=recorded, so Claude is NOT called."
    echo "         Change MODEL_PROVIDER=recorded to MODEL_PROVIDER=auto in .env and restart." ;;
  recorded:no)
    echo "AI mode: recorded responses (MODEL_PROVIDER=recorded). Use MODEL_PROVIDER=auto with a key for Claude." ;;
  *)
    echo "AI mode: MODEL_PROVIDER=$provider." ;;
esac
