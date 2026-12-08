#!/usr/bin/env bash
# Globals set below are read by the sourced library.
# shellcheck disable=SC2034
# ------------------------------------------------------------------------------
# Regression tests for tenant AWS isolation (scripts/lib/tenant-common.sh).
#
# Tenant pods run code from any workshop-*/demo-* branch, so a tenant's IRSA
# role must (1) be assumable only by its own namespace's service account and
# (2) reach only its own S3 prefix and DynamoDB tables -- never the shared
# otterworks-<svc>-dev roles, whose policies cover every tenant's data.
#
# `aws` is stubbed and every call is recorded, so this is also a dry run of the
# deploy/teardown AWS steps. VERBOSE=1 prints the recorded calls.
# ------------------------------------------------------------------------------
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   - $1"; }
nope() { FAIL=$((FAIL+1)); echo "  FAIL - $1"; }
check() { if [ "$2" = "$3" ]; then ok "$1"; else nope "$1 (expected '$3', got '$2')"; fi; }

# shellcheck source=../lib/tenant-common.sh
source "${REPO_ROOT}/scripts/lib/tenant-common.sh"
for fn in tenant_scoped_policy tenant_trust_policy tenant_role_name ensure_tenant_aws delete_tenant_aws; do
  declare -F "${fn}" >/dev/null || { echo "  FAIL - ${fn} is not defined: tenants have no scoped AWS access"; exit 1; }
done
log()  { :; }
warn() { :; }

ACCT=123456789012
REGION=us-east-1
OIDC_URL="oidc.eks.${REGION}.amazonaws.com/id/EXAMPLE"
BUCKET="arn:aws:s3:::otterworks-files-dev"
TABLE="arn:aws:dynamodb:${REGION}:${ACCT}:table"

# Shared policies as infrastructure/terraform/main.tf renders them.
shared_policy() {
  case "$1" in
    file-service) jq -nc --arg b "${BUCKET}" --arg t "${TABLE}" '{Version:"2012-10-17",Statement:[
      {Effect:"Allow",Action:["s3:GetObject","s3:PutObject","s3:DeleteObject","s3:ListBucket"],Resource:[$b,($b+"/*")]},
      {Effect:"Allow",Action:["dynamodb:GetItem","dynamodb:PutItem","dynamodb:UpdateItem","dynamodb:DeleteItem","dynamodb:Query","dynamodb:Scan"],
       Resource:[($t+"/otterworks-file-metadata-dev"),($t+"/otterworks-file-metadata-dev/index/*"),
                 ($t+"/otterworks-folders-dev"),($t+"/otterworks-folders-dev/index/*")]}]}' ;;
    notification-service) jq -nc --arg t "${TABLE}" '{Version:"2012-10-17",Statement:[
      {Effect:"Allow",Action:["sqs:ReceiveMessage","sqs:DeleteMessage"],Resource:["arn:aws:sqs:us-east-1:123456789012:q"]},
      {Effect:"Allow",Action:["dynamodb:GetItem","dynamodb:PutItem","dynamodb:Query"],Resource:[($t+"/otterworks-notifications-dev")]},
      {Effect:"Allow",Action:["ses:SendEmail"],Resource:["*"]}]}' ;;
    auth-service) jq -nc '{Version:"2012-10-17",Statement:[
      {Effect:"Allow",Action:["cognito-idp:ListUsers"],Resource:["arn:aws:cognito-idp:us-east-1:123456789012:userpool/x"]}]}' ;;
    *) return 1 ;;
  esac
}

