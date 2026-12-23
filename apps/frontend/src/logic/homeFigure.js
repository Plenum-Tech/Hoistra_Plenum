// homeFigure — a card figure split the way the Hoistra v2 cards draw it (15 Dec 2026): the currency
// small and raised, the number large, the unit small after it - "£ 308 k", "AED 7.4 m". A figure that
// is not an amount ("3 of 9", "—") is drawn whole. Split after core.cvt has converted the amount, so
// the symbol is the reporting currency's.
export function splitFigure(v) {
  const s = String(v === null || v === undefined ? '—' : v).trim();
  const m = /^([£$€]|[AS]\$|[A-Z]{3}\s?)?\s*(-?\d[\d,]*(?:\.\d+)?)\s*(k|m|bn|%)?$/.exec(s);
  if (m && (m[1] || m[3])) return { sym: (m[1] || '').trim(), n: m[2], u: m[3] || '' };
  return { sym: '', n: s, u: '' };
}
