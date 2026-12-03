import test from 'node:test';
import assert from 'node:assert/strict';
import {adoptNote, chapterItems, currentChapter, formatTime, jobLabel, metricRows, percent, stepDetail} from '../../hair_ops/web/restyle-core.mjs';

test('times and shares read the way the film overlay writes them', () => {
  assert.equal(formatTime(0), '0:00'); assert.equal(formatTime(83.9), '1:23'); assert.equal(formatTime(-4), '0:00');
  assert.equal(percent(.0039), '0.4%'); assert.equal(percent(.884), '88%'); assert.equal(percent(undefined), '');
});

test('chapters say what each step did and the playing one is the last started', () => {
  const items = chapterItems([{kind: 'target', title: '目标发型', start: 0}, {kind: 'cut', title: '定外轮廓', start: 15, share: .371, removed_mm: 177.2},
                              {kind: 'styling', title: '吹干定型', start: 149.1, share: .914}, {kind: 'trim', title: '干剪修形', start: 161.9, share: 0, removed_mm: 0}]);
  assert.deepEqual(items.map(i => i.time), ['0:00', '0:15', '2:29', '2:41']);
  assert.equal(items[1].detail, '37% 的发丝 · 剪去 177 mm'); assert.equal(items[2].detail, '91% 的发丝改了走向'); assert.equal(items[3].detail, '');
  assert.equal(currentChapter(items, 0), 0); assert.equal(currentChapter(items, 149.06), 2); assert.equal(currentChapter(items, 999), 3);
});

test('the comparison keeps the reading order and skips what is missing', () => {
  const m = {iou_mean: .8, iou: {正面: .81, 侧面: .79, 顶面: .83}, width_error_mm: 6.12};
  const rows = metricRows({before: m, result: {...m, iou_mean: .924}, ceiling: m, cut_only: null});
  assert.deepEqual(rows.map(r => r.key), ['before', 'result', 'ceiling']);
  assert.equal(rows[1].mean, '0.92'); assert.deepEqual(rows[0].views, ['0.81', '0.79', '0.83']); assert.equal(rows[0].width, '6.1 mm');
});

test('the editor is told what it receives and what stays in the film', () => {
  const summary = {editable_plan: {operations: [{}, {}]}, has_styling: true, has_dry_trim: true, perm: false};
  assert.equal(adoptNote(summary), '载入编辑器的是 2 步剪发；吹干定型和干剪修形不在工作台的操作里，只在预测和演示片里。');
  assert.equal(adoptNote({editable_plan: null}), '这份方案没有可以在编辑器里运行的步骤。');
  assert.match(stepDetail({type: 'cut_lifted', mean_removed_mm: 54.4, editable: true}), /54 mm · 可在编辑器里运行/);
  assert.match(stepDetail({type: 'cut_length', editable: false}), /长度图/);
  assert.equal(jobLabel({kind: 'plan', asset_id: 'ktq_long', target_id: 'ytz_head', planner: 'agent', model: 'haiku'}), 'ktq_long → ytz_head · Agent (haiku)');
  assert.equal(jobLabel({kind: 'film', source: 'editor', asset_id: 'ytz', quality: 'preview'}), '演示视频 · 编辑器方案 · ytz · 预览');
});

test('a demo card says how it was planned, how close it got and how long the film is', async () => {
  const {demoMeta} = await import('../../hair_ops/web/restyle-core.mjs');
  assert.equal(demoMeta({kind: 'restyle', planner: 'agent', model: 'haiku', steps: 3, iou: [.814, .924], duration_s: 66.4}),
               'Agent · haiku · 3 步 · IoU 0.81 → 0.92 · 视频 1:06');
  assert.equal(demoMeta({kind: 'editor', steps: 6, duration_s: 96.2}), '编辑器方案 · 6 步 · 视频 1:36');
  assert.equal(demoMeta({kind: 'restyle', planner: 'solver'}), '规划器');
});
