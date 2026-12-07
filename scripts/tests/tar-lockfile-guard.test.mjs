// Guard for CVE-2026-140238 (GHSA-mpg7-vg3p-wc3m): node-tar < 8.0.0 lets a
// crafted PAX header forge entry paths on extract. Fails if any of these
// lockfiles resolves a vulnerable tar again.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const FIXED_MAJOR = 8;
const LOCKFILES = [
  "demo-platform/dashboard/package-lock.json",
  "frontend/admin-dashboard/package-lock.json",
  "frontend/client-app/package-lock.json",
  "frontend/client-app/desktop/package-lock.json",
];

for (const lockfile of LOCKFILES) {
  test(`${lockfile} resolves tar >= ${FIXED_MAJOR}.0.0`, () => {
    const { packages } = JSON.parse(readFileSync(path.join(repoRoot, lockfile), "utf8"));
    const tars = Object.entries(packages).filter(([key]) => /(^|\/)node_modules\/tar$/.test(key));
    assert.ok(tars.length > 0, "expected tar in the dependency tree");
    for (const [key, { version }] of tars) {
      assert.ok(Number(version.split(".")[0]) >= FIXED_MAJOR, `${key} is ${version}`);
    }
  });
}
