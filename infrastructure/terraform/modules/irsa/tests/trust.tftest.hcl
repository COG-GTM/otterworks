# Regression test: the shared per-service roles reach the whole shared S3
# buckets and DynamoDB tables, so their trust must name exactly one service
# account in the golden namespace -- never a wildcard that also matches the
# tenant namespaces (otterworks-<id>) running workshop-*/demo-* branch code.
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

variables {
  environment       = "dev"
  project           = "otterworks"
  namespace         = "otterworks"
  oidc_provider_arn = "arn:aws:iam::123456789012:oidc-provider/oidc.eks.us-east-1.amazonaws.com/id/EXAMPLE"
  oidc_provider_url = "https://oidc.eks.us-east-1.amazonaws.com/id/EXAMPLE"
  service_accounts = {
    "file-service"  = "{}"
    "audit-service" = "{}"
  }
}

run "shared_roles_trust_only_their_own_service_account" {
  command = plan

  assert {
    condition = alltrue([
      for svc, doc in data.aws_iam_policy_document.assume_role : alltrue([
        for c in flatten([for s in doc.statement : s.condition]) :
        c.test == "StringEquals" && tolist(c.values) == tolist(["system:serviceaccount:otterworks:${svc}"])
        if endswith(c.variable, ":sub")
      ])
    ])
    error_message = "Shared IRSA roles must trust only system:serviceaccount:otterworks:<svc> with StringEquals."
  }

  assert {
    condition = alltrue([
      for svc, doc in data.aws_iam_policy_document.assume_role :
      length([for c in flatten([for s in doc.statement : s.condition]) : c if endswith(c.variable, ":sub")]) == 1
    ])
    error_message = "Each shared IRSA role must carry exactly one :sub condition."
  }

  assert {
    condition = alltrue(flatten([
      for svc, doc in data.aws_iam_policy_document.assume_role : [
        for s in doc.statement :
        length([for c in s.condition : c if endswith(c.variable, ":sub")]) == 1
      ]
    ]))
    error_message = "Every shared IRSA trust statement must pin a :sub; a statement without one trusts every service account."
  }

  assert {
    condition = alltrue(flatten([
      for svc, doc in data.aws_iam_policy_document.assume_role : [
        for c in flatten([for s in doc.statement : s.condition]) : [
          for v in c.values : !strcontains(v, "*")
        ]
      ]
    ]))
    error_message = "Shared IRSA role trust must not contain wildcards."
  }
}
