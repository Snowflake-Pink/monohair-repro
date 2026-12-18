import {retainConfirmed, stepNavigation} from './workbench-steps.mjs';
import {
  OP_LABELS,
  PlanHistory,
  validateDIYPlan,
  createOperation,
  addOperation,
  removeOperation,
  duplicateOperation,
  moveOperation,
  operationSummary,
  selectOperationRegion,
  setOperationRootBrush,
  clearOperationRootBrushFilter,
  historyActionForKey,
} from './diy-core.mjs';
import { DIYStorage } from './diy-storage.mjs';
import { renderOperationEditor } from './diy-editor.js';
import { animateFlipList, triggerToolPulse } from './workbench-widgets.js';

const clone = value => JSON.parse(JSON.stringify(value));
const keyboardOwners = new WeakMap();
const combinedIds = ['cut_perm_dye', 'short_curly_cut_perm_dye'];
const presets = {
  cut_perm_dye: ['剪 → 烫 → 染 · 完整流程', '同一份头发依次齐剪、发尾烫、局部挑染，生成后可从头连续重放三个过程。'],
  short_curly_cut_perm_dye: ['短卷发 · 剪 → 烫 → 染', '保留同一份方案里的修剪、烫发和染发步骤，连续回放。'],
  diy_local_dye: ['仅染发示例：后区雾紫', '这份模板只有染发。要保留已有剪烫步骤，请在当前方案中追加染发。'],
  cut_and_tip_perm: ['一刀齐 + 发尾平卷', '先把越过剪线的头发修短，再把发尾卷起来。'],
  lift_and_spiral: ['右区提拉 + 螺旋卷', '提起右侧发束剪切，再做沿卷杠推进的螺旋卷。'],
  back_only: ['仅后区剪烫', '只处理后面的头发，前面与两侧保持原样。'],
  uniform_layer: ['等保留长度', '从发根沿着发丝量，保留相同的目标长度。'],
  controlled_thinning: ['可复现的随机打薄', '选一部分发丝剪短，观察长度分布的变化。'],
  diy_back_curl_left_cut: ['DIY 示例：后区大卷 + 左区修短', '后区先剪再烫，左区另外按长度修剪，体验三个独立步骤。'],
  diy_local_back_brush: ['局部画笔示例：后区一小束修短', '只修剪画笔圈定的后区发束；示例保留了添加和减去选点，可以继续涂选。'],
  short_curly_cut_perm: ['短卷发修剪 + 发尾烫', '轻修短卷发的长发尾，再增加发尾卷曲。'],
};
export const ASSET_LABELS = {
  big_wavy1: '长卷发 · 原始头模',
  short_curly1: '短卷发 · 原始头模',
  me_big_wavy1: '我的头部 · 长卷发',
  ktq_head: 'KTQ · 短发',
  ktq_long: 'KTQ · 长发',
  ytz_head: 'YTZ · 原始发型',
};
export function templateInfo(id) { return {title: presets[id]?.[0] || id, description: presets[id]?.[1] || ''}; }
const fingerprint = value => JSON.stringify(value, function (key, item) {
  return item && typeof item === 'object' && !Array.isArray(item)
    ? Object.fromEntries(Object.keys(item).sort().map(k => [k, item[k]]))
    : item;
});