CALLS=""
EXISTING_ROLES=" "
DELETING_TABLES=" "
CREATING_TABLES=" "
FAIL_WAIT=""
DENY_POLICY_READ=""
FAIL_DELETE=""
FAIL_S3=""
FAIL_LIST=""
DENY_GET_ROLE=""
declare -A POLICIES=()
EXISTING_TABLES=" otterworks-file-metadata-dev otterworks-folders-dev otterworks-notifications-dev "
arg() { local want="$1"; shift; while [ $# -gt 0 ]; do [ "$1" = "${want}" ] && { printf '%s' "$2"; return; }; shift; done; }
aws() {
  CALLS+="aws $*"$'\n'
  case "$1 $2" in
    "iam get-role-policy")
      local r; r="$(arg --role-name "$@")"
      if [ -n "${POLICIES[$r]:-}" ]; then printf '%s' "${POLICIES[$r]}"; return 0; fi
      [ -z "${DENY_POLICY_READ}" ] || { echo "An error occurred (AccessDenied) when calling the GetRolePolicy operation" >&2; return 254; }
      r="${r#otterworks-}"
      shared_policy "${r%-dev}" || { echo "An error occurred (NoSuchEntity) when calling the GetRolePolicy operation" >&2; return 254; }
      return 0 ;;
    "iam put-role-policy")
      POLICIES["$(arg --role-name "$@")"]="$(arg --policy-document "$@")" ;;
    "iam get-role")
      [ -z "${DENY_GET_ROLE}" ] || { echo "An error occurred (AccessDenied) when calling the GetRole operation" >&2; return 254; }
      [[ "${EXISTING_ROLES}" == *" $(arg --role-name "$@") "* ]] && return 0
      echo "An error occurred (NoSuchEntity) when calling the GetRole operation" >&2; return 254 ;;
    "iam delete-role-policy")
      unset "POLICIES[$(arg --role-name "$@")]" ;;
    "s3 rm")
      [ -z "${FAIL_S3}" ] || return 1 ;;
    "iam create-role")
      EXISTING_ROLES+="$(arg --role-name "$@") " ;;
    "iam delete-role")
      EXISTING_ROLES="${EXISTING_ROLES/ $(arg --role-name "$@") / }" ;;
    "dynamodb describe-table")
      local t; t="$(arg --table-name "$@")"
      [[ "${EXISTING_TABLES}" == *" ${t} "* ]] || return 254
      if [ "$(arg --query "$@")" = "Table.TableStatus" ]; then
        if [[ "${DELETING_TABLES}" == *" ${t} "* ]]; then echo DELETING
        elif [[ "${CREATING_TABLES}" == *" ${t} "* ]]; then echo CREATING; else echo ACTIVE; fi
        return 0
      fi
      jq -nc --arg t "${t}" '{Table:{TableName:$t,KeySchema:[{AttributeName:"id",KeyType:"HASH"}],
        AttributeDefinitions:[{AttributeName:"id",AttributeType:"S"},{AttributeName:"owner_id",AttributeType:"S"}],
        GlobalSecondaryIndexes:[{IndexName:"owner-index",KeySchema:[{AttributeName:"owner_id",KeyType:"HASH"}],
          Projection:{ProjectionType:"ALL"},IndexStatus:"ACTIVE",ItemCount:3}],ItemCount:3,TableStatus:"ACTIVE"}}' ;;
    "dynamodb wait")
      [ -z "${FAIL_WAIT}" ] || return 255
      if [ "$3" = "table-not-exists" ]; then
        t="$(arg --table-name "$@")"
        EXISTING_TABLES="${EXISTING_TABLES/ ${t} / }"; DELETING_TABLES="${DELETING_TABLES/ ${t} / }"
      fi ;;
    "dynamodb delete-table")
      [ -z "${FAIL_DELETE}" ] || return 1 ;;
    "dynamodb create-table")
      EXISTING_TABLES+="$(arg --cli-input-json "$@" | jq -r .TableName) " ;;
    "dynamodb list-tables")
      [ -z "${FAIL_LIST}" ] || return 254
      jq -nc --arg t "${EXISTING_TABLES}" '{TableNames: ($t | split(" ") | map(select(length > 0)))}' ;;
  esac
  return 0
}

echo "tenant role policy is narrowed to the tenant"

P="$(shared_policy file-service | tenant_scoped_policy alice)"
check "S3 objects only under tenants/alice/" \
  "$(jq -c '[.Statement[] | select(.Action | index("s3:GetObject")) | .Resource[]]' <<<"${P}")" \
  "[\"${BUCKET}/tenants/alice/*\"]"
check "ListBucket only for the tenant prefix" \
  "$(jq -c '[.Statement[] | select(.Action == ["s3:ListBucket"]) | .Condition.StringLike["s3:prefix"]]' <<<"${P}")" \
  '[["tenants/alice/","tenants/alice/*"]]'
check "DynamoDB only on the tenant's own tables" \
  "$(jq -r '[.Statement[] | select(.Action[0] | startswith("dynamodb:")) | .Resource[] | split(":table/")[1]] | join(" ")' <<<"${P}")" \
  "otterworks-tenant-alice.otterworks-file-metadata-dev otterworks-tenant-alice.otterworks-file-metadata-dev/index/* otterworks-tenant-alice.otterworks-folders-dev otterworks-tenant-alice.otterworks-folders-dev/index/*"
