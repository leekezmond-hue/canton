#!/usr/bin/env bash
set -euo pipefail

# Development-only reset of the demo to its starting state:
#
#   bash scripts/reset_demo.sh        # happy path: BankA 100 MOCK-BOND, BankB 500 MOCK-CASH
#   bash scripts/reset_demo.sh f2     # F2 variant: BankB starts with 400 MOCK-CASH
#
# Run it on a sandbox you have just restarted. The sandbox keeps every contract
# until it restarts, and the backend reads trades from the ledger history, so
# only a restart clears old trades. The script therefore refuses a sandbox that
# has already been set up instead of issuing a second set of holdings. It then
# empties the PostgreSQL tables, if the docker compose database is running,
# runs scripts/setup_canton.sh, and makes new bearer tokens with
# scripts/setup_demo_auth.py, because the restart gave the parties new ids.

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
api_url="${CANTON_JSON_API_URL:-http://127.0.0.1:7575}"
scenario="${1:-happy}"

case "$scenario" in
  happy) cash_quantity="500.0" ;;
  f2) cash_quantity="400.0" ;;
  *)
    echo "Usage: bash scripts/reset_demo.sh [happy|f2]" >&2
    exit 2
    ;;
esac

for tool in curl jq; do
  if ! command -v "$tool" >/dev/null; then
    echo "$tool is required" >&2
    exit 1
  fi
done

if ! curl -fsS "$api_url/v2/state/ledger-end" >/dev/null; then
  echo "The Canton JSON API is not reachable at $api_url. Start the sandbox first (see backend/README.md)." >&2
  exit 1
fi

# Parties last until the sandbox restarts, so an existing BankA means this
# sandbox already holds starting assets and possibly old trades.
bank_a_count="$(curl -fsS -G "$api_url/v2/parties" --data-urlencode "filter-party=BankA" \
  | jq '[.partyDetails[]? | select(.party | startswith("BankA::"))] | length')"
if [[ "$bank_a_count" != "0" ]]; then
  cat >&2 <<EOF
The sandbox at $api_url has already been set up. Only a restart clears its
contracts and trade history: stop it (Ctrl+C in its terminal), start it again
with the same command, then run this script again.
EOF
  exit 1
fi

# Empty the database before touching the ledger, so that if this step fails
# the sandbox is still fresh and the script can simply be run again.
cd "$repo_root"
if [[ -n "$(docker compose ps --status running --quiet db 2>/dev/null)" ]]; then
  docker compose exec -T db sh -c \
    'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "TRUNCATE audit_events, transaction_log, trades, idempotency_keys"'
else
  echo "The docker compose database is not running, so no tables were cleared."
fi

CANTON_SETUP_CASH="$cash_quantity" bash scripts/setup_canton.sh

# Tokens made before the restart name the old party ids, which no longer belong
# to a bank, so make new ones. setup_demo_auth.py needs only the standard
# library, so the first working Python 3 will do, and --force replaces the old
# credentials file. Set PYTHON to choose the interpreter.
python_bin=""
for candidate in "${PYTHON:-}" backend/.venv/bin/python backend/.venv/Scripts/python.exe python3 python; do
  if [[ -n "$candidate" ]] && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1; then
    python_bin="$candidate"
    break
  fi
done
if [[ -z "$python_bin" ]] || ! "$python_bin" scripts/setup_demo_auth.py --force; then
  cat >&2 <<EOF
The ledger and the database are reset, but no new bearer tokens were made.
Make them with: python3 scripts/setup_demo_auth.py --force
EOF
  exit 1
fi
echo "Reset done ($scenario): BankA 100 MOCK-BOND, BankB ${cash_quantity%.0} MOCK-CASH."
echo "Enter one of the new tokens above in the dashboard."
