import crypto from "node:crypto";
import { GITHUB_OIDC_ISSUER, setJwksFetcherForTests } from "@/lib/github-oidc";

// A local stand-in for GitHub's OIDC signing key, served through the JWKS hook.
const { privateKey, publicKey } = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
export const KID = "test-kid";
setJwksFetcherForTests(async () => ({ keys: [{ ...publicKey.export({ format: "jwk" }), kid: KID }] }));

export function githubToken(
  overrides: Record<string, unknown> = {},
  opts: { key?: crypto.KeyObject; kid?: string; alg?: string } = {},
): string {
  const now = Math.floor(Date.now() / 1000);
  const repository = (overrides.repository as string) ?? "COG-GTM/otterworks";
  const ref = (overrides.ref as string) ?? "refs/heads/workshop-mallory";
  const claims = {
    iss: GITHUB_OIDC_ISSUER,
    aud: "otterworks-demo-ops",
    sub: `repo:${repository}:ref:${ref}`,
    repository,
    ref,
    ref_type: "branch",
    event_name: "push",
    iat: now,
    nbf: now - 5,
    exp: now + 300,
    ...overrides,
  };
  const enc = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const head = enc({ alg: opts.alg ?? "RS256", kid: opts.kid ?? KID, typ: "JWT" });
  const body = enc(claims);
  const sig = crypto.sign("RSA-SHA256", Buffer.from(`${head}.${body}`), opts.key ?? privateKey);
  return `${head}.${body}.${sig.toString("base64url")}`;
}

export const TRUST = {
  "Cognition-Partner-Workshops/otterworks": { branches: ["main", "workshop-*", "demo-*"], tenantPrefix: "" },
  "COG-GTM/otterworks": { branches: ["workshop-*", "demo-*"], tenantPrefix: "" },
  "acme/otterworks-fork": { branches: ["workshop-*"], tenantPrefix: "acme" },
};

process.env.CD_OIDC_TRUST = JSON.stringify(TRUST);
process.env.SESSION_SECRET = "test-session-secret";
process.env.RUNNER_IMAGE = "registry.invalid/demo-runner:test";
