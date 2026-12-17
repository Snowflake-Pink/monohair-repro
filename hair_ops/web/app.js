import {renderInstrument,toolName} from './hand-instrument.js';
import {installGestures} from './hand-gestures.js';
import {supportsDirect} from './hand-tool.mjs';
import * as THREE from './vendor/three.module.js';
import {headMesh,hairSourceNotice} from './head-surface.js';
import {OrbitControls} from './vendor/OrbitControls.js';
import {ProcessPlayer} from './process-viewer.js';
import {DIYWorkbench} from './diy-workbench.js';
import {DIYInspector} from './diy-inspector.js';
import {OP_LABELS,REGION_LABELS} from './diy-core.mjs';
import {LocalBrush} from './diy-local-brush.js';
import {stageColors,pointColors} from './hair-color.mjs';
import {ReconstructionFlow} from './reconstruction.js';
import {completedAsset,reviewEditorDirection} from './reconstruction-core.mjs';
import {RestylePanel} from './restyle-panel.js';

const $=id=>document.getElementById(id);
const names={cut_plane:'自然姿态齐剪',cut_lifted:'提拉剪切',cut_length:'长度控制',thin:'确定性打薄',perm:'卷杠定型',dye:'发束染色'};
const fmt=value=>Number(value).toLocaleString('zh-CN');
const clone=value=>JSON.parse(JSON.stringify(value));
let catalog,loaded,stageIndex=0,pose='rest',loadGeneration=0,diy;
let mode='edit',player,follow=true,busy=false,lastTime=0,inspector,editScene,sourceData,draftSnapshot;
let resultStatus='尚未预览当前方案',sourceQueue=Promise.resolve();
const sourceLoads=new Map();
let detailSize={width:230,height:180};
let localBrush,brushLocked=false,brushLockState;
let workflowKey='',handGestures,stepTransition;
const reducedMotion=matchMedia('(prefers-reduced-motion: reduce)');
const reportTool=(message,failed=false)=>{
  $('hand-feedback').textContent=message;$('hand-feedback').classList.toggle('brush-error',failed);
};
function directIndicator(){
  const toggle=$('hand-direct'),op=draftSnapshot?.operation;
  const enabled=mode==='edit'&&!busy&&supportsDirect(op)&&sourceData?.descriptor.asset_id===draftSnapshot?.plan.asset_id;
  toggle.disabled=!enabled;
  if(!enabled)toggle.setAttribute('aria-pressed','false');
  const armed=toggle.getAttribute('aria-pressed')==='true';
  renderer?.domElement.classList.toggle('hand-armed',armed);
  toggle.textContent=armed?'返回旋转模型':'在模型上使用'+(op?toolName(op):'工具');
  if(mode==='edit'){
    $('viewer-help').textContent=armed?'在选中的发丝上拖动 · Esc 取消本次操作':
      $('selection-tool').value==='region'?'拖动旋转 · 滚轮缩放':'左键涂选 · 右键旋转 · 滚轮缩放';
  }
}
function disarm(){
  $('hand-direct').setAttribute('aria-pressed','false');directIndicator();
}

