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
#       * per-tenant RDS database + role   -> isolates all Postgres-backed services
#         (services log in as otterworks_<id>_app, which owns only that
#         database; the RDS master credential never leaves the runner)
#   - per-tenant JWT_SECRET / SECRET_KEY_BASE, never the platform values
#       * shared S3 bucket / DynamoDB tables (dev) reused via shared IRSA roles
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
# Ids like `system` map onto a platform namespace (master DB Jobs/Secrets, the
# reaper, the pooler); deploying or tearing down such a "tenant" would hit those.
reject_platform_namespace() {
  case " ${SYSTEM_NAMESPACE} ${PGBOUNCER_NAMESPACE:-otterworks-platform} " in
    *" $1 "*) err "namespace $1 belongs to the platform; pick another tenant id"; return 1 ;;
  esac
}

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

  # Tenant roles are not in the pooler's userlist; it resolves them with
  # auth_query (demo-platform/k8s/pgbouncer.yaml). A pooler installed before
  # that would reject every tenant login, so go direct until it is reinstalled.
  if ! kubectl -n "${PGBOUNCER_NAMESPACE:-otterworks-platform}" get configmap pgbouncer-config \
        -o jsonpath='{.data.pgbouncer\.ini}' 2>/dev/null | grep -Eq '^[[:space:]]*auth_query[[:space:]]*='; then
    warn "pgbouncer has no auth_query (cannot log in tenant DB roles); wiring services straight to RDS. Re-run demo-platform/scripts/install-pgbouncer.sh"
    return 0
  fi
  # The ConfigMap changes before the pods do; replicas still on the old config
  # would reject tenant roles.
  if ! kubectl -n "${PGBOUNCER_NAMESPACE:-otterworks-platform}" rollout status deploy/pgbouncer --timeout=60s >/dev/null 2>&1; then
    warn "pgbouncer rollout not complete; wiring services straight to RDS for this deploy"
    return 0
  fi

  DB_ENDPOINT_HOST="pgbouncer.${PGBOUNCER_NAMESPACE:-otterworks-platform}.svc.cluster.local"
  DB_ENDPOINT_PORT=6432
  DB_SESSION_PORT=6433
}

