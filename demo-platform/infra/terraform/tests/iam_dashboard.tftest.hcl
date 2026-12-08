# Renders the control-plane IRSA policy with the real AWS provider and checks
# which IAM roles it lets the dashboard/runner rewrite the trust policy of.
# Every data source that reads the account and every resource is overridden, so
# nothing calls AWS and no credentials are needed:
#   terraform init -backend=false && terraform test
# (an apply here only writes the overridden values to the test's own state).

provider "aws" {
  region                      = "us-east-1"
  access_key                  = "test"
  secret_key                  = "test"
  skip_credentials_validation = true
  skip_requesting_account_id  = true
  skip_metadata_api_check     = true
  skip_region_validation      = true
}

variables {
  budget_alert_emails = ["ops@example.com"]
}

override_data {
  target = data.aws_caller_identity.current
  values = { account_id = "123456789012" }
}

override_data {
  target = data.aws_eks_cluster.this
  values = {
    arn      = "arn:aws:eks:us-east-1:123456789012:cluster/otterworks-dev"
    identity = [{ oidc = [{ issuer = "https://oidc.eks.us-east-1.amazonaws.com/id/EXAMPLE" }] }]
  }
}

override_data {
  target = data.aws_route53_zone.demo
  values = { zone_id = "Z0000000000000", arn = "arn:aws:route53:::hostedzone/Z0000000000000" }
}

override_data {
  target = data.aws_iam_openid_connect_provider.github
  values = { arn = "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com" }
}

