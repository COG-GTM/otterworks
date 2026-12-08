import { env } from "@/lib/env";
import { isValidImageTag } from "@/lib/util";
import type { CdSession } from "@/lib/session";
import type { Tenant } from "@/lib/types";

// What a CD session (a GitHub Actions run, signed in with its OIDC token) may
// do. It is the code on an attendee-writable branch, so it gets exactly what
// `tenant.sh sync` needs for that branch's own tenant and nothing else: no
// other tenant, no other branch, no perpetual or long-lived environment, and
// no say over who owns it. Each function returns a refusal message or null.

export function cdCheckoutError(
  session: CdSession,
  req: { id: string; branch: string; persistent: boolean; ttlSeconds: number; imageTag?: string },
): string | null {
  if (req.id !== session.tenant) return `CD for ${session.branch} may only deploy tenant '${session.tenant}'`;
  if (req.branch !== session.branch) return `CD for ${session.branch} may only deploy branch '${session.branch}'`;
  if (req.persistent) return "CD may not create a perpetual tenant";
  if (req.ttlSeconds > env.cdMaxTtlSeconds) return `CD may not set a TTL above ${env.cdMaxTtlSeconds / 3600}h`;
  if (req.imageTag !== undefined && !isValidImageTag(req.imageTag)) return "invalid image_tag";
  return null;
}

export function cdRedeployError(session: CdSession, tenant: Tenant, imageTag?: string): string | null {
  if (tenant.id !== session.tenant) return `CD for ${session.branch} may only deploy tenant '${session.tenant}'`;
  if (tenant.branch !== session.branch) {
    return `tenant '${tenant.id}' is deployed from '${tenant.branch ?? "(none)"}', not '${session.branch}'`;
  }
  // Two repositories can have identically named branches (a fork and
  // upstream); a tenant CD created belongs to the repository that created it.
  if (tenant.owner?.startsWith("ci:") && tenant.owner !== session.sub) {
    return `tenant '${tenant.id}' belongs to ${tenant.owner}`;
  }
  if (imageTag !== undefined && !isValidImageTag(imageTag)) return "invalid image_tag";
  return null;
}
