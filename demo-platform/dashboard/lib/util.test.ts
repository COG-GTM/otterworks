import { test } from "node:test";
import assert from "node:assert/strict";
import { IMAGE_TAG_RE } from "./util";

test("IMAGE_TAG_RE rejects values that would add helm --set keys or manifest lines", () => {
  for (const tag of [
    "main,image.repository=example.invalid/x",
    "main,image.pullPolicy=Always",
    "main\nprivileged: true",
    "main\n",
    " main",
    "-main",
    ".main",
    "main:latest",
    "main/x",
    "a".repeat(129),
    "",
  ]) {
    assert.equal(IMAGE_TAG_RE.test(tag), false, JSON.stringify(tag));
  }
});

test("IMAGE_TAG_RE accepts Docker tags", () => {
  for (const tag of ["main", "tenant-derek", "v1.2.3", "sha-0123abc", "_x", "a".repeat(128)]) {
    assert.equal(IMAGE_TAG_RE.test(tag), true, tag);
  }
});
