// Pure helpers of the restyle panel (target-driven planning and procedure films); no DOM, tested under node.

export const PLANNERS = {solver: '规划器', agent: 'Agent'};
export const STATUS = {queued: '排队中', running: '进行中', completed: '已完成', failed: '失败', cancelled: '已取消', interrupted: '已中断'};
const VIEWS = ['正面', '侧面', '顶面'];

export function formatTime(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function percent(share) {
  const value = Number(share) * 100;
  if (!Number.isFinite(value)) return '';
  return value < 10 ? `${value.toFixed(1)}%` : `${Math.round(value)}%`;
}

// One line per chapter of a procedure film: time, title, what the step did to the strands on screen.
export function chapterItems(chapters) {
  return (chapters || []).map(chapter => {
    let detail = '';
    if (chapter.kind === 'cut' || chapter.kind === 'trim') {
      if (chapter.share > 0) detail = `${percent(chapter.share)} 的发丝 · 剪去 ${Math.round(chapter.removed_mm)} mm`;
    } else if (chapter.kind === 'styling') detail = `${percent(chapter.share)} 的发丝改了走向`;
    else if (chapter.kind === 'perm') detail = `${percent(chapter.share)} 的发丝上了卷杠`;
    return {start: Number(chapter.start) || 0, time: formatTime(chapter.start), title: chapter.title, phase: chapter.phase || '', detail};
  });
}

// The chapter playing at a time: the last one that has started.
export function currentChapter(items, time) {
  let current = 0;
  items.forEach((item, i) => { if (time >= item.start - 0.05) current = i; });
  return current;
}

// Rows of the comparison with the target, in the order a reader goes through them.
export function metricRows(metrics) {
  const rows = [['before', '原来'], ['cut_only', '只剪'], ['result', '剪 + 定型 + 修形'], ['ceiling', '上限']];
  return rows.filter(([key]) => metrics && metrics[key]).map(([key, label]) => {
    const m = metrics[key];
    return {key, label, mean: m.iou_mean.toFixed(2), views: VIEWS.map(v => (m.iou[v] ?? NaN).toFixed(2)),
            width: `${m.width_error_mm.toFixed(1)} mm`};
  });
}

export function stepDetail(step) {
  if (step.type === 'styling') return '顺着目标发流吹干，只在预测和演示片里';
  if (step.type === 'perm') return '烫发';
  const parts = [];
  if (Number.isFinite(step.mean_removed_mm) && step.mean_removed_mm > 0) parts.push(`被剪的发丝平均剪去 ${Math.round(step.mean_removed_mm)} mm`);
  parts.push(step.editable ? '可在编辑器里运行' : '用服务端的逐根长度图，只在预测和演示片里');
  return parts.join(' · ');
}

// What the editor will receive, said before it replaces the draft.
export function adoptNote(summary) {
  if (!summary?.editable_plan) return '这份方案没有可以在编辑器里运行的步骤。';
  const n = summary.editable_plan.operations.length;
  const left = [summary.has_styling && '吹干定型', summary.has_dry_trim && '干剪修形'].filter(Boolean);
  return `载入编辑器的是 ${n} 步剪发${summary.perm ? '和烫发' : ''}` + (left.length ? `；${left.join('和')}不在工作台的操作里，只在预测和演示片里。` : '。');
}

// The one line under a demo card: how it was planned, how many steps, how close it got, how long the film is.
export function demoMeta(demo) {
  const parts = [demo.kind === 'editor' ? '编辑器方案' : demo.planner === 'agent' ? `Agent${demo.model ? ` · ${demo.model}` : ''}` : '规划器'];
  if (demo.steps) parts.push(`${demo.steps} 步`);
  if (demo.iou) parts.push(`IoU ${demo.iou[0].toFixed(2)} → ${demo.iou[1].toFixed(2)}`);
  if (demo.duration_s) parts.push(`视频 ${formatTime(demo.duration_s)}`);
  return parts.join(' · ');
}

export function jobLabel(job, names = {}) {
  const name = id => names[id] || id || '';
  if (job.kind === 'plan') return `${name(job.asset_id)} → ${name(job.target_id)} · ${PLANNERS[job.planner] || job.planner}${job.model ? ` (${job.model})` : ''}`;
  const what = job.source === 'editor' ? `编辑器方案 · ${name(job.asset_id)}` : `${name(job.asset_id)} → ${name(job.target_id)}`;
  return `演示视频 · ${what} · ${job.quality === 'full' ? '完整' : '预览'}`;
}
