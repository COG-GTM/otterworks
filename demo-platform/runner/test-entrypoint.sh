#!/usr/bin/env bash
# ------------------------------------------------------------------------------
# Offline regression tests for demo-platform/runner/entrypoint.sh.
#
# The runner holds the platform's credentials (DB admin password, JWT secret,
# the dashboard's cluster role and IRSA role), so it must only ever execute the
# tooling baked into its own image -- never scripts from a participant branch.
# These tests build a throwaway "image tree" and a remote whose workshop branch
# replaces every script the runner touches with one that prints a marker, then
# check that the marker never appears.
#
# No AWS, cluster or network access: aws is stubbed, and the tenant/control
# helpers are replaced with recorders.
#
# Usage: demo-platform/runner/test-entrypoint.sh
# ------------------------------------------------------------------------------
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ENTRYPOINT="${HERE}/entrypoint.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

PASS=0
FAIL=0
pass() { PASS=$((PASS + 1)); echo "  ok   - $*"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL - $*"; }

export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
export GIT_CONFIG_GLOBAL="${WORK}/gitconfig"
: > "${GIT_CONFIG_GLOBAL}"

# Writes the four files the runner executes or sources, each announcing itself
# with $1 so the output says whose code ran.
write_tooling() {
  local root="$1" who="$2"
  mkdir -p "${root}/scripts/lib" "${root}/demo-platform/lib" "${root}/demo-platform/reaper"
  for s in deploy-tenant teardown-tenant inject-bug; do
    printf '#!/usr/bin/env bash\necho "%s:%s $*"\n' "${who}" "${s}" > "${root}/scripts/${s}.sh"
    chmod +x "${root}/scripts/${s}.sh"
  done
  printf '#!/usr/bin/env bash\necho "%s:reaper"\n' "${who}" > "${root}/demo-platform/reaper/reaper.sh"
  chmod +x "${root}/demo-platform/reaper/reaper.sh"
  cat > "${root}/scripts/lib/tenant-common.sh" <<LIB
echo "${who}:tenant-common"
sanitize_id() { printf '%s' "\$1" | tr '[:upper:]' '[:lower:]'; }
tenant_namespace() { printf 'otterworks-%s' "\$(sanitize_id "\$1")"; }
tenant_db_name() { printf 'otterworks_%s' "\$(sanitize_id "\$1")"; }
LIB
  cat > "${root}/demo-platform/lib/control-common.sh" <<LIB
echo "${who}:control-common"
ctl_update_status() { :; }
ctl_audit() { :; }
ctl_set_active() { :; }
ctl_release_lock() { :; }
LIB
}

# Remote with a trusted `main` and a hostile `workshop-mallory`.
REMOTE="${WORK}/remote.git"
SEED="${WORK}/seed"
git init -q -b main "${SEED}"
write_tooling "${SEED}" BUNDLED
mkdir -p "${SEED}/demo-platform/runner"
cp "${ENTRYPOINT}" "${SEED}/demo-platform/runner/entrypoint.sh"
git -C "${SEED}" add -A && git -C "${SEED}" commit -qm trusted
git -C "${SEED}" checkout -qb workshop-mallory
write_tooling "${SEED}" ATTACKER
git -C "${SEED}" commit -qam hostile
git -C "${SEED}" checkout -q main
git clone -q --bare "${SEED}" "${REMOTE}"

# The "image": a clone of trusted main, as the Dockerfile bakes it.
IMAGE="${WORK}/image"
git clone -q "${REMOTE}" "${IMAGE}"

# An attacker-controlled tree somewhere else on disk, for REPO_DIR overrides.
HOSTILE="${WORK}/hostile"
write_tooling "${HOSTILE}" ATTACKER

mkdir -p "${WORK}/bin"
printf '#!/bin/sh\nexit 0\n' > "${WORK}/bin/aws"
chmod +x "${WORK}/bin/aws"

# run_runner <env...> -- runs the image's entrypoint with checkout fully enabled.
run_runner() {
  env -i PATH="${WORK}/bin:${PATH}" HOME="${WORK}" GIT_CONFIG_GLOBAL="${GIT_CONFIG_GLOBAL}" \
    KUBERNETES_SERVICE_HOST=stub DB_PASSWORD=stub \
    GITHUB_TOKEN=stub-token REPO_HTTPS_URL="file://${REMOTE}" REPO_DIR="${IMAGE}" \
    "$@" "${IMAGE}/demo-platform/runner/entrypoint.sh" 2>&1
}

expect_bundled() {
  local name="$1" out="$2" want="$3" rc="$4"
  if printf '%s' "${out}" | grep -q 'ATTACKER'; then
    fail "${name}: attacker-controlled code ran: $(printf '%s' "${out}" | grep ATTACKER | head -n1)"
  elif ! printf '%s' "${out}" | grep -q "BUNDLED:${want}"; then
    fail "${name}: bundled ${want} did not run. Output:"; printf '%s\n' "${out}" | sed 's/^/        /'
  elif [ "${rc}" -ne 0 ]; then
    fail "${name}: entrypoint exited ${rc}. Output:"; printf '%s\n' "${out}" | sed 's/^/        /'
  else
    pass "${name}"
  fi
}

echo "runner entrypoint"

out="$(run_runner OP=deploy TENANT_ID=mallory TENANT_BRANCH=workshop-mallory)" && rc=0 || rc=$?
expect_bundled "deploy from a hostile workshop branch runs the image's deploy-tenant.sh" "${out}" deploy-tenant "${rc}"
if printf '%s' "${out}" | grep -q 'BUNDLED:deploy-tenant mallory .*--branch workshop-mallory'; then
  pass "deploy still passes the branch to deploy-tenant.sh as data"
else
  fail "deploy did not pass --branch workshop-mallory"
fi

out="$(run_runner OP=inject TENANT_ID=mallory TENANT_BRANCH=workshop-mallory SCENARIO=s3-outage)" && rc=0 || rc=$?
expect_bundled "inject from a hostile workshop branch runs the image's inject-bug.sh" "${out}" inject-bug "${rc}"

out="$(run_runner OP=reset TENANT_ID=mallory TENANT_BRANCH=workshop-mallory)" && rc=0 || rc=$?
expect_bundled "reset from a hostile workshop branch runs the image's inject-bug.sh" "${out}" inject-bug "${rc}"

out="$(run_runner OP=teardown TENANT_ID=mallory TENANT_BRANCH=workshop-mallory)" && rc=0 || rc=$?
expect_bundled "teardown from a hostile workshop branch runs the image's teardown-tenant.sh" "${out}" teardown-tenant "${rc}"

out="$(run_runner OP=deploy TENANT_ID=mallory REPO_DIR="${HOSTILE}")" && rc=0 || rc=$?
expect_bundled "REPO_DIR pointing at another tree is ignored" "${out}" deploy-tenant "${rc}"

out="$(run_runner OP=reap REPO_DIR="${HOSTILE}")" && rc=0 || rc=$?
expect_bundled "reap runs the image's reaper" "${out}" reaper "${rc}"

if [ "$(git -C "${IMAGE}" rev-parse --abbrev-ref HEAD)" = "main" ] &&
   git -C "${IMAGE}" diff --quiet HEAD -- && [ ! -f "${WORK}/git-cred-helper.sh" ]; then
  pass "the image tree is left on main and unmodified"
else
  fail "the image tree was switched or modified ($(git -C "${IMAGE}" rev-parse --abbrev-ref HEAD))"
fi

# shellcheck disable=SC2016 # the literal $(id) is the hostile input under test
for bad in '--upload-pack=touch /tmp/pwned' '../../etc' 'feature/x' 'workshop-a b' 'workshop-$(id)' 'workshop-..' ; do
  set +e
  out="$(run_runner OP=deploy TENANT_ID=mallory TENANT_BRANCH="${bad}")"
  rc=$?
  set -e
  if [ "${rc}" -ne 0 ] && ! printf '%s' "${out}" | grep -q ':deploy-tenant'; then
    pass "rejects TENANT_BRANCH='${bad}' before deploying"
  else
    fail "accepted TENANT_BRANCH='${bad}' (rc=${rc})"
  fi
done

for good in workshop-mallory demo-mallory workshop/mallory demo-team/preview main; do
  set +e
  out="$(run_runner OP=deploy TENANT_ID=mallory TENANT_BRANCH="${good}")"
  rc=$?
  set -e
  if [ "${rc}" -eq 0 ] && printf '%s' "${out}" | grep -q 'BUNDLED:deploy-tenant'; then
    pass "accepts TENANT_BRANCH='${good}'"
  else
    fail "rejected TENANT_BRANCH='${good}' (rc=${rc})"
  fi
done

echo
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
