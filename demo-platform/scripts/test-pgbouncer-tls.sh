#!/usr/bin/env bash
# SC2016: the greps match literal `${...}` text in the scripts under test.
# SC2034: RDS_*/DB_VIA_PGBOUNCER are read by the eval'd resolve_db_endpoint.
# shellcheck disable=SC2016,SC2034
# ------------------------------------------------------------------------------
# Transport-security tests for the shared PgBouncer and its clients.
#
# Every tenant's SQL crosses the pooler, so both hops must be TLS: tenant
# services -> pooler (client_tls_*, refusing plaintext) and pooler -> RDS
# (verify-full against the RDS CA bundle). And every connection string the
# deploy scripts point at the pooler must ask for TLS, or it is rejected.
# These tests pin those invariants against the manifests and scripts as
# shipped. kubectl is stubbed; nothing here touches a cluster.
# ------------------------------------------------------------------------------
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
MANIFEST="${REPO_ROOT}/demo-platform/k8s/pgbouncer.yaml"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }
check() { if [ "$2" = "$3" ]; then ok "$1"; else nope "$1 (expected '$3', got '$2')"; fi; }

# Value of `key` in one ini block of the ConfigMap ("" when unset).
ini_value() {
  local block="$1" key="$2"
  awk -v blk="  ${block}: |" -v key="${key}" '
    $0 == blk { inblk = 1; next }
    inblk && /^  [^ ]/ { inblk = 0 }
    inblk && /^---/ { inblk = 0 }
    inblk {
      line = $0; sub(/^ +/, "", line)
      if (line ~ "^" key "[ ]*=") { sub("^" key "[ ]*=[ ]*", "", line); print line; exit }
    }' "${MANIFEST}"
}

echo "pooler config"
for block in pgbouncer.ini pgbouncer-session.ini; do
  check "${block}: client_tls_sslmode refuses plaintext" "$(ini_value "${block}" client_tls_sslmode)" "require"
  check "${block}: client cert"                          "$(ini_value "${block}" client_tls_cert_file)" "/etc/pgbouncer/tls/tls.crt"
  check "${block}: client key"                           "$(ini_value "${block}" client_tls_key_file)" "/etc/pgbouncer/tls/tls.key"
  check "${block}: client hop is TLS 1.3 only"           "$(ini_value "${block}" client_tls_protocols)" "tlsv1.3"
  check "${block}: RDS hop verifies the server"          "$(ini_value "${block}" server_tls_sslmode)" "verify-full"
  check "${block}: RDS CA bundle"                        "$(ini_value "${block}" server_tls_ca_file)" "/etc/pgbouncer/rds-ca/rds-ca-bundle.pem"
done

echo "manifest wiring"
manifest_json="$(python3 -c 'import json,sys,yaml; print(json.dumps([d for d in yaml.safe_load_all(open(sys.argv[1])) if d]))' "${MANIFEST}")"
q() { python3 -c "import json,sys; docs=json.loads(sys.argv[1]); $1" "${manifest_json}"; }
check "server cert is ECDSA P-384" \
  "$(q 'c=[d for d in docs if d["kind"]=="Certificate" and d["metadata"]["name"]=="pgbouncer-tls"][0]; print(c["spec"]["privateKey"]["algorithm"], c["spec"]["privateKey"]["size"])')" "ECDSA 384"
check "server cert names the pooler Service" \
  "$(q 'c=[d for d in docs if d["kind"]=="Certificate" and d["metadata"]["name"]=="pgbouncer-tls"][0]; print("pgbouncer.otterworks-platform.svc.cluster.local" in c["spec"]["dnsNames"])')" "True"
check "issuers are namespaced, not cluster-wide" \
  "$(q 'print(sorted({d["kind"] for d in docs if d["apiVersion"].startswith("cert-manager.io")}))')" "['Certificate', 'Issuer']"
check "both pooler containers mount the cert and the RDS CA" \
  "$(q 'dep=[d for d in docs if d["kind"]=="Deployment"][0]; print(all({"tls","rds-ca"} <= {m["name"] for m in c["volumeMounts"]} for c in dep["spec"]["template"]["spec"]["containers"]))')" "True"