check "no shared bucket objects or shared tables" \
  "$(jq -r --arg b "${BUCKET}/*" '[.Statement[].Resource[] | select(. == $b or test(":table/otterworks-(?!tenant-)"))] | length' <<<"${P}")" "0"
check "another tenant's prefix is not covered" \
  "$(jq -r '[.. | strings | select(contains("bob"))] | length' <<<"${P}")" "0"
check "SQS/SES are dropped, DynamoDB kept" \
  "$(shared_policy notification-service | tenant_scoped_policy alice | jq -c '[.Statement[].Action[]]')" \
  '["dynamodb:GetItem","dynamodb:PutItem","dynamodb:Query"]'
check "a service with no tenant-safe access gets no statements" \
  "$(shared_policy auth-service | tenant_scoped_policy alice | jq '.Statement | length')" "0"

echo "tenant role trust admits exactly one service account"

T="$(tenant_trust_policy "arn:aws:iam::${ACCT}:oidc-provider/${OIDC_URL}" "${OIDC_URL}" otterworks-alice file-service)"
check "sub is an exact StringEquals match" \
  "$(jq -r --arg k "${OIDC_URL}:sub" '.Statement[0].Condition.StringEquals[$k]' <<<"${T}")" \
  "system:serviceaccount:otterworks-alice:file-service"
check "audience pinned" \
  "$(jq -r --arg k "${OIDC_URL}:aud" '.Statement[0].Condition.StringEquals[$k]' <<<"${T}")" "sts.amazonaws.com"
check "no StringLike / wildcard anywhere" "$(grep -c -e StringLike -e '\*' <<<"${T}")" "0"

echo "role names"

check "short ids are readable" "$(tenant_role_name alice file-service)" "otterworks-tenant-alice.file-service"
LONG="$(printf 'x%.0s' {1..40})"
check "40-char ids fit IAM's 64-char limit" "$( [ "$(tenant_role_name "${LONG}" notification-service | wc -c)" -le 64 ] && echo yes)" "yes"
check "long ids hash stably" "$(tenant_role_name "${LONG}" file-service)" "$(tenant_role_name "${LONG}" file-service)"
HASHED="$(tenant_role_name "${LONG}" file-service)"; HASH="${HASHED#otterworks-tenant-_}"; HASH="${HASH%%.*}"
check "no literal id can name a hashed tenant's role" \
  "$( [ "$(tenant_role_name "${HASH}" file-service)" != "${HASHED}" ] && [ "$(tenant_role_name "$(sanitize_id "_${HASH}")" file-service)" != "${HASHED}" ] && echo distinct)" "distinct"
# shellcheck disable=SC2329 # the stubs shadow the real hash tools
check "without a sha256 tool, long ids fail instead of sharing one role name" \
  "$( ( sha256sum() { return 127; }; shasum() { return 127; }; tenant_role_name "${LONG}" file-service ) >/dev/null 2>&1 || echo failed)" "failed"

echo "deploy dry run (ensure_tenant_aws + build_helm_args)"

AWS_ACCOUNT_ID="${ACCT}"; AWS_REGION="${REGION}"
ensure_tenant_aws alice otterworks-alice "${OIDC_URL}" api-gateway auth-service file-service notification-service web-app
RC=$?
check "succeeds" "${RC}" "0"
check "creates roles only for services with tenant-safe access" \
  "$(grep '^aws iam create-role' <<<"${CALLS}" | sed -E 's/.*--role-name ([^ ]+).*/\1/' | tr '\n' ' ')" \
  "otterworks-tenant-alice.file-service otterworks-tenant-alice.notification-service "
check "every tenant role carries the permissions boundary" \
  "$(grep '^aws iam create-role' <<<"${CALLS}" | grep -vc -- "--permissions-boundary arn:aws:iam::${ACCT}:policy/otterworks-tenant-boundary")" "0"
check "never touches a shared role's trust or policy" \
  "$(grep -cE '^aws iam (update-assume-role-policy|put-role-policy|create-role) .*--role-name otterworks-[a-z-]+-dev' <<<"${CALLS}")" "0"
check "copies the referenced tables for the tenant" \
  "$(grep '^aws dynamodb create-table' <<<"${CALLS}" | grep -o 'otterworks-tenant-alice\.[a-z-]*' | sort -u | tr '\n' ' ')" \
  "otterworks-tenant-alice.otterworks-file-metadata-dev otterworks-tenant-alice.otterworks-folders-dev otterworks-tenant-alice.otterworks-notifications-dev "
