#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# OtterWorks multi-tenant demo — shared library
#
# Sourced by deploy-tenant.sh / teardown-tenant.sh / tenant-platform-baseline.sh.
# Holds the naming rules, Terraform-output loading and per-service Helm wiring
# that turn the golden app (see scripts/deploy-dev.sh) into a per-tenant deploy
# in namespace otterworks-<ATTENDEE_ID>.
#
# Design (see docs/MULTI-TENANT-DEMO-PLAN.md):
#   - namespace-per-tenant is the isolation boundary
#   - stateful backends are SHARED physically, isolated LOGICALLY:
#       * per-tenant in-cluster Redis      -> isolates chaos flags / sessions / collab
#       * per-tenant in-cluster MeiliSearch-> isolates search indexes
#       * per-tenant RDS database          -> isolates all Postgres-backed services
#       * per-tenant IAM role per AWS-using service (exact IRSA trust), scoped
#         to the tenant's own S3 prefix and its own DynamoDB tables; the shared
#         per-service roles trust only the golden namespace
#   - frontends go on the SHARED ingress (ClusterIP), not one ELB per tenant
# ------------------------------------------------------------------------------

# Colors / logging ------------------------------------------------------------
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
log()  { echo -e "${GREEN}[tenant]${NC} $*"; }
warn() { echo -e "${YELLOW}[tenant]${NC} $*"; }
err()  { echo -e "${RED}[tenant]${NC} $*" >&2; }

# Shared constants ------------------------------------------------------------
AWS_REGION="${AWS_REGION:-us-east-1}"
EKS_CLUSTER="${EKS_CLUSTER:-otterworks-dev}"
ECR_PREFIX="otterworks/"
SYSTEM_NAMESPACE="otterworks-system"   # holds the reaper CronJob + RBAC
INGRESS_NAMESPACE="ingress-nginx"

BACKEND_SERVICES=(
  api-gateway auth-service file-service document-service collab-service
  notification-service search-service analytics-service admin-service
  audit-service report-service
)
FRONTEND_SERVICES=(web-app admin-dashboard)
ALL_SERVICES=("${BACKEND_SERVICES[@]}" "${FRONTEND_SERVICES[@]}")

# Service profiles. A full tenant is ~1.5 vCPU / 3.5GiB of requests, which does
# not multiply to 100 tenants affordably -- but few labs exercise all 13
# services. "core" is the subset a browser session actually touches (~0.5 vCPU).
#
# "full" remains the default: "core" deliberately omits admin-service, which
# hosts the incident-triage path (and, on the upstream golden app, the planted
# crash-loop bug for bug-hunt labs), so switching the default would silently
# break those demos. Opt in with --profile core when a lab is known not to
# need the whole estate.
PROFILE_CORE_SERVICES=(api-gateway auth-service file-service document-service web-app)

# Echo the service list for a profile.
profile_services() {
  case "$1" in
    core) printf '%s\n' "${PROFILE_CORE_SERVICES[@]}" ;;
    full) printf '%s\n' "${ALL_SERVICES[@]}" ;;
    *)    err "unknown profile '$1' (expected core or full)"; return 1 ;;
  esac
}

# The gateway proxies each route to http://<service>:<containerPort>, so every
# backend Service must be exposed on its container port (mirrors deploy-dev.sh).
declare -A CONTAINER_PORT=(
  [api-gateway]=8080 [auth-service]=8081 [file-service]=8082 [document-service]=8083
  [collab-service]=8084 [notification-service]=8086 [search-service]=8087
  [analytics-service]=8088 [admin-service]=8089 [audit-service]=8090 [report-service]=8091
)
JVM_SERVICES=" auth-service report-service notification-service analytics-service "

# Naming ----------------------------------------------------------------------
# Namespace must be RFC-1123 (lowercase alnum + '-'); DB name uses '_'.
#
# Must match sanitizeId() in demo-platform/dashboard/lib/util.ts exactly, down
# to the collapsing and the 40-character cut: the dashboard creates the tenant
# under its own version of this id, and a tag or namespace derived from a
# different one points at nothing.
sanitize_id() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]' |
    sed 's/[^a-z0-9-]/-/g; s/-\{2,\}/-/g; s/^-*//; s/-*$//' |
    cut -c1-40 | sed 's/-*$//'
}
tenant_namespace() { printf 'otterworks-%s' "$(sanitize_id "$1")"; }

# Git branch -> the Docker tag CI publishes that branch's images under. Docker
# tags allow [a-zA-Z0-9._-] only, so `feature/x` cannot be used verbatim.
branch_tag_slug() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | sed 's/[^a-z0-9._-]/-/g'
}

