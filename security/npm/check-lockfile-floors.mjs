#!/usr/bin/env node
// Fails when any listed package-lock.json resolves a package below the fixed
// release of its major line in lockfile-floors.json.
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');
const config = JSON.parse(readFileSync(join(here, 'lockfile-floors.json'), 'utf8'));

const parse = (v) => v.split(/[-+]/)[0].split('.').map(Number);
const below = (a, b) => {
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] < b[i];
  return false;
};

let failures = 0;
for (const lockfile of config.lockfiles) {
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
    const version = parse(meta.version);
    const fixed = floor.fixed.map(parse).find((f) => f[0] === version[0]);
    const ok = fixed ? !below(version, fixed) : version[0] > Math.max(...floor.fixed.map((f) => parse(f)[0]));
    console.log(`${ok ? 'ok  ' : 'FAIL'} ${lockfile} ${path} ${meta.version}`);
    if (!ok) {
      failures++;
      console.error(`  ${name} ${meta.version} is vulnerable to ${floor.advisory}; need >= ${fixed ? fixed.join('.') : floor.fixed[0]}`);
    }
  }
}
process.exit(failures ? 1 : 0);
