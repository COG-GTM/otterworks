#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Checks that the dashboard's runtime image can negotiate hybrid post-quantum
# TLS key exchange (X25519MLKEM768) for its outbound AWS/Kubernetes calls.
# Node's bundled OpenSSL must be 3.5+; Node 20 (OpenSSL 3.0) fails this.
#
# Usage: test-runtime-tls.sh [image]   (builds the Dockerfile if no image given)
# ------------------------------------------------------------------------------
set -euo pipefail

DASHBOARD_DIR="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${1:-}"
if [ -z "$IMAGE" ]; then
  IMAGE="ops-dashboard:tls-test"
  docker build -q -t "$IMAGE" "$DASHBOARD_DIR" >/dev/null
fi

docker run --rm --entrypoint node "$IMAGE" -e '
const tls = require("node:tls");
const [maj, min] = process.versions.openssl.split(".").map(Number);
console.log(`node ${process.version}, openssl ${process.versions.openssl}`);
if (maj < 3 || (maj === 3 && min < 5)) {
  console.error("FAIL - bundled OpenSSL is older than 3.5");
  process.exit(1);
}
try {
  tls.createSecureContext({ ecdhCurve: "X25519MLKEM768:X25519" });
} catch (e) {
  console.error(`FAIL - X25519MLKEM768 is not a supported TLS group: ${e.message}`);
  process.exit(1);
}
console.log("ok   - X25519MLKEM768 hybrid key exchange is available");
'
