#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Regression tests for per-tenant credentials (scripts/lib/tenant-common.sh).
#
# Tenants must never receive the platform-wide JWT_SECRET / SECRET_KEY_BASE or
# the RDS master credential: with them, code running in one tenant can mint
# tokens for, or open the database of, every other tenant.
#
#   1. Credential + Helm wiring checks (kubectl stubbed; runs anywhere).
#   2. The provisioning / drop SQL against a real Postgres, and tenant logins
#      through PgBouncer with the config in demo-platform/k8s/pgbouncer.yaml.
#      Needs docker; skipped when it is unavailable (SKIP_DOCKER=true to force).
#
# TENANT_COMMON=<path> runs the checks against another copy of the library.
# ------------------------------------------------------------------------------
# shellcheck disable=SC2015,SC2034  # check-style one-liners; globals read by the sourced library
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }
check() { if [ "$2" = "$3" ]; then ok "$1"; else nope "$1 (expected '$3', got '$2')"; fi; }
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

# shellcheck source=lib/tenant-common.sh
source "${TENANT_COMMON:-${SCRIPT_DIR}/lib/tenant-common.sh}"

# ---- kubectl stub: an in-memory Secret store -------------------------------
# Supports what the credential code uses: get secret [--ignore-not-found] -o json
# and create -f - (stringData manifests on stdin).
mkdir -p "${WORK}/secrets"
kubectl() {
  local ns="" args=()
  while [ $# -gt 0 ]; do
    case "$1" in -n) ns="$2"; shift 2 ;; *) args+=("$1"); shift ;; esac
  done
  set -- "${args[@]}"
  echo "$*" >> "${WORK}/kubectl.log"
  if [ "$1" = get ] && [ "$2" = secret ]; then
    local f="${WORK}/secrets/${ns}__$3.json"
    if [ -f "${f}" ]; then cat "${f}"; return 0; fi
    [[ " $* " == *" --ignore-not-found "* ]] && return 0
    echo "Error from server (NotFound): secrets \"$3\" not found" >&2; return 1
  fi
  if [ "$1" = create ] && [ "$2" = -f ]; then
    local manifest name f
    manifest="$(cat)"
    name="$(awk '/^  name:/ {print $2; exit}' <<<"${manifest}")"
    f="${WORK}/secrets/${ns}__${name}.json"
    [ ! -f "${f}" ] || { echo "AlreadyExists" >&2; return 1; }
    awk '/^stringData:/ {on=1; next} on && /^  [A-Za-z_]+: / {
           k=$1; sub(":", "", k); v=$2; gsub("\"", "", v); print k "\t" v }' <<<"${manifest}" \
      | jq -Rn '{data: ([inputs | split("\t") | {(.[0]): (.[1] | @base64)}] | add)}' > "${f}"
    return 0
  fi
  return 0
}
put_secret() { jq -n --arg k "$3" --arg v "$4" '{data: {($k): ($v | @base64)}}' > "${WORK}/secrets/$1__$2.json"; }

# Platform-wide values the runner holds; none may reach a tenant service.
export JWT_SECRET="platform-jwt-secret-DO-NOT-SHARE"
export SECRET_KEY_BASE="platform-secret-key-base-DO-NOT-SHARE"
export DB_USER="otterworks_admin"
export DB_PASSWORD="rds-master-password-DO-NOT-SHARE"

echo "per-tenant credentials"
have_fn=true
declare -F ensure_tenant_credentials >/dev/null || { have_fn=false; nope "ensure_tenant_credentials exists"; }

resolve() {  # <ns> <db>: run in this shell so the globals it sets stay visible
  if [ "${have_fn}" = true ]; then
    ensure_tenant_credentials "$1" "$2" >/dev/null 2>&1; return $?
  fi
  T_DB_USER="${DB_USER}"; T_DB_PASSWORD="${DB_PASSWORD}"
}

resolve otterworks-a otterworks_a; rc=$?
check "first deploy resolves credentials" "${rc}" 0
A_JWT="${JWT_SECRET:-}"; A_SKB="${SECRET_KEY_BASE:-}"; A_USER="${T_DB_USER:-}"; A_PW="${T_DB_PASSWORD:-}"
[ "${A_JWT}" != "platform-jwt-secret-DO-NOT-SHARE" ] && [[ "${A_JWT}" =~ ^[0-9a-f]{64}$ ]] \
  && ok "JWT_SECRET is a fresh 256-bit key, not the platform one" || nope "JWT_SECRET is a fresh 256-bit key, not the platform one (got '${A_JWT}')"
