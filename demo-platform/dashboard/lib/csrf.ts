import { NextResponse } from "next/server";
import { env } from "@/lib/env";

// Edge-safe (middleware imports it): no node:* modules.
//
// The session cookie's SameSite=Strict is no CSRF defence here: SameSite keys
// on the registrable domain, and every tenant host (t-<id>.demo.otterworks.app,
// t-main.otterworks.app) is same-site with ops.otterworks.app. Code a workshop
// participant ships to a tenant can therefore send the facilitator's cookie on a
// `no-cors` POST. So every state-changing request must also prove it came from
// the dashboard's own origin.

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

function originAllowed(origin: string, headers: Headers): boolean {
  // Parsing drops a default port (`https://ops.otterworks.app:443`) and
  // lowercases; `null` and malformed origins never parse.
  let url: URL;
  try {
    url = new URL(origin);
  } catch {
    return false;
  }
  const allowed = env.dashboardOrigins;
  if (allowed.size > 0) return allowed.has(url.origin);
  // DASHBOARD_ORIGIN unset (local dev): the Origin must name the host the
  // request was sent to.
  const host = url.host;
  const forwarded = headers.get("x-forwarded-host")?.split(",")[0]?.trim();
  return host !== "" && host === (forwarded || headers.get("host") || "").toLowerCase();
}

/**
 * A 403 for a state-changing request that cannot prove it came from the
 * dashboard itself, or null if it may proceed. Every method but
 * GET/HEAD/OPTIONS must:
 *  - send `Sec-Fetch-Site: same-origin` if it sends the header at all
 *    (`same-site` is exactly the tenant-host attack);
 *  - send an `Origin` equal to the dashboard's own origin (browsers always send
 *    one on POST/PUT/DELETE; scripted clients must set it);
 *  - declare its body `application/json`, even when empty, which a page on
 *    another origin cannot do without a CORS preflight the dashboard never
 *    answers.
 */
export function csrfRejection(req: { method: string; headers: Headers }): NextResponse | null {
  if (SAFE_METHODS.has(req.method.toUpperCase())) return null;
  const { headers } = req;

  let reason: string | null = null;
  const fetchSite = headers.get("sec-fetch-site");
  const origin = headers.get("origin");
  const mediaType = (headers.get("content-type") || "").split(";")[0]?.trim().toLowerCase();
  if (fetchSite !== null && fetchSite !== "same-origin") {
    reason = `cross-origin request refused (sec-fetch-site: ${fetchSite})`;
  } else if (origin === null) {
    reason = "cross-origin request refused (missing origin)";
  } else if (!originAllowed(origin, headers)) {
    reason = "cross-origin request refused (origin not allowed)";
  } else if (mediaType !== "application/json") {
    reason = "content-type must be application/json";
  }
  return reason ? NextResponse.json({ error: reason }, { status: 403 }) : null;
}
