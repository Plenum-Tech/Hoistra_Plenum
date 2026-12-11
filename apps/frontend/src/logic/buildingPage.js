// buildingPage — a building opens on a page of its own (Hussain, 10 Dec 2026).
//
// The Buildings list used to open a building as a section under its row. Now a click opens
// ?page=building&id=<code> (routing.js): the graph counts, what the building costs and its
// property records, full width. The browser's Back returns to the list; the page's own Back
// link does the same when the list is behind it, and goes to the list when the page was opened
// from a link (Back would otherwise leave the app).
//
// The building is found by its code among the company's buildings, the same rows the list
// shows (buildingsLive.js), and shaped by the same bldRow - so the page and the list cannot
// disagree. A code the company does not hold says so; it never falls back to another building.

function browserHistory() {
  try { return typeof window !== 'undefined' && window && window.history ? window.history : null; } catch (e) { return null; }
}

export const buildingPageMethods = {
  bgOpenPage(b) {
    if (!b) return;
    this._bdFromList = this.state.view === 'buildings';
    this.setState({ view: 'bld', buildingKey: b.idText || b.id, detail: null, paletteOpen: false, queueOpen: false });
    this._bdAsked = b.id;
    this.bgLoad(b.id);
    this.bpLoad(b.id);
  },

  bdBack() {
    const h = browserHistory();
    if (this._bdFromList && h && typeof h.back === 'function') {
      this._bdFromList = false;
      h.back();
      return;
    }
    this._bdFromList = false;
    this.setState({ view: 'buildings' });
  },

  bdVals() {
    const s = this.state;
    const bdBack = () => this.bdBack();
    const bgOpenPage = (b) => this.bgOpenPage(b);
    if (s.view !== 'bld' || !s.buildingKey) return { bdPage: null, bdBack, bgOpenPage };
    const key = String(s.buildingKey);
    const raw = this.bldData().find((r) => String(r.code || r.id) === key) || null;
    if (!raw) {
      const reading = s.bldLoading || !this.bldIsLive();
      return { bdPage: { b: null, key, note: reading ? 'Reading the buildings…' : 'No building ' + key + ' in this company.' }, bdBack, bgOpenPage };
    }
    const b = this.bldRow(raw);
    // Opened from a link or a reload: nothing has read its records yet.
    if (this._bdAsked !== b.id) {
      this._bdAsked = b.id;
      Promise.resolve().then(() => { this.bgLoad(b.id); this.bpLoad(b.id); });
    }
    return { bdPage: { b, key, note: '' }, bdBack, bgOpenPage };
  }
};
