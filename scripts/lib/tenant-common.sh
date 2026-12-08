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
#       * shared S3 buckets (per-tenant prefix) + per-tenant DynamoDB tables,
#         reached only through per-tenant IRSA roles (ensure_tenant_aws)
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

# Load shared application-infra Terraform outputs (RDS/Redis/S3/DynamoDB/SNS/SQS).
# Same source of truth as deploy-dev.sh.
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

# Per-tenant AWS isolation ------------------------------------------------------
# The shared per-service IRSA roles (infrastructure/terraform, otterworks-<svc>-dev)
# trust ONLY the golden namespace: their policies reach the whole shared buckets
# and tables, and tenant pods run code from any workshop-*/demo-* branch. Each
# tenant service instead gets its own role that trusts exactly one service
# account (StringEquals sub) and whose policy is derived from the shared one with
# every resource narrowed to the tenant:
#   S3        bucket/*         -> bucket/tenants/<sid>/*  (ListBucket by s3:prefix)
#   DynamoDB  table/<name>     -> table/otterworks-tenant-<sid>.<name> (own copy)
#   anything else (SNS/SQS/SES/Cognito/...) is dropped; tenants run with it off.
# Every tenant role also carries the TENANT_PERMISSIONS_BOUNDARY policy
# (demo-platform/infra/terraform), so it can never reach shared data even if
# its inline policy were edited.
TENANT_AWS_PREFIX="otterworks-tenant-"
TENANT_ROLE_POLICY_NAME="tenant-scoped"
TENANT_PERMISSIONS_BOUNDARY_NAME="${TENANT_PERMISSIONS_BOUNDARY_NAME:-otterworks-tenant-boundary}"
declare -A TENANT_ROLE_ARNS=()

# IAM role names cap at 64 chars; long tenant ids fall back to a stable hash.
# The "_" marker keeps hashed names out of the literal-id space (sanitize_id
# never emits "_"), so no tenant id can name another tenant's role.
tenant_role_name() {
  local sid="$1" svc="$2" name h
  name="${TENANT_AWS_PREFIX}${sid}.${svc}"
  if [ "${#name}" -gt 64 ]; then
    h="$(printf '%s' "${sid}" | { sha256sum 2>/dev/null || shasum -a 256; } | cut -c1-16)"
    [ "${#h}" -eq 16 ] || { err "no sha256sum/shasum to name the role of tenant ${sid}"; return 1; }
    name="${TENANT_AWS_PREFIX}_${h}.${svc}"
  fi
  printf '%s' "${name}"
}

# Trust policy admitting exactly system:serviceaccount:<ns>:<svc>. No wildcard.
tenant_trust_policy() {
  local oidc_arn="$1" oidc_url="$2" ns="$3" svc="$4"
  jq -nc --arg arn "${oidc_arn}" --arg url "${oidc_url}" --arg sub "system:serviceaccount:${ns}:${svc}" '{
    Version: "2012-10-17",
    Statement: [{
      Effect: "Allow",
      Action: "sts:AssumeRoleWithWebIdentity",
      Principal: { Federated: $arn },
      Condition: { StringEquals: { ($url + ":sub"): $sub, ($url + ":aud"): "sts.amazonaws.com" } }
    }]
  }'
}

# Shared service policy (stdin) -> the same policy narrowed to tenant <sid>.
# Prints an empty Statement list when nothing in the shared policy is tenant-safe.
tenant_scoped_policy() {
  local sid="$1"
  jq -c --arg sid "${sid}" --arg tp "${TENANT_AWS_PREFIX}${sid}." '
    def arr: if type == "array" then . else [.] end;
    {Version: "2012-10-17", Statement: [
      .Statement[]
      | select(.Effect == "Allow")
      | (.Action | arr) as $acts
      | (.Resource | arr) as $res
      | if all($acts[]; startswith("s3:")) then
          ([$acts[] | select(. != "s3:ListBucket")] as $obj
           | (if ($obj | length) > 0 then
                {Effect: "Allow", Action: $obj,
                 Resource: [$res[] | select(endswith("/*")) | sub("/\\*$"; "/tenants/\($sid)/*")]}
              else empty end),
             (if ($acts | index("s3:ListBucket")) != null then
                {Effect: "Allow", Action: ["s3:ListBucket"],
                 Resource: [$res[] | select(contains("/") | not)],
                 Condition: {StringLike: {"s3:prefix": ["tenants/\($sid)/", "tenants/\($sid)/*"]}}}
              else empty end))
        elif all($acts[]; startswith("dynamodb:")) then
          {Effect: "Allow", Action: $acts,
           Resource: [$res[] | select(test(":table/[^*/]+(/index/\\*)?$")) | sub(":table/"; ":table/\($tp)")]}
        else empty end
      | select((.Resource | length) > 0)
    ]}'
}