echo "client connection strings"
# The pooler Service exists; POOLER_PODS is the resolver's per-pod jsonpath
# output (<tls-secret|Ready>), built from the secret the pod template mounts.
TLS_SECRET="$(python3 -c 'import sys,yaml; d=[d for d in yaml.safe_load_all(open(sys.argv[1])) if d and d["kind"]=="Deployment"][0]; print([v for v in d["spec"]["template"]["spec"]["volumes"] if v["name"]=="tls"][0]["secret"]["secretName"])' "${MANIFEST}")"
ALL_TLS="<${TLS_SECRET}|True><${TLS_SECRET}|True>"
POOLER_PODS="${ALL_TLS}"
kubectl() { case "$*" in *pods*) [ -z "${PODS_LOOKUP_FAILS:-}" ] || return 1; printf '%s' "${POOLER_PODS}" ;; esac; }
warn() { :; }
for script in scripts/lib/tenant-common.sh scripts/deploy-dev.sh; do
  # Run the script's own resolve_db_endpoint, not a copy of it.
  eval "$(sed -n '/^resolve_db_endpoint() {/,/^}/p' "${REPO_ROOT}/${script}")"
  RDS_HOST=rds.example; RDS_PORT=5432; DB_CLIENT_SSLMODE=""; unset DB_VIA_PGBOUNCER
  resolve_db_endpoint
  check "${script}: services are wired to the pooler" "${DB_ENDPOINT_HOST}" "pgbouncer.otterworks-platform.svc.cluster.local"
  check "${script}: client sslmode" "${DB_CLIENT_SSLMODE}" "require"
  DB_VIA_PGBOUNCER=false; DB_CLIENT_SSLMODE=""
  resolve_db_endpoint
  check "${script}: client sslmode when wired straight to RDS" "${DB_CLIENT_SSLMODE}" "require"
  # Plaintext pooler pods would refuse require clients.
  unset DB_VIA_PGBOUNCER
  # Plaintext ready pods, or no ready TLS pod yet (first install).
  for pods in "<|True><|True>" "<${TLS_SECRET}|True><|True>" "<|True><${TLS_SECRET}|True>" "" \
              "<${TLS_SECRET}|False><${TLS_SECRET}|False>"; do
    POOLER_PODS="${pods}"; resolve_db_endpoint
    check "${script}: pooler pods '${pods}' are bypassed" "${DB_ENDPOINT_HOST}:${DB_CLIENT_SSLMODE}" "rds.example:require"
  done
  # Callers run under set -e (teardown-tenant.sh); a failed pod lookup must not
  # abort them before they fall back to RDS.
  check "${script}: failed pod lookup falls back to RDS" \
    "$(set -e; PODS_LOOKUP_FAILS=1; resolve_db_endpoint >/dev/null 2>&1; echo "${DB_ENDPOINT_HOST}")" "rds.example"
  # A cert renewal rollout: old and new pods all serve TLS.
  POOLER_PODS="<${TLS_SECRET}|True><${TLS_SECRET}|True><${TLS_SECRET}|False>"; resolve_db_endpoint
  check "${script}: pooler used during a TLS-to-TLS rollout" "${DB_ENDPOINT_HOST}" "pgbouncer.otterworks-platform.svc.cluster.local"
  # Out of the Service endpoints: an unready old plaintext pod on its way out.
  POOLER_PODS="<${TLS_SECRET}|True><|False>"; resolve_db_endpoint
  check "${script}: unready plaintext pod is ignored" "${DB_ENDPOINT_HOST}" "pgbouncer.otterworks-platform.svc.cluster.local"
  POOLER_PODS="${ALL_TLS}"

  # Every URL aimed at the endpoint must carry the sslmode; host/port-style
  # config must be paired with an SSLMODE key for the same service.
  bad="$(grep -nE '(jdbc:postgresql|postgresql\+asyncpg)://[^"]*\$\{DB_ENDPOINT_HOST\}' "${REPO_ROOT}/${script}" \
           | grep -vE '\?(sslmode|ssl)=\$\{DB_CLIENT_SSLMODE\}"' || true)"
  check "${script}: every pooler URL asks for TLS" "${bad}" ""
  # admin-service (Rails) takes host/port, so libpq gets the mode from PGSSLMODE.
  check "${script}: admin-service sslmode" \
    "$(grep -c 'config.PGSSLMODE=${DB_CLIENT_SSLMODE}' "${REPO_ROOT}/${script}")" "1"
  check "${script}: report-service gets a pooler URL" \
    "$(sed -n '/^    report-service)/,/;;/p' "${REPO_ROOT}/${script}" | grep -c 'config.SPRING_DATASOURCE_URL=jdbc:postgresql://${DB_ENDPOINT_HOST}')" "1"
done

echo "installer"
INSTALLER="${REPO_ROOT}/demo-platform/scripts/install-pgbouncer.sh"
check_line="$(grep -n 'sh -c "${RDS_TLS_CHECK}"' "${INSTALLER}" | cut -d: -f1)"
apply_line="$(grep -n 'kubectl apply -f -$' "${INSTALLER}" | tail -1 | cut -d: -f1)"
check "RDS bundle is proven against RDS before rollout" "$([ -n "${check_line}" ] && [ "${check_line}" -lt "${apply_line}" ] && echo yes)" "yes"
ca_line="$(grep -n 'create configmap pgbouncer-rds-ca' "${INSTALLER}" | cut -d: -f1)"
check "a bundle failing the RDS check never reaches pgbouncer-rds-ca" "$([ -n "${ca_line}" ] && [ "${check_line}" -lt "${ca_line}" ] && echo yes)" "yes"
auth_line="$(grep -n 'name: pgbouncer-auth' "${INSTALLER}" | cut -d: -f1)"
check "a password failing the RDS check never reaches pgbouncer-auth" "$([ -n "${auth_line}" ] && [ "${check_line}" -lt "${auth_line}" ] && echo yes)" "yes"
for url in 'HTTPS://u:p@m.example/b.pem?X-Amz-Signature=s' 'https://u@m.example/b.pem#f'; do
  set -- "${url}"; eval "$(grep '^RDS_CA_BUNDLE_SRC=' "${INSTALLER}" | sed 's/RDS_CA_BUNDLE_URL/1/')"
  check "logged bundle source drops credentials from ${url%%:*}" "${RDS_CA_BUNDLE_SRC}" "${url%%:*}://m.example/b.pem"
done
check "RDS check is verify-full" "$(grep -c '^RDS_TLS_CHECK=.*sslmode=verify-full' "${INSTALLER}")" "1"
check "renewed pooler cert restarts the pods" "$(grep -c 'checksum=.*"${tls_crt}"' "${INSTALLER}")" "1"
echo
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
