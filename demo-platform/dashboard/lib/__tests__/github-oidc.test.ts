import { githubToken, TRUST } from "./helpers";
import { test } from "node:test";
import assert from "node:assert/strict";
import crypto from "node:crypto";
import { verifyGithubOidcToken } from "@/lib/github-oidc";

const opts = { trust: TRUST, audience: "otterworks-demo-ops", perpetualIds: new Set(["main"]) };

test("a workshop branch's token maps to that branch's tenant only", async () => {
  assert.deepEqual(await verifyGithubOidcToken(githubToken(), opts), {
    repository: "COG-GTM/otterworks",
    branch: "workshop-mallory",
    tenant: "mallory",
  });
  const prefixed = await verifyGithubOidcToken(
    githubToken({ repository: "acme/otterworks-fork", ref: "refs/heads/workshop-derek" }),
    opts,
  );
  assert.equal(prefixed.tenant, "acme-derek");
  const main = await verifyGithubOidcToken(
    githubToken({ repository: "Cognition-Partner-Workshops/otterworks", ref: "refs/heads/main" }),
    opts,
  );
  assert.equal(main.tenant, "main");
});

async function rejects(token: string, why: RegExp) {
  await assert.rejects(verifyGithubOidcToken(token, opts), why);
}

test("rejects tokens that are not trusted GitHub tokens for a trusted branch", async () => {
  const other = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 }).privateKey;
  await rejects(githubToken({}, { key: other }), /bad signature/);
  await rejects(githubToken({}, { kid: "nope" }), /unknown signing key/);
  await rejects(githubToken({}, { alg: "HS256" }), /unsupported/);
  await rejects(githubToken({ iss: "https://evil.example" }), /issuer/);
  await rejects(githubToken({ aud: "sts.amazonaws.com" }), /audience/);
  await rejects(githubToken({ exp: Math.floor(Date.now() / 1000) - 3600 }), /expired/);
  await rejects(githubToken({ repository: "mallory/otterworks" }), /not trusted/);
  await rejects(githubToken({ ref: "refs/heads/main" }), /not trusted/); // fork may not deploy main
  await rejects(githubToken({ ref: "refs/heads/feature-x" }), /not trusted/);
  await rejects(githubToken({ ref: "refs/tags/workshop-mallory", ref_type: "tag" }), /branch ref/);
  await rejects(githubToken({ sub: "repo:COG-GTM/otterworks:ref:refs/heads/workshop-alice" }), /subject/);
  await rejects(githubToken({ ref: "refs/heads/workshop-a..b" }), /does not map/);
  await rejects("not.a-jwt", /malformed/);
});
