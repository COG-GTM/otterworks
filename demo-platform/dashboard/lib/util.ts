// Sanitize an attendee id to an RFC-1123 label fragment (a-z0-9-, <=40 chars).
export function sanitizeId(raw: string): string {
  const s = raw
    .toLowerCase()
    .replace(/[^a-z0-9-]/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40)
    .replace(/-+$/g, "");
  return s;
}

export function isValidId(id: string): boolean {
  return /^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$/.test(id);
}

// Participant branches as CD and tenant.sh name them. Branch names reach the
// runner's argv and the audit log, so anything outside this shape is refused.
const TENANT_BRANCH_RE = /^(?:workshop|demo)[-/]([A-Za-z0-9][A-Za-z0-9._/-]{0,99})$/;

// Tenant id a participant branch owns, derived exactly as `tenant.sh sync` and
// branch_tenant_id() in scripts/lib/tenant-common.sh derive it. Null for a
// branch that is not workshop-<x> / demo-<x>.
export function branchTenantId(branch: string, tenantPrefix = ""): string | null {
  const m = TENANT_BRANCH_RE.exec(branch);
  if (!m?.[1] || branch.includes("..")) return null;
  return sanitizeId(tenantPrefix ? `${tenantPrefix}-${m[1]}` : m[1]);
}

// Whether `branch` may be deployed into tenant `id`: the tenant's own
// workshop-/demo- branch (under any configured TENANT_PREFIX), or `main` for a
// perpetual tenant. Stops a caller from pointing one tenant at another
// attendee's branch, or at an arbitrary ref.
export function branchAllowedForTenant(
  branch: string,
  id: string,
  opts: { perpetualIds: Set<string>; tenantPrefixes: Iterable<string> },
): boolean {
  if (branch === "main") return opts.perpetualIds.has(id);
  for (const prefix of new Set(["", ...opts.tenantPrefixes])) {
    if (branchTenantId(branch, prefix) === id) return true;
  }
  return false;
}

// Docker tag grammar; image tags end up as Helm --set values in the runner.
export function isValidImageTag(tag: string): boolean {
  return /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$/.test(tag);
}

// A perpetual tenant still carries a real expires_at, ten years out. The
// reaper skips it on `persistent`, so this is only a second line of defence:
// if that check ever regresses, the tenant survives rather than being torn
// down on the next pass.
export const NEVER_TTL_SECONDS = 10 * 365 * 86400;

export function isNeverTtl(ttl: string): boolean {
  return ttl.trim().toLowerCase() === "never";
}

// Parse a compact TTL (e.g. "8h", "30m", "2d") into seconds. Defaults unit to
// hours when omitted. "never" means perpetual. Returns null on invalid input.
export function ttlToSeconds(ttl: string): number | null {
  if (isNeverTtl(ttl)) return NEVER_TTL_SECONDS;
  const m = /^(\d+)\s*([hmdHMD]?)$/.exec(ttl.trim());
  if (!m) return null;
  const num = Number(m[1]);
  if (!Number.isFinite(num) || num <= 0) return null;
  const unit = (m[2] || "h").toLowerCase();
  switch (unit) {
    case "m":
      return num * 60;
    case "h":
      return num * 3600;
    case "d":
      return num * 86400;
    default:
      return null;
  }
}

// Render seconds back into the compact TTL the runner and deploy scripts take.
// Minutes, because they are the finest unit those parsers accept; rounded up,
// so a redeploy never shortens the lifetime the tenant already had.
export function secondsToTtl(seconds: number): string {
  const minutes = Math.max(1, Math.ceil(seconds / 60));
  return `${minutes}m`;
}

// Short random suffix for auto-generated tenant ids.
export function randomIdSuffix(): string {
  return Math.random().toString(36).slice(2, 6);
}
