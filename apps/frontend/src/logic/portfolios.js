// portfolios — the company's portfolios, for the scope bar and the administrator's manager
// (15 Dec 2026). The records are svc-operations-intelligence's (GET/POST/PATCH/DELETE
// /api/portfolios, PUT /api/portfolios/{id}/buildings); this file only reads and writes them.
//
// The list is read once per company and again after any change. A portfolio kept on the bar from
// an earlier visit that no longer exists goes back to "All portfolios", so the reads are never
// narrowed by something that is gone. `configured: false` means the database has no portfolio
// columns yet: nothing is listed, and the manager says why instead of offering a form.
//
// The manager (components/shell/PortfolioManager.jsx) lists the portfolios; a portfolio is created
// or edited with its name, owner and reporting currency, and its buildings are ticked from the
// company's own. Nothing is said to be saved until the service says so.
import { opsApi } from '../api/opsIntelligence.js';
import { isStaleScope } from '../api/client.js';
import { FX } from './constants.js';

const CURRENCIES = ['', 'GBP', 'USD', 'EUR', 'AED', 'SGD'];

export const portfoliosMethods = {
  pfFind(id) {
    const pf = this.state.pfList;
    return pf && pf.configured ? (pf.portfolios || []).find((x) => x.id === id) || null : null;
  },

  // Once per company, unless forced (after a change). Never two reads at once.
  async portfoliosLoad(force) {
    const st = this.state;
    const org = String(st.viewOrgId || (st.account && st.account.organization_id) || '');
    if (!st.signedIn || (!force && this._pfOrg === org) || this._pfBusy) return;
    this._pfOrg = org;
    this._pfBusy = true;
    let again = false;
    try {
      const res = await opsApi.portfolios();
      const list = { configured: !!(res && res.configured), portfolios: (res && res.portfolios) || [],
        can_manage: !!(res && res.can_manage), unassigned: res ? res.unassigned : null, error: '' };
      this._pfTries = 0;
      this.setState({ pfList: list });
      const cur = this.state.scPortfolio;
      if (cur && cur !== 'all' && !list.portfolios.some((x) => x.id === cur)) this.scopeSave({ scPortfolio: 'all' });
    } catch (e) {
      // Not this company's answer any more: a scope or company change disowned the read
      // (api/client.js). The list does not depend on the bar, so it is simply read again - it
      // used to stay "could not be read" for the rest of the visit (15 Dec 2026).
      this._pfOrg = undefined;
      if (isStaleScope(e)) {
        // Never said as a failure (15 Dec 2026: the list still read "could not be read (the company
        // changed while this request was waiting to be sent)"). Sign-in, the company in view and the
        // bar each disown reads queued behind the page's own, and three immediate retries were all
        // disowned the same way. Read again a moment later, up to 10 times; after that the list just
        // stays unread and opening it reads it again.
        if ((this._pfTries || 0) < 10) {
          this._pfTries = (this._pfTries || 0) + 1;
          again = true;
        } else {
          this._pfTries = 0;
        }
      } else {
        // Any other failure is said; opening the list again tries again.
        this._pfTries = 0;
        this.setState({ pfList: { configured: false, portfolios: [], can_manage: false, unassigned: null, error: (e && e.message) || String(e) } });
      }
    } finally {
      this._pfBusy = false;
    }
    if (again) {
      clearTimeout(this._pfRetry);
      this._pfRetry = setTimeout(() => this.portfoliosLoad(true), 400 * this._pfTries);
    }
  },

  pfClose() { this.setState({ pfOpen: false, pfSel: null, pfForm: null, pfPick: null, pfQ: '', pfMsg: null, pfConfirm: null }); },

  pfNew() { this.setState({ pfSel: 'new', pfForm: { name: '', owner_entity: '', reporting_currency: '' }, pfPick: [], pfQ: '', pfMsg: null, pfConfirm: null }); },

  pfEdit(id) {
    const x = this.pfFind(id);
    if (!x) return;
    this.setState({ pfSel: id, pfForm: { name: x.name || '', owner_entity: x.owner_entity || '', reporting_currency: x.reporting_currency || '' },
      pfPick: (x.building_ids || []).slice(), pfQ: '', pfMsg: null, pfConfirm: null });
  },

  // Create or update, then its buildings. A failure stops there and says what failed.
  async pfSave() {
    const st = this.state;
    const f = st.pfForm || {};
    if (!String(f.name || '').trim()) return this.setState({ pfMsg: { bad: true, text: 'A portfolio needs a name.' } });
    if (st.pfBusyS) return;
    this.setState({ pfBusyS: true, pfMsg: null });
    try {
      const body = { name: f.name, owner_entity: f.owner_entity || null, reporting_currency: f.reporting_currency || null };
      let id = st.pfSel;
      if (id === 'new') {
        const made = await opsApi.createPortfolio(body);
        if (!made || made.ok === false) throw new Error((made && made.error) || 'the portfolio was not created');
        id = made.id;
      } else {
        const r = await opsApi.updatePortfolio(id, body);
        if (!r || r.ok === false) throw new Error((r && r.error) || 'the portfolio was not changed');
      }
      const set = await opsApi.setPortfolioBuildings(id, st.pfPick || []);
      if (!set || set.ok === false) throw new Error((set && set.error) || 'its buildings were not saved');
      this.setState({ pfBusyS: false, pfSel: null, pfForm: null, pfPick: null,
        pfMsg: { bad: false, text: (st.pfSel === 'new' ? 'Created ' : 'Saved ') + f.name.trim() + ' with ' + set.building_count + (set.building_count === 1 ? ' building.' : ' buildings.') } });
      await this.portfoliosLoad(true);
      // The bar's reads follow the portfolio's new buildings.
      if (this.state.scPortfolio === id && this.state.signedIn) {
        if (typeof this.resetLiveData === 'function') this.resetLiveData();
        if (typeof this.loadLiveData === 'function') this.loadLiveData();
      }
    } catch (e) {
      this.setState({ pfBusyS: false, pfMsg: { bad: true, text: 'Not saved - ' + ((e && e.message) || String(e)) } });
    }
  },

  async pfDelete(id) {
    const x = this.pfFind(id);
    if (!x || this.state.pfBusyS) return;
    if (this.state.pfConfirm !== id) return this.setState({ pfConfirm: id, pfMsg: null });
    this.setState({ pfBusyS: true, pfMsg: null });
    try {
      const r = await opsApi.deletePortfolio(id);
      if (!r || r.ok === false) throw new Error((r && r.error) || 'the portfolio was not deleted');
      this.setState({ pfBusyS: false, pfConfirm: null, pfSel: null, pfForm: null, pfPick: null,
        pfMsg: { bad: false, text: 'Deleted ' + x.name + '. Its ' + (r.buildings_freed || 0) + ' buildings are in no portfolio now.' } });
      await this.portfoliosLoad(true);
    } catch (e) {
      this.setState({ pfBusyS: false, pfMsg: { bad: true, text: 'Not deleted - ' + ((e && e.message) || String(e)) } });
    }
  },

  pfVals(s) {
    const pf = s.pfList || null;
    const ports = pf && pf.configured ? pf.portfolios || [] : [];
    const acc = s.account || {};
    // The company's buildings the administrator can put in a portfolio, whatever the bar holds
    // (scope.js scopeAllBuildings: the company in view's, for a superadmin viewing one).
    const blds = (typeof this.scopeAllBuildings === 'function' ? this.scopeAllBuildings() : (Array.isArray(acc.buildings) ? acc.buildings : [])).map((b) => ({
      id: b.id, name: b.name || b.building_code || 'Building', code: b.building_code || '',
      cc: typeof this.scopeCountryOf === 'function' ? this.scopeCountryOf(b.id) || '' : ''
    }));
    const inOther = {};
    ports.forEach((x) => (x.building_ids || []).forEach((b) => { if (x.id !== s.pfSel) inOther[b] = x.name; }));
    const pick = new Set(s.pfPick || []);
    const q = String(s.pfQ || '').trim().toLowerCase();
    const shown = blds.filter((b) => !q || (b.name + ' ' + b.code + ' ' + b.cc).toLowerCase().indexOf(q) > -1);
    const form = s.pfForm || null;
    return {
      pfOpen: !!s.pfOpen,
      pfClose: () => this.pfClose(),
      pfState: !pf ? 'Reading portfolios…' : pf.error ? 'Portfolios could not be read (' + pf.error + ').'
        : !pf.configured ? 'Portfolios are not set up on this database yet: the portfolio and building columns still have to be added. Ask your platform team to apply the portfolio change.'
        : !pf.can_manage ? 'Only a company administrator can manage portfolios.' : '',
      pfCanManage: !!(pf && pf.configured && pf.can_manage),
      pfRows: ports.map((x) => ({
        id: x.id, name: x.name, meta: x.building_count + (x.building_count === 1 ? ' building' : ' buildings') + (x.reporting_currency ? ' · ' + x.reporting_currency : '') + (x.owner_entity ? ' · ' + x.owner_entity : ''),
        on: s.pfSel === x.id, edit: () => this.pfEdit(x.id),
        del: () => this.pfDelete(x.id), confirming: s.pfConfirm === x.id
      })),
      pfUnassigned: pf && pf.configured && pf.unassigned != null ? pf.unassigned + (pf.unassigned === 1 ? ' building is' : ' buildings are') + ' in no portfolio.' : '',
      pfNew: () => this.pfNew(),
      pfEditing: !!form,
      pfIsNew: s.pfSel === 'new',
      pfName: form ? form.name : '',
      pfOwner: form ? form.owner_entity : '',
      pfCurrency: form ? form.reporting_currency : '',
      pfCurrencies: CURRENCIES.map((c) => ({ v: c, l: c ? c + (FX[c] ? '' : ' (shown, not converted)') : 'No reporting currency' })),
      setPfName: (e) => this.setState({ pfForm: Object.assign({}, this.state.pfForm, { name: e.target.value }) }),
      setPfOwner: (e) => this.setState({ pfForm: Object.assign({}, this.state.pfForm, { owner_entity: e.target.value }) }),
      setPfCurrency: (e) => this.setState({ pfForm: Object.assign({}, this.state.pfForm, { reporting_currency: e.target.value }) }),
      pfQ: s.pfQ || '',
      setPfQ: (e) => this.setState({ pfQ: e.target.value }),
      pfPickN: pick.size,
      pfBuildings: shown.map((b) => ({
        id: b.id, name: b.name, meta: [b.code, b.cc].filter(Boolean).join(' · '),
        on: pick.has(b.id), other: inOther[b.id] && !pick.has(b.id) ? 'in ' + inOther[b.id] : '',
        toggle: () => this.setState((p) => {
          const next = new Set(p.pfPick || []);
          if (next.has(b.id)) next.delete(b.id); else next.add(b.id);
          return { pfPick: Array.from(next) };
        })
      })),
      pfNoBuildings: blds.length ? '' : 'Your account lists no buildings to choose from.',
      pfSave: () => this.pfSave(),
      pfCancel: () => this.setState({ pfSel: null, pfForm: null, pfPick: null, pfQ: '', pfConfirm: null }),
      pfBusy: !!s.pfBusyS,
      pfMsg: s.pfMsg ? s.pfMsg.text : '',
      pfMsgBad: !!(s.pfMsg && s.pfMsg.bad)
    };
  }
};
