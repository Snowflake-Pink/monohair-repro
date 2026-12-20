import test from 'node:test';
import assert from 'node:assert/strict';
import {deflateSync} from 'node:zlib';
import {CURVES_PER_ROW, FLAGS, Track, beatDetail, beats, cameraAt, curveTexture, formatTime, guides, lookAt, maskPixels, moment, mul, passAt, perspective,
        project, props, rodCentre, shading, stage, staticState, stepStatus, strandTexture, viewOf} from '../../hair_ops/web/track-core.mjs';

const C = {NEVER: 1e6, DROP: .55, COMB: [.15, 1], FINGERS: [.7, 1.05], CUT: [1.25, 1.95], RELEASE: 2.1, NEXT: 2.45, FAST: .34, STEP_INTRO: 2.6, SETTLE: 1.8,
           INTRO: 3.8, SECTIONS: 5.2, OUTRO: 8, CLIP: [.6, 1.6], FALL: 1.4, WIND: [1.05, 2.05], UNWIND: .7, SCISSORS: 1.2, LAYERS: [.004, .014, .04, .11]};
const pass = (index, start, extra = {}) => ({index, start, scale: 1, detail: true, clipped: false, cuts: 40, finger: [0, -.2, .4], axis: [1, 0, 0], normal: [0, -1, 0],
  hair: [0, 0, -1], half_width: .05, comb_path: Array.from({length: 48}, (_, i) => i % 3 === 2 ? .6 - .2 * Math.floor(i / 3) / 15 : i % 3 === 1 ? -.2 : 0),
  cut_offset: .012, root: [0, -.1, .6], fall: [0, 0, -1], lift: [0, -1, 0], elevation: 90, ...extra});
const cut = {index: 0, kind: 'held', beat: 'cut', title: '提拉 90° · 后区', phase: '层次', purpose: '修层次', technique: [['分片', '垂直分片']], duration: 12,
             share: .371, removed_mm: 54.4, selected_share: .3, passes: [pass(0, 2.6), pass(1, 5.05, {detail: false, scale: .34})], guide: {type: 'point', at: [0, -.3, .5]}, perm: null};
const rod = {pass: 0, zone: 'top', diameter_mm: 14, radius: .007, axis: [1, 0, 0], side: [0, -1, 0], root: [0, 0, .6], direction: [0, 0, 1], reach: .2, start_arc: .025,
             half_width: .04, colour: [.36, .52, .86], t_wind: 3.65, wind_time: 1, t_remove: 14};
const perm = {index: 1, kind: 'perm', beat: 'perm', title: '烫发', phase: '烫发', purpose: '', technique: [], duration: 20, share: .884, removed_mm: 0, selected_share: .88,
              passes: [pass(0, 2.6, {cuts: 0})], guide: null,
              perm: {rods: [rod], process: [5.5, 10.5], rinse: [10.5, 12.7], removal: 13, wound: 5.5, time_s: 1200, styled: true, styling: false, rod_mm: [12, 16]}};
const m = {format: 1, duration: 3.8 + 5.2 + 12 + 20 + 8, constants: C, steps: [cut, perm], colors: {guide: [.42, .92, .8], skin: [.33, .25, .21]},
           summary: {styling_only: false, permed: true}, center: [0, 0, .4], radius: .3, zones: []};

test('arrays unpack from the container and curves decode with the encoder\'s wrap-around', async () => {
  const roots = Float32Array.of(1, 2, 3, .5, -1, 0, 2, .25), delta = new Int16Array(2 * 64 * 3);
  delta[3] = 30000; delta[6] = 30000;                          // x: 0, 30000, then 60000 wraps to -5536 like int16 does
  delta[64 * 3 + 2] = -7;
  const blobs = [deflateSync(Buffer.from(delta.buffer)), deflateSync(Buffer.from(roots.buffer))];
  const bin = Buffer.concat(blobs), buffer = bin.buffer.slice(bin.byteOffset, bin.byteOffset + bin.byteLength);
  const track = new Track({format: 1, arrays: {curve: {dtype: 'int16', shape: [2, 64, 3], offset: 0, bytes: blobs[0].length},
                                               root: {dtype: 'float32', shape: [2, 4], offset: blobs[0].length, bytes: blobs[1].length}}}, buffer);
  assert.deepEqual([...await track.array('root')], [...roots]);
  assert.equal(track.has('post'), false); assert.deepEqual(track.shape('curve'), [2, 64, 3]);
  const {data, width, rows} = curveTexture(await track.array('curve'), roots, 2, 64, .001);
  assert.equal(width, CURVES_PER_ROW * 64); assert.equal(rows, 1);
  assert.ok(Math.abs(data[4] - 31) < 1e-4);                       // strand 0, sample 1: 1 + 30000 * .001
  assert.ok(Math.abs(data[8] - (1 - 5.536)) < 1e-4);              // sample 2 wrapped
  assert.ok(Math.abs(data[64 * 4 + 2] - (2 - .007)) < 1e-6);      // strand 1 sits in the next 64 texels of the row
  assert.throws(() => new Track({format: 2, arrays: {}}, buffer), /版本/);
});

