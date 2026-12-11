#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Regression test: image values must be rendered as quoted YAML scalars, so a
# value carrying a newline cannot add fields or documents to the manifest.
# Renders every service chart with `helm template` (no cluster needed).
# ------------------------------------------------------------------------------
set -uo pipefail

HELM_DIR="$(cd "$(dirname "$0")" && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }

VALUES="$(mktemp)"
trap 'rm -f "${VALUES}"' EXIT
# YAML "\n" escapes, so helm sees real newlines in the values.
printf 'image:\n  repository: "registry.example/svc\\nprivileged: true"\n  tag: "v1"\n  pullPolicy: "Always\\nprivileged: true\\n---\\nkind: Pod"\n' > "${VALUES}"

for chart in "${HELM_DIR}"/*/; do
  name="$(basename "${chart}")"
  [ -f "${chart}/Chart.yaml" ] || continue
  grep -rqs "image.pullPolicy" "${chart}/templates" || continue
  if ! out="$(helm template "${name}" "${chart}" -f "${VALUES}" 2>&1)"; then
    nope "${name}: helm template failed: ${out}"; continue
  fi
  if grep -Eq '^[[:space:]]*privileged: true' <<<"${out}" || grep -Eq '^kind: Pod$' <<<"${out}"; then
    nope "${name}: injected newline changed the manifest"
  else
    ok "${name}: image values stay one scalar"
  fi
  # Plain `--set` (deploy-dev.sh, spinup-dev.sh) parses a numeric tag as an int.
  out="$(helm template "${name}" "${chart}" --set image.repository=r.example/svc --set image.tag=20240101 2>&1)"
  if grep -q 'image: "r.example/svc:20240101"' <<<"${out}"; then
    ok "${name}: numeric tag renders as-is"
  else
    nope "${name}: numeric tag renders as-is ($(grep -m1 'image:' <<<"${out}"))"
  fi
done

echo
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ] && [ "${PASS}" -gt 0 ]
