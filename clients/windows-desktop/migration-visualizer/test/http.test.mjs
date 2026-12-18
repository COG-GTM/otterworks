import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, writeFile, rm, mkdir, stat, symlink, copyFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import net from 'node:net';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('..', import.meta.url));

test('HTTP refresh rereads the shared source, preserves private data, and fails visibly', async t => {
  const sandbox = await mkdtemp(path.join(tmpdir(), 'migration-map-test-'));
  const bin = path.join(sandbox, 'bin');
  await mkdir(bin);
  const feedPath = path.join(sandbox, 'feed.md');
  const feed = JSON.parse(await readFile(path.join(root, 'status.json'), 'utf8'));
  feed.actions[2].detail = 'A decision may mention ```json in its own text.';
  await writeFile(feedPath, JSON.stringify(feed));
  await mkdir(path.join(sandbox, 'cache'), { mode: 0o700 });
  const outsideCache = path.join(sandbox, 'untouched.txt');
  await writeFile(outsideCache, 'cache test sentinel');
  await symlink(outsideCache, path.join(sandbox, 'cache/github.json.tmp'));
  await writeFile(path.join(sandbox, 'cache/github.json'), JSON.stringify({ prs: [{ number: 1501, state: 'OPEN', body: 'Migration-Step: 4' }], lastSuccess: null, error: null }));
  await writeFile(path.join(bin, 'gh'), `#!/usr/bin/env node
const { appendFileSync, existsSync } = require('node:fs');
appendFileSync(${JSON.stringify(path.join(sandbox, 'calls'))}, 'call\\n');
appendFileSync(${JSON.stringify(path.join(sandbox, 'queries'))}, process.argv.join(' '));
const pr = number => ({number,headRefOid:'head-' + number,title:'Fixture migration PR',state:'OPEN',reviewDecision:'APPROVED',body:'DO NOT EXPOSE THIS DESCRIPTION',commits:{nodes:[{commit:{statusCheckRollup:{contexts:{pageInfo:{hasNextPage:true},nodes:[{id:'check-' + number + '-1',status:number === 1313 ? 'IN_PROGRESS' : 'COMPLETED',conclusion:number === 1501 ? 'FAILURE' : number === 1313 ? null : 'SUCCESS'}]}}}}]}});
const partial = existsSync(${JSON.stringify(path.join(sandbox, 'partial'))});
const repository = partial ? {one:{...pr(1312),title:'Fresh partial PR',commits:pr(1501).commits},two:null,tracked1501:{...pr(1501),state:'MERGED',body:'Migration-Step: 4',commits:null},later:{nodes:[{...pr(1500),body:'Migration-Step: 3',baseRefName:'a-stacked-pr-branch'},{...pr(1312),title:'Incomplete duplicate',commits:null}]}} : {one:pr(1312),two:pr(1313),tracked1501:{...pr(1501),state:'MERGED',body:'Migration-Step: 4'},later:{nodes:[]}};
if (partial) repository.one.commits.nodes[0].commit.statusCheckRollup.contexts.nodes[0].id = 'check-1312-1';
if (partial) repository.later.nodes.push({...pr(1312), title:'Null check duplicate', commits:{nodes:[{commit:{statusCheckRollup:{contexts:{nodes:[null,{id:'check-1312-2',status:'COMPLETED',conclusion:'SUCCESS'},{id:'check-1312-extra',status:'COMPLETED',conclusion:'CANCELLED'}]}}}}]}});
if (partial) repository.later.nodes[0].commits.nodes[0].commit.statusCheckRollup.contexts.nodes = [{id:'check-1500-1',status:'COMPLETED',conclusion:'FAILURE'},null];
if (existsSync(${JSON.stringify(path.join(sandbox, 'repeat'))})) {
  repository.tracked1501.title = 'Repeated partial PR';
  repository.tracked1501.commits = {nodes:[{commit:{statusCheckRollup:{contexts:{nodes:[{id:'check-1501-1',status:'COMPLETED',conclusion:'SUCCESS'},{id:'check-1501-2',status:'COMPLETED',conclusion:'FAILURE'},null]}}}}]};
  repository.two = {...pr(1313),commits:{nodes:[{commit:{statusCheckRollup:{contexts:{nodes:[{id:'check-1313-1',status:'COMPLETED',conclusion:'SUCCESS'},null]}}}}]}};
  repository.one.commits = {nodes:[{commit:{statusCheckRollup:{contexts:{nodes:[{id:'check-1312-new',status:'COMPLETED',conclusion:'TIMED_OUT'},null]}}}}]};
  for (const row of [repository.one, ...repository.later.nodes].filter(row => row.number === 1312)) row.headRefOid = 'new-head-1312';
}
if (!partial) repository.tracked1501.commits.nodes[0].commit.statusCheckRollup.contexts.nodes.push({id:'check-1501-2',status:'COMPLETED',conclusion:'FAILURE'});
repository.later.nodes.push(...Array.from({length:70}, (_, i) => ({...pr(1600 + i),body:'x'.repeat(65536)})));
setTimeout(() => { console.log(JSON.stringify({data:{repository}, ...(partial ? {errors:[{message:'One PR unavailable'}]} : {})})); if (partial) process.exitCode = 1; }, 300);
`, { mode: 0o700 });
  const probe = net.createServer();
  await new Promise(resolve => probe.listen(0, '127.0.0.1', resolve));
  const port = probe.address().port;
  await new Promise(resolve => probe.close(resolve));
  const child = spawn(process.execPath, ['server.mjs'], { cwd: root, env: { ...process.env, PORT: String(port), PATH: `${bin}${path.delimiter}${process.env.PATH}`, MIGRATION_FEED_PATH: feedPath, MIGRATION_CACHE_DIR: path.join(sandbox, 'cache') }, stdio: ['ignore', 'pipe', 'pipe'] });
  t.after(async () => {
    child.kill();
    await new Promise(resolve => child.exitCode !== null || child.signalCode !== null ? resolve() : child.once('exit', resolve));
    await rm(sandbox, { recursive: true, force: true });
  });
  await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Server did not start')), 10000);
    child.stdout.on('data', chunk => { if (String(chunk).includes('listening')) { clearTimeout(timeout); resolve(); } });
    child.once('error', reject);
  });
  const base = `http://127.0.0.1:${port}`;
  const response = await fetch(`${base}/api/status`);
  assert.equal(response.status, 200);
  assert.match(response.headers.get('content-security-policy'), /default-src 'self'/);
  const immediate = await response.json();
  assert.equal(immediate.sync.lastSuccess, null, 'cold load serves baseline before slow GitHub lookup');
  let first = immediate;
  for (let attempt = 0; !first.sync.lastSuccess && attempt < 50; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 100));
    first = await (await fetch(`${base}/api/status`)).json();
  }
  assert.equal(first.sync.sharedFeed, true);
  assert.equal(first.sync.feedError, false);
  assert.equal(first.sync.error, null);
  assert.ok(first.sync.lastSuccess);
  assert.equal(first.counts.review, 2);
  assert.equal(first.steps[0].pullRequest.statusCheckRollup.at(-1).conclusion, 'UNKNOWN', 'truncated check results cannot look fully passed');
  assert.equal(first.steps[3].status, 'complete', 'tracked PR updates even outside the recent discovery window');
  assert.match(await readFile(path.join(sandbox, 'queries'), 'utf8'), /tracked1501: pullRequest\(number:1501\)/);
  assert.equal(first.actions[0].status, 'open');
  assert.equal(first.actions[2].detail, feed.actions[2].detail);
  assert.ok(!JSON.stringify(first).includes('DO NOT EXPOSE'));
  let cached = await readFile(path.join(sandbox, 'cache/github.json'), 'utf8');
  for (let attempt = 0; JSON.parse(cached).lastSuccess !== first.sync.lastSuccess && attempt < 50; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 100));
    cached = await readFile(path.join(sandbox, 'cache/github.json'), 'utf8');
  }
  assert.equal(JSON.parse(cached).lastSuccess, first.sync.lastSuccess, 'persistence assertions inspect the refreshed snapshot, not the seed');
  assert.ok(!cached.includes('DO NOT EXPOSE'));
  assert.equal((await stat(path.join(sandbox, 'cache/github.json'))).mode & 0o777, 0o600);
  assert.equal(await readFile(outsideCache, 'utf8'), 'cache test sentinel', 'snapshot writes must not follow a pre-existing staging symlink');
  feed.actions[2].status = 'resolved';
  feed.stepOverrides[3] = { status: 'working', note: 'Source changed without a redeploy' };
  feed.updatedAt = '2026-12-18T06:00:00Z';
  await writeFile(feedPath, '# Live status\n\n```json\n' + JSON.stringify(feed) + '\n```\n');
  const updated = await (await fetch(`${base}/api/status`)).json();
  assert.equal(updated.actions[2].status, 'resolved');
  assert.equal(updated.steps[2].status, 'working');
  assert.equal(updated.feed.updatedAt, feed.updatedAt);
  await writeFile(feedPath, JSON.stringify({ ...feed, actions: [{ ...feed.actions[0], status: 'pending' }] }));
  const invalidStatus = await (await fetch(`${base}/api/status`)).json();
  assert.equal(invalidStatus.sync.feedError, true);
  assert.equal(invalidStatus.actions[0].status, 'open');
  await writeFile(feedPath, JSON.stringify({ ...feed, actions: [null] }));
  const invalid = await (await fetch(`${base}/api/status`)).json();
  assert.equal(invalid.sync.feedError, true);
  assert.equal(invalid.sync.sharedFeed, false);
  await writeFile(feedPath, JSON.stringify({ ...feed, actions: [{ ...feed.actions[0], pr: '<a>deceptive link</a>' }] }));
  const invalidPr = await (await fetch(`${base}/api/status`)).json();
  assert.equal(invalidPr.sync.feedError, true);
  await writeFile(feedPath, 'malformed source');
  const fallback = await (await fetch(`${base}/api/status`)).json();
  assert.equal(fallback.sync.feedError, true);
  assert.equal(fallback.sync.sharedFeed, false);
  assert.equal(fallback.actions[2].status, 'open');
  assert.equal((await fetch(`${base}/server.mjs`)).status, 404);
  assert.equal((await fetch(`${base}/.cache/github.json`)).status, 404);
  assert.equal((await fetch(`${base}/api/status`, { method: 'POST' })).status, 405);
  assert.equal((await fetch(`${base}/`, { method: 'HEAD' })).status, 200);
  assert.equal((await fetch(`${base}/icon-192.png`)).status, 200);
  assert.equal((await readFile(path.join(sandbox, 'calls'), 'utf8')).trim().split('\n').length, 1, 'repeated view refreshes do not spend more GitHub calls');

  // A failed alias must not discard the successful PR or the last good missing PR.
  child.kill();
  await new Promise(resolve => child.exitCode !== null || child.signalCode !== null ? resolve() : child.once('exit', resolve));
  await writeFile(path.join(sandbox, 'partial'), 'true');
  const partialChild = spawn(process.execPath, ['server.mjs'], { cwd: root, env: { ...process.env, PORT: String(port), PATH: `${bin}${path.delimiter}${process.env.PATH}`, MIGRATION_FEED_PATH: feedPath, MIGRATION_CACHE_DIR: path.join(sandbox, 'cache') }, stdio: ['ignore', 'pipe', 'pipe'] });
  t.after(async () => {
    partialChild.kill();
    await new Promise(resolve => partialChild.exitCode !== null || partialChild.signalCode !== null ? resolve() : partialChild.once('exit', resolve));
  });
  await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Partial server did not start')), 10000);
    partialChild.stdout.on('data', chunk => { if (String(chunk).includes('listening')) { clearTimeout(timeout); resolve(); } });
    partialChild.once('error', reject);
  });
  let partialData;
  for (let attempt = 0; attempt < 50; attempt++) {
    partialData = await (await fetch(`${base}/api/status`)).json();
    if (partialData.sync.error) break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.match(partialData.sync.error, /partial data/);
  assert.equal(partialData.steps[0].pullRequest.title, 'Fresh partial PR');
  assert.equal(first.steps[0].pullRequest.statusCheckRollup[0].conclusion, 'SUCCESS');
  assert.equal(partialData.steps[0].pullRequest.statusCheckRollup[0].conclusion, 'FAILURE', 'an incomplete discovery duplicate cannot overwrite a fresh explicit CI failure with cached success');
  assert.ok(partialData.steps[0].pullRequest.statusCheckRollup.some(c => c.conclusion === 'CANCELLED'), 'a truncated explicit lookup must merge a fresh failure from a later incomplete alias');
  assert.equal(partialData.steps[3].pullRequest.statusCheckRollup[0].conclusion, 'FAILURE', 'partial commit lookup retains last-known CI failure');
  assert.equal(partialData.steps[3].pullRequest.statusCheckRollup.at(-1).conclusion, 'UNKNOWN', 'retained checks are explicitly incomplete, not freshly verified');
  assert.equal(partialData.steps[3].pullRequest.statusCheckRollup.filter(c => c.conclusion === 'FAILURE').length, 2, 'distinct checks with identical results remain distinct');
  assert.equal(partialData.steps[1].pullRequest.title, 'Fixture migration PR');
  assert.equal(partialData.steps[2].pullRequest.number, 1500);
  assert.equal(partialData.steps[2].pullRequest.statusCheckRollup[0].conclusion, 'FAILURE', 'usable check results in a partial lookup must not be discarded');
  assert.equal(partialData.steps[2].pullRequest.statusCheckRollup.at(-1).conclusion, 'UNKNOWN');
  assert.equal(partialData.sync.lastSuccess, first.sync.lastSuccess);

  // Repeating an incomplete snapshot must not invent extra copies of a check.
  for (let attempt = 0; attempt < 50; attempt++) {
    if (JSON.parse(await readFile(path.join(sandbox, 'cache/github.json'), 'utf8')).error) break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.ok(JSON.parse(await readFile(path.join(sandbox, 'cache/github.json'), 'utf8')).error);
  partialChild.kill();
  await new Promise(resolve => partialChild.exitCode !== null || partialChild.signalCode !== null ? resolve() : partialChild.once('exit', resolve));
  await writeFile(path.join(sandbox, 'repeat'), 'true');
  const repeatChild = spawn(process.execPath, ['server.mjs'], { cwd: root, env: { ...process.env, PORT: String(port), PATH: `${bin}${path.delimiter}${process.env.PATH}`, MIGRATION_FEED_PATH: feedPath, MIGRATION_CACHE_DIR: path.join(sandbox, 'cache') }, stdio: ['ignore', 'pipe', 'pipe'] });
  t.after(async () => {
    repeatChild.kill();
    await new Promise(resolve => repeatChild.exitCode !== null || repeatChild.signalCode !== null ? resolve() : repeatChild.once('exit', resolve));
  });
  await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Repeated partial server did not start')), 10000);
    repeatChild.stdout.on('data', chunk => { if (String(chunk).includes('listening')) { clearTimeout(timeout); resolve(); } });
    repeatChild.once('error', reject);
  });
  let repeated;
  for (let attempt = 0; attempt < 50; attempt++) {
    repeated = await (await fetch(`${base}/api/status`)).json();
    if (repeated.steps[3].pullRequest.title === 'Repeated partial PR') break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.equal(repeated.steps[3].pullRequest.title, 'Repeated partial PR');
  assert.equal(repeated.steps[2].pullRequest.statusCheckRollup.filter(c => c.conclusion === 'FAILURE').length, 1, 'a repeated partial result cannot double one failing check');
  assert.deepEqual({
    failuresAfterOnePass: repeated.steps[3].pullRequest.statusCheckRollup.filter(c => c.conclusion === 'FAILURE').length,
    keepsSupersededPending: repeated.steps[1].pullRequest.statusCheckRollup.some(c => c.status === 'IN_PROGRESS'),
    keepsFreshExplicitFailure: repeated.steps[0].pullRequest.statusCheckRollup.some(c => c.conclusion === 'TIMED_OUT'),
    inheritsOldHeadFailure: repeated.steps[0].pullRequest.statusCheckRollup.some(c => c.conclusion === 'FAILURE')
  }, { failuresAfterOnePass: 1, keepsSupersededPending: false, keepsFreshExplicitFailure: true, inheritsOldHeadFailure: false });
  repeatChild.kill();
  await new Promise(resolve => repeatChild.exitCode !== null || repeatChild.signalCode !== null ? resolve() : repeatChild.once('exit', resolve));
  await rm(path.join(sandbox, 'repeat'));

  // A parseable but unusable snapshot must not prevent startup or recovery.
  partialChild.kill();
  await new Promise(resolve => partialChild.exitCode !== null || partialChild.signalCode !== null ? resolve() : partialChild.once('exit', resolve));
  await writeFile(path.join(sandbox, 'cache/github.json'), JSON.stringify({ lastSuccess: 'invalid' }));
  const recovery = spawn(process.execPath, ['server.mjs'], { cwd: root, env: { ...process.env, PORT: String(port), PATH: `${bin}${path.delimiter}${process.env.PATH}`, MIGRATION_FEED_PATH: 'status.json', MIGRATION_CACHE_DIR: path.join(sandbox, 'cache') }, stdio: ['ignore', 'pipe', 'pipe'] });
  t.after(async () => {
    recovery.kill();
    await new Promise(resolve => recovery.exitCode !== null || recovery.signalCode !== null ? resolve() : recovery.once('exit', resolve));
  });
  await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Recovery server did not start')), 10000);
    recovery.stdout.on('data', chunk => { if (String(chunk).includes('listening')) { clearTimeout(timeout); resolve(); } });
    recovery.once('error', reject);
  });
  let recovered = await (await fetch(`${base}/api/status`)).json();
  assert.equal(recovered.sync.sharedFeed, false);
  assert.equal(recovered.sync.feedError, false);
  for (let attempt = 0; !recovered.steps[0].pullRequest && attempt < 50; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 100));
    recovered = await (await fetch(`${base}/api/status`)).json();
  }
  assert.equal(recovered.steps[0].pullRequest.title, 'Fresh partial PR');
});

