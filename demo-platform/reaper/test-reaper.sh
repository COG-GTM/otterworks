#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Unit tests for the reaper's expiry decision.
#
# Everything this function decides is destructive and irreversible -- gc_tenant
# drops the tenant's database along with its namespace -- and it runs unattended
# on a schedule. The perpetual tenant has no owner watching it and no way to be
# rebuilt from a check-out, so the exemption below is the only thing standing
# between a flag regression and deleting the environment everyone shares.
#
# aws / gc_tenant are stubbed; this runs anywhere.
# ------------------------------------------------------------------------------
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }
check() { if [ "$2" = "$3" ]; then ok "$1"; else nope "$1 (expected '$3', got '$2')"; fi; }

# ---- stubs -------------------------------------------------------------------
# reap_expired reads these directly; the scan is stubbed, but `set -u` in the
# extracted function still requires them to be set.
# shellcheck disable=SC2034
CONTROL_TABLE="test-control"
# shellcheck disable=SC2034
AWS_REGION="us-east-1"
ITEMS=""
REAPED=""
log()  { :; }
warn() { :; }
gc_tenant() { REAPED="${REAPED} $1"; }
aws() {
  # Only the control-table scan is used by reap_expired.
  [ "${1:-}" = "dynamodb" ] && [ "${2:-}" = "scan" ] || return 0
  jq -nc --argjson items "[${ITEMS%,}]" '{Items: $items}'
}

eval "$(sed -n '/^reap_expired()/,/^}/p' "${SCRIPT_DIR}/reaper.sh")"

NOW="$(date -u +%s)"
LONG_EXPIRED=$(( NOW - 86400 ))
FUTURE=$(( NOW + 86400 ))

# DynamoDB item as the scan returns it. `persistent` is absent on tenants
# created before the flag existed, which must read as false rather than error.
item() {
  local id="$1" exp="$2" persistent="${3:-}"
  jq -nc --arg id "${id}" --arg e "${exp}" --arg p "${persistent}" \
    '{PK:{S:("TENANT#" + $id)}, SK:{S:"META"}, id:{S:$id}}
     + (if $e == "" then {} else {expires_at:{N:$e}} end)
     + (if $p == "" then {} else {persistent:{BOOL:($p == "true")}} end)'
}

run() { REAPED=""; reap_expired "${1:-0}" >/dev/null 2>&1; }

echo "reaper expiry decisions"

ITEMS="$(item expired "${LONG_EXPIRED}"),"
run
check "reaps an expired tenant" "${REAPED# }" "expired"

ITEMS="$(item live "${FUTURE}"),"
run
check "leaves a tenant that has not expired" "${REAPED# }" ""

# The perpetual tenant carries a ten-year expires_at as a backstop, so this
# case is deliberately the one where that backstop has failed -- an expiry
# already in the past. Only the flag can save it.
ITEMS="$(item main "${LONG_EXPIRED}" true),"
run
check "never reaps a persistent tenant, even with a stale expiry" "${REAPED# }" ""

# The exemption must be the flag and nothing else: an ordinary expired tenant
# in the same scan is still collected.
ITEMS="$(item main "${LONG_EXPIRED}" true),$(item ephemeral "${LONG_EXPIRED}"),"
run
check "  and still reaps expired tenants beside it" "${REAPED# }" "ephemeral"

ITEMS="$(item explicit "${LONG_EXPIRED}" false),"
run
check "reaps a tenant whose persistence was cleared" "${REAPED# }" "explicit"

# A reserved tenant is mid-deploy: expires_at is written only once the deploy
# succeeds, so a missing one means "too early to judge", not "expired in 1970".
ITEMS="$(item deploying ""),"
run
check "skips a tenant with no expiry yet" "${REAPED# }" ""

# Grace is what stops a tenant being collected in the seconds between its TTL
# lapsing and its owner extending it.
ITEMS="$(item recent "$(( NOW - 60 ))"),"
run 3600
check "honours the grace period" "${REAPED# }" ""
run 0
check "  and collects it once grace has passed" "${REAPED# }" "recent"

# ---- gc_tenant: never tear down on an unreadable record or a fresh checkout --
echo "gc_tenant guards"
TMP="$(mktemp -d)"; mkdir -p "${TMP}/scripts"
printf '#!/usr/bin/env bash\necho "$1" >> "%s/torn"\n' "${TMP}" > "${TMP}/scripts/teardown-tenant.sh"
chmod +x "${TMP}/scripts/teardown-tenant.sh"
REPO_ROOT="${TMP}"
EXISTS_RC=1; LOCK_OK=0; MARK_OK=0; CALLS=""
sanitize_id() { printf '%s' "$1" | tr '_' '-'; }
tenant_namespace() { printf 'otterworks-%s' "$1"; }
tenant_db_name() { printf 'otterworks_%s' "$1"; }
ctl_tenant_exists() { return "${EXISTS_RC}"; }
ctl_tenant_absent() { [ "${EXISTS_RC}" -eq 1 ]; }
ctl_acquire_lock() { CALLS="${CALLS} lock:$1"; return "${LOCK_OK}"; }
ctl_release_lock() { CALLS="${CALLS} unlock:$1"; }
ctl_mark_draining() { CALLS="${CALLS} drain:$1"; return "${MARK_OK}"; }
ctl_delete_tenant() { CALLS="${CALLS} delete:$1"; }
ctl_audit() { :; }
gc_s3() { :; }; gc_ddb() { :; }; gc_route53() { :; }
eval "$(sed -n '/^gc_tenant()/,/^}/p' "${SCRIPT_DIR}/reaper.sh")"
gc() { rm -f "${TMP}/torn"; CALLS=""; gc_tenant "$@" >/dev/null 2>&1; TORN="$(cat "${TMP}/torn" 2>/dev/null)"; }

EXISTS_RC=2; gc t1 expired 100
check "expiry: unreadable record is not torn down" "${TORN}" ""
check "  and not marked" "${CALLS}" ""

EXISTS_RC=0; MARK_OK=1; gc t1 expired 100
check "expiry: renewed since the scan is not torn down" "${TORN}" ""

EXISTS_RC=0; MARK_OK=0; gc t1 expired 100
check "expiry: unchanged tenant is torn down" "${TORN}" "t1"

EXISTS_RC=1; LOCK_OK=1; gc a_b orphan-database
check "orphan: checkout holding the lock is not torn down" "${TORN}" ""

EXISTS_RC=0; LOCK_OK=0; gc a_b orphan-database
check "orphan: registered since the sweep is not torn down" "${TORN}" ""
check "  and the lock is released" "${CALLS# }" "lock:a-b unlock:a-b"

EXISTS_RC=1; LOCK_OK=0; gc a_b orphan-database
check "orphan: still unregistered is torn down under the lock" "${TORN}" "a_b"
check "  and the lock is released" "${CALLS# }" "lock:a-b delete:a_b unlock:a-b"
rm -rf "${TMP}"

echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