function opIconSvg(type) {
  if (type === 'perm') {
    return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 17c-2.5 0-4-1.6-4-3.8C5 10.6 7.3 9 10.5 9c3.6 0 6.5 2.2 6.5 5 0 2.5-2.1 4.2-4.8 4.2-2.2 0-3.7-1.4-3.7-3.1 0-1.6 1.3-2.6 2.9-2.6 1.4 0 2.4.8 2.4 2"/></svg>`;
  }
  if (type === 'dye') {
    return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3.2C12 3.2 6 10.4 6 14.5a6 6 0 0 0 12 0C18 10.4 12 3.2 12 3.2z"/></svg>`;
  }
  if (type === 'thin') {
    return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M7 6v6M11 6v6M15 6v6M19 6v6M5 17l14-6"/></svg>`;
  }
  return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><g class="blade-top"><circle cx="6" cy="6" r="2.7"/><path d="M8.1 7.9 19 17.5"/></g><g class="blade-bot"><circle cx="6" cy="18" r="2.7"/><path d="M8.1 16.1 19 6.5"/></g></svg>`;
}

/** User-owned drafts are separate from whichever result the viewer is showing. */
export class DIYWorkbench {
  constructor(container, { onRun, onStatus, validateRemote, exportRemote, onDraftChange, onInspect, onColorPreview, fitOperation }) {
    this.container = container;
    this.fitOperation = fitOperation;
    this.onRun = onRun;
    this.onStatus = onStatus;
    this.validateRemote = validateRemote;
    this.exportRemote = exportRemote;
    this.onDraftChange = onDraftChange;
    this.onInspect = onInspect;
    this.onColorPreview = onColorPreview;
    this.sessions = new Map();
    this.busy = false;
    this.jsonDirty = false;
    this.displayed = null;

    container.innerHTML = `
      <section class="float-panel step-rail lg-glass" id="step-rail" data-lg-bevel="22" data-lg-ref="32" data-lg-rad="24" aria-labelledby="steps-title">
        <canvas class="lg-lens-canvas"></canvas>
        <div class="rail-header">
          <div class="rail-title-group">
            <span class="drag-grip grip-dots" id="grip-left" title="拖动调整步骤面板位置，靠边自动吸附，双击复位" aria-label="拖动步骤面板">⋮⋮</span>
            <h2 class="rail-title" id="steps-title">造型步骤</h2>
          </div>
          <span id="step-count" class="step-count"></span>
        </div>
        <ol id="operation-list" class="operation-list"></ol>
        <div class="rail-add-row" aria-label="追加造型步骤">
          <button type="button" class="add-tool-btn" id="add-cut" title="追加一步剪发">${opIconSvg('cut_plane')}<span>+ 剪发</span></button>
          <button type="button" class="add-tool-btn" id="add-perm" title="追加一步烫发">${opIconSvg('perm')}<span>+ 烫发</span></button>
          <button type="button" class="add-tool-btn" id="add-dye" title="追加一步染发">${opIconSvg('dye')}<span>+ 染发</span></button>
        </div>
      </section>

      <section class="float-panel inspector-card lg-glass" id="inspector-card" data-lg-bevel="22" data-lg-ref="32" data-lg-rad="24" aria-label="当前步骤参数与生成">
        <canvas class="lg-lens-canvas"></canvas>
        <div class="parameters-scroll">
          <section class="selected-editor" aria-labelledby="edit-step-title">
            <div class="inspector-head">
              <div style="display:flex;align-items:center;gap:8px;min-width:0;">
                <span class="drag-grip grip-dots" id="grip-right" title="拖动调整参数面板位置，靠边自动吸附，双击复位" aria-label="拖动参数面板">⋮⋮</span>
                <div style="min-width:0;">
                  <div class="eyebrow">STEP SETTINGS</div>
                  <h2 id="edit-step-title" class="inspector-title"></h2>
                </div>
              </div>
              <div class="op-type-wrap">
                <select id="operation-type" class="op-type-select" aria-label="当前步骤类型"></select>
              </div>
            </div>
            <button id="inspect-step" class="inspect-step" type="button">查看 / 定位这一步的选区</button>
            <div class="hand-tool-block"><div id="hand-host"></div><button id="hand-direct" type="button" aria-pressed="false" disabled>在模型上使用工具</button><p id="hand-feedback" role="status"></p></div>
            <div id="operation-editor"></div>
          </section>
        </div>
        <div class="controls-actions">
          <p id="draft-match" class="draft-match" role="status"></p>
          <div class="footer-cta-row">
            <button id="preview-button" class="preview-button" type="button">快速预览</button>
            <button class="primary" id="run" type="button">生成完整发型 <span>→</span></button>
          </div>
          <p class="error" id="error" role="alert" hidden></p>
        </div>
      </section>
    `;

    this.$ = id => container.querySelector('#' + id) || container.ownerDocument?.getElementById?.(id) || null;
    const inspectBtn = this.$('inspect-step');
    if (inspectBtn) inspectBtn.disabled = typeof onInspect !== 'function';
    const typeSelect = this.$('operation-type');
    if (typeSelect) {
      for (const [value, label] of Object.entries(OP_LABELS)) {
        typeSelect.add(new Option(label, value));
      }
    }
    this.bind();
  }

  get session() { return this.sessions.get(this.$('asset').value); }
  get plan() { return this.session?.history.plan; }

  draftSnapshot(plan = this.plan) {
    const selectedIndex = plan.operations.findIndex(op => op.id === this.session.selected);
    return {
      plan: clone(plan),
      confirmed: [...(this.session.confirmed || [])],
      operation: clone(plan.operations[Math.max(0, selectedIndex)]),
      selectedIndex: Math.max(0, selectedIndex),
    };
  }

  notifyDraft() {
    if (!this.plan) return;
    const snapshot = this.draftSnapshot();
    const rows = this.$?.('operation-list')?.children || [];
    [...rows].forEach((row, i) => {
      const op = snapshot.plan.operations[i];
      if (!op) return;
      const confirmed = snapshot.confirmed.includes(op.id);
      row.classList.toggle('is-confirmed', confirmed);
      const number = row.querySelector('.operation-number');
      if (number) number.textContent = confirmed ? '✓' : String(i + 1).padStart(2, '0');
      row.querySelector('.operation-select')?.setAttribute('aria-label', `选择第 ${i + 1} 步：${OP_LABELS[op.type]}${confirmed ? '，已确认' : ''}`);
    });
    const key = fingerprint({ plan: snapshot.plan, selectedIndex: snapshot.selectedIndex, confirmed: snapshot.confirmed });
    if (key === this.lastDraftKey) return;
    snapshot.assetChanged = this.notifiedAsset !== snapshot.plan.asset_id;
    this.lastDraftKey = key;
    this.notifiedAsset = snapshot.plan.asset_id;
    try {
      Promise.resolve(this.onDraftChange?.(snapshot)).catch(error => this.showError(error));
    } catch (error) {
      this.showError(error);
    }
  }

  selectRegion(region, { toggle = false } = {}) {
    this.guard();
    this.commit(selectOperationRegion(this.plan, this.session.selected, region, { toggle }), this.session.selected);
  }

  setRootBrush(stamps, { operationId, assetId } = {}) {
    this.guard();
    if ((assetId !== undefined && assetId !== this.activeAsset) || (operationId !== undefined && operationId !== this.session.selected)) {
      throw new Error('绘制期间切换了头发或步骤，这次笔画未保存，请在当前步骤重新绘制。');
    }
    this.commit(setOperationRootBrush(this.plan, this.session.selected, stamps), this.session.selected);
  }

  async appendStep(type) {
    this.guard();
    const snapshot = this.draftSnapshot();
    const next = addOperation(this.plan, type);
    const op = next.operations.at(-1);
    op.selection = clone(snapshot.operation.selection || { regions: ['all'] });
    next.operations[next.operations.length - 1] = this.fitOperation?.(op) ?? op;
    this.commit(next, op.id);
    await this.requestEditView();
  }

  async inspectOperation(id) {
    this.guard();
    if (!this.plan.operations.some(op => op.id === id)) throw new Error('这一步已经移除。');
    this.session.selected = id;
    this.render();
    await this.requestEditView();
  }

  get combinedExample() {
    return this.catalog?.presets.find(item => item.plan.asset_id === this.activeAsset && combinedIds.includes(item.id));
  }

  async loadCombinedExample() {
    this.guard();
    const example = this.combinedExample;
    if (!example) throw new Error('这顶头发没有完整示例，可用追加按钮安排剪、烫、染步骤。');
    this.session.template = example.id;
    this.commit(example.plan, example.plan.operations[0].id);
    this.renderTemplates();
    await this.requestEditView();
  }

  async openDye({ add = false } = {}) {
    this.guard();
    const snapshot = this.draftSnapshot();
    if (add || snapshot.operation.type !== 'dye') await this.appendStep('dye');
    else await this.requestEditView();
    const scroller = this.container.querySelector('.parameters-scroll');
    const palette = this.container.querySelector('.pigment-grid, .dye-custom-row, #dye-color');
    if (scroller && palette) {
      scroller.scrollTo({
        top: scroller.scrollTop + palette.getBoundingClientRect().top - scroller.getBoundingClientRect().top - 12,
        behavior: 'smooth',
      });
    }
  }

  reviseConfirmation(previousPlan, nextPlan) {
    this.session.confirmed = retainConfirmed(previousPlan.operations, nextPlan.operations, this.session.confirmed || new Set(), (a,b) => fingerprint(a) === fingerprint(b));
  }
  confirmStep() {
    this.guard();
    (this.session.confirmed ||= new Set()).add(this.session.selected);
    this.notifyDraft();
    return stepNavigation(this.plan.operations, this.session.selected);
  }
  async goToStep(index) {
    if (!Number.isInteger(index) || !this.plan.operations[index]) throw new Error('步骤超出范围');
    return this.inspectOperation(this.plan.operations[index].id);
  }
  resetConfirmations() { this.session.confirmed = new Set(); this.notifyDraft(); }
  async useTemplate(templateId) {
    this.guard();
    const item = this.catalog.presets.find(x => x.id === templateId);
    this.session.template = item?.id || '__diy';
    if (item) this.commit(item.plan, item.plan.operations[0].id);
    this.renderTemplates();
    await this.requestEditView();
  }
  get displayedMatchesDraft() {
    return !!this.displayed && this.displayed.plan.asset_id === this.plan.asset_id && fingerprint(this.displayed.plan) === fingerprint(this.plan);
  }

  clearRootBrush() { this.setRootBrush([]); }

  useRegionSelection() {
    this.guard();
    this.commit(clearOperationRootBrushFilter(this.plan, this.session.selected), this.session.selected);
  }

  async requestEditView() {
    const plan = await this.submissionPlan();
    this.clearError();
    await this.onInspect?.(this.draftSnapshot(plan));
  }

  showError(error) {
    const el = this.$('error');
    if (!el) return;
    el.textContent = error.message || String(error);
    el.hidden = false;
  }

  clearError() {
    const el = this.$('error');
    if (el) el.hidden = true;
  }

  guard() {
    if (this.busy) throw new Error('请等待本次计算完成。');
    if (this.jsonDirty) throw new Error('先应用或还原 JSON 文本修改，再编辑步骤。');
  }

  safe(action) {
    return async () => {
      try {
        await action();
      } catch (error) {
        this.showError(error);
      }
    };
  }

  install(catalog, { activeAsset } = {}) {
    this.catalog = catalog;
    this.assets = catalog.assets;
    const assetEl = this.$('asset');
    if (assetEl) {
      assetEl.replaceChildren(...this.assets.map(id => new Option(ASSET_LABELS[id] || catalog.asset_names?.[id] || id, id)));
    }
    try {
      this.storage = new DIYStorage(window.localStorage, this.assets);
    } catch (error) {
      this.showStorageError(error);
    }
    if (!this.assets.length) throw new Error('还没有安装头发资产，请按使用说明补齐 assets 中的原始文件。');
    let active = this.assets[0];
    try {
      const saved = window.localStorage.getItem('hair-ops.diy.active.v1');
      if (this.assets.includes(saved)) active = saved;
    } catch {}
    if (activeAsset !== undefined) {
      if (!this.assets.includes(activeAsset)) throw new Error('新人物尚未登记为可用资产。');
      active = activeAsset;
    }
    this.switchAsset(active);
  }

  templates(asset) {
    const priority = id => combinedIds.includes(id) ? 2 : Number(['cut_and_tip_perm', 'short_curly_cut_perm'].includes(id));
    return this.catalog.presets.filter(x => x.plan.asset_id === asset).sort((a, b) => priority(b.id) - priority(a.id));
  }

  switchAsset(asset) {
    if (!this.assets.includes(asset)) throw new Error('该方案的头发资产尚未安装。');
    const old = this.activeAsset;
    try {
      this.guard();
    } catch (error) {
      if (this.$('asset')) this.$('asset').value = old;
      throw error;
    }
    if (this.$('asset')) this.$('asset').value = asset;
    this.activeAsset = asset;
    if (!this.sessions.has(asset)) {
      const first = this.templates(asset)[0];
      let plan = first?.plan;
      let restored = false;
      try {
        const saved = this.storage?.readDraft(asset);
        if (saved) {
          plan = saved;
          restored = true;
        }
      } catch (error) {
        this.showStorageError(error);
      }
      plan = plan || {
        schema_version: '1.0',
        asset_id: asset,
        units: 'mm',
        coordinate_system: 'blender_z_up_centered_v1',
        operations: [createOperation('cut_plane')],
      };
      this.sessions.set(asset, {
        history: new PlanHistory(plan),
        confirmed: new Set(),
        selected: plan.operations[0].id,
        template: restored ? '__diy' : first?.id || '__diy',
        fitOnLoad: !restored && !first ? fingerprint(plan) : null,
      });
      if (restored && this.$('storage-status')) {
        this.$('storage-status').textContent = '已恢复这顶头发上次未完成的草稿。';
      }
    }
    this.renderTemplates();
    this.render();
    this.renderSaved();
    this.clearError();
    try {
      window.localStorage.setItem('hair-ops.diy.active.v1', asset);
    } catch {}
  }

  fitInitialSource() {
    const session = this.session;
    if (!session?.fitOnLoad || this.busy || this.jsonDirty) return;
    const plan = this.plan, initial = session.fitOnLoad;
    session.fitOnLoad = null;
    if (fingerprint(plan) !== initial || session.history.canRedo) return;
    const fitted = this.fitOperation?.(plan.operations[0]);
    if (!fitted) return;
    plan.operations[0] = fitted;
    session.history.reset(plan);
    this.render();
    this.persist();
  }

  renderTemplates() {
    const presetEl = this.$('preset');
    if (!presetEl) return;
    presetEl.replaceChildren(
      new Option('我的 DIY 草稿', '__diy'),
      ...this.templates(this.activeAsset).map(item => new Option(presets[item.id]?.[0] || item.id, item.id)),
    );
    presetEl.value = this.session.template;
    if (this.$('preset-description')) {
      this.$('preset-description').textContent = presets[this.session.template]?.[1] || '每一步都可以独立选择区域与参数。草稿不会因为查看旧结果而被替换。';
    }
  }

  commit(plan, selected) {
    this.guard();
    validateDIYPlan(plan, this.assets);
    if (plan.asset_id !== this.activeAsset) throw new Error('请先切换到方案对应的头发资产。');
    this.reviseConfirmation(this.plan, plan);
    this.session.history.commit(plan);
    if (selected) this.session.selected = selected;
    this.clearError();
    this.render();
    this.persist();
  }

  persist() {
    try {
      this.storage?.writeDraft(this.plan);
      if (this.storage && this.$('storage-status')) {
        this.$('storage-status').textContent = '草稿已自动保存在此浏览器；也可以导出 JSON。';
      }
    } catch (error) {
      this.showStorageError(error);
    }
  }

  showStorageError(error) {
    if (this.$('storage-status')) {
      this.$('storage-status').textContent = '本机保存不可用：' + error.message + '；仍可预览、生成或导出方案。';
    }
  }

  render() {
    const plan = this.plan;
    if (!plan) return;
    const session = this.session;
    if (!plan.operations.some(op => op.id === session.selected)) session.selected = plan.operations[0].id;
    const selected = plan.operations.find(op => op.id === session.selected);
    const index = plan.operations.indexOf(selected);

    const listEl = this.$('operation-list');
    const prevRects = new Map();
    if (listEl) {
      for (const li of listEl.querySelectorAll('li[data-step-id]')) {
        prevRects.set(li.dataset.stepId, li.getBoundingClientRect());
      }
    }

    const rowList = plan.operations.map((op, i) => {
      const isSelected = op.id === selected.id;
      const item = document.createElement('li');
      item.className = 'step-card' + (isSelected ? ' is-active' : '') + (session.confirmed?.has(op.id) ? ' is-confirmed' : '');
      item.dataset.stepId = op.id;

      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'operation-select';
      button.setAttribute('aria-pressed', String(isSelected));
      button.setAttribute('aria-label', `选择第 ${i + 1} 步：${OP_LABELS[op.type]}${session.confirmed?.has(op.id) ? "，已确认" : ""}`);

      const iconBadge = document.createElement('span');
      iconBadge.className = 'step-icon-badge';
      iconBadge.innerHTML = opIconSvg(op.type);

      const meta = document.createElement('span');
      meta.className = 'step-meta';
      const metaTop = document.createElement('span');
      metaTop.className = 'step-meta-top';
      const number = document.createElement('span');
      number.className = 'operation-number';
      number.textContent = session.confirmed?.has(op.id) ? '✓' : String(i + 1).padStart(2, '0');
      const title = document.createElement('strong');
      title.textContent = OP_LABELS[op.type];
      metaTop.append(number, title);

      const summary = document.createElement('small');
      summary.textContent = operationSummary(op);
      meta.append(metaTop, summary);

      button.append(iconBadge, meta);
      button.onclick = this.safe(() => {
        this.guard();
        session.selected = op.id;
        this.render();
      });
      item.append(button);

      if (isSelected) {
        const actions = document.createElement('div');
        actions.className = 'step-actions';

        const mkAction = (id, text, ariaLabel, disabled, handler) => {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.id = id;
          btn.textContent = text;
          btn.setAttribute('aria-label', ariaLabel);
          btn.disabled = disabled;
          btn.onclick = this.safe(handler);
          return btn;
        };

        actions.append(
          mkAction('step-up', '↑', '将当前步骤上移', i === 0, () => this.commit(moveOperation(this.plan, this.session.selected, -1))),
          mkAction('step-down', '↓', '将当前步骤下移', i === plan.operations.length - 1, () => this.commit(moveOperation(this.plan, this.session.selected, 1))),
          mkAction('step-copy', '复制', '复制当前步骤', plan.operations.length >= 32, () => {
            const before = new Set(this.plan.operations.map(x => x.id));
            const next = duplicateOperation(this.plan, this.session.selected);
            this.commit(next, next.operations.find(x => !before.has(x.id)).id);
          }),
          mkAction('step-delete', '删除', '删除当前步骤', plan.operations.length === 1, () => {
            this.commit(removeOperation(this.plan, this.session.selected));
          }),
        );
        item.append(actions);
      }
      return item;
    });

    if (listEl) {
      listEl.replaceChildren(...rowList);
      animateFlipList(listEl, prevRects, 'li');
    }
    if (this.$('step-count')) this.$('step-count').textContent = `${plan.operations.length} / 32`;
    if (this.$('edit-step-title')) this.$('edit-step-title').textContent = `第 ${index + 1} 步 · ${OP_LABELS[selected.type]}`;
    if (this.$('operation-type')) this.$('operation-type').value = selected.type;

    const editor = this.$('operation-editor');
    if (editor) {
      const open = [...editor.querySelectorAll('details')].map((el, i) => (el.open ? i : -1));
      renderOperationEditor(editor, selected, changed => this.editOperation(changed), {
        onPreview: operation => this.onColorPreview?.(operation),
        onFit: this.safe(() => {
          this.guard();
          const plan = this.plan;
          const fitted = this.fitOperation?.(plan.operations[index]);
          if (!fitted) throw new Error('当前原发选区没有可匹配的发束。请确认模型已载入，或调整选区。');
          plan.operations[index] = fitted;
          this.commit(plan, fitted.id);
        }),
      });
      [...editor.querySelectorAll('details')].forEach((el, i) => {
        if (open.includes(i)) el.open = true;
      });
    }

    const limitReached = plan.operations.length >= 32;
    for (const id of ['add-cut', 'add-perm', 'add-dye']) {
      if (this.$(id)) this.$(id).disabled = limitReached;
    }
    if (this.$('diy-undo')) this.$('diy-undo').disabled = !session.history.canUndo;
    if (this.$('diy-redo')) this.$('diy-redo').disabled = !session.history.canRedo;
    if (this.$('diy-reset')) this.$('diy-reset').disabled = session.template === '__diy';
    if (this.$('plan')) this.$('plan').value = JSON.stringify(plan, null, 2);
    this.jsonDirty = false;
    this.lockJson(false);
    this.refreshStatus();
    this.notifyDraft();
  }

  lockJson(dirty) {
    if (this.$('json-note')) {
      this.$('json-note').textContent = dirty
        ? 'JSON 文本尚未应用。先应用或还原，再继续编辑步骤。'
        : '表单保留已有高级字段；可以在此编辑完整方案。';
    }
    for (const el of [this.$('step-rail'), this.$('inspector-card')]) {
      if (el) el.inert = dirty;
    }
    const drawerCards = this.container.ownerDocument?.querySelectorAll?.('#drawer-panel-plans > .drawer-card');
    if (drawerCards) {
      if (drawerCards[0]) drawerCards[0].inert = dirty;
      if (drawerCards[1]) drawerCards[1].inert = dirty;
    }
    if (this.$('asset')) this.$('asset').disabled = dirty;
  }

  editOperation(changed, {redraw = false} = {}) {
    this.guard();
    const next = this.plan;
    next.operations[next.operations.findIndex(op => op.id === changed.id)] = changed;
    validateDIYPlan(next, this.assets);
    this.reviseConfirmation(this.plan, next);
    this.session.history.commit(next);
    this.clearError();
    if (redraw) { this.render(); this.persist(); return; }
    // Keep focused fields and list buttons in place during a numeric edit.
    const listEl = this.$('operation-list');
    if (listEl) {
      [...listEl.children].forEach((row, i) => {
        const sub = row.querySelector('small');
        if (sub && next.operations[i]) sub.textContent = operationSummary(next.operations[i]);
      });
    }
    if (this.$('diy-undo')) this.$('diy-undo').disabled = !this.session.history.canUndo;
    if (this.$('diy-redo')) this.$('diy-redo').disabled = !this.session.history.canRedo;
    if (this.$('plan')) this.$('plan').value = JSON.stringify(next, null, 2);
    this.persist();
    this.refreshStatus();
    this.notifyDraft();
  }

  refreshStatus() {
    let text = this.jsonDirty
      ? 'JSON 文本尚未应用'
      : !this.displayed
        ? '尚未预览当前方案'
        : this.displayed.plan.asset_id !== this.plan.asset_id
          ? '当前画面来自另一顶头发，预览后会更新'
          : fingerprint(this.displayed.plan) !== fingerprint(this.plan)
            ? '参数已改，画面仍是上一版'
            : this.displayed.preview
              ? '当前方案 · 效果预览，未全量验收'
              : '当前方案 · 完整结果已检查';
    if (this.busy) text = '正在计算提交时的方案，请稍候';
    if (this.$('draft-match')) {
      this.$('draft-match').textContent = text;
      this.$('draft-match').classList.toggle('stale', !!this.displayed && fingerprint(this.displayed.plan) !== fingerprint(this.plan));
    }
    this.onStatus?.(text);
  }

  setDisplayed(result) {
    this.displayed = { plan: clone(result.plan), preview: !!result.preview };
    this.refreshStatus();
  }

  setBusy(value) {
    this.busy = value;
    const stepRail = this.$('step-rail');
    const paramScroll = this.$('inspector-card')?.querySelector('.parameters-scroll');
    const drawerPlans = this.$('drawer-panel-plans');
    if (stepRail) stepRail.inert = value;
    if (paramScroll) paramScroll.inert = value;
    if (drawerPlans) drawerPlans.inert = value;
    if (this.$('run')) this.$('run').disabled = value;
    if (this.$('preview-button')) this.$('preview-button').disabled = value;
    if (this.$('asset')) this.$('asset').disabled = value;
    if (this.$('diy-undo')) this.$('diy-undo').disabled = value || !this.session?.history.canUndo;
    if (this.$('diy-redo')) this.$('diy-redo').disabled = value || !this.session?.history.canRedo;
    this.refreshStatus();
  }

  async applyJSON() {
    if (this.busy) throw new Error('请等待本次计算完成。');
    const text = this.$('plan').value;
    const plan = validateDIYPlan(JSON.parse(text), this.assets);
    if (plan.asset_id !== this.activeAsset) throw new Error('JSON 的资产不同，请使用“导入方案”切换资产，或先切换头发。');
    await this.validateRemote(plan);
    if (this.$('plan').value !== text) throw new Error('校验时 JSON 又有修改，请重新应用。');
    this.jsonDirty = false;
    this.commit(plan);
  }

  async submissionPlan() {
    if (this.busy) throw new Error('已有计算正在进行。');
    if (this.jsonDirty) await this.applyJSON();
    const editor = this.$('operation-editor');
    if (editor) {
      for (const input of editor.querySelectorAll('input,select')) {
        if (!input.checkValidity()) {
          const proBody = input.closest('.pro-body');
          if (proBody && !proBody.classList.contains('is-open')) {
            proBody.previousElementSibling?.click();
          }
          for (let parent = input.parentElement; parent && parent !== editor; parent = parent.parentElement) {
            if (parent.tagName === 'DETAILS') parent.open = true;
          }
          input.reportValidity();
          throw new Error('请先修正当前步骤中标出的参数。');
        }
      }
    }
    return validateDIYPlan(this.plan, this.assets);
  }

  async adopt(plan) {
    this.guard();
    const previous = fingerprint(this.plan);
    plan = validateDIYPlan(plan, this.assets);
    await this.validateRemote(plan);
    if (this.jsonDirty || fingerprint(this.plan) !== previous) throw new Error('校验时当前草稿有修改，请再次载入方案。');
    this.switchAsset(plan.asset_id);
    this.session.template = '__diy';
    this.commit(plan, plan.operations[0].id);
    this.renderTemplates();
  }

  async checkedSnapshot() {
    const plan = await this.submissionPlan();
    const version = fingerprint(plan);
    await this.validateRemote(plan);
    if (this.jsonDirty || fingerprint(this.plan) !== version) {
      throw new Error('校验时方案有修改，请再次保存或导出，以使用最新参数。');
    }
    return plan;
  }

  renderSaved(selected) {
    const select = this.$('saved-plan');
    if (!select) return;
    let records = [];
    try {
      records = this.storage?.listSaved(this.activeAsset) || [];
    } catch (error) {
      this.showStorageError(error);
    }
    select.replaceChildren(...records.map(item => new Option(`${item.name} · ${new Date(item.saved_at).toLocaleDateString('zh-CN')}`, item.id)));
    if (!records.length) select.add(new Option('这顶头发还没有保存的方案', ''));
    if (selected) select.value = selected;
    if (this.$('load-saved')) this.$('load-saved').disabled = !records.length;
  }

  bind() {
    const click = (id, fn) => {
      const node = this.$(id);
      if (node) node.onclick = this.safe(fn);
    };
    const doc = this.container.ownerDocument;
    const previous = keyboardOwners.get(doc);
    if (previous) doc.removeEventListener('keydown', previous);
    this.keydown = event => {
      const target = event.target;
      const editable = !!(target?.isContentEditable || target?.closest?.('input,textarea,select,[role="textbox"]'));
      const action = historyActionForKey(event, { editable, busy: this.busy, jsonDirty: this.jsonDirty });
      if (!action || !this.session || !this.session.history[action === 'undo' ? 'canUndo' : 'canRedo']) return;
      event.preventDefault();
      this.$('diy-' + action)?.click();
    };
    keyboardOwners.set(doc, this.keydown);
    doc.addEventListener('keydown', this.keydown);

    click('inspect-step', () => this.requestEditView());
    if (this.$('asset')) this.$('asset').onchange = this.safe(() => this.switchAsset(this.$('asset').value));
    if (this.$('preset')) {
      this.$('preset').onchange = this.safe(() => this.useTemplate(this.$('preset').value));
    }
    click('diy-reset', () => {
      const item = this.catalog.presets.find(x => x.id === this.session.template);
      if (item) this.commit(item.plan, item.plan.operations[0].id);
    });
    for (const action of ['undo', 'redo']) {
      click('diy-' + action, () => {
        this.guard();
        this.session.history[action]();
        this.clearError();
        this.render();
        this.persist();
      });
    }

    click('add-cut', () => {
      triggerToolPulse(this.$('add-cut'), 'cut_plane');
      return this.appendStep('cut_plane');
    });
    click('add-perm', () => {
      triggerToolPulse(this.$('add-perm'), 'perm');
      return this.appendStep('perm');
    });
    click('add-dye', () => {
      triggerToolPulse(this.$('add-dye'), 'dye');
      return this.openDye({ add: true });
    });

    if (this.$('operation-type')) {
      this.$('operation-type').onchange = this.safe(() => {
        this.guard();
        const plan = this.plan;
        const index = plan.operations.findIndex(x => x.id === this.session.selected);
        const previousOp = plan.operations[index];
        const next = createOperation(this.$('operation-type').value, plan.operations);
        next.id = previousOp.id;
        // A type change deliberately replaces type-specific fields; undo restores them.
        next.selection = clone(previousOp.selection || { regions: ['all'] });
        if (!['perm', 'dye'].includes(next.type) && !['perm', 'dye'].includes(previousOp.type)) {
          for (const key of ['min_keep_length_mm', 'jitter_mm', 'seed']) {
            if (key in previousOp) next[key] = previousOp[key];
          }
        }
        plan.operations[index] = this.fitOperation?.(next) ?? next;
        this.commit(plan, next.id);
      });
    }

    if (this.$('plan')) {
      this.$('plan').oninput = () => {
        this.jsonDirty = true;
        this.lockJson(true);
        this.refreshStatus();
      };
    }
    click('apply-json', () => this.applyJSON());
    click('discard-json', () => {
      this.jsonDirty = false;
      this.clearError();
      this.render();
    });
    click('preview-button', () => this.onRun(true));
    click('run', () => this.onRun(false));
    click('save-plan', async () => {
      const requestedName = this.$('saved-name').value.trim();
      const plan = await this.checkedSnapshot();
      if (!this.storage) throw new Error('浏览器无法保存，请使用导出 JSON。');
      const name = requestedName || `我的 ${ASSET_LABELS[plan.asset_id] || plan.asset_id} DIY`;
      const saved = this.storage.saveNamed(name, plan);
      this.renderSaved(saved.id);
      if (this.$('storage-status')) {
        this.$('storage-status').textContent = `已保存“${saved.name}”，原有方案保留。`;
      }
    });
    click('load-saved', async () => {
      if (!this.storage) return;
      await this.adopt(this.storage.readNamed(this.$('saved-plan').value));
    });
    click('export-plan', async () => {
      const plan = await this.checkedSnapshot();
      const exported = await this.exportRemote(plan);
      const link = document.createElement('a');
      link.href = exported.url;
      link.download = exported.filename;
      link.click();
      if (this.$('storage-status')) {
        this.$('storage-status').textContent = '方案 JSON 已准备下载，可导入其他浏览器或电脑。';
      }
    });
    click('import-plan', () => {
      this.guard();
      this.$('import-file').click();
    });
    if (this.$('import-file')) {
      this.$('import-file').onchange = this.safe(async () => {
        const file = this.$('import-file').files[0];
        this.$('import-file').value = '';
        if (!file) return;
        if (file.size > 65536) throw new Error('方案文件请控制在 64 KiB 以内。');
        await this.adopt(JSON.parse(await file.text()));
      });
    }
  }

  destroy() {
    const doc = this.container.ownerDocument;
    if (keyboardOwners.get(doc) === this.keydown) {
      doc.removeEventListener('keydown', this.keydown);
      keyboardOwners.delete(doc);
    }
  }
}