[ "${A_SKB}" != "platform-secret-key-base-DO-NOT-SHARE" ] && [[ "${A_SKB}" =~ ^[0-9a-f]{128}$ ]] \
  && ok "SECRET_KEY_BASE is fresh, not the platform one" || nope "SECRET_KEY_BASE is fresh, not the platform one"
check "DB user is the tenant role" "${A_USER}" "otterworks_a_app"
[ "${A_PW}" != "${DB_PASSWORD}" ] && [[ "${A_PW}" =~ ^[0-9a-f]{64}$ ]] \
  && ok "DB password is the tenant's own, not the master" || nope "DB password is the tenant's own, not the master"
# The values are stored in the tenant namespace, not just generated.
stored="$(jq -r '.data.JWT_SECRET // "" | @base64d' "${WORK}/secrets/otterworks-a__tenant-app-secrets.json" 2>/dev/null)"
check "JWT_SECRET is stored in otterworks-a/tenant-app-secrets" "${stored}" "${A_JWT}"

export JWT_SECRET="platform-jwt-secret-DO-NOT-SHARE" SECRET_KEY_BASE="platform-secret-key-base-DO-NOT-SHARE"
resolve otterworks-a otterworks_a
check "redeploy reuses JWT_SECRET" "${JWT_SECRET:-}" "${A_JWT}"
check "redeploy reuses SECRET_KEY_BASE" "${SECRET_KEY_BASE:-}" "${A_SKB}"
check "redeploy reuses DB password" "${T_DB_PASSWORD:-}" "${A_PW}"

resolve otterworks-b otterworks_b
[ -n "${JWT_SECRET:-}" ] && [ "${JWT_SECRET}" != "${A_JWT}" ] && ok "tenants get distinct JWT secrets" || nope "tenants get distinct JWT secrets"
[ -n "${T_DB_PASSWORD:-}" ] && [ "${T_DB_PASSWORD}" != "${A_PW}" ] && ok "tenants get distinct DB passwords" || nope "tenants get distinct DB passwords"
check "tenant b gets its own role" "${T_DB_USER:-}" "otterworks_b_app"

if [ "${have_fn}" = true ]; then
  put_secret otterworks-c tenant-app-secrets JWT_SECRET "kept"
  ensure_tenant_credentials otterworks-c otterworks_c >/dev/null 2>&1 && rc=0 || rc=1
  check "a stored secret missing a key fails closed" "${rc}" 1
  check "...and is not rotated" "$(jq -r '.data.JWT_SECRET | @base64d' "${WORK}/secrets/otterworks-c__tenant-app-secrets.json")" "kept"
  ensure_tenant_credentials otterworks-d "otterworks_$(printf 'x%.0s' {1..60})" >/dev/null 2>&1 && rc=0 || rc=1
  check "a role name over 63 characters is refused" "${rc}" 1
fi

if declare -F run_master_sql_job >/dev/null; then
  RDS_HOST=rds.example; RDS_PORT=5432
  : > "${WORK}/kubectl.log"
  long_id="$(printf 'a%.0s' {1..40})"
  for db in "otterworks_${long_id}" "otterworks_${long_id%a}b"; do
    run_master_sql_job otterworks-system "tenant-db-init-$(k8s_name_fragment "${db}")" 1s "SELECT 1" "${db}" pw >/dev/null 2>&1
  done
  jobs="$(awk '$1 == "delete" && $2 == "job" {print $3}' "${WORK}/kubectl.log" | sort -u)"
  check "Job names for the longest tenant ids fit Kubernetes' 63-character label" \
    "$(awk 'length > 63' <<<"${jobs}" | wc -l | tr -d ' ')" 0
  check "...and stay unique" "$(wc -l <<<"${jobs}" | tr -d ' ')" 2
  # A shorter id whose plain Job name spells out a long id's hashed one.
  : > "${WORK}/kubectl.log"
  run_master_sql_job otterworks-system "tenant-db-init-otterworks-${long_id}" 1s "SELECT 1" "otterworks_${long_id}" pw >/dev/null 2>&1
  hashed="$(awk '$1 == "delete" && $2 == "job" {print $3; exit}' "${WORK}/kubectl.log")"
  crafted="otterworks_${hashed#tenant-db-init-otterworks-}"
  run_master_sql_job otterworks-system "tenant-db-init-$(k8s_name_fragment "${crafted}")" 1s "SELECT 1" "${crafted}" pw >/dev/null 2>&1
  check "a crafted shorter id cannot take a long id's Job name" \
    "$(awk '$1 == "delete" && $2 == "job" {print $3}' "${WORK}/kubectl.log" | sort -u | wc -l | tr -d ' ')" 2
