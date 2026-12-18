// Home restructure (14 Dec 2026, from the Hoistra v2 prototype's change list):
//
//   · Hoist Score is one large score: no per-source breakdown, no autonomy band.
//   · Exposure at risk: money the regulation packs in scope would levy if nothing changes. Only
//     NYC LL97 prices a penalty (GET /api/energy/ratings?scheme=ll97); no position is "—" with
//     the reason, never a zero nobody computed. Shown in the reporting currency.
//   · Decisions owed to you: every open decision, Critical's ten and the rest.
//   · The Hoist Crons block is gone from Home (a failed cron reaches Critical through
//     platformNotices.js); P&L and Platform value keep their figures, Platform value as one number.
//
// The real controller in Node, and Home.jsx bundled with esbuild (as Vite would) and rendered.
import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { writeFileSync, rmSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { shapeLiveHome } = await import('../src/logic/homeLive.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const ll97 = (over) => Object.assign({
  id: 'r1', building_id: 'b1', scheme: 'll97', status: 'over', months_of_data: 12,
  detail: { penalty_usd: 129570, building_name: 'Westpark Plaza' }
}, over || {});

// ── the shape ──────────────────────────────────────────────────────────────

test('Exposure is not answered until the LL97 read answers', () => {
  assert.equal(shapeLiveHome({ raw: {} }).exposure.answered, false);
});

test('no LL97 position on record: a dash and the reason, never £0', () => {
  const e = shapeLiveHome({ raw: { ll97: { ratings: [] } } }).exposure;
  assert.equal(e.answered, true);
  assert.equal(e.total, '—');
  assert.match(e.note, /only NYC LL97/);
  // A position on fewer months than the Energy page's tile needs does not count either.
  assert.equal(shapeLiveHome({ raw: { ll97: { ratings: [ll97({ months_of_data: 2 })] } } }).exposure.total, '—');
});

test('LL97 penalties are summed and put into pounds; within the cap is a derived £0', () => {
  const e = shapeLiveHome({ raw: { ll97: { ratings: [
    ll97(), ll97({ id: 'r2', building_id: 'b2', status: 'within', detail: { penalty_usd: 0 } })
  ] } } }).exposure;
  assert.equal(e.total, '£100k', '$129,570 at 1.2957 to the pound (ECB, 11 Dec 2026)');
  assert.equal(e.over, 1);
  assert.equal(e.note, 'NYC LL97 · 1 of 2 buildings over the emissions cap');
  const ok = shapeLiveHome({ raw: { ll97: { ratings: [ll97({ status: 'within', detail: { penalty_usd: 0 } })] } } }).exposure;
  assert.equal(ok.total, '£0');
  assert.equal(ok.note, 'NYC LL97 · 1 building within the emissions cap');
});

// ── the controller ─────────────────────────────────────────────────────────

const ctl = () => { const c = new HoistraLogic({}); return c; };
const done = (c) => { clearInterval(c._orchTick); clearTimeout(c._tt); clearTimeout(c._homeRetry); clearTimeout(c._ccRetry); clearTimeout(c._qTimer); };

test('Home values: Exposure follows the reporting currency; Decisions owed counts the queue', () => {
  const c = ctl();
  let v = c.renderVals();
  assert.equal(v.expTotal, '—');
  assert.equal(v.owedN, '—');
  c.setState({ homeRaw: { ll97: { ratings: [ll97()] }, approvals: { items: [] } } });
  v = c.renderVals();
  assert.equal(v.expTotal, '£100k');
  assert.equal(v.owedN, '0');
  c.setState({ currency: 'USD' });
  assert.equal(c.renderVals().expTotal, '$129.6k', 'back in dollars through the same rate');
  done(c);
});

test('the score ring fills to the score and is empty without one', () => {
  const c = ctl();
  assert.equal(c.renderVals().hoistScoreDash, '0.0 999');
  // Four domains at 50% each: the score is their mean, 50, and the ring is half drawn.
  const dom = (key) => ({ key, covered: 1, of: 2, pct: 50 });
  c.setState({ homeRaw: { coverage: { buildings: 2, domains: ['contracts', 'assets', 'energy', 'compliance'].map(dom) } } });
  const v = c.renderVals();
  assert.equal(v.hoistScore.value, '50');
  assert.equal(v.hoistScoreDash, '157.1 999');
  done(c);
});

// ── Home.jsx ───────────────────────────────────────────────────────────────

const here = path.dirname(fileURLToPath(import.meta.url));
const out = path.join(here, '.home-restructure.bundle.mjs');
const res = await build({
  stdin: { contents: "export { default as Home } from '../src/screens/Home.jsx';", resolveDir: here, loader: 'js' },
  bundle: true, write: false, format: 'esm', platform: 'node', jsx: 'automatic',
  external: ['react', 'react/*', 'react-dom', 'react-dom/*'], loader: { '.css': 'empty' }, logLevel: 'silent'
});
writeFileSync(out, res.outputFiles[0].text);
after(() => rmSync(out, { force: true }));
const { Home } = await import(pathToFileURL(out).href);
const React = (await import('react')).default;
const { renderToStaticMarkup } = await import('react-dom/server');

test('Home draws the five cards, one large score, and no Hoist Crons block', () => {
  const c = ctl();
  c.setState({ homeRaw: { ll97: { ratings: [ll97()] }, approvals: { items: [] } } });
  const html = renderToStaticMarkup(React.createElement(Home, { vals: c.renderVals() }));
  for (const t of ['Hoist Score', 'Exposure at risk', 'Decisions owed to you', 'Portfolio P&amp;L', 'Platform value'])
    assert.ok(html.includes(t), t + ' is missing');
  assert.ok(!html.includes('Hoist Crons'), 'the crons block is gone');
  assert.ok(!/Supervised|Delegated|autonomy/i.test(html), 'no autonomy band');
  assert.ok(!html.includes('Meter consent'), 'no per-source breakdown');
  assert.ok(html.includes('£100k'));
  assert.ok(html.includes('Ask. Run. Anything.'), 'the question box stays below');
  done(c);
});
