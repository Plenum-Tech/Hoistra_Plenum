// useFollowBottom — the "near the bottom" rule the transcript follow uses.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { nearBottom } from '../src/components/shell/useFollowBottom.js';

test('at the very bottom counts as near', () => {
  assert.equal(nearBottom(900, 600, 1500), true);
});

test('within the threshold still counts as near, beyond it does not', () => {
  assert.equal(nearBottom(800, 600, 1500), true);    // 100px short
  assert.equal(nearBottom(700, 600, 1500), false);   // 200px short — the reader has scrolled up
  assert.equal(nearBottom(700, 600, 1500, 250), true);
});

test('content shorter than the viewport is always near the bottom', () => {
  assert.equal(nearBottom(0, 800, 500), true);
});

import { easeStep } from '../src/components/shell/useFollowBottom.js';

test('each frame of the glide covers a fifth of the remaining distance', () => {
  assert.equal(easeStep(0, 1000), 200);
  assert.equal(easeStep(200, 1000), 360);
  assert.equal(easeStep(0, 1000, 0.5), 500);
});

test('the glide never stalls: at least a pixel a frame, and a snap for the last pixel', () => {
  assert.equal(easeStep(996, 1000), 997);   // 0.8px step becomes 1px
  assert.equal(easeStep(999.5, 1000), 1000);
  assert.equal(easeStep(1000, 1000), 1000);
  assert.equal(easeStep(1004, 1000), 1003);  // and it works upward when content shrinks
});

// 25 Dec 2026 (Hussain): "when I scroll down in the side chat it comes back to the bottom, I can't
// scroll up". Anywhere within 140px of the end counted as "at the bottom", whichever way the reader
// was going, so a region that overflows by less than that could not be scrolled at all.
import * as rules from '../src/components/shell/useFollowBottom.js';

// A region 600 tall: `was` and `now` are where it stood before and after one scroll event.
const moved = (stuck, from, to, opts) => {
  const o = Object.assign({ sh: 677, busy: false }, opts || {});
  return rules.followAfterScroll(stuck, { top: from, sh: o.wasSh === undefined ? o.sh : o.wasSh }, { top: to, ch: 600, sh: o.sh }, o.busy);
};

// A trackpad moved slowly sends one or two pixels at a time. Each landed within the two pixels
// that count as the very end, so the follow resumed and the chat could not be scrolled up at all.
test('a slow trackpad scroll holds from its first pixel', () => {
  assert.equal(moved(true, 77, 76), false);
  assert.equal(moved(true, 77, 75), false);
  assert.equal(moved(true, 77, 76, { busy: true }), false, 'while an answer is arriving too');
  assert.equal(moved(true, 77, 76.6), true, 'less than a pixel is the browser rounding, not a reader');
});

test('a scroll up holds, however close to the end it stops', () => {
  assert.equal(moved(true, 77, 47), false);
  assert.equal(moved(true, 77, 0), false, 'a region that only overflows by 77px');
  assert.equal(moved(true, 77, 47, { busy: true }), false, 'while an answer streams too');
  assert.equal(moved(true, 477, 447, { busy: true, sh: 1100, wasSh: 1077 }), false, 'and while it grows');
});

test('a scroll down stops where the reader stopped, unless it reached the end', () => {
  assert.equal(moved(false, 0, 20), false);
  assert.equal(moved(true, 0, 20), false);
  assert.equal(moved(false, 40, 77), true, 'the very end follows what arrives next');
  assert.equal(moved(false, 40, 76), true, 'a rounded pixel is the end');
});

test('while an answer streams, coming back near the end picks it up again', () => {
  assert.equal(moved(false, 300, 400, { sh: 1100, busy: true }), true);
  assert.equal(moved(false, 100, 200, { sh: 1100, busy: true }), false, 'not from far up');
});

test('content moving under the reader is not the reader scrolling', () => {
  // A block above collapses or draws late, and the browser shifts the position to match.
  assert.equal(moved(true, 477, 377, { wasSh: 1100, sh: 1000 }), true);
  assert.equal(moved(true, 400, 470, { wasSh: 1000, sh: 1100 }), true);
  assert.equal(moved(false, 477, 377, { wasSh: 1100, sh: 1000 }), false, 'nor does it start the follow');
});
