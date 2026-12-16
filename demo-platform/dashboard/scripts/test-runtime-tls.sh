#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Checks that the dashboard's runtime image negotiates hybrid post-quantum TLS
# key exchange (X25519MLKEM768) with Node's *default* client settings -- the
# same defaults the AWS SDK and Kubernetes client use for outbound calls.
# A local TLS server that accepts only X25519MLKEM768 is started inside the
# image and a default `tls.connect` must complete the handshake against it.
# Node 20 (OpenSSL 3.0) fails this.
#
# Usage: test-runtime-tls.sh [image]   (builds the Dockerfile if no image given)
# Needs docker and the openssl CLI (for a throwaway localhost certificate).
# ------------------------------------------------------------------------------
set -euo pipefail

DASHBOARD_DIR="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${1:-}"
if [ -z "$IMAGE" ]; then
  IMAGE="ops-dashboard:tls-test"
  docker build -q -t "$IMAGE" "$DASHBOARD_DIR" >/dev/null
fi

CERT_DIR="$(mktemp -d)"
trap 'rm -rf "$CERT_DIR"' EXIT
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-384 -nodes -days 1 \
  -subj /CN=localhost -keyout "$CERT_DIR/key.pem" -out "$CERT_DIR/cert.pem" 2>/dev/null
chmod 0755 "$CERT_DIR" && chmod 0644 "$CERT_DIR"/*.pem

docker run --rm -v "$CERT_DIR:/certs:ro" --entrypoint node "$IMAGE" -e '
const fs = require("node:fs");
const tls = require("node:tls");
console.log(`node ${process.version}, openssl ${process.versions.openssl}`);
const fail = (msg) => { console.error(`FAIL - ${msg}`); process.exit(1); };
const cert = fs.readFileSync("/certs/cert.pem");
let server;
try {
  server = tls.createServer({
    key: fs.readFileSync("/certs/key.pem"),
    cert,
    ecdhCurve: "X25519MLKEM768",
    minVersion: "TLSv1.3",
  });
} catch (e) {
  fail(`X25519MLKEM768 is not a supported TLS group: ${e.message}`);
}
server.on("secureConnection", (s) => s.end());
server.listen(0, "127.0.0.1", () => {
  const sock = tls.connect({ port: server.address().port, host: "127.0.0.1", servername: "localhost", ca: cert }, () => {
    console.log(`ok   - default client negotiated ${sock.getProtocol()} with X25519MLKEM768`);
    sock.destroy();
    server.close();
  });
  sock.on("error", (e) => fail(`default client did not negotiate X25519MLKEM768: ${e.message}`));
});
'
