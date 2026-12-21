#!/usr/bin/env bash
set -euo pipefail

# Development-only Canton setup for the in-memory sandbox.
# It talks only to the local JSON Ledger API and creates simulated assets.

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
api_url="${CANTON_JSON_API_URL:-http://127.0.0.1:7575}"
dar_path="${CANTON_DAR_PATH:-$repo_root/daml/.daml/dist/canton-settlement-0.1.0.dar}"
state_file="${CANTON_STATE_FILE:-${TMPDIR:-/tmp}/canton-settlement-parties.json}"
user_id="${CANTON_USER_ID:-dev-setup}"
# BankB's starting cash. The F2 variant uses 400.0 (scripts/reset_demo.sh f2).
cash_quantity="${CANTON_SETUP_CASH:-500.0}"

if [[ -n "${DPM_BIN:-}" ]]; then
  dpm_bin="$DPM_BIN"
else
  dpm_bin="$(command -v dpm || true)"
  if [[ -z "$dpm_bin" && -x /Users/kez/.dpm/bin/dpm ]]; then
    dpm_bin=/Users/kez/.dpm/bin/dpm
  fi
fi

if [[ -z "$dpm_bin" ]]; then
  echo "dpm is required to build the DAR" >&2
  exit 1
fi

if [[ ! -f "$dar_path" ]]; then
  echo "DAR not found; building it with dpm"
  (cd "$repo_root/daml" && "$dpm_bin" build)
fi

if ! curl -fsS "$api_url/docs/openapi" >/dev/null; then
  cat >&2 <<EOF
The local Canton JSON API is not reachable at $api_url.
Start the sandbox first with:
  cd daml && dpm sandbox --json-api-port 7575 --dar .daml/dist/canton-settlement-0.1.0.dar
EOF
  exit 1
fi

# The command API currently requires the raw package ID.  Derive it from the
# DAR so rebuilding the package does not require editing this script.
package_id="${CANTON_PACKAGE_ID:-$("$dpm_bin" inspect-dar "$dar_path" | sed -n 's/.*canton-settlement-0\.1\.0-\([0-9a-f]\{64\}\)\/.*/\1/p' | head -n 1)}"
if [[ ! "$package_id" =~ ^[0-9a-f]{64}$ ]]; then
  echo "Could not derive the 64-character DAR package ID" >&2
  exit 1
fi

template_prefix="$package_id:CantonSettlement"
run_id="$(date +%s)-$$"

# filter-party matches by prefix, so BankA would also find BankA-integration-...
# parties from the isolated integration tests. Only the exact name counts.
party_for_hint() {
  local hint="$1"
  curl -fsS -G "$api_url/v2/parties" \
    --data-urlencode "filter-party=$hint" \
    | jq -r --arg prefix "$hint::" \
      'first(.partyDetails[]?.party | select(startswith($prefix))) // empty'
}

ensure_party() {
  local hint="$1"
  local party
  local response

  party="$(party_for_hint "$hint")"
  if [[ -z "$party" ]]; then
    response="$(curl -fsS -X POST "$api_url/v2/parties" \
      -H 'content-type: application/json' \
      -d "$(jq -cn --arg hint "$hint" '{partyIdHint:$hint}')")"
    party="$(jq -r '.partyDetails.party // empty' <<<"$response")"
  fi

  if [[ -z "$party" ]]; then
    echo "Could not resolve party $hint" >&2
    exit 1
  fi

  printf '%s' "$party"
}

bank_a="$(ensure_party BankA)"
bank_b="$(ensure_party BankB)"
bond_issuer="$(ensure_party BondIssuer)"
cash_issuer="$(ensure_party CashIssuer)"

echo "BankA: $bank_a"
echo "BankB: $bank_b"
echo "BondIssuer: $bond_issuer"
echo "CashIssuer: $cash_issuer"
echo "DAR package: $package_id"

