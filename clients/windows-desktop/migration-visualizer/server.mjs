import http from 'node:http';
import { readFile, writeFile, mkdir, chmod, rename } from 'node:fs/promises';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildStatus } from './model.mjs';

const root = path.dirname(fileURLToPath(import.meta.url));
const run = promisify(execFile);
const port = Number(process.env.PORT || 4173);
const feedPath = process.env.MIGRATION_FEED_PATH || path.join(root, 'status.json');
const cacheDir = process.env.MIGRATION_CACHE_DIR || path.join(root, '.cache');
let cache = { prs: [], lastSuccess: null, error: null };
let pending;
let attemptedAt = 0;

async function github(args) {
  const { stdout } = await run('gh', args, { timeout: 25000, maxBuffer: 4 * 1024 * 1024 });
  return JSON.parse(stdout);
}

async function refresh() {
  if (pending) return pending;
  if (Date.now() - attemptedAt < 60000) return;
  attemptedAt = Date.now();
  pending = (async () => {
    try {
      const fields = 'number,title,url,state,isDraft,baseRefName,headRefName,reviewDecision,statusCheckRollup,updatedAt,body';
      const [one, two, later] = await Promise.all([
        github(['pr', 'view', '1312', '--repo', 'COG-GTM/otterworks', '--json', fields]),
        github(['pr', 'view', '1313', '--repo', 'COG-GTM/otterworks', '--json', fields]),
        github(['pr', 'list', '--repo', 'COG-GTM/otterworks', '--base', 'migration/desktop-net10-parker', '--state', 'all', '--limit', '100', '--json', fields]),
      ]);
      // Only the two assigned PRs and explicitly tagged migration steps are included.
      // Unrelated desktop branches and PRs must never appear in this dashboard.
      const unique = new Map([one, two, ...later.filter(p => /^Migration-Step:[ \t]*[1-9][ \t]*\r?$/mi.test(p.body || ''))].map(p => [p.number, p]));
      const prs = [...unique.values()].map(({ body, ...pr }) => ({ ...pr, body: body?.match(/^Migration-Step:[ \t]*[1-9][ \t]*\r?$/mi)?.[0] || '' }));
      cache = { prs, lastSuccess: new Date().toISOString(), error: null };
      try {
        await mkdir(cacheDir, { recursive: true, mode: 0o700 });
        const staging = path.join(cacheDir, 'github.json.tmp');
        await writeFile(staging, JSON.stringify(cache), { mode: 0o600 });
        await chmod(staging, 0o600);
        await rename(staging, path.join(cacheDir, 'github.json'));
      } catch { console.error('GitHub synced; its snapshot could not be saved locally.'); }
    } catch {
      cache.error = 'GitHub refresh failed. Showing the last successful snapshot; check GitHub before acting.';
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
      || !feed.gates.every(g => g && ['id', 'title', 'owner', 'detail', 'status'].every(k => typeof g[k] === 'string'))
      || typeof feed.source !== 'string' || !Number.isFinite(Date.parse(feed.updatedAt))) throw new Error('Invalid feed');
  } catch {
    feed = JSON.parse(await readFile(path.join(root, 'status.json'), 'utf8'));
    feedError = true;
  }
  if (!cache.lastSuccess) await refresh(); else void refresh();
  return buildStatus(feed, cache.prs, { lastSuccess: cache.lastSuccess, error: cache.error, feedError, intervalSeconds: 60, sharedFeed: !feedError && feedPath !== path.join(root, 'status.json') });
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

try { cache = JSON.parse(await readFile(path.join(cacheDir, 'github.json'), 'utf8')); } catch { /* First run; no live data yet. */ }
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
setInterval(() => void refresh(), 60000).unref();
