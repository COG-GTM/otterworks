#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Render tests for the ops dashboard Ingress.
#
# ingress-nginx serves an Ingress without a `tls` section over plain HTTP, even
# when a --default-ssl-certificate is wired. The dashboard passcode and session
# cookie must never travel that way, so by default the chart must list the host
# under tls and force the HTTP->HTTPS redirect. These tests pin that invariant
# and the opt-out for pre-TLS / nip.io installs.
# ------------------------------------------------------------------------------
set -uo pipefail

CHART="$(cd "$(dirname "$0")" && pwd)/demo-platform"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }
has()    { if grep -qE -- "$2" <<<"$3"; then ok "$1"; else nope "$1 (missing /$2/)"; fi; }
hasnt()  { if grep -qE -- "$2" <<<"$3"; then nope "$1 (unexpected /$2/)"; else ok "$1"; fi; }

render() {
  helm template demo-platform "${CHART}" \
    --set-string awsAccountId=000000000000 \
    --set secret.dashboardPasscode=x --set secret.sessionSecret=y \
    --show-only templates/dashboard-ingress.yaml "$@"
}

echo "default values: HTTPS enforced"
out="$(render)" || { nope "render failed"; out=""; }
has   "force-ssl-redirect annotation" 'nginx.ingress.kubernetes.io/force-ssl-redirect: "true"' "${out}"
has   "tls section present"           '^  tls:' "${out}"
has   "tls lists the dashboard host"  '^        - "ops.otterworks.app"' "${out}"
hasnt "no secretName -> default cert" 'secretName:' "${out}"

echo "custom host, dedicated cert, extra annotation"
out="$(render --set dashboard.host=ops.example.test \
  --set ingress.https.secretName=ops-tls \
  --set-string 'ingress.annotations.nginx\.ingress\.kubernetes\.io/proxy-body-size=10m')" \
  || { nope "render failed"; out=""; }
has   "tls lists the custom host"     '^        - "ops.example.test"' "${out}"
has   "secretName passed through"     'secretName: "ops-tls"' "${out}"
has   "user annotation kept"          'proxy-body-size: 10m' "${out}"
has   "redirect kept alongside it"    'force-ssl-redirect: "true"' "${out}"

echo "https.enabled=false: pre-TLS / nip.io opt-out"
out="$(render --set ingress.https.enabled=false)" || { nope "render failed"; out=""; }
hasnt "no force-ssl-redirect"         'force-ssl-redirect' "${out}"
hasnt "no tls section"                '^  tls:' "${out}"
has   "host rule still rendered"      'host: "ops.otterworks.app"' "${out}"

echo "no ingress.https key (helm upgrade --reuse-values from an older chart)"
out="$(render --set ingress.https=null)" || { nope "render failed"; out=""; }
has   "still renders, HTTPS on"       'force-ssl-redirect: "true"' "${out}"
has   "tls section present"           '^  tls:' "${out}"

echo
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