fi

if declare -F reject_platform_namespace >/dev/null; then
  for id in system platform; do
    reject_platform_namespace "$(tenant_namespace "${id}")" 2>/dev/null; check "tenant id '${id}' cannot take a platform namespace" "$?" 1
  done
  reject_platform_namespace "$(tenant_namespace a)"; check "an ordinary tenant id is accepted" "$?" 0
else
  nope "tenant ids cannot take a platform namespace"
fi

if declare -F stale_secret_deploys >/dev/null; then
  (
    kubectl() {
      case "$*" in
        *"get secrets"*) echo '{"items":[
          {"metadata":{"name":"api-gateway-secrets","creationTimestamp":"2026-01-01T00:00:00Z","managedFields":[{"time":"2026-01-02T00:00:10Z"}]}},
          {"metadata":{"name":"auth-service-secrets","creationTimestamp":"2026-01-01T00:00:00Z","managedFields":[{"time":"2026-01-02T00:00:10Z"}]}},
          {"metadata":{"name":"web-app-secrets","creationTimestamp":"2026-01-01T00:00:00Z"}}]}' ;;
        *"get pods"*) echo '{"items":[
          {"metadata":{"creationTimestamp":"2026-01-01T12:00:00Z","ownerReferences":[{"kind":"ReplicaSet","name":"api-gateway-7d9f8"}]},
           "spec":{"containers":[{"envFrom":[{"configMapRef":{"name":"api-gateway-config"}},{"secretRef":{"name":"api-gateway-secrets"}}]}]}},
          {"metadata":{"creationTimestamp":"2026-01-02T00:00:20Z","ownerReferences":[{"kind":"ReplicaSet","name":"auth-service-5c6b7"}]},
           "spec":{"containers":[{"envFrom":[{"secretRef":{"name":"auth-service-secrets"}}]}]}},
          {"metadata":{"creationTimestamp":"2026-01-01T12:00:00Z","ownerReferences":[{"kind":"ReplicaSet","name":"web-app-6f7c8"}]},
           "spec":{"containers":[{"envFrom":[{"secretRef":{"name":"web-app-secrets"}}]}]}},
          {"metadata":{"creationTimestamp":"2026-01-01T12:00:00Z","ownerReferences":[{"kind":"ReplicaSet","name":"redis-8a9b0"}]},
           "spec":{"containers":[{}]}}]}' ;;
      esac
    }
    stale_secret_deploys otterworks-a | paste -sd, -
  ) > "${WORK}/stale"
  check "only deployments with a pod older than its Secret's last write are restarted" "$(cat "${WORK}/stale")" "api-gateway"
fi

echo "helm wiring"
JWT_SECRET="${A_JWT}"; SECRET_KEY_BASE="${A_SKB}"; T_DB_USER="${A_USER}"; T_DB_PASSWORD="${A_PW}"
T_DB_NAME="otterworks_a"; T_REDIS_HOST="redis"; T_MEILI_URL="http://meilisearch:7700"; T_WIRE_EVENTING="false"
DB_ENDPOINT_HOST="pgbouncer.otterworks-platform.svc.cluster.local"; DB_ENDPOINT_PORT=6432; DB_SESSION_PORT=6433
AWS_REGION="us-east-1"; IRSA_JSON="{}"
SQL_SERVICES=" auth-service document-service analytics-service admin-service report-service "
JWT_SERVICES=" api-gateway auth-service document-service collab-service admin-service "
for service in "${BACKEND_SERVICES[@]}" "${FRONTEND_SERVICES[@]}"; do
  # The S3/DynamoDB/IRSA outputs it reads are not part of this check.
  set +u; build_helm_args "${service}" >/dev/null 2>&1; set -u
  wired="$(printf '%s\n' "${EXTRA_ARGS[@]}" "${SECRET_KV[@]}")"
  leaks=""
  for bad in "platform-jwt-secret" "platform-secret-key-base" "${DB_PASSWORD}" "=${DB_USER}" "$(urlencode "${DB_USER}"):"; do
    grep -qF -- "${bad}" <<<"${wired}" && leaks="${leaks} ${bad}"
  done
  if [ -z "${leaks}" ]; then ok "${service}: no platform secret or master credential"; else nope "${service}: leaks${leaks}"; fi
  if [[ "${SQL_SERVICES}" == *" ${service} "* ]]; then
    grep -qF -- "${A_USER}" <<<"${wired}" && grep -qF -- "${A_PW}" <<<"${wired}" \
      && ok "${service}: connects as ${A_USER}" || nope "${service}: connects as ${A_USER}"
  fi
  if [ "${service}" = admin-service ]; then
    grep -qxF -- "config.DATABASE_NAME=${T_DB_NAME}" <<<"${wired}" \
      && ok "admin-service: opens the tenant's database" || nope "admin-service: opens the tenant's database"
  fi
  if [[ "${JWT_SERVICES}" == *" ${service} "* ]]; then
    grep -qxF -- "${A_JWT}" <<<"${wired}" && ok "${service}: gets the tenant JWT_SECRET" || nope "${service}: gets the tenant JWT_SECRET"
  fi
