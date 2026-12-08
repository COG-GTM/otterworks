// Centralised, typed access to runtime configuration. Nothing here reads a
// secret's value into logs; callers only ever compare/sign with them.

export const env = {
  get dashboardPasscode(): string | undefined {
    return process.env.DASHBOARD_PASSCODE;
  },
  get sessionSecret(): string | undefined {
    return process.env.SESSION_SECRET;
  },
  get controlTable(): string {
    return process.env.CONTROL_TABLE || "otterworks-demo-control";
  },
  get awsRegion(): string {
    return process.env.AWS_REGION || "us-east-1";
  },
  get eksCluster(): string {
    return process.env.EKS_CLUSTER || "otterworks-dev";
  },
  get platformNamespace(): string {
    return process.env.PLATFORM_NAMESPACE || "otterworks-platform";
  },
  get runnerImage(): string | undefined {
    return process.env.RUNNER_IMAGE;
  },
  get serviceAccount(): string {
    return process.env.DASHBOARD_SERVICE_ACCOUNT || "demo-ops-dashboard";
  },
  // Secret (K8s) that the runner Job references via env valueFrom — never
  // passed on argv. Its keys hold DB_PASSWORD / AWS creds etc.
  get runnerSecretName(): string {
    return process.env.RUNNER_SECRET_NAME || "demo-ops-dashboard";
  },
  get hostSuffix(): string {
    return process.env.HOST_SUFFIX || "demo.otterworks.app";
  },
  // Tenant ids allowed to be perpetual. A perpetual tenant never expires and is
  // never idle-suspended, so it bills continuously and no reaper pass will ever
  // clean it up: that is a standing cost decision, not something any dashboard
  // caller should be able to make for an arbitrary id. Everything else is TTL'd.
  get perpetualTenantIds(): Set<string> {
    // Unset defaults to `main`; explicitly empty means no id may be perpetual,
    // which fails closed -- a checkout asking for one is refused rather than
    // quietly given an environment that never expires.
    const raw = process.env.PERPETUAL_TENANT_IDS ?? "main";
    return new Set(
      raw
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
    );
  },
  // The perpetual tenant is the shared reference environment and gets a shorter
  // URL than the per-attendee ones (t-main.otterworks.app, not
  // t-main.demo.otterworks.app). Both are covered by the wildcard certificate.
  get perpetualHostSuffix(): string {
    return process.env.PERPETUAL_HOST_SUFFIX || "otterworks.app";
  },
  // GitHub Actions CD signs in with the workflow run's OIDC token instead of the
  // passcode (POST /api/auth/github-oidc). JSON map of "owner/repo" to the
  // branch patterns (IAM StringLike style, `*` only) whose runs may sign in,
  // plus the TENANT_PREFIX that repository's CD derives tenant ids with:
  //   {"owner/repo": {"branches": ["workshop-*", "demo-*"], "tenantPrefix": ""}}
  // Unset or invalid -> no repository is trusted and CD sign-in is refused.
  get cdOidcTrust(): Record<string, CdTrustEntry> {
    return parseCdTrust(process.env.CD_OIDC_TRUST);
  },
  // TENANT_PREFIXes in use by trusted repositories' CD, so a facilitator
  // checkout of a prefixed tenant can name its branch too.
  get tenantPrefixes(): string[] {
    return Object.values(parseCdTrust(process.env.CD_OIDC_TRUST)).map((t) => t.tenantPrefix);
  },
  // `aud` the dashboard requires on CD tokens; tenant.sh requests the same.
  get cdOidcAudience(): string {
    return process.env.CD_OIDC_AUDIENCE || "otterworks-demo-ops";
  },
  // Overridable only so a local stack can serve its own keys; the issuer the
  // tokens must carry is fixed (lib/github-oidc.ts).
  get cdOidcJwksUrl(): string {
    return process.env.CD_OIDC_JWKS_URL || "https://token.actions.githubusercontent.com/.well-known/jwks";
  },
  // A CD session covers one sync: short, and never renewed.
  get cdSessionTtlSeconds(): number {
    return 15 * 60;
  },
  // Longest TTL a CD session may give a tenant it creates (tenant.sh uses 72h).
  get cdMaxTtlSeconds(): number {
    return 72 * 3600;
  },
  // Services that are crash-looping BY DESIGN on the golden app (planted
  // workshop bugs, e.g. admin-service's Rails logger bug). A tenant whose only
  // unhealthy pods are these is still "active" — otherwise every tenant would
  // perpetually read "error". Override with a comma-separated EXPECTED_DEGRADED_SERVICES.
  get expectedDegradedServices(): Set<string> {
    const raw = process.env.EXPECTED_DEGRADED_SERVICES;
    const list = (raw ?? "admin-service")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    return new Set(list);
  },
  get sessionTtlSeconds(): number {
    const raw = process.env.SESSION_TTL_SECONDS;
    const n = raw ? Number(raw) : NaN;
    return Number.isFinite(n) && n > 0 ? n : 8 * 60 * 60; // ~8h
  },
} as const;

export interface CdTrustEntry {
  branches: string[];
  tenantPrefix: string;
}

function parseCdTrust(raw: string | undefined): Record<string, CdTrustEntry> {
  if (!raw) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return {};
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
  const out: Record<string, CdTrustEntry> = {};
  for (const [repo, value] of Object.entries(parsed as Record<string, unknown>)) {
    if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repo) || !value || typeof value !== "object") continue;
    const { branches, tenantPrefix } = value as { branches?: unknown; tenantPrefix?: unknown };
    if (!Array.isArray(branches)) continue;
    out[repo] = {
      branches: branches.filter((b): b is string => typeof b === "string" && b.length > 0),
      tenantPrefix: typeof tenantPrefix === "string" ? tenantPrefix : "",
    };
  }
  return out;
}

export const TENANT_LABEL = "demo/tenant";
export const TTL_LABEL = "demo/expires-at";