ledger_end="$(curl -fsS "$api_url/v2/state/ledger-end" | jq -r '.offset // 0')"
acs_request="$(jq -cn --argjson offset "$ledger_end" \
  '{activeAtOffset:$offset,eventFormat:{filtersForAnyParty:{cumulative:[{identifierFilter:{WildcardFilter:{value:{includeCreatedEventBlob:false}}}}]},verbose:true}}')"
active_contracts="$(curl -fsS -X POST "$api_url/v2/state/active-contracts?limit=1000" \
  -H 'content-type: application/json' -d "$acs_request")"

has_bond="$(jq -r --arg issuer "$bond_issuer" --arg owner "$bank_a" '
  [.[] | .contractEntry.JsActiveContract.createdEvent
   | select(.packageName == "canton-settlement")
   | select(.templateId | endswith(":CantonSettlement:BondHolding"))
   | select(.createArgument.issuer == $issuer
            and .createArgument.owner == $owner
            and .createArgument.instrument == "MOCK-BOND"
            and .createArgument.quantity == "100.0000000000"
            and .createArgument.lockedFor == null)] | length
' <<<"$active_contracts")"

has_cash="$(jq -r --arg issuer "$cash_issuer" --arg owner "$bank_b" --arg quantity "$cash_quantity" '
  [.[] | .contractEntry.JsActiveContract.createdEvent
   | select(.packageName == "canton-settlement")
   | select(.templateId | endswith(":CantonSettlement:CashHolding"))
   | select(.createArgument.issuer == $issuer
            and .createArgument.owner == $owner
            and .createArgument.instrument == "MOCK-CASH"
            and (.createArgument.quantity | tonumber) == ($quantity | tonumber))]
  | length
' <<<"$active_contracts")"

submit_create() {
  local command_id="$1"
  local acting_party="$2"
  local template_name="$3"
  local create_arguments="$4"
  local payload
  local response

  payload="$(jq -cn \
    --arg command_id "$command_id" \
    --arg user_id "$user_id" \
    --arg acting_party "$acting_party" \
    --arg template_id "$template_prefix:$template_name" \
    --argjson create_arguments "$create_arguments" \
    '{commands:{commandId:$command_id,userId:$user_id,actAs:[$acting_party],commands:[{CreateCommand:{templateId:$template_id,createArguments:$create_arguments}}]}}')"

  response="$(curl -fsS -X POST "$api_url/v2/commands/submit-and-wait-for-transaction" \
    -H 'content-type: application/json' -d "$payload")"
  echo "Committed $template_name: $(jq -r '.transaction.updateId' <<<"$response")"
}

if [[ "$has_bond" == "0" ]]; then
  submit_create "setup-bond-$run_id" "$bond_issuer" "BondHolding" \
    "$(jq -cn --arg issuer "$bond_issuer" --arg owner "$bank_a" \
      '{issuer:$issuer,owner:$owner,instrument:"MOCK-BOND",quantity:"100.0",lockedFor:null,observers:[]}')"
else
  echo "Existing 100 MOCK-BOND holding found; skipping bond issuance"
fi

if [[ "$has_cash" == "0" ]]; then
  submit_create "setup-cash-$run_id" "$cash_issuer" "CashHolding" \
    "$(jq -cn --arg issuer "$cash_issuer" --arg owner "$bank_b" --arg quantity "$cash_quantity" \
      '{issuer:$issuer,owner:$owner,instrument:"MOCK-CASH",quantity:$quantity}')"
else
  echo "Existing ${cash_quantity%.0} MOCK-CASH holding found; skipping cash issuance"
fi

jq -n \
  --arg api_url "$api_url" \
  --arg package_id "$package_id" \
  --arg bank_a "$bank_a" \
  --arg bank_b "$bank_b" \
  --arg bond_issuer "$bond_issuer" \
  --arg cash_issuer "$cash_issuer" \
  '{apiUrl:$api_url,packageId:$package_id,parties:{BankA:$bank_a,BankB:$bank_b,BondIssuer:$bond_issuer,CashIssuer:$cash_issuer}}' \
  > "$state_file"

echo "Setup state written to $state_file"
