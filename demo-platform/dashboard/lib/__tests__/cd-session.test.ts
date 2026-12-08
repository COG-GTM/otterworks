import "./helpers";
import { test } from "node:test";
import assert from "node:assert/strict";
import { NextRequest, NextResponse } from "next/server";
import { withSession } from "@/lib/api";
import { cdCheckoutError, cdRedeployError } from "@/lib/cd";
import { SESSION_COOKIE, signSession, type CdSession } from "@/lib/session";
import { middleware } from "@/middleware";
import type { Tenant } from "@/lib/types";

const secret = "test-session-secret";
const cdToken = signSession("ci:COG-GTM/otterworks", secret, {
  tenant: "mallory",
  branch: "workshop-mallory",
  ttlSeconds: 900,
}).token;
const facilitatorToken = signSession("facilitator", secret).token;

function request(method: string, path: string, token: string): NextRequest {
  return new NextRequest(`https://ops.example${path}`, {
    method,
    headers: { cookie: `${SESSION_COOKIE}=${token}` },
  });
}

test("middleware confines a CD session to its own tenant's sync endpoints", async () => {
  const allowed: [string, string][] = [
    ["GET", "/api/tenants/mallory"],
    ["POST", "/api/tenants/checkout"],
    ["POST", "/api/tenants/mallory/redeploy"],
  ];
  for (const [method, path] of allowed) {
    const res = await middleware(request(method, path, cdToken));
    assert.equal(res.headers.get("x-middleware-next"), "1", `${method} ${path}`);
  }
  const refused: [string, string][] = [
    ["GET", "/api/tenants"],
    ["GET", "/api/tenants/alice"],
    ["POST", "/api/tenants/alice/redeploy"],
    ["POST", "/api/tenants/mallory/checkin"],
    ["POST", "/api/tenants/mallory/inject"],
    ["POST", "/api/tenants/main/persist"],
    ["GET", "/api/reaper"],
    ["GET", "/"],
  ];
  for (const [method, path] of refused) {
    const res = await middleware(request(method, path, cdToken));
    assert.equal(res.status, 403, `${method} ${path}`);
  }
  const fac = await middleware(request("POST", "/api/tenants/alice/checkin", facilitatorToken));
  assert.equal(fac.headers.get("x-middleware-next"), "1");
});

test("routes refuse CD sessions unless they opt in", async () => {
  const handler = async () => NextResponse.json({ ok: true });
  const ctx = { params: Promise.resolve({ id: "mallory" }) };
  const closed = withSession(handler);
  const open = withSession(handler, { allowCd: true });
  assert.equal((await closed(request("POST", "/api/tenants/mallory/checkin", cdToken), ctx)).status, 403);
  assert.equal((await open(request("GET", "/api/tenants/mallory", cdToken), ctx)).status, 200);
  assert.equal((await closed(request("POST", "/x", facilitatorToken), ctx)).status, 200);
});

const session: CdSession = {
  sub: "ci:COG-GTM/otterworks",
  iat: 0,
  exp: 0,
  scope: "cd",
  tenant: "mallory",
  branch: "workshop-mallory",
};

test("CD checkout is limited to the session's tenant, branch and a bounded TTL", () => {
  const ok = { id: "mallory", branch: "workshop-mallory", persistent: false, ttlSeconds: 72 * 3600 };
  assert.equal(cdCheckoutError(session, ok), null);
  assert.match(cdCheckoutError(session, { ...ok, id: "alice" }) ?? "", /only deploy tenant/);
  assert.match(cdCheckoutError(session, { ...ok, branch: "demo-mallory" }) ?? "", /only deploy branch/);
  assert.match(cdCheckoutError(session, { ...ok, persistent: true }) ?? "", /perpetual/);
  assert.match(cdCheckoutError(session, { ...ok, ttlSeconds: 30 * 86400 }) ?? "", /TTL/);
  assert.match(cdCheckoutError(session, { ...ok, imageTag: "x,foo=bar" }) ?? "", /image_tag/);
});

test("CD redeploy is limited to the session's own tenant and branch", () => {
  const tenant = { id: "mallory", branch: "workshop-mallory", owner: "ci:COG-GTM/otterworks" } as Tenant;
  assert.equal(cdRedeployError(session, tenant, "tenant-mallory"), null);
  assert.equal(cdRedeployError(session, { ...tenant, owner: "facilitator" }), null);
  assert.match(cdRedeployError(session, { ...tenant, id: "alice" }) ?? "", /only deploy tenant/);
  assert.match(cdRedeployError(session, { ...tenant, branch: "demo-mallory" }) ?? "", /deployed from/);
  assert.match(
    cdRedeployError(session, { ...tenant, owner: "ci:Cognition-Partner-Workshops/otterworks" }) ?? "",
    /belongs to/,
  );
  assert.match(cdRedeployError(session, tenant, "a b") ?? "", /image_tag/);
});