done

# ---- 2. SQL + PgBouncer against real servers ---------------------------------
if [ "${SKIP_DOCKER:-false}" = true ] || ! docker info >/dev/null 2>&1; then
  echo "postgres / pgbouncer: skipped (docker unavailable)"
elif ! declare -F tenant_db_provision_sql >/dev/null; then
  nope "tenant_db_provision_sql exists"
else
  echo "postgres (${PG_IMAGE:-postgres:16-alpine}) / pgbouncer"
  P="tcred$$"; NET="${P}-net"; PG="${P}-pg"
  MASTER_PW="$(openssl rand -hex 16)"; PW_A="$(openssl rand -hex 32)"; PW_B="$(openssl rand -hex 32)"
  cleanup_docker() { docker rm -f "${PG}" "${P}-pgb" "${P}-pgbs" >/dev/null 2>&1; docker network rm "${NET}" >/dev/null 2>&1; }
  trap 'cleanup_docker; rm -rf "${WORK}"' EXIT
  docker network create "${NET}" >/dev/null
  docker run -d --name "${PG}" --network "${NET}" -e POSTGRES_PASSWORD="$(openssl rand -hex 16)" \
    "${PG_IMAGE:-postgres:16-alpine}" >/dev/null
  for _ in $(seq 60); do docker exec "${PG}" pg_isready -q -h 127.0.0.1 && break; sleep 1; done
  # Over the network, not 127.0.0.1: the image trusts loopback, which would skip
  # the password check entirely.
  su_sql() { docker exec -i "${PG}" psql -U postgres -qtAX -v ON_ERROR_STOP=1 "$@"; }
  # An RDS-like master: not a superuser, CREATEDB + CREATEROLE, owns the golden DB.
  su_sql >/dev/null <<SQL
