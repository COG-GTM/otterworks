#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Regression tests: an image tag must never reach `helm --set` unless it is a
# plain Docker tag. A comma there starts another key=value pair (e.g.
# `main,image.repository=evil/x`) and a newline can reshape the manifest.
#
# aws / kubectl / helm / terraform / jq are stubbed; this runs anywhere.
# ------------------------------------------------------------------------------
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }

STUB_DIR="$(mktemp -d)"
trap 'rm -rf "${STUB_DIR}"' EXIT
HELM_LOG="${STUB_DIR}/helm.args"
for bin in aws kubectl terraform jq; do
  printf '#!/usr/bin/env bash\nexit 1\n' > "${STUB_DIR}/${bin}"
done
# `kubectl get ns` must succeed for inject-bug.sh to reach the helm call.
printf '#!/usr/bin/env bash\nexit 0\n' > "${STUB_DIR}/kubectl"
printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$@" > "%s"\n' "${HELM_LOG}" > "${STUB_DIR}/helm"
chmod +x "${STUB_DIR}"/*
export PATH="${STUB_DIR}:${PATH}"
unset AWS_ACCOUNT_ID
export DB_PASSWORD=x
# Bash bracket ranges follow the locale; en_US.UTF-8 is where `[A-Za-z]` once matched `ñ`.
if locale -a 2>/dev/null | grep -qix 'en_US.utf-\?8'; then export LC_ALL=en_US.UTF-8; fi

BAD_TAGS=(
  "main,image.repository=example.invalid/x"
  "main,image.pullPolicy=Always"
  $'main\nprivileged: true'
  "main pullPolicy"
  "-main"
  ".main"
  "main:latest"
  "main/x"
  "\$(id)"
  "año"
  "$(printf 'a%.0s' {1..129})"
)
GOOD_TAGS=(main tenant-derek v1.2.3 sha-0123abc _x "$(printf 'a%.0s' {1..128})")

echo "require_image_tag"
# shellcheck source=lib/tenant-common.sh
source "${SCRIPT_DIR}/lib/tenant-common.sh"
for t in "${BAD_TAGS[@]}"; do
  if (require_image_tag test "${t}") 2>/dev/null; then nope "rejects $(printf '%q' "${t}")"; else ok "rejects $(printf '%q' "${t}")"; fi
done
for t in "${GOOD_TAGS[@]}"; do
  if (require_image_tag test "${t}") 2>/dev/null; then ok "accepts ${t:0:20}"; else nope "accepts ${t:0:20}"; fi
done

echo "deploy-tenant.sh --image-tag"
for t in "${BAD_TAGS[@]}"; do
  out="$("${SCRIPT_DIR}/deploy-tenant.sh" t1 --image-tag "${t}" 2>&1)"; rc=$?
  if [ "${rc}" -ne 0 ] && [[ "${out}" == *"invalid image tag"* ]]; then
    ok "exits on $(printf '%q' "${t}")"
  else
    nope "exits on $(printf '%q' "${t}") (rc=${rc}: ${out})"
  fi
done
# With every tool succeeding, a valid tag (and an empty override) must reach helm as a string.
OK_DIR="${STUB_DIR}/ok"; mkdir -p "${OK_DIR}"
for bin in aws kubectl terraform jq; do printf '#!/usr/bin/env bash\nexit 0\n' > "${OK_DIR}/${bin}"; done
chmod +x "${OK_DIR}"/*
rm -f "${HELM_LOG}"
PATH="${OK_DIR}:${PATH}" AWS_ACCOUNT_ID=123456789012 BUG_IMAGE_TAG_api_gateway="" \
  "${SCRIPT_DIR}/deploy-tenant.sh" t1 --image-tag v1.2.3 --profile core >/dev/null 2>&1
if [ "$(grep -x -B1 "image.tag=v1.2.3" "${HELM_LOG}" 2>/dev/null | head -1)" = "--set-string" ]; then
  ok "passes v1.2.3 to helm as --set-string"
else
  nope "passes v1.2.3 to helm as --set-string ($(tr '\n' ' ' < "${HELM_LOG}" 2>/dev/null))"
fi

for t in "main,image.repository=example.invalid/x" $'main\nprivileged: true'; do
  out="$(BUG_IMAGE_TAG_api_gateway="${t}" "${SCRIPT_DIR}/deploy-tenant.sh" t1 2>&1)"; rc=$?
  if [ "${rc}" -ne 0 ] && [[ "${out}" == *"BUG_IMAGE_TAG_api_gateway: invalid image tag"* ]]; then
    ok "exits up front on BUG_IMAGE_TAG_api_gateway=$(printf '%q' "${t}")"
  else
    nope "exits up front on BUG_IMAGE_TAG_api_gateway=$(printf '%q' "${t}") (rc=${rc}: ${out})"
  fi
done

echo "inject-bug.sh code-variant --image-tag"
for t in "${BAD_TAGS[@]}"; do
  rm -f "${HELM_LOG}"
  out="$("${SCRIPT_DIR}/inject-bug.sh" t1 code-variant --image-tag "${t}" 2>&1)"; rc=$?
  if [ "${rc}" -ne 0 ] && [[ "${out}" == *"invalid image tag"* ]] && [ ! -e "${HELM_LOG}" ]; then
    ok "exits before helm on $(printf '%q' "${t}")"
  else
    nope "exits before helm on $(printf '%q' "${t}") (rc=${rc}: ${out})"
  fi
done
rm -f "${HELM_LOG}"
"${SCRIPT_DIR}/inject-bug.sh" t1 code-variant --image-tag v1.2.3 >/dev/null 2>&1
if [ "$(grep -x -B1 "image.tag=v1.2.3" "${HELM_LOG}" 2>/dev/null | head -1)" = "--set-string" ]; then
  ok "passes v1.2.3 to helm as --set-string"
else
  nope "passes v1.2.3 to helm as --set-string ($(tr '\n' ' ' < "${HELM_LOG}" 2>/dev/null))"
fi

echo
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
