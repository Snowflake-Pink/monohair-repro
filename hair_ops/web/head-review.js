import {ReconstructionView} from './reconstruction-view.js';
import {activeAdjustment,completedAsset,reviewCanAccept,reviewState} from './reconstruction-core.mjs';

const operationLabels={scalp_blend:'头皮颜色衔接',smooth:'局部形状平滑',offset:'局部形状位移',texture_reproject:'真实画面纹理修复'};
const regionLabels={scalp_seam:'头皮接缝',nose:'鼻部',cheeks:'脸颊',left_eye:'左眼',right_eye:'右眼',eyebrows:'眉毛',lips:'嘴唇'};
const adjustmentLabels={queued:'等待计算',running:'正在计算',completed:'调整完成',cancelling:'正在取消',failed:'调整失败',cancelled:'已取消',interrupted:'已中断'};
const idOf=value=>typeof value==='string'?value:value.id||value.type;
async function request(url,body){
 const response=await fetch(url,body===undefined?undefined:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const result=await response.json();if(!response.ok)throw new Error(result.error||'请求未完成');return result;
}

/** Head review is deliberately separate from the hair editor and its drafts. */
export class HeadReview{
 constructor(host,{onAccepted,onBack,onReplay,onError}){
  this.host=host;this.onAccepted=onAccepted;this.onBack=onBack;this.onReplay=onReplay;this.onError=onError;this.generation=0;
  host.innerHTML=`<aside class="review-versions"><div class="recon-kicker">HEAD / REVIEW</div><h2>检查与调整</h2><p class="review-hint">每次调整保留独立版本。选择满意的头部，再进入发型工作台。</p><h3>版本记录</h3><div id="head-revisions" class="head-revisions" aria-label="头部版本"></div><div class="review-version-actions"><button id="head-undo">撤销本次调整</button><button id="head-original">回到原始版本</button></div><button id="head-replay" class="recon-text-button">回放重建过程 ↗</button><button id="head-back" class="recon-text-button">← 返回本机记录</button></aside>
  <div class="review-center"><div class="recon-live-heading"><span id="head-selection">正在读取版本…</span><span>拖动旋转 · 滚轮缩放</span></div><div class="recon-canvas review-canvas" id="head-canvas"><div id="head-view-label" class="recon-view-label">完整无发头部 · 照片纹理</div><div class="recon-model-tools"><button id="head-hair" aria-pressed="false">试戴发型</button><button id="head-material" aria-pressed="false">白模</button><button id="head-compare" aria-pressed="false">查看原始版本</button></div></div><div class="review-view-dock" role="group" aria-label="头部观察角度"><span>观察角度</span><button data-head-view="front">正面</button><button data-head-view="side">侧面</button><button data-head-view="back">背面</button><button data-head-view="top">俯视</button></div><p id="head-hair-note" class="review-hint" hidden>试戴发型为适配样例，不是本次视频观测到的原始头发。</p><p class="review-hint">头皮为估计补全。局部修复依据本次视频的真实画面；纹理修复不会重建缺失的眼睑或鼻孔结构。</p><details class="review-report"><summary>当前版本检查结果</summary><pre id="head-report"></pre></details><div class="review-accept-row"><p id="head-accept-note" role="status">检查当前版本后，点击确认进入工作台。</p><button id="head-accept" class="recon-primary" disabled>进入工作台 →</button></div></div>
  <aside class="review-tools"><section><div class="recon-kicker">LOCAL ADJUSTMENT</div><h2>局部调整</h2><label>调整方式<select id="head-operation"></select></label><label>调整部位<select id="head-region"></select></label><label>强度 <output id="head-strength-value">0.5</output><input id="head-strength" type="range" min="0.1" max="1" step="0.1" value="0.5"></label><label id="head-offset-field" hidden>沿法线位移（毫米）<input id="head-offset" type="number" min="-2" max="2" step="0.1" value="0.5"></label><p class="review-hint" id="head-operation-hint">只改变选定区域，完成检查后生成新版本。</p><button id="head-adjust">生成调整版本</button></section><section><div class="recon-kicker">AGENT ASSISTANT</div><h2>说说你想调整哪里</h2><p id="head-agent-capability" class="review-hint" role="status"></p><label class="review-agent-label" for="head-request">调整要求</label><textarea id="head-request" rows="4" maxlength="2000" placeholder="例如：头皮和额头的颜色过渡柔和些，眉眼别动。"></textarea><button id="head-agent">发送调整要求</button></section><section class="review-task"><div class="review-task-heading"><h3>实际执行记录</h3><button id="head-cancel" hidden>取消调整</button></div><p id="head-adjustment-status" role="status" aria-live="polite">尚未发起调整</p><progress id="head-adjustment-progress" max="1" hidden></progress><ol id="head-trace" class="head-trace" aria-label="实际工具记录"></ol><p id="head-review-error" class="review-inline-error" role="alert" hidden></p></section></aside>`;
  this.$=id=>host.querySelector('#'+id);
  this.$('head-replay').onclick=()=>this.run(()=>this.onReplay?.(this.job));
  this.$('head-back').onclick=()=>this.run(async()=>{this.close();await this.onBack();});
  this.$('head-hair').onclick=()=>this.run(()=>this.toggleHair());
  this.$('head-material').onclick=()=>{this.clay=!this.clay;this.view?.setClay(this.clay);this.$('head-material').textContent=this.clay?'照片纹理':'白模';this.$('head-material').setAttribute('aria-pressed',String(this.clay));this.updateLabel();};
  this.$('head-compare').onclick=()=>this.run(async()=>{this.state=reviewState(this.state,{type:'compare',original:!this.state.original});await this.renderModel();});
  host.querySelectorAll('[data-head-view]').forEach(button=>button.onclick=()=>this.view?.setView(button.dataset.headView));
  this.$('head-operation').onchange=()=>this.updateOperation();
  this.$('head-strength').oninput=()=>this.$('head-strength-value').textContent=this.$('head-strength').value;
  this.$('head-adjust').onclick=()=>this.run(()=>this.adjust());
  this.$('head-agent').onclick=()=>this.run(()=>this.adjust(true));
  this.$('head-request').oninput=()=>this.renderControls();
  this.$('head-cancel').onclick=()=>this.run(()=>this.cancel());
  this.$('head-undo').onclick=()=>this.run(()=>this.select(this.selected()?.parent_id));
  this.$('head-original').onclick=()=>this.run(()=>this.select(this.state.review.revisions[0]?.id));
  this.$('head-accept').onclick=()=>this.run(()=>this.accept());
 }
 selected(){return this.state?.review.revisions.find(item=>item.id===this.state.review.selected_revision_id);}
 async open(job,{pose=null}={}){
  this.close();this.host.hidden=false;this.job=job;this.base='/api/reconstruction/jobs/'+encodeURIComponent(job.id);const generation=this.generation;
  if(!this.view)this.view=new ReconstructionView(this.$('head-canvas'));
  this.view.active=true;this.view.paused=true;this.loadedURL=null;this.pendingPose=pose;this.setHairState(false);this.$('head-review-error').hidden=true;
  const review=await request(this.base+'/review');if(generation!==this.generation)return;
  this.state=reviewState(null,{type:'load',review});await this.render();if(activeAdjustment(review.adjustment))this.poll(review.adjustment.id,generation);
 }
 close(){clearTimeout(this.timer);this.generation++;this.host.hidden=true;if(this.view){this.view.active=false;this.view.clearHair();}this.state=null;}
 dispose(){this.close();this.view?.dispose();}
 async run(action){if(this.busy)return;this.busy=true;this.$('head-review-error').hidden=true;this.renderControls();try{await action();}catch(error){this.$('head-review-error').textContent=error.message;this.$('head-review-error').hidden=false;this.onError?.(error);}finally{this.busy=false;this.renderControls();}}
 async refresh(){const generation=this.generation,review=await request(this.base+'/review');if(generation!==this.generation)return;this.state=reviewState(this.state,{type:'load',review});await this.render();}
 async render(){
  const review=this.state.review,selected=this.selected();
  this.$('head-selection').textContent=(selected?.label||selected?.id||'未选择版本')+' / '+(review.status==='confirmed'?'已确认':'待确认');
  this.$('head-revisions').replaceChildren(...review.revisions.map(item=>{
   const button=document.createElement('button'),name=document.createElement('b'),detail=document.createElement('small');name.textContent=item.label||item.id;detail.textContent=item.id+' · '+(item.passed?'检查通过':'检查未通过');button.append(name,detail);button.dataset.revision=item.id;button.classList.toggle('active',item.id===review.selected_revision_id);button.setAttribute('aria-pressed',String(item.id===review.selected_revision_id));button.disabled=this.busy||activeAdjustment(review.adjustment)||!item.passed;button.onclick=()=>this.run(()=>this.select(item.id));return button;
  }));
  this.$('head-report').textContent=JSON.stringify(selected?.report||{},null,2);
  for(const [field,labels] of [['operations',operationLabels],['regions',regionLabels]]){
   const select=this.$(field==='operations'?'head-operation':'head-region'),value=select.value;
   select.replaceChildren(...(review.capabilities?.[field]||[]).map(item=>new Option(labels[idOf(item)]||item.label||idOf(item),idOf(item))));if([...select.options].some(o=>o.value===value))select.value=value;
  }
  const agent=review.capabilities?.agent;this.$('head-agent-capability').textContent=agent?.available?'Agent 接口已配置；发送后连接，实际执行步骤将在下方逐条显示。':'Agent 暂不可用：'+(agent?.missing||'未配置模型连接')+'。可使用上方手动调整。';
  this.updateOperation();this.renderAdjustment();this.renderControls();await this.renderModel();
 }
 updateOperation(){
  const type=this.$('head-operation').value;
  const allowed={scalp_blend:['scalp_seam'],smooth:['scalp_seam','nose','cheeks'],offset:['scalp_seam','nose','cheeks'],texture_reproject:['left_eye','right_eye','eyebrows','lips']}[type]||[];
  const region=this.$('head-region');[...region.options].forEach(option=>{option.disabled=!allowed.includes(option.value);option.hidden=option.disabled;});if(region.selectedOptions[0]?.disabled)region.value=[...region.options].find(option=>!option.disabled)?.value||'';
  this.$('head-offset-field').hidden=type!=='offset';
  this.$('head-operation-hint').textContent=type==='texture_reproject'?'从本次视频选择可用画面修复纹理；缺乏合格观测时保留原版本并说明原因。':'只改变选定区域，最大形状位移 2 毫米；检查通过后生成新版本。';
 }
 renderControls(){
  if(!this.state)return;const review=this.state.review,active=activeAdjustment(review.adjustment),blocked=this.busy||active;
  this.$('head-accept').disabled=blocked||!reviewCanAccept(review);
  this.$('head-accept-note').textContent=active?'调整正在执行，完成或取消后可确认版本。':this.state.original?'当前正在对比原始版；进入工作台将采用左侧选中的版本。':'将采用 '+(this.selected()?.label||review.selected_revision_id)+'，并打开原发型工作台。';
  for(const id of ['head-operation','head-region','head-strength','head-offset','head-request','head-back'])this.$(id).disabled=this.busy;
  this.$('head-adjust').disabled=blocked||!this.$('head-operation').value||!this.$('head-region').value;
  this.$('head-agent').disabled=blocked||!review.capabilities?.agent?.available||!this.$('head-request').value.trim();
  this.$('head-undo').disabled=blocked||!this.selected()?.parent_id;
  this.$('head-original').disabled=blocked||review.selected_revision_id===review.revisions[0]?.id;
  this.$('head-cancel').hidden=!active;this.$('head-cancel').disabled=this.busy;
  this.$('head-compare').disabled=this.busy;this.$('head-hair').disabled=this.busy||!this.loadedURL;
  this.host.querySelectorAll('#head-revisions button').forEach(button=>button.disabled=blocked||!review.revisions.find(item=>item.id===button.dataset.revision)?.passed);
 }
 updateLabel(){if(!this.state)return;const revision=this.state.original?this.state.review.revisions[0]:this.selected();this.$('head-view-label').textContent=(this.state.original?'原始版本':'当前版本')+' · '+(revision?.label||revision?.id||'')+' · '+(this.clay?'白模':'照片纹理');}
 setHairState(visible){this.hairVisible=visible;this.$('head-hair').textContent=visible?'隐藏试戴发型':'试戴发型';this.$('head-hair').setAttribute('aria-pressed',String(visible));this.$('head-hair-note').hidden=!visible;}
 async toggleHair(){
  if(this.hairVisible){this.view.clearHair();this.setHairState(false);return;}
  const revision=this.state.original?this.state.review.revisions[0]:this.selected(),generation=this.generation,url=this.loadedURL;
  const loaded=await this.view.loadHair(this.base+'/review/hair/'+encodeURIComponent(revision.id),{revisionId:revision.id});
  if(loaded&&generation===this.generation&&url===this.loadedURL)this.setHairState(true);
 }
 async renderModel(){
  if(!this.state)return;const revision=this.state.original?this.state.review.revisions[0]:this.selected(),url=revision?.model_url;this.updateLabel();this.$('head-compare').textContent=this.state.original?'返回当前版本':'查看原始版本';this.$('head-compare').setAttribute('aria-pressed',String(this.state.original));
  if(url&&url!==this.loadedURL){
   const generation=this.generation;this.setHairState(false);
   await this.view.load(url,{clay:!!this.clay,preserveCamera:!!this.loadedURL,reveal:false});
   if(generation===this.generation){this.loadedURL=url;if(this.pendingPose){this.view.setPose(this.pendingPose);this.pendingPose=null;}this.renderControls();}
  }
 }
 async select(id){if(!id)return;reviewState(this.state,{type:'select',revision_id:id});const generation=this.generation,review=await request(this.base+'/review/select',{revision_id:id});if(generation!==this.generation)return;this.state=reviewState(null,{type:'load',review});await this.render();}
 async adjust(agent=false){
  const generation=this.generation,base_revision_id=this.state.review.selected_revision_id;
  const operation={type:this.$('head-operation').value,region:this.$('head-region').value,strength:Number(this.$('head-strength').value),amount_mm:Number(this.$('head-offset').value)};
  const adjustment=await request(this.base+(agent?'/agent':'/adjustments'),agent?{base_revision_id,request:this.$('head-request').value.trim()}:{base_revision_id,operation});
  if(generation!==this.generation)return;this.state.review={...this.state.review,adjustment};this.renderAdjustment();this.renderControls();this.poll(adjustment.id,generation);
 }
 renderAdjustment(){
  const adjustment=this.state.review.adjustment;this.$('head-canvas').classList.toggle('is-adjusting',activeAdjustment(adjustment));
  this.$('head-adjustment-status').textContent=adjustment?(adjustmentLabels[adjustment.status]||adjustment.status)+(adjustment.message?' · '+adjustment.message:''):'尚未发起调整';
  const progress=this.$('head-adjustment-progress');progress.hidden=!activeAdjustment(adjustment);if(typeof adjustment?.progress==='number')progress.value=Math.max(0,Math.min(1,adjustment.progress));else progress.removeAttribute('value');
  this.$('head-trace').replaceChildren(...(adjustment?.events||[]).map(event=>{const item=document.createElement('li');item.textContent=event.message||event.tool||event.kind||event.status||'工具事件';return item;}));
 }
 poll(id,generation){
  clearTimeout(this.timer);const tick=async()=>{try{
   const adjustment=await request(this.base+'/adjustments/'+encodeURIComponent(id));if(generation!==this.generation||!this.state)return;
   this.state.review={...this.state.review,adjustment};this.renderAdjustment();this.renderControls();
   if(activeAdjustment(adjustment))this.timer=setTimeout(tick,1000);else await this.refresh();
  }catch(error){if(generation!==this.generation)return;this.$('head-review-error').textContent='读取调整状态失败：'+error.message+'；正在重连。';this.$('head-review-error').hidden=false;this.timer=setTimeout(tick,3500);}};this.timer=setTimeout(tick,0);
 }
 async cancel(){const id=this.state.review.adjustment?.id;if(!id)return;const generation=this.generation,adjustment=await request(this.base+'/adjustments/'+encodeURIComponent(id)+'/cancel',{});if(generation!==this.generation)return;this.state.review={...this.state.review,adjustment};this.renderAdjustment();this.poll(id,generation);}
 async accept(){
  if(!reviewCanAccept(this.state.review))throw new Error('请等待调整完成并选择已通过检查的版本');
  const revision_id=this.state.review.selected_revision_id,job=await request(this.base+'/accept',{revision_id});
  if(job.review?.selected_revision_id!==revision_id||!completedAsset(job,[job.asset_id]))throw new Error('服务端尚未确认当前版本，请重试。');
  this.state.review={...this.state.review,...job.review};await this.render();
  job.review_camera=this.view.getPose();await this.onAccepted(job);
 }
}
