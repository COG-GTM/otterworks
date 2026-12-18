export const steps = [
  { id: 1, title: 'Modernize the project', description: 'One SDK-style WPF project, targeting both .NET Framework 4.8 and .NET 10.', phase: 'Foundation', owner: 'Engineering → Parker', depends: [], pr: 1312, evidence: 'Build both targets. Compare the same register → create document → log out flow on Windows.' },
  { id: 2, title: 'Preserve connection errors', description: 'Keep the familiar backend-unreachable error text on .NET 10.', phase: 'Foundation', owner: 'Engineering → Parker', depends: [1], pr: 1313, evidence: 'Same unreachable-backend flow on 4.8 and .NET 10. PR #1313 is stacked on #1312.' },
  { id: 3, title: 'Align the other API errors', description: 'Match the remaining API error messages after the wording decision.', phase: 'Compatibility', owner: 'Engineering + Support', depends: [2], evidence: 'Confirm the wording with Parker; Support reviews changes to user-facing text.' },
  { id: 4, title: 'Verify saved-session compatibility', description: 'Resolve DPAPI packaging and prove session.dat works in both directions.', phase: 'Compatibility', owner: 'Engineering', depends: [1], evidence: 'Test 4.8 → .NET 10 and .NET 10 → 4.8 saved-session reuse. PR #1312 says DPAPI is in the shared framework; verify before adding any package.' },
  { id: 5, title: 'Package the new client', description: 'Use framework-dependent publishing. Do not publish as a single file.', phase: 'Delivery', owner: 'Engineering', depends: [4], evidence: 'Verify the published client starts on a Windows machine with the required runtime.' },
  { id: 6, title: 'Build both targets in Windows CI', description: 'Keep net48 and net10.0-windows building together.', phase: 'Delivery', owner: 'Engineering', depends: [1], evidence: 'A green Windows CI job that builds both targets. Keep 4.8 available until Parker signs off.' },
  { id: 7, title: 'Compare screens side by side', description: 'Review visual parity; get design approval before building visual changes.', phase: 'Validation', owner: 'Engineering + Design', depends: [3, 5], evidence: 'Record the same flows on Windows, before and after. Ask Priya for design sign-off; permission to contact her is not sign-off.' },
  { id: 8, title: 'Finish the build & run guide', description: 'Verify and finish README instructions for both client targets.', phase: 'Validation', owner: 'Engineering', depends: [5, 6], evidence: 'PR #1312 already adds initial build/run instructions. Verify publishing and final instructions rather than repeating that work.' },
  { id: 9, title: 'Cut over, only when ready', description: 'Full QA green, design signed off, and Parker approves the new client.', phase: 'Release', owner: 'QA + Design + Parker', depends: [7, 8], evidence: 'A full-client QA pass, not only recorded smoke flows. No automatic merge or cut-over.' },
];

export function prStatus(pr) {
  if (!pr) return 'planned';
  if (pr.state === 'MERGED') return 'complete';
  if (pr.state === 'CLOSED') return 'closed';
  if (pr.isDraft) return 'working';
  return 'review';
}

export function buildStatus(feed, prs, sync) {
  const mapped = new Map();
  for (const pr of prs) {
    const marker = pr.body?.match(/^Migration-Step:[ \t]*([1-9])[ \t]*\r?$/mi);
    const id = pr.number === 1312 ? 1 : pr.number === 1313 ? 2 : marker ? Number(marker[1]) : null;
    if (id && (!mapped.has(id) || pr.number > mapped.get(id).number)) mapped.set(id, pr);
  }
  const validStates = new Set(['planned', 'working', 'review', 'complete', 'blocked']);
  const result = steps.map(step => {
    const pr = mapped.get(step.id);
    const override = feed.stepOverrides?.[step.id];
    const publicPr = pr ? Object.fromEntries(['number', 'title', 'url', 'state', 'isDraft', 'baseRefName', 'headRefName', 'reviewDecision', 'statusCheckRollup', 'updatedAt'].map(key => [key, pr[key]])) : null;
    if (publicPr) publicPr.statusCheckRollup = (pr.statusCheckRollup || []).map(check => check ? { status: check.status, conclusion: check.conclusion, state: check.state } : { status: 'COMPLETED', conclusion: 'UNKNOWN' });
    return { ...step, status: pr ? prStatus(pr) : validStates.has(override?.status) ? override.status : 'planned', note: typeof override?.note === 'string' ? override.note : '', pullRequest: publicPr };
  });
  const gates = ['qa', 'design', 'parker'].map(id => {
    const matches = (feed.gates || []).filter(g => g.id === id);
    return matches.length === 1 ? { id, title: matches[0].title, owner: matches[0].owner, detail: matches[0].detail, status: matches[0].status === 'complete' && matches[0].detail.trim() ? 'complete' : 'pending' } : { id, title: `${id === 'qa' ? 'Full QA' : id === 'design' ? 'Design sign-off' : 'Cut-over approval'}`, status: 'pending', owner: 'Verification required', detail: 'Required gate is missing or duplicated in the source. Verify before release.' };
  });
  // Never infer QA/design sign-off from code state, reviews, or an approval to contact someone.
  const qaOwners = (feed.actions || []).filter(a => a.id === 'qa-owner');
  const ready = gates.length === 3 && gates.every(g => g.status === 'complete') && result.slice(0, 8).every(s => s.status === 'complete') && qaOwners.length === 1 && qaOwners[0].status === 'resolved';
  return {
    steps: result,
    actions: (feed.actions || []).map(action => {
      const pr = prs.find(p => p.number === action.pr);
      return { ...Object.fromEntries(['id', 'title', 'kind', 'owner', 'detail', 'step', 'pr'].map(key => [key, action[key]])), status: action.kind === 'Review' && pr?.state === 'MERGED' ? 'resolved' : action.status, prState: pr?.state };
    }),
    gates, ready, sync,
    feed: { updatedAt: feed.updatedAt, source: feed.source },
    counts: { complete: result.filter(s => s.status === 'complete').length, review: result.filter(s => s.status === 'review').length, total: result.length },
  };
}
