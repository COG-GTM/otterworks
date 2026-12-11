#!/usr/bin/env bash
# Many globals here are read only by the sourced library.
# shellcheck disable=SC2034
# ------------------------------------------------------------------------------
# Regression tests for tenant IRSA isolation.
#
# Tenant namespaces run code from any workshop-*/demo-* branch. They must never
# be able to assume the shared per-service roles (whole shared buckets and
# tables); each tenant gets its own role trusted by exactly its own service
# account and scoped to tenants/<id>/ and its own DynamoDB tables.
#
# aws / kubectl are stubbed; this runs anywhere with bash + jq.
# ------------------------------------------------------------------------------
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PASS=0; FAIL=0
ok()    { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope()  { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }
check() { if [ "$2" = "$3" ]; then ok "$1"; else nope "$1 (expected '$3', got '$2')"; fi; }

# shellcheck source=/dev/null
source "${REPO_ROOT}/scripts/lib/tenant-common.sh"
log()  { :; }
warn() { :; }
err()  { :; }
kubectl() { return 1; }

ACCT=123456789012
OIDC="oidc.eks.us-east-1.amazonaws.com/id/EXAMPLE"
BUCKET="otterworks-files-dev"
SHARED_FILE_POLICY="$(jq -nc --arg b "arn:aws:s3:::${BUCKET}" --arg t "arn:aws:dynamodb:us-east-1:${ACCT}:table" '{
  Version: "2012-10-17",
  Statement: [
    { Effect: "Allow", Action: ["s3:GetObject","s3:PutObject","s3:DeleteObject","s3:ListBucket"],
      Resource: [$b, ($b + "/*")] },
    { Effect: "Allow", Action: ["dynamodb:GetItem","dynamodb:PutItem","dynamodb:Query","dynamodb:Scan"],
      Resource: [($t + "/otterworks-file-metadata-dev"), ($t + "/otterworks-file-metadata-dev/index/*"),
                 ($t + "/otterworks-folders-dev")] },
    { Effect: "Allow", Action: ["sns:Publish"], Resource: ["arn:aws:sns:us-east-1:'"${ACCT}"':otterworks-events"] }
  ]}')"

# Stubbed AWS: records every call, answers what ensure/delete_tenant_aws ask.
CALLS="$(mktemp)"; trap 'rm -f "${CALLS}"' EXIT
OIDC_ISSUER="https://${OIDC}"
EXISTING_ROLES=""
TABLES_JSON='{"TableNames":[]}'
aws() {
  echo "$*" >> "${CALLS}"
  case "$1 $2" in
    "eks describe-cluster") echo "${OIDC_ISSUER}" ;;
    "iam get-role-policy")  echo "${SHARED_FILE_POLICY}" ;;
    "iam get-role")
      local role="$4"
      [ "${GET_ROLE_BROKEN:-}" = true ] && { echo "AccessDenied" >&2; return 254; }
      case " ${EXISTING_ROLES} " in *" ${role} "*) ;; *) echo "An error occurred (NoSuchEntity)" >&2; return 254 ;; esac
      echo "arn:aws:iam::${ACCT}:role/otterworks-tenant/${role}" ;;
    "iam create-role")
      EXISTING_ROLES="${EXISTING_ROLES} $4" ;;
    "iam list-role-policies") echo "tenant-scoped" ;;
    "dynamodb describe-table")
      case "$4" in
        otterworks-tenant-*) return 254 ;;
        *) jq -nc '{Table:{AttributeDefinitions:[{AttributeName:"id",AttributeType:"S"}],
                           KeySchema:[{AttributeName:"id",KeyType:"HASH"}],
                           GlobalSecondaryIndexes:[{IndexName:"owner-index",KeySchema:[{AttributeName:"id",KeyType:"HASH"}],
                                                    Projection:{ProjectionType:"ALL"},IndexStatus:"ACTIVE"}]}}' ;;
      esac ;;
    "dynamodb list-tables") echo "${TABLES_JSON}" ;;
  esac
  return 0
}

echo "shared role trust (Terraform)"
irsa_tf="${REPO_ROOT}/infrastructure/terraform/modules/irsa/main.tf"
if grep -q 'StringLike' "${irsa_tf}"; then nope "shared IRSA trust uses StringLike"; else ok "shared IRSA trust has no StringLike"; fi
# shellcheck disable=SC2016  # literal Terraform interpolation
if grep -qF '${var.namespace}-*' "${irsa_tf}"; then nope "shared IRSA trust matches every tenant namespace"; else ok "shared IRSA trust is not a namespace wildcard"; fi

