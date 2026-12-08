import { test } from "node:test";
import assert from "node:assert/strict";
import { csrfRejection } from "@/lib/csrf";

const DASHBOARD = "https://ops.otterworks.app";

function check(method: string, headers: Record<string, string>, configured = DASHBOARD) {
  if (configured) process.env.DASHBOARD_ORIGIN = configured;
  else delete process.env.DASHBOARD_ORIGIN;
  return csrfRejection({ method, headers: new Headers(headers) });
}

const ok = { origin: DASHBOARD, "sec-fetch-site": "same-origin", "content-type": "application/json" };

test("safe methods pass without any headers", () => {
  for (const m of ["GET", "HEAD", "OPTIONS", "get"]) assert.equal(check(m, {}), null);
});

test("same-origin JSON mutations pass, with or without a body or charset", () => {
  for (const m of ["POST", "PUT", "DELETE", "PATCH"]) assert.equal(check(m, ok), null);
  assert.equal(check("POST", { ...ok, "content-type": "application/json; charset=utf-8" }), null);
  const { "sec-fetch-site": _omit, ...noFetchMeta } = ok;
  assert.equal(check("POST", noFetchMeta), null);
});

test("any Sec-Fetch-Site other than same-origin is refused", () => {
  for (const site of ["same-site", "cross-site", "none"]) {
    assert.equal(check("POST", { ...ok, "sec-fetch-site": site })?.status, 403);
  }
});

test("a missing, null or foreign Origin is refused", () => {
  const { origin: _omit, ...noOrigin } = ok;
  assert.equal(check("POST", noOrigin)?.status, 403);
  for (const origin of [
    "null",
    "https://t-main.otterworks.app",
    "https://t-x.demo.otterworks.app",
    "https://api-t-x.demo.otterworks.app",
    "http://ops.otterworks.app",
    "https://ops.otterworks.app:8443",
    "https://ops.otterworks.app.evil.example",
  ]) {
    assert.equal(check("POST", { ...ok, origin })?.status, 403, origin);
  }
});

test("non-JSON bodies are refused (no-cors simple requests)", () => {
  for (const ct of ["text/plain;charset=UTF-8", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x"]) {
    assert.equal(check("POST", { ...ok, "content-type": ct })?.status, 403, ct);
  }
  const { "content-type": _omit, ...noType } = ok;
  assert.equal(check("POST", noType)?.status, 403);
});

test("DASHBOARD_ORIGIN accepts a comma-separated list, case- and slash-insensitive", () => {
  const list = "https://OPS.otterworks.app/, http://localhost:3000";
  assert.equal(check("POST", ok, list), null);
  assert.equal(check("POST", { ...ok, origin: "http://localhost:3000" }, list), null);
  assert.equal(check("POST", { ...ok, origin: "https://t-main.otterworks.app" }, list)?.status, 403);
});

test("an explicit default port matches the configured origin", () => {
  assert.equal(check("POST", { ...ok, origin: "https://ops.otterworks.app:443" }), null);
  assert.equal(check("POST", { ...ok, origin: "https://OPS.otterworks.app" }), null);
});

test("unconfigured: Origin must match the request's own Host", () => {
  const local = { ...ok, origin: "http://localhost:3000", host: "localhost:3000" };
  assert.equal(check("POST", local, ""), null);
  assert.equal(check("POST", { ...local, host: "localhost:4000" }, "")?.status, 403);
  assert.equal(
    check("POST", { ...ok, origin: "https://t-x.demo.otterworks.app", host: "ops.otterworks.app" }, "")?.status,
    403,
  );
  assert.equal(
    check("POST", { ...ok, host: "internal:3000", "x-forwarded-host": "ops.otterworks.app" }, ""),
    null,
  );
  assert.equal(check("POST", { ...ok, origin: "null", host: "ops.otterworks.app" }, "")?.status, 403);
});