override_resource {
  target = aws_dynamodb_table.control
  values = { arn = "arn:aws:dynamodb:us-east-1:123456789012:table/otterworks-demo-control" }
}
override_resource {
  target = aws_kms_key.control
  values = { arn = "arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000001" }
}
override_resource {
  target = aws_kms_key.dashboard_passcode
  values = { arn = "arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000002" }
}
override_resource {
  target = aws_secretsmanager_secret.dashboard_passcode
  values = { arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:otterworks-dashboard-passcode" }
}
override_resource {
  target = aws_kms_alias.control
}
override_resource {
  target = aws_kms_alias.dashboard_passcode
}
override_resource {
  target = aws_dynamodb_table_item.reaper_config
}
override_resource {
  target = aws_budgets_budget.monthly
}
override_resource {
  target = aws_iam_role.dashboard
  values = { id = "otterworks-demo-ops-dashboard-dev" }
}
override_resource {
  target = aws_iam_role_policy.dashboard
}
override_resource {
  target = aws_iam_role.dns
  values = { id = "otterworks-demo-dns-dev" }
}
override_resource {
  target = aws_iam_role_policy.dns
}
override_resource {
  target = aws_iam_role.github_actions
  values = { id = "otterworks-github-actions" }
}
override_resource {
  target = aws_iam_role_policy.github_actions
}
override_resource {
  target = aws_iam_user.provisioner
  values = { name = "de-demo-provisioner" }
}
override_resource {
  target = aws_iam_user_policy.provisioner
}

run "trust_edits_are_limited_to_the_per_service_irsa_roles" {
  command = apply

  # Exactly the shared per-service roles, by full ARN.
  assert {
    condition = toset(flatten([
      for s in jsondecode(data.aws_iam_policy_document.dashboard.json).Statement :
      s.Resource if s.Sid == "TenantIrsaTrust"
      ])) == toset([
      for svc in [
        "api-gateway", "auth-service", "file-service", "document-service", "search-service",
        "collab-service", "notification-service", "audit-service", "analytics-service",
        "admin-service",
      ] : "arn:aws:iam::123456789012:role/otterworks-${svc}-dev"
    ])
    error_message = "TenantIrsaTrust must list exactly the otterworks-<svc>-dev IRSA role ARNs."
  }

  # deploy-tenant.sh reads the trust (GetRole) before appending to it
  # (UpdateAssumeRolePolicy); both must stay granted.
  assert {
    condition = toset(flatten([
      for s in jsondecode(data.aws_iam_policy_document.dashboard.json).Statement :
      s.Action if s.Sid == "TenantIrsaTrust"
    ])) == toset(["iam:GetRole", "iam:UpdateAssumeRolePolicy"])
    error_message = "TenantIrsaTrust must grant exactly iam:GetRole and iam:UpdateAssumeRolePolicy."
  }

  # No statement may grant a trust rewrite (or the GetRole that precedes it) on
  # a wildcard role ARN or on "*".
  assert {
    condition = alltrue(flatten([
      for s in jsondecode(data.aws_iam_policy_document.dashboard.json).Statement : [
        for r in flatten([s.Resource]) : !strcontains(r, "*") && !strcontains(r, "?")
      ] if length(setintersection(toset(flatten([s.Action])), toset(["iam:UpdateAssumeRolePolicy", "iam:GetRole", "iam:*", "*"]))) > 0
    ]))
    error_message = "iam:UpdateAssumeRolePolicy / iam:GetRole must never be granted on a wildcard resource."
  }

  # The platform roles that share the otterworks- prefix stay out of reach.
  assert {
    condition = length(setintersection(
      toset(flatten([
        for s in jsondecode(data.aws_iam_policy_document.dashboard.json).Statement :
        flatten([s.Resource]) if contains(flatten([s.Action]), "iam:UpdateAssumeRolePolicy")
      ])),
      toset([
        for name in [
          "otterworks-eks-cluster-dev", "otterworks-eks-nodes-dev", "otterworks-karpenter-dev",
          "otterworks-ebs-csi-driver-dev", "otterworks-github-actions", "otterworks-demo-dns-dev",
          "otterworks-demo-ops-dashboard-dev",
        ] : "arn:aws:iam::123456789012:role/${name}"
      ])
    )) == 0
    error_message = "The control plane must not be able to rewrite the trust of a platform role."
  }

  # The list must cover every role the irsa module creates, or deploy/teardown
  # would be refused on the ones it leaves out.
  assert {
    condition = toset(var.tenant_irsa_services) == toset(flatten(regexall(
      "(?m)^    \"([a-z0-9-]+)\" = jsonencode\\(",
      file("${path.module}/../../../infrastructure/terraform/main.tf")
    )))
    error_message = "tenant_irsa_services must match the service_accounts of module \"irsa\" in infrastructure/terraform/main.tf."
  }

  # ...and the ARNs above only name those roles while the module keeps naming
  # them otterworks-<svc>-<env> with the default "/" path.
  assert {
    condition = strcontains(
      file("${path.module}/../../../infrastructure/terraform/modules/irsa/main.tf"),
      "name               = \"$${var.project}-$${each.key}-$${var.environment}\""
      ) && !can(regex("(?m)^\\s*path\\s*=",
        file("${path.module}/../../../infrastructure/terraform/modules/irsa/main.tf")
    ))
    error_message = "The irsa module's role name or path changed; update local.tenant_irsa_role_arns to the ARNs it now creates."
  }
}

run "platform_role_names_are_rejected" {
  command = plan

  variables {
    tenant_irsa_services = ["file-service", "karpenter"]
  }

  expect_failures = [var.tenant_irsa_services]
}

run "trust_follows_the_irsa_role_environment_not_the_control_plane" {
  command = apply

  variables {
    environment = "prod"
  }

  assert {
    condition = alltrue([
      for r in flatten([
        for s in jsondecode(data.aws_iam_policy_document.dashboard.json).Statement :
        s.Resource if s.Sid == "TenantIrsaTrust"
      ]) : endswith(r, "-dev")
    ])
    error_message = "TenantIrsaTrust must name the -dev roles deploy-tenant.sh/teardown-tenant.sh edit, whatever the control plane's environment."
  }
}

run "empty_service_list_is_rejected" {
  command = plan

  variables {
    tenant_irsa_services = []
  }

  expect_failures = [var.tenant_irsa_services]
}

run "wildcards_are_rejected" {
  command = plan

  variables {
    tenant_irsa_services = ["*"]
  }

  expect_failures = [var.tenant_irsa_services]
}