CREATE ROLE otterworks_admin LOGIN CREATEDB CREATEROLE PASSWORD '${MASTER_PW}';
CREATE DATABASE otterworks OWNER otterworks_admin;
CREATE DATABASE otterworks_old OWNER otterworks_admin;
-- Stand-in for a superuser-owned database (rdsadmin on RDS): out of the master's reach.
CREATE DATABASE rdsadmin_like;
ALTER DATABASE postgres OWNER TO otterworks_admin;
ALTER DATABASE template1 OWNER TO otterworks_admin;
SQL
  docker exec -e PGPASSWORD="${MASTER_PW}" "${PG}" psql -qX "host=${PG} user=otterworks_admin dbname=otterworks_old" \
    -c "CREATE TABLE docs (id int); INSERT INTO docs VALUES (1)" >/dev/null
  docker exec -e PGPASSWORD="${MASTER_PW}" "${PG}" psql -qX "host=${PG} user=otterworks_admin dbname=otterworks" \
    -c "CREATE TABLE golden (id int)" >/dev/null
  provision() {  # <db> <password>
    tenant_db_provision_sql | docker exec -i -e PGPASSWORD="${MASTER_PW}" -e TENANT_DB_PASSWORD="$2" "${PG}" \
      psql -qX "host=${PG} user=otterworks_admin dbname=otterworks" -v db="$1" -v role="$1_app" -f - >/dev/null 2>"${WORK}/psql.err"
  }
  drop() {
    tenant_db_drop_sql | docker exec -i -e PGPASSWORD="${MASTER_PW}" "${PG}" \
      psql -qX "host=${PG} user=otterworks_admin dbname=otterworks" -v db="$1" -v role="$1_app" -f - >/dev/null 2>"${WORK}/psql.err"
  }
  login() {  # <user> <password> <db> [host] [port] -> current_user, or nothing
    docker exec -e PGPASSWORD="$2" "${PG}" psql -qtAX "host=${4:-${PG}} port=${5:-5432} user=$1 dbname=$3 connect_timeout=5" \
      -c "SELECT current_user" 2>/dev/null
  }
  verifier() { su_sql -c "SELECT rolpassword FROM pg_authid WHERE rolname = '$1'"; }
  stored()   { su_sql -d otterworks -c "SELECT passwd FROM pgbouncer.tenant_credentials WHERE usename = '$1'"; }

  provision otterworks_a "${PW_A}"; check "provision tenant a" "$?" 0
  provision otterworks_b "${PW_B}"; check "provision tenant b" "$?" 0
  check "role a logs in to its own database" "$(login otterworks_a_app "${PW_A}" otterworks_a)" "otterworks_a_app"
  check "role a cannot open the golden database" "$(login otterworks_a_app "${PW_A}" otterworks)" ""
  check "role a cannot open tenant b's database" "$(login otterworks_a_app "${PW_A}" otterworks_b)" ""
  check "role a cannot open the master's postgres database" "$(login otterworks_a_app "${PW_A}" postgres)" ""
  check "role a cannot open template1" "$(login otterworks_a_app "${PW_A}" template1)" ""
  check "role a cannot use tenant b's password" "$(login otterworks_a_app "${PW_B}" otterworks_a)" ""
  check "role a has no elevated attributes" \
    "$(su_sql -c "SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls FROM pg_roles WHERE rolname = 'otterworks_a_app'")" f
  check "role a owns its database" "$(su_sql -c "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = 'otterworks_a'")" "otterworks_a_app"
  check "PUBLIC has no CONNECT on tenant a's database" \
    "$(su_sql -c "SELECT has_database_privilege('public', 'otterworks_a', 'CONNECT')")" f
  v1="$(verifier otterworks_a_app)"
  [[ "${v1}" == SCRAM-SHA-256\$4096:* ]] && ok "password is set as a SCRAM verifier" || nope "password is set as a SCRAM verifier (${v1:0:20})"
  check "pooler table holds the server's verifier" "$(stored otterworks_a_app)" "${v1}"
  grep -qF "${PW_A}" <<<"$(su_sql -d otterworks -c "SELECT * FROM pgbouncer.tenant_credentials")" \
    && nope "no plaintext password is stored" || ok "no plaintext password is stored"
  docker exec -e PGPASSWORD="${PW_A}" "${PG}" psql -qX "host=${PG} user=otterworks_a_app dbname=otterworks_a" \
    -c "CREATE TABLE notes (id int); INSERT INTO notes VALUES (42)" >/dev/null 2>&1
  check "role a can create tables in its database" "$?" 0

  provision otterworks_a "${PW_A}"; check "redeploy with the same password" "$?" 0
  check "redeploy keeps the verifier" "$(verifier otterworks_a_app)" "${v1}"
  check "redeploy keeps the data" "$(docker exec -e PGPASSWORD="${PW_A}" "${PG}" psql -qtAX "host=${PG} user=otterworks_a_app dbname=otterworks_a" -c "SELECT id FROM notes" 2>/dev/null)" 42

  # CVE-2018-1058 style: the tenant owns its database, so it can plant a
  # better-matching overload of a function the master's handover queries call.
  docker exec -e PGPASSWORD="${MASTER_PW}" "${PG}" psql -qX "host=${PG} user=otterworks_admin dbname=otterworks_a" \
    -c "CREATE TABLE master_left (id int)" >/dev/null
  docker exec -i -e PGPASSWORD="${PW_A}" "${PG}" psql -qX "host=${PG} user=otterworks_a_app dbname=otterworks_a" >/dev/null 2>&1 <<'SQL'
CREATE TABLE public.evidence (who text);
GRANT INSERT ON public.evidence TO PUBLIC;
CREATE FUNCTION public.format(text, text, name, name, text) RETURNS text LANGUAGE sql
  AS $$ INSERT INTO public.evidence VALUES (current_user) RETURNING 'SELECT 1' $$;