echo "no wildcard enablement path"
if [ -e "${REPO_ROOT}/demo-platform/scripts/enable-tenant-irsa-wildcard.sh" ]; then
  nope "enable-tenant-irsa-wildcard.sh still exists"
else
  ok "enable-tenant-irsa-wildcard.sh removed"
fi
hits="$(grep -rlE 'serviceaccount:otterworks-\*' "${REPO_ROOT}/scripts" "${REPO_ROOT}/demo-platform" \
  --include='*.sh' --include='*.tf' 2>/dev/null | grep -v '/tests/' || true)"
check "no script grants system:serviceaccount:otterworks-*" "${hits}" ""

echo "tenant trust policy"
trust="$(tenant_trust_policy "arn:aws:iam::${ACCT}:oidc-provider/${OIDC}" "${OIDC}" otterworks-alice file-service)"
check "one statement" "$(echo "${trust}" | jq '.Statement | length')" "1"
check "sub is exact" "$(echo "${trust}" | jq -r --arg u "${OIDC}" '.Statement[0].Condition.StringEquals[$u + ":sub"]')" \
  "system:serviceaccount:otterworks-alice:file-service"
check "aud pinned" "$(echo "${trust}" | jq -r --arg u "${OIDC}" '.Statement[0].Condition.StringEquals[$u + ":aud"]')" "sts.amazonaws.com"
check "no StringLike" "$(echo "${trust}" | jq '[.. | objects | select(has("StringLike"))] | length')" "0"

echo "tenant role policy"
pol="$(echo "${SHARED_FILE_POLICY}" | tenant_role_policy alice)"
check "object access only under tenants/alice/" \
  "$(echo "${pol}" | jq -c '[.Statement[] | select(.Action | index("s3:GetObject")) | .Resource[]]')" \
  "[\"arn:aws:s3:::${BUCKET}/tenants/alice/*\"]"
