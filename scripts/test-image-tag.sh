#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Regression tests: an image tag must never reach Helm as anything but a tag.
#
# A tag with a comma, '=' or a line break, passed to `helm --set image.tag=...`,
# sets other chart values or reshapes the rendered manifest. The deploy scripts
# reject such tags before touching the cluster, and the charts quote the image
# values so a stray value cannot add fields. No cluster or AWS access is needed.
# ------------------------------------------------------------------------------
set -uo pipefail
# Bash regex brackets are locale-dependent; test under a UTF-8 locale when one
# exists, since that is where ranges like A-Z can match accented letters.
if locale -a 2>/dev/null | grep -qix 'en_US.utf-\?8'; then export LC_ALL=en_US.UTF-8; fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }

BAD_TAGS=(
  'main,image.repository=example.invalid/x'
  $'main\nimage.pullPolicy=Always'
  'main=x'
  '-main'
  'mäin'
  ''
)
NL=$'\n'

echo "deploy-tenant.sh / inject-bug.sh reject malformed --image-tag:"
for tag in "${BAD_TAGS[@]:0:5}"; do
  label="${tag//${NL}/\\n}"
  out="$(/bin/bash "${REPO_ROOT}/scripts/deploy-tenant.sh" t1 --image-tag "${tag}" 2>&1)"; rc=$?
  if [ "${rc}" -ne 0 ] && [[ "${out}" == *"not a valid image tag"* ]]; then
    ok "deploy-tenant.sh rejects '${label}'"
  else
    nope "deploy-tenant.sh accepted '${label}' (rc=${rc})"
  fi
  out="$(/bin/bash "${REPO_ROOT}/scripts/inject-bug.sh" t1 code-variant --image-tag "${tag}" 2>&1)"; rc=$?
  if [ "${rc}" -ne 0 ] && [[ "${out}" == *"not a valid image tag"* ]]; then
    ok "inject-bug.sh rejects '${label}'"
  else
    nope "inject-bug.sh accepted '${label}' (rc=${rc})"
  fi
done

# shellcheck source=lib/tenant-common.sh
source "${REPO_ROOT}/scripts/lib/tenant-common.sh"
echo "IMAGE_TAG_RE:"
for tag in main tenant-abc 1.2.3 v1_2 "branch-demo-x.y"; do
  if [[ "${tag}" =~ ${IMAGE_TAG_RE} ]]; then ok "accepts '${tag}'"; else nope "rejects valid '${tag}'"; fi
done
for tag in "${BAD_TAGS[@]}" "$(printf 'a%.0s' {1..129})"; do
  label="${tag//${NL}/\\n}"
  if [[ "${tag}" =~ ${IMAGE_TAG_RE} ]]; then nope "accepts '${label:0:40}'"; else ok "rejects '${label:0:40}'"; fi
done

if command -v helm >/dev/null 2>&1; then
  echo "charts quote image values:"
  injected=$'Always\n          securityContext:\n            privileged: true'
  for chart in "${REPO_ROOT}"/infrastructure/helm/*/; do
    name="$(basename "${chart}")"
    [ -f "${chart}/Chart.yaml" ] || continue
    [ -f "${chart}/templates/deployment.yaml" ] || continue
    out="$(helm template t "${chart}" --set-string image.tag=main \
      --set-string "image.pullPolicy=${injected}" 2>&1)"; rc=$?
    # Every imagePullPolicy (Deployments and the analytics CronJob) must be quoted.
    policies="$(grep -c 'imagePullPolicy:' <<<"${out}")"
    quoted="$(grep -c 'imagePullPolicy: "Always\\n' <<<"${out}")"
    if [ "${rc}" -eq 0 ] && ! grep -q '^ *privileged: true' <<<"${out}" &&
       [ "${quoted}" -ge 1 ] && [ "${quoted}" -eq "${policies}" ]; then
      ok "${name}: multi-line pullPolicy stays one quoted scalar"
    else
      nope "${name}: pullPolicy injected into manifest (rc=${rc})"
    fi
    # Every rendered image (Deployments and the analytics CronJob) must be the
    # exact repository:tag, including numeric tags that --set turns into ints.
    out="$(helm template t "${chart}" --set image.repository=r --set image.tag=123 2>&1)"; rc=$?
    images="$(grep -E '^ +image:' <<<"${out}" | sed -E 's/^ +//' | sort -u)"
    if [ "${rc}" -eq 0 ] && [ "${images}" = 'image: "r:123"' ]; then
      ok "${name}: image renders as \"r:123\""
    else
      nope "${name}: image renders as '${images//${NL}/, }' (rc=${rc})"
    fi
  done

  # A valid tag must reach Helm through the values file intact: run the real
  # code-variant path against stub kubectl/helm, then render what it handed over.
  stub="$(mktemp -d)"
  printf '#!/bin/sh\nexit 0\n' > "${stub}/kubectl"
  cat > "${stub}/helm" <<STUB
#!/usr/bin/env bash
while [ \$# -gt 0 ]; do [ "\$1" = -f ] && cp "\$2" "${stub}/values.json"; shift; done
STUB
  chmod +x "${stub}/kubectl" "${stub}/helm"
  PATH="${stub}:${PATH}" /bin/bash "${REPO_ROOT}/scripts/inject-bug.sh" t1 code-variant --image-tag 123 >/dev/null 2>&1; rc=$?
  out="$(helm template t "${REPO_ROOT}/infrastructure/helm/file-service" -f "${stub}/values.json" \
    --set image.repository=r --show-only templates/deployment.yaml 2>&1)"
  if [ "${rc}" -eq 0 ] && grep -q '^ *image: "r:123"$' <<<"${out}"; then
    ok "inject-bug.sh hands tag 123 to helm as image \"r:123\""
  else
    nope "inject-bug.sh values file did not render image \"r:123\" (rc=${rc})"
  fi
  rm -rf "${stub}"
else
  echo "  skip - helm not installed; chart rendering not checked"
fi

echo
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
