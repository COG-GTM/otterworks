import crypto from "node:crypto";
import { env, type CdTrustEntry } from "@/lib/env";
import { branchTenantId } from "@/lib/util";

// GitHub Actions OIDC tokens: RS256 JWTs signed by GitHub, carrying the
// repository and ref the workflow run is for. CD exchanges one for a session
// limited to that ref's tenant, so the CD role needs no dashboard passcode --
// a workflow on any workshop-*/demo-* branch is attendee-editable, and the
// passcode would let it control every tenant.
export const GITHUB_OIDC_ISSUER = "https://token.actions.githubusercontent.com";

const CLOCK_SKEW_SECONDS = 60;
const JWKS_CACHE_MS = 10 * 60 * 1000;
const JWKS_MIN_REFRESH_MS = 60 * 1000;

export interface CdIdentity {
  repository: string;
  branch: string;
  tenant: string;
}

export class OidcError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "OidcError";
  }
}

interface Jwk extends crypto.JsonWebKey {
  kid?: string;
}

type JwksFetcher = (url: string) => Promise<{ keys?: Jwk[] }>;

let fetchJwks: JwksFetcher = async (url) => {
  const res = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(5000) });
  if (!res.ok) throw new OidcError(`JWKS fetch failed: HTTP ${res.status}`);
  return (await res.json()) as { keys?: Jwk[] };
};
let jwksCache: { url: string; keys: Jwk[]; fetchedAt: number } | null = null;

/** Test hook: replace the JWKS fetcher and drop the cache. */
export function setJwksFetcherForTests(fetcher: JwksFetcher): void {
  fetchJwks = fetcher;
  jwksCache = null;
}

async function signingKey(kid: string): Promise<crypto.KeyObject> {
  const url = env.cdOidcJwksUrl;
  const now = Date.now();
  const stale = !jwksCache || jwksCache.url !== url || now - jwksCache.fetchedAt > JWKS_CACHE_MS;
  // An unknown kid may be a key GitHub just rotated in; refetch, but not more
  // than once a minute so junk tokens cannot turn us into a JWKS hammer.
  const unknown = jwksCache && !jwksCache.keys.some((k) => k.kid === kid);
  if (stale || (unknown && now - (jwksCache?.fetchedAt ?? 0) > JWKS_MIN_REFRESH_MS)) {
    const body = await fetchJwks(url);
    jwksCache = { url, keys: Array.isArray(body.keys) ? body.keys : [], fetchedAt: now };
  }
  const jwk = jwksCache?.keys.find((k) => k.kid === kid);
  if (!jwk || jwk.kty !== "RSA") throw new OidcError("unknown signing key");
  return crypto.createPublicKey({ key: jwk, format: "jwk" });
}

function decodeSegment(seg: string): Record<string, unknown> {
  const parsed: unknown = JSON.parse(Buffer.from(seg, "base64url").toString("utf8"));
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("not an object");
  return parsed as Record<string, unknown>;
}

// IAM StringLike semantics for the trust patterns (`*` matches anything).
// Matched without building a RegExp from config, so no pattern can backtrack.
function globMatch(pattern: string, value: string): boolean {
  const parts = pattern.split("*");
  const first = parts[0] ?? "";
  const last = parts[parts.length - 1] ?? "";
  if (parts.length === 1) return value === pattern;
  if (value.length < first.length + last.length) return false;
  if (!value.startsWith(first) || !value.endsWith(last)) return false;
  let pos = first.length;
  const end = value.length - last.length;
  for (const part of parts.slice(1, -1)) {
    const at = value.indexOf(part, pos);
    if (at < 0 || at + part.length > end) return false;
    pos = at + part.length;
  }
  return true;
}

/**
 * Verify a GitHub Actions OIDC token and map it to the one tenant its branch
 * owns. Throws OidcError on anything short of a fully trusted token.
 */
export async function verifyGithubOidcToken(
  token: string,
  opts: { trust?: Record<string, CdTrustEntry>; audience?: string; perpetualIds?: Set<string> } = {},
): Promise<CdIdentity> {
  const trust = opts.trust ?? env.cdOidcTrust;
  const audience = opts.audience ?? env.cdOidcAudience;
  const perpetualIds = opts.perpetualIds ?? env.perpetualTenantIds;

  const parts = token.split(".");
  if (parts.length !== 3 || parts.some((p) => !p)) throw new OidcError("malformed token");
  const [h, p, s] = parts as [string, string, string];

  let header: Record<string, unknown>;
  let claims: Record<string, unknown>;
  try {
    header = decodeSegment(h);
    claims = decodeSegment(p);
  } catch {
    throw new OidcError("malformed token");
  }
  if (header.alg !== "RS256" || typeof header.kid !== "string") throw new OidcError("unsupported token");

  const key = await signingKey(header.kid);
  const ok = crypto.verify("RSA-SHA256", Buffer.from(`${h}.${p}`), key, Buffer.from(s, "base64url"));
  if (!ok) throw new OidcError("bad signature");

  const now = Math.floor(Date.now() / 1000);
  if (claims.iss !== GITHUB_OIDC_ISSUER) throw new OidcError("wrong issuer");
  const aud = claims.aud;
  if (!(aud === audience || (Array.isArray(aud) && aud.includes(audience)))) {
    throw new OidcError("wrong audience");
  }
  if (typeof claims.exp !== "number" || claims.exp + CLOCK_SKEW_SECONDS < now) throw new OidcError("expired");
  if (typeof claims.nbf === "number" && claims.nbf - CLOCK_SKEW_SECONDS > now) throw new OidcError("not yet valid");

  const repository = claims.repository;
  const ref = claims.ref;
  if (typeof repository !== "string" || typeof ref !== "string") throw new OidcError("missing claims");
  const entry = Object.prototype.hasOwnProperty.call(trust, repository) ? trust[repository] : undefined;
  if (!entry) throw new OidcError(`repository ${repository} is not trusted`);
  if (claims.ref_type !== "branch" || !ref.startsWith("refs/heads/")) throw new OidcError("not a branch ref");
  if (claims.sub !== `repo:${repository}:ref:${ref}`) throw new OidcError("subject does not match ref");

  const branch = ref.slice("refs/heads/".length);
  if (!entry.branches.some((pattern) => globMatch(pattern, branch))) {
    throw new OidcError(`branch ${branch} is not trusted for ${repository}`);
  }

  // `main` deploys only the perpetual tenant of the same name; every other
  // branch deploys only the tenant its name derives to.
  const tenant =
    branch === "main" ? (perpetualIds.has("main") ? "main" : null) : branchTenantId(branch, entry.tenantPrefix);
  if (!tenant) throw new OidcError(`branch ${branch} does not map to a tenant`);

  return { repository, branch, tenant };
}
