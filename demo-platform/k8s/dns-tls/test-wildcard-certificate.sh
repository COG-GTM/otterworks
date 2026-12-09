#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Guards the shared wildcard certificate's key strength (NSA PP-26-4956).
#
# Every tenant and the ops dashboard serve this one cert, so a key-size
# regression here weakens TLS for the whole platform at the next renewal.
# Requires ECDSA P-384 or RSA 4096 (the strong sizes both cert-manager and the
# Let's Encrypt issuers accept) with a fresh key on every renewal.
# ------------------------------------------------------------------------------
set -uo pipefail

CERT="${1:-$(cd "$(dirname "$0")" && pwd)/wildcard-certificate.yaml}"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }

field() {
  awk -v k="$1" '
    /^  privateKey:/ { in_pk = 1; next }
    in_pk && /^  [^ ]/ { in_pk = 0 }
    in_pk && $1 == k":" { v = $2; gsub(/["\047]/, "", v); print v; exit }
  ' "$CERT"
}

algorithm="$(field algorithm)"
size="$(field size)"
rotation="$(field rotationPolicy)"

case "$algorithm" in
  ECDSA)
    if [ "$size" = "384" ]; then ok "ECDSA curve is P-384"
    else nope "ECDSA curve must be P-384 (got size '$size')"; fi ;;
  RSA)
    if [ "$size" = "4096" ]; then ok "RSA key is 4096 bits"
    else nope "RSA key must be 4096 bits (got '$size')"; fi ;;
  *)
    nope "privateKey.algorithm must be ECDSA or RSA (got '$algorithm')" ;;
esac

if [ "$rotation" = "Always" ]; then ok "rotationPolicy is Always"
else nope "rotationPolicy must be Always so renewals mint a new key (got '$rotation')"; fi

echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
