import test from 'node:test';
import assert from 'node:assert/strict';
import {
  clampRange,
  snapValue,
  ratioForValue,
  valueForRatio,
  computeEdgeSnap,
  permStrandPaths,
} from '../../hair_ops/web/workbench-widgets.js';

test('clampRange and ratio/value mapping clamp safely without mutating caller inputs', () => {
  assert.equal(clampRange(320, 40, 220), 220);
  assert.equal(clampRange(15, 40, 220), 40);
  assert.equal(clampRange(110, 40, 220), 110);
  assert.equal(ratioForValue(130, 40, 220), 0.5);
  assert.equal(ratioForValue(400, 40, 220), 1);
  assert.equal(valueForRatio(0.5, 40, 220, 1), 130);
  assert.equal(valueForRatio(0.5, 0, 1, 0.05), 0.5);
});

test('snapValue applies magnetic detent only within threshold of stops', () => {
  assert.equal(snapValue(108, [80, 110, 140], 2.5), 110);
  assert.equal(snapValue(112.5, [80, 110, 140], 2.5), 110);
  assert.equal(snapValue(113, [80, 110, 140], 2.5), 113);
});

test('computeEdgeSnap snaps panels magnetically to left or right edge and clamps Y', () => {
  const vw = 1440, vh = 900, pw = 238, ph = 460;
  // Left rail near left edge (homeLeft=16, dragX=40 -> liveLeft=56 <= 92)
  const snapL = computeEdgeSnap(16, 40, 20, pw, ph, vw, vh, 92);
  assert.equal(snapL.snappedSide, 'left');
  assert.equal(snapL.targetX, 0);
  assert.equal(snapL.targetY, 0); // within 36px of home top snaps to 0

  // Left rail dragged across to right edge (homeLeft=16, dragX=1150 -> liveRight=1404 -> vw-1404=36 <= 92)
  const snapR = computeEdgeSnap(16, 1150, 120, pw, ph, vw, vh, 92);
  assert.equal(snapR.snappedSide, 'right');
  assert.equal(snapR.targetX, (vw - 16 - pw) - 16);
  assert.equal(snapR.targetY, 120);

  // Center drop preserves free position and identifies nearest side
  const mid = computeEdgeSnap(16, 500, 999, pw, ph, vw, vh, 92);
  assert.equal(mid.snappedSide, 'left');
  assert.equal(mid.targetX, 500);
  assert.equal(mid.targetY, vh - 20 - ph - 80);
});

test('permStrandPaths produces valid SVG path strings for straight root and curled tip', () => {
  const { rootPath, curlPath } = permStrandPaths(24, 20, 60, 128);
  assert.match(rootPath, /^M 36 8 L 36 \d+/);
  assert.match(curlPath, /^M 36 \d+/);
  assert.ok(curlPath.split(' L ').length > 10);
});