const fail=error=>{if(diy)diy.showError(error);else console.error(error);};
async function request(url,options){const response=await fetch(url,options);if(!response.ok){let message;try{message=(await response.json()).error;}catch{message=response.statusText;}throw new Error(message||`HTTP ${response.status}`);}return response;}
async function json(url,options){return(await request(url,options)).json();}
const validateRemote=async plan=>(await json('/api/validate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({asset_id:plan.asset_id,plan})})).plan;
const exportRemote=plan=>json('/api/export-plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({asset_id:plan.asset_id,plan})});

let renderer, camera, controls, scenes, hairObjects=[], target, radius;
function initViewer() {
  renderer=new THREE.WebGLRenderer({antialias:true,alpha:true});renderer.setPixelRatio(2);
  renderer.setClearColor(0x000000,0);renderer.autoClear=false;
  $('viewport').prepend(renderer.domElement);renderer.domElement.setAttribute('aria-label','原始头发与编辑结果的三维对比');
  camera=new THREE.PerspectiveCamera(34,1,.005,30);camera.up.set(0,0,1);
  controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=true;controls.dampingFactor=.12;
  controls.addEventListener('start',()=>{if(mode==='process'){follow=false;$('process-follow').setAttribute('aria-pressed','false');}});
  scenes=[new THREE.Scene(),new THREE.Scene()];
  editScene=new THREE.Scene();
  for(const scene of [...scenes,editScene]) {const ambient=new THREE.HemisphereLight(0xd6e9ed,0x343239,2.1);ambient.layers.enable(1);scene.add(ambient);const light=new THREE.DirectionalLight(0xffead0,2.8);light.position.set(-1,-2,3);light.layers.enable(1);scene.add(light);}
  inspector=new DIYInspector(editScene);
  player=new ProcessPlayer(scenes[1],updateTransport);
  new ResizeObserver(()=>{const rect=$('viewport').getBoundingClientRect();renderer.setSize(rect.width,rect.height,false);if(target){const direction=camera.position.clone().sub(controls.target).normalize();camera.position.copy(controls.target).addScaledVector(direction,fittedDistance());}}).observe($('viewport'));
  new ResizeObserver(entries=>{const box=entries[0].contentRect;if(box.width>0&&box.height>0)detailSize={width:box.width,height:box.height};}).observe($('process-detail'));
  renderer.setAnimationLoop(now=>{
    const dt=lastTime?(now-lastTime)/1000:0;lastTime=now;player.tick(dt);
    if(mode==='process'&&follow&&player.focusPoint&&target) {
      const focus=player.focusPoint,look=target.clone().lerp(focus,.25),radial=focus.clone().sub(new THREE.Vector3(...player.process.center));radial.z=0;if(radial.lengthSq()<.00001)radial.set(0,-1,0);radial.normalize();
      // Orbit around the head instead of lerping through it on a front/back
      // jump. Keep camera distance while interpolating the shortest yaw arc.
      const offset=camera.position.clone().sub(controls.target),distance=offset.length();
      const yaw=Math.atan2(offset.y,offset.x),wanted=Math.atan2(radial.y,radial.x),delta=Math.atan2(Math.sin(wanted-yaw),Math.cos(wanted-yaw));
      const elevation=Math.atan2(offset.z,Math.hypot(offset.x,offset.y)),blend=1-Math.exp(-Math.min(dt,.06)*3);
      const nextYaw=yaw+delta*blend,nextElevation=elevation+(Math.atan2(.28,3.1)-elevation)*blend,nextDistance=distance+(fittedDistance()-distance)*blend;
      controls.target.lerp(look,blend);camera.position.copy(controls.target).add(new THREE.Vector3(Math.cos(nextYaw)*Math.cos(nextElevation),Math.sin(nextYaw)*Math.cos(nextElevation),Math.sin(nextElevation)).multiplyScalar(nextDistance));
    }
    if(!brushLocked)controls.update();renderer.setScissorTest(false);renderer.clear();renderer.setScissorTest(true);
    const w=renderer.domElement.clientWidth,h=renderer.domElement.clientHeight,half=w/2;camera.aspect=(mode==='compare'?half:w)/h;camera.updateProjectionMatrix();
    if(mode==='edit'){renderer.setViewport(0,0,w,h);renderer.setScissor(0,0,w,h);renderer.render(editScene,camera);}
    else if(mode==='process'){renderer.setViewport(0,0,w,h);renderer.setScissor(0,0,w,h);renderer.render(scenes[1],camera);player.renderDetail(renderer,w,h,detailSize);}
    else for(let i=0;i<2;i++){renderer.setViewport(i*half,0,half,h);renderer.setScissor(i*half,0,half,h);renderer.render(scenes[i],camera);}
  });
  let pointerStart;
  renderer.domElement.addEventListener('pointerdown',event=>{pointerStart={x:event.clientX,y:event.clientY};});
  renderer.domElement.addEventListener('pointerup',event=>{
    if(mode!=='edit'||busy||$('selection-tool').value!=='region'||event.button!==0||!inspector.enabled||sourceData?.descriptor.asset_id!==draftSnapshot?.plan.asset_id||!pointerStart||Math.hypot(event.clientX-pointerStart.x,event.clientY-pointerStart.y)>5)return;
    const rect=renderer.domElement.getBoundingClientRect();
    const region=inspector.pickRegion(new THREE.Vector2((event.clientX-rect.left)/rect.width*2-1,-(event.clientY-rect.top)/rect.height*2+1),camera);
    if(region)try{diy.selectRegion(region,{toggle:event.ctrlKey||event.metaKey});}catch(error){fail(error);}
  });
  handGestures=installGestures({canvas:renderer.domElement,host:$('hand-host'),toggle:$('hand-direct'),
    getState:()=>({diy,mode,busy,camera,controls,inspector,sourceData,draftSnapshot,brushLocked}),
    renderInspection:operation=>renderInspection(operation,{forceGuides:!!operation}),report:reportTool});
  localBrush=new LocalBrush(renderer.domElement,{
    tool:$('selection-tool'),size:$('brush-size'),radius:$('root-brush-radius'),cursor:$('brush-cursor'),
    getContext:()=>{
      if(mode!=='edit'||busy)return null;diy.guard();
      if(!inspector.enabled||sourceData?.descriptor.asset_id!==draftSnapshot?.plan.asset_id)throw new Error('请等待当前原始模型载入后再涂选。');
      return {assetId:draftSnapshot.plan.asset_id,operationId:draftSnapshot.operation.id,operation:clone(draftSnapshot.operation),source:sourceData};
    },
    isCurrent:context=>mode==='edit'&&!busy&&sourceData===context.source&&draftSnapshot.plan.asset_id===context.assetId&&draftSnapshot.operation.id===context.operationId,
    pick:(point,selection)=>inspector.pickBrush(point,camera,selection),
    preview:(context,stamps)=>{const op=clone(context.operation);op.selection={...op.selection,root_brush:stamps};renderInspection(op);},
    commit:(context,stamps)=>diy.setRootBrush(stamps,{operationId:context.operationId,assetId:context.assetId}),
    restore:()=>renderInspection(),lock:lockBrush,
    message:(message,isError=false)=>{$('brush-feedback').textContent=message;$('brush-feedback').classList.toggle('brush-error',isError);}
  });
}
function lockBrush(value){
  brushLocked=value;controls.enabled=!value;
  const elements=[document.querySelector('.controls'),$('inspect-controls'),document.querySelector('.workspace-toolbar')];
  if(value){brushLockState=elements.map(el=>el.inert);elements.forEach(el=>el.inert=true);}
  else elements.forEach((el,i)=>el.inert=brushLockState?.[i]||false);
}
function dispose(object) {object.traverse(node=>{node.geometry?.dispose();if(Array.isArray(node.material))node.material.forEach(x=>x.dispose());else node.material?.dispose();});object.removeFromParent();}
function parseArrays(descriptor, buffer) {
  const result={}, types={'<f4':Float32Array,'<u4':Uint32Array,'|i1':Int8Array,'|u1':Uint8Array};
  for(const [key,item] of Object.entries(descriptor.arrays)) {
    const Type=types[item.dtype],count=item.shape.reduce((a,b)=>a*b,1);
    if(!Type || !Number.isSafeInteger(count) || item.byte_length!==count*Type.BYTES_PER_ELEMENT || item.byte_offset%Type.BYTES_PER_ELEMENT || item.byte_offset<0 || item.byte_offset+item.byte_length>buffer.byteLength) throw new Error('预览二进制描述不合法：'+key);
    result[key]=new Type(buffer,item.byte_offset,count);
  }return result;
}
function curves(points,offsets,color,colors) {
  const indices=[];
  for(let i=0;i<offsets.length-1;i++)for(let j=offsets[i];j<offsets[i+1]-1;j++)indices.push(j,j+1);
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(points,3));geometry.setIndex(indices);
  if(colors)geometry.setAttribute('color',new THREE.BufferAttribute(pointColors(colors,offsets),3));
  return new THREE.LineSegments(geometry,new THREE.LineBasicMaterial({color:colors?0xffffff:color,vertexColors:!!colors,transparent:true,opacity:.95}));
}
function setStage(index) {
  if(!loaded)return;stageIndex=index;
  for(const object of hairObjects)dispose(object);
  const {descriptor:d,arrays:a}=loaded,original=d.stages[0],selected=d.stages[index];
  hairObjects=[curves(a[original.current],a[original.offsets],0xa38c75,original.colors?stageColors(original,a,d.displayed_strands):null),curves(a[selected[pose]],a[selected.offsets],0xd2a976,selected.colors?stageColors(selected,a,d.displayed_strands):null)];
  scenes.forEach((scene,i)=>scene.add(hairObjects[i]));
  hairObjects.forEach(object=>object.visible=mode==='compare');
  $('stage-label').textContent=index===0?'原始参考':`${String(index).padStart(2,'0')} · ${selected.label}`;
  $('pose-label').textContent=pose==='rest'?'静止形状 · 未计重力与接触':'剪后当前姿态 · 尚未松弛';
  if(mode==='compare')updateWorkflowActive(index-1);
}
function view(name) {
  if(name==='detail'&&sourceData){
    const d=sourceData.descriptor,a=sourceData.arrays,box=new THREE.Box3().setFromArray(a[d.stages[0].current]),size=box.getSize(new THREE.Vector3());
    const focus=box.getCenter(new THREE.Vector3()).add(new THREE.Vector3(size.x*.25,-size.y*.22,size.z*.22));
    controls.target.copy(focus);camera.position.copy(focus).add(new THREE.Vector3(.12,-1,.08).normalize().multiplyScalar(fittedDistance()*.22));controls.update();return;
  }
  if(!target)return;const directions={front:[0,-1,.08],back:[0,1,.08],side:[1,0,.08],right:[1,0,.08],left:[-1,0,.08],reset:[.12,-1,.14]};
  camera.position.copy(target).add(new THREE.Vector3(...directions[name]).normalize().multiplyScalar(fittedDistance()));controls.target.copy(target);controls.update();
}
function fittedDistance(){
  const rect=$('viewport').getBoundingClientRect(),aspect=Math.max(.15,rect.width/(mode==='compare'?2:1)/Math.max(1,rect.height));
  const angle=Math.atan(Math.tan(THREE.MathUtils.degToRad(camera.fov/2))*Math.min(1,aspect));
  return radius/Math.sin(angle)*1.16;
}
function setMode(next) {
  if(next!=='edit'){handGestures?.cancel();localBrush?.cancel();$('selection-tool').value='region';controls.mouseButtons.RIGHT=THREE.MOUSE.PAN;$('brush-cursor').hidden=true;renderer.domElement.classList.remove('brush-active');}
  if(next!=='process')player.pause();
  if(next!=='edit')stepTransition?.cancel();
  mode=next;document.body.classList.toggle('is-editing',next==='edit');
  for(const key of ['edit','process','compare']){$('mode-'+key).classList.toggle('active',next===key);$('mode-'+key).setAttribute('aria-pressed',String(next===key));}
  $('viewport').classList.toggle('process-mode',next==='process');$('viewport').classList.toggle('edit-mode',next==='edit');
  renderer.domElement.setAttribute('aria-label',next==='edit'?'原始头发参考、当前步骤选区和参考剪线':next==='process'?'剪发、烫发与逐束染色的三维操作过程':'原始头发与编辑结果的三维对比');
  $('pose-tabs').hidden=next!=='compare';$('process-controls').hidden=next!=='process';$('inspect-controls').hidden=next!=='edit';
  syncBrushTool();
  camera.layers.set(0);if(next==='process')camera.layers.enable(1);
  player.setEnabled(next==='process');inspector.setEnabled(next==='edit');hairObjects.forEach(object=>object.visible=next==='compare');
  $('process-detail').hidden=next!=='process'||!player.focusPoint;
  $('viewer-help').textContent=next==='edit'?($('selection-tool').value==='region'?'点击发丝选区 · 拖动旋转 · 滚轮缩放':'按住左键涂选 · 右键旋转 · 滚轮缩放'):next==='process'?'拖动旋转 · 滚轮缩放 · 发尾下落为展示动画':'拖动旋转 · 滚轮缩放 · 右键平移';
  const data=next==='edit'?sourceData:loaded;
  if(data){fitData(data);const d=data.descriptor;$('sample-note').textContent=`${d.displayed_strands===d.total_strands?'全部发丝 · 100%':'显示发丝'} ${fmt(d.displayed_strands)} / ${fmt(d.total_strands)} 根`;}
  refreshDisplayState();
  directIndicator();syncFlowView();renderWorkflow();
}
function fitData(data){const d=data.descriptor,a=data.arrays;const box=new THREE.Box3().setFromArray(a[d.stages[0].current]);box.expandByPoint(new THREE.Vector3(0,0,0));target=box.getCenter(new THREE.Vector3());radius=box.getSize(new THREE.Vector3()).length()/2;}
function syncBrushTool(){
  const tool=$('selection-tool').value;controls.mouseButtons.RIGHT=tool==='region'?THREE.MOUSE.PAN:THREE.MOUSE.ROTATE;
  renderer.domElement.classList.toggle('brush-active',tool!=='region');
  document.querySelectorAll('[data-brush-tool]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.brushTool===tool)));
  if(tool==='region')$('brush-cursor').hidden=true;
}
function refreshDisplayState(){
  $('display-state').textContent=mode==='edit'?(draftSnapshot?.operation.type==='dye'?'局部试色':'原始参考'):resultStatus;
}
function syncFlowView(){
  const editing=mode==='edit';
  document.querySelector('.lab-layout').dataset.view=mode;
  document.querySelector('.workspace-toolbar').hidden=editing&&!loaded;
  $('mode-edit').disabled=busy;
  document.querySelector('.selected-editor').hidden=!editing;
  $('finish-step').hidden=!editing;
  $('preview-button').hidden=!editing||!draftSnapshot||draftSnapshot.selectedIndex===draftSnapshot.plan.operations.length-1;
  $('result-actions').hidden=editing;
  $('run').hidden=editing||busy||!loaded?.preview||!diy?.displayedMatchesDraft;
  $('show-result').hidden=!loaded||busy;
  $('show-result').classList.toggle('result-primary',!!loaded&&!loaded.preview);
  $('manage-steps').hidden=!editing;
  $('manage-steps').disabled=busy||!draftSnapshot;
}
function updateWorkflowActive(index){
  const rail=$('workflow-steps');
  [...rail.children].forEach((button,i)=>button.setAttribute('aria-current',i===index?'step':'false'));
  const step=rail.children[index];
  if(!step)return;
  const view=rail.getBoundingClientRect(),box=step.getBoundingClientRect();
  if(box.right>view.right+1)rail.scrollLeft+=box.right-view.right;
  else if(box.left<view.left-1)rail.scrollLeft+=box.left-view.left;
}
function renderWorkflow(){
  const editing=mode==='edit',plan=editing||!loaded?draftSnapshot?.plan:loaded.plan,ops=plan?.operations||[];
  const key=JSON.stringify([editing,plan?.asset_id,ops.map(op=>[op.id,op.type])]);
  if(key!==workflowKey){
    workflowKey=key;
    $('workflow-steps').replaceChildren(...ops.map((op,i)=>{
      const button=document.createElement('button'),number=document.createElement('span'),label=document.createElement('span');
      button.type='button';number.className='hand-index';number.textContent=String(i+1).padStart(2,'0');
      label.textContent=OP_LABELS[op.type];button.append(number,label);
      button.onclick=()=>{
        if(mode==='edit')diy.inspectOperation(op.id).catch(fail);
        else if(mode==='compare')setStage(i+1);
        else if(player.process?.operations[i]){player.pause();player.seek(player.process.operations[i].start);}
      };
      return button;
    }));
  }
  updateWorkflowActive(editing?draftSnapshot?.selectedIndex:mode==='compare'?stageIndex-1:player.operation?.index);
  document.querySelectorAll('#workflow-steps button').forEach((button,i)=>{
    const confirmed=editing&&draftSnapshot?.confirmed.includes(ops[i].id);
    button.classList.toggle('is-confirmed',confirmed);
    button.querySelector('.hand-index').textContent=confirmed?'✓':String(i+1).padStart(2,'0');
    button.setAttribute('aria-label',`第 ${i+1} 步，${OP_LABELS[ops[i].type]}${confirmed?'，已确认':''}`);
    button.disabled=busy&&(editing||!loaded||!$('process-waiting').hidden);
  });
}
function renderInspection(operationOverride,{forceGuides=false}={}){
  if(!sourceData||!draftSnapshot||sourceData.descriptor.asset_id!==draftSnapshot.plan.asset_id)return;
  const {selectedIndex}=draftSnapshot,operation=operationOverride||draftSnapshot.operation;
  $('inspect-asset').textContent='原始头发 · '+({big_wavy1:'长卷发',short_curly1:'短卷发'}[sourceData.descriptor.asset_id]||catalog.asset_names?.[sourceData.descriptor.asset_id]||sourceData.descriptor.asset_id)+hairSourceNotice(sourceData.descriptor);
  const result=inspector.setOperation(operation,{showGuides:forceGuides||$('inspect-guides').checked,showSelection:$('inspect-highlight').checked,operations:[...draftSnapshot.plan.operations.slice(0,selectedIndex),operation]});
  $('inspect-title').textContent=`第 ${selectedIndex+1} 步 · ${OP_LABELS[operation.type]}`;
  $('inspect-selection-count').textContent=`选中 ${fmt(result.selected)} / ${fmt(result.total)} 根${sourceData.descriptor.displayed_strands===sourceData.descriptor.total_strands?'完整发丝':'显示样本'}`;
  $('inspect-description').textContent=result.hint;
  $('inspect-reference-note').textContent=selectedIndex>0?'这里显示原始头发；前面步骤造成的变化，请通过快速预览查看。':'这里只调整选区和参考参数；点快速预览后才执行剪烫。';
  const regions=operation.selection?.regions||['all'];
  document.querySelectorAll('[data-inspect-region]').forEach(button=>button.setAttribute('aria-pressed',String(regions.includes(button.dataset.inspectRegion))));
  document.querySelectorAll('.map-region').forEach(group=>group.classList.toggle('active',regions.includes('all')||regions.includes(group.dataset.zone)));
  $('region-label').textContent=regions.map(region=>region==='all'?'整顶':REGION_LABELS[region]||region).join(' · ');
  const local=operation.selection?.root_brush;
  $('local-selection-status').textContent=local===undefined?'':local.length===0?'局部选区已清空：本步骤不会处理任何发丝。':`局部选区 · ${fmt(result.selected)} 根显示样本；完整计算按同一发根范围选取真实发丝。`;
  $('brush-clear').disabled=busy||!local?.length;$('brush-region').disabled=busy||local===undefined;
  refreshDisplayState();
}
async function ensureSource(assetId){
  if(!sourceLoads.has(assetId)){
    const task=sourceQueue.catch(()=>{}).then(async()=>{
      const {job_id}=await json('/api/source-preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({asset_id:assetId})});
      for(;;){const job=await json('/api/jobs/'+job_id);if(job.status==='failed')throw new Error(job.error);
        if(job.status==='completed'){
          const base='/runs/'+encodeURIComponent(job.preview_run_id)+'/',d=await json(base+'preview.json');
          const buffer=await(await request(base+'preview.bin')).arrayBuffer();
          if(!d.source_only||d.asset_id!==assetId)throw new Error('原始模型参考与所选资产不一致。');
          return {descriptor:d,arrays:parseArrays(d,buffer)};
        }await new Promise(resolve=>setTimeout(resolve,500));
      }
    });
    sourceQueue=task;sourceLoads.set(assetId,task);task.catch(()=>sourceLoads.delete(assetId));
  }
  return sourceLoads.get(assetId);
}
async function showSource(assetId){
  $('source-loading').hidden=false;$('source-error').hidden=true;
  if(sourceData?.descriptor.asset_id!==assetId)inspector.setEnabled(false);
  try{
    const data=await ensureSource(assetId);if(draftSnapshot.plan.asset_id!==assetId)return;
    sourceData=data;inspector.setSource(data.descriptor,data.arrays);renderInspection();$('empty').hidden=true;
    if(mode==='edit'){inspector.setEnabled(true);fitData(data);view('front');setMode('edit');}
  }catch(error){if(draftSnapshot.plan.asset_id===assetId){$('source-error').hidden=false;$('inspect-retry').hidden=false;$('source-error').textContent='原始模型未能载入：'+error.message+'。可以点击“重新载入参考”重试。';}}
  finally{if(draftSnapshot.plan.asset_id===assetId)$('source-loading').hidden=true;}
}
function draftChanged(snapshot){
  handGestures?.cancel();localBrush?.cancel();
  const previous=draftSnapshot;
  const sameStep=previous?.operation.id===snapshot.operation.id&&!snapshot.assetChanged&&previous?.operation.type===snapshot.operation.type;
  draftSnapshot=snapshot;
  if(!sameStep){disarm();reportTool('');}
  renderInstrument($('hand-host'),{operation:snapshot.operation,diy,report:reportTool});
  if(!sameStep){
    stepTransition?.cancel();
    if(previous&&!snapshot.assetChanged&&mode==='edit'&&!reducedMotion.matches){
      const offset=snapshot.selectedIndex<previous.selectedIndex?-5:5;
      stepTransition=document.querySelector('.selected-editor').animate(
        [{opacity:.55,transform:`translateY(${offset}px)`},{opacity:1,transform:'translateY(0)'}],
        {duration:160,easing:'cubic-bezier(.23,1,.32,1)'}
      );
    }
  }
  directIndicator();
  if(snapshot.assetChanged){setMode('edit');showSource(snapshot.plan.asset_id);}
  else renderInspection();
  syncFlowView();renderWorkflow();
}
async function inspectStep(){
  if(busy)return;
  if(mode!=='edit')setMode('edit');if(!sourceData||sourceData.descriptor.asset_id!==draftSnapshot.plan.asset_id)await showSource(draftSnapshot.plan.asset_id);
  renderInspection();
}
function updateTransport(state) {
  $('process-seek').max=state.duration;$('process-seek').value=state.time;
  $('process-time').textContent=`${state.time.toFixed(1)} / ${state.duration.toFixed(1)} s`;
  $('process-play').textContent=state.playing?'暂停':state.complete?'重播':'播放';$('process-play').setAttribute('aria-pressed',String(state.playing));
  $('process-phase').textContent=state.complete?'本次操作完成':state.phase.label;
  $('process-operation').textContent=state.complete?'完成 · 查看结果或重播':`${String(state.operation.index+1).padStart(2,'0')} · ${names[state.operation.type]} / ${state.operation.isDye?'染发刷':state.operation.isPerm?'烫发棒与卷杠':'剪刀'}`;
  $('process-description').textContent=state.complete?'点击“前后对比”检查最终造型，或拖动时间线回看。':state.phase.detail;
  $('process-detail').hidden=mode!=='process'||!state.showTool;$('detail-tool').textContent=state.operation.isDye?'染发刷 / 逐束刷染':state.operation.isPerm?'卷杠缠绕 / 拆杠':'张开 / 闭合 / 剪落';
  if(mode!=='edit')updateWorkflowActive(mode==='compare'?stageIndex-1:state.operation.index);
}
function setupProcess(data,{autoplay=false,keepState=false}={}) {
  const resume=keepState&&player.process?{time:player.time,playing:player.playing}:null;
  player.setData(data.descriptor,data.arrays,data.plan,data.manifest||{});
  $('mode-process').disabled=false;$('mode-compare').disabled=false;
  $('process-play').disabled=false;$('process-seek').disabled=false;
  $('process-validation').textContent=data.preview
    ? (data.previewOnly?'抽样效果预览':'效果预览 · 完整资产正在计算')
    : '完整资产已校验';
  setMode(mode);
  if(resume){player.seek(resume.time);if(resume.playing)player.play();}
  else if(autoplay){setMode('process');view('front');player.play();}
  player.dirty=true;
}
function installBust(d,a) {
  for(const scene of scenes)for(const child of [...scene.children])if(child.userData.asset)dispose(child);
  for(const scene of scenes){const bust=headMesh(a);bust.userData.asset=true;scene.add(bust);}
  const box=new THREE.Box3().setFromArray(a[d.stages[0].current]);box.expandByPoint(new THREE.Vector3(0,0,0));target=box.getCenter(new THREE.Vector3());radius=box.getSize(new THREE.Vector3()).length()/2;
}
async function loadPreview(id,plan,{previewOnly=false}={}) {
  const generation=++loadGeneration,base='/runs/'+encodeURIComponent(id)+'/';
  const d=await json(base+'preview.json'),buffer=await(await request(base+'preview.bin')).arrayBuffer();if(generation!==loadGeneration)return;
  const a=parseArrays(d,buffer);loaded={id,descriptor:d,arrays:a,plan:clone(plan),preview:true,previewOnly};
  installBust(d,a);view('front');setStage(d.stages.length-1);setupProcess(loaded,{autoplay:true});
  $('empty').hidden=true;$('process-waiting').hidden=true;$('loaded-asset').textContent='输入 · '+d.asset_id+hairSourceNotice(d);
  renderWorkflow();
  $('total').textContent=fmt(d.total_strands);$('cut-count').textContent=previewOnly?'—':'计算中';$('perm-count').textContent=previewOnly?'—':'计算中';
  $('dye-count').textContent=previewOnly?'—':'计算中';
  $('verified').textContent=previewOnly?'未验收':'等待';$('verified').style.color='#bbac88';$('status').textContent=d.displayed_strands===d.total_strands?'全发丝预览':'抽样预览';
  $('operation-records').textContent=plan.operations.map((op,i)=>`${i+1}. ${names[op.type]}`).join(' → ')+(previewOnly?'。这里只试效果，生成完整结果后才能查看全量指标和下载。':'。完整发丝正在后台计算与检查。');
  $('downloads').replaceChildren();$('use-result-plan').disabled=busy;
  $('sample-note').textContent=`固定 ${fmt(d.displayed_strands)} 根试效果 / 原始资产 ${fmt(d.total_strands)} 根`;
  diy.setDisplayed(loaded);
}
async function loadResult(id,options={}) {
  const generation=++loadGeneration;$('status').textContent='读取中';$('error').hidden=true;
  try {
    const base='/runs/'+encodeURIComponent(id)+'/';
    const [d,manifest,verification,resultPlan]=await Promise.all([json(base+'preview.json'),json(base+'manifest.json'),json(base+'verification.json'),json(base+'plan.json')]);
    const buffer=await (await request(base+'preview.bin')).arrayBuffer();
    if(generation!==loadGeneration)return;
    if(verification.passed!==true||manifest.status!=='ready')throw new Error('这份完整结果尚未通过独立检查。');
    const a=parseArrays(d,buffer);loaded={id,descriptor:d,arrays:a,manifest,plan:resultPlan,verification};
    if(mode==='edit')setMode('process');
    installBust(d,a);if(!options.keepState)view('front');
    setStage(d.stages.length-1);setupProcess(loaded,options);$('empty').hidden=true;$('process-waiting').hidden=true;
    diy.setDisplayed(loaded);$('use-result-plan').disabled=busy;
    $('loaded-asset').textContent='输入 · '+manifest.asset_id+hairSourceNotice(d);
    $('sample-note').textContent=`固定同一批 ${fmt(d.displayed_strands)} 根预览 / 全量 ${fmt(d.total_strands)} 根计算`;
    $('total').textContent=fmt(manifest.total_strands);$('cut-count').textContent=fmt(manifest.changed_length_strands);
    $('perm-count').textContent=fmt(manifest.operations.filter(x=>x.type==='perm').reduce((s,x)=>s+x.changed_strands,0));
    $('dye-count').textContent=fmt(manifest.operations.filter(x=>x.type==='dye').reduce((s,x)=>s+x.changed_strands,0));
    $('verified').textContent=verification.passed?'通过':'失败';$('verified').style.color=verification.passed?'#83d5bd':'#ffb8a1';$('status').textContent=verification.passed?'结果已检查':'检查失败';
    $('operation-records').replaceChildren(...manifest.operations.map((op,i)=>{
      const row=document.createElement('div');row.className='record';const detail=document.createElement('div'),title=document.createElement('div'),sub=document.createElement('small'),value=document.createElement('strong');
      title.textContent=`${String(i+1).padStart(2,'0')} · ${op.id} / ${names[op.type]}`;
      sub.textContent=`${op.elapsed_seconds.toFixed(1)} 秒 · 原始 ID 连续保留`+(op.type==='perm'?` · 有效定型 ${(100*op.effective_setting).toFixed(1)}%`:'');
      value.textContent=`${fmt(op.changed_strands)} 根`;detail.append(title,sub);row.append(detail,value);return row;
    }));
    const files={'plan.json':'操作方案','current.hair':'当前发丝','rest.hair':'静止发丝','rod_state.npz':'物理交接','length_map.npz':'保留长度图','material.json':'材料参数','manifest.json':'执行记录','verification.json':'检查报告'};
    if(manifest.files?.['strand_colors.npz'])files['strand_colors.npz']='发丝颜色';
    $('downloads').replaceChildren(...Object.entries(files).map(([file,label])=>{const link=document.createElement('a');link.href=base+file+'?download=1';link.textContent=label;link.download=file;return link;}));
  }catch(error){fail(error);$('status').textContent='读取失败';throw error;}
}
function history() {
  $('history').replaceChildren(...catalog.history.map(item=>{
    const button=document.createElement('button'),label=document.createElement('div'),sub=document.createElement('small');
    label.textContent=`${item.asset_id} · ${item.operations.map(x=>names[x.type]).join(' → ')}`;
    sub.textContent=`${fmt(item.total_strands)} 根 · ${new Date(item.created_at).toLocaleString('zh-CN')} · ${item.id.slice(0,12)}`;
    button.append(label,sub);button.disabled=busy;button.onclick=async()=>{if(busy)return;try{await loadResult(item.id);$('results-dialog').close();}catch(error){fail(error);}};return button;
  }));
  if(!catalog.history.length)$('history').textContent='完整生成并检查通过的结果会保存在这里，快速预览不计入。';
}
async function refresh(){catalog=await json('/api/catalog');history();}
function lock(value){
  busy=value;diy.setBusy(value);directIndicator();$('history').inert=value;$('refresh').disabled=value;
  $('inspect-retry').disabled=value;document.querySelector('.inspect-region-picker').inert=value;
  for(const id of ['selection-tool','brush-size','root-brush-radius','brush-clear','brush-region'])$(id).disabled=value;
  if(!value){$('job').hidden=true;renderInspection();}
  $('history').querySelectorAll('button').forEach(button=>{button.disabled=value;});
  $('use-result-plan').disabled=value||!loaded;
  $('hand-history').inert=value||diy.jsonDirty;syncFlowView();renderWorkflow();
}
async function run(previewOnly=false) {
  handGestures?.cancel();localBrush?.cancel();
  if(mode==='edit'&&$('selection-tool').value!=='region'&&draftSnapshot?.operation.selection?.root_brush===undefined){fail(new Error('请先在头发上涂出局部选区，或切回“旋转／点击分区”后按区域运行。'));return;}
  if(busy)return;const previousMode=mode;busy=true;diy.clearError();let previewLoaded=false;
  try {
    const plan=await diy.submissionPlan();lock(true);++loadGeneration;
    await sourceQueue.catch(()=>{});
    await validateRemote(plan);
    $('job').hidden=false;$('progress').value=0;$('job-percent').textContent='';
    follow=true;$('process-follow').setAttribute('aria-pressed','true');setMode('process');player.pause();
    $('process-waiting').hidden=false;$('job-text').textContent=previewOnly?'正在准备抽样试效果':'正在准备剪烫过程与完整资产计算';
    renderWorkflow();
    if(window.innerWidth<=720)document.querySelector('.hand-view').scrollIntoView({behavior:'smooth',block:'start'});
    const {job_id}=await json(previewOnly?'/api/preview':'/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({asset_id:plan.asset_id,plan})});
    for(;;){
      const job=await json('/api/jobs/'+job_id);$('job-text').textContent=job.message;$('job-percent').textContent=Math.round(100*job.progress)+'%';$('progress').value=job.progress;
      if(job.status==='failed')throw new Error(job.error);
      if(job.preview_run_id&&!previewLoaded){await loadPreview(job.preview_run_id,plan,{previewOnly});previewLoaded=true;}
      if(job.status==='completed'){
        if(!previewOnly){await refresh();await loadResult(job.run_id,{keepState:previewLoaded,autoplay:!previewLoaded});}
        break;
      }
      await new Promise(resolve=>setTimeout(resolve,650));
    }
  }catch(error){
    fail(error);$('job-text').textContent='本次没有完成，请修正后重试';
    if(previewLoaded){
      $('process-validation').textContent='当前仅为抽样预览 · 本次完整结果未通过';
      $('cut-count').textContent='—';$('perm-count').textContent='—';$('dye-count').textContent='—';$('verified').textContent='未验收';$('verified').style.color='#bbac88';$('status').textContent='本次未完成';
      $('operation-records').textContent='只保留本次抽样试效果；完整计算未完成，没有已验收的完整下载文件。';$('downloads').replaceChildren();
      loaded.previewOnly=true;diy.setDisplayed(loaded);
    }else if(mode!==previousMode)setMode(previousMode);
  }finally{$('process-waiting').hidden=true;lock(false);}
}

diy=new DIYWorkbench(document.querySelector('.controls'),{onRun:run,validateRemote,exportRemote,onDraftChange:draftChanged,onInspect:inspectStep,onColorPreview:operation=>{if(mode==='edit')renderInspection(operation);},onStatus:text=>{resultStatus=text;refreshDisplayState();syncFlowView();}});
$('hand-region-slot').append($('inspect-controls'));
$('hand-history-slot').append($('hand-history'));
$('hand-direct').onclick=()=>{
  const toggle=$('hand-direct');
  if(toggle.disabled)return;
  const armed=toggle.getAttribute('aria-pressed')!=='true';
  localBrush?.cancel();$('selection-tool').value='region';syncBrushTool();
  toggle.setAttribute('aria-pressed',String(armed));
  if(!armed)$('viewer-help').textContent='点击发丝选区 · 拖动旋转 · 滚轮缩放';
  directIndicator();
  reportTool(armed?'在选中的发丝上拖动，松手保存。':'可以继续旋转或缩放模型。');
  if(armed&&window.innerWidth<=760)document.querySelector('.hand-view').scrollIntoView({block:'start'});
};
for(const button of document.querySelectorAll('[data-open-dialog]')){
  button.onclick=()=>{
    button.closest('details.studio-menu')?.removeAttribute('open');
    const dialog=$(button.dataset.openDialog);
    if(!dialog.open)dialog.showModal();
  };
}
for(const button of document.querySelectorAll('[data-close-dialog]'))button.onclick=()=>button.closest('dialog').close();
async function continueResult(){
  if(busy||!loaded)return;
  try{await diy.adopt(loaded.plan);await diy.requestEditView();$('results-dialog').close();}catch(error){fail(error);}
}
$('use-result-plan').onclick=continueResult;
for(const key of ['rest','current'])$('show-'+key).onclick=()=>{pose=key;for(const p of ['rest','current'])$('show-'+p).classList.toggle('active',p===key);setStage(stageIndex);};
$('mode-edit').onclick=()=>inspectStep().catch(fail);
$('mode-process').onclick=()=>{setMode('process');view('front');};$('mode-compare').onclick=()=>{setMode('compare');view('front');};
$('inspect-guides').onchange=()=>renderInspection();$('inspect-highlight').onchange=()=>renderInspection();
$('inspect-retry').onclick=()=>{if(busy)return;sourceLoads.delete(draftSnapshot.plan.asset_id);showSource(draftSnapshot.plan.asset_id);};
$('brush-size').oninput=()=>{$('brush-size-value').textContent=$('brush-size').value+' px';};
$('selection-tool').onchange=()=>{handGestures?.cancel();disarm();syncBrushTool();$('viewer-help').textContent=$('selection-tool').value==='region'?'点击发丝选区 · 拖动旋转 · 滚轮缩放':'按住左键涂选 · 右键旋转 · 滚轮缩放';$('brush-feedback').textContent=$('selection-tool').value==='region'?'':$('selection-tool').value==='add'?'用画笔涂过头发，松手保存这一笔。':'涂过已选发束可以减去；未选中的部分不会新增。';};
$('brush-clear').onclick=()=>{try{localBrush.cancel();diy.clearRootBrush();$('brush-feedback').textContent='局部选区已清空；撤销可以恢复。';}catch(error){fail(error);}};
$('brush-region').onclick=()=>{try{localBrush.cancel();diy.useRegionSelection();$('selection-tool').value='region';syncBrushTool();$('viewer-help').textContent='点击发丝选区 · 拖动旋转 · 滚轮缩放';$('brush-feedback').textContent='已返回当前区域选择，局部限制已移除。';}catch(error){fail(error);}};
$('inspect-focus').onclick=()=>{const regions=draftSnapshot?.operation.selection?.regions||['all'];view(regions.length===1&&regions[0]!=='all'?regions[0]:'reset');};
document.querySelectorAll('[data-inspect-region]').forEach(button=>button.onclick=event=>{try{diy.selectRegion(button.dataset.inspectRegion,{toggle:event.ctrlKey||event.metaKey});}catch(error){fail(error);}});
document.querySelector('.inspect-region-picker svg').onclick=event=>{
  const region=event.target.closest('.map-region')?.dataset.zone;
  if(!region||busy)return;
  try{diy.selectRegion(region,{toggle:event.ctrlKey||event.metaKey});}catch(error){fail(error);}
};
$('process-play').onclick=()=>{if(!player.process)return;if(player.playing)player.pause();else player.play();};
$('process-replay').onclick=()=>{if(!player.process)return;setMode('process');player.seek(0);player.play();};
$('process-seek').oninput=()=>{const seconds=Number($('process-seek').value);player.pause();player.seek(seconds);};
$('process-speed').onchange=()=>{player.speed=Number($('process-speed').value);};
$('process-follow').onclick=()=>{follow=!follow;$('process-follow').setAttribute('aria-pressed',String(follow));};
$('view-picker').onchange=event=>{
  const picker=event.currentTarget;if(!picker.value)return;
  follow=false;$('process-follow').setAttribute('aria-pressed','false');view(picker.value);picker.value='';
};
$('refresh').onclick=()=>refresh().catch(fail);
try{
  initViewer();await refresh();
  setMode('edit');
}catch(error){fail(error);}
// target-driven planning (planner or agent) and procedure films; reaches the editor only through these callbacks
new RestylePanel($('restyle-panel'),{catalog:()=>catalog,activeAsset:()=>diy.activeAsset,request:json,onError:fail,
  adopt:async plan=>{if(busy)throw new Error('正在计算，请稍后再载入方案');await diy.adopt(plan);await diy.requestEditView();$('planner-dialog').close();},
  editorPlan:()=>diy.checkedSnapshot()});
const reconstruction=new ReconstructionFlow({
  canOpen:()=>!busy,
  onSample:async()=>{await refresh();if(!diy.activeAsset)diy.install(catalog);await diy.requestEditView();},
  onReady:async job=>{
    await refresh();const assetId=completedAsset(job,catalog.assets);
    if(!assetId)throw new Error('当前头部版本尚未确认或资产尚未登记，请返回检查页确认后重试。');
    sourceLoads.delete(assetId);diy.install(catalog,{activeAsset:assetId});await diy.requestEditView();
    const direction=reviewEditorDirection(job.review_camera);
    if(direction&&target){controls.target.copy(target);camera.position.copy(target).add(new THREE.Vector3(...direction).multiplyScalar(fittedDistance()));controls.update();}
  }
});
$('rebuild-head').onclick=()=>{if(!busy){document.querySelector('.studio-menu').open=false;reconstruction.show();}};
// ?adopt=<job id>: a plan from the step demo page (lab.html), loaded into the editor
const adoptJob=new URLSearchParams(location.search).get('adopt');
if(adoptJob&&/^[a-f0-9]{32}$/.test(adoptJob)){
  try{
    const job=await json('/api/restyle/jobs/'+adoptJob);
    const plan=job.kind==='plan'?job.summary?.editable_plan:await json(`/restyle/${adoptJob}/plan.json`);
    if(!plan)throw new Error('这份方案没有可以在编辑器里运行的步骤');
    if(!catalog.assets.includes(plan.asset_id))throw new Error(`这台机器没有安装 ${plan.asset_id}，不能载入这份方案`);
    await reconstruction.ready;reconstruction.stopPoll();reconstruction.hide();
    diy.install(catalog,{activeAsset:plan.asset_id});await diy.adopt(plan);await diy.requestEditView();
  }catch(error){fail(error);}
}
const requestedAsset=new URLSearchParams(location.search).get('asset');
if(requestedAsset&&catalog?.assets.includes(requestedAsset)){
  await reconstruction.ready;reconstruction.stopPoll();reconstruction.hide();
  if(diy.activeAsset!==requestedAsset)diy.install(catalog,{activeAsset:requestedAsset});
  await diy.requestEditView();
}

const linkedRestyle=new URLSearchParams(location.search).get('restyle');
if(linkedRestyle&&/^[a-f0-9]{32}$/.test(linkedRestyle)){
  await reconstruction.ready;reconstruction.stopPoll();reconstruction.hide();
  if(!diy.activeAsset&&catalog?.assets.length)diy.install(catalog);
  if(!$('planner-dialog').open)$('planner-dialog').showModal();
}
