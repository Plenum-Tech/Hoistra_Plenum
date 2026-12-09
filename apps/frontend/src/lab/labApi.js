// labApi — the standalone app's requests (svc-trace-lab routes_labelling.py and routes_runs.py, under
// /api/trace-lab/lab). Every call goes through the shared request client, so the lab's own bearer and the refresh-once
// retry are applied the same way as on every other Trace Lab request. A call about one question names that question's
// company (`org`), which wins over any company kept in the browser: the platform team and the consultant see every
// company and act for the company of what they open.
import { apiFetch } from '../api/client.js';
import { BASE, PREFIX, orgParams } from '../tracelab/api.js';

const enc = encodeURIComponent;

function call(method, path, opts) {
  const o = opts || {};
  const query = Object.assign({}, orgParams(), o.query || {});
  if (o.org) query.organization_id = o.org;
  const rest = Object.assign({}, o);
  delete rest.org;
  return apiFetch(BASE, PREFIX + path, Object.assign({ method, timeoutMs: 20000 }, rest, { query }));
}

export const labApi = {
  me: () => call('GET', '/lab/me'),
  // Synthetic batches: the instances a batch can be generated for, the batch itself, and asking
  // a few of them for real. Generation calls no model; the run calls one per question, which is
  // why it waits minutes rather than seconds.
  companies: () => call('GET', '/lab/companies'),
  spaces: () => call('GET', '/scenarios/spaces'),
  generate: (body) => call('POST', '/scenarios/generate', { body, timeoutMs: 30000 }),
  // org: asking reads one company's records, so the company travels with the request.
  runScenarios: (body, org) => call('POST', '/scenarios/run', { body, org, timeoutMs: 600000 }),
  // What reviewers have left, drafted. `run` narrows it to one run; without it the draft
  // covers every run this company has annotated.
  // org: the platform team works in All companies and the draft is one company's (10 Nov 2026).
  learningDraft: (run, org) => call('GET', '/learning/draft', { query: run ? { run } : {}, org }),
  members: () => call('GET', '/lab/members'),
  member: (userId) => call('GET', '/lab/members/' + enc(userId)),
  decide: (userId, body) => call('PUT', '/lab/members/' + enc(userId), { body }),
  questions: (query) => call('GET', '/lab/questions', { query }),
  question: (key, turn) => call('GET', '/lab/questions/' + enc(key), { query: turn ? { turn } : {} }),
  turnLabels: (turnId, org) => call('GET', '/lab/turns/' + enc(turnId) + '/step-labels', { org }),
  saveLabel: (turnId, body, org) => call('PUT', '/lab/turns/' + enc(turnId) + '/step-labels', { body, org }),
  clearLabel: (turnId, lineageId, base, org) => call('DELETE', '/lab/turns/' + enc(turnId) + '/step-labels',
    { query: { lineage_id: lineageId, base }, org }),
  saveGroup: (turnId, body, org) => call('PUT', '/lab/turns/' + enc(turnId) + '/step-label-groups', { body, org }),
  clearGroup: (turnId, groupId, org) => call('DELETE', '/lab/turns/' + enc(turnId) + '/step-label-groups/' + enc(groupId),
    { org }),
  all: (query) => call('GET', '/lab/step-labels', { query }),
  csv: (query) => call('GET', '/lab/step-labels.csv', { query, raw: true, timeoutMs: 60000 }),

  // Runs (22 Oct 2026): R1, R2 ... and their questions R1-1, R1-2 ...
  runs: (query) => call('GET', '/lab/runs', { query }),
  run: (code) => call('GET', '/lab/runs/' + enc(code)),
  createRun: (body) => call('POST', '/lab/runs', { body }),
  // One Sync now for everything (14 Nov 2026): live questions, chat conversations, Codex sessions and runs; it can take a while.
  syncRuns: () => call('POST', '/lab/runs/sync', { timeoutMs: 300000 }),
  importRuns: (file, fields) => {
    const form = new FormData();
    form.append('file', file);
    Object.keys(fields || {}).forEach((k) => { if (fields[k]) form.append(k, fields[k]); });
    return call('POST', '/lab/runs/import', { form, timeoutMs: 120000 });
  },
  runQuestions: (code) => call('GET', '/lab/runs/' + enc(code) + '/questions'),
  // A sessions run's or a live day's conversations as session rows, and its questions not filed yet (14 Nov 2026).
  runSessions: (code, query) => call('GET', '/lab/runs/' + enc(code) + '/sessions', { query: query || {} }),
  runLabels: (code) => call('GET', '/lab/runs/' + enc(code) + '/labels'),
  // Labels for All runs (14 Nov 2026): every run the top bar lists, each with its own rows.
  allLabels: () => call('GET', '/lab/labels'),
  progress: (run) => call('GET', '/lab/progress', { query: run ? { run } : {} }),
  q: (code, turn) => call('GET', '/lab/q/' + enc(code), { query: turn ? { turn } : {} }),
  // The Trace tab (9 Nov 2026): the question's answer as Langfuse's tree of steps, read only when the tab opens.
  qTree: (code, turn) => call('GET', '/lab/q/' + enc(code) + '/tree', { query: turn ? { turn } : {} }),
  setExpected: (code, body) => call('PUT', '/lab/q/' + enc(code) + '/expected', { body }),
  // A turn's expected answer for the session page: a live question's draft from SPEC.md, or a person's (14 Nov 2026).
  turnExpected: (id) => call('GET', '/lab/turns/' + enc(id) + '/expected'),
  // Run again now: the answer key's values read afresh, read-only, nothing stored (16 Nov 2026). A records draft names the stored
  // query it reads again (`?index=N`, the first one is 0); the answer key names none.
  turnExpectedCheck: (id, index) => call('POST', '/lab/turns/' + enc(id) + '/expected/check', { query: index != null ? { index } : {} }),
  // The query editor (19 Nov 2026): the turn's records queries with Hoistra's map of the records, and a person's version of
  // one of them (its number, and the whole plan) read again beside the original. A plan the map refuses answers `bad_query`
  // with words to show; a person who may not run queries is refused. Reading several queries takes a while.
  turnExpectedQuery: (id) => call('GET', '/lab/turns/' + enc(id) + '/expected/query'),
  turnExpectedTry: (id, run) => call('POST', '/lab/turns/' + enc(id) + '/expected/query', { body: { index: run.index || 0, plan: run.plan }, timeoutMs: 60000 }),
  linkTrace: (code, turnId) => call('POST', '/lab/q/' + enc(code) + '/traces', { body: { turn_id: turnId } }),
  answerCandidates: (code, q) => call('GET', '/lab/q/' + enc(code) + '/candidates', { query: q ? { q } : {} }),
  setCell: (code, mode, value) => call('PUT', '/lab/q/' + enc(code) + '/cells', { body: { mode, value } }),
  modes: () => call('GET', '/lab/modes'),
  addMode: (body) => call('POST', '/lab/modes', { body }),
  editMode: (lineage, body) => call('PUT', '/lab/modes/' + enc(lineage), { body }),
  retireMode: (lineage) => call('DELETE', '/lab/modes/' + enc(lineage)),
  platformMembers: () => call('GET', '/lab/platform-members'),
  decidePlatformMember: (body) => call('PUT', '/lab/platform-members', { body }),

  // The correction loop (3 Nov 2026): traces -> notes -> failure modes -> SPEC.md -> correction -> regression -> rerun.
  // What a coding agent proposes waits here for a person's decision; the specification in force is the newest approved
  // version; a regression run of a failure mode is asked again after a correction and compared with what was answered.
  syncStatus: () => call('GET', '/lab/sync-status'),
  proposals: () => call('GET', '/lab/proposals'),
  decideProposal: (kind, id, body) => call('POST', '/lab/proposals/' + enc(kind) + '/' + enc(id), { body }),
  spec: () => call('GET', '/lab/spec'),
  specDraft: () => call('GET', '/lab/spec/draft'),
  proposeSpec: (body) => call('POST', '/lab/spec', { body }),
  specFile: () => call('GET', '/lab/spec.md', { raw: true, timeoutMs: 60000 }),
  corrections: (mode) => call('GET', '/lab/corrections', { query: mode ? { mode } : {} }),
  addCorrection: (body) => call('POST', '/lab/corrections', { body }),
  makeRegression: (lineage, body) => call('POST', '/lab/modes/' + enc(lineage) + '/regression', { body, timeoutMs: 60000 }),
  rerun: (code, body) => call('POST', '/lab/runs/' + enc(code) + '/rerun', { body, timeoutMs: 600000 }),
  compare: (code) => call('GET', '/lab/runs/' + enc(code) + '/compare', { timeoutMs: 60000 }),
  loop: () => call('GET', '/lab/loop'),

  // The agent, inside the Trace Lab container (Bala, 5 Nov 2026). It only proposes: failure modes and labels from
  // people's notes, and changes to the instruction documents for a mode with an approved rule. A person approves a
  // change (it goes under test: only reruns here read it), makes it live (every agent reads it, no rebuild), and
  // downloads the live documents for the commit once testing is complete.
  // run (R40): only the notes of the run the person has open.
  proposeFromNotes: (run) => call('POST', '/lab/agent/propose-from-notes', { query: run ? { run } : {}, timeoutMs: 120000 }),
  draftFix: (lineage) => call('POST', '/lab/modes/' + enc(lineage) + '/draft-fix', { timeoutMs: 120000 }),
  // One click: a confirmed failure mode's rule goes into SPEC.md as a new approved version, under test (6 Nov 2026).
  addRule: (lineage) => call('POST', '/lab/modes/' + enc(lineage) + '/rule', { timeoutMs: 60000 }),
  changes: () => call('GET', '/lab/changes'),
  // The round loop (9 Dec 2026): draft, test, keep only what is better, write it down, and go again. Start asks nothing
  // and says what the loop may cost; each step is one draft, one re-asked question or one selection, so no request
  // outlives the gateway. The state travels with the page.
  improveStart: (lineage, body) => call('POST', '/lab/modes/' + enc(lineage) + '/improve', { body, timeoutMs: 60000 }),
  improveStep: (state) => call('POST', '/lab/improve/step', { body: { state }, timeoutMs: 600000 }),
  approveChange: (id) => call('POST', '/lab/changes/' + enc(id) + '/approve'),
  rejectChange: (id) => call('POST', '/lab/changes/' + enc(id) + '/reject'),
  liveChange: (id) => call('POST', '/lab/changes/' + enc(id) + '/live'),
  exportChanges: () => call('GET', '/lab/changes/export.zip', { raw: true, timeoutMs: 60000 }),

  // The eval store (11 Nov 2026, task plan Workstream B), in Langfuse's words: sessions (a scenario asked once), their
  // traces (one per turn) and each trace's tree of spans and generations; the run tags sessions are filed under; and
  // the scenarios with the expected outcome each was written with. Sessions are read in from what the chat recorded.
  evalRunTags: () => call('GET', '/eval/run-tags'),
  evalNewRunTag: (body) => call('POST', '/eval/run-tags', { body }),
  evalIngest: (body) => call('POST', '/eval/ingest', { body: body || {}, timeoutMs: 120000 }),
  evalSessions: (query) => call('GET', '/eval/sessions', { query }),
  evalSession: (id) => call('GET', '/eval/sessions/' + enc(id)),
  evalTraceTree: (traceId) => call('GET', '/eval/traces/' + enc(traceId) + '/tree', { timeoutMs: 60000 }),
  // The answer as Hoistra showed it: its cards and layout from the chat's own record of the turn (16 Nov 2026).
  evalTraceAsShown: (traceId) => call('GET', '/eval/traces/' + enc(traceId) + '/as-shown'),
  evalScenarios: (query) => call('GET', '/eval/scenarios', { query }),
  evalImportScenarios: (file, dryRun) => {
    const form = new FormData();
    form.append('file', file);
    return call('POST', '/eval/scenarios/import', { form, query: dryRun ? { dry_run: 'true' } : {}, timeoutMs: 120000 });
  },
  evalExportScenarios: () => call('GET', '/eval/scenarios/export', { raw: true, timeoutMs: 60000 }),
  evalApproveScenarios: (ids) => call('POST', '/eval/scenarios/approve', { body: { scenario_ids: ids } }),
  // Pushing this machine's eval store to the development instance's Trace Lab database (DEV_DB_URL on the service).
  evalSyncStatus: () => call('GET', '/eval/sync'),
  evalSync: (body) => call('POST', '/eval/sync', { body: body || {}, timeoutMs: 600000 }),
  // The three levels (logic, ux, domain): one pass of the evaluators over a run tag, a person's score on a trace, and
  // two run tags compared. The specification, and generating scenarios for every area of it.
  evalEvaluate: (body) => call('POST', '/eval/evaluate', { body, timeoutMs: 600000 }),
  evalScoreTrace: (traceId, level, body) => call('PUT', '/eval/traces/' + enc(traceId) + '/scores/' + enc(level), { body }),
  // Notes and failure-mode labels on a session's trace (11 Nov 2026). Notes are saved with saveLabel / clearLabel above.
  evalTraceNotes: (traceId) => call('GET', '/eval/traces/' + enc(traceId) + '/notes'),
  evalTraceLabels: (traceId) => call('GET', '/eval/traces/' + enc(traceId) + '/labels'),
  evalSetTraceLabel: (traceId, mode, value) => call('PUT', '/eval/traces/' + enc(traceId) + '/labels/' + enc(mode), { body: { value } }),
  // A reviewer flags a turn's expected outcome as wrong (12 Nov 2026).
  evalTraceExpectedFlag: (traceId) => call('GET', '/eval/traces/' + enc(traceId) + '/expected-flag'),
  evalSetTraceExpectedFlag: (traceId, flagged, comment) => call('PUT', '/eval/traces/' + enc(traceId) + '/expected-flag', { body: { flagged, comment: comment || null } }),
  evalCompare: (base, head) => call('GET', '/eval/compare', { query: { base, head }, timeoutMs: 60000 }),
  evalSpec: () => call('GET', '/eval/spec'),
  evalReloadSpec: () => call('POST', '/eval/spec/reload'),
  evalGenerateScenarios: (body) => call('POST', '/eval/scenarios/generate', { body, timeoutMs: 120000 })
};
