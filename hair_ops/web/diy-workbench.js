import {OP_LABELS, OP_DESCRIPTIONS, PlanHistory, validateDIYPlan, createOperation,
  addOperation, removeOperation, duplicateOperation, moveOperation,
  selectOperationRegion, setOperationRootBrush, clearOperationRootBrushFilter, historyActionForKey} from './diy-core.mjs';
import {stepNavigation,retainConfirmed} from './workbench-steps.mjs';
import {DIYStorage} from './diy-storage.mjs';
import {renderOperationEditor} from './diy-editor.js';

const clone = value => JSON.parse(JSON.stringify(value));
const keyboardOwners = new WeakMap();
const combinedIds=['cut_perm_dye','short_curly_cut_perm_dye'];
const presets = {cut_perm_dye:['剪 → 烫 → 染 · 完整流程','同一份头发依次齐剪、发尾烫、局部挑染，生成后可从头连续重放三个过程。'],short_curly_cut_perm_dye:['短卷发 · 剪 → 烫 → 染','保留同一份方案里的修剪、烫发和染发步骤，连续回放。'],diy_local_dye:['仅染发示例：后区雾紫','这份模板只有染发。要保留已有剪烫步骤，请在当前方案中追加染发。'],cut_and_tip_perm:['一刀齐 + 发尾平卷','先把越过剪线的头发修短，再把发尾卷起来。'],
  lift_and_spiral:['右区提拉 + 螺旋卷','提起右侧发束剪切，再做沿卷杠推进的螺旋卷。'],
  back_only:['仅后区剪烫','只处理后面的头发，前面与两侧保持原样。'],
  uniform_layer:['等保留长度','从发根沿着发丝量，保留相同的目标长度。'],
  controlled_thinning:['可复现的随机打薄','选一部分发丝剪短，观察长度分布的变化。'],
  diy_back_curl_left_cut:['DIY 示例：后区大卷 + 左区修短','后区先剪再烫，左区另外按长度修剪，体验三个独立步骤。'],
  diy_local_back_brush:['局部画笔示例：后区一小束修短','只修剪画笔圈定的后区发束；示例保留了添加和减去选点，可以继续涂选。'],
  short_curly_cut_perm:['短卷发修剪 + 发尾烫','轻修短卷发的长发尾，再增加发尾卷曲。']};
const assetLabels = {big_wavy1:'长卷发 · big_wavy1',short_curly1:'短卷发 · short_curly1'};
const fingerprint = value => JSON.stringify(value, function(key, item) {
  return item && typeof item === 'object' && !Array.isArray(item)
    ? Object.fromEntries(Object.keys(item).sort().map(k=>[k,item[k]])) : item;
});