test('still states and padded textures are what the shader expects', () => {
  const s = staticState(Float32Array.of(.3, .2), Float32Array.of(.1, .2), 1e6, Uint8Array.of(1, 0), Float32Array.of(.12, .2));
  assert.deepEqual([...s.b], [.1, .1, FLAGS.PERMED, .3, .2, .2, 0, .2].map(Math.fround));
  assert.equal(s.a[3], 1e6); assert.equal(s.c[2], 1); assert.equal(s.p[3], Math.fround(.12));
  assert.equal(staticState(Float32Array.of(.3), Float32Array.of(.3), 1e6).p, undefined);
  const padded = strandTexture(Float32Array.of(1, 2, 3, 4), 1);
  assert.equal(padded.rows, 1); assert.equal(padded.data.length, 1024 * 4); assert.equal(padded.data[3], 4);
});

test('the timeline finds the beat, and the camera eases between its keys', () => {
  assert.deepEqual(moment(m, 1), {kind: 'intro', step: null, local: 1});
  assert.equal(moment(m, 4).kind, 'sections');
  const at = moment(m, 9 + 3); assert.equal(at.step, cut); assert.ok(Math.abs(at.local - 3) < 1e-9);
  assert.equal(moment(m, 9 + 12 + 1).step, perm); assert.equal(moment(m, 9 + 32 + 1).kind, 'outro');
  const list = beats(m);
  assert.deepEqual(list.map(b => b.kind), ['intro', 'sections', 'cut', 'perm', 'outro']);
  assert.equal(list[2].start, 9); assert.equal(list[4].title, '剪烫前 / 剪烫后'); assert.equal(list[4].end, m.duration);
  assert.equal(beatDetail(list[2]), '37% 的发丝 · 剪去 54 mm'); assert.equal(beatDetail(list[3]), '88% 的发丝上了卷杠'); assert.equal(beatDetail(list[0]), '');
  const keys = [[0, 200, 9, 0, 0, .4, .3], [10, 300, 19, 0, 0, .6, .5]];
  assert.equal(cameraAt(keys, -1).azimuth, 200); assert.equal(cameraAt(keys, 99).framed, .5);
  const mid = cameraAt(keys, 5); assert.ok(Math.abs(mid.azimuth - 250) < 1e-9 && Math.abs(mid.target[2] - .5) < 1e-9);
  assert.ok(cameraAt(keys, 2.5).azimuth < 225);                   // eased: slow out of a key
});

test('the camera looks at its target and projects it to the middle of the canvas', () => {
  const view = viewOf({azimuth: 250, elevation: 10, target: [0, 0, .4], framed: .3}, 1.6);
  const xy = project([0, 0, .4], view.mvp, 800, 500);
  assert.ok(Math.abs(xy[0] - 400) < 1e-6 && Math.abs(xy[1] - 250) < 1e-6);
  assert.equal(project(view.eye.map((v, i) => v + view.outward[i]), view.mvp, 800, 500), null);     // behind the camera
  const up = project([0, 0, .5], view.mvp, 800, 500); assert.ok(up[1] < 250);                       // z is up on screen
  const product = mul(perspective(25, 1, .1, 10), lookAt([0, -1, 0], [0, 0, 0]));
  assert.ok(Math.abs(product[15] - 1) < 1e-9);                                                     // w of the target = its distance
});