# Deployments in <ns> with a pod started before one of its envFrom Secrets was
# last written: those pods still hold the old values (e.g. the platform keys or
# master login of a deploy that predates per-tenant credentials) because the
# Secret name, and so the pod template, did not change. Pods restarted after the
# write are newer, so a redeploy that changes nothing lists nothing.
stale_secret_deploys() {
  local ns="$1" written
  written="$(kubectl -n "${ns}" get secrets -o json --show-managed-fields 2>/dev/null | jq -c '[.items[] | {key: .metadata.name,
    value: ([.metadata.creationTimestamp, .metadata.managedFields[]?.time] | map(select(. != null)) | max)}] | from_entries')" || return 0
  kubectl -n "${ns}" get pods -o json 2>/dev/null | jq -r --argjson w "${written:-{\}}" '
    .items[] | .metadata.creationTimestamp as $born
    | select([.spec.containers[].envFrom[]?.secretRef.name // empty | $w[.] // empty] | any(. >= $born))
    | .metadata.ownerReferences[]? | select(.kind == "ReplicaSet") | .name | sub("-[a-z0-9]+$"; "")' | sort -u
}

irsa_arn() { echo "${IRSA_JSON:-{}}" | jq -r --arg s "$1" '.[$s] // empty' 2>/dev/null; }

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
# An optional third argument adds the tenant role's password as
# TENANT_DB_PASSWORD (for the provisioning Job).
apply_db_admin_secret() {
  local ns="$1" name="${2:-tenant-db-admin}" tenant_pw="${3:-}" b64 tb64=""
  b64="$(printf '%s' "${DB_PASSWORD}" | base64 | tr -d '\n')"
  [ -z "${tenant_pw}" ] || tb64="$(printf '%s' "${tenant_pw}" | base64 | tr -d '\n')"
  kubectl -n "${ns}" apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: ${name}
type: Opaque
data:
  PGPASSWORD: ${b64}
${tb64:+  TENANT_DB_PASSWORD: ${tb64}}
EOF
}

# ------------------------------------------------------------------------------
# Per-tenant credentials
#
# Each tenant gets its own JWT signing key, Rails SECRET_KEY_BASE and Postgres
# login, generated once and kept in Secrets in the tenant's own namespace so
# redeploys reuse them. Nothing is inherited from the runner: the platform
# JWT_SECRET would let a token (or a key read from env) minted in one tenant
# work in every other one, and the RDS master password would let any tenant pod
# open every tenant's database. The master password stays in the runner and in
# short-lived Jobs in ${SYSTEM_NAMESPACE}, which tenant workloads cannot read.
# ------------------------------------------------------------------------------
TENANT_APP_SECRET="tenant-app-secrets"
TENANT_DB_SECRET="tenant-db-credentials"
# Postgres truncates identifiers past 63 bytes but compares login names in full.
PG_IDENTIFIER_MAX=63

# Load Secret <name> in <ns> into TENANT_SECRET_JSON ({key: decoded value}),
# creating it first when it does not exist. The remaining arguments are KEY
# BYTES pairs: each key gets `openssl rand -hex BYTES`. Never rotates: a stored
# Secret with a missing or empty key fails instead of being overwritten, and a
# concurrent deploy that created it first wins. Values only travel on stdin.
load_or_create_tenant_secret() {
  local ns="$1" name="$2" json i
  shift 2
  local spec=("$@")
  TENANT_SECRET_JSON=""
  json="$(kubectl -n "${ns}" get secret "${name}" --ignore-not-found -o json)" \
    || { err "cannot read secret ${ns}/${name}"; return 1; }
  if [ -z "${json}" ]; then
    {
      printf 'apiVersion: v1\nkind: Secret\nmetadata:\n  name: %s\ntype: Opaque\nstringData:\n' "${name}"
      for ((i = 0; i < ${#spec[@]}; i += 2)); do
        printf '  %s: "%s"\n' "${spec[i]}" "$(openssl rand -hex "${spec[i+1]}")"
      done
    } | kubectl -n "${ns}" create -f - >/dev/null 2>&1 || true
    json="$(kubectl -n "${ns}" get secret "${name}" -o json)" \
      || { err "cannot create secret ${ns}/${name}"; return 1; }
  fi
  TENANT_SECRET_JSON="$(jq -c '.data // {} | map_values(@base64d)' <<<"${json}")" \
    || { err "secret ${ns}/${name} does not decode"; return 1; }
  for ((i = 0; i < ${#spec[@]}; i += 2)); do
    jq -e --arg k "${spec[i]}" '(.[$k] // "") != ""' <<<"${TENANT_SECRET_JSON}" >/dev/null \
      || { err "secret ${ns}/${name} has no ${spec[i]}; refusing to rotate it"; return 1; }
  done
}

# Set JWT_SECRET, SECRET_KEY_BASE, T_DB_USER and T_DB_PASSWORD for tenant
# namespace <ns> / database <db>, discarding anything the caller inherited.
ensure_tenant_credentials() {
  local ns="$1" db="$2"
  unset JWT_SECRET SECRET_KEY_BASE T_DB_PASSWORD
  load_or_create_tenant_secret "${ns}" "${TENANT_APP_SECRET}" JWT_SECRET 32 SECRET_KEY_BASE 64 || return 1
  JWT_SECRET="$(jq -r .JWT_SECRET <<<"${TENANT_SECRET_JSON}")"
  SECRET_KEY_BASE="$(jq -r .SECRET_KEY_BASE <<<"${TENANT_SECRET_JSON}")"
  load_or_create_tenant_secret "${ns}" "${TENANT_DB_SECRET}" password 32 || return 1
  T_DB_PASSWORD="$(jq -r .password <<<"${TENANT_SECRET_JSON}")"
  TENANT_SECRET_JSON=""
  # Derived from the database name so teardown and the reaper, which only know
  # the database, drop the matching role.
  T_DB_USER="${db}_app"
  [ "${#T_DB_USER}" -le "${PG_IDENTIFIER_MAX}" ] \
    || { err "tenant DB role ${T_DB_USER} exceeds ${PG_IDENTIFIER_MAX} characters"; return 1; }
}

# psql script provisioning one tenant's database and login role. Run as the RDS
# master against dbname=otterworks with -v db=<db> -v role=<role> and the
# role's password in TENANT_DB_PASSWORD (read with \getenv, never on an argv).
#
# The role owns only its database; PUBLIC loses CONNECT on every database the
# master administers, so the role cannot open the golden database or another
# tenant's. Its password is set as a SCRAM-SHA-256 verifier computed here, and
# the same verifier is stored for PgBouncer's auth_query: the pooler can then
# log tenants in (SCRAM pass-through) without any plaintext password stored in
# the database, which RDS's master could not otherwise provide (no pg_authid).
# Idempotent: a redeploy with the same password keeps the stored verifier.
tenant_db_provision_sql() {
  cat <<'SQL'
\set ON_ERROR_STOP on
\set VERBOSITY terse
\getenv pw TENANT_DB_PASSWORD
\if :{?pw}
\else
  \set pw ''
\endif
SELECT :'pw' <> '' AS has_pw \gset
\if :has_pw
\else
  \echo 'TENANT_DB_PASSWORD is empty'
  SELECT 'abort: TENANT_DB_PASSWORD is empty'::int;
\endif

-- RFC 7677 / PostgreSQL SCRAM-SHA-256 verifier for an ASCII password.
CREATE FUNCTION pg_temp.hmac_sha256(k bytea, m bytea) RETURNS bytea
LANGUAGE plpgsql IMMUTABLE STRICT AS $f$
DECLARE ipad bytea; opad bytea;
BEGIN
  IF length(k) > 64 THEN k := sha256(k); END IF;
  k := k || decode(repeat('00', 64 - length(k)), 'hex');
  ipad := k; opad := k;
  FOR i IN 0..63 LOOP
    ipad := set_byte(ipad, i, get_byte(k, i) # 54);
    opad := set_byte(opad, i, get_byte(k, i) # 92);
  END LOOP;
  RETURN sha256(opad || sha256(ipad || m));
END $f$;
CREATE FUNCTION pg_temp.scram_verifier(pw text, salt bytea, iterations int) RETURNS text
LANGUAGE plpgsql IMMUTABLE STRICT AS $f$
DECLARE k bytea := convert_to(pw, 'UTF8'); ipad bytea; opad bytea; u bytea; acc bit(256); salted bytea;
BEGIN
  IF length(k) > 64 THEN k := sha256(k); END IF;
  k := k || decode(repeat('00', 64 - length(k)), 'hex');
  ipad := k; opad := k;
  FOR i IN 0..63 LOOP
    ipad := set_byte(ipad, i, get_byte(k, i) # 54);
    opad := set_byte(opad, i, get_byte(k, i) # 92);
  END LOOP;
  -- Hi() = PBKDF2-HMAC-SHA256, one block; the HMAC pads are reused per round.
  u := sha256(opad || sha256(ipad || salt || '\x00000001'::bytea));
  acc := ('x' || encode(u, 'hex'))::bit(256);
  FOR i IN 2..iterations LOOP
    u := sha256(opad || sha256(ipad || u));
    acc := acc # ('x' || encode(u, 'hex'))::bit(256);
  END LOOP;
  SELECT decode(string_agg(lpad(to_hex(substring(acc FROM 1 + 32 * j FOR 32)::bit(32)::int::bigint & 4294967295), 8, '0'), '' ORDER BY j), 'hex')
    INTO salted FROM generate_series(0, 7) j;
  RETURN format('SCRAM-SHA-256$%s:%s$%s:%s', iterations, encode(salt, 'base64'),
                encode(sha256(pg_temp.hmac_sha256(salted, 'Client Key')), 'base64'),
                encode(pg_temp.hmac_sha256(salted, 'Server Key'), 'base64'));
END $f$;

-- Attributes are only set at creation: a non-superuser master may not name
-- SUPERUSER/REPLICATION/BYPASSRLS at all, and their defaults are off.
SELECT format('CREATE ROLE %I LOGIN', :'role')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'role') \gexec
-- A role of this name that carries attributes or memberships we did not give
-- it (made by hand, or tampered with) must not get the tenant's password.
SELECT (r.rolsuper OR r.rolreplication OR r.rolbypassrls OR r.rolcreaterole OR r.rolcreatedb
        OR EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = r.oid)) AS role_tainted
  FROM pg_roles r WHERE r.rolname = :'role' \gset
\if :role_tainted
  \echo 'tenant role has elevated attributes or role memberships; refusing to provision'
  SELECT 'abort: tenant role is privileged'::int;
\endif

-- Master-only store PgBouncer's auth_query reads (verifiers, never passwords).
CREATE SCHEMA IF NOT EXISTS pgbouncer;
REVOKE ALL ON SCHEMA pgbouncer FROM PUBLIC;
CREATE TABLE IF NOT EXISTS pgbouncer.tenant_credentials (
  usename    name PRIMARY KEY,
  passwd     text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON pgbouncer.tenant_credentials FROM PUBLIC;
-- Keep the stored verifier while it still matches the password, so a redeploy
-- changes nothing PgBouncer or running pods depend on.
SELECT coalesce(
         (SELECT c.passwd FROM pgbouncer.tenant_credentials c
           WHERE c.usename = :'role'
             AND CASE WHEN c.passwd ~ '^SCRAM-SHA-256\$[0-9]+:[A-Za-z0-9+/=]+\$[A-Za-z0-9+/=]+:[A-Za-z0-9+/=]+$'
                      THEN c.passwd = pg_temp.scram_verifier(:'pw',
                             decode(split_part(split_part(c.passwd, '$', 2), ':', 2), 'base64'),
                             split_part(split_part(c.passwd, '$', 2), ':', 1)::int)
                      ELSE false END),
         pg_temp.scram_verifier(:'pw', decode(replace(gen_random_uuid()::text, '-', ''), 'hex'), 4096)
       ) AS verifier \gset
SELECT format('ALTER ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE PASSWORD %L', :'role', :'verifier') \gexec
INSERT INTO pgbouncer.tenant_credentials (usename, passwd) VALUES (:'role', :'verifier')
  ON CONFLICT (usename) DO UPDATE SET passwd = EXCLUDED.passwd, updated_at = now()
  WHERE pgbouncer.tenant_credentials.passwd IS DISTINCT FROM EXCLUDED.passwd;

-- The master must be able to act as the role to give it the database and, at
-- teardown, drop it. USAGE rather than MEMBER: on PG16 CREATE ROLE already makes
-- the creator an admin-only member, which cannot transfer ownership.
SELECT format('GRANT %I TO %I', :'role', current_user)
  WHERE NOT pg_has_role(current_user, :'role', 'USAGE') \gexec

SELECT format('CREATE DATABASE %I OWNER %I', :'db', :'role')
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db') \gexec
SELECT format('ALTER DATABASE %I OWNER TO %I', :'db', :'role') \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'db') \gexec
-- analytics-service keeps its tables in an `analytics` schema and asks for it
-- with JDBC's currentSchema, a startup parameter PgBouncer does not forward.
-- A database-level default is applied by the server, so it survives pooling.
SELECT format('ALTER DATABASE %I SET search_path = public, analytics', :'db') \gexec

-- PUBLIC holds CONNECT on every database by default, which is all a tenant role
-- would need to open the golden database or another tenant's. Close it on every
-- database the master administers (postgres and template1 included; copying a
-- template needs no CONNECT); owners keep their own access, so the golden app and
-- the other tenants are unaffected. Databases owned by a superuser (rdsadmin) are
-- out of the master's reach and hold no tenant data.
SELECT format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', datname)
  FROM pg_database
 WHERE datallowconn AND pg_has_role(current_user, datdba, 'USAGE') \gexec

-- Tenants deployed before per-tenant roles hold objects the master created;
-- hand them to the role so its migrations can alter them. Sequences owned by a
-- table follow it; extension members stay with their extension.
\connect :"db"
-- The tenant role owns this database and may set its search_path or define
-- functions/operators in its schemas; pin name resolution so nothing it created
-- runs with the master's privileges.
SET search_path = pg_catalog, pg_temp;
SELECT format('ALTER SCHEMA %I OWNER TO %I', n.nspname, :'role')
  FROM pg_namespace n
 WHERE n.nspowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
   AND n.nspname NOT LIKE 'pg\_%' AND n.nspname <> 'information_schema' \gexec
SELECT format('ALTER %s %I.%I OWNER TO %I',
              CASE c.relkind WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW'
                             WHEN 'S' THEN 'SEQUENCE' WHEN 'f' THEN 'FOREIGN TABLE' ELSE 'TABLE' END,
              n.nspname, c.relname, :'role')
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
   AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
   AND n.nspname NOT LIKE 'pg\_%' AND n.nspname <> 'information_schema'
   AND NOT EXISTS (SELECT 1 FROM pg_depend d
                    WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
                      AND (d.deptype = 'e' OR (c.relkind = 'S' AND d.deptype IN ('a', 'i')))) \gexec
SELECT format('ALTER ROUTINE %s OWNER TO %I', p.oid::regprocedure, :'role')
  FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE p.proowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
   AND n.nspname NOT LIKE 'pg\_%' AND n.nspname <> 'information_schema'
   AND NOT EXISTS (SELECT 1 FROM pg_depend d
                    WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e') \gexec
SELECT format('ALTER TYPE %s OWNER TO %I', t.oid::regtype, :'role')
  FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
 WHERE t.typowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
   AND t.typtype IN ('e', 'd', 'r')
   AND n.nspname NOT LIKE 'pg\_%' AND n.nspname <> 'information_schema'
   AND NOT EXISTS (SELECT 1 FROM pg_depend d
                    WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e') \gexec
SQL
}

# psql script undoing tenant_db_provision_sql (-v db=<db> -v role=<role>). The
# database goes first: the role cannot be dropped while it owns it.
tenant_db_drop_sql() {
  cat <<'SQL'
\set ON_ERROR_STOP on
DROP DATABASE IF EXISTS :"db" WITH (FORCE);
DROP ROLE IF EXISTS :"role";
SELECT format('DELETE FROM pgbouncer.tenant_credentials WHERE usename = %L', :'role')
  WHERE to_regclass('pgbouncer.tenant_credentials') IS NOT NULL \gexec
SQL
}

# Run psql script <sql> as the RDS master in Job <job> in ${run_ns} (never a
# tenant namespace) with `-v db=<db> -v role=<db>_app`, passing [tenant_pw] as
# TENANT_DB_PASSWORD. The script comes from a ConfigMap and the passwords from
# a Secret, so neither is on an argv or in the Job spec. Returns non-zero, after
# printing the Job's last log lines, when it does not complete in <timeout>.
# Requires load_infra_outputs (RDS_HOST/RDS_PORT/DB_USER) and DB_PASSWORD.
run_master_sql_job() {
  local run_ns="$1" job="$2" timeout="$3" sql="$4" db="$5" tenant_pw="${6:-}" rc=1
  # Job names land in a 63-character label; keep long tenant ids unique. Hashed
  # names are 62-63 characters, so no name left as-is (<= 54) can equal one.
  if [ "${#job}" -gt 54 ]; then
    job="$(printf '%s' "${job:0:54}" | sed 's/-*$//')-$(printf '%s' "${job}" | sha256sum | cut -c1-8)"
  fi
  kubectl -n "${run_ns}" delete job "${job}" --ignore-not-found >/dev/null 2>&1 || true
  apply_db_admin_secret "${run_ns}" "${job}" "${tenant_pw}"
  jq -n --arg n "${job}" --arg s "${sql}" \
    '{apiVersion: "v1", kind: "ConfigMap", metadata: {name: $n}, data: {"script.sql": $s}}' \
    | kubectl -n "${run_ns}" apply -f - >/dev/null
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
          envFrom:
            - secretRef: { name: ${job} }
          command: ["psql"]
          args:
            - "host=${RDS_HOST} port=${RDS_PORT} dbname=otterworks user=${DB_USER} sslmode=prefer connect_timeout=10"
            - "-X"
            - "-v"
            - "db=${db}"
            - "-v"
            - "role=${db}_app"
            - "-f"
            - "/sql/script.sql"
          volumeMounts:
            - { name: sql, mountPath: /sql, readOnly: true }
          resources:
            requests: { cpu: 50m, memory: 64Mi }
            limits: { cpu: 200m, memory: 128Mi }
      volumes:
        - name: sql
          configMap: { name: ${job} }
YAML
  if kubectl -n "${run_ns}" wait --for=condition=complete "job/${job}" --timeout="${timeout}" >/dev/null 2>&1; then
    rc=0
  else
    kubectl -n "${run_ns}" logs "job/${job}" 2>/dev/null | tail -5 >&2 || true
  fi
  kubectl -n "${run_ns}" delete job "${job}" --ignore-not-found >/dev/null 2>&1 || true
  kubectl -n "${run_ns}" delete secret,configmap "${job}" --ignore-not-found >/dev/null 2>&1 || true
  return "${rc}"
}

# Drop a per-tenant database and its login role via an in-cluster Job in
# ${run_ns}. Callers MUST delete the tenant namespace first so no application
# pods are still connected (otherwise DROP DATABASE races the pods'
# connection-pool reconnects). Requires load_infra_outputs to have set
# RDS_HOST/RDS_PORT/DB_USER, and DB_PASSWORD set.
drop_tenant_db() {
  local db="$1" run_ns="$2"
  if run_master_sql_job "${run_ns}" "tenant-db-drop-$(k8s_name_fragment "${db}")" 90s "$(tenant_db_drop_sql)" "${db}"; then
    log "  database ${db} and role ${db}_app dropped."
    return 0
  fi
  warn "  DB/role drop for ${db} did not confirm (log lines above)."
  return 1
}

# Secret handling: values are collected into SECRET_KV and later written to a
# locked-down temp values file passed to helm via -f, so secret values never
# appear in the process argument list (ps / /proc/*/cmdline). Mirrors deploy-dev.sh.
add_secret() { SECRET_KV+=("$1" "$2"); }
urlencode()  { jq -rn --arg s "$1" '$s|@uri'; }

# Build per-service Helm --set flags (EXTRA_ARGS) + secret pairs (SECRET_KV) for
# a tenant. Requires these tenant-scoped globals to be set by the caller:
#   T_REDIS_HOST, T_MEILI_URL, T_DB_NAME, T_WIRE_EVENTING (true/false), and the
#   tenant's own credentials from ensure_tenant_credentials: JWT_SECRET,
#   SECRET_KEY_BASE, T_DB_USER, T_DB_PASSWORD. DB_USER / DB_PASSWORD (the RDS
#   master) must never be wired into a tenant service.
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

  local role; role="$(irsa_arn "$service")"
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
      EXTRA_ARGS+=(--set-string "config.SPRING_DATASOURCE_USERNAME=${T_DB_USER}")
      # Flyway runs on boot and holds a session-level advisory lock for the
      # length of the migration, so it gets its own datasource on the pooler's
      # session port; the application's own queries stay on the transaction one.
      EXTRA_ARGS+=(--set-string "config.SPRING_FLYWAY_URL=jdbc:postgresql://${DB_ENDPOINT_HOST}:${DB_SESSION_PORT}/${T_DB_NAME}")
      EXTRA_ARGS+=(--set-string "config.SPRING_FLYWAY_USER=${T_DB_USER}")
      add_secret SPRING_FLYWAY_PASSWORD "${T_DB_PASSWORD}"
      add_secret SPRING_DATASOURCE_PASSWORD "${T_DB_PASSWORD}" ;;
    file-service)
      EXTRA_ARGS+=(--set-string "config.AWS_REGION=${AWS_REGION}")
      EXTRA_ARGS+=(--set-string "config.S3_BUCKET=${S3_FILE_BUCKET}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_TABLE=${DDB_FILE_META}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_FOLDERS_TABLE=${DDB_FOLDERS}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_VERSIONS_TABLE=${DDB_VERSIONS}")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_SHARES_TABLE=${DDB_SHARES}")
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379")
      EXTRA_ARGS+=(--set-string "config.SNS_TOPIC_ARN=${sns_topic}") ;;
    document-service)
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379")
      EXTRA_ARGS+=(--set-string "config.DOC_SVC_AWS_REGION=${AWS_REGION}")
      EXTRA_ARGS+=(--set-string "config.DOC_SVC_SNS_TOPIC_ARN=${sns_topic}")
      add_secret DOC_SVC_DATABASE_URL "postgresql+asyncpg://$(urlencode "${T_DB_USER}"):$(urlencode "${T_DB_PASSWORD}")@${DB_ENDPOINT_HOST}:${DB_ENDPOINT_PORT}/${T_DB_NAME}" ;;
    collab-service)
      EXTRA_ARGS+=(--set-string "config.HTTP_PORT=8084" --set-string "config.NODE_ENV=production")
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379") ;;
    notification-service)
      EXTRA_ARGS+=(--set-string "config.AWS_REGION=${AWS_REGION}")
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379")
      EXTRA_ARGS+=(--set-string "config.DYNAMODB_TABLE_NOTIFICATIONS=${DDB_NOTIF}")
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
      EXTRA_ARGS+=(--set-string "config.DATABASE_USER=${T_DB_USER}")
      add_secret DATABASE_PASSWORD "${T_DB_PASSWORD}" ;;
    admin-service)
      # Rails takes a session-level advisory lock in `db:migrate`, which runs
      # from the image's CMD on every boot and shares one connection URL with
      # the app -- so the whole service uses the session-mode port.
      EXTRA_ARGS+=(--set-string "config.DATABASE_HOST=${DB_ENDPOINT_HOST}" --set-string "config.DATABASE_PORT=${DB_SESSION_PORT}")
      EXTRA_ARGS+=(--set-string "config.DATABASE_NAME=${T_DB_NAME}" --set-string "config.DATABASE_USER=${T_DB_USER}")
      EXTRA_ARGS+=(--set-string "config.RAILS_ENV=production" --set-string "config.RAILS_LOG_TO_STDOUT=true")
      # Settings (auto-investigate, Devin credentials) and chaos flags live in
      # the tenant's Redis.
      EXTRA_ARGS+=(--set-string "config.REDIS_HOST=${T_REDIS_HOST}" --set-string "config.REDIS_PORT=6379")
      add_secret DATABASE_PASSWORD "${T_DB_PASSWORD}"
      add_secret SECRET_KEY_BASE "${SECRET_KEY_BASE}" ;;
    audit-service)
      EXTRA_ARGS+=(--set-string "config.Aws__Region=${AWS_REGION}")
      EXTRA_ARGS+=(--set-string "config.Aws__DynamoDbTable=${DDB_AUDIT}")
      EXTRA_ARGS+=(--set-string "config.Aws__S3ArchiveBucket=${S3_AUDIT_BUCKET}") ;;
    report-service)
      EXTRA_ARGS+=(--set-string "config.DB_HOST=${DB_ENDPOINT_HOST}" --set-string "config.DB_PORT=${DB_ENDPOINT_PORT}")
      EXTRA_ARGS+=(--set-string "config.DB_NAME=${T_DB_NAME}" --set-string "config.DB_USER=${T_DB_USER}")
      add_secret DB_PASSWORD "${T_DB_PASSWORD}" ;;
  esac
}
