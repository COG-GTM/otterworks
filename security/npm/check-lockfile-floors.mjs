#!/usr/bin/env node
// Fails when any listed package-lock.json resolves a package below the fixed
// release of its major line in lockfile-floors.json.
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');
const config = JSON.parse(readFileSync(join(here, 'lockfile-floors.json'), 'utf8'));

// [major, minor, patch, release]: release is 0 for a prerelease, so 8.23.0-rc.1 sorts below 8.23.0.
const parse = (v) => {
  const core = v.split('+')[0];
  const dash = core.indexOf('-');
  const nums = (dash < 0 ? core : core.slice(0, dash)).split('.').map(Number);
  return [...nums, dash < 0 ? 1 : 0];
};
const below = (a, b) => {
  for (let i = 0; i < 4; i++) if (a[i] !== b[i]) return a[i] < b[i];
  return false;
};

let failures = 0;
// Optional args narrow the check to the lockfiles a workflow ships (defaults to all listed).
const lockfiles = process.argv.length > 2 ? process.argv.slice(2) : config.lockfiles;
for (const lockfile of lockfiles) {
  const lock = JSON.parse(readFileSync(join(root, lockfile), 'utf8'));
  if (!lock.packages) {
    failures++;
    console.error(`FAIL ${lockfile} has no "packages" map (lockfileVersion ${lock.lockfileVersion}); regenerate it with npm 7+`);
    continue;
  }
  for (const [path, meta] of Object.entries(lock.packages)) {
    // Aliased installs (npm:ws@...) record the real package in `name`.
    const name = meta.name ?? path.split('node_modules/').pop();
    const floor = config.floors[name];
    if (!path || !floor || !meta.version) continue;
    // npm ci installs `resolved`, so it must be a registry tarball of the version the entry claims.
    if (!/\/-\/[^/]+\.tgz$/.test(meta.resolved ?? '') || !meta.resolved.endsWith(`-${meta.version}.tgz`)) {
      failures++;
      console.error(`FAIL ${lockfile} ${path} claims ${meta.version} but resolves ${meta.resolved ?? '(nothing)'}`);
      continue;
    }
    const version = parse(meta.version);
    const fixed = floor.fixed.map(parse).find((f) => f[0] === version[0]);
    const ok = fixed ? !below(version, fixed) : version[0] > Math.max(...floor.fixed.map((f) => parse(f)[0]));
    console.log(`${ok ? 'ok  ' : 'FAIL'} ${lockfile} ${path} ${meta.version}`);
    if (!ok) {
      failures++;
      console.error(`  ${name} ${meta.version} is vulnerable to ${floor.advisory}; need >= ${fixed ? fixed.slice(0, 3).join('.') : floor.fixed[0]}`);
    }
  }
}
process.exit(failures ? 1 : 0);
