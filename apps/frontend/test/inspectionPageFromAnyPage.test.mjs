// Inspection reports is a page of its own (15 Dec 2026 pre-push check): opened from the Ops Brain home
// card or any page other than Maintenance, it had no rows and its Ask did nothing - its values were
// only merged while the Maintenance module was the last one opened.
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

test('the page has its Ask bar and rows whichever module was open before', () => {
  for (const module of [undefined, 'compliance', 'energy', 'ops']) {
    const c = new HoistraLogic({});
    c.setState({ signedIn: true, role: 'user', account: { id: 'u', role: 'admin', organization_id: 'o', email: 'a@b.c' }, view: 'insp', module });
    const v = c.renderVals();
    assert.equal(v.isInsp, true);
    assert.equal(typeof v.mxInspRun, 'function', 'Ask works after ' + module);
    assert.equal(typeof v.mxInspSet, 'function');
    assert.ok(Array.isArray(v.inspRows));
    clearTimeout(c._tt);
  }
});
