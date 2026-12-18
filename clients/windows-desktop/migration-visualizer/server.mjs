import http from 'node:http';
import { readFile, writeFile, mkdir, rename, unlink } from 'node:fs/promises';
import { homedir } from 'node:os';
import { randomUUID } from 'node:crypto';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildStatus } from './model.mjs';

const root = path.dirname(fileURLToPath(import.meta.url));
const run = promisify(execFile);
const port = Number(process.env.PORT || 4173);
const feedPath = path.resolve(process.env.MIGRATION_FEED_PATH || path.join(root, 'status.json'));
const cacheDir = process.env.MIGRATION_CACHE_DIR || path.join(homedir(), '.cache', 'otterworks-migration-map');
let cache = { prs: [], lastSuccess: null, error: null };
let pending;
let attemptedAt = 0;
const intervalSeconds = 180;

async function persistCache() {
  await mkdir(cacheDir, { recursive: true, mode: 0o700 });
  const staging = path.join(cacheDir, `github.${randomUUID()}.tmp`);
  await writeFile(staging, JSON.stringify(cache), { mode: 0o600, flag: 'wx' });
  await rename(staging, path.join(cacheDir, 'github.json'));
}

async function refresh() {
  if (pending) return pending;
  if (Date.now() - attemptedAt < intervalSeconds * 1000) return;
  attemptedAt = Date.now();
  pending = (async () => {
    try {
      const tracked = cache.prs.map(pr => pr.number).filter(number => Number.isSafeInteger(number) && number > 0 && ![1312, 1313].includes(number));
      const query = `query { repository(owner:"COG-GTM", name:"otterworks") {
        one: pullRequest(number:1312) { ...MigrationPR }
        two: pullRequest(number:1313) { ...MigrationPR }
        ${tracked.map(number => `tracked${number}: pullRequest(number:${number}) { ...MigrationPR }`).join('\n')}
        later: pullRequests(first:100, orderBy:{field:UPDATED_AT,direction:DESC}) { nodes { ...MigrationPR } }
      } } fragment MigrationPR on PullRequest {
        number title url state isDraft baseRefName headRefName headRefOid reviewDecision updatedAt body
        commits(last:1) { nodes { commit { statusCheckRollup { contexts(first:100) { pageInfo { hasNextPage } nodes {
          ... on CheckRun { id status conclusion }
          ... on StatusContext { id state }
        } } } } } }
      }`;
      let output;
      try { output = (await run('gh', ['api', 'graphql', '-f', `query=${query}`], { timeout: 25000, maxBuffer: 32 * 1024 * 1024 })).stdout; }
      catch (error) { if (!error.stdout) throw error; output = error.stdout; }
      const response = JSON.parse(output);
      const repo = response.data?.repository;
      if (!repo || (!repo.one && !repo.two && !repo.later && !tracked.some(number => repo[`tracked${number}`]))) throw new Error('No GitHub data');
      // GraphQL can return partial data: retain missing records, update successful ones.
      const freshPrs = new Map();
      const completeLookups = new Set();
      const incoming = [repo.one, repo.two, ...tracked.map(number => repo[`tracked${number}`]), ...(repo.later?.nodes || [])].filter(Boolean).map(pr => {
        const contexts = pr.commits?.nodes?.[0]?.commit?.statusCheckRollup?.contexts;
        if (contexts?.pageInfo?.hasNextPage || (response.errors?.length && (!Array.isArray(contexts?.nodes) || contexts.nodes.some(check => !check)))) {
          const saved = freshPrs.get(pr.number) || cache.prs.find(saved => saved.number === pr.number);
          const sameHead = !saved?.headRefOid || !pr.headRefOid || saved.headRefOid === pr.headRefOid;
          if (completeLookups.has(pr.number) && sameHead) return saved;
          completeLookups.delete(pr.number);
          const previous = sameHead ? saved?.statusCheckRollup || [] : [];
          const reported = (contexts?.nodes || []).filter(check => typeof check?.id === 'string' && check.id);
          // Match stable check identities, not changing conclusions. Anonymous legacy
          // snapshots remain only until identifiable current results become available.
          const checks = new Map(previous.filter(check => check && check.conclusion !== 'UNKNOWN' && (!reported.length || check.id)).map(check => [check.id || check, check]));
          for (const check of reported) checks.set(check.id, check);
          const partial = { ...(sameHead && freshPrs.has(pr.number) ? saved : pr), statusCheckRollup: [...checks.values(), { status: 'COMPLETED', conclusion: 'UNKNOWN' }] };
          freshPrs.set(pr.number, partial);
          return partial;
        }
        const fresh = { ...pr, statusCheckRollup: contexts?.nodes || [] };
        freshPrs.set(pr.number, fresh);
        completeLookups.add(pr.number);
        return fresh;
      });
      // Only the two assigned PRs and explicitly tagged migration steps are included.
      // Unrelated desktop branches and PRs must never appear in this dashboard.
      const unique = new Map([...cache.prs, ...incoming].map(pr => [pr.number, pr]));
      const prs = [...unique.values()].filter(pr => [1312, 1313].includes(pr.number) || /^Migration-Step:[ \t]*[1-9][ \t]*\r?$/mi.test(pr.body || '')).map(({ body, commits, ...pr }) => ({ ...pr, body: body?.match(/^Migration-Step:[ \t]*[1-9][ \t]*\r?$/mi)?.[0] || '' }));
      const complete = !response.errors?.length && repo.one && repo.two && repo.later && tracked.every(number => repo[`tracked${number}`]);
      cache = { prs, lastSuccess: complete ? new Date().toISOString() : cache.lastSuccess, error: complete ? null : 'GitHub returned partial data. Available PRs updated; missing PRs retain their previous state.' };
      try { await persistCache(); }
      catch { console.error('GitHub synced; its snapshot could not be saved locally.'); }
    } catch {
      cache.error = 'GitHub refresh failed. Check GitHub before acting.';
    }
  })().finally(() => { pending = null; });
  return pending;
}

