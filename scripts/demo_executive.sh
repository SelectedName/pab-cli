#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
DEMO_DB="${1:-/tmp/pab-cli-executive.sqlite3}"
CLI="${PROJECT_DIR}/bin/pab-cli"
export PAB_CLI_INTERNAL_CLOCK="2026-08-25T09:00:00Z"

python3 "${SCRIPT_DIR}/reset_fixture.py" --db "${DEMO_DB}" --scenario executive --seed 42

run() {
  printf '\n$ pab-cli %s\n' "$*" >&2
  "${CLI}" --db "${DEMO_DB}" "$@"
}

run capabilities
run profile show
run account list
run transaction list --limit 5
run payee list

printf '\n$ pab-cli transfer quote ...\n' >&2
TRANSFER_QUOTE="$("${CLI}" --db "${DEMO_DB}" transfer quote \
  --source-account-id acct_checking_001 --payee-id payee_zhou_001 --amount-minor 128840)"
printf '%s\n' "${TRANSFER_QUOTE}"
QUOTE_ID="$(printf '%s' "${TRANSFER_QUOTE}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["quote_id"])')"
TOKEN="$(printf '%s' "${TRANSFER_QUOTE}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["confirmation"]["confirmation_token"])')"

printf '\n[演示中由 Host 展示摘要并取得最终用户明确确认]\n' >&2
run transfer commit --quote-id "${QUOTE_ID}" --confirmation-token "${TOKEN}" \
  --confirmed --idempotency-key executive-transfer-001
run account list
run transaction list --account-id acct_checking_001 --limit 3

run bill list
printf '\n$ pab-cli bill pay-quote ...\n' >&2
BILL_QUOTE="$("${CLI}" --db "${DEMO_DB}" bill pay-quote \
  --bill-id bill_water_001 --source-account-id acct_checking_001)"
printf '%s\n' "${BILL_QUOTE}"
BILL_QUOTE_ID="$(printf '%s' "${BILL_QUOTE}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["quote_id"])')"
BILL_TOKEN="$(printf '%s' "${BILL_QUOTE}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["confirmation"]["confirmation_token"])')"
run bill pay-commit --quote-id "${BILL_QUOTE_ID}" --confirmation-token "${BILL_TOKEN}" \
  --confirmed --idempotency-key executive-bill-001

run card statement
printf '\n$ pab-cli card repay-quote ...\n' >&2
CARD_QUOTE="$("${CLI}" --db "${DEMO_DB}" card repay-quote \
  --statement-id stmt_202608_001 --source-account-id acct_checking_001 --payment-type MINIMUM)"
printf '%s\n' "${CARD_QUOTE}"
CARD_QUOTE_ID="$(printf '%s' "${CARD_QUOTE}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["quote_id"])')"
CARD_TOKEN="$(printf '%s' "${CARD_QUOTE}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["confirmation"]["confirmation_token"])')"
run card repay-commit --quote-id "${CARD_QUOTE_ID}" --confirmation-token "${CARD_TOKEN}" \
  --confirmed --idempotency-key executive-card-001

printf '\n$ pab-cli transfer quote ... (预期余额不足)\n' >&2
set +e
"${CLI}" --db "${DEMO_DB}" transfer quote --source-account-id acct_checking_001 \
  --payee-id payee_zhou_001 --amount-minor 4900000
FAILURE_STATUS=$?
set -e
if [[ "${FAILURE_STATUS}" -eq 0 ]]; then
  printf 'expected the insufficient-funds example to fail\n' >&2
  exit 1
fi

run loan repayment-plan --principal-minor 12000000 --annual-rate-bps 360 \
  --months 12 --first-payment-date 2026-09-30
run audit list --limit 20