check "table copy keeps the indexes and drops live stats" \
  "$(grep '^aws dynamodb create-table' <<<"${CALLS}" | head -1 | sed 's/.*--cli-input-json //' | jq -c '[.GlobalSecondaryIndexes[0] | keys, has("ItemCount")]')" \
  '[["IndexName","KeySchema","Projection"],false]'

T_S3_PREFIX="tenants/alice/"; T_TABLE_PREFIX="${TENANT_AWS_PREFIX}alice."
T_REDIS_HOST=redis; T_MEILI_URL=x; T_DB_NAME=otterworks_alice; T_WIRE_EVENTING=false
S3_FILE_BUCKET=otterworks-files-dev; DDB_FILE_META=otterworks-file-metadata-dev
DDB_FOLDERS=otterworks-folders-dev; DDB_VERSIONS=otterworks-file-versions-dev; DDB_SHARES=otterworks-file-shares-dev
JWT_SECRET=""
build_helm_args file-service
ARGS=" ${EXTRA_ARGS[*]} "
check "file-service uses the tenant role" \
  "$(grep -o 'serviceAccount.roleArn=[^ ]*' <<<"${ARGS}")" \
  "serviceAccount.roleArn=arn:aws:iam::${ACCT}:role/otterworks-tenant-alice.file-service"
check "file-service writes under the tenant prefix" "$(grep -o 'config.S3_KEY_PREFIX=[^ ]*' <<<"${ARGS}")" "config.S3_KEY_PREFIX=tenants/alice/"
check "file-service uses the tenant's table" \
  "$(grep -o 'config.DYNAMODB_TABLE=[^ ]*' <<<"${ARGS}")" "config.DYNAMODB_TABLE=otterworks-tenant-alice.otterworks-file-metadata-dev"
build_helm_args api-gateway
check "a service without a tenant role gets no AWS role at all" "$(grep -c roleArn <<<" ${EXTRA_ARGS[*]} ")" "0"

DENY_POLICY_READ=1
ensure_tenant_aws carol otterworks-carol "${OIDC_URL}" file-service 2>/dev/null
RC=$?
DENY_POLICY_READ=""
check "an unreadable shared policy fails the deploy (no unwired pods)" "$( [ "${RC}" -ne 0 ] && echo failed)" "failed"
check "  ... and creates no role for it" "${TENANT_ROLE_ARNS[file-service]##*/}" "otterworks-tenant-alice.file-service"

DELETING_TABLES=" otterworks-tenant-dave.otterworks-folders-dev "
EXISTING_TABLES+="otterworks-tenant-dave.otterworks-folders-dev "
CALLS=""
ensure_tenant_table otterworks-folders-dev otterworks-tenant-dave.otterworks-folders-dev dave
check "a table still being deleted is waited out and recreated, not reused" \
  "$(grep -oE '^aws dynamodb (wait table-not-exists|create-table)' <<<"${CALLS}" | tr '\n' ' ')" \
  "aws dynamodb wait table-not-exists aws dynamodb create-table "

CREATING_TABLES=" otterworks-tenant-dave.otterworks-files-dev "
EXISTING_TABLES+="otterworks-tenant-dave.otterworks-files-dev "
FAIL_WAIT=1; CALLS=""
ensure_tenant_table otterworks-files-dev otterworks-tenant-dave.otterworks-files-dev dave >/dev/null 2>&1
RC=$?
check "a table still CREATING is waited for, and a failed wait fails provisioning" \
  "$( [ "${RC}" -ne 0 ] && echo failed) $(grep -cE '^aws dynamodb wait table-exists' <<<"${CALLS}")" "failed 1"
CALLS=""
ensure_tenant_table otterworks-folders-dev otterworks-tenant-dave.otterworks-folders-dev2 dave >/dev/null 2>&1
RC=$?
FAIL_WAIT=""; CREATING_TABLES=" "
check "a new table whose readiness wait fails fails provisioning" \
  "$( [ "${RC}" -ne 0 ] && echo failed) $(grep -oE '^aws dynamodb (create-table|wait table-exists)' <<<"${CALLS}" | tr '\n' ' ')" \
  "failed aws dynamodb create-table aws dynamodb wait table-exists "

