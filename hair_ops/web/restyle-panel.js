// Target-driven planning (planner or agent) and procedure films in the workbench. The panel owns its markup in
// workbench.html (#restyle-panel); the editor is reached only through the callbacks app.js passes in.
import {STATUS, adoptNote, chapterItems, currentChapter, demoMeta, jobLabel, metricRows, stepDetail} from './restyle-core.mjs';

const POLL_MS = 1500;
const post = (request, url, body) => request(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
const el = (tag, props = {}, ...children) => { const node = Object.assign(document.createElement(tag), props); node.append(...children); return node; };

export class RestylePanel {
  constructor(root, {catalog, activeAsset, adopt, editorPlan, request, onError}) {
    this.root = root; this.catalog = catalog; this.activeAsset = activeAsset; this.adoptPlan = adopt; this.editorPlan = editorPlan;
    this.request = request; this.onError = onError || console.error;
    this.job = null; this.plan = null; this.timer = null; this.capabilities = null;
    this.$ = id => root.querySelector('#' + id);
    for (const input of root.querySelectorAll('input[name="restyle-planner"]')) input.onchange = () => this.syncForm();
    this.$('restyle-plan').onclick = () => this.startPlan().catch(e => this.fail(e));
    this.$('restyle-film-editor').onclick = () => this.startEditorFilm().catch(e => this.fail(e));
    this.$('restyle-film-preview').onclick = () => this.startFilm('preview').catch(e => this.fail(e));
    this.$('restyle-film-full').onclick = () => this.startFilm('full').catch(e => this.fail(e));
    this.$('restyle-adopt').onclick = () => this.adopt().catch(e => this.fail(e));
    this.$('restyle-film-adopt').onclick = () => this.adoptFilmPlan().catch(e => this.fail(e));
    this.$('restyle-cancel').onclick = () => this.cancel().catch(e => this.fail(e));
    this.$('restyle-history-refresh').onclick = () => this.history().catch(e => this.fail(e));
    const video = this.$('restyle-video');
    video.addEventListener('timeupdate', () => this.markChapter());
    video.addEventListener('seeked', () => this.markChapter());
    root.addEventListener('pointerenter', () => this.syncTargets());
    root.addEventListener('focusin', () => this.syncTargets());
    this.ready = this.init();
  }

  async init() {
    this.capabilities = await this.request('/api/restyle/capabilities');
    const agent = this.root.querySelector('input[name="restyle-planner"][value="agent"]');
    agent.disabled = !this.capabilities.agent;
    this.$('restyle-model').replaceChildren(...this.capabilities.models.map(m => new Option(m, m)));
    const notes = [];
    if (!this.capabilities.agent) notes.push(this.capabilities.agent_reason);
    if (!this.capabilities.film) notes.push(this.capabilities.film_reason);
    const q = this.capabilities.quality;
    notes.push(`演示视频在${this.capabilities.where}的 CPU 上渲染（${this.capabilities.workers} 个进程）：预览 ${q.preview.strands.toLocaleString('zh-CN')} 根发丝、${q.preview.size}，`
               + `完整 ${q.full.strands.toLocaleString('zh-CN')} 根、${q.full.size}，完整版要几十分钟。`);
    this.$('restyle-capability').textContent = notes.join(' ');
    this.syncTargets(); this.syncForm();
    await Promise.all([this.history(), this.loadDemos()]);
    const linked = new URLSearchParams(location.search).get('restyle');     // ?restyle=<job id> opens a plan or a film
    if (linked && /^[a-f0-9]{32}$/.test(linked)) { await this.open(linked); this.root.scrollIntoView({block: 'start'}); }
  }

  names() { return this.catalog()?.asset_names || {}; }

  installed(assetId) { return Boolean(assetId && this.catalog()?.assets?.includes(assetId)); }   // a demo may need an asset this machine lacks

  syncTargets() {
    const catalog = this.catalog(); if (!catalog) return;
    const active = this.activeAsset(), select = this.$('restyle-target'), keep = select.value;
    const options = catalog.assets.filter(id => id !== active).map(id => new Option(this.names()[id] && this.names()[id] !== id ? `${id} · ${this.names()[id]}` : id, id));
    select.replaceChildren(...options);
    if (options.some(o => o.value === keep)) select.value = keep;
    this.$('restyle-source').textContent = active ? `现在的头发：${active}` : '先在左侧选择一份头发';
    this.syncForm();
  }

  syncForm() {
    const agent = this.root.querySelector('input[name="restyle-planner"]:checked')?.value === 'agent';
    for (const id of ['restyle-model-field', 'restyle-budget-field', 'restyle-request-field']) this.$(id).hidden = !agent;
    const running = this.job && ['queued', 'running'].includes(this.job.status);
    this.$('restyle-plan').disabled = running || !this.activeAsset() || !this.$('restyle-target').value;
    this.$('restyle-film-editor').disabled = running || !this.capabilities?.film || !this.activeAsset();
    const planReady = this.plan?.status === 'completed';
    this.$('restyle-film-preview').disabled = this.$('restyle-film-full').disabled =
      running || !planReady || !this.capabilities?.film || this.plan?.renderable === false;
    this.$('restyle-adopt').disabled = running || !planReady || !this.installed(this.plan?.summary?.editable_plan?.asset_id);
    this.$('restyle-film-adopt').disabled = !this.installed(this.filmJob?.asset_id);
  }

  fail(error) { this.$('restyle-job-message').textContent = error.message || String(error); this.onError(error); this.syncForm(); }

  async startPlan() {
    const planner = this.root.querySelector('input[name="restyle-planner"]:checked').value;
    const body = {asset_id: this.activeAsset(), target_id: this.$('restyle-target').value, planner, perm: this.$('restyle-perm').checked};
    if (planner === 'agent') Object.assign(body, {model: this.$('restyle-model').value, budget_usd: Number(this.$('restyle-budget').value),
                                                   request: this.$('restyle-request').value});
    this.track(await post(this.request, '/api/restyle/plans', body));
  }

  async startFilm(quality) {
    if (this.plan?.status !== 'completed') return;
    this.track(await post(this.request, '/api/restyle/films', {plan_job: this.plan.id, quality}));
  }

  async startEditorFilm() {
    const plan = await this.editorPlan();
    this.track(await post(this.request, '/api/restyle/films', {asset_id: plan.asset_id, plan, quality: 'preview'}));
  }

  // The first click arms the button; the second, within 4 s, replaces the editor's draft.
  confirmed(button) {
    const label = button.dataset.label || (button.dataset.label = button.textContent);
    if (button.dataset.armed !== 'true') {
      button.dataset.armed = 'true'; button.textContent = '再点一次：替换当前草稿';
      setTimeout(() => { button.dataset.armed = ''; button.textContent = label; }, 4000);
      return false;
    }
    button.dataset.armed = ''; button.textContent = label;
    return true;
  }

  async adopt() {
    const summary = this.plan?.summary; if (!summary?.editable_plan || !this.confirmed(this.$('restyle-adopt'))) return;
    await this.adoptPlan(summary.editable_plan);
    this.$('restyle-adopt-note').textContent = '已载入编辑器，可以逐步查看和修改；' + adoptNote(summary);
  }

  async adoptFilmPlan() {                                           // the plan an editor film was made from
    if (this.filmJob?.source !== 'editor' || !this.confirmed(this.$('restyle-film-adopt'))) return;
    const plan = await this.request(`/restyle/${this.filmJob.id}/plan.json`);
    await this.adoptPlan(plan);
    this.$('restyle-film-note').textContent = `已载入编辑器：${plan.operations.length} 步，可以逐步查看和修改。`;
  }

  async loadDemos() {
    const {demos} = await this.request('/api/restyle/demos');
    this.$('restyle-demos-wrap').hidden = !demos.length;
    this.$('restyle-demos').replaceChildren(...demos.map((demo, i) => el('li', {}, Object.assign(
      el('button', {type: 'button', className: 'restyle-demo'},
        demo.poster ? el('img', {src: demo.poster, alt: '', loading: 'lazy', width: 640, height: 360}) : el('span', {className: 'restyle-demo-blank'}),
        el('b', {textContent: demo.title}), el('span', {className: 'restyle-demo-blurb', textContent: demo.blurb}),
        el('small', {textContent: demoMeta(demo)})),
      {onclick: () => this.openDemo(demo, i).catch(e => this.fail(e))}))));
  }

  async openDemo(demo, index) {
    await this.open(demo.film_id);
    this.$('restyle-demos').querySelectorAll('.restyle-demo').forEach((b, i) => b.setAttribute('aria-pressed', String(i === index)));
    this.$(demo.kind === 'editor' ? 'restyle-film' : 'restyle-result').scrollIntoView({block: 'start', behavior: 'smooth'});
  }

  async cancel() { if (this.job) this.show(await post(this.request, `/api/restyle/jobs/${this.job.id}/cancel`, {})); }

  track(job) { this.show(job); clearTimeout(this.timer); this.poll(); }

  async poll() {
    if (!this.job) return;
    try { this.show(await this.request(`/api/restyle/jobs/${this.job.id}`)); }
    catch (error) { this.fail(error); return; }
    if (['queued', 'running'].includes(this.job.status)) this.timer = setTimeout(() => this.poll(), POLL_MS);
    else this.history().catch(e => this.fail(e));
  }

  show(job) {
    this.job = job;
    this.$('restyle-job').hidden = Boolean(job.demo || job.demo_of);       // a demo has no run to report on
    this.$('restyle-job-label').textContent = `${jobLabel(job, this.names())} · ${STATUS[job.status] || job.status}`;
    this.$('restyle-job-progress').value = job.progress || 0;
    this.$('restyle-job-message').textContent = job.message || '';
    this.$('restyle-cancel').hidden = !['queued', 'running'].includes(job.status);
    const log = this.$('restyle-log'), atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
    log.textContent = (job.log || []).join('\n'); if (atEnd) log.scrollTop = log.scrollHeight;
    if (job.kind === 'plan' && job.status === 'completed') this.showPlan(job);
    if (job.kind === 'film' && job.status === 'completed' && job.video) this.showFilm(job).catch(e => this.fail(e));
    this.syncForm();
  }

  showPlan(job) {
    this.plan = job; const s = job.summary; if (!s) return;
    this.$('restyle-result').hidden = false;
    this.$('restyle-result-title').textContent = s.title;
    const metric = s.metrics?.result;
    this.$('restyle-result-meta').textContent = jobLabel(job, this.names()) + (metric ? ` · 轮廓 IoU ${metric.iou_mean.toFixed(2)}` : '');
    const rows = metricRows(s.metrics);
    this.$('restyle-metrics-body').replaceChildren(...rows.map(r => el('tr', {className: r.key === 'result' ? 'best' : r.key === 'ceiling' ? 'ref' : ''},
      el('th', {scope: 'row', textContent: r.label}), el('td', {textContent: r.mean}), ...r.views.map(v => el('td', {textContent: v})),
      el('td', {textContent: r.width}))));
    this.$('restyle-steps').replaceChildren(...s.steps.map(step => el('li', {className: step.editable ? 'editable' : 'filmed'},
      el('span', {className: 'phase', textContent: step.phase || ''}), el('b', {textContent: step.title}),
      el('small', {textContent: stepDetail(step)}))));
    const agent = s.agent ? `Agent（${s.agent.model}）的说明：${s.agent.summary || '无'}` : '';
    const cost = job.agent_run?.cost_usd != null ? ` 花费 $${Number(job.agent_run.cost_usd).toFixed(2)}，${job.agent_run.num_turns} 轮。` : '';
    this.$('restyle-agent-summary').textContent = agent + cost;
    this.$('restyle-agent-summary').hidden = !agent;
    const notes = [this.installed(s.editable_plan?.asset_id) || !s.editable_plan ? adoptNote(s)
                   : `本机没有安装 ${s.editable_plan.asset_id}，不能载入编辑器；步骤和视频照常可看。`];
    if (job.renderable === false) notes.push(`重新生成演示视频需要这个示例的完整规划数据（${job.render_from}），本机没有；可以直接看下面的视频。`);
    this.$('restyle-adopt-note').textContent = notes.join(' ');
    const link = this.$('restyle-download-plan'); link.href = `/restyle/${job.id}/plan.json`; link.hidden = false;
    this.syncForm();
  }

  async showFilm(job) {
    if (this.shownFilm === job.id) return;
    this.shownFilm = job.id;
    const video = this.$('restyle-video'), base = `/restyle/${job.id}/`;
    this.$('restyle-film').hidden = false;
    this.$('restyle-film-title').textContent = jobLabel(job, this.names()) + (job.size_mb ? ` · ${job.size_mb} MB` : '');
    this.filmJob = job;
    this.$('restyle-film-actions').hidden = job.source !== 'editor';
    this.$('restyle-film-note').textContent = job.source === 'editor' && !this.installed(job.asset_id)
      ? `本机没有安装 ${job.asset_id}，不能载入编辑器。` : '';
    video.poster = job.poster ? base + job.poster : '';
    video.src = base + job.video;
    let chapters = [];
    if (job.chapters) { try { chapters = (await this.request(base + job.chapters)).chapters; } catch { chapters = []; } }
    this.chapters = chapterItems(chapters);
    this.$('restyle-chapters').replaceChildren(...this.chapters.map((c, i) => el('li', {},
      Object.assign(el('button', {type: 'button', className: 'chapter'}, el('span', {className: 'time', textContent: c.time}),
        el('b', {textContent: c.title}), el('small', {textContent: c.detail})), {onclick: () => this.seek(i)}))));
    this.markChapter();
  }

  seek(i) {
    const video = this.$('restyle-video'); video.currentTime = this.chapters[i].start;
    const playing = video.play(); if (playing?.catch) playing.catch(() => {});
    this.markChapter();
  }

  markChapter() {
    if (!this.chapters?.length) return;
    const current = currentChapter(this.chapters, this.$('restyle-video').currentTime);
    this.$('restyle-chapters').querySelectorAll('.chapter').forEach((b, i) => b.setAttribute('aria-current', String(i === current)));
  }

  async history() {
    const {jobs} = await this.request('/api/restyle/jobs');
    const list = this.$('restyle-history');
    if (!jobs.length) { list.replaceChildren(el('li', {className: 'hint', textContent: '还没有规划或演示视频。'})); return; }
    list.replaceChildren(...jobs.map(job => el('li', {}, Object.assign(el('button', {type: 'button'},
      el('b', {textContent: jobLabel(job, this.names())}),
      el('small', {textContent: `${STATUS[job.status] || job.status} · ${(job.created_at || '').replace('T', ' ')}`})),
      {onclick: () => this.open(job.id).catch(e => this.fail(e))}))));
  }

  async open(id) {
    const job = await this.request(`/api/restyle/jobs/${id}`);
    if (job.kind === 'film' && job.plan_job) {                      // its plan too, so the steps sit beside the video
      try { this.showPlan(await this.request(`/api/restyle/jobs/${job.plan_job}`)); } catch { /* plan removed */ }
    } else if (job.kind === 'film') {                               // an editor plan's film: no planning result belongs to it
      this.plan = null; this.$('restyle-result').hidden = true;
    }
    this.track(job);
  }
}
