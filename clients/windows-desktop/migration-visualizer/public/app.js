let data;
let view = 'overview';
let filter = 'all';
let fetching = false;
const labels = { planned: 'Planned', working: 'In progress', review: 'In review', complete: 'Complete', blocked: 'Blocked', closed: 'Closed, not merged' };
const titles = { overview: ['A clear path to .NET 10.', 'The work ahead, the decisions to make, and what stands between us and release.'], roadmap: ['The work, step by step.', 'A small PR for each step. Select any step to see what done looks like.'], decisions: ['A few decisions unlock a lot.', 'Your reviews and decisions, in the order they move the migration forward.'], release: ['A safe cut-over. Not a shortcut.', 'Code progress is only part of the story. Every release gate needs explicit evidence.'] };
const conversation = 'https://devin-gtm.devinenterprise.com/sessions/c38d782f03544083a4eb4a9b62caedf4';

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function badge(status) {
  const label = labels[status] || status;
  return `<span class="status status-${esc(status)}"><span aria-hidden="true">${status === 'complete' ? '✓' : status === 'review' ? '◉' : '○'}</span> ${esc(label)}</span>`;
}

function prLink(number, label = `PR #${number}`) {
  return `<a class="text-link" href="https://github.com/COG-GTM/otterworks/pull/${Number(number)}" target="_blank" rel="noreferrer">${esc(label)} ↗</a>`;
}

function changeView(next) {
  if (!titles[next]) return;
  view = next;
  document.querySelectorAll('.view').forEach(el => { el.hidden = el.id !== view; });
  document.querySelectorAll('.nav-item').forEach(el => {
    el.classList.toggle('active', el.dataset.view === view);
    if (el.dataset.view === view) el.setAttribute('aria-current', 'page'); else el.removeAttribute('aria-current');
  });
  document.querySelector('#page-title').textContent = titles[view][0];
  document.querySelector('#page-subtitle').textContent = titles[view][1];
  history.replaceState(null, '', `#${view}`);
  window.scrollTo({ top: 0, behavior: 'instant' });
}

function stepCard(step, compact = false) {
  return `<button class="step-card ${compact ? 'compact' : ''}" data-step="${step.id}"><span class="step-number ${esc(step.status)}">${step.status === 'complete' ? '✓' : String(step.id).padStart(2, '0')}</span><span class="step-copy"><span class="step-phase">${esc(step.phase)}</span><strong>${esc(step.title)}</strong>${compact ? '' : `<span class="step-description">${esc(step.description)}</span>`}</span>${badge(step.status)}<span class="step-arrow" aria-hidden="true">↗</span></button>`;
}

function renderSteps() {
  const query = document.querySelector('#search').value.toLowerCase();
  const steps = data.steps.filter(s => (filter === 'all' || (filter === 'planned' ? !['complete', 'review'].includes(s.status) : s.status === filter)) && `${s.title} ${s.description} ${s.owner}`.toLowerCase().includes(query));
  document.querySelector('#step-list').innerHTML = steps.length ? steps.map(s => stepCard(s)).join('') : '<div class="empty"><strong>No matching steps.</strong><p>Try another filter or search.</p></div>';
}

