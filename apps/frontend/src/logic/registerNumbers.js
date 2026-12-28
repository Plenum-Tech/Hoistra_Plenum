// registerNumbers — a UK vendor's or building's number on an official register (25 Dec 2026).
//
// Vendor: Companies House number, waste carrier registration. Building: NHS code, food hygiene
// ID. An admin saves a number and the platform asks the register about it at once
// (ops-intelligence compliance/register_numbers.py); anyone who sees the vendor or building can
// ask again, or open the register's own page. The result is for a person to read: it blocks
// nobody. Which registers there are, and what a number looks like, comes from the server.
//
// Tested in test/registerNumbers.test.mjs; the methods are mixed into HoistraLogic.prototype.
import { complianceApi } from '../api/compliance.js';
import { canAdmin } from './auth.js';
import { fmtTime } from './complianceLive.js';

export const CHIP = {
  confirmed: ["Confirmed", "ok"],
  listed: ["On the register", "ok"],
  name_differs: ["Held by another name", "warn"],
  not_active: ["Not active", "warn"],
  low_rating: ["Low rating", "warn"],
  not_found: ["Number not found", "warn"],
  needs_key: ["Waiting for a key", "none"],
  unavailable: ["No answer yet", "none"]
};
export const TONE = { ok: "var(--st-ok)", warn: "var(--st-warn)", none: "var(--color-neutral-500)" };

const errOf = (e) => {
  const d = e && (e.body || e.data || e.detail);
  const inner = d && (d.detail || d);
  return String((inner && inner.error) || (e && e.message) || 'the register service could not be reached');
};
const keyOf = (register, subjectId) => register + ':' + String(subjectId || '').toLowerCase();

export const registerNumberMethods = {
  async regNumLoad() {
    try {
      const r = await complianceApi.registerNumbers();
      const by = {};
      ((r && r.numbers) || []).forEach((n) => { by[keyOf(n.register, n.subject_id)] = n; });
      this.setState({ regNumBy: by, regNumKinds: (r && r.registers) || [], regNumAvailable: !(r && r.available === false) });
    } catch (e) {
      this.setState({ regNumBy: null });   // not read is not "none saved"
    }
  },

  regNumPut(key, row) {
    const by = Object.assign({}, this.state.regNumBy || {});
    if (row) by[key] = row; else delete by[key];
    this.setState({ regNumBy: by });
  },

  async regNumSave(register, subjectId, label) {
    if (this.state.regNumBusy) return;
    const key = keyOf(register, subjectId);
    this.setState({ regNumBusy: key, regNumError: '' });
    try {
      const r = await complianceApi.saveRegisterNumber(register, subjectId, String(this.state.regNumText || '').trim());
      this.regNumPut(key, r && r.number);
      this.setState({ regNumBusy: null, regNumEdit: null, regNumText: '' });
      this.flash(r && r.number ? label + ' saved. ' + (r.said || '') + '.' : label + ' removed.');
    } catch (e) {
      this.setState({ regNumBusy: null, regNumError: 'Not saved: ' + errOf(e) });
    }
  },

  async regNumCheck(register, subjectId, label) {
    if (this.state.regNumBusy) return;
    const key = keyOf(register, subjectId);
    this.setState({ regNumBusy: key });
    try {
      const r = await complianceApi.checkRegisterNumber(register, subjectId);
      if (r && r.number) this.regNumPut(key, r.number);
      this.flash(label + ': ' + ((r && r.said) || 'checked') + '.');
    } catch (e) {
      this.flash(label + ' was not checked: ' + errOf(e) + '.');
    }
    this.setState({ regNumBusy: null });
  },

  // The box for one UK vendor or building, or null where it does not belong.
  regNumVals(kind, subjectId, uk) {
    const s = this.state;
    if (!uk || !subjectId || s.regNumAvailable === false) return null;
    const read = !!s.regNumBy;
    if (!read) return { rows: [], unread: true };
    const admin = !!s.signedIn && canAdmin(s.account);
    const rows = (s.regNumKinds || []).filter((k) => k.kind === kind).map((k) => {
      const key = keyOf(k.register, subjectId);
      const held = s.regNumBy[key] || null;
      const open = admin && s.regNumEdit === key;
      const chip = held ? CHIP[held.status] || ["Not checked", "none"] : null;
      return {
        key, label: k.label, source: k.source, hint: k.hint,
        number: held ? held.number : null, url: held ? held.url : null,
        chip: chip ? chip[0] : null, chipColor: chip ? TONE[chip[1]] : null,
        message: held ? held.message : null,
        when: held && held.checked_at ? 'Checked ' + fmtTime(held.checked_at) : null,
        busy: s.regNumBusy === key, editing: open, text: open ? s.regNumText : '', error: open ? s.regNumError : '',
        check: held ? () => this.regNumCheck(k.register, subjectId, k.label) : null,
        edit: admin ? () => this.setState({ regNumEdit: key, regNumText: held ? held.number : '', regNumError: '' }) : null,
        editLabel: held ? 'Change' : 'Add',
        set: (e) => this.setState({ regNumText: e.target.value, regNumError: '' }),
        save: () => this.regNumSave(k.register, subjectId, k.label),
        cancel: () => this.setState({ regNumEdit: null, regNumText: '', regNumError: '' })
      };
    });
    return rows.length ? { rows, unread: false } : null;
  },

  // Buildings are listed with their own code; the number is kept against the building's record.
  regNumBuilding(rowId) {
    const b = (this.bldIsLive() ? this.bldData() || [] : []).find((x) => x && x.id === rowId);
    return b ? this.regNumVals('building', b.buildingId, b.cc === 'UK') : null;
  }
};