# The tag a tenant's own build is published under. Keyed by tenant id, not by
# branch: several repositories (this one and its forks) push to one registry and
# would otherwise both claim `branch-demo-x`, each serving the other's build.
# Tenant ids are already namespaced per repository by TENANT_PREFIX, so keying
# on them makes the tag say exactly which environment it belongs to. CI and
# deploy-tenant.sh must agree exactly or a tenant silently falls back to the
# golden image, so both call this.
tenant_image_tag() { printf 'tenant-%s' "$(sanitize_id "$1")"; }

# Tenant id for a branch: `workshop-derek` and `demo-derek` both own tenant
# `derek`. The dashboard rejects a redeploy whose branch does not match the one
# the tenant was checked out from, so the collision cannot silently hijack.
#
# TENANT_PREFIX namespaces a whole repository's environments: a fork sets it so
# that its `demo-derek` is tenant `<prefix>-derek` with its own namespace,
# database and hostname, rather than redeploying the upstream repo's `derek`
# out from under whoever is using it. Unset upstream, where the bare id is the
# one people already know.
branch_tenant_id() {
  local id
  id="$(printf '%s' "$1" | sed -E 's#^(workshop|demo)[-/]##')"
  sanitize_id "${TENANT_PREFIX:+${TENANT_PREFIX}-}${id}"
}
tenant_db_name()   { printf 'otterworks_%s' "$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | sed 's/[^a-z0-9]/_/g; s/^_*//; s/_*$//')"; }

require_bins() {
  for bin in "$@"; do
    command -v "$bin" >/dev/null 2>&1 || { err "$bin not found"; exit 1; }
  done
}

# Load shared application-infra Terraform outputs (RDS/Redis/S3/DynamoDB/SNS/SQS
# and the per-service IRSA role ARNs). Same source of truth as deploy-dev.sh.
load_infra_outputs() {
  local d="${REPO_ROOT}/infrastructure/terraform"
  terraform -chdir="$d" init -input=false >/dev/null 2>&1 || true
  local rds; rds="$(terraform -chdir="$d" output -raw rds_endpoint 2>/dev/null || echo "")"
  RDS_HOST="${rds%%:*}"; RDS_PORT="${rds##*:}"
  [ "$RDS_PORT" = "$rds" ] && RDS_PORT=5432 || true
  S3_FILE_BUCKET="$(terraform -chdir="$d" output -raw s3_file_bucket 2>/dev/null || echo "")"
  S3_AUDIT_BUCKET="$(terraform -chdir="$d" output -raw s3_audit_archive_bucket 2>/dev/null || echo "")"
  DDB_FILE_META="$(terraform -chdir="$d" output -raw dynamodb_file_metadata_table 2>/dev/null || echo "")"
  DDB_AUDIT="$(terraform -chdir="$d" output -raw dynamodb_audit_events_table 2>/dev/null || echo "")"
  DDB_NOTIF="$(terraform -chdir="$d" output -raw dynamodb_notifications_table 2>/dev/null || echo "")"
  DDB_FOLDERS="$(terraform -chdir="$d" output -raw dynamodb_folders_table 2>/dev/null || echo "")"
  DDB_VERSIONS="$(terraform -chdir="$d" output -raw dynamodb_file_versions_table 2>/dev/null || echo "")"
  DDB_SHARES="$(terraform -chdir="$d" output -raw dynamodb_file_shares_table 2>/dev/null || echo "")"
  IRSA_JSON="$(terraform -chdir="$d" output -json irsa_role_arns 2>/dev/null || echo "{}")"
  DB_USER="${DB_USER:-otterworks_admin}"
  if [ -z "${RDS_HOST}" ]; then
    warn "Terraform outputs unavailable; services will deploy without wired config."
  fi
  resolve_db_endpoint
}

# Where the *application* services send their SQL. Distinct from RDS_HOST, which
# stays pointed at the instance itself: creating and dropping databases is
# administrative work that has no business going through a connection pooler
# (CREATE/DROP DATABASE cannot run inside the transaction a pooled connection
# may already be in).
#
# Each service holds its own pool, so connections grow with tenants x services
# against a db.t3.micro that allows ~112 of them -- around ten awake tenants.
# PgBouncer in transaction mode makes that a function of concurrent SQL instead.
#
# Only used when the pooler is actually up: a tenant deployed against a
# nonexistent Service would fail every query, which is a far worse failure than
# using more connections than we would like. Set DB_VIA_PGBOUNCER=false to force
# services back onto the instance directly.
resolve_db_endpoint() {
  DB_ENDPOINT_HOST="${RDS_HOST}"
  DB_ENDPOINT_PORT="${RDS_PORT}"
  # Schema migrations take session-level advisory locks, which a transaction
  # pooler breaks; they get the pooler's session-mode port instead. Same host,
  # so this is still one bounded set of connections to RDS.
  DB_SESSION_PORT="${RDS_PORT}"

  [ "${DB_VIA_PGBOUNCER:-true}" = "true" ] || return 0
  kubectl -n "${PGBOUNCER_NAMESPACE:-otterworks-platform}" get svc pgbouncer >/dev/null 2>&1 || {
    warn "pgbouncer not found; wiring services straight to RDS (install with demo-platform/scripts/install-pgbouncer.sh)"
    return 0
  }

  DB_ENDPOINT_HOST="pgbouncer.${PGBOUNCER_NAMESPACE:-otterworks-platform}.svc.cluster.local"
  DB_ENDPOINT_PORT=6432
  DB_SESSION_PORT=6433
}

