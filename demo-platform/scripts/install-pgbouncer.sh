#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Deploy PgBouncer in otterworks-platform so total RDS connections stay bounded
# as tenants scale. See docs/scaling.md §3 and k8s/pgbouncer.yaml.
#
# Both hops are TLS: the pooler's client certificate is issued in-cluster by
# cert-manager (which must already be installed -- scripts/enable-dns-tls.sh
# installs it), and the RDS hop is verified against the regional RDS CA bundle,
# fetched here from AWS's trust store into a ConfigMap.
#
# The credential comes from Secrets Manager (otterworks/dev/rds/master) by
# default, or from DB_PASSWORD if it is already in the environment. It is never
# passed on a process argv and never echoed: the userlist Secret is applied as
# YAML on stdin.
#
# Idempotent: safe to re-run, including after the password is rotated.
#
# Usage:
#   demo-platform/scripts/install-pgbouncer.sh
#   RDS_SECRET_ID=... AWS_REGION=... install-pgbouncer.sh
# ------------------------------------------------------------------------------
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NS=otterworks-platform
AWS_REGION="${AWS_REGION:-us-east-1}"
RDS_SECRET_ID="${RDS_SECRET_ID:-otterworks/dev/rds/master}"
RDS_CA_BUNDLE_URL="${RDS_CA_BUNDLE_URL:-https://truststore.pki.rds.amazonaws.com/${AWS_REGION}/${AWS_REGION}-bundle.pem}"
# For messages: an override may carry a credential in its userinfo or (presigned)
# query string.
RDS_CA_BUNDLE_SRC="$(sed -E 's#[?#].*##; s#^([a-z]+://)[^/@]*@#\1#' <<<"${RDS_CA_BUNDLE_URL}")"
# Run inside the check pod: line 1 of stdin is the password, the rest the bundle.
RDS_TLS_CHECK='IFS= read -r PGPASSWORD && export PGPASSWORD && cat >/tmp/rds-ca.pem && exec psql -X -tA "sslmode=verify-full sslrootcert=/tmp/rds-ca.pem" -c "select 1"'

log()  { echo "[pgbouncer] $*"; }
fail() { echo "[pgbouncer] ERROR: $*" >&2; exit 1; }

for bin in kubectl jq curl; do
  command -v "${bin}" >/dev/null 2>&1 || fail "${bin} is required"
done

# The pooler's client-facing certificate comes from cert-manager. Failing here
# leaves any existing pooler untouched; resolve_db_endpoint keeps wiring tenants
# straight to RDS when the pooler is absent.
kubectl get crd certificates.cert-manager.io issuers.cert-manager.io >/dev/null 2>&1 \
  || fail "cert-manager is not installed (it issues the pooler's TLS certificate); install it first, e.g. via scripts/enable-dns-tls.sh"

# Everything the pooler needs is in the vaulted RDS secret, so the normal path
# takes no arguments at all. Read it once into a variable rather than piping the
# fields separately: each read is an audit-logged retrieval of the master
# credential.
if [ -z "${DB_PASSWORD:-}" ] || [ -z "${RDS_HOST:-}" ]; then
  command -v aws >/dev/null 2>&1 || fail "aws CLI is required to read ${RDS_SECRET_ID}"
  log "reading ${RDS_SECRET_ID} from Secrets Manager..."
  secret="$(aws secretsmanager get-secret-value --region "${AWS_REGION}" \
              --secret-id "${RDS_SECRET_ID}" --query SecretString --output text 2>/dev/null)" \
    || fail "could not read ${RDS_SECRET_ID}; set RDS_HOST/DB_USER/DB_PASSWORD instead"
  RDS_HOST="${RDS_HOST:-$(printf '%s' "${secret}" | jq -r '.host // empty')}"
  RDS_PORT="${RDS_PORT:-$(printf '%s' "${secret}" | jq -r '.port // 5432')}"
  DB_USER="${DB_USER:-$(printf '%s' "${secret}" | jq -r '.username // empty')}"
  DB_PASSWORD="$(printf '%s' "${secret}" | jq -r '.password // empty')"
  unset secret
fi

RDS_PORT="${RDS_PORT:-5432}"
DB_USER="${DB_USER:-otterworks_admin}"
[ -n "${RDS_HOST:-}" ]     || fail "RDS_HOST is empty"
[ -n "${DB_PASSWORD:-}" ]  || fail "DB_PASSWORD is empty"

# The endpoint may be stored with the port attached.
RDS_HOST="${RDS_HOST%%:*}"

kubectl create namespace "${NS}" --dry-run=client -o yaml | kubectl apply -f -

# server_tls_sslmode = verify-full checks RDS against this bundle. Fetched over
# HTTPS from AWS's published trust store and sanity-checked, so a truncated or
# HTML error body fails the install instead of every tenant's connections.
log "fetching RDS CA bundle (${RDS_CA_BUNDLE_SRC})..."
# The URL goes to curl on stdin, not argv, so a presigned one stays out of ps.
rds_ca="$(curl -fsSL --proto '=https' --tlsv1.2 -K - <<<"url = \"${RDS_CA_BUNDLE_URL}\"")" \
  || fail "could not download the RDS CA bundle from ${RDS_CA_BUNDLE_SRC}"
