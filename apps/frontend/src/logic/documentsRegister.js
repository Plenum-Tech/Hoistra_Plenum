// Manage documents — a building's documents in one dialog (api/documents.js).
//
// Every document on the building however it reached it (filed here, linked here, cited by a
// record on it), and what an admin does to one: set its type, mark it personal, link it to
// another building or take that link off, make its text searchable ("Index now"), and upload
// a new one with its type chosen. An identity paper (visa, Emirates ID, passport, labour card)
// is personal: filed and listed for admins, never indexed for search, numbers masked.
import { documentsApi } from '../api/documents.js';
import { isStaleScope } from '../api/client.js';

const errText = (e) => (e && e.message) || String(e);
const withoutKey = (o, k) => { const n = Object.assign({}, o); delete n[k]; return n; };
export const INDEX_POLL_MS = 8000;
// Matches the server's window: past it a copy still reading has stalled, and both offer Index now again.
export const INDEX_WAIT_MS = 10 * 60 * 1000;

export const documentsRegisterMethods = {
  dmOpen(buildingId, buildingName) {
    // dmIndexing is kept on purpose: a document sent for indexing stays "indexing…" if the
    // dialog is closed and opened again, so its button does not come back to be pressed twice.
    this.setState({ dmBuildingId: buildingId, dmBuildingName: buildingName || '', dmRows: null, dmErr: '', dmMsg: '',
      dmBusy: null, dmRowBusy: {}, dmRowMsg: {}, dmUploadFile: null, dmUploadType: 'other' });
    this.dmLoad(buildingId);
  },
  dmClose() {
    if (this._dmPollTimer) { clearTimeout(this._dmPollTimer); this._dmPollTimer = null; }
    this.setState({ dmBuildingId: null, dmRows: null });
  },

  async dmLoad(buildingId) {
    const id = buildingId || this.state.dmBuildingId;
    if (!id) return;
    try {
      const out = await documentsApi.list(id);
      if (this.state.dmBuildingId !== id) return;
      const rows = (out && out.documents) || [];
      this.setState({ dmRows: rows, dmTypes: (out && out.types) || this.state.dmTypes || [],
        dmCanManage: !!(out && out.can_manage), dmHidden: (out && out.personal_hidden) || 0, dmErr: '' });
      this.dmSettleIndexing(rows);
    } catch (e) {
      if (!isStaleScope(e)) this.setState({ dmErr: 'The documents could not be read: ' + errText(e), dmRows: [] });
    }
  },

  // One row's action. The row shows its own progress and its own result, next to the document:
  // the dialog's message line sits at the top, out of sight once the list is scrolled, and a
  // click that showed nothing got clicked again (7 Dec 2026: one EICR indexed four times).
  async dmAct(docId, label, fn, after) {
    if ((this.state.dmRowBusy || {})[docId]) return;
    this.setState((p) => ({ dmRowBusy: Object.assign({}, p.dmRowBusy, { [docId]: true }),
      dmRowMsg: withoutKey(p.dmRowMsg, docId) }));
    try {
      const out = await fn();
      this.setState((p) => ({ dmRowBusy: withoutKey(p.dmRowBusy, docId),
        dmRowMsg: Object.assign({}, p.dmRowMsg, { [docId]: { text: label(out), tone: 'ok' } }) }));
      if (after) after(out);
      this.dmLoad();
    } catch (e) {
      this.setState((p) => Object.assign({ dmRowBusy: withoutKey(p.dmRowBusy, docId) }, isStaleScope(e) ? {}
        : { dmRowMsg: Object.assign({}, p.dmRowMsg, { [docId]: { text: 'Not done: ' + errText(e), tone: 'risk' } }) }));
    }
  },
  dmSetType(docId, docType) {
    return this.dmAct(docId, (o) => 'Type set to ' + String((o && o.type) || docType).replace(/_/g, ' ') +
      ((o && o.sensitivity) === 'personal' ? ' — kept personal.' : '.'), () => documentsApi.classify(docId, { doc_type: docType }));
  },
  dmSetPersonal(docId, personal) {
    return this.dmAct(docId, (o) => ((o && o.sensitivity) === 'personal' ? 'Marked personal: out of search, admins only.' : 'Marked standard.'),
      () => documentsApi.classify(docId, { personal: !!personal }));
  },
  dmLink(docId, targetBuildingId) {
    if (!targetBuildingId) return this.setState({ dmMsg: 'Choose the building to link it to.' });
    return this.dmAct(docId, (o) => (o && o.created === false ? 'Already linked there.' : 'Linked to the other building.'),
      () => documentsApi.link(docId, targetBuildingId));
  },
  dmUnlink(docId) {
    return this.dmAct(docId, (o) => ((o && o.removed) ? 'Link removed.' : 'It was not linked here.'),
      () => documentsApi.unlink(docId, this.state.dmBuildingId));
  },
  // Indexing runs in the background after the request returns, so the list still reads "not
  // indexed" for a minute or two. Until it reads searchable the row shows "indexing…" instead of
  // the button, and the list is re-read every few seconds to pick the change up.
  dmIndex(docId) {
    if ((this.state.dmIndexing || {})[docId]) return undefined;
    return this.dmAct(docId,
      (o) => (o && o.already_indexed ? 'Already searchable.'
        : o && o.already_queued ? 'Already being indexed. Searchable in a minute or two.'
        : 'Sent for indexing. Searchable in a minute or two.'),
      () => documentsApi.indexNow(docId),
      (o) => {
        if (o && o.already_indexed) return;
        this.setState((p) => ({ dmIndexing: Object.assign({}, p.dmIndexing, { [docId]: Date.now() }) }));
      });
  },
  // The server also says which documents doc-rag is still reading (`indexing`), so a reload or
  // another tab shows them too; the list keeps being re-read while any is.
  dmSettleIndexing(rows) {
    const pending = this.state.dmIndexing || {};
    const ids = Object.keys(pending);
    const byId = new Map((rows || []).map((r) => [r.document_id, r]));
    const serverBusy = (rows || []).some((r) => r && r.indexing && !r.indexed);
    const now = Date.now();
    const done = {}; const msgs = {};
    for (const id of ids) {
      const row = byId.get(id);
      if (row && row.indexed) { done[id] = true; msgs[id] = { text: 'Now searchable.', tone: 'ok' }; }
      else if (now - pending[id] > INDEX_WAIT_MS) {
        done[id] = true;
        if (row) msgs[id] = { text: 'Still not searchable after 10 minutes: the reader may have stalled. Try Index now again.', tone: 'warn' };
      }
    }
    const left = ids.filter((id) => !done[id]);
    if (Object.keys(done).length) {
      this.setState((p) => {
        const next = Object.assign({}, p.dmIndexing);
        for (const id of Object.keys(done)) delete next[id];
        return { dmIndexing: next, dmRowMsg: Object.assign({}, p.dmRowMsg, msgs) };
      });
    }
    // Re-read only while a pending document is on the list in view.
    if ((serverBusy || left.some((id) => byId.has(id))) && !this._dmPollTimer) {
      this._dmPollTimer = setTimeout(() => {
        this._dmPollTimer = null;
        if (this.state.dmBuildingId) this.dmLoad();
      }, INDEX_POLL_MS);
    }
  },
  dmSetLinkTarget(docId, value) { this.setState((p) => ({ dmLinkTo: Object.assign({}, p.dmLinkTo || {}, { [docId]: value }) })); },
  dmPickFile(e) { this.setState({ dmUploadFile: (e && e.target && e.target.files && e.target.files[0]) || null, dmMsg: '' }); },
  dmSetUploadType(e) { this.setState({ dmUploadType: e.target.value }); },
  async dmUpload() {
    const s = this.state;
    if (!s.dmUploadFile) return this.setState({ dmMsg: 'Choose a file first.' });
    if (s.dmBusy) return;
    this.setState({ dmBusy: 'upload', dmMsg: '' });
    try {
      const r = await documentsApi.upload(s.dmUploadFile, s.dmBuildingId, s.dmUploadType || 'other');
      this.setState({ dmBusy: null, dmUploadFile: null,
        dmMsg: (r && r.success === false) ? 'Not filed: ' + (r.error || 'no reason given') : (r && r.answer) || 'Filed.' });
      this.dmLoad();
    } catch (e) {
      if (!isStaleScope(e)) this.setState({ dmBusy: null, dmMsg: 'Not filed: ' + errText(e) });
    }
  },

  dmVals() { return dmVals(this); }
};