# Copy a shared table's key schema/indexes to the tenant's own table (idempotent).
ensure_tenant_table() {
  local shared="$1" table="$2" sid="$3" input status
  status="$(aws dynamodb describe-table --table-name "${table}" --region "${AWS_REGION}" \
    --query Table.TableStatus --output text 2>/dev/null || echo "")"
  case "${status}" in
    "") ;;
    # A just-freed id's table is still going away; never hand it to the next tenant.
    DELETING) aws dynamodb wait table-not-exists --table-name "${table}" --region "${AWS_REGION}" || return 1 ;;
    ACTIVE) return 0 ;;
    *) aws dynamodb wait table-exists --table-name "${table}" --region "${AWS_REGION}"; return ;;
  esac
  input="$(aws dynamodb describe-table --table-name "${shared}" --region "${AWS_REGION}" --output json 2>/dev/null \
    | jq -c --arg t "${table}" --arg sid "${sid}" '.Table
      | {TableName: $t, BillingMode: "PAY_PER_REQUEST", AttributeDefinitions, KeySchema,
         Tags: [{Key: "otterworks:tenant", Value: $sid}]}
        + (if .GlobalSecondaryIndexes then {GlobalSecondaryIndexes: [.GlobalSecondaryIndexes[] | {IndexName, KeySchema, Projection}]} else {} end)
        + (if .LocalSecondaryIndexes then {LocalSecondaryIndexes: [.LocalSecondaryIndexes[] | {IndexName, KeySchema, Projection}]} else {} end)')"
  [ -n "${input}" ] || { err "cannot describe shared table ${shared}"; return 1; }
  aws dynamodb create-table --region "${AWS_REGION}" --cli-input-json "${input}" >/dev/null || return 1
  aws dynamodb wait table-exists --table-name "${table}" --region "${AWS_REGION}" || return 1
  log "  DynamoDB: created ${table}"
}

# Create/refresh tenant <sid>'s scoped roles (and the tables they reference) for
# the given services; fills TENANT_ROLE_ARNS[svc]. Requires AWS_ACCOUNT_ID.
ensure_tenant_aws() {
  local sid="$1" ns="$2" oidc_url="$3"; shift 3
  local oidc_arn="arn:aws:iam::${AWS_ACCOUNT_ID}:oidc-provider/${oidc_url}"
  local boundary="arn:aws:iam::${AWS_ACCOUNT_ID}:policy/${TENANT_PERMISSIONS_BOUNDARY_NAME}"
  local svc shared_doc policy trust role table arn errf
  errf="$(mktemp)"
  for svc in "$@"; do
    # No shared role (api-gateway, web-app, ...) means no AWS access to scope.
    # Any other failure must stop the deploy rather than start pods unwired.
    if ! shared_doc="$(aws iam get-role-policy --role-name "otterworks-${svc}-dev" --policy-name "otterworks-${svc}-policy" \
        --query PolicyDocument --output json 2>"${errf}")"; then
      grep -q NoSuchEntity "${errf}" && continue
      err "cannot read the otterworks-${svc}-dev policy: $(cat "${errf}")"; rm -f "${errf}"; return 1
    fi
    policy="$(printf '%s' "${shared_doc}" | tenant_scoped_policy "${sid}")" || return 1
    [ "$(printf '%s' "${policy}" | jq '.Statement | length')" -gt 0 ] || continue

    for table in $(printf '%s' "${policy}" | jq -r --arg tp ":table/${TENANT_AWS_PREFIX}${sid}." \
        '[.Statement[].Resource[] | select(contains($tp) and (contains("/index/") | not)) | split(":table/")[1]] | unique[]'); do
      ensure_tenant_table "${table#"${TENANT_AWS_PREFIX}${sid}."}" "${table}" "${sid}" || return 1
    done

    role="$(tenant_role_name "${sid}" "${svc}")" || return 1
    trust="$(tenant_trust_policy "${oidc_arn}" "${oidc_url}" "${ns}" "${svc}")"
    if aws iam get-role --role-name "${role}" >/dev/null 2>&1; then
      aws iam update-assume-role-policy --role-name "${role}" --policy-document "${trust}" >/dev/null || return 1
    else
      aws iam create-role --role-name "${role}" --assume-role-policy-document "${trust}" \
        --permissions-boundary "${boundary}" --tags "Key=otterworks:tenant,Value=${sid}" >/dev/null || return 1
    fi
    aws iam put-role-policy --role-name "${role}" --policy-name "${TENANT_ROLE_POLICY_NAME}" \
      --policy-document "${policy}" >/dev/null || return 1
    arn="arn:aws:iam::${AWS_ACCOUNT_ID}:role/${role}"
    TENANT_ROLE_ARNS["${svc}"]="${arn}"
    log "  IRSA: ${svc} -> ${role} (trusts only system:serviceaccount:${ns}:${svc})"
  done
  rm -f "${errf}"
}

