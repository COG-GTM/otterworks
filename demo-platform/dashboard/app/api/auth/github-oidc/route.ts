import { NextRequest, NextResponse } from "next/server";
import { env } from "@/lib/env";
import { signSession, sessionCookie } from "@/lib/session";
import { OidcError, verifyGithubOidcToken } from "@/lib/github-oidc";
import { appendAudit } from "@/lib/control";
import { clientIp } from "@/lib/ratelimit";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const AUTH_AUDIT_ID = "_auth";

/**
 * CD sign-in: exchange a GitHub Actions OIDC token for a short session that can
 * only deploy the tenant the token's branch owns (see lib/cd.ts). Replaces the
 * shared passcode for CI, which no attendee-editable workflow should hold.
 */
export async function POST(req: NextRequest): Promise<NextResponse> {
  const secret = env.sessionSecret;
  if (!secret) return NextResponse.json({ error: "server not configured" }, { status: 500 });

  let token = "";
  try {
    const body = (await req.json()) as { token?: unknown };
    token = typeof body.token === "string" ? body.token : "";
  } catch {
    token = "";
  }

  const ip = clientIp(req.headers);
  let identity;
  try {
    if (!token) throw new OidcError("missing token");
    identity = await verifyGithubOidcToken(token);
  } catch (err) {
    const reason = err instanceof OidcError ? err.message : "verification failed";
    await appendAudit({ tenantId: AUTH_AUDIT_ID, action: "login_fail", actor: `ip:${ip}`, detail: `oidc: ${reason}` }).catch(
      () => undefined,
    );
    return NextResponse.json({ error: "token rejected" }, { status: 401 });
  }

  const sub = `ci:${identity.repository}`;
  const ttlSeconds = env.cdSessionTtlSeconds;
  const { token: session } = signSession(sub, secret, {
    tenant: identity.tenant,
    branch: identity.branch,
    ttlSeconds,
  });
  await appendAudit({
    tenantId: AUTH_AUDIT_ID,
    action: "login_ok",
    actor: sub,
    detail: `oidc tenant=${identity.tenant} branch=${identity.branch}`,
  }).catch(() => undefined);

  const res = NextResponse.json({ ok: true, tenant: identity.tenant, branch: identity.branch });
  res.cookies.set(sessionCookie(session, ttlSeconds));
  return res;
}