test('comb, hand and scissors come and go with the pass', () => {
  const p = cut.passes[0], at = tau => passAt(C, p, tau);
  assert.deepEqual(Object.values(props(C, p, at(-.5), 'held')).map(Boolean), [false, false, false]);
  assert.deepEqual(Object.values(props(C, p, at(.5), 'held')).map(Boolean), [true, false, false]);      // combing
  assert.deepEqual(Object.values(props(C, p, at(1.5), 'held')).map(Boolean), [false, true, true]);      // held and cut
  const during = props(C, p, at(1.6), 'held');
  assert.equal(during.scissors.length, 2);
  assert.ok(Math.abs(during.hand[13] - (p.finger[1])) < .05);                                            // the hand is at the finger line
  assert.deepEqual(Object.values(props(C, p, at(1.5), 'point')).map(Boolean), [false, false, true]);    // point cutting: scissors only
  const far = props(C, p, at(1.5), 'held', [-5, -.2, .4]), near = props(C, p, at(1.5), 'held', [5, -.2, .4]);
  assert.ok(far.hand[12] > 0 && near.hand[12] < 0);            // the hand reaches in from the end away from the camera
  const names = stage(m, cut, at(1.5), null).map(part => part.mesh);
  assert.deepEqual(names, ['hand', 'blade', 'ring', 'blade', 'ring']);
  assert.deepEqual(stage(m, null, 0, null), []);
});

test('rods roll in to the scalp, stay through the lotion and slide out', () => {
  assert.equal(rodCentre(rod, 3), null); assert.equal(rodCentre(rod, 15), null);
  const start = rodCentre(rod, 3.65), wound = rodCentre(rod, 6), leaving = rodCentre(rod, 14.2);
  assert.ok(Math.abs(start[2] - .8) < 1e-9 && Math.abs(wound[2] - .625) < 1e-9);      // from the ends down to the protected root length
  assert.ok(leaving[0] > 0 && wound[0] === 0);
  assert.deepEqual(stage(m, perm, 6, null).map(part => part.mesh), ['rod']);
  assert.deepEqual(stage(m, perm, 3.2, null).map(part => part.mesh), ['comb']);
});

test('hair shading and guides follow the step', () => {
  assert.deepEqual(shading(m, {kind: 'intro', step: null, local: 1}), {tint: 0, dim: 1, zone: 0, wet: 0, excess: 0});
  assert.ok(shading(m, {kind: 'sections', step: null, local: 2.5}).zone > .79);
  const early = shading(m, {kind: 'step', step: cut, local: 1.5}), late = shading(m, {kind: 'step', step: cut, local: 6});
  assert.ok(early.tint > .8 && early.dim < .75 && late.tint === 0);
  assert.ok(shading(m, {kind: 'step', step: perm, local: 8}).wet > .99);
  assert.ok(shading(m, {kind: 'step', step: {...cut, beat: 'trim'}, local: 3}).excess === 1);
  const g = guides(m, cut, passAt(C, cut.passes[0], 1.5));
  assert.equal(g.glows.length, 1);                                // the stationary guide point
  assert.ok(g.lines.some(line => line.points.length === 6 && line.width === 3));                 // the cut line at the fingers
  assert.deepEqual(g.labels.map(label => label.text), ['90°', '0°']);
  assert.deepEqual(guides(m, perm, 4), {lines: [], glows: [], labels: []});
});

test('captions say what the film says', () => {
  assert.equal(stepStatus(m, cut, 1).now, '');
  assert.deepEqual(stepStatus(m, cut, 3), {now: '第 1 / 2 片', fast: '', swatch: null, clock: '', done: null});
  assert.equal(stepStatus(m, cut, 6).fast, '×3 加速');
  assert.deepEqual(stepStatus(m, cut, 11).done, {big: '37%', lines: ['的发丝被剪短', '平均剪去 54 mm']});
  assert.equal(stepStatus(m, {...cut, kind: 'fall'}, 3).now, '第 1 / 2 片（定长度的基准）');
  const winding = stepStatus(m, perm, 3);
  assert.equal(winding.now, '上卷杠 第 1 / 1 根 · 14 mm'); assert.deepEqual(winding.swatch, rod.colour);
  assert.match(stepStatus(m, perm, 8).clock, /^10:00 \/ 20 分钟（加速）$/);
  assert.equal(stepStatus(m, perm, 11).now, '冲水 · 上中和剂 · 再冲水');
  assert.deepEqual(stepStatus(m, perm, 19).done, {big: '88%', lines: ['的发丝烫出了卷', '卷杠 12–16 mm']});
  const styling = {...perm, beat: 'styling', perm: {...perm.perm, styling: true}};
  assert.equal(stepStatus(m, styling, 5).now, '顺着目标发流吹干定型，从脸前绕头一周');
  assert.equal(formatTime(83.9), '1:23');
});

test('silhouette classes take the report\'s colours', () => {
  assert.deepEqual([...maskPixels(Uint8Array.of(0, 1, 2, 3))],
                   [32, 40, 48, 255, 106, 176, 236, 255, 242, 200, 103, 255, 238, 236, 232, 255]);
});
