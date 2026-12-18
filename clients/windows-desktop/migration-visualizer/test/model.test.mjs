import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { buildStatus } from '../model.mjs';

const baseline = JSON.parse(await readFile(new URL('../status.json', import.meta.url), 'utf8'));

test('an approval is not a merge, and does not satisfy release gates', () => {
  const data = buildStatus(baseline, [{ number: 1312, state: 'OPEN', reviewDecision: 'APPROVED', body: 'private body' }], {});
  assert.equal(data.steps[0].status, 'review');
  assert.equal(data.actions[0].status, 'open');
  assert.equal(data.counts.complete, 0);
  assert.equal(data.ready, false);
  assert.equal(data.steps[0].pullRequest.body, undefined);
});

test('merged and closed-without-merge have different completion semantics', () => {
  const data = buildStatus(baseline, [{ number: 1312, state: 'MERGED' }, { number: 1313, state: 'CLOSED' }], {});
  assert.equal(data.steps[0].status, 'complete');
  assert.equal(data.steps[1].status, 'closed');
  assert.equal(data.counts.complete, 1);
  assert.equal(data.actions[1].status, 'open');
});

test('null GitHub checks remain unknown without crashing the status endpoint', () => {
  const data = buildStatus(baseline, [{ number: 1312, state: 'OPEN', statusCheckRollup: [null] }], {});
  assert.deepEqual(data.steps[0].pullRequest.statusCheckRollup, [{ status: 'COMPLETED', conclusion: 'UNKNOWN' }]);
  assert.equal(data.ready, false);
});

test('a closed PR never resolves itself but honors explicit feed resolution', () => {
  const feed = structuredClone(baseline);
  const prs = [{ number: 1312, state: 'CLOSED' }];
  assert.equal(buildStatus(feed, prs, {}).actions[0].status, 'open');
  feed.actions[0].status = 'resolved';
  assert.equal(buildStatus(feed, prs, {}).actions[0].status, 'resolved');
  assert.equal(buildStatus(feed, prs, {}).steps[0].status, 'closed');
});

test('merging a referenced PR cannot answer a decision or grant approval', () => {
  const feed = structuredClone(baseline);
  const prs = [{ number: 1312, state: 'MERGED' }];
  assert.equal(buildStatus(feed, prs, {}).actions[0].status, 'resolved');
  for (const kind of ['Decision', 'Approval']) {
    feed.actions[0].kind = kind;
    assert.equal(buildStatus(feed, prs, {}).actions[0].status, 'open');
  }
});

test('only explicit step tags map later PRs, and drafts are in progress', () => {
  const data = buildStatus(baseline, [{ number: 1500, state: 'MERGED', title: 'A different desktop project' }, { number: 1501, state: 'OPEN', isDraft: true, body: 'Migration-Step: 3' }], {});
  assert.equal(data.steps[2].status, 'working');
  assert.equal(data.counts.complete, 0);
  assert.equal(data.steps[2].pullRequest.number, 1501);
});

test('readiness requires gates, pre-cutover work and a confirmed QA owner', () => {
  const feed = structuredClone(baseline);
  feed.stepOverrides = Object.fromEntries(Array.from({ length: 8 }, (_, i) => [i + 1, { status: 'complete' }]));
  assert.equal(buildStatus(feed, [], {}).ready, false);
  feed.gates.forEach(g => { g.status = 'complete'; });
  assert.equal(buildStatus(feed, [], {}).ready, false, 'QA owner is still unconfirmed');
  feed.actions.find(a => a.id === 'qa-owner').status = 'resolved';
  assert.equal(buildStatus(feed, [], {}).ready, true);
  const evidence = feed.gates[0].detail;
  feed.gates[0].detail = '   ';
  assert.equal(buildStatus(feed, [], {}).ready, false);
  feed.gates[0].detail = evidence;
  feed.gates[2] = structuredClone(feed.gates[0]);
  assert.equal(buildStatus(feed, [], {}).ready, false);
  assert.equal(buildStatus(feed, [], {}).gates.find(g => g.id === 'parker').status, 'pending');
  feed.gates = baseline.gates.map(g => ({ ...g, status: 'complete' }));
  feed.stepOverrides[4].status = 'blocked';
  assert.equal(buildStatus(feed, [], {}).ready, false);
});

test('a split-line marker is not a standalone migration tag', () => {
  const data = buildStatus(baseline, [{ number: 1500, state: 'MERGED', body: 'Migration-Step:\n3' }], {});
  assert.equal(data.steps[2].status, 'planned');
});

test('feed-only metadata and structured notes do not reach dashboard readers', () => {
  const feed = structuredClone(baseline);
  feed.actions[0].privateMetadata = 'internal';
  feed.gates[0].privateMetadata = 'internal';
  feed.stepOverrides[3] = { status: 'planned', note: { privateMetadata: 'internal' } };
  const data = buildStatus(feed, [], {});
  assert.ok(!JSON.stringify(data).includes('privateMetadata'));
  assert.equal(data.steps[2].note, '');
});