irsa_arn() { echo "${IRSA_JSON:-{}}" | jq -r --arg s "$1" '.[$s] // empty' 2>/dev/null; }

# ---------- Per-tenant AWS isolation ----------
# The shared per-service IRSA roles (infrastructure/terraform) can read and
# write the whole shared bucket/tables, and trust ONLY the golden namespace.
# Tenant pods run branch code, so each tenant gets its own role per AWS-using
# service: trust is an exact StringEquals on otterworks-<id>:<svc>, objects are
# limited to tenants/<id>/ in the shared buckets, and DynamoDB is limited to the
# tenant's own tables (cloned from the shared schemas). Every tenant role
# carries the TENANT_ROLE_BOUNDARY permissions boundary, so even a bad inline
# policy cannot reach the shared tables or another account resource.
TENANT_AWS_SERVICES="file-service notification-service audit-service"
TENANT_RESOURCE_PREFIX="otterworks-tenant-"
TENANT_S3_ROOT="tenants/"
TENANT_ROLE_BOUNDARY_NAME="otterworks-tenant-boundary"
TENANT_ROLE_POLICY_NAME="tenant-data"
declare -A TENANT_ROLE_ARNS=()

tenant_s3_prefix() { printf '%s%s/' "${TENANT_S3_ROOT}" "$(sanitize_id "$1")"; }
# IAM role names cap at 64 chars; long ids use a short stem plus a 64-bit hash
# of the full id. The "." separator never appears in a sanitized id, so a short
# id can never produce the same name as a long one (which would let one tenant
# rewrite the other's role).
tenant_role_name() {
  local sid name; sid="$(sanitize_id "$1")"
  name="${TENANT_RESOURCE_PREFIX}${sid}-$2"
  if [ "${#name}" -gt 64 ]; then
    name="${TENANT_RESOURCE_PREFIX}${sid:0:8}.$(printf '%s' "${sid}" | sha256sum | cut -c1-16)-$2"
  fi
  printf '%s' "${name}"
}
# <shared table> -> the tenant's copy, e.g. otterworks-file-metadata-dev ->
# otterworks-tenant-alice-file-metadata-dev.
tenant_table_name() { printf '%s%s-%s' "${TENANT_RESOURCE_PREFIX}" "$(sanitize_id "$1")" "${2#otterworks-}"; }

# Sets T_DDB_* (tenant table names) and T_S3_KEY_PREFIX. Needs load_infra_outputs.
set_tenant_aws_names() {
  local id="$1"
  T_S3_KEY_PREFIX="$(tenant_s3_prefix "${id}")"
  T_DDB_FILE_META="$(tenant_table_name "${id}" "${DDB_FILE_META}")"
  T_DDB_FOLDERS="$(tenant_table_name "${id}" "${DDB_FOLDERS}")"
  T_DDB_VERSIONS="$(tenant_table_name "${id}" "${DDB_VERSIONS}")"
  T_DDB_SHARES="$(tenant_table_name "${id}" "${DDB_SHARES}")"
  T_DDB_NOTIF="$(tenant_table_name "${id}" "${DDB_NOTIF}")"
  T_DDB_AUDIT="$(tenant_table_name "${id}" "${DDB_AUDIT}")"
}

# Prints the cluster OIDC issuer host (no scheme), or nothing.
cluster_oidc_host() {
  local url; url="$(terraform -chdir="${REPO_ROOT}/platform/terraform" output -raw oidc_provider_url 2>/dev/null || echo "")"
  if [ -z "${url}" ]; then
    url="$(aws eks describe-cluster --name "${EKS_CLUSTER}" --region "${AWS_REGION}" \
      --query 'cluster.identity.oidc.issuer' --output text 2>/dev/null || echo "")"
  fi
  [ "${url}" = "None" ] && url=""
  printf '%s' "${url#https://}"
}

