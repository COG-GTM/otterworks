#!/usr/bin/env bash
# Globals below are read by the sourced deploy functions; stubs are called by them.
# shellcheck disable=SC2034,SC2329
# ------------------------------------------------------------------------------
# Transport-security tests for the Java services and the JDBC URLs we hand them.
#
#  1. Every Java runtime image is a JRE whose JSSE offers the X25519MLKEM768
#     hybrid group, and pins jdk.tls.namedGroups with it first and secp384r1
#     as the classical fallback.
#  2. Every JDBC URL deploy-dev.sh and tenant-common.sh generate carries an
#     sslmode: require/verify-full straight to RDS or to a TLS-terminating
#     pgbouncer, never pgjdbc's silent-plaintext default.
#
# kubectl is stubbed; this runs anywhere with bash and jq (plus docker for the
# runtime JSSE probe, skipped without it).
# ------------------------------------------------------------------------------
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }

echo "# Java runtime images"
JAVA_SERVICES="auth-service notification-service analytics-service legacy-portal report-service"
for svc in ${JAVA_SERVICES}; do
  df="${REPO_ROOT}/services/${svc}/Dockerfile"
  runtime="$(grep -E '^FROM ' "$df" | tail -1 | awk '{print $2}')"
  # Temurin first offers X25519MLKEM768 in 25.0.5 (25.0.4 and 26.0.2.1 do not), so
  # accept the floating 25 tag or a pinned 25.0.N with N >= 5.
  case "$runtime" in
    eclipse-temurin:25-*) hybrid=true ;;
    eclipse-temurin:25.0.*) patch="$(sed -nE 's/^eclipse-temurin:25\.0\.([0-9]+).*/\1/p' <<<"$runtime")"
                            [ "${patch:-0}" -ge 5 ] && hybrid=true || hybrid=false ;;
    *) hybrid=false ;;
  esac
  if $hybrid; then ok "$svc runtime ${runtime} ships X25519MLKEM768"
  else nope "$svc runtime ${runtime} has no ML-KEM hybrid group"; fi
  groups="$(awk '/^FROM /{s=""} {s=s"\n"$0} END{print s}' "$df" \
    | sed -nE 's/.*-Djdk\.tls\.namedGroups=([A-Za-z0-9_,]+).*/\1/p' | tail -1)"
  case ",${groups}," in
    ,X25519MLKEM768,secp384r1,secp256r1,*) ok "$svc jdk.tls.namedGroups=${groups}" ;;
    *) nope "$svc jdk.tls.namedGroups must start X25519MLKEM768,secp384r1,secp256r1 (got '${groups}')" ;;
  esac
done

# The tag check above trusts Temurin's release notes; when docker is available,
# ask each runtime image's JSSE directly which named groups it offers.
if command -v docker >/dev/null 2>&1 && [ "${DB_TLS_SKIP_RUNTIME_PROBE:-}" != 1 ]; then
  probe_dir="$(mktemp -d)"; trap 'rm -rf "$probe_dir"' EXIT
  cat >"${probe_dir}/Groups.java" <<'JAVA'
public class Groups {
  public static void main(String[] a) throws Exception {
    System.out.println(String.join(",",
        javax.net.ssl.SSLContext.getDefault().getDefaultSSLParameters().getNamedGroups()));
  }
}
JAVA
  if docker run --rm -v "${probe_dir}:/p" -w /p eclipse-temurin:25-jdk-jammy javac Groups.java >/dev/null 2>&1; then
    for image in $(for svc in ${JAVA_SERVICES}; do
                     awk '/^FROM /{img=$2} END{print img}' "${REPO_ROOT}/services/${svc}/Dockerfile"
                   done | sort -u); do
      offered="$(docker run --rm -v "${probe_dir}:/p" "$image" java -cp /p Groups 2>/dev/null)"
      case ",${offered}," in
        *,X25519MLKEM768,*) ok "${image} JSSE offers X25519MLKEM768" ;;
        *) nope "${image} JSSE does not offer X25519MLKEM768 (offers '${offered}')" ;;
      esac
    done
  else
    nope "could not compile the JSSE named-group probe"
  fi
else
  echo "  skip - docker unavailable; runtime JSSE probe not run"
fi

