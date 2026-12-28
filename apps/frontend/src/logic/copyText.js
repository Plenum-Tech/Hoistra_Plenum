// Text onto the clipboard from inside a click that also opens a new tab. The older command runs
// first because it finishes before the click does; navigator.clipboard answers later, and
// browsers refuse it once the new tab has taken the focus. Resolves to whether it worked.
export function copyText(text) {
  const value = String(text == null ? '' : text);
  if (!value) return Promise.resolve(false);
  if (typeof document !== 'undefined' && document.execCommand && document.body) {
    const had = document.activeElement;
    const box = document.createElement('textarea');
    let ok = false;
    try {
      box.value = value;
      box.setAttribute('readonly', '');
      box.setAttribute('aria-hidden', 'true');
      box.style.position = 'fixed';
      box.style.opacity = '0';
      document.body.appendChild(box);
      box.select();
      ok = document.execCommand('copy');
    } catch (e) { ok = false; }
    if (box.parentNode) box.parentNode.removeChild(box);
    if (had && had.focus) had.focus({ preventScroll: true });
    if (ok) return Promise.resolve(true);
  }
  if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
    return navigator.clipboard.writeText(value).then(() => true, () => false);
  }
  return Promise.resolve(false);
}