grep -q -- '-----BEGIN CERTIFICATE-----' <<<"${rds_ca}" \
  || fail "${RDS_CA_BUNDLE_SRC} did not return a PEM certificate bundle"

# PgBouncer reads its config and userlist only at startup, and a ConfigMap or
# Secret changing underneath a running pod restarts nothing. Without this the
# pods keep serving the previous pool sizes, or authenticating with a rotated
# password, until something unrelated happens to restart them. Checksum the
# rendered config as well as the credential: pool_mode and the connection caps
# are exactly the kind of edit that looks applied and is not.
rendered="$(sed -e "s#__RDS_HOST__#${RDS_HOST}#g" \
                -e "s#__RDS_PORT__#${RDS_PORT}#g" \
                -e "s#__DB_USER__#${DB_USER}#g" \
                "${HERE}/../k8s/pgbouncer.yaml")"
# cert-manager renews pgbouncer-tls on its own and PgBouncer reads it only at
# startup; folding the issued cert in restarts the pods onto a renewed one.
tls_crt="$(kubectl -n "${NS}" get secret pgbouncer-tls -o jsonpath='{.data.tls\.crt}' 2>/dev/null || true)"
checksum="$(printf '%s|%s|%s|%s' "${rendered}" "${DB_PASSWORD}" "${rds_ca}" "${tls_crt}" | sha256sum | cut -c1-16)"

# verify-full fails closed, and the readiness probes only open the listener: a
# bundle that cannot verify this endpoint would roll out "ready" pods that
# refuse every query in place of working ones. Check chain and hostname the way
# PgBouncer will, first. Password and bundle go over stdin, not the pod spec.
log "checking that the RDS CA bundle verifies ${RDS_HOST}:${RDS_PORT}..."
printf '%s\n%s\n' "${DB_PASSWORD}" "${rds_ca}" \
  | kubectl -n "${NS}" run "pgbouncer-rds-tls-check-$$" --rm -i --quiet --restart=Never --image=postgres:15-alpine \
      --env=PGHOST="${RDS_HOST}" --env=PGPORT="${RDS_PORT}" --env=PGUSER="${DB_USER}" --env=PGDATABASE=postgres \
      --command -- sh -c "${RDS_TLS_CHECK}" >/dev/null \
  || fail "${RDS_HOST}:${RDS_PORT} rejected the check (CA bundle from ${RDS_CA_BUNDLE_SRC}, or ${DB_USER}'s password); nothing changed"

# Only now, for the userlist and the bundle alike: running pods read them on
# their next restart, rollout or not.
#
# PgBouncer's auth_file, in its own format: "user" "password", one per line.
# Applied as YAML on stdin so the password never lands in a file, an argv, or
# the shell history. stringData, so no base64 step handles it either.
log "writing userlist Secret (credential stays on stdin)..."
kubectl apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: pgbouncer-auth
  namespace: ${NS}
  labels: { app: pgbouncer }
type: Opaque
stringData:
  userlist.txt: |
    "${DB_USER}" "${DB_PASSWORD}"
EOF
printf '%s\n' "${rds_ca}" \
  | kubectl -n "${NS}" create configmap pgbouncer-rds-ca --from-file=rds-ca-bundle.pem=/dev/stdin \
      --dry-run=client -o yaml \
  | kubectl label --local -f - app=pgbouncer -o yaml \
  | kubectl apply -f - >/dev/null

log "applying pooler (host=${RDS_HOST} port=${RDS_PORT} user=${DB_USER})..."
printf '%s' "${rendered}" | sed -e "s#__CONFIG_CHECKSUM__#${checksum}#g" | kubectl apply -f -

# The pods cannot start until cert-manager has written pgbouncer-tls.
kubectl -n "${NS}" wait certificate/pgbouncer-tls --for=condition=Ready --timeout=120s \
  || fail "certificate pgbouncer-tls was not issued; kubectl -n ${NS} describe certificate pgbouncer-tls"
kubectl -n "${NS}" rollout status deploy/pgbouncer --timeout=180s
log "ready at pgbouncer.${NS}:6432 (transaction pooling, wildcard database routing)"
log "           pgbouncer.${NS}:6433 (session pooling, for migrations -- see docs/scaling.md)"
log "TLS: clients must connect with sslmode=require (TLS 1.3); RDS hop is verify-full"
# The image ships no psql, so pool state is read from a throwaway client.
log "pool state: kubectl -n ${NS} run pgb-pools --rm -it --restart=Never --image=postgres:15-alpine \\"
log "              --env=PGPASSWORD=... --env=PGSSLMODE=require -- psql -h pgbouncer -p 6432 -U ${DB_USER} pgbouncer -c 'SHOW POOLS'"