/** User-owned drafts are separate from whichever result the viewer is showing. */
export class DIYWorkbench {
  constructor(container, {onRun, onStatus, validateRemote, exportRemote, onDraftChange, onInspect, onColorPreview}) {
    this.container=container;this.onRun=onRun;this.onStatus=onStatus;this.validateRemote=validateRemote;this.exportRemote=exportRemote;
    this.onDraftChange=onDraftChange;this.onInspect=onInspect;
    this.onColorPreview=onColorPreview;
    this.sessions=new Map();this.busy=false;this.jsonDirty=false;this.displayed=null;
    container.innerHTML=`<div class="controls-scroll">
      <section class="plan-panel" aria-label="当前步骤发区">
        <div id="hand-region-slot"></div>
      </section>
      <dialog class="studio-dialog" id="plan-dialog" aria-labelledby="plan-panel-title">
        <div class="dialog-heading"><h2 id="plan-panel-title">造型方案</h2><button type="button" data-close-dialog aria-label="关闭方案">关闭</button></div>
        <div class="dialog-content">
          <label>头发资产<select id="asset" aria-label="头发资产"></select></label>
          <label>方案模板<select id="preset" aria-label="手写方案模板"></select></label>
          <p class="hint preset-description" id="preset-description"></p>
          <details class="plan-library"><summary>保存与导入</summary>
            <label>方案名称<input id="saved-name" maxlength="60" placeholder="例如：后区大卷，前侧留长" aria-label="方案名称"></label>
            <button type="button" id="save-plan">保存为新方案</button>
            <label>已保存的方案<select id="saved-plan" aria-label="已保存的方案"></select></label>
            <button type="button" id="load-saved">载入选中方案</button>
            <div class="file-actions"><button type="button" id="export-plan">导出方案 JSON</button><button type="button" id="import-plan">导入方案</button><input id="import-file" type="file" accept=".json,application/json" hidden></div>
          </details>
          <details class="advanced"><summary>编辑方案 JSON</summary>
            <textarea id="plan" spellcheck="false" aria-label="完整操作方案 JSON"></textarea>
            <div class="json-actions"><button type="button" id="apply-json">应用 JSON 修改</button><button type="button" id="discard-json">还原 JSON 文本</button></div>
            <p class="hint" id="json-note"></p>
          </details>
          <p class="storage-status" id="storage-status" role="status"></p>
          <p class="error dialog-error" role="alert" hidden></p>
        </div>
      </dialog>
      <dialog class="studio-dialog" id="steps-dialog" aria-labelledby="steps-title">
        <div class="dialog-heading"><h2 id="steps-title">编排步骤</h2><button type="button" data-close-dialog aria-label="关闭步骤编排">关闭</button></div>
        <div class="dialog-content steps-section">
          <div class="section-title"><strong id="managed-step"></strong><span id="step-count" class="step-count"></span></div>
          <label>当前步骤类型<select id="operation-type" aria-label="当前步骤类型"></select></label>
          <div class="step-actions"><button type="button" id="step-up" aria-label="将当前步骤上移">↑ 上移</button><button type="button" id="step-down" aria-label="将当前步骤下移">↓ 下移</button><button type="button" id="step-copy">复制</button><button type="button" id="step-delete">删除</button></div>
          <div class="add-step"><select id="add-type" aria-label="新增操作类型"></select><button type="button" id="step-add">添加一步</button></div>
          <p class="hint">新增步骤沿用当前选区，按底部顺序执行。</p>
          <p class="error dialog-error" role="alert" hidden></p>
        </div>
      </dialog>
      <section class="editor-rail" aria-label="当前步骤">
        <div class="parameters-scroll">
          <section class="selected-editor" aria-labelledby="edit-step-title">
            <p class="step-position" id="step-position"></p><h2 id="edit-step-title"></h2>
            <div id="hand-host"></div>
            <button id="hand-direct" type="button" aria-pressed="false" disabled>在模型上使用工具</button>
            <p id="hand-feedback" role="status"></p>
            <details id="hand-parameters"><summary>更多参数</summary><div id="operation-editor"></div></details>
          </section>
        </div>
        <div class="controls-actions">
          <button id="finish-step" class="preview-button" type="button" disabled>完成本步</button>
          <button id="preview-button" class="studio-quiet" type="button" disabled>提前预览</button>
          <div id="result-actions" hidden>
            <h2>造型结果</h2><p id="draft-match" class="draft-match" role="status"></p>
            <button class="primary" id="run" type="button">生成完整发型</button>
            <button id="show-result" class="studio-quiet" type="button" data-open-dialog="results-dialog">结果与下载</button>
          </div>
          <div id="job" hidden><div class="job-line"><span id="job-text">准备中</span><span id="job-percent"></span></div><progress id="progress" max="1"></progress></div>
          <p class="error" id="error" role="alert" hidden></p>
        </div>
      </section>
      <div class="draft-toolbar" id="hand-history" aria-label="编辑历史">
        <button type="button" id="diy-undo" title="撤销上一次方案修改" aria-label="撤销" disabled>↶ <span>撤销</span></button>
        <button type="button" id="diy-redo" aria-label="重做" disabled>↷ <span>重做</span></button>
      </div></div>`;
    this.$=id=>container.querySelector('#'+id)||container.ownerDocument.getElementById(id);
    for(const id of ['add-type','operation-type'])for(const [value,label]of Object.entries(OP_LABELS))this.$(id).add(new Option(label,value));
    this.bind();
  }
  get session(){return this.sessions.get(this.$('asset').value);}
  get plan(){return this.session?.history.plan;}
  draftSnapshot(plan=this.plan){
    const selectedIndex=plan.operations.findIndex(op=>op.id===this.session.selected);
    return {plan:clone(plan),operation:clone(plan.operations[Math.max(0,selectedIndex)]),selectedIndex:Math.max(0,selectedIndex),confirmed:[...this.session.confirmed]};
  }
  notifyDraft(){
    if(!this.plan)return;
    const snapshot=this.draftSnapshot(),key=fingerprint({plan:snapshot.plan,selectedIndex:snapshot.selectedIndex,confirmed:snapshot.confirmed});
    if(key===this.lastDraftKey)return;
    snapshot.assetChanged=this.notifiedAsset!==snapshot.plan.asset_id;
    this.lastDraftKey=key;this.notifiedAsset=snapshot.plan.asset_id;
    try{Promise.resolve(this.onDraftChange?.(snapshot)).catch(error=>this.showError(error));}catch(error){this.showError(error);}
  }
  selectRegion(region,{toggle=false}={}){
    this.guard();this.commit(selectOperationRegion(this.plan,this.session.selected,region,{toggle}),this.session.selected);
  }
  setRootBrush(stamps,{operationId,assetId}={}){
    this.guard();
    if((assetId!==undefined&&assetId!==this.activeAsset)||(operationId!==undefined&&operationId!==this.session.selected))throw new Error('绘制期间切换了头发或步骤，这次笔画未保存，请在当前步骤重新绘制。');
    this.commit(setOperationRootBrush(this.plan,this.session.selected,stamps),this.session.selected);
  }
  async appendStep(type) {
    this.guard();const snapshot=this.draftSnapshot(),next=addOperation(this.plan,type),op=next.operations.at(-1);
    op.selection=clone(snapshot.operation.selection||{regions:['all']});
    this.commit(next,op.id);await this.requestEditView();
  }
  async inspectOperation(id) {
    this.guard();
    if(!this.plan.operations.some(op=>op.id===id))throw new Error('这一步已经移除。');
    this.validateEditorInputs();
    if(this.session.selected!==id){this.session.selected=id;this.$('hand-parameters').open=false;this.render();}
    await this.requestEditView();
  }
  async finishStep() {
    this.guard();
    this.validateEditorInputs();
    const nav=stepNavigation(this.plan.operations,this.session.selected);
    if(!nav)return;
    this.session.confirmed.add(this.session.selected);
    if(nav.nextId){
      await this.inspectOperation(nav.nextId);
      this.$('edit-step-title').focus({preventScroll:true});
    }else{
      this.notifyDraft();
      await this.onRun(true);
    }
  }
  reviseConfirmation(previous,next) {
    this.session.confirmed=retainConfirmed(previous.operations,next.operations,this.session.confirmed,
      (left,right)=>fingerprint(left)===fingerprint(right));
  }
  clearRootBrush(){this.setRootBrush([]);}
  useRegionSelection(){
    this.guard();this.commit(clearOperationRootBrushFilter(this.plan,this.session.selected),this.session.selected);
  }
  async requestEditView(){
    const plan=await this.submissionPlan();this.clearError();
    await this.onInspect?.(this.draftSnapshot(plan));
  }
  showError(error){
    const target=this.container.ownerDocument.querySelector('dialog[open] .dialog-error')||this.$('error');
    target.textContent=error.message||String(error);target.hidden=false;
  }
  clearError(){this.$('error').hidden=true;this.container.ownerDocument.querySelectorAll('.dialog-error').forEach(el=>el.hidden=true);}
  guard(){if(this.busy)throw new Error('请等待本次计算完成。');if(this.jsonDirty)throw new Error('先应用或还原 JSON 文本修改，再编辑步骤。');}
  safe(action){return async()=>{try{await action();}catch(error){this.showError(error);}};}
  install(catalog,{activeAsset}={}){
    this.catalog=catalog;this.assets=catalog.assets;
    this.$('asset').replaceChildren(...this.assets.map(id=>new Option(assetLabels[id]||catalog.asset_names?.[id]||id,id)));
    try{this.storage=new DIYStorage(window.localStorage,this.assets);}catch(error){this.showStorageError(error);}
    if(!this.assets.length)throw new Error('还没有安装头发资产，请按使用说明补齐 assets 中的原始文件。');
    let active=this.assets[0];try{const saved=window.localStorage.getItem('hair-ops.diy.active.v1');if(this.assets.includes(saved))active=saved;}catch{}
    if(activeAsset!==undefined){if(!this.assets.includes(activeAsset))throw new Error('新人物尚未登记为可用资产。');active=activeAsset;}
    this.switchAsset(active);
  }
  templates(asset){const priority=id=>combinedIds.includes(id)?2:Number(['cut_and_tip_perm','short_curly_cut_perm'].includes(id));return this.catalog.presets.filter(x=>x.plan.asset_id===asset).sort((a,b)=>priority(b.id)-priority(a.id));}
  switchAsset(asset){
    if(!this.assets.includes(asset))throw new Error('该方案的头发资产尚未安装。');
    const old=this.activeAsset;
    try{this.guard();}catch(error){this.$('asset').value=old;throw error;}
    this.$('asset').value=asset;this.activeAsset=asset;
    if(!this.sessions.has(asset)){
      const first=this.templates(asset)[0];let plan=first?.plan,restored=false;
      try{const saved=this.storage?.readDraft(asset);if(saved){plan=saved;restored=true;}}catch(error){this.showStorageError(error);}
      plan=plan||{schema_version:'1.0',asset_id:asset,units:'mm',coordinate_system:'blender_z_up_centered_v1',operations:[createOperation('cut_plane')]};
      this.sessions.set(asset,{history:new PlanHistory(plan),confirmed:new Set(),selected:plan.operations[0].id,template:restored?'__diy':first?.id||'__diy'});
      if(restored)this.$('storage-status').textContent='已恢复这顶头发上次未完成的草稿。';
    }
    this.renderTemplates();this.render();this.renderSaved();this.clearError();
    try{window.localStorage.setItem('hair-ops.diy.active.v1',asset);}catch{}
  }
  renderTemplates(){
    this.$('preset').replaceChildren(new Option('我的 DIY 草稿','__diy'),...this.templates(this.activeAsset).map(item=>new Option(presets[item.id]?.[0]||item.id,item.id)));
    this.$('preset').value=this.session.template;
    this.$('preset-description').textContent=presets[this.session.template]?.[1]||'每一步都可以独立选择区域与参数。草稿不会因为查看旧结果而被替换。';
  }
  commit(plan,selected){
    this.guard();validateDIYPlan(plan,this.assets);
    if(plan.asset_id!==this.activeAsset)throw new Error('请先切换到方案对应的头发资产。');
    this.reviseConfirmation(this.plan,plan);
    this.session.history.commit(plan);if(selected)this.session.selected=selected;
    this.clearError();this.render();this.persist();
  }
  persist(){try{this.storage?.writeDraft(this.plan);if(this.storage)this.$('storage-status').textContent='草稿已自动保存在此浏览器；也可以导出 JSON。';}catch(error){this.showStorageError(error);}}
  showStorageError(error){this.$('storage-status').textContent='本机保存不可用：'+error.message+'；仍可预览、生成或导出方案。';}
  render(){
    const plan=this.plan;if(!plan)return;const session=this.session;
    if(!plan.operations.some(op=>op.id===session.selected))session.selected=plan.operations[0].id;
    const selected=plan.operations.find(op=>op.id===session.selected),index=plan.operations.indexOf(selected);
    this.$('step-count').textContent=`${plan.operations.length} 步`;
    this.$('managed-step').textContent=`第 ${index+1} 步 · ${OP_LABELS[selected.type]}`;
    this.$('step-position').textContent=`第 ${index+1} 步 / 共 ${plan.operations.length} 步`;
    this.$('edit-step-title').textContent=OP_LABELS[selected.type];
    this.$('edit-step-title').tabIndex=-1;
    this.$('finish-step').textContent=index===plan.operations.length-1?'完成并预览':'完成本步';
    this.$('finish-step').disabled=this.busy;this.$('preview-button').disabled=this.busy;
    this.$('operation-type').value=selected.type;
    const editor=this.$('operation-editor'),open=this.editorOperationId===selected.id?[...editor.querySelectorAll('details')].map((el,i)=>el.open?i:-1):[];
    this.editorOperationId=selected.id;
    renderOperationEditor(editor,selected,changed=>this.editOperation(changed),{onPreview:operation=>this.onColorPreview?.(operation),showRegions:false});
    [...editor.querySelectorAll('details')].forEach((el,i)=>{if(open.includes(i))el.open=true;});
    this.$('step-up').disabled=index===0;this.$('step-down').disabled=index===plan.operations.length-1;
    this.$('step-delete').disabled=plan.operations.length===1;this.$('step-add').disabled=plan.operations.length>=32;this.$('step-copy').disabled=plan.operations.length>=32;
    this.$('diy-undo').disabled=!session.history.canUndo;this.$('diy-redo').disabled=!session.history.canRedo;
    this.$('plan').value=JSON.stringify(plan,null,2);this.jsonDirty=false;this.lockJson(false);this.refreshStatus();this.notifyDraft();
  }
  lockJson(dirty){
    this.$('json-note').textContent=dirty?'JSON 文本尚未应用。先应用或还原，再继续编辑步骤。':'表单保留已有高级字段；可以在此编辑完整方案。';
    for(const selector of ['.steps-section','.selected-editor','#finish-step','#preview-button'])this.container.querySelector(selector).inert=dirty;
    this.$('hand-history').inert=dirty||this.busy;
    this.$('asset').disabled=dirty;this.$('preset').disabled=dirty;
  }
  editOperation(changed,{redraw=false}={}){
    this.guard();const next=this.plan;next.operations[next.operations.findIndex(op=>op.id===changed.id)]=changed;
    validateDIYPlan(next,this.assets);this.reviseConfirmation(this.plan,next);this.session.history.commit(next);this.clearError();
    if(redraw){this.render();this.persist();return;}
    // Keep focused fields and list buttons in place during a numeric edit.
    this.$('diy-undo').disabled=!this.session.history.canUndo;this.$('diy-redo').disabled=!this.session.history.canRedo;
    this.$('plan').value=JSON.stringify(next,null,2);this.persist();this.refreshStatus();this.notifyDraft();
  }
  refreshStatus(){
    let text=this.jsonDirty?'JSON 文本尚未应用':!this.displayed?'尚未预览当前方案':
      this.displayed.plan.asset_id!==this.plan.asset_id?'当前画面来自另一顶头发，预览后会更新':
      fingerprint(this.displayed.plan)!==fingerprint(this.plan)?'参数已改，画面仍是上一版':
      this.displayed.preview?'当前方案 · 效果预览，未全量验收':'当前方案 · 完整结果已检查';
    if(this.busy)text='正在计算提交时的方案，请稍候';
    this.$('draft-match').textContent=text;this.$('draft-match').classList.toggle('stale',!!this.displayed&&fingerprint(this.displayed.plan)!==fingerprint(this.plan));this.onStatus?.(text);
  }
  get displayedMatchesDraft(){return !!this.displayed&&fingerprint(this.displayed.plan)===fingerprint(this.plan);}
  setDisplayed(result){this.displayed={plan:clone(result.plan),preview:!!result.preview};this.refreshStatus();}
  setBusy(value){
    this.busy=value;this.container.querySelector('.controls-scroll').inert=value;
    this.$('finish-step').disabled=value||!this.plan;this.$('diy-undo').disabled=value||!this.session?.history.canUndo;this.$('diy-redo').disabled=value||!this.session?.history.canRedo;
    this.$('run').disabled=value;this.$('preview-button').disabled=value;this.refreshStatus();
  }
  async applyJSON(){
    if(this.busy)throw new Error('请等待本次计算完成。');
    const text=this.$('plan').value,plan=validateDIYPlan(JSON.parse(text),this.assets);
    if(plan.asset_id!==this.activeAsset)throw new Error('JSON 的资产不同，请使用“导入方案”切换资产，或先切换头发。');
    await this.validateRemote(plan);if(this.$('plan').value!==text)throw new Error('校验时 JSON 又有修改，请重新应用。');this.jsonDirty=false;this.commit(plan);
  }
  validateEditorInputs(){
    for(const input of this.$('operation-editor').querySelectorAll('input,select'))if(!input.checkValidity()){
      for(let parent=input.parentElement;parent&&parent!==this.container;parent=parent.parentElement)if(parent.tagName==='DETAILS')parent.open=true;
      input.reportValidity();throw new Error('请先修正当前步骤中标出的参数。');
    }
    const primary=this.$('hand-value');
    if(primary&&!primary.checkValidity()){primary.reportValidity();throw new Error('请先修正工具参数。');}
  }
  async submissionPlan(){
    if(this.busy)throw new Error('已有计算正在进行。');
    if(this.jsonDirty)await this.applyJSON();
    this.validateEditorInputs();
    return validateDIYPlan(this.plan,this.assets);
  }
  async adopt(plan){
    this.guard();const previous=fingerprint(this.plan);plan=validateDIYPlan(plan,this.assets);await this.validateRemote(plan);
    if(this.jsonDirty||fingerprint(this.plan)!==previous)throw new Error('校验时当前草稿有修改，请再次载入方案。');
    this.switchAsset(plan.asset_id);this.session.template='__diy';this.commit(plan,plan.operations[0].id);this.renderTemplates();
  }
  async checkedSnapshot(){
    const plan=await this.submissionPlan(),version=fingerprint(plan);await this.validateRemote(plan);
    if(this.jsonDirty||fingerprint(this.plan)!==version)throw new Error('校验时方案有修改，请再次保存或导出，以使用最新参数。');
    return plan;
  }
  renderSaved(selected){
    let records=[];try{records=this.storage?.listSaved(this.activeAsset)||[];}catch(error){this.showStorageError(error);}
    this.$('saved-plan').replaceChildren(...records.map(item=>new Option(`${item.name} · ${new Date(item.saved_at).toLocaleDateString('zh-CN')}`,item.id)));
    if(!records.length)this.$('saved-plan').add(new Option('这顶头发还没有保存的方案',''));
    if(selected)this.$('saved-plan').value=selected;this.$('load-saved').disabled=!records.length;
  }
  bind(){
    const click=(id,fn)=>{this.$(id).onclick=this.safe(fn);};
    const document=this.container.ownerDocument,previous=keyboardOwners.get(document);
    if(previous)document.removeEventListener('keydown',previous);
    this.keydown=event=>{
      const target=event.target,editable=!!(target?.isContentEditable||target?.closest?.('input,textarea,select,[role="textbox"]'));
      const action=historyActionForKey(event,{editable,busy:this.busy,jsonDirty:this.jsonDirty});
      if(!action||!this.session||!this.session.history[action==='undo'?'canUndo':'canRedo'])return;
      event.preventDefault();this.$('diy-'+action).click();
    };
    keyboardOwners.set(document,this.keydown);document.addEventListener('keydown',this.keydown);
    this.$('asset').onchange=this.safe(()=>this.switchAsset(this.$('asset').value));
    this.$('preset').onchange=this.safe(()=>{this.guard();const item=this.catalog.presets.find(x=>x.id===this.$('preset').value);if(!item){this.session.template='__diy';this.renderTemplates();return;}this.session.template=item.id;this.commit(item.plan,item.plan.operations[0].id);this.renderTemplates();});
    for(const action of ['undo','redo'])click('diy-'+action,()=>{this.guard();const previous=this.plan;this.session.history[action]();this.reviseConfirmation(previous,this.plan);this.clearError();this.render();this.persist();});
    click('step-add',async()=>{
      await this.appendStep(this.$('add-type').value);
      this.$('steps-dialog').close();
      this.$('edit-step-title').focus({preventScroll:true});
    });
    click('step-delete',()=>{
      const plan=this.plan,index=plan.operations.findIndex(op=>op.id===this.session.selected);
      const next=removeOperation(plan,this.session.selected);
      this.commit(next,next.operations[Math.min(index,next.operations.length-1)].id);
    });
    click('step-copy',()=>{const before=new Set(this.plan.operations.map(x=>x.id)),next=duplicateOperation(this.plan,this.session.selected);this.commit(next,next.operations.find(x=>!before.has(x.id)).id);});
    click('step-up',()=>this.commit(moveOperation(this.plan,this.session.selected,-1)));click('step-down',()=>this.commit(moveOperation(this.plan,this.session.selected,1)));
    this.$('operation-type').onchange=this.safe(()=>{this.guard();const plan=this.plan,index=plan.operations.findIndex(x=>x.id===this.session.selected),previous=plan.operations[index];
      const next=createOperation(this.$('operation-type').value,plan.operations);next.id=previous.id;
      // A type change deliberately replaces type-specific fields; undo restores them.
      next.selection=clone(previous.selection||{regions:['all']});
      if(!['perm','dye'].includes(next.type)&&!['perm','dye'].includes(previous.type))for(const key of ['min_keep_length_mm','jitter_mm','seed'])if(key in previous)next[key]=previous[key];
      plan.operations[index]=next;this.commit(plan,next.id);
    });
    this.$('plan').oninput=()=>{this.jsonDirty=true;this.lockJson(true);this.refreshStatus();};
    click('apply-json',()=>this.applyJSON());click('discard-json',()=>{this.jsonDirty=false;this.clearError();this.render();});
    click('finish-step',()=>this.finishStep());
    click('preview-button',()=>this.onRun(true));click('run',()=>this.onRun(false));
    click('save-plan',async()=>{const requestedName=this.$('saved-name').value.trim(),plan=await this.checkedSnapshot();if(!this.storage)throw new Error('浏览器无法保存，请使用导出 JSON。');
      const name=requestedName||`我的 ${assetLabels[plan.asset_id]||plan.asset_id} DIY`;
      const saved=this.storage.saveNamed(name,plan);this.renderSaved(saved.id);this.$('storage-status').textContent=`已保存“${saved.name}”，原有方案保留。`;
    });
    click('load-saved',async()=>{if(!this.storage)return;await this.adopt(this.storage.readNamed(this.$('saved-plan').value));await this.requestEditView();this.$('plan-dialog').close();});
    click('export-plan',async()=>{const plan=await this.checkedSnapshot();
      const exported=await this.exportRemote(plan),link=document.createElement('a');
      link.href=exported.url;link.download=exported.filename;link.click();
      this.$('storage-status').textContent='方案 JSON 已准备下载，可导入其他浏览器或电脑。';
    });
    click('import-plan',()=>{this.guard();this.$('import-file').click();});
    this.$('import-file').onchange=this.safe(async()=>{const file=this.$('import-file').files[0];this.$('import-file').value='';if(!file)return;
      if(file.size>65536)throw new Error('方案文件请控制在 64 KiB 以内。');await this.adopt(JSON.parse(await file.text()));await this.requestEditView();this.$('plan-dialog').close();
    });
  }
  destroy(){
    const document=this.container.ownerDocument;
    if(keyboardOwners.get(document)===this.keydown){document.removeEventListener('keydown',this.keydown);keyboardOwners.delete(document);}
  }
}