# Trust policy: only <namespace>:<service> on this cluster's OIDC provider.
tenant_trust_policy() {
  local account="$1" oidc_host="$2" ns="$3" svc="$4"
  jq -n --arg p "arn:aws:iam::${account}:oidc-provider/${oidc_host}" --arg h "${oidc_host}" \
    --arg sub "system:serviceaccount:${ns}:${svc}" '{
    Version: "2012-10-17",
    Statement: [{
      Effect: "Allow",
      Principal: { Federated: $p },
      Action: "sts:AssumeRoleWithWebIdentity",
      Condition: { StringEquals: { ($h + ":sub"): $sub, ($h + ":aud"): "sts.amazonaws.com" } }
    }]
  }'
}

# Inline data policy for a tenant service role. Args: <account> <service>.
# Uses T_S3_KEY_PREFIX / T_DDB_* (set_tenant_aws_names) and S3_*_BUCKET.
# Each service gets the same actions as its shared Terraform role
# (infrastructure/terraform/main.tf), scoped to the tenant's prefix and tables.
tenant_data_policy() {
  local account="$1" svc="$2" tbl="arn:aws:dynamodb:${AWS_REGION}:${1}:table/"
  case "${svc}" in
    file-service)
      jq -n --arg b "arn:aws:s3:::${S3_FILE_BUCKET}" --arg pfx "${T_S3_KEY_PREFIX}" --arg t "${tbl}" \
        --argjson tables "$(printf '%s\n' "${T_DDB_FILE_META}" "${T_DDB_FOLDERS}" "${T_DDB_VERSIONS}" "${T_DDB_SHARES}" | jq -R . | jq -s .)" '{
        Version: "2012-10-17",
        Statement: [
          { Sid: "TenantObjects", Effect: "Allow",
            Action: ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
            Resource: ($b + "/" + $pfx + "*") },
          { Sid: "TenantList", Effect: "Allow", Action: "s3:ListBucket", Resource: $b,
            Condition: { StringLike: { "s3:prefix": [($pfx + "*")] } } },
          { Sid: "TenantTables", Effect: "Allow",
            Action: ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem",
                     "dynamodb:DeleteItem", "dynamodb:Query", "dynamodb:Scan"],
            Resource: [ $tables[] | ($t + .), ($t + . + "/index/*") ] }
        ]
      }' ;;
    notification-service)
      jq -n --arg r "${tbl}${T_DDB_NOTIF}" '{
        Version: "2012-10-17",
        Statement: [
          { Sid: "TenantTables", Effect: "Allow",
            Action: ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query"],
            Resource: [$r, ($r + "/index/*")] }
        ]
      }' ;;
    audit-service)
      jq -n --arg r "${tbl}${T_DDB_AUDIT}" --arg b "arn:aws:s3:::${S3_AUDIT_BUCKET}" --arg pfx "${T_S3_KEY_PREFIX}" '{
        Version: "2012-10-17",
        Statement: [
          { Sid: "TenantTables", Effect: "Allow",
            Action: ["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:Query",
                     "dynamodb:BatchWriteItem"],
            Resource: [$r, ($r + "/index/*")] },
          { Sid: "TenantArchive", Effect: "Allow", Action: "s3:PutObject",
            Resource: ($b + "/" + $pfx + "*") }
        ]
      }' ;;
    *) return 1 ;;
  esac
}