export function dmVals(c) {
  const s = c.state;
  const types = s.dmTypes || [];
  const label = (k) => (types.find((t) => t.key === k) || {}).label || (k ? String(k).replace(/_/g, ' ') : 'Unclassified');
  const others = (s.bldLive || []).filter((b) => b && b.buildingId && b.buildingId !== s.dmBuildingId)
    .map((b) => ({ id: b.buildingId, name: b.name + (b.code ? ' · ' + b.code : '') }));
  const rows = (s.dmRows || []).map((d) => ({
    id: d.document_id, title: d.title || d.file || 'Untitled', type: d.type || '', typeLabel: d.type_label || label(d.type),
    personal: !!d.personal, indexed: !!d.indexed, how: d.how, added: d.added ? String(d.added).slice(0, 10) : '',
    linkedHere: d.how === 'linked here', busy: !!(s.dmRowBusy || {})[d.document_id],
    indexing: !d.indexed && (!!d.indexing || !!(s.dmIndexing || {})[d.document_id]),
    msg: ((s.dmRowMsg || {})[d.document_id] || {}).text || '',
    msgTone: ((s.dmRowMsg || {})[d.document_id] || {}).tone || 'ok',
    setType: (e) => c.dmSetType(d.document_id, e.target.value),
    togglePersonal: () => c.dmSetPersonal(d.document_id, !d.personal),
    linkTo: (s.dmLinkTo || {})[d.document_id] || '',
    setLinkTo: (e) => c.dmSetLinkTarget(d.document_id, e.target.value),
    link: () => c.dmLink(d.document_id, (s.dmLinkTo || {})[d.document_id]),
    unlink: () => c.dmUnlink(d.document_id),
    index: () => c.dmIndex(d.document_id)
  }));
  return {
    dmShow: !!s.dmBuildingId,
    dmBuildingName: s.dmBuildingName || '',
    dmLoading: !!s.dmBuildingId && s.dmRows === null,
    dmErr: s.dmErr || '', dmMsg: s.dmMsg || '',
    dmCanManage: !!s.dmCanManage,
    dmHidden: s.dmHidden || 0,
    dmRows: rows,
    dmTypes: types,
    dmOthers: others,
    dmClose: () => c.dmClose(),
    dmUploadType: s.dmUploadType || 'other',
    dmUploadPersonal: !!(types.find((t) => t.key === (s.dmUploadType || 'other')) || {}).personal,
    dmUploadName: (s.dmUploadFile && s.dmUploadFile.name) || '',
    dmPickFile: (e) => c.dmPickFile(e),
    dmSetUploadType: (e) => c.dmSetUploadType(e),
    dmUpload: () => c.dmUpload(),
    dmUploading: s.dmBusy === 'upload'
  };
}