test('relocating the default snapshot preserves tracked PRs outside recent discovery', async t => {
  const sandbox = await mkdtemp(path.join(tmpdir(), 'migration-upgrade-test-'));
  const appRoot = path.join(sandbox, 'app');
  const bin = path.join(sandbox, 'bin');
  const userHome = path.join(sandbox, 'home');
  await mkdir(appRoot);
  await mkdir(bin);
  await mkdir(path.join(appRoot, '.cache'));
  for (const file of ['server.mjs', 'model.mjs', 'status.json']) await copyFile(path.join(root, file), path.join(appRoot, file));
  const legacyPath = path.join(appRoot, '.cache/github.json');
  const tracked = { number: 1501, state: 'OPEN', title: 'Previously discovered PR', body: 'Private legacy description\nMigration-Step: 4' };
  await writeFile(legacyPath, JSON.stringify({ prs: [tracked], lastSuccess: null, error: null }));
  await writeFile(path.join(bin, 'gh'), `#!/usr/bin/env node
require('node:fs').writeFileSync(${JSON.stringify(path.join(sandbox, 'query'))}, process.argv.join(' '));
const onlyTracked = require('node:fs').existsSync(${JSON.stringify(path.join(sandbox, 'only-tracked'))});
setTimeout(() => {
  console.log(JSON.stringify({data:{repository:{one:onlyTracked ? null : {number:1312,state:'OPEN'},two:onlyTracked ? null : {number:1313,state:'OPEN'},later:onlyTracked ? null : {nodes:[]},tracked1501:{...${JSON.stringify(tracked)},state:'MERGED'}}},...(onlyTracked ? {errors:[{message:'Base lookups unavailable'}]} : {})}));
  if (onlyTracked) process.exitCode = 1;
},300);
`, { mode: 0o700 });
  const probe = net.createServer();
  await new Promise(resolve => probe.listen(0, '127.0.0.1', resolve));
  const port = probe.address().port;
  await new Promise(resolve => probe.close(resolve));
  const env = { ...process.env, HOME: userHome, PORT: String(port), PATH: `${bin}${path.delimiter}${process.env.PATH}` };
  delete env.MIGRATION_CACHE_DIR;
  delete env.MIGRATION_FEED_PATH;
  let child = spawn(process.execPath, ['server.mjs'], { cwd: appRoot, env, stdio: ['ignore', 'pipe', 'pipe'] });
  t.after(async () => {
    child.kill();
    await new Promise(resolve => child.exitCode !== null || child.signalCode !== null ? resolve() : child.once('exit', resolve));
    await rm(sandbox, { recursive: true, force: true });
  });
  await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Upgrade server did not start')), 10000);
    child.stdout.on('data', chunk => { if (String(chunk).includes('listening')) { clearTimeout(timeout); resolve(); } });
    child.once('error', reject);
  });
  const relocated = JSON.parse(await readFile(path.join(userHome, '.cache/otterworks-migration-map/github.json'), 'utf8'));
  assert.ok(relocated.prs.some(pr => pr.number === 1501));
  assert.ok(!JSON.stringify(relocated).includes('Private legacy description'));
  await assert.rejects(stat(legacyPath), { code: 'ENOENT' });
  let status;
  for (let attempt = 0; attempt < 50; attempt++) {
    status = await (await fetch(`http://127.0.0.1:${port}/api/status`)).json();
    if (status.sync.lastSuccess) break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.equal(status.steps[3].status, 'complete');
  assert.match(await readFile(path.join(sandbox, 'query'), 'utf8'), /tracked1501: pullRequest\(number:1501\)/);
  child.kill();
  await new Promise(resolve => child.exitCode !== null || child.signalCode !== null ? resolve() : child.once('exit', resolve));
  await writeFile(legacyPath, JSON.stringify({ prs: [tracked], lastSuccess: null, error: null }));
  await writeFile(path.join(sandbox, 'only-tracked'), 'true');
  child = spawn(process.execPath, ['server.mjs'], { cwd: appRoot, env: { ...env, MIGRATION_CACHE_DIR: path.dirname(legacyPath) }, stdio: ['ignore', 'pipe', 'pipe'] });
  await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Explicit-cache server did not start')), 10000);
    child.stdout.on('data', chunk => { if (String(chunk).includes('listening')) { clearTimeout(timeout); resolve(); } });
    child.once('error', reject);
  });
  assert.ok((await stat(legacyPath)).isFile(), 'an explicit legacy-path override must never relocate or unlink its own snapshot');
  for (let attempt = 0; attempt < 50; attempt++) {
    status = await (await fetch(`http://127.0.0.1:${port}/api/status`)).json();
    if (status.sync.error) break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.match(status.sync.error, /partial data/);
  assert.equal(status.steps[3].status, 'complete', 'a successful tracked-only lookup must update its cached PR state');
  assert.equal(status.sync.lastSuccess, null, 'tracked-only data must not claim a complete GitHub sync');
});