CALLS=""
ensure_tenant_aws alice otterworks-alice "${OIDC_URL}" file-service
check "redeploy is idempotent (no new roles or tables)" \
  "$(grep -cE '^aws (iam create-role|dynamodb create-table)' <<<"${CALLS}")" "0"
check "redeploy refreshes trust on the tenant role only" \
  "$(grep '^aws iam update-assume-role-policy' <<<"${CALLS}" | sed -E 's/.*--role-name ([^ ]+).*/\1/')" \
  "otterworks-tenant-alice.file-service"

echo "teardown dry run (delete_tenant_aws)"

EXISTING_TABLES+="otterworks-tenant-bob.otterworks-file-metadata-dev "
EXISTING_ROLES+="otterworks-tenant-bob.file-service "
CALLS=""
delete_tenant_aws alice
check "deletes the tenant's roles" \
  "$(grep '^aws iam delete-role ' <<<"${CALLS}" | sed -E 's/.*--role-name ([^ ]+).*/\1/' | tr '\n' ' ')" \
  "otterworks-tenant-alice.file-service otterworks-tenant-alice.notification-service "
check "deletes only the tenant's tables" \
  "$(grep '^aws dynamodb delete-table' <<<"${CALLS}" | sed -E 's/.*--table-name ([^ ]+).*/\1/' | tr '\n' ' ')" \
  "otterworks-tenant-alice.otterworks-file-metadata-dev otterworks-tenant-alice.otterworks-folders-dev otterworks-tenant-alice.otterworks-notifications-dev "
check "empties the tenant's S3 prefix" \
  "$(grep '^aws s3 rm' <<<"${CALLS}" | sed -E 's/^aws s3 rm ([^ ]+).*/\1/' | sort -u | tr '\n' ' ')" \
  "s3://otterworks-files-dev/tenants/alice/ "
check "leaves other tenants alone" "$(grep -c bob <<<"${CALLS}")" "0"
check "revokes the role (all statements Deny) before purging S3" \
  "$(grep -nE '^aws (iam put-role-policy --role-name otterworks-tenant-alice.file-service|s3 rm)' <<<"${CALLS}" | head -2 \
     | sed -E 's/^[0-9]+:aws (iam put-role-policy|s3 rm).*/\1/' | tr '\n' ',')" "iam put-role-policy,s3 rm,"
check "  ... with a policy that allows nothing" \
  "$(grep '^aws iam put-role-policy --role-name otterworks-tenant-alice.file-service' <<<"${CALLS}" | head -1 \
     | sed 's/.*--policy-document //' | jq -r '[.Statement[].Effect] | unique | join(",")')" "Deny"
check "succeeds when everything is gone" "$(delete_tenant_aws alice >/dev/null; echo $?)" "0"
FAIL_DELETE=1
delete_tenant_aws bob >/dev/null 2>&1
RC=$?
FAIL_DELETE=""
check "reports failure when a table survives (id must not be reused)" "$( [ "${RC}" -ne 0 ] && echo failed)" "failed"

EXISTING_ROLES+="otterworks-tenant-erin.file-service "
POLICIES[otterworks-tenant-erin.file-service]="$(shared_policy file-service | tenant_scoped_policy erin)"
FAIL_S3=1; CALLS=""
delete_tenant_aws erin >/dev/null 2>&1
RC=$?
FAIL_S3=""
check "a failed S3 purge fails teardown" "$( [ "${RC}" -ne 0 ] && echo failed)" "failed"
check "  ... and keeps the role whose policy names the bucket" "$(grep -c '^aws iam delete-role ' <<<"${CALLS}")" "0"
CALLS=""
delete_tenant_aws erin >/dev/null 2>&1
check "  ... so a retry still purges the bucket" \
  "$(grep '^aws s3 rm' <<<"${CALLS}" | sed -E 's/^aws s3 rm ([^ ]+).*/\1/')" "s3://otterworks-files-dev/tenants/erin/"

DENY_GET_ROLE=1
delete_tenant_aws frank >/dev/null 2>&1
RC=$?
DENY_GET_ROLE=""
check "an unreadable role fails teardown instead of being skipped" "$( [ "${RC}" -ne 0 ] && echo failed)" "failed"
FAIL_LIST=1
delete_tenant_aws frank >/dev/null 2>&1
RC=$?
FAIL_LIST=""
check "an unlistable table set fails teardown" "$( [ "${RC}" -ne 0 ] && echo failed)" "failed"

echo
echo "${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
