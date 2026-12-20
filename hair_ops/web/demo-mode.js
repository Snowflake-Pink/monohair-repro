import { demoStepsForPlan, demoStepsForTrack, planFingerprint, stepAfter, keyAction, mapTrackStepToPlan, launcherModel, handTrackPlan, trackStepToPlanIndex, planIndexToTrackStep, sampleManualNote } from './demo-core.mjs';
import { templateInfo, ASSET_LABELS } from './diy-workbench.js';
import { OP_LABELS } from './diy-core.mjs';
import { DemoTrackView } from './demo-track-view.js';
const el = (tag, props = {}, ...children) => {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...children);
  return n;
};
const button = (text, action, props = {}) => Object.assign(el('button', {
  type: 'button', textContent: text, ...props
}), {
  onclick: action
});
const sourceKey = s => s?.kind === 'sample' ? `sample:${s.key}` : `plan:${s?.assetId}:${s?.template}`;
export class DemoMode {
  constructor(host) {
    this.host = host;
    this._active = false;
    this.position = 0;
    this.density = 50;
    this.style = 'manual';
    this.samples = [];
    this.generation = 0;
    this.snapshot = host.diy.plan ? host.diy.draftSnapshot() : null;
    this.track = new DemoTrackView({
      request: host.request
    });
    this.track.onStep = i => {
      if (this.usingTrack) {
        this.position = i;
        this.render();
      }
    };
    this.track.onFrame = () => {
      if (this.usingTrack)
        this.updatePlay();
    };
    this.densityInput = el('input', {
      id: 'demo-density', className: 'studio-range', type: 'range', min: 0, max: 100, value: this.density
    });
    this.densityValue = el('output', {htmlFor: 'demo-density'});
    this.densityCount = el('span', {className: 'demo-density-count'});
    this.densityControl = el('div', {className: 'demo-density'},
      el('label', {htmlFor: 'demo-density', textContent: '发丝显示'}),
      this.densityInput, this.densityValue, this.densityCount);
    this.densityInput.addEventListener('input', () => this.setDensity(this.densityInput.valueAsNumber));
    this.launcher = el('dialog', {
      id: 'demo-launcher'
    });
    this.bar = el('section', {
      id: 'demo-bar', className: 'lg-glass', hidden: true, tabIndex: -1
    });
    document.body.append(this.launcher, this.bar);
    // Keep Space available to transport after clicking a control, including after a rerender.
    this.bar.addEventListener('click', event => {
      if (event.target.closest('button') && this.active && !this.launcher.open)
        this.bar.focus({
          preventScroll: true
        });
    });
    this.barObserver = new ResizeObserver(() => this.updateViewportInset());
    this.barObserver.observe(this.bar);
    this.launcher.addEventListener('cancel', e => {
      e.preventDefault();
      this.closeLauncher();
    });
    document.addEventListener('keydown', e => {
      if (!this.active || this.launcher.open || host.isBusy() || this.pending || document.querySelector('dialog[open],.drawer.is-open,[aria-modal="true"]:not([hidden])'))
        return;
      const a = keyAction({
        ...e, key: e.key, altKey: e.altKey, ctrlKey: e.ctrlKey, metaKey: e.metaKey, targetTag: e.target.tagName, targetEditable: e.target.isContentEditable
      });
      if (!a || a.action === 'toggle' && this.style !== 'auto' || a.action === 'jump' && a.index >= this.steps.length)
        return;
      e.preventDefault();
      if (a.action === 'jump')
        this.goTo(a.index);
      else if (a.action === 'toggle')
        this.toggle();
      else
        this[a.action]();
    });
  }
  get active() {
    return this._active;
  }
  get steps() {
    if (this.usingTrack)
      return demoStepsForTrack(this.track.beats || []);
    const steps = demoStepsForPlan(this.host.diy.plan, this.snapshot?.confirmed || []);
    if (this.sample && this.adopted && this.sampleSteps?.length === steps.length) {
      return steps.map((step, i) => ({
        ...step, title: step.label, label: this.sampleSteps[i].title
      }));
    }
    return steps;
  }
  updateViewportInset() {
    if (!this.active)
      return;
    document.body.style.setProperty('--demo-stage-top', `${this.bar.getBoundingClientRect().bottom + 8}px`);
  }
  alignManualStep() {
    const regions = this.host.diy.draftSnapshot().operation.selection?.regions || [];
    if (regions.length === 1 && ['front', 'back', 'left', 'right'].includes(regions[0]))
      this.host.view(regions[0]);
  }
  async models() {
    try {
      this.samples = (await this.host.request('/api/restyle/demos')).demos;
      this.sampleError = '';
    }
    catch (e) {
      this.sampleError = '样例加载失败：' + e.message;
    }
    this.model = launcherModel(this.host.catalog(), this.samples);
  }
  async openLauncher(preset) {
    this.choice = preset?.source || this.source;
    this.choiceStyle = preset?.style || this.style;
    if (!this.launcher.open) {
      this.focusBefore = document.activeElement;
      this.launcher.showModal();
    }
    await this.models();
    if (!this.launcher.open)
      return;
    this.asset = this.choice?.kind === 'plan' ? this.choice.assetId : this.host.diy.activeAsset;
    if (!this.model.assets.some(a => a.id === this.asset && a.ready))
      this.asset = this.model.assets.find(a => a.ready)?.id;
    if (!this.choice)
      this.chooseAsset(this.asset);
    else
      this.renderLauncher();
    // Reopened from 换样例: show the content that is currently being presented.
    this.launcher.querySelector('[data-demo-source][aria-pressed="true"]')?.scrollIntoView({
      block: 'nearest'
    });
  }
  closeLauncher() {
    this.launcher.close();
    this.focusBefore?.focus();
  }
  chooseAsset(id) {
    this.asset = id;
    const templates = this.host.diy.templates(id);
    const first = templates.find(t => ['cut_perm_dye', 'short_curly_cut_perm_dye'].includes(t.id)) || templates[0];
    this.choice = {
      kind: 'plan', assetId: id, template: first?.id || '__draft'
    };
    this.renderLauncher();
  }
  capability(source = this.source) {
    if (source?.kind === 'sample')
      return this.model?.samples.find(s => s.key === source.key) || {
        canAuto: false, canManual: false, manualReason: '样例不存在', autoReason: '样例不存在'
      };
    const ready = this.model?.assets.some(a => a.id === source?.assetId && a.ready);
    return {
      canAuto: ready, canManual: ready, manualReason: '本机缺数据', autoReason: '本机缺数据'
    };
  }
  renderLauncher() {
    const header = el('header', {
      className: 'demo-launcher-header'
    }, el('h2', {
      textContent: '演示模式'
    }), button('✕', () => this.closeLauncher(), {
      id: 'demo-launcher-close', ariaLabel: '关闭演示启动台'
    }));
    const root = el('div', {
      className: 'demo-launcher-content'
    }, el('h3', {
      textContent: '我的头发 · 方案'
    }));
    const footer = el('footer', {
      className: 'demo-launcher-footer'
    });
    // Every choice rerenders the launcher; keep the list where the presenter was looking.
    const scrollTop = this.launcher.querySelector('.demo-launcher-content')?.scrollTop || 0;
    this.launcher.replaceChildren(header, root, footer);
    const assets = el('div', {
      className: 'demo-choices'
    });
    for (const a of this.model.assets.filter(a => a.ready)) {
      const b = button(ASSET_LABELS[a.id] || a.label, () => this.chooseAsset(a.id));
      b.dataset.demoAsset = a.id;
      b.setAttribute('aria-pressed', String(a.id === this.asset));
      assets.append(b);
    }
    root.append(assets);
    const missing = this.model.assets.filter(a => !a.ready);
    if (missing.length)
      root.append(el('p', {
        className: 'demo-missing-assets', textContent: `另有 ${missing.length} 份头发本机缺数据：${missing.map(a => ASSET_LABELS[a.id] || a.label).join('、')}`
      }));
    const plans = el('div', {
      className: 'demo-choices'
    });
    const add = (source, title, sub, poster) => {
      const b = button('', () => {
        this.choice = source;
        this.renderLauncher();
      });
      b.dataset.demoSource = sourceKey(source);
      b.setAttribute('aria-pressed', String(sourceKey(source) === sourceKey(this.choice)));
      if (poster)
        b.append(el('img', {
          src: poster, alt: '', loading: 'lazy'
        }));
      b.append(el('strong', {
        textContent: title
      }), el('small', {
        textContent: sub
      }));
      return b;
    };
    const session = this.host.diy.sessions.get(this.asset);
    if (session)
      plans.append(add({
        kind: 'plan', assetId: this.asset, template: '__draft'
      }, `当前草稿（${session.history.plan.operations.length} 步）`, ''));
    else if (!this.host.diy.templates(this.asset).length) {
      // Heads without templates (KTQ, YTZ, my head): switchAsset restores this browser's saved draft, or starts a
      // one-step draft fitted to this hair.
      let saved = null;
      try {
        saved = this.host.diy.storage?.readDraft(this.asset) || null;
      }
      catch {
        saved = null;
      }
      plans.append(saved
        ? add({ kind: 'plan', assetId: this.asset, template: '__draft' }, `本机草稿（${saved.operations.length} 步）`,
          saved.operations.map(o => OP_LABELS[o.type]).join(' → '))
        : add({ kind: 'plan', assetId: this.asset, template: '__draft' }, '新草稿（1 步）', '平面修剪 · 载入后按这顶头发自动匹配剪线'));
    }
    for (const t of this.host.diy.templates(this.asset))
      plans.append(add({
        kind: 'plan', assetId: this.asset, template: t.id
      }, templateInfo(t.id).title, t.plan.operations.map(o => OP_LABELS[o.type]).join(' → ')));
    root.append(plans, el('h3', {
      textContent: '内置样例 · 预先算好'
    }));
    const samples = el('div', {
      className: 'demo-samples'
    });
    for (const s of this.model.samples)
      samples.append(add({
        kind: 'sample', key: s.key
      }, s.title, `${s.steps} 步 · ${s.canAuto ? '3D 自动回放 ' : ''}${s.canManual ? (s.kind === 'restyle' ? '可动手剪（只含剪烫步骤）' : '可动手剪') : ''}`, s.poster));
    root.append(samples);
    if (this.sampleError)
      root.append(el('p', {
        textContent: this.sampleError, role: 'alert'
      }));
    const cap = this.capability(this.choice), styles = el('div', {
      className: 'demo-choices'
    });
    for (const [style, title] of [['manual', '手动剪 · 逐步动手'], ['auto', '自动步骤 · 播放过程']]) {
      const available = cap[style === 'manual' ? 'canManual' : 'canAuto'];
      const b = button(title, () => {
        this.choiceStyle = style;
        this.renderLauncher();
      }, {
        disabled: !available
      });
      b.dataset.demoStyle = style;
      b.setAttribute('aria-pressed', String(this.choiceStyle === style));
      if (!available)
        b.append(el('small', {
          textContent: cap[style + 'Reason']
        }));
      styles.append(b);
    }
    footer.append(el('h3', {
      textContent: '选择方式'
    }), styles, button('开始演示', () => this.start({
      source: this.choice, style: this.choiceStyle
    }), {
      id: 'demo-start', disabled: this.host.isBusy() || this.pending || !cap[this.choiceStyle === 'manual' ? 'canManual' : 'canAuto']
    }));
    root.scrollTop = scrollTop;
  }
  async task(action) {
    if (this.pending || this.host.isBusy())
      return false;
    this.pending = true;
    this.error = '';
    this.render();
    const generation = this.generation;
    try {
      await action(() => {
        if (generation !== this.generation)
          throw new Error('演示已退出');
      });
      return true;
    }
    catch (e) {
      if (generation === this.generation) {
        this.error = e.message;
        this.host.fail(e);
      }
      return false;
    }
    finally {
      this.pending = false;
      this.render();
      if (this.launcher.open && this.model)
        this.renderLauncher();
    }
  }
  setDensity(percent) {
    this.density = percent;
    this.host.setHairDensity?.(percent);
    this.track.player?.setDensity(percent);
    this.updateDensity();
  }
  updateDensity() {
    const percent = `${this.density}%`;
    this.densityInput.value = this.density;
    this.densityInput.setAttribute('aria-valuetext', percent);
    this.densityValue.value = percent;
    const stats = this.usingTrack ? this.track.player?.densityStats() : this.host.hairDensityStats?.();
    const format = value => value.toLocaleString('zh-CN');
    this.densityCount.textContent = stats ? `${format(stats.visible)} / ${format(stats.total)} 根` : '';
    this.densityCount.title = stats && stats.visible < Math.round(stats.total * this.density / 100)
      ? `当前演示数据最多提供 ${format(stats.available)} 根可显示发丝` : '';
  }
  async start({ source, style }) {
    return this.task(async (check) => {
      await this.models();
      check();
      const cap = this.capability(source);
      if (!cap[style === 'manual' ? 'canManual' : 'canAuto'])
        throw new Error(cap[style + 'Reason']);
      this.closeTrack();
      this.host.armTool(false);
      this.host.player()?.pause();
      this.autoViewChoice = null;
      this.notice = '';
      this.progressNote = '';
      this.source = source;
      this.style = style;
      this.sample = source.kind === 'sample' ? cap : null;
      this.adopted = null;
      this.sampleSteps = null;
      this.sampleNote = '';
      this.position = 0;
      this.title = this.sample?.title || (source.template === '__draft' ? '当前草稿' : templateInfo(source.template).title);
      if (source.kind === 'plan') {
        if (this.host.diy.activeAsset !== source.assetId)
          this.host.diy.switchAsset(source.assetId);
        if (source.template !== '__draft')
          await this.host.diy.useTemplate(source.template);
        check();
        this.host.diy.resetConfirmations();
      }
      if (!this._active)
        this.workbenchDensity = this.host.getHairDensity?.();
      this._active = true;
      this.setDensity(this.density);
      this.host.closeDrawer();
      this.closeLauncher();
      await this.enterStyle(style, 0, check);
      check();
    });
  }
  async ensurePreview() {
    const h = this.host, d = h.diy;
    if (d.displayedMatchesDraft && h.loaded())
      return;
    const plan = d.plan, normalized = await h.validateRemote(plan), fingerprint = planFingerprint(normalized);
    for (const run of h.catalog().history || []) {
      if (run.asset_id !== plan.asset_id || planFingerprint(run.operations.map(o => o.id)) !== planFingerprint(plan.operations.map(o => o.id)))
        continue;
      let saved;
      try {
        saved = await h.request(`/runs/${encodeURIComponent(run.id)}/plan.json`);
      }
      catch {
        continue;
      }
      if (planFingerprint(saved) === fingerprint) {
        await h.loadResult(run.id);
        return;
      }
    }
    await h.runPreview();
  }
  async enterStyle(style, index, check = () => {
  }) {
    const h = this.host, d = h.diy;
    if (style === 'manual') {
      let i = index === 'result' ? d.plan?.operations.length - 1 : index;
      if (this.sample && !this.adopted) {
        const summary = this.sample.kind === 'editor' ? null : (await h.request(`/api/restyle/jobs/${encodeURIComponent(this.sample.planId)}`)).summary;
        const plan = summary ? summary.editable_plan : await h.request(`/restyle/${encodeURIComponent(this.sample.trackId)}/plan.json`);
        check();
        this.sampleNote = sampleManualNote(summary);
        if (!plan)
          throw new Error('这个样例没有可编辑方案');
        await d.adopt(plan);
        check();
        d.resetConfirmations();
        this.adopted = planFingerprint(d.plan);
      }
      if (this.usingTrack)
        i = this.planIndex();
      if (i === 'result')
        i = d.plan.operations.length - 1;
      this.closeTrack();
      h.player()?.pause();
      h.setMode('edit');
      await d.goToStep(Math.max(0, Math.min(i || 0, d.plan.operations.length - 1)));
      await h.waitForSource();
      check();
      this.position = d.draftSnapshot().selectedIndex;
      this.alignManualStep();
    }
    else if (this.sample?.canAuto && (!this.adopted || this.adopted === planFingerprint(d.plan))) {
      // The sample's own pre-computed playback, as long as its plan has not been edited.
      const wasSampleTrack = this.usingTrack && this.trackKind === 'sample';
      const planIndex = this.adopted && !this.usingTrack ? index : null;
      h.armTool(false);
      h.player()?.pause();
      await this.track.open(this.sample, this.density);
      check();
      this.sampleSteps = this.track.m.steps;
      this.usingTrack = true;
      this.trackKind = 'sample';
      const i = planIndex !== null ? this.beatForPlanIndex(planIndex) : wasSampleTrack ? index : 0;
      this.playTrackFrom(i === 'result' ? this.track.beats.length - 1 : i);
    }
    else {
      // The workbench's own plan (or an edited sample): the 3D playback with the hand, or the workbench's animation.
      const planIndex = this.usingTrack ? this.planIndex() : index;
      if (this.autoView === 'process')
        this.notice = this.autoViewChoice ? '' : '这份方案含染发，默认用工作台动画；点「3D 手部演示」看带手的剪烫过程（不含染发）';
      const playedWithHands = this.autoView === 'hands' && await this.openHandTrack(planIndex, check);
      if (!playedWithHands) {
        await this.ensurePreview();
        check();
        this.closeTrack();
        h.setMode('process');
        this.position = planIndex === 'result' ? d.plan.operations.length - 1 : planIndex;
        h.player().seek(h.player().process.operations[this.position]?.start || 0);
        h.player().play();
      }
      if (this.sample)
        h.toast('已按修改后的参数重新生成');
    }
    this.style = style;
  }
  // The auto view of a plan: 'hands' (3D playback with the hand) or 'process' (the workbench's animation). Dye only
  // shows in the workbench's animation, so a plan with dye starts there unless the presenter picked otherwise.
  get autoView() {
    return this.autoViewChoice || (this.host.diy.plan?.operations.some(op => op.type === 'dye') ? 'process' : 'hands');
  }
  // A sample loaded for cutting by hand whose plan has not been edited since: its playback is still its result.
  get sampleUnchanged() {
    return !!(this.sample?.canAuto && this.adopted && this.adopted === planFingerprint(this.host.diy.plan));
  }
  get showingHands() {
    return this.usingTrack && this.trackKind === 'plan';
  }
  async setAutoView(view) {
    if (this.style !== 'auto' || view === (this.showingHands ? 'hands' : 'process'))
      return;
    this.autoViewChoice = view;
    return this.task(async (check) => {
      await this.enterStyle('auto', this.position, check);
    });
  }
  // The plan operation shown at the current position of a track (by step id, else by equal step counts).
  planIndex() {
    const ops = this.host.diy.plan?.operations || [];
    const beats = this.track.beats || [];
    const beat = beats[this.position];
    if (!beat?.step)
      return this.position === beats.length - 1 ? 'result' : 0;
    const byId = trackStepToPlanIndex(ops, beat.step);
    return byId >= 0 ? byId : mapTrackStepToPlan(this.track.m.steps.length, ops.length, beat.step.index);
  }
  beatForPlanIndex(planIndex) {
    const beats = this.track.beats;
    if (planIndex === 'result')
      return beats.length - 1;
    const ops = this.host.diy.plan?.operations || [];
    let step = planIndexToTrackStep(this.track.m.steps, ops, planIndex);
    if (step < 0 && this.track.m.steps.length === ops.length)
      step = planIndex;
    const beat = beats.findIndex(b => b.step && b.step.index === step);
    return beat >= 0 ? beat : 0;
  }
  playTrackFrom(beatIndex) {
    this.position = Math.max(0, Math.min(beatIndex, this.track.beats.length - 1));
    this.track.player.show('play');
    this.track.player.seek(this.track.beats[this.position].start + .02);
    this.track.player.play();
  }
  closeTrack() {
    this.track.close();
    this.usingTrack = false;
    this.trackKind = null;
  }
  // Plays the plan's 3D track with the hand; false (with this.notice saying why) when the plan cannot be shown so.
  async openHandTrack(planIndex, check) {
    const h = this.host;
    const prepared = handTrackPlan(h.diy.plan);
    if (!prepared.plan) {
      this.notice = prepared.reason;
      return false;
    }
    const generation = this.generation;
    let jobId;
    try {
      jobId = await this.ensureHandTrack(prepared.plan, check);
    }
    catch (error) {
      if (generation !== this.generation)
        throw error;
      this.notice = `3D 手部演示没有生成（${error.message}），改用工作台动画`;
      return false;
    }
    finally {
      this.progressNote = '';
    }
    h.armTool(false);
    h.player()?.pause();
    await this.track.open({ trackId: jobId }, this.density);
    check();
    this.usingTrack = true;
    this.trackKind = 'plan';
    this.playTrackFrom(this.beatForPlanIndex(planIndex));
    this.notice = prepared.skipped.length ? '3D 手部演示不含染发；点「工作台动画」可以看染发过程' : '';
    return true;
  }
  // A track job for this exact plan: from this page, from an earlier run on this machine, or generated now.
  async ensureHandTrack(plan, check) {
    const h = this.host;
    this.handTracks ||= new Map();
    const normalized = await h.validateRemote(plan);
    check();
    const key = planFingerprint(normalized);
    if (this.handTracks.has(key))
      return this.handTracks.get(key);
    const { jobs } = await h.request('/api/restyle/jobs');
    for (const job of jobs || []) {
      if (job.kind !== 'track' || job.source !== 'editor' || !job.full_density || job.status !== 'completed' || !job.track || job.asset_id !== plan.asset_id)
        continue;
      const saved = await h.request(`/restyle/${encodeURIComponent(job.id)}/plan.json`).catch(() => null);
      if (saved && planFingerprint(saved) === key) {
        this.handTracks.set(key, job.id);
        return job.id;
      }
    }
    check();
    this.progressNote = '正在生成 3D 手部演示，约 20–40 秒…';
    this.render();
    let job = await h.request('/api/restyle/tracks', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ asset_id: plan.asset_id, plan, full_density: true })
    });
    while (['queued', 'running'].includes(job.status)) {
      await new Promise(resolve => setTimeout(resolve, 1000));
      check();
      job = await h.request(`/api/restyle/jobs/${encodeURIComponent(job.id)}`);
      this.progressNote = `正在生成 3D 手部演示 ${Math.round((job.progress || 0) * 100)}%，约 20–40 秒…`;
      this.render();
    }
    if (job.status !== 'completed' || !job.track)
      throw new Error(job.message || '生成失败');
    this.handTracks.set(key, job.id);
    return job.id;
  }
  async setStyle(style) {
    if (style === this.style)
      return;
    return this.task(async (check) => {
      const cap = this.capability();
      if (!cap[style === 'manual' ? 'canManual' : 'canAuto'])
        throw new Error(cap[style + 'Reason']);
      await this.enterStyle(style, this.position, check);
    });
  }
  async goTo(position) {
    return this.task(check => this.navigate(position, check));
  }
  async navigate(position, check) {
    if (position === null || position !== 'result' && (!Number.isInteger(position) || !this.steps[position]))
      return;
    const h = this.host;
    if (this.usingTrack) {
      if (position === 'result')
        position = this.steps.length - 1;
      this.track.player.show('play');
      this.track.player.seek(this.steps[position].start + .02);
      this.track.player.play();
    }
    else if (position === 'result' && this.sampleUnchanged) {
      // The editable plan lacks the blow-dry and dry trim, so its own preview would not be the sample's result.
      await this.enterStyle('auto', 'result', check);
      return;
    }
    else if (position === 'result') {
      await this.ensurePreview();
      check();
      h.player()?.pause();
      h.setMode('compare');
      h.setStage(h.stageCount() - 1);
    }
    else if (this.style === 'manual') {
      h.setMode('edit');
      await h.diy.goToStep(position);
      await h.waitForSource();
      check();
      this.alignManualStep();
    }
    else {
      h.setMode('process');
      h.player().seek(h.player().process.operations[position].start);
      h.player().play();
    }
    this.position = position;
  }
  async next() {
    return this.task(async (check) => {
      if (this.position === 'result')
        return;
      if (this.style === 'manual') {
        const nav = this.host.diy.confirmStep();
        if (nav.nextId)
          await this.navigate(nav.index + 1, check);
        else {
          await this.enterStyle('auto', 0, check);
        }
      }
      else
        await this.navigate(this.usingTrack ? Math.min(this.steps.length - 1, this.position + 1) : stepAfter(this.position, this.steps.length, 1), check);
    });
  }
  async prev() {
    return this.goTo(this.usingTrack ? Math.max(0, this.position - 1) : stepAfter(this.position, this.steps.length, -1));
  }
  async first() {
    return this.goTo(0);
  }
  async last() {
    return this.goTo(this.usingTrack ? this.steps.length - 1 : 'result');
  }
  toggle() {
    const p = this.usingTrack ? this.track.player : this.host.player();
    if (p.playing)
      p.pause();
    else {
      if (p.time >= (p.process?.duration ?? this.track.m?.duration ?? Infinity))
        p.seek(0);
      p.play();
    }
    this.updatePlay();
  }
  exit() {
    this.generation++;
    this._active = false;
    this.closeTrack();
    if (this.workbenchDensity != null)
      this.host.setHairDensity?.(this.workbenchDensity);
    this.workbenchDensity = null;
    this.notice = '';
    this.progressNote = '';
    this.host.armTool(false);
    this.bar.hidden = true;
    document.body.classList.remove('demo-active', 'demo-manual', 'demo-auto', 'demo-track-active');
    document.body.style.removeProperty('--demo-stage-top');
    if (this.launcher.open)
      this.closeLauncher();
    if (this.host.getMode() !== 'edit')
      this.host.diy.requestEditView().catch(error => this.host.fail(error));
  }
  onDraft(snapshot) {
    this.snapshot = snapshot;
    if (this.active && this.style === 'manual' && !this.pending)
      this.position = snapshot.selectedIndex;
    this.render();
  }
  onTransport(state) {
    if (this.active && !this.pending && !this.usingTrack && this.style === 'auto' && this.host.getMode() === 'process') {
      const changed = this.position !== state.operation.index;
      this.position = state.operation.index;
      if (changed)
        this.render();
      else
        this.updatePlay();
    }
  }
  onModeChange() {
    this.render();
  }
  onBusy(value) {
    this.busy = value;
    this.render();
    if (this.launcher.open && this.model)
      this.renderLauncher();
  }
  updatePlay() {
    const b = this.bar.querySelector('#demo-play');
    if (b)
      b.textContent = (this.usingTrack ? this.track.player : this.host.player())?.playing ? '暂停' : '播放';
  }
  render() {
    if (!this.active)
      return;
    const focused = this.bar.contains(document.activeElement);
    const densityFocused = document.activeElement === this.densityInput;
    this.bar.hidden = false;
    document.body.classList.add('demo-active');
    document.body.classList.toggle('demo-manual', this.style === 'manual');
    document.body.classList.toggle('demo-auto', this.style === 'auto');
    const cap = this.capability(), h = this.host, blocked = this.pending || this.busy || h.isBusy(), tool = h.toolState();
    const controls = el('div', {
      className: 'demo-bar-controls'
    });
    const extras = el('div', {
      className: 'demo-track-controls'
    });
    const add = (id, text, fn, disabled = false) => {
      const b = button(text, fn, {
        id, disabled: blocked || disabled
      });
      (id.startsWith('demo-show-') || id.startsWith('demo-view-') || id === 'demo-follow' ? extras : controls).append(b);
      return b;
    };
    controls.append(el('strong', {
      id: 'demo-title', textContent: this.title
    }));
    for (const style of ['manual', 'auto']) {
      const b = add('demo-style-' + style, style === 'manual' ? '手动' : '自动', () => this.setStyle(style), !cap[style === 'manual' ? 'canManual' : 'canAuto']);
      b.setAttribute('aria-pressed', String(this.style === style));
      b.title = b.disabled ? cap[style + 'Reason'] || '' : '';
    }
    add('demo-prev', '‹ 上一步', () => this.prev(), this.position === 0);
    add('demo-next', this.style === 'manual' ? (this.position === this.steps.length - 1 ? '完成并预览 ›' : '完成本步 ›') : '下一步 ›', () => this.next(), this.position === 'result' || this.usingTrack && this.position === this.steps.length - 1);
    if (this.style === 'auto')
      add('demo-play', '播放', () => this.toggle());
    else {
      const b = add('demo-tool', tool.armed ? '放下工具' : (tool.name === '剪刀' ? '✂ ' : '') + '拿起' + tool.name, () => {
        h.armTool(!tool.armed);
        this.render();
      }, !tool.available || this.position === 'result');
      b.title = tool.available ? '' : '这一步用右侧参数调节';
    }
    add('demo-switch', '换样例', () => this.openLauncher({
      source: this.source, style: this.style
    }));
    const exit = add('demo-exit', '退出演示', () => this.exit());
    exit.disabled = false;
    const steps = el('nav', {
      id: 'demo-steps', ariaLabel: '演示步骤'
    });
    const step = (s, i) => {
      const b = button((s.confirmed ? '✓ ' : typeof i === 'number' ? `${i + 1} ` : '') + s.label, () => this.goTo(i), {
        disabled: blocked
      });
      b.title = s.title || s.label;
      b.dataset.demoStep = i;
      b.setAttribute('aria-current', i === this.position ? 'step' : 'false');
      steps.append(b);
    };
    this.steps.forEach((s, i) => step(s, i));
    if (!this.usingTrack)
      step({
        label: '结果', title: this.sampleUnchanged ? '跳到样例回放里的剪前 / 剪后' : '剪前 / 剪后对比'
      }, 'result');
    if (this.style === 'auto' && this.trackKind !== 'sample') {
      for (const [view, label] of [['process', '工作台动画'], ['hands', '3D 手部演示']]) {
        const b = add('demo-view-' + view, label, () => this.setAutoView(view));
        b.setAttribute('aria-pressed', String((this.showingHands ? 'hands' : 'process') === view));
      }
    }
    if (this.usingTrack) {
      for (const [value, label] of [['before', '剪前'], ['play', '过程'], ['after', '剪后'], ['target', '目标']]) {
        if (value === 'target' && !this.track.m.target)
          continue;
        const b = add('demo-show-' + value, label, () => {
          this.track.player.show(value);
          this.render();
        });
        b.setAttribute('aria-pressed', String(this.track.player.showing === value));
      }
      const b = add('demo-follow', '跟随镜头', () => {
        this.track.player.setFollow(!this.track.player.follow);
        this.render();
      });
      b.setAttribute('aria-pressed', String(this.track.player.follow));
    }
    const hints = {
      cut_plane: '点「拿起剪刀」，在头发上拖动定剪线，松手写入本步', cut_length: '点「拿起剪刀」，拖到发丝上定保留长度', perm: '点「拿起卷杠」，拖到发尾定卷烫范围', dye: '点「拿起染刷」，在头发上涂出要染的发束'
    };
    const hint = el('p', {
      id: 'demo-hint', role: 'status', textContent: this.error || (blocked ? this.progressNote || '正在计算预览，约 20–30 秒…' : this.style === 'manual' ? [hints[this.snapshot?.operation.type] || '这一步用右侧参数调节，再点「完成本步」', this.sample && this.adopted ? this.sampleNote : ''].filter(Boolean).join(' · ') : ['点击步骤跳转 · 空格播放或暂停', this.notice].filter(Boolean).join(' · '))
    });
    const scroll = this.bar.querySelector('#demo-steps')?.scrollLeft || 0;
    this.bar.replaceChildren(el('canvas', {
      className: 'lg-lens-canvas'
    }), controls, el('div', {
      className: 'demo-bar-navigation'
    }, steps, extras), this.densityControl, hint);
    this.updateDensity();
    steps.scrollLeft = scroll;
    const current = steps.querySelector('[aria-current="step"]');
    if (current) {
      if (current.offsetLeft < steps.scrollLeft)
        steps.scrollLeft = current.offsetLeft;
      else if (current.offsetLeft + current.offsetWidth > steps.scrollLeft + steps.clientWidth)
        steps.scrollLeft = current.offsetLeft + current.offsetWidth - steps.clientWidth;
    }
    if (densityFocused && !this.launcher.open)
      this.densityInput.focus({preventScroll: true});
    else if (focused && !this.launcher.open)
      this.bar.focus({
        preventScroll: true
      });
    this.updateViewportInset();
    this.updatePlay();
  }
}