async function status() {
  let feed;
  let feedError = false;
  try {
    const source = await readFile(feedPath, 'utf8');
    try { feed = JSON.parse(source); }
    catch { feed = JSON.parse(source.match(/^```json\s*\r?\n([\s\S]*?)^```[ \t]*$/m)?.[1] || ''); }
    if (!feed || !Array.isArray(feed.actions) || !Array.isArray(feed.gates)
      || !feed.actions.every(a => a && ['id', 'title', 'kind', 'owner', 'detail', 'status'].every(k => typeof a[k] === 'string') && Number.isInteger(a.step) && a.step >= 1 && a.step <= 9)
      || !feed.actions.every(a => a.pr === undefined || (Number.isInteger(a.pr) && a.pr > 0))
      || !feed.actions.every(a => ['open', 'resolved'].includes(a.status))
      || !feed.gates.every(g => g && ['id', 'title', 'owner', 'detail', 'status'].every(k => typeof g[k] === 'string'))
      || typeof feed.source !== 'string' || !Number.isFinite(Date.parse(feed.updatedAt))) throw new Error('Invalid feed');
  } catch {
    feed = JSON.parse(await readFile(path.join(root, 'status.json'), 'utf8'));
    feedError = true;
  }
  void refresh();
  return buildStatus(feed, cache.prs, { lastSuccess: cache.lastSuccess, error: cache.error, feedError, intervalSeconds, sharedFeed: !feedError && feedPath !== path.join(root, 'status.json') });
}

const files = new Map([
  ['/', ['index.html', 'text/html; charset=utf-8']],
  ['/app.js', ['app.js', 'text/javascript; charset=utf-8']],
  ['/styles.css', ['styles.css', 'text/css; charset=utf-8']],
  ['/manifest.webmanifest', ['manifest.webmanifest', 'application/manifest+json']],
  ['/icon.svg', ['icon.svg', 'image/svg+xml']],
  ['/icon-192.png', ['icon-192.png', 'image/png']],
  ['/icon-512.png', ['icon-512.png', 'image/png']],
]);

const snapshotPath = path.join(cacheDir, 'github.json');
const legacyPath = path.join(root, '.cache', 'github.json');
for (const candidate of [snapshotPath, ...(process.env.MIGRATION_CACHE_DIR ? [] : [legacyPath])]) {
  try {
    const snapshot = JSON.parse(await readFile(candidate, 'utf8'));
    if (Array.isArray(snapshot?.prs) && snapshot.prs.every(pr => pr && Number.isSafeInteger(pr.number) && pr.number > 0 && (pr.body == null || typeof pr.body === 'string') && (!pr.statusCheckRollup || Array.isArray(pr.statusCheckRollup)))) {
      cache = { prs: snapshot.prs.map(({ body, commits, ...pr }) => ({ ...pr, body: body?.match(/^Migration-Step:[ \t]*[1-9][ \t]*\r?$/mi)?.[0] || '' })), lastSuccess: typeof snapshot.lastSuccess === 'string' && Number.isFinite(Date.parse(snapshot.lastSuccess)) ? snapshot.lastSuccess : null, error: typeof snapshot.error === 'string' ? snapshot.error : null };
      if (candidate !== snapshotPath) {
        await persistCache();
        await unlink(legacyPath);
      }
      break;
    }
  } catch { /* Keep legacy data if relocation fails; otherwise use baseline and refresh. */ }
}
http.createServer(async (req, res) => {
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'no-referrer');
  res.setHeader('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self' https://*.devinenterprise.com");
  res.setHeader('Cache-Control', 'no-store');
  if (req.method !== 'GET' && req.method !== 'HEAD') { res.writeHead(405, { Allow: 'GET, HEAD' }).end(); return; }
  try {
    const url = new URL(req.url, 'http://internal');
    if (url.pathname === '/api/status') {
      const data = JSON.stringify(await status());
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(req.method === 'HEAD' ? '' : data);
      return;
    }
    const file = files.get(url.pathname);
    if (!file) { res.writeHead(404).end('Not found'); return; }
    const data = await readFile(path.join(root, 'public', file[0]));
    res.writeHead(200, { 'Content-Type': file[1] });
    res.end(req.method === 'HEAD' ? '' : data);
  } catch { res.writeHead(500).end('Unable to load migration status. Please retry.'); }
}).listen(port, '0.0.0.0', () => console.log(`Migration visualizer listening on ${port}`));
void refresh();
setInterval(() => void refresh(), 1000).unref();