function render() {
  const open = data.actions.filter(a => a.status === 'open' && a.owner === 'Parker');
  document.querySelector('#metrics').innerHTML = `<div class="metric"><span>Migration progress</span><div><strong>${data.counts.complete}<small> / ${data.counts.total}</small></strong><span class="metric-caption">steps complete</span></div><div class="progress-track" aria-label="${data.counts.complete} of 9 steps complete">${data.steps.map(s => `<span class="progress-segment ${esc(s.status)}"></span>`).join('')}</div></div><button class="metric metric-button" data-view="roadmap"><span>Ready for review</span><div><strong>${data.counts.review.toString().padStart(2, '0')}</strong><span class="metric-caption">pull requests <span aria-hidden="true">↗</span></span></div><p>Merged ≠ merely approved</p></button><button class="metric metric-button" data-view="decisions"><span>Needs Parker</span><div><strong>${open.length.toString().padStart(2, '0')}</strong><span class="metric-caption">open items <span aria-hidden="true">↗</span></span></div><p>Reviews, decisions & permissions</p></button><button class="metric metric-button" data-view="release"><span>Release readiness</span><div><strong class="gate-word">${data.ready ? 'Ready' : 'Gated'}</strong><span class="metric-caption">${data.gates.filter(g => g.status === 'complete').length} / 3 gates met <span aria-hidden="true">↗</span></span></div><p>No automatic cut-over</p></button>`;
  document.querySelector('#nav-actions').textContent = open.length;
  document.querySelector('#queue-count').textContent = open.length;
  const mini = data.steps.slice(0, 3);
  document.querySelector('#mini-roadmap').innerHTML = mini.map(s => stepCard(s, true)).join('') + `<button class="remaining-steps text-button" data-view="roadmap">+ 6 more steps · compatibility, delivery & validation →</button>`;
  document.querySelector('#mini-actions').innerHTML = (open.length ? open.slice(0, 4).map((a, i) => `<button class="mini-action" data-action="${esc(a.id)}"><span class="action-index">${String(i + 1).padStart(2, '0')}</span><span><span class="eyebrow">${esc(a.kind)}${a.pr ? ` · #${esc(a.pr)}` : ''}</span><strong>${esc(a.title)}</strong></span><span aria-hidden="true">→</span></button>`).join('') : '<div class="empty">No open items in the decision feed.</div>');
  document.querySelector('.focus-banner h2').textContent = data.counts.review ? 'Start with the reviews.' : 'Follow the next unfinished step.';
  document.querySelector('.focus-banner p').textContent = `${data.counts.review} steps in review. ${data.counts.total - data.counts.complete - data.counts.review} other steps remain before the migration is complete.`;
  document.querySelector('#action-list').innerHTML = data.actions.map((a, i) => `<article class="action-card" id="action-${esc(a.id)}"><div class="action-card-top"><span class="eyebrow">${String(i + 1).padStart(2, '0')} / ${esc(a.kind)}</span><span class="status">${a.status === 'open' ? `Needs ${esc(a.owner)}` : esc(a.status)}</span></div><h2>${esc(a.title)}</h2><p>${esc(a.detail)}</p><div class="action-bottom"><button class="text-button" data-step="${a.step}">Step ${String(a.step).padStart(2, '0')} →</button>${a.pr ? prLink(a.pr, 'Open review') : `<a class="text-link" href="${conversation}" target="_blank" rel="noreferrer">Answer in conversation ↗</a>`}</div></article>`).join('');
  document.querySelector('#release-summary').innerHTML = `<div class="release-symbol" aria-hidden="true">${data.ready ? '✓' : '⚑'}</div><div><div class="eyebrow">${data.ready ? 'GATES SATISFIED' : 'CUT-OVER IS GATED'}</div><h2>${data.ready ? 'Ready for an explicit release decision.' : 'Not ready to replace the 4.8 client.'}</h2><p>${data.ready ? 'All recorded gates and prerequisite steps are complete. Nothing is merged or released by this app.' : 'Complete the migration work, a full green QA pass, and design sign-off. Parker signs off the new client before cut-over.'}</p></div>`;
  document.querySelector('#gates').innerHTML = data.gates.map((g, i) => `<article class="gate-card"><span class="eyebrow">GATE ${String(i + 1).padStart(2, '0')}</span><h2>${esc(g.title)}</h2>${badge(g.status === 'complete' ? 'complete' : 'blocked')}<p>${esc(g.detail)}</p><div class="gate-owner">${esc(g.owner)}</div></article>`).join('');
  const date = data.feed.updatedAt ? new Date(data.feed.updatedAt).toLocaleString() : 'unknown';
  document.querySelector('#decision-freshness').textContent = `Decisions and release gates: ${data.sync.sharedFeed ? 'shared live feed' : 'baseline snapshot'} · last source update ${date}. ${data.sync.sharedFeed ? 'Updates appear automatically when the migration agent records them.' : 'Shared-feed setup is pending; these items do not automatically resolve from chat.'}`;
  document.querySelector('#source-label').textContent = `GitHub polls every 60s · decisions updated ${new Date(data.feed.updatedAt).toLocaleDateString()}`;
  const warnings = [];
  if (data.sync.error) warnings.push(data.sync.error);
  if (!data.sync.lastSuccess) warnings.push('GitHub has not synced yet. PR states are from the baseline snapshot.');
  if (data.sync.feedError) warnings.push('Decision feed is unavailable; displaying the baseline snapshot.');
  const notice = document.querySelector('#notice');
  notice.hidden = !warnings.length;
  notice.textContent = warnings.join(' ');
  document.querySelector('#sync-label').textContent = data.sync.error ? 'GitHub sync needs attention' : data.sync.lastSuccess ? `GitHub synced ${new Date(data.sync.lastSuccess).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}` : 'Waiting for GitHub';
  document.querySelector('#loading').hidden = true;
  document.querySelector('#content').hidden = false;
  renderSteps();
  const dialog = document.querySelector('#step-dialog');
  if (dialog.open) showStep(dialog.dataset.stepId);
}

function showStep(id) {
  const step = data.steps.find(s => s.id === Number(id));
  if (!step) return;
  const pr = step.pullRequest;
  const checks = pr?.statusCheckRollup || [];
  const failed = checks.filter(c => ['FAILURE', 'ERROR', 'TIMED_OUT', 'CANCELLED', 'ACTION_REQUIRED'].includes(c.conclusion || c.state)).length;
  const pending = checks.filter(c => (c.status && c.status !== 'COMPLETED') || ['PENDING', 'EXPECTED'].includes(c.state)).length;
  const uncertain = checks.filter(c => c.status === 'COMPLETED' && !['SUCCESS', 'NEUTRAL', 'SKIPPED'].includes(c.conclusion)).length;
  const checkText = !checks.length ? 'No CI results reported' : failed ? `${failed} failing check(s)` : pending ? `${pending} check(s) pending` : uncertain ? `${uncertain} check(s) need verification (stale or unknown)` : 'Reported checks passed / skipped';
  document.querySelector('#detail').innerHTML = `<div class="eyebrow">STEP ${String(step.id).padStart(2, '0')} / ${esc(step.phase)}</div><h2 id="detail-title">${esc(step.title)}</h2>${badge(step.status)}<p class="detail-description">${esc(step.description)}</p><h3>What done looks like</h3><p>${esc(step.evidence)}</p>${step.note ? `<div class="info-strip">${esc(step.note)}</div>` : ''}<h3>Depends on</h3><p>${step.depends.length ? step.depends.map(id => `${String(id).padStart(2, '0')} · ${esc(data.steps.find(s => s.id === id).title)}`).join('<br>') : 'No earlier migration step. This is the foundation.'}</p><h3>Who is involved</h3><p>${esc(step.owner)}</p>${pr ? `<div class="pr-detail"><span class="eyebrow">PULL REQUEST #${pr.number}</span><h3>${esc(pr.title)}</h3><p>${esc(pr.headRefName)} → ${esc(pr.baseRefName)}</p><p>${esc(checkText)} · ${esc(pr.reviewDecision || 'Review not decided')}</p>${prLink(pr.number, 'Open pull request & recordings')}</div>` : step.pr ? `<div class="info-strip">Live details unavailable. ${prLink(step.pr, 'Check the pull request')}</div>` : '<div class="info-strip">No tagged pull request yet. Future migration PRs appear automatically when their description includes “Migration-Step: N”.</div>'}`;
  const dialog = document.querySelector('#step-dialog');
  dialog.dataset.stepId = step.id;
  if (!dialog.open) dialog.showModal();
}

async function load() {
  if (fetching) return;
  fetching = true;
  const refresh = document.querySelector('#refresh');
  refresh.disabled = true;
  try {
    const response = await fetch('/api/status', { cache: 'no-store' });
    if (!response.ok) throw new Error('Status unavailable');
    data = await response.json();
    render();
  } catch {
    const notice = document.querySelector('#notice');
    notice.hidden = false;
    notice.textContent = 'Could not refresh the migration map. Showing any previously loaded data; retry with the refresh button.';
    document.querySelector('#loading').hidden = true;
    document.querySelector('#sync-label').textContent = 'Connection unavailable';
  } finally { fetching = false; refresh.disabled = false; }
}

document.addEventListener('click', event => {
  const viewButton = event.target.closest('[data-view]');
  if (viewButton) changeView(viewButton.dataset.view);
  const step = event.target.closest('[data-step]');
  if (step) showStep(step.dataset.step);
  const action = event.target.closest('[data-action]');
  if (action) { changeView('decisions'); document.getElementById(`action-${action.dataset.action}`)?.scrollIntoView({ block: 'center' }); }
  const filterButton = event.target.closest('[data-filter]');
  if (filterButton) {
    filter = filterButton.dataset.filter;
    document.querySelectorAll('[data-filter]').forEach(el => { el.classList.toggle('selected', el === filterButton); el.setAttribute('aria-pressed', String(el === filterButton)); });
    renderSteps();
  }
});
document.querySelector('#search').addEventListener('input', renderSteps);
document.querySelector('#refresh').addEventListener('click', load);
document.querySelector('.dialog-close').addEventListener('click', () => document.querySelector('#step-dialog').close());
changeView(location.hash.slice(1) || 'overview');
void load();
setInterval(() => { if (!document.hidden) void load(); }, 30000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) void load(); });
