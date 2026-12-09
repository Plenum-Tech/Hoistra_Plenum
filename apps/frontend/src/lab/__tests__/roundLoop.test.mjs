// The round loop and the improvement memory on the Loop page (9 Dec 2026). The agent drafts a change, the regression
// run's questions are asked again with it, it is kept only when it is better, and the next draft reads what the test
// showed. The page steps the loop one request at a time, says what it may cost before it starts, and shows on every
// change what it was expected to fix, what its tests showed and what was tried for the same problem before.
import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { bundle, cleanBundles } from '../../tracelab/__tests__/esbuild-helper.mjs';

globalThis.window = globalThis.window || { location: { origin: 'http://test.local', pathname: '/lab/', search: '' }, history: { replaceState: () => {} } };
after(cleanBundles);
const React = (await import('react')).default;
const { renderToStaticMarkup } = await import('react-dom/server');
const LP = await bundle('../lab/Loop.jsx');
const html = (C, p) => renderToStaticMarkup(React.createElement(C, p || {}));

const START = { mode: 'lin-1', run: 'R52', rounds: 3, round: 1, phase: 'draft', questions: 4, usd_estimate: 2.4, asked: {}, log: [] };

test('the loop is stepped until the service says it is done, and every state is shown', async () => {
  const states = [
    { ...START, phase: 'ask', asked: {} },
    { ...START, phase: 'ask', asked: { 'R52-1': 't1' } },
    { ...START, phase: 'select', asked: { 'R52-1': 't1', 'R52-2': 't2' } },
    { ...START, phase: 'done', outcome: 'all_pass', best: { candidate: 'o-1' }, log: [{ round: 1, text: 'Kept.' }] },
  ];
  const sent = [];
  const api = { improveStep: async (s) => { sent.push(s); return { state: states[sent.length - 1] }; } };
  const shown = [];
  const done = await LP.improveLoop(api, START, (s) => shown.push(s.phase));
  assert.equal(done.outcome, 'all_pass');
  assert.equal(sent.length, 4, 'one request a step');
  assert.deepEqual(sent[1], states[0], 'the state the service returned is the state sent back');
  assert.deepEqual(shown, ['draft', 'ask', 'ask', 'select', 'done']);
});

test('a loop that stops answering does not spin for ever', async () => {
  let calls = 0;
  const api = { improveStep: async () => { calls += 1; return {}; } };
  assert.equal(await LP.improveLoop(api, START), null);
  assert.equal(calls, 1);
});

test('before it starts the page says what the loop will run on and what it may cost', () => {
  const said = LP.improveAsk(START);
  assert.ok(said.includes('Up to 3 rounds on R52') && said.includes('4 questions') && said.includes('$2.40'));
  assert.ok(said.includes('Nothing it drafts goes live'));
});

test('progress and the three endings are said in plain words', () => {
  assert.equal(LP.improveText({ ...START, phase: 'ask', asked: { a: 1 } }), 'Round 1 of 3: asking the questions again (1 of 4)');
  assert.ok(LP.improveText({ ...START, phase: 'draft', round: 2 }).startsWith('Round 2 of 3: the agent is drafting'));
  const best = LP.improveText({ phase: 'done', outcome: 'all_pass', best: { candidate: 'o' } });
  assert.ok(best.includes('Every question passes') && best.includes('nothing is live'));
  const none = LP.improveText({ phase: 'done', outcome: 'rounds_used', best: null });
  assert.ok(none.includes('rounds are used up') && none.includes('nothing was proposed'));
  assert.ok(LP.improveText({ phase: 'done', outcome: 'needs_code_change' }).includes('code change'));
});

const MODE = { lineage_id: 'lin-1', name: 'at_risk_list_dropped', rule: { code: 'S-13' }, questions: [],
  regression_runs: [{ run: 'R52', spec_rule: 'S-13', space: 'comp' }] };
const row = (extra) => html(LP.ModeRow, { mode: MODE, canTaxonomy: true, canCurate: true, onImprove() {}, onImproveGo() {},
  onImproveCancel() {}, onRerun() {}, onCompare() {}, ...extra });