check "no whole-bucket object access" \
  "$(echo "${pol}" | jq --arg b "arn:aws:s3:::${BUCKET}/*" '[.Statement[].Resource[] | select(. == $b)] | length')" "0"
check "ListBucket limited to the tenant prefix" \
  "$(echo "${pol}" | jq -c '[.Statement[] | select(.Action | index("s3:ListBucket")) | .Condition.StringLike["s3:prefix"]] | .[0]')" \
  '["tenants/alice/","tenants/alice/*"]'
check "DynamoDB only on the tenant's own tables" \
  "$(echo "${pol}" | jq '[.Statement[] | select(.Action[0] | startswith("dynamodb:")) | .Resource[]
                          | select(contains(":table/otterworks-tenant-alice.") | not)] | length')" "0"
check "tenant table keeps index ARNs" \
  "$(echo "${pol}" | jq -r '[.Statement[].Resource[] | select(endswith("/index/*"))][0]')" \
  "arn:aws:dynamodb:us-east-1:${ACCT}:table/otterworks-tenant-alice.otterworks-file-metadata-dev/index/*"
check "non-data actions dropped" "$(echo "${pol}" | jq '[.Statement[].Action[] | select(startswith("sns:"))] | length')" "0"

echo "ensure_tenant_aws"
ATTENDEE_ID=alice; NS=otterworks-alice; AWS_ACCOUNT_ID="${ACCT}"
IRSA_JSON="{\"file-service\":\"arn:aws:iam::${ACCT}:role/otterworks-file-service-dev\"}"
TENANT_SERVICES=(api-gateway file-service)
: > "${CALLS}"
if ensure_tenant_aws; then ok "succeeds"; else nope "succeeds"; fi
check "never changes a shared role" \
  "$(grep -E '^iam (update-assume-role-policy|put-role-policy|create-role).*otterworks-[a-z-]+-dev( |$)' "${CALLS}" | grep -vc 'otterworks-tenant' )" "0"
check "only reads the shared policy" \
  "$(grep -E 'otterworks-file-service-dev' "${CALLS}" | cut -d' ' -f1-2 | sort -u | tr '\n' ' ')" "iam get-role-policy "
if grep -qE '^iam create-role --role-name ot-alice\.file-service --path /otterworks-tenant/ .*--permissions-boundary arn:aws:iam::'"${ACCT}"':policy/otterworks-tenant-boundary' "${CALLS}"; then
  ok "creates ot-alice.file-service under the tenant path with the boundary"
else
  nope "creates the tenant role with path + boundary"
fi
check "role ARN recorded for helm" "$(echo "${TENANT_ROLE_ARNS}" | jq -r '."file-service"')" \
  "arn:aws:iam::${ACCT}:role/otterworks-tenant/ot-alice.file-service"
check "services without a shared role get none" "$(echo "${TENANT_ROLE_ARNS}" | jq -r '."api-gateway" // "none"')" "none"
check "creates the tenant's tables" \
  "$(grep -oE 'TableName":"[^"]+' "${CALLS}" | sort -u | tr '\n' ' ')" \
  'TableName":"otterworks-tenant-alice.otterworks-file-metadata-dev TableName":"otterworks-tenant-alice.otterworks-folders-dev '
OIDC_ISSUER="None"
if ensure_tenant_aws; then nope "fails closed without an OIDC issuer"; else ok "fails closed without an OIDC issuer"; fi
OIDC_ISSUER="https://${OIDC}"

echo "build_helm_args"
JWT_SECRET=""; T_WIRE_EVENTING=false; T_REDIS_HOST=redis; T_MEILI_URL=x; T_DB_NAME=otterworks_alice
S3_FILE_BUCKET="${BUCKET}"; DDB_FILE_META=otterworks-file-metadata-dev; DDB_FOLDERS=otterworks-folders-dev
DDB_VERSIONS=otterworks-file-versions-dev; DDB_SHARES=otterworks-file-shares-dev
build_helm_args file-service
args=" ${EXTRA_ARGS[*]} "
case "${args}" in *"serviceAccount.roleArn=arn:aws:iam::${ACCT}:role/otterworks-tenant/ot-alice.file-service "*) ok "uses the tenant role" ;; *) nope "uses the tenant role" ;; esac
case "${args}" in *"otterworks-file-service-dev"*) nope "never the shared role" ;; *) ok "never the shared role" ;; esac
case "${args}" in *"config.S3_KEY_PREFIX=tenants/alice/ "*) ok "S3 key prefix set" ;; *) nope "S3 key prefix set" ;; esac
case "${args}" in *"config.DYNAMODB_TABLE=otterworks-tenant-alice.otterworks-file-metadata-dev "*) ok "tenant metadata table" ;; *) nope "tenant metadata table" ;; esac
TENANT_ROLE_ARNS="{}"
build_helm_args file-service
case " ${EXTRA_ARGS[*]} " in *"serviceAccount.roleArn"*) nope "no role without a tenant role" ;; *) ok "no role without a tenant role" ;; esac

echo "delete_tenant_aws"
: > "${CALLS}"
EXISTING_ROLES="ot-alice.file-service ot-alice2.file-service"
TABLES_JSON='{"TableNames":["otterworks-tenant-alice.otterworks-folders-dev","otterworks-tenant-alice2.otterworks-folders-dev","otterworks-folders-dev"]}'
S3_AUDIT_BUCKET=""
if delete_tenant_aws; then ok "succeeds"; else nope "succeeds"; fi
check "deletes only this tenant's roles" "$(grep '^iam delete-role ' "${CALLS}" | tr '\n' ' ')" "iam delete-role --role-name ot-alice.file-service "
check "deletes only this tenant's tables" "$(grep '^dynamodb delete-table' "${CALLS}" | awk '{print $4}' | tr '\n' ' ')" \
  "otterworks-tenant-alice.otterworks-folders-dev "
check "purges the tenant S3 prefix" "$(grep '^s3 rm' "${CALLS}" | awk '{print $3}')" "s3://${BUCKET}/tenants/alice/"

GET_ROLE_BROKEN=true
if delete_tenant_aws; then nope "reports failure when roles cannot be looked up"; else ok "reports failure when roles cannot be looked up"; fi
GET_ROLE_BROKEN=false

echo "reaper gc_s3"
eval "$(sed -n '/^gc_s3()/,/^}/p' "${REPO_ROOT}/demo-platform/reaper/reaper.sh")"
list_shared_buckets() { echo "${BUCKET}"; }
: > "${CALLS}"
gc_s3 tenants
check "a tenant named 'tenants' never purges every tenant's root" \
  "$(grep -c "^s3 rm s3://${BUCKET}/tenants/ " "${CALLS}")" "0"

echo
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