# Create <dst> with the key schema and indexes of the shared table <src>.
# Args: <src> <dst> <tenant id>. No-op if <dst> exists.
clone_table_schema() {
  local src="$1" dst="$2" id="$3" spec
  local status
  status="$(aws dynamodb describe-table --table-name "${dst}" --region "${AWS_REGION}" \
    --query 'Table.TableStatus' --output text 2>/dev/null || true)"
  if [ "${status}" = "DELETING" ]; then
    aws dynamodb wait table-not-exists --table-name "${dst}" --region "${AWS_REGION}" || return 1
  elif [ -n "${status}" ]; then
    # Existing (possibly still CREATING from an earlier attempt): wait for ACTIVE.
    aws dynamodb wait table-exists --table-name "${dst}" --region "${AWS_REGION}"
    return
  fi
  spec="$(aws dynamodb describe-table --table-name "${src}" --region "${AWS_REGION}" --output json \
    | jq --arg n "${dst}" --arg id "${id}" '.Table
      | { TableName: $n, BillingMode: "PAY_PER_REQUEST",
          AttributeDefinitions, KeySchema,
          Tags: [{ Key: "otterworks:tenant", Value: $id }] }
        + (if ((.GlobalSecondaryIndexes // []) | length) > 0
           then { GlobalSecondaryIndexes: [.GlobalSecondaryIndexes[] | { IndexName, KeySchema, Projection }] }
           else {} end)
        + (if ((.LocalSecondaryIndexes // []) | length) > 0
           then { LocalSecondaryIndexes: [.LocalSecondaryIndexes[] | { IndexName, KeySchema, Projection }] }
           else {} end)')" || return 1
  aws dynamodb create-table --region "${AWS_REGION}" --cli-input-json "${spec}" >/dev/null || return 1
  aws dynamodb wait table-exists --table-name "${dst}" --region "${AWS_REGION}"
}

# Delete a tenant's IAM roles and DynamoDB tables (teardown / reaper).
# Tenant role/table/prefix names derive from the shared Terraform outputs, so a
# blank output would silently skip a tenant resource. Prints the blank ones.
missing_shared_outputs() {
  local v
  for v in S3_FILE_BUCKET S3_AUDIT_BUCKET DDB_FILE_META DDB_FOLDERS DDB_VERSIONS \
           DDB_SHARES DDB_NOTIF DDB_AUDIT; do
    [ -n "${!v:-}" ] || printf '%s ' "${v}"
  done
}

# 0 = exists, 1 = definitely absent, 2 = lookup failed (throttling, denied...).
aws_resource_state() {
  local e; e="$("$@" 2>&1 >/dev/null)" && return 0
  case "${e}" in *NoSuchEntity*|*ResourceNotFoundException*) return 1 ;; esac
  return 2
}

# Deletes the tenant's roles, tables and tenants/<id>/ objects. Returns non-zero
# if anything could not be removed, so the caller keeps the id out of reuse and
# retries later.
# Delete every version and delete marker under a prefix. The file bucket is
# versioned, so a plain `s3 rm` would leave the tenant's data as noncurrent
# versions. DeleteObjects takes at most 1000 keys, and --max-items doesn't count
# delete markers, so each batch is capped and the prefix re-listed until empty.
purge_s3_prefix() {
  local b="$1" p="$2" listing batch out
  while :; do
    listing="$(aws s3api list-object-versions --bucket "${b}" --prefix "${p}" \
      --max-items 1000 --output json)" || return 1
    batch="$(printf '%s' "${listing:-{\}}" \
      | jq -c '{Objects: ([(.Versions // [])[], (.DeleteMarkers // [])[] | {Key, VersionId}] | .[:1000]), Quiet: true}')" \
      || return 1
    [ "$(printf '%s' "${batch}" | jq '.Objects | length')" -gt 0 ] || return 0
    # A full batch can exceed the 128 KiB per-argument limit, so pass a file.
    local f; f="$(mktemp)"
    printf '%s' "${batch}" > "${f}"
    out="$(aws s3api delete-objects --bucket "${b}" --delete "file://${f}" --output json)" \
      || { rm -f "${f}"; return 1; }
    rm -f "${f}"
    [ "$(printf '%s' "${out:-{\}}" | jq '(.Errors // []) | length')" -eq 0 ] || return 1
  done
}

delete_tenant_aws() {
  local id="$1" svc role pol t rc=0
  local missing; missing="$(missing_shared_outputs)"
  [ -z "${missing}" ] || { warn "  Terraform outputs unavailable (${missing% }); cannot clean up tenant ${id}"; return 1; }
  for svc in ${TENANT_AWS_SERVICES}; do
    role="$(tenant_role_name "${id}" "${svc}")"
    local st=0; aws_resource_state aws iam get-role --role-name "${role}" || st=$?
    [ "${st}" -eq 1 ] && continue
    [ "${st}" -eq 2 ] && { warn "  could not look up IAM role ${role}"; rc=1; continue; }
    for pol in $(aws iam list-role-policies --role-name "${role}" --query 'PolicyNames[]' --output text 2>/dev/null); do
      aws iam delete-role-policy --role-name "${role}" --policy-name "${pol}" >/dev/null 2>&1 || true
    done
    if aws iam delete-role --role-name "${role}" >/dev/null 2>&1; then
      log "  deleted IAM role ${role}"
    else
      warn "  failed to delete IAM role ${role}"; rc=1
    fi
  done
  for t in "${DDB_FILE_META}" "${DDB_FOLDERS}" "${DDB_VERSIONS}" "${DDB_SHARES}" "${DDB_NOTIF}" "${DDB_AUDIT}"; do
    t="$(tenant_table_name "${id}" "${t}")"
    local st=0; aws_resource_state aws dynamodb describe-table --table-name "${t}" --region "${AWS_REGION}" || st=$?
    [ "${st}" -eq 1 ] && continue
    [ "${st}" -eq 2 ] && { warn "  could not look up DynamoDB table ${t}"; rc=1; continue; }
    # Wait until it is gone so a re-checkout of this id can't pick up a table
    # that is still DELETING (or still holds the previous tenant's items).
    aws dynamodb delete-table --table-name "${t}" --region "${AWS_REGION}" >/dev/null 2>&1 || true
    if aws dynamodb wait table-not-exists --table-name "${t}" --region "${AWS_REGION}" >/dev/null 2>&1; then
      log "  deleted DynamoDB table ${t}"
    else
      warn "  failed to delete DynamoDB table ${t}"; rc=1
    fi
  done
  local b pfx; pfx="$(tenant_s3_prefix "${id}")"
  for b in "${S3_FILE_BUCKET}" "${S3_AUDIT_BUCKET}"; do
    purge_s3_prefix "${b}" "${pfx}" || { warn "  failed to purge s3://${b}/${pfx}"; rc=1; }
  done
  return "${rc}"
}

# Turn a per-tenant DB name (otterworks_a01) into an RFC-1123 fragment usable in
# Kubernetes resource names (otterworks-a01) so per-tenant Jobs/Secrets are named
# uniquely and concurrent teardowns don't collide on a shared resource name.
k8s_name_fragment() { printf '%s' "$1" | tr '[:upper:]_' '[:lower:]-'; }

# Create/replace a db-admin secret in a namespace WITHOUT ever putting the
# password on a process argv: the value is base64'd via a stdin pipe and the
# manifest is applied via stdin (heredoc), so it never appears in ps/cmdline.
# Requires DB_PASSWORD in the environment. Secret name defaults to
# tenant-db-admin but callers sharing a namespace (e.g. the reaper/teardown
# system namespace) MUST pass a unique name to avoid clobbering each other.
apply_db_admin_secret() {
  local ns="$1" name="${2:-tenant-db-admin}" b64
  b64="$(printf '%s' "${DB_PASSWORD}" | base64 | tr -d '\n')"
  kubectl -n "${ns}" apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: ${name}
type: Opaque
data:
  PGPASSWORD: ${b64}
EOF
}

# Drop a per-tenant database via an in-cluster Job in ${run_ns}. Callers MUST
# delete the tenant namespace first so no application pods are still connected
# (otherwise DROP DATABASE races the pods' connection-pool reconnects). Requires
# load_infra_outputs to have set RDS_HOST/RDS_PORT/DB_USER, and DB_PASSWORD set.
drop_tenant_db() {
  local db="$1" run_ns="$2" frag job secret
  frag="$(k8s_name_fragment "${db}")"
  job="tenant-db-drop-${frag}"
  secret="tenant-db-admin-${frag}"
  apply_db_admin_secret "${run_ns}" "${secret}"
  kubectl -n "${run_ns}" delete job "${job}" --ignore-not-found >/dev/null 2>&1 || true
  kubectl apply -n "${run_ns}" -f - >/dev/null <<YAML
apiVersion: batch/v1
kind: Job
metadata:
  name: ${job}
spec:
  backoffLimit: 1
  ttlSecondsAfterFinished: 120
  template:
    spec:
      restartPolicy: Never
      containers:
        - name: psql
          image: postgres:16-alpine
          env:
            - name: PGPASSWORD
              valueFrom: { secretKeyRef: { name: ${secret}, key: PGPASSWORD } }
          command: ["/bin/sh","-c"]
          args:
            - |
              CONN="host=${RDS_HOST} port=${RDS_PORT} dbname=otterworks user=${DB_USER} sslmode=prefer connect_timeout=10"
              psql "\$CONN" -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"${db}\" WITH (FORCE)"
          resources:
            requests: { cpu: 50m, memory: 64Mi }
            limits: { cpu: 200m, memory: 128Mi }
YAML
  local ok=1
  if kubectl -n "${run_ns}" wait --for=condition=complete "job/${job}" --timeout=90s >/dev/null 2>&1; then
    log "  database ${db} dropped."; ok=0
  else
    warn "  DB drop for ${db} did not confirm; last log lines:"
    kubectl -n "${run_ns}" logs "job/${job}" 2>/dev/null | tail -5 || true
  fi
  kubectl -n "${run_ns}" delete secret "${secret}" --ignore-not-found >/dev/null 2>&1 || true
  kubectl -n "${run_ns}" delete job "${job}" --ignore-not-found >/dev/null 2>&1 || true
  return "${ok}"
}

# Secret handling: values are collected into SECRET_KV and later written to a
# locked-down temp values file passed to helm via -f, so secret values never
# appear in the process argument list (ps / /proc/*/cmdline). Mirrors deploy-dev.sh.
add_secret() { SECRET_KV+=("$1" "$2"); }
urlencode()  { jq -rn --arg s "$1" '$s|@uri'; }

# Build per-service Helm --set flags (EXTRA_ARGS) + secret pairs (SECRET_KV) for
# a tenant. Requires these tenant-scoped globals to be set by the caller:
#   T_REDIS_HOST, T_MEILI_URL, T_DB_NAME, T_WIRE_EVENTING (true/false),
#   T_S3_KEY_PREFIX / T_DDB_* (set_tenant_aws_names), TENANT_ROLE_ARNS
build_helm_args() {
  local service=$1
  EXTRA_ARGS=()
  SECRET_KV=()

  # replicas=1 (cost control) and disable the per-service NetworkPolicy — the
  # tenant namespace ships ONE NetworkPolicy that allows intra-namespace traffic.
  EXTRA_ARGS+=(--set replicaCount=1 --set networkPolicy.enabled=false)
  # Force ClusterIP for EVERY service so no tenant gets its own LoadBalancer/ELB
  # (some charts, e.g. api-gateway, default to LoadBalancer). External access is
  # only ever through the ONE shared ingress. See docs/MULTI-TENANT-DEMO-PLAN.md §3.
  EXTRA_ARGS+=(--set service.type=ClusterIP)

  # Tenant pods never get the shared roles: only the tenant's own scoped role
  # (deploy-tenant.sh ensure_tenant_aws), or no AWS role at all.
  local role="${TENANT_ROLE_ARNS[$service]:-}"
  if [ -n "$role" ]; then EXTRA_ARGS+=(--set "serviceAccount.roleArn=${role}"); fi
  if [[ " ${JVM_SERVICES} " == *" ${service} "* ]]; then
    EXTRA_ARGS+=(--set resources.requests.memory=512Mi --set resources.limits.memory=1024Mi --set resources.limits.cpu=1000m)
  fi

  case "$service" in
    web-app|admin-dashboard)
      # SHARED ingress: frontends are ClusterIP (set above) + per-tenant ingress.
      EXTRA_ARGS+=(--set ingress.enabled=false)
      EXTRA_ARGS+=(--set-string config.API_GATEWAY_URL=http://api-gateway:8080)
      return 0 ;;
  esac

  local port="${CONTAINER_PORT[$service]:-}"
  if [ -n "$port" ]; then EXTRA_ARGS+=(--set "service.port=${port}" --set "service.targetPort=${port}"); fi
  EXTRA_ARGS+=(--set ingress.enabled=false)

  if [ -n "${JWT_SECRET}" ]; then
    case "$service" in
      api-gateway|auth-service|document-service|collab-service|admin-service)
        add_secret JWT_SECRET "${JWT_SECRET}" ;;
    esac
  fi

  local sns_topic=""; local sqs_notif=""
  if [ "${T_WIRE_EVENTING}" = "true" ]; then
    sns_topic="${SNS_TOPIC:-}"; sqs_notif="${SQS_NOTIF:-}"
  fi

  case "$service" in
    api-gateway) : ;;
    auth-service)
      EXTRA_ARGS+=(--set-string "config.SPRING_PROFILES_ACTIVE=prod")
      EXTRA_ARGS+=(--set-string "config.SPRING_DATASOURCE_URL=jdbc:postgresql://${DB_ENDPOINT_HOST}:${DB_ENDPOINT_PORT}/${T_DB_NAME}")
      EXTRA_ARGS+=(--set-string "config.SPRING_DATASOURCE_USERNAME=${DB_USER}")
      # Flyway runs on boot and holds a session-level advisory lock for the
      # length of the migration, so it gets its own datasource on the pooler's
      # session port; the application's own queries stay on the transaction one.
      EXTRA_ARGS+=(--set-string "config.SPRING_FLYWAY_URL=jdbc:postgresql://${DB_ENDPOINT_HOST}:${DB_SESSION_PORT}/${T_DB_NAME}")
      EXTRA_ARGS+=(--set-string "config.SPRING_FLYWAY_USER=${DB_USER}")
      add_secret SPRING_FLYWAY_PASSWORD "${DB_PASSWORD}"
      add_secret SPRING_DATASOURCE_PASSWORD "${DB_PASSWORD}" ;;
    file-service)
      EXTRA_ARGS+=(--set-string "config.AWS_REGION=${AWS_REGION}")
      EXTRA_ARGS+=(--set-string "config.S3_BUCKET=${S3_FILE_BUCKET}")
      EXTRA_ARGS+=(--set-string "config.S3_KEY_PREFIX=${T_S3_KEY_PREFIX}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_TABLE=${T_DDB_FILE_META}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_FOLDERS_TABLE=${T_DDB_FOLDERS}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_VERSIONS_TABLE=${T_DDB_VERSIONS}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_SHARES_TABLE=${T_DDB_SHARES}")
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379")
      EXTRA_ARGS+=(--set-string "config.SNS_TOPIC_ARN=${sns_topic}") ;;
    document-service)
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379")
      EXTRA_ARGS+=(--set-string "config.DOC_SVC_AWS_REGION=${AWS_REGION}")
      EXTRA_ARGS+=(--set-string "config.DOC_SVC_SNS_TOPIC_ARN=${sns_topic}")
      add_secret DOC_SVC_DATABASE_URL "postgresql+asyncpg://$(urlencode "${DB_USER}"):$(urlencode "${DB_PASSWORD}")@${DB_ENDPOINT_HOST}:${DB_ENDPOINT_PORT}/${T_DB_NAME}" ;;
    collab-service)
      EXTRA_ARGS+=(--set-string "config.HTTP_PORT=8084" --set-string "config.NODE_ENV=production")
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379") ;;
    notification-service)
      EXTRA_ARGS+=(--set-string "config.AWS_REGION=${AWS_REGION}")
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_TABLE_NOTIFICATIONS=${T_DDB_NOTIF}")
      EXTRA_ARGS+=(--set-string "config.SNS_TOPIC_ARN=${sns_topic}")
      EXTRA_ARGS+=(--set-string "config.SQS_QUEUE_URL=${sqs_notif}") ;;
    search-service)
      EXTRA_ARGS+=(--set-string "config.AWS_REGION=${AWS_REGION}")
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379")
      EXTRA_ARGS+=(--set-string "config.HOST=0.0.0.0" --set-string "config.PORT=8087")
      EXTRA_ARGS+=(--set-string "config.MEILISEARCH_URL=${T_MEILI_URL}")
      EXTRA_ARGS+=(--set-string "config.REQUIRE_AUTH=false" --set-string "config.SQS_ENABLED=false") ;;
    analytics-service)
      EXTRA_ARGS+=(--set-string "config.AWS_REGION=${AWS_REGION}")
      # Drop the nightly usage-rollup CronJob for ephemeral tenants: it is the
      # batch->event-driven demo's "before" state, unrelated to multi-tenant
      # isolation, and just burns ResourceQuota on short-lived tenants.
      EXTRA_ARGS+=(--set cronjob.enabled=false)
      EXTRA_ARGS+=(--set-string "config.ANALYTICS_HOST=0.0.0.0" --set-string "config.PORT=8088")
      # Third migration path, and the quietest: AnalyticsDb.migrate() runs Flyway
      # from the same DATABASE_URL as the Slick pool, and a failed migration
      # falls back to the in-memory store instead of crashing -- so getting this
      # wrong loses the tenant's analytics data without any pod ever going
      # unhealthy. Session port for the whole service, as with Rails. Slick here
      # opens connections per query rather than holding a pool, so this costs
      # the session pooler far less than the connection count suggests.
      EXTRA_ARGS+=(--set-string "config.DATABASE_URL=jdbc:postgresql://${DB_ENDPOINT_HOST}:${DB_SESSION_PORT}/${T_DB_NAME}")
      EXTRA_ARGS+=(--set-string "config.DATABASE_USER=${DB_USER}")
      add_secret DATABASE_PASSWORD "${DB_PASSWORD}" ;;
    admin-service)
      # Rails takes a session-level advisory lock in `db:migrate`, which runs
      # from the image's CMD on every boot and shares one connection URL with
      # the app -- so the whole service uses the session-mode port.
      EXTRA_ARGS+=(--set-string "config.DATABASE_HOST=${DB_ENDPOINT_HOST}" --set-string "config.DATABASE_PORT=${DB_SESSION_PORT}")
      EXTRA_ARGS+=(--set-string "config.DATABASE_USER=${DB_USER}")
      EXTRA_ARGS+=(--set-string "config.RAILS_ENV=production" --set-string "config.RAILS_LOG_TO_STDOUT=true")
      # Settings (auto-investigate, Devin credentials) and chaos flags live in
      # the tenant's Redis.
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379")
      add_secret DATABASE_PASSWORD "${DB_PASSWORD}"
      add_secret SECRET_KEY_BASE "${SECRET_KEY_BASE}" ;;
    audit-service)
      EXTRA_ARGS+=(--set-string "config.Aws__Region=${AWS_REGION}")
      EXTRA_ARGS+=(--set-string "config.Aws__DynamoDbTable=${T_DDB_AUDIT}")
      EXTRA_ARGS+=(--set-string "config.Aws__S3ArchiveBucket=${S3_AUDIT_BUCKET}")
      EXTRA_ARGS+=(--set-string "config.Aws__S3KeyPrefix=${T_S3_KEY_PREFIX}") ;;
    report-service)
      EXTRA_ARGS+=(--set-string "config.DB_HOST=${DB_ENDPOINT_HOST}" --set-string "config.DB_PORT=${DB_ENDPOINT_PORT}")
      EXTRA_ARGS+=(--set-string "config.DB_NAME=${T_DB_NAME}" --set-string "config.DB_USER=${DB_USER}")
      add_secret DB_PASSWORD "${DB_PASSWORD}" ;;
  esac
}