test('the loop is offered only once the failure mode has a rule and a regression run', () => {
  assert.ok(row().includes('Agent: improve in rounds'));
  const noRun = html(LP.ModeRow, { mode: { ...MODE, regression_runs: [] }, canTaxonomy: true, canCurate: true, onImprove() {} });
  assert.match(noRun, /<button[^>]*disabled=""[^>]*>Agent: improve in rounds/);
  assert.ok(noRun.includes('Make the regression run first'));
  const reader = html(LP.ModeRow, { mode: MODE, canTaxonomy: false, canCurate: true, onImprove() {} });
  assert.ok(!reader.includes('Agent: improve in rounds'), 'only someone who may change the instructions');
});

test('the cost is confirmed before anything is asked, then the log of each round is shown', () => {
  const asking = row({ improving: { mode: 'lin-1', pending: START, state: null } });
  assert.ok(asking.includes('Up to 3 rounds on R52') && asking.includes('>Start<') && asking.includes('>Cancel<'));
  const running = row({ improving: { mode: 'lin-1', pending: null,
    state: { ...START, round: 2, phase: 'ask', asked: { x: 1 }, log: [{ round: 1, text: 'Not kept: no more questions pass than with the best so far.' }] } } });
  assert.ok(running.includes('Round 2 of 3: asking the questions again (1 of 4)'));
  assert.ok(running.includes('Round 1: Not kept: no more questions pass'));
  const other = row({ improving: { mode: 'lin-9', pending: START, state: null } });
  assert.ok(!other.includes('Up to 3 rounds'), 'another failure mode’s loop is not shown on this one');
});

const MEMORY = { problem: 'P1', name: 'The answering document caps every list at four.', predicted: ['R41-5', 'R41-6'],
  tests: [{ run: 'R52', passed: 1, total: 2, chat_model: 'gpt-6.1-terra', results: { 'R41-5': 'fixed', 'R41-6': 'still_failing' } }],
  earlier: [{ path: 'skills/compliance/answering.md', what: 'List every at-risk vendor.', accepted: false,
    tests: [{ run: 'R47', passed: 0, total: 2, chat_model: 'gpt-5.6-terra', results: { 'R41-5': 'still_failing', 'R41-6': 'still_failing' } }] }] };

test('a test is one line: the run, how many pass, the chat model, and what still fails', () => {
  assert.equal(LP.testLine(MEMORY.tests[0]), 'R52 · 1 of 2 pass · chat model gpt-6.1-terra · still failing: R41-6');
  assert.equal(LP.testLine({ run: 'skill-lab 0f0f0f0f', passed: null, total: null, results: {} }), 'skill-lab 0f0f0f0f');
});

test('the person deciding sees the problem, the prediction, the tests and the earlier attempts', () => {
  const out = html(LP.MemoryNote, { m: MEMORY });
  assert.ok(out.includes('Problem P1') && out.includes('caps every list at four'));
  assert.ok(out.includes('Expected to fix, said before any test: R41-5, R41-6'));
  assert.ok(out.includes('R52 · 1 of 2 pass · chat model gpt-6.1-terra · still failing: R41-6'));
  assert.ok(out.includes('1 earlier attempt at this problem') && out.includes('not accepted') && out.includes('gpt-5.6-terra'));
  assert.equal(html(LP.MemoryNote, { m: null }), '', 'a change made before the memory existed shows nothing');
  assert.ok(html(LP.MemoryNote, { m: { ...MEMORY, tests: [], earlier: [] } }).includes('Not tested yet.'));
});

test('the note is on a change at every stage: waiting, under test and live', () => {
  const c = (id) => ({ id, path: 'skills/compliance/answering.md', memory: MEMORY, companions: [], questions: [] });
  const out = html(LP.ChangesPanel, { changes: { proposed: [c('a')], testing: [c('b')], live: [c('c')] } });
  assert.equal(out.split('Improvement memory for this change').length - 1, 3);
});
