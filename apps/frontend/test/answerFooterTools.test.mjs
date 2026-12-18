// The footer under an answer lists the tools that read or did something, not the server's
// presentation records (15 Dec 2026: an invoice answer was footed "task · compliance_pipeline").
import { test } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { shownTools } = await import('../src/logic/renderVals.js');

test('the card panel, structured answer, plan and view are not listed; the tools are, once each', () => {
  // "task" is the hand-off to a sub-agent: a reply footed "task" named nothing (15 Dec 2026).
  assert.deepEqual(shownTools(['task', 'compliance_pipeline']), []);
  assert.deepEqual(shownTools(['task', 'answer_from_records', 'write_todos', 'select_skill']), ['answer_from_records']);
  assert.deepEqual(shownTools(['list_energy_anomalies', 'compliance_pipeline', 'compliance_response', 'planner', 'openui_view', 'phase2_engine:energy_intelligence', 'list_energy_anomalies']),
    ['list_energy_anomalies', 'phase2_engine:energy_intelligence']);
  assert.deepEqual(shownTools(['compliance_pipeline']), []);
  assert.deepEqual(shownTools(undefined), []);
});
