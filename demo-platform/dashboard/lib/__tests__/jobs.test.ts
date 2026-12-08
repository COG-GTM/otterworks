import "./helpers";
import { test } from "node:test";
import assert from "node:assert/strict";
import { buildRunnerJob, RUNNER_SECRET_ENV_KEYS } from "@/lib/jobs";

function envOf(job: ReturnType<typeof buildRunnerJob>) {
  return job.spec?.template.spec?.containers[0]?.env ?? [];
}

test("runner Jobs get no repository token or clone URL", () => {
  process.env.REPO_HTTPS_URL = "https://github.com/COG-GTM/otterworks.git";
  const env = envOf(buildRunnerJob({ action: "deploy", tenantId: "mallory", branch: "workshop-mallory" }, 1));
  const names = env.map((e) => e.name);
  assert.ok(!names.includes("GITHUB_TOKEN"), "GITHUB_TOKEN must not reach the runner");
  assert.ok(!names.includes("REPO_HTTPS_URL"), "the runner must not be told where to fetch branches from");
  assert.deepEqual([...RUNNER_SECRET_ENV_KEYS], ["DB_PASSWORD", "JWT_SECRET", "SECRET_KEY_BASE"]);
  assert.equal(env.find((e) => e.name === "TENANT_BRANCH")?.value, "workshop-mallory");
  delete process.env.REPO_HTTPS_URL;
});

test("runner Jobs refuse a branch that is not the tenant's own", () => {
  for (const branch of ["workshop-alice", "feature/evil", "main", "--upload-pack=touch /tmp/x"]) {
    assert.throws(
      () => buildRunnerJob({ action: "deploy", tenantId: "mallory", branch }, 1),
      /may not be deployed/,
      branch,
    );
  }
  assert.doesNotThrow(() => buildRunnerJob({ action: "deploy", tenantId: "main", branch: "main" }, 1));
});
