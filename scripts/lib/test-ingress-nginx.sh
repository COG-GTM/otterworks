#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Unit tests for the shared ingress-nginx install's TLS profile.
#
# The controller fronts every tenant, so its TLS policy (NSA PP-26-4956: TLS 1.3
# only, post-quantum hybrid / P-384 key exchange) must be set on both the first
# install and every --reuse-values upgrade; otherwise an upgrade silently keeps
# whatever the release had before.
#
# helm / kubectl are stubbed; this runs anywhere.
# ------------------------------------------------------------------------------
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }

# ---- stubs -------------------------------------------------------------------
INSTALLED=false
UPGRADE_ARGS=""
helm() {
  case "$1" in
    status)  [ "${INSTALLED}" = "true" ] ;;
    upgrade) UPGRADE_ARGS=" $* " ;;
    *)       return 0 ;;
  esac
}
kubectl() { :; }

# shellcheck source=ingress-nginx.sh
source "${SCRIPT_DIR}/ingress-nginx.sh"

has()  { case "${UPGRADE_ARGS}" in *" $1 "*) return 0 ;; *) return 1 ;; esac; }
curve_list() { sed -n 's/.* controller\.config\.ssl-ecdh-curve=\([^ ]*\) .*/\1/p' <<<"${UPGRADE_ARGS}"; }

check_tls_profile() {
  local path="$1"
  if has "--set-string controller.config.ssl-protocols=TLSv1.3"; then
    ok "${path}: ssl-protocols is TLSv1.3 only"
  else
    nope "${path}: ssl-protocols=TLSv1.3 not set"
  fi

  local curves; curves="$(curve_list)"
  if [ -z "${curves}" ]; then
    nope "${path}: ssl-ecdh-curve not set"
    return
  fi
  local groups=":${curves}:"
  if [[ "${groups}" == *":SecP384r1MLKEM1024:"* && "${groups}" == *":X25519MLKEM768:"* ]]; then
    ok "${path}: ML-KEM hybrid groups offered (${curves})"
  else
    nope "${path}: ML-KEM hybrid groups missing (${curves})"
  fi
  if [[ "${groups}" == *":secp384r1:"* ]]; then
    ok "${path}: P-384 fallback offered"
  else
    nope "${path}: P-384 fallback missing (${curves})"
  fi
  local extra; extra="$(tr ':' '\n' <<<"${curves}" | grep -vxE 'SecP384r1MLKEM1024|X25519MLKEM768|secp384r1' | paste -sd, -)"
  if [ -n "${extra}" ]; then
    nope "${path}: group outside the PQC/P-384 set allowed (${extra})"
  else
    ok "${path}: no group outside the PQC/P-384 set"
  fi
}

echo "fresh install"
INSTALLED=false; ensure_ingress_nginx >/dev/null 2>&1
if has "--reuse-values"; then nope "fresh install: unexpected --reuse-values"; else ok "fresh install: no --reuse-values"; fi
check_tls_profile "fresh install"

echo "upgrade of an existing release"
INSTALLED=true; ensure_ingress_nginx >/dev/null 2>&1
if has "--reuse-values"; then ok "upgrade: keeps --reuse-values"; else nope "upgrade: --reuse-values dropped"; fi
check_tls_profile "upgrade"

echo
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