# Delete everything ensure_tenant_aws created for tenant <sid> -- roles, tables
# and the tenant's objects -- so a later tenant reusing the id starts empty.
# Idempotent; returns non-zero if anything could not be found out or deleted.
delete_tenant_aws() {
  local sid="$1" svc role table bucket doc tables purged errf rc=0
  errf="$(mktemp)"
  for svc in "${BACKEND_SERVICES[@]}"; do
    role="$(tenant_role_name "${sid}" "${svc}")" || { rc=1; continue; }
    if ! aws iam get-role --role-name "${role}" >/dev/null 2>"${errf}"; then
      grep -q NoSuchEntity "${errf}" || { warn "  cannot look up ${role}: $(cat "${errf}")"; rc=1; }
      continue
    fi
    if ! doc="$(aws iam get-role-policy --role-name "${role}" --policy-name "${TENANT_ROLE_POLICY_NAME}" \
        --query PolicyDocument --output json 2>"${errf}")"; then
      grep -q NoSuchEntity "${errf}" || { warn "  cannot read ${role} policy: $(cat "${errf}")"; rc=1; continue; }
      doc='{"Statement":[]}'
    fi
    # Flip every statement to Deny before purging, so live sessions cannot write
    # behind the purge; the Deny copy still names the buckets for a retry.
    if [ "$(jq '.Statement | length' <<<"${doc}")" -gt 0 ]; then
      aws iam put-role-policy --role-name "${role}" --policy-name "${TENANT_ROLE_POLICY_NAME}" \
        --policy-document "$(jq -c '.Statement[].Effect = "Deny"' <<<"${doc}")" >/dev/null \
        || { warn "  failed to revoke ${role}"; rc=1; continue; }
    fi
    purged=true
    for bucket in $(jq -r --arg sfx "/tenants/${sid}/*" '[.Statement[]?.Resource[]? | select(startswith("arn:aws:s3:::") and endswith($sfx))
        | ltrimstr("arn:aws:s3:::") | split("/")[0]] | unique[]' <<<"${doc}"); do
      if aws s3 rm "s3://${bucket}/tenants/${sid}/" --recursive --region "${AWS_REGION}" >/dev/null; then
        log "  S3: emptied s3://${bucket}/tenants/${sid}/"
      else
        warn "  failed to empty s3://${bucket}/tenants/${sid}/"; purged=false
      fi
    done
    # Keep the role when a purge failed: its policy is how a retry finds the bucket.
    [ "${purged}" = true ] || { rc=1; continue; }
    aws iam delete-role-policy --role-name "${role}" --policy-name "${TENANT_ROLE_POLICY_NAME}" >/dev/null 2>&1 || true
    if aws iam delete-role --role-name "${role}" >/dev/null; then log "  IRSA: deleted ${role}"; else warn "  failed to delete ${role}"; rc=1; fi
  done
  if ! tables="$(aws dynamodb list-tables --region "${AWS_REGION}" --output json 2>"${errf}")"; then
    warn "  cannot list DynamoDB tables: $(cat "${errf}")"; rc=1; tables='{}'
  fi
  for table in $(jq -r --arg p "${TENANT_AWS_PREFIX}${sid}." '.TableNames[]? | select(startswith($p))' <<<"${tables}"); do
    if aws dynamodb delete-table --table-name "${table}" --region "${AWS_REGION}" >/dev/null; then
      log "  DynamoDB: deleted ${table}"
    else
      warn "  failed to delete ${table}"; rc=1
    fi
  done
  rm -f "${errf}"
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
#   T_S3_PREFIX, T_TABLE_PREFIX, and TENANT_ROLE_ARNS (ensure_tenant_aws)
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

  # Only ever the tenant's own scoped role (ensure_tenant_aws); never a shared one.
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
      EXTRA_ARGS+=(--set-string "config.S3_KEY_PREFIX=${T_S3_PREFIX}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_TABLE=${T_TABLE_PREFIX}${DDB_FILE_META}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_FOLDERS_TABLE=${T_TABLE_PREFIX}${DDB_FOLDERS}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_VERSIONS_TABLE=${T_TABLE_PREFIX}${DDB_VERSIONS}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_SHARES_TABLE=${T_TABLE_PREFIX}${DDB_SHARES}")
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
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_TABLE_NOTIFICATIONS=${T_TABLE_PREFIX}${DDB_NOTIF}")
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
      EXTRA_ARGS+=(--set-string "config.Aws__DynamoDbTable=${T_TABLE_PREFIX}${DDB_AUDIT}")
      EXTRA_ARGS+=(--set-string "config.Aws__S3ArchiveBucket=${S3_AUDIT_BUCKET}")
      EXTRA_ARGS+=(--set-string "config.Aws__S3KeyPrefix=${T_S3_PREFIX}") ;;
    report-service)
      EXTRA_ARGS+=(--set-string "config.DB_HOST=${DB_ENDPOINT_HOST}" --set-string "config.DB_PORT=${DB_ENDPOINT_PORT}")
      EXTRA_ARGS+=(--set-string "config.DB_NAME=${T_DB_NAME}" --set-string "config.DB_USER=${DB_USER}")
      add_secret DB_PASSWORD "${DB_PASSWORD}" ;;
  esac
}
