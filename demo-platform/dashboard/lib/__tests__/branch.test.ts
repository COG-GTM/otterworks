import { test } from "node:test";
import assert from "node:assert/strict";
import { branchAllowedForTenant, branchTenantId, isValidImageTag } from "@/lib/util";

const opts = { perpetualIds: new Set(["main"]), tenantPrefixes: ["", "acme"] };

test("branchTenantId derives ids like tenant.sh sync", () => {
  assert.equal(branchTenantId("workshop-derek"), "derek");
  assert.equal(branchTenantId("demo-Derek_2"), "derek-2");
  assert.equal(branchTenantId("workshop/derek"), "derek");
  assert.equal(branchTenantId("demo-team/preview"), "team-preview");
  assert.equal(branchTenantId("workshop-derek", "acme"), "acme-derek");
  for (const bad of ["main", "feature/x", "workshop-", "workshop-a b", "workshop-..", "--upload-pack=x", "workshop-$(id)"]) {
    assert.equal(branchTenantId(bad), null, bad);
  }
});

test("a tenant may only be deployed from its own branch", () => {
  assert.ok(branchAllowedForTenant("workshop-mallory", "mallory", opts));
  assert.ok(branchAllowedForTenant("demo-mallory", "mallory", opts));
  assert.ok(branchAllowedForTenant("workshop-derek", "acme-derek", opts));
  assert.ok(branchAllowedForTenant("main", "main", opts));

  assert.ok(!branchAllowedForTenant("workshop-alice", "mallory", opts), "another attendee's branch");
  assert.ok(!branchAllowedForTenant("main", "mallory", opts), "main for a non-perpetual tenant");
  assert.ok(!branchAllowedForTenant("feature/evil", "mallory", opts), "arbitrary ref");
  assert.ok(!branchAllowedForTenant("refs/heads/workshop-mallory", "mallory", opts));
  assert.ok(!branchAllowedForTenant("workshop-derek", "other-derek", opts), "unconfigured prefix");
});

test("image tags follow the docker tag grammar", () => {
  assert.ok(isValidImageTag("tenant-mallory"));
  assert.ok(isValidImageTag("sha-0123abc.1"));
  assert.ok(!isValidImageTag("x,image.repository=evil"));
  assert.ok(!isValidImageTag("-leading"));
  assert.ok(!isValidImageTag(""));
});
