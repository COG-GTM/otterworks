# Regression test for the IRSA trust policy: each shared per-service role may be
# assumed only by its own service account in the golden namespace. A tenant
# namespace (otterworks-<id>) runs code from workshop-*/demo-* branches and must
# never be able to assume these roles, which reach the whole shared buckets and
# tables.
#
# Runs offline: aws_iam_policy_document is rendered locally by the provider.
provider "aws" {
  region                      = "us-east-1"
  access_key                  = "test"
  secret_key                  = "test"
  skip_credentials_validation = true
  skip_requesting_account_id  = true
  skip_metadata_api_check     = true
}

variables {
  environment       = "dev"
  project           = "otterworks"
  namespace         = "otterworks"
  oidc_provider_arn = "arn:aws:iam::123456789012:oidc-provider/oidc.eks.us-east-1.amazonaws.com/id/EXAMPLE"
  oidc_provider_url = "https://oidc.eks.us-east-1.amazonaws.com/id/EXAMPLE"
  service_accounts = {
    "file-service"  = "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":\"s3:GetObject\",\"Resource\":\"*\"}]}"
    "audit-service" = "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":\"s3:PutObject\",\"Resource\":\"*\"}]}"
  }
}

run "shared_roles_trust_only_their_own_namespace" {
  command = plan

  assert {
    condition = alltrue([
      for svc, doc in data.aws_iam_policy_document.assume_role :
      alltrue([
        for s in jsondecode(doc.json).Statement :
        s.Condition["StringEquals"]["oidc.eks.us-east-1.amazonaws.com/id/EXAMPLE:sub"] == "system:serviceaccount:otterworks:${svc}"
      ])
    ])
    error_message = "Each role must trust exactly system:serviceaccount:otterworks:<svc> via StringEquals."
  }

  assert {
    condition = alltrue([
      for svc, doc in data.aws_iam_policy_document.assume_role :
      alltrue([for s in jsondecode(doc.json).Statement : !contains(keys(s.Condition), "StringLike")])
    ])
    error_message = "No wildcard (StringLike) subject may be trusted: it would admit every otterworks-* tenant namespace."
  }

  assert {
    condition = alltrue([
      for svc, doc in data.aws_iam_policy_document.assume_role :
      !strcontains(doc.json, "*")
    ])
    error_message = "The trust policy must not contain any wildcard."
  }
}