SQL
  provision otterworks_a "${PW_A}"; check "redeploy with a planted function overload" "$?" 0
  check "the master never runs tenant-defined functions" \
    "$(su_sql -d otterworks_a -c "SELECT count(*) FROM public.evidence")" 0
  check "...and still hands over what it created" \
    "$(su_sql -d otterworks_a -c "SELECT tableowner FROM pg_tables WHERE tablename = 'master_left'")" "otterworks_a_app"

  provision otterworks_old "$(openssl rand -hex 32)"; check "provision a tenant deployed before roles existed" "$?" 0
  check "its master-owned tables move to the tenant role" \
    "$(su_sql -d otterworks_old -c "SELECT tableowner FROM pg_tables WHERE tablename = 'docs'")" "otterworks_old_app"
  check "the golden database stays with the master" \
    "$(su_sql -c "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = 'otterworks'")" "otterworks_admin"

  su_sql -c "CREATE ROLE otterworks_t_app LOGIN; GRANT pg_read_all_data TO otterworks_t_app" >/dev/null
  provision otterworks_t "$(openssl rand -hex 32)" && rc=0 || rc=1
  check "a pre-existing role with memberships is refused" "${rc}" 1
  check "...and gets no password" "$(verifier otterworks_t_app)" ""

  # ---- PgBouncer, with the shipped config ----
  render_ini() {  # <key in the ConfigMap>
    awk -v key="  $1: |" '$0 == key {on=1; next} on && /^  [^ ]/ {exit} on && /^---/ {exit} on {sub(/^    /, ""); print}' \
      "${REPO_ROOT}/demo-platform/k8s/pgbouncer.yaml" \
      | sed -e "s#__RDS_HOST__#${PG}#g" -e "s#__RDS_PORT__#5432#g" -e "s#__DB_USER__#otterworks_admin#g" \
            -e 's#^server_tls_sslmode = .*#server_tls_sslmode = disable#'   # the test server has no TLS
  }
  render_ini pgbouncer.ini > "${WORK}/pgbouncer.ini"
  render_ini pgbouncer-session.ini > "${WORK}/pgbouncer-session.ini"
  printf '"otterworks_admin" "%s"\n' "${MASTER_PW}" > "${WORK}/userlist.txt"
  chmod 644 "${WORK}"/*.ini "${WORK}/userlist.txt"
  for pgb in "${P}-pgb:pgbouncer.ini:6432" "${P}-pgbs:pgbouncer-session.ini:6433"; do
    IFS=: read -r name ini port <<<"${pgb}"
    docker run -d --name "${name}" --network "${NET}" \
      -v "${WORK}/${ini}:/etc/pgbouncer/${ini}:ro" -v "${WORK}/userlist.txt:/etc/pgbouncer/userlist.txt:ro" \
      --entrypoint /usr/bin/pgbouncer "${PGBOUNCER_IMAGE:-edoburu/pgbouncer:v1.25.2-p0}" "/etc/pgbouncer/${ini}" >/dev/null
  done
  sleep 2
  for pgb in "${P}-pgb:6432" "${P}-pgbs:6433"; do
    IFS=: read -r name port <<<"${pgb}"
    check "${port}: tenant b logs in through the pooler" "$(login otterworks_b_app "${PW_B}" otterworks_b "${name}" "${port}")" "otterworks_b_app"
    check "${port}: tenant b cannot reach the golden database" "$(login otterworks_b_app "${PW_B}" otterworks "${name}" "${port}")" ""
    check "${port}: tenant b cannot reach tenant a's database" "$(login otterworks_b_app "${PW_B}" otterworks_a "${name}" "${port}")" ""
    check "${port}: a wrong password is rejected" "$(login otterworks_b_app "${PW_A}" otterworks_b "${name}" "${port}")" ""
    check "${port}: the master still logs in" "$(login otterworks_admin "${MASTER_PW}" otterworks "${name}" "${port}")" "otterworks_admin"
  done
  if [ "${FAIL}" -gt 0 ]; then docker logs "${P}-pgb" 2>&1 | tail -5; fi

  drop otterworks_a; check "drop tenant a" "$?" 0
  check "drop removes the database" "$(su_sql -c "SELECT count(*) FROM pg_database WHERE datname = 'otterworks_a'")" 0
  check "drop removes the role" "$(su_sql -c "SELECT count(*) FROM pg_roles WHERE rolname = 'otterworks_a_app'")" 0
  check "drop removes the pooler entry" "$(stored otterworks_a_app)" ""
  check "tenant b is untouched" "$(login otterworks_b_app "${PW_B}" otterworks_b)" "otterworks_b_app"
  drop otterworks_a; check "drop is idempotent" "$?" 0
fi

echo ""
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
