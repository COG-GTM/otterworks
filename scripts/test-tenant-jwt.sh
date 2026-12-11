#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Regression tests: each tenant signs JWTs with its own key and audience.
#
# With one platform-wide JWT_SECRET, a token from one tenant (or an OWNER token
# forged by code running in a workshop tenant) was accepted by every other
# tenant, t-main included. kubectl/openssl-free: kubectl is stubbed.
# ------------------------------------------------------------------------------
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }
check() { if [ "$2" = "$3" ]; then ok "$1"; else nope "$1 (expected '$3', got '$2')"; fi; }

# shellcheck source=lib/tenant-common.sh
source "${SCRIPT_DIR}/lib/tenant-common.sh"

# ---- kubectl stub: an in-memory store of Secrets keyed by namespace ----------
STORE="$(mktemp -d)"; trap 'rm -rf "${STORE}"' EXIT
KUBECTL_FAIL_GET=false
kubectl() {
  local ns="" args=("$@")
  for ((i = 0; i < ${#args[@]}; i++)); do
    [ "${args[$i]}" = "-n" ] && ns="${args[$((i + 1))]}"
  done
  case " $* " in
    *" get secret "*)
      [ "${KUBECTL_FAIL_GET}" = true ] && return 1
      [ -f "${STORE}/${ns}" ] && printf '%s' "$(base64 -w0 < "${STORE}/${ns}")"
      return 0 ;;
    *" create -f - "*)
      local doc; doc="$(cat)"
      ns="$(sed -n 's/^  namespace: //p' <<<"${doc}")"
      [ -f "${STORE}/${ns}" ] && return 1
      sed -n 's/^  JWT_SECRET: "\(.*\)"$/\1/p' <<<"${doc}" | tr -d '\n' > "${STORE}/${ns}"
      return 0 ;;
  esac
  return 1
}

echo "per-tenant JWT signing key"

export JWT_SECRET="shared-platform-secret"
A1="$(ensure_tenant_jwt_secret otterworks-a)"
B1="$(ensure_tenant_jwt_secret otterworks-b)"
MAIN="$(ensure_tenant_jwt_secret otterworks-main)"
A2="$(ensure_tenant_jwt_secret otterworks-a)"

check "key is 64 hex chars (HS512-sized)" "$(grep -cE '^[0-9a-f]{64}$' <<<"${A1}")" "1"
[ "${A1}" != "${B1}" ] && ok "tenants a and b get different keys" || nope "tenants a and b share a key"
[ "${A1}" != "${MAIN}" ] && ok "tenant a and t-main get different keys" || nope "tenant a shares t-main's key"
check "redeploy reuses the tenant's stored key" "${A2}" "${A1}"
[ "${A1}" != "${JWT_SECRET}" ] && ok "platform JWT_SECRET is not inherited" || nope "platform JWT_SECRET inherited"

KUBECTL_FAIL_GET=true
if ensure_tenant_jwt_secret otterworks-a >/dev/null 2>&1; then
  nope "an API error must fail, not rotate the key"
else
  ok "an API error fails instead of rotating the key"
fi
KUBECTL_FAIL_GET=false
check "key survives the failed read" "$(ensure_tenant_jwt_secret otterworks-a)" "${A1}"

openssl() { return 1; }
if ensure_tenant_jwt_secret otterworks-c >/dev/null 2>&1; then
  nope "a failed key generation must fail"
else
  ok "a failed key generation fails"
fi
unset -f openssl
[ ! -f "${STORE}/otterworks-c" ] && ok "a failed key generation stores no empty key" ||
  nope "a failed key generation stored an empty key"

echo "deploy-tenant.sh wiring"

DEPLOY="${SCRIPT_DIR}/deploy-tenant.sh"
check "deploy takes JWT_SECRET from the tenant namespace" \
  "$(grep -c 'JWT_SECRET="$(ensure_tenant_jwt_secret "${NS}")"' "${DEPLOY}")" "1"
check "deploy never falls back to an inherited JWT_SECRET" \
  "$(grep -c 'JWT_SECRET:-' "${DEPLOY}")" "0"
check "deploy binds tokens to the tenant namespace" \
  "$(grep -c 'T_JWT_AUDIENCE="${NS}"' "${DEPLOY}")" "1"
check "deploy restarts the JWT services when the key is new" \
  "$(grep -c 'rollout restart "deployment/${service}"' "${DEPLOY}")" "1"

echo "helm wiring"

T_REDIS_HOST=redis T_MEILI_URL=http://meilisearch:7700 T_DB_NAME=otterworks_a T_WIRE_EVENTING=false
DB_ENDPOINT_HOST=db DB_ENDPOINT_PORT=5432 DB_SESSION_PORT=5433 DB_USER=u DB_PASSWORD=p
JWT_SECRET="${A1}" T_JWT_AUDIENCE=otterworks-a SECRET_KEY_BASE=skb
for svc in api-gateway auth-service document-service collab-service admin-service; do
  build_helm_args "${svc}" >/dev/null 2>&1
  check "${svc} gets JWT_AUDIENCE=otterworks-a" \
    "$(printf '%s\n' "${EXTRA_ARGS[@]}" | grep -c '^config.JWT_AUDIENCE=otterworks-a$')" "1"
  check "${svc} gets the tenant's own key" \
    "$(printf '%s\n' "${SECRET_KV[@]}" | grep -c "^${A1}$")" "1"
done

echo
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
