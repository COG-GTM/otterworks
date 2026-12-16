#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Regression tests for the admin psql Jobs' TLS to the shared RDS instance.
#
# drop_tenant_db, deploy-tenant.sh's tenant-db-init and the reaper's DB listing
# all connect as the RDS master user, which opens every tenant's database. Each
# must use sslmode=verify-full against the mounted RDS CA bundle: sslmode=prefer
# falls back to plaintext and never checks the server certificate.
#
# kubectl is stubbed; this runs anywhere.
# ------------------------------------------------------------------------------
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }
has()  { if grep -qF -- "$2" "${APPLIED}"; then ok "$1"; else nope "$1 (missing '$2')"; fi; }
lacks(){ if grep -qF -- "$2" "${APPLIED}"; then nope "$1 (found '$2')"; else ok "$1"; fi; }

# shellcheck disable=SC1091
source "${REPO_ROOT}/scripts/lib/tenant-common.sh"
eval "$(sed -n '/^list_tenant_dbs()/,/^}/p' "${REPO_ROOT}/demo-platform/reaper/reaper.sh")"
eval "$(sed -n '/^create_tenant_database()/,/^}/p' "${REPO_ROOT}/scripts/deploy-tenant.sh")"

# ---- stubs -------------------------------------------------------------------
log()  { :; }
warn() { :; }
err()  { :; }
BUNDLE="${REPO_ROOT}/scripts/lib/rds-global-bundle.pem"
APPLIED="$(mktemp)"; trap 'rm -f "${APPLIED}"' EXIT
kubectl() {
  case " $* " in
    *" create configmap "*) printf 'CONFIGMAP %s\n' "$*" ;;
    *" apply "*)            cat >>"${APPLIED}" ;;
    *)                      return 0 ;;
  esac
}
# shellcheck disable=SC2034
{ RDS_HOST="db.example.us-east-1.rds.amazonaws.com"; RDS_PORT=5432; DB_USER="otterworks_admin"
  DB_PASSWORD="test"; SYSTEM_NAMESPACE="otterworks-system"; NS="otterworks-acme"; T_DB_NAME="otterworks_acme"; }

check_job() {
  local name="$1"
  has   "${name}: applies the RDS CA bundle ConfigMap" "CONFIGMAP -n"
  has   "${name}: ConfigMap holds the bundle file" "--from-file=global-bundle.pem=${BUNDLE}"
  has   "${name}: sslmode=verify-full" "sslmode=verify-full"
  has   "${name}: sslrootcert points at the mount" "sslrootcert=/etc/rds-ca/global-bundle.pem"
  has   "${name}: mounts the bundle" "mountPath: /etc/rds-ca"
  has   "${name}: volume from the ConfigMap" "configMap: { name: rds-ca-bundle }"
  has   "${name}: targets the RDS host" "host=${RDS_HOST} port=${RDS_PORT}"
  lacks "${name}: no sslmode=prefer" "sslmode=prefer"
  lacks "${name}: no sslmode=disable/allow" "sslmode=allow"
}

echo "admin psql Jobs use verified TLS to RDS"

if grep -q "BEGIN CERTIFICATE" "${BUNDLE}"; then ok "bundled RDS CA file is present"; else nope "bundled RDS CA file is present"; fi

: >"${APPLIED}"; drop_tenant_db otterworks_acme "${SYSTEM_NAMESPACE}" >/dev/null 2>&1
check_job "drop_tenant_db"

: >"${APPLIED}"; list_tenant_dbs >/dev/null 2>&1
check_job "reaper list_tenant_dbs"

: >"${APPLIED}"; create_tenant_database >/dev/null 2>&1
check_job "deploy-tenant tenant-db-init"

# Fail closed: without the CA bundle no Job may run with weaker TLS.
: >"${APPLIED}"
# shellcheck disable=SC2034
RDS_CA_BUNDLE="/nonexistent/bundle.pem"
if drop_tenant_db otterworks_acme "${SYSTEM_NAMESPACE}" >/dev/null 2>&1; then
  nope "drop_tenant_db fails when the CA bundle is missing"
else
  ok "drop_tenant_db fails when the CA bundle is missing"
fi
lacks "no Job applied without the CA bundle" "kind: Job"

echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
