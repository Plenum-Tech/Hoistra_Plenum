// documentsRegister — Manage documents: the rows, the actions, personal uploads flagged.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { dmVals, documentsRegisterMethods, INDEX_WAIT_MS } from '../src/logic/documentsRegister.js';
import { documentsApi } from '../src/api/documents.js';

const TYPES = [{ key: 'staff_list', label: 'Staff / operatives list', group: 'People on site', personal: false },
  { key: 'visa', label: 'Visa', group: 'People on site', personal: true }, { key: 'other', label: 'Other', group: 'Other', personal: false }];

test('the dialog lists every document with how it reached the building, and personal uploads are flagged', () => {
  const calls = [];
  const c = {
    state: { dmBuildingId: 'b1', dmBuildingName: 'Bishopsgate Tower', dmCanManage: true, dmTypes: TYPES, dmUploadType: 'visa',
      dmRows: [{ document_id: 'd1', title: 'Access list', type: 'staff_list', personal: false, indexed: false, how: 'linked here' },
               { document_id: 'd2', title: 'Visa — A. Khan', type: 'visa', personal: true, indexed: false, how: 'filed here' }],
      bldLive: [{ buildingId: 'b1', name: 'Bishopsgate Tower' }, { buildingId: 'b2', name: 'Harbour Point', code: 'B-101' }],
      dmLinkTo: { d1: 'b2' } },
    dmSetType: (...a) => calls.push(['type', ...a]), dmLink: (...a) => calls.push(['link', ...a]),
    dmUnlink: (...a) => calls.push(['unlink', ...a]), dmIndex: (...a) => calls.push(['index', ...a]),
    dmSetPersonal: (...a) => calls.push(['personal', ...a])
  };
  const v = dmVals(c);
  assert.equal(v.dmShow, true);
  assert.equal(v.dmUploadPersonal, true, 'a visa upload is filed personal');
  assert.deepEqual(v.dmOthers, [{ id: 'b2', name: 'Harbour Point · B-101' }], 'link targets exclude this building');
  assert.equal(v.dmRows[0].linkedHere, true);
  v.dmRows[0].link(); v.dmRows[0].unlink(); v.dmRows[0].index(); v.dmRows[1].togglePersonal();
  v.dmRows[0].setType({ target: { value: 'other' } });
  assert.deepEqual(calls, [['link', 'd1', 'b2'], ['unlink', 'd1'], ['index', 'd1'], ['personal', 'd2', false], ['type', 'd1', 'other']]);
});

// Index now — 7 Dec 2026: a click showed nothing near the row (the message line sits at the top
// of a scrolled dialog) and the button came straight back while indexing ran in the background,
// so one EICR was sent four times. Now: one send per document, "indexing…" until searchable.

function fakeDialog(rows) {
  const c = Object.assign({}, documentsRegisterMethods);
  c.state = { dmBuildingId: 'b1', dmCanManage: true, dmTypes: TYPES, dmRows: rows };
  c.setState = (u) => { c.state = Object.assign({}, c.state, typeof u === 'function' ? u(c.state) : u); };
  return c;
}

test('Index now sends once, shows "indexing…" until the list reads searchable, then says so on the row', async () => {
  const rows = [{ document_id: 'd1', title: 'EICR', type: 'other', personal: false, indexed: false, how: 'filed here' }];
  const c = fakeDialog(rows);
  let sends = 0; let listed = rows;
  const keep = { indexNow: documentsApi.indexNow, list: documentsApi.list };
  documentsApi.indexNow = async () => { sends += 1; return { ok: true, queued: true }; };
  documentsApi.list = async () => ({ documents: listed, can_manage: true, types: TYPES });
  try {
    const first = c.dmIndex('d1');
    assert.equal(dmVals(c).dmRows[0].busy, true, 'the row is busy while the request is out');
    c.dmIndex('d1');                       // a second click while sending does nothing
    await first;
    await new Promise((r) => setImmediate(r));
    let row = dmVals(c).dmRows[0];
    assert.equal(sends, 1);
    assert.equal(row.busy, false);
    assert.equal(row.indexing, true, 'shown as indexing, not as a button to press again');
    assert.match(row.msg, /Sent for indexing/);
    await c.dmIndex('d1');                 // pressed again while indexing: still one send
    assert.equal(sends, 1);
    listed = [Object.assign({}, rows[0], { indexed: true })];
    await c.dmLoad();
    row = dmVals(c).dmRows[0];
    assert.equal(row.indexing, false);
    assert.equal(row.msg, 'Now searchable.');
  } finally {
    Object.assign(documentsApi, keep);
    c.dmClose();
  }
});

test('a send that fails says why on its own row and the button comes back', async () => {
  const c = fakeDialog([{ document_id: 'd1', title: 'EICR', personal: false, indexed: false, how: 'filed here' }]);
  const keep = documentsApi.indexNow;
  documentsApi.indexNow = async () => { throw new Error('The stored original could not be read.'); };
  try {
    await c.dmIndex('d1');
    const row = dmVals(c).dmRows[0];
    assert.equal(row.busy, false);
    assert.equal(row.indexing, false);
    assert.equal(row.msgTone, 'risk');
    assert.match(row.msg, /could not be read/);
  } finally { documentsApi.indexNow = keep; }
});

test('indexing that never lands gives the button back after the wait, with a note', () => {
  const c = fakeDialog([]);
  c.state.dmIndexing = { d1: Date.now() - INDEX_WAIT_MS - 1 };
  c.dmSettleIndexing([{ document_id: 'd1', indexed: false }]);
  assert.deepEqual(c.state.dmIndexing, {});
  assert.equal(c.state.dmRowMsg.d1.tone, 'warn');
  c.dmClose();
});

test('a document the server says is still being read shows "indexing…" after a reload, and the list keeps checking', async () => {
  const c = fakeDialog(null);
  const keep = documentsApi.list;
  documentsApi.list = async () => ({ can_manage: true, types: TYPES,
    documents: [{ document_id: 'd1', title: 'EICR', personal: false, indexed: false, indexing: true, how: 'filed here' }] });
  try {
    await c.dmLoad('b1');
    assert.equal(dmVals(c).dmRows[0].indexing, true, 'no Index now button while doc-rag still has it');
    assert.ok(c._dmPollTimer, 'the list is read again shortly');
  } finally { documentsApi.list = keep; c.dmClose(); }
  assert.equal(c._dmPollTimer, null, 'closing the dialog stops the checks');
});

test('a press the server answers "already being indexed" still shows indexing, not the button', async () => {
  const c = fakeDialog([{ document_id: 'd1', title: 'EICR', personal: false, indexed: false, how: 'filed here' }]);
  const keep = { indexNow: documentsApi.indexNow, list: documentsApi.list };
  documentsApi.indexNow = async () => ({ ok: true, queued: true, already_queued: true });
  documentsApi.list = async () => ({ documents: c.state.dmRows, can_manage: true, types: TYPES });
  try {
    await c.dmIndex('d1');
    const row = dmVals(c).dmRows[0];
    assert.equal(row.indexing, true);
    assert.match(row.msg, /Already being indexed/);
  } finally { Object.assign(documentsApi, keep); c.dmClose(); }
});
