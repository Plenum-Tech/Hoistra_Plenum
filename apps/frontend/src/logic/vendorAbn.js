// vendorAbn — a vendor's Australian Business Number (25 Dec 2026).
//
// No Australian vendor had one saved, so there was nothing to open on ABN Lookup and a licence
// holder could only be compared by name. It shows on the vendor's Accreditations tab, for a
// vendor with an Australian certificate; an admin saves it (ops-intelligence
// compliance/vendor_abn.py), and anyone who sees the vendor can open the business's own page.
// Where the free ABN Lookup access code is set the platform asks for itself: on saving, and on
// Check now. The answer is for a person to read; it blocks nobody.
//
// Tested in test/vendorAbn.test.mjs; the methods are mixed into HoistraLogic.prototype.
import { complianceApi } from '../api/compliance.js';
import { canAdmin } from './auth.js';
import { fmtTime } from './complianceLive.js';
import { CHIP, TONE } from './registerNumbers.js';

const WEIGHTS = [10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19];

// The 11 digits of a valid ABN, or null: the same check sum the server applies, so a mistyped
// digit is caught before the save rather than after it.
export function cleanAbn(value) {
  const digits = String(value || '').replace(/^\s*ABN\b/i, '').replace(/[\s.:-]/g, '');
  if (!/^[1-9]\d{10}$/.test(digits)) return null;
  const sum = WEIGHTS.reduce((t, w, i) => t + w * (Number(digits[i]) - (i === 0 ? 1 : 0)), 0);
  return sum % 89 === 0 ? digits : null;
}

// 51824753556 as it is printed on an invoice: 51 824 753 556.
export const showAbn = (abn) => String(abn || '').replace(/^(\d{2})(\d{3})(\d{3})(\d{3})$/, '$1 $2 $3 $4');

const errOf = (e) => {
  const d = e && (e.body || e.data || e.detail);
  const inner = d && (d.detail || d);
  return String((inner && inner.error) || (e && e.message) || 'the vendor service could not be reached');
};

export const vendorAbnMethods = {
  async abnLoad() {
    try {
      const r = await complianceApi.vendorAbns();
      const by = {};
      ((r && r.vendors) || []).forEach((v) => { by[String(v.vendor_id).toLowerCase()] = { abn: v.abn, url: v.url, check: v.check || null }; });
      this.setState({ abnBy: by, abnAvailable: !(r && r.available === false), abnCanCheck: !!(r && r.can_check) });
    } catch (e) {
      // Not read is not "none saved": the box says so instead of offering to add one.
      this.setState({ abnBy: null });
    }
  },

  async abnSave(vendorId, name) {
    if (this.state.abnBusy) return;
    const typed = String(this.state.abnText || '').trim();
    const abn = typed ? cleanAbn(typed) : null;
    if (typed && !abn) return this.setState({ abnError: 'That is not a valid ABN. An ABN has 11 digits; check each one.' });
    this.setState({ abnBusy: true, abnError: '' });
    try {
      const r = await complianceApi.saveVendorAbn(vendorId, abn);
      const by = Object.assign({}, this.state.abnBy || {});
      if (r && r.abn) by[String(vendorId).toLowerCase()] = { abn: r.abn, url: r.url, check: r.check || null };
      else delete by[String(vendorId).toLowerCase()];
      this.setState({ abnBy: by, abnBusy: false, abnEdit: null, abnText: '' });
      this.flash(r && r.abn ? 'ABN saved for ' + name + '.' + (r.said ? ' ' + r.said + '.' : '') : 'ABN removed from ' + name + '.');
    } catch (e) {
      this.setState({ abnBusy: false, abnError: 'Not saved: ' + errOf(e) });
    }
  },

  async abnCheck(vendorId) {
    if (this.state.abnBusy) return;
    this.setState({ abnBusy: true });
    try {
      const r = await complianceApi.checkVendorAbn(vendorId);
      const key = String(vendorId).toLowerCase();
      const held = (this.state.abnBy || {})[key];
      // No answer keeps the last one on the row.
      if (r && r.check && held && held.abn === r.abn) {
        this.setState({ abnBy: Object.assign({}, this.state.abnBy, { [key]: Object.assign({}, held, { check: r.check }) }) });
      }
      this.flash('ABN: ' + ((r && r.said) || 'checked') + '.');
    } catch (e) {
      this.flash('The ABN was not checked: ' + errOf(e).replace(/\.$/, '') + '.');
    }
    this.setState({ abnBusy: false });
  },

  // The box on one vendor's Accreditations tab, or null where it does not belong.
  abnVals(vendorId, name, australian) {
    const s = this.state;
    if (!vendorId || s.abnAvailable === false) return null;
    const held = (s.abnBy || {})[String(vendorId).toLowerCase()] || null;
    if (!held && !australian) return null;
    const read = !!s.abnBy;
    const open = s.abnEdit === vendorId;
    // An admin in either view: vhCan would hide it in the Admin view, where an admin lands.
    const can = read && !!s.signedIn && canAdmin(s.account);
    const said = held && held.check;
    const chip = said ? CHIP[said.status] || ['Not checked', 'none'] : null;
    return {
      chip: chip ? chip[0] : null, chipColor: chip ? TONE[chip[1]] : null, message: said ? said.message : null,
      when: said && said.checked_at ? 'Checked ' + fmtTime(said.checked_at) : null,
      check: held && s.abnCanCheck ? () => this.abnCheck(vendorId) : null,
      abn: held ? showAbn(held.abn) : null, url: held ? held.url : null,
      empty: read ? 'Not saved yet' : 'Could not be read just now',
      editing: open && can, text: open ? s.abnText : '', busy: !!s.abnBusy, error: open ? s.abnError : '',
      edit: can ? () => this.setState({ abnEdit: vendorId, abnText: held ? showAbn(held.abn) : '', abnError: '' }) : null,
      editLabel: held ? 'Change' : 'Add ABN',
      set: (e) => this.setState({ abnText: e.target.value, abnError: '' }),
      save: () => this.abnSave(vendorId, name),
      cancel: () => this.setState({ abnEdit: null, abnText: '', abnError: '' })
    };
  }
};
