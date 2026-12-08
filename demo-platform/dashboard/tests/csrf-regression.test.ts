// Regression for the same-site CSRF on mutation routes: a page on any tenant
// host (same site as the dashboard) sends a `no-cors` POST that carries the
// facilitator's session cookie. Uses only the pre-existing request path
// (middleware + withSession), so it runs against the unfixed code too.
import { test } from "node:test";
import assert from "node:assert/strict";
import { NextRequest, NextResponse } from "next/server";
import { signSession, SESSION_COOKIE } from "@/lib/session";
import { withSession } from "@/lib/api";
import { middleware } from "@/middleware";

// Both are read per request, so setting them after the imports is enough.
process.env.SESSION_SECRET = "test-only-session-secret";
delete process.env.DASHBOARD_ORIGIN;

const DASHBOARD = "https://ops.otterworks.app";
const TENANT = "https://t-attacker.demo.otterworks.app";
const cookie = `${SESSION_COOKIE}=${signSession("facilitator", process.env.SESSION_SECRET).token}`;

function forged(path: string, body?: string): NextRequest {
  return new NextRequest(`${DASHBOARD}${path}`, {
    method: "POST",
    headers: {
      host: "ops.otterworks.app",
      cookie,
      origin: TENANT,
      "sec-fetch-site": "same-site",
      "sec-fetch-mode": "no-cors",
      ...(body === undefined ? {} : { "content-type": "text/plain;charset=UTF-8" }),
    },
    body,
  });
}

function sameOrigin(path: string, body?: string): NextRequest {
  return new NextRequest(`${DASHBOARD}${path}`, {
    method: "POST",
    headers: {
      host: "ops.otterworks.app",
      cookie,
      origin: DASHBOARD,
      "sec-fetch-site": "same-origin",
      "content-type": "application/json",
    },
    body,
  });
}

function routeHandler() {
  const calls: string[] = [];
  const POST = withSession(async (_req, { params }) => {
    calls.push(params?.id ?? "");
    return NextResponse.json({ ok: true });
  });
  return { POST, calls };
}

const ctx = (id: string) => ({ params: Promise.resolve({ id }) });

test("withSession refuses a forged same-site checkin (no body)", async () => {
  const { POST, calls } = routeHandler();
  const res = await POST(forged("/api/tenants/victim/checkin"), ctx("victim"));
  assert.equal(res.status, 403);
  assert.deepEqual(calls, []);
});

test("withSession refuses a forged text/plain persist {persistent:false} on main", async () => {
  const { POST, calls } = routeHandler();
  const res = await POST(forged("/api/tenants/main/persist", '{"persistent":false}'), ctx("main"));
  assert.equal(res.status, 403);
  assert.deepEqual(calls, []);
});

test("withSession still serves the dashboard's own requests", async () => {
  const { POST, calls } = routeHandler();
  const res = await POST(sameOrigin("/api/tenants/victim/checkin"), ctx("victim"));
  assert.equal(res.status, 200);
  assert.deepEqual(calls, ["victim"]);
});

test("middleware refuses a forged same-site mutation before any route runs", async () => {
  const res = await middleware(forged("/api/tenants/victim/checkin"));
  assert.equal(res.status, 403);
});

test("middleware lets the dashboard's own mutation through", async () => {
  const res = await middleware(sameOrigin("/api/tenants/victim/checkin"));
  assert.equal(res.headers.get("x-middleware-next"), "1");
});