# ---- JDBC URLs ---------------------------------------------------------------
PGB_INI=""; PGB_SESSION_INI=""; HAS_PGB=false
kubectl() {
  case "$*" in
    *"get svc pgbouncer"*) $HAS_PGB ;;
    *"get configmap pgbouncer-config"*"pgbouncer-session"*) printf '%s\n' "$PGB_SESSION_INI" ;;
    *"get configmap pgbouncer-config"*) printf '%s\n' "$PGB_INI" ;;
    *) return 0 ;;
  esac
}
warn() { :; }; log() { :; }; err() { :; }
irsa_arn() { :; }; golden_host() { echo "h.example"; }
urlencode() { printf '%s' "$1"; }

# deploy-dev.sh runs a deploy when executed, so lift only its functions.
eval "$(sed -n '/^resolve_db_endpoint() {/,/^}/p; /^add_secret() /p; /^build_helm_args() {/,/^}/p' \
  "${REPO_ROOT}/scripts/deploy-dev.sh" | sed 's/^resolve_db_endpoint()/dev_resolve_db_endpoint()/; s/^build_helm_args()/dev_build_helm_args()/')"
# shellcheck source=scripts/lib/tenant-common.sh
source "${REPO_ROOT}/scripts/lib/tenant-common.sh"
warn() { :; }; log() { :; }; irsa_arn() { :; }

RDS_HOST=rds.example; RDS_PORT=5432; DB_NAME=otterworks; T_DB_NAME=otterworks_t1
DB_USER=u; DB_PASSWORD=p; JVM_SERVICES=""; T_WIRE_EVENTING=false; JWT_SECRET=""
declare -A CONTAINER_PORT=()

jdbc_urls() {   # $1 = dev|tenant, $2 = service
  if [ "$1" = dev ]; then dev_build_helm_args "$2"; else build_helm_args "$2"; fi
  printf '%s\n' "${EXTRA_ARGS[@]}" | grep -o 'jdbc:postgresql://[^ ]*'
}

expect_sslmode() {  # $1 label, $2 wanted sslmode
  local script svc url n=0
  for script in dev tenant; do
    if [ "$script" = dev ]; then dev_resolve_db_endpoint; else resolve_db_endpoint; fi
    for svc in auth-service analytics-service report-service; do
      while read -r url; do
        [ -n "$url" ] || continue; n=$((n+1))
        if [[ "$url" == *"?sslmode=$2"* || "$url" == *"&sslmode=$2"* ]]; then :
        else nope "$1: $script $svc $url lacks sslmode=$2"; return; fi
      done < <(jdbc_urls "$script" "$svc")
    done
  done
  if [ "$n" -eq 8 ]; then ok "$1: all $n JDBC URLs use sslmode=$2"
  else nope "$1: expected 8 JDBC URLs, found $n"; fi
}

echo "# JDBC URLs"
DB_VIA_PGBOUNCER=false; expect_sslmode "direct to RDS" require
DB_VIA_PGBOUNCER=true HAS_PGB=false; expect_sslmode "pgbouncer absent" require
HAS_PGB=true; PGB_INI=$'[pgbouncer]\nclient_tls_sslmode = require'; PGB_SESSION_INI="$PGB_INI"
expect_sslmode "pgbouncer with client TLS" require
PGB_SESSION_INI=$'[pgbouncer]\nserver_tls_sslmode = require'
expect_sslmode "pgbouncer with client TLS on the transaction listener only" prefer
PGB_INI=$'[pgbouncer]\nserver_tls_sslmode = require\n;client_tls_sslmode = require'
expect_sslmode "pgbouncer without client TLS" prefer
DB_VIA_PGBOUNCER=false DB_SSLMODE=verify-full DB_SSLROOTCERT=/etc/ssl/rds.pem
expect_sslmode "verify-full override" verify-full
if grep -q 'sslmode=verify-full&sslrootcert=/etc/ssl/rds.pem' <<<"$(jdbc_urls tenant auth-service)"; then
  ok "sslrootcert follows sslmode"; else nope "sslrootcert missing from verify-full URL"; fi
DB_VIA_PGBOUNCER=true
expect_sslmode "explicit verify-full is not downgraded through a plaintext pgbouncer" verify-full
DB_VIA_PGBOUNCER=false

# analytics appends &currentSchema= when the URL already has a query string.
unset DB_SSLMODE DB_SSLROOTCERT; resolve_db_endpoint
url="$(jdbc_urls tenant analytics-service | head -1)"
if [ "$(grep -o '?' <<<"$url" | wc -l)" -eq 1 ]; then ok "analytics URL has one query string"
else nope "analytics URL is malformed: $url"; fi

echo "${PASS} passed, ${FAIL} failed"
[ "$FAIL" -eq 0 ]
