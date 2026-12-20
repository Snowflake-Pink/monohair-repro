import { OP_LABELS } from './diy-core.mjs';
export const planFingerprint = value => JSON.stringify(value, (key, item) => item && typeof item === 'object' && !Array.isArray(item) ? Object.fromEntries(Object.keys(item).sort().map(k => [k, item[k]])) : item);
export function demoStepsForPlan(plan, confirmedIds = []) {
  return (plan?.operations || []).map((op, index) => ({
    index, id: op.id, type: op.type, label: OP_LABELS[op.type], confirmed: confirmedIds.includes(op.id)
  }));
}
export function demoStepsForTrack(beats) {
  return beats.map((beat, index) => ({
    index, kind: beat.kind, label: beat.title, start: beat.start
  }));
}
export function stepAfter(current, count, delta) {
  const i = (current === 'result' ? count : current) + delta;
  return i < 0 || i > count ? null : i === count ? 'result' : i;
}
export function stepAtTime(starts, time) {
  let i = 0;
  starts.forEach((start, j) => {
    if (start <= time + 1e-3)
      i = j;
  });
  return i;
}
export function keyAction(e) {
  if (e.altKey || e.ctrlKey || e.metaKey || e.targetEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.targetTag?.toUpperCase()))
    return null;
  if (e.key === ' ' && ['BUTTON', 'A'].includes(e.targetTag?.toUpperCase()))
    return null;
  const action = {
    ArrowRight: 'next', PageDown: 'next', ArrowLeft: 'prev', PageUp: 'prev', Home: 'first', End: 'last', ' ': 'toggle'
  }[e.key];
  return action ? {
    action
  } : /^[1-9]$/.test(e.key) ? {
    action: 'jump', index: Number(e.key) - 1
  } : null;
}
export function mapTrackStepToPlan(trackStepCount, planOpCount, index) {
  return trackStepCount === planOpCount && Number.isInteger(index) && index >= 0 && index < planOpCount ? index : 0;
}
export function launcherModel(catalog, demos) {
  const ready = id => catalog.assets.includes(id) && (catalog.asset_ready === undefined || catalog.asset_ready?.[id] === true);
  return {
    assets: catalog.assets.map(id => ({
      id, label: catalog.asset_names?.[id] || id, ready: ready(id)
    })), samples: demos.map(d => {
      const canManual = ready(d.asset_id) && (d.kind === 'editor' || !!d.plan_id);
      return {
        key: d.key, title: d.title, poster: d.poster, steps: d.steps, assetId: d.asset_id, kind: d.kind, trackId: d.track_id, fullTrack: d.full_track === true, planId: d.plan_id, canAuto: !!d.track_id, canManual, manualReason: canManual ? '' : !ready(d.asset_id) ? `本机没有 ${d.asset_id} 的头发数据，只能自动播放` : '这个样例没有可编辑方案', autoReason: d.track_id ? '' : '这个样例没有 3D 步骤数据'
      };
    })
  };
}

// ---- hand playback of the workbench's own plan -------------------------------------------------------------------
// The 3D step player with the hand (hair_ops.film.track) shows cuts, thinning and perms. It skips dye, shows all
// perms as one step after the cuts, and accepts only dry trims (cut_length with a length map) after a perm; its perm
// model reads pitch_mm, which the workbench leaves out for planar winding (meaning 0, as in operators.py).
const isCut = op => op.type.startsWith('cut_') || op.type === 'thin';

export function handTrackPlan(plan) {
  const ops = plan?.operations || [];
  const kept = ops.filter(op => op.type !== 'dye');
  const skipped = ops.filter(op => op.type === 'dye').map(op => op.id);
  if (!kept.some(op => isCut(op) || op.type === 'perm'))
    return {plan: null, skipped, reason: '这份方案没有剪或烫的步骤，3D 手部演示只演剪和烫'};
  const firstPerm = kept.findIndex(op => op.type === 'perm');
  if (firstPerm >= 0 && kept.slice(firstPerm).some(op => op.type !== 'perm' && !(op.type === 'cut_length' && op.length_map)))
    return {plan: null, skipped, reason: '烫发之后还有剪发步骤，3D 手部演示演不了，改用工作台动画'};
  const operations = kept.map(op => op.type === 'perm' && op.pitch_mm === undefined
    ? {...op, pitch_mm: 0}
    : op);
  return {plan: {...plan, operations}, skipped, reason: ''};
}

// Which plan operation a track step shows: the same id, or the first perm for the combined perm step; -1 if none.
export function trackStepToPlanIndex(ops, step) {
  if (!step)
    return -1;
  const byId = ops.findIndex(op => op.id === step.id);
  if (byId >= 0)
    return byId;
  return step.type === 'perm' || step.kind === 'perm' ? ops.findIndex(op => op.type === 'perm') : -1;
}

// Which track step shows plan operation i: the same id, the combined perm step, or for a dye step (not in the track)
// the nearest earlier operation that is in it; -1 if none.
export function planIndexToTrackStep(steps, ops, i) {
  for (let j = Math.min(i, ops.length - 1); j >= 0; j--) {
    const op = ops[j];
    let s = steps.findIndex(step => step.id === op.id);
    if (s < 0 && op.type === 'perm')
      s = steps.findIndex(step => step.type === 'perm' || step.kind === 'perm');
    if (s >= 0)
      return s;
  }
  return -1;
}

// What cutting a planner sample by hand leaves out. Its editable plan keeps the cuts and perms; the blow-dry along the
// target's flow (filmed only when there is no perm) and the dry trim with per-strand length maps exist only in the
// sample's playback. '' when nothing is left out.
export function sampleManualNote(summary) {
  const ops = summary?.editable_plan?.operations;
  if (!ops)
    return '';
  const left = [summary.has_styling && !summary.perm && '吹干定型', summary.has_dry_trim && '干剪修形'].filter(Boolean);
  if (!left.length)
    return '';
  const perms = ops.filter(op => op.type === 'perm').length;
  return `手动只含 ${ops.length - perms} 步剪发${perms ? `和 ${perms} 步烫发` : ''}，${left.join('、')}只在自动回放里；「结果」看的是回放里的剪前 / 剪后`;
}
