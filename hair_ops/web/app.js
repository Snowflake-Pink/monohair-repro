import * as THREE from './vendor/three.module.js';
import { OrbitControls } from './vendor/OrbitControls.js';
import { ProcessPlayer } from './process-viewer.js';

const $ = id => document.getElementById(id);
const names = {cut_plane:'自然姿态齐剪',cut_lifted:'提拉剪切',cut_length:'长度控制',thin:'确定性打薄',perm:'卷杠定型'};
const presetNames = {cut_and_tip_perm:'一刀齐 + 发尾平卷',lift_and_spiral:'右区提拉 + 螺旋卷',back_only:'仅后区剪烫',uniform_layer:'等保留长度',controlled_thinning:'可复现的随机打薄',short_curly_cut_perm:'短卷发修剪 + 发尾烫'};
const fmt = value => Number(value).toLocaleString('zh-CN');
const clone = value => JSON.parse(JSON.stringify(value));
let catalog, draft, loaded, stageIndex=0, pose='rest', loadGeneration=0;
let mode='process',player,follow=true,busy=false,lastTime=0;
let detailSize={width:230,height:180};
const fail = error => { $('error').textContent = error.message || String(error); $('error').hidden=false; };
async function request(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) { let message; try {message=(await response.json()).error;} catch {message=response.statusText;} throw new Error(message || `HTTP ${response.status}`); }
  return response;
}
async function json(url, options) { return (await request(url, options)).json(); }
function option(value, label) { const el=document.createElement('option');el.value=value;el.textContent=label;return el; }
function writeDraft() { $('plan').value=JSON.stringify(draft,null,2); }
function syncForm() {
  const cut=draft.operations.find(x=>x.type!=='perm'), perm=draft.operations.find(x=>x.type==='perm');
  const region=cut?.selection?.regions || ['all'];
  $('region').value=region.length===1?region[0]:'all';
  $('region').disabled=region.length!==1;
  $('cut-kind').textContent=names[cut?.type] || '自定义';
  const height=$('height'), label=height.parentElement.firstChild;
  label.textContent=cut?.type==='cut_length'?'保留长度 / mm':'鼻尖下方基准 / mm';
  height.value=cut?.length_mm??cut?.height_below_nose_mm??85;
  height.disabled=!cut || !['cut_plane','cut_length'].includes(cut.type) || !!cut.guide || !!cut.length_map;
  $('minimum').value=cut?.min_keep_length_mm??20; $('minimum').disabled=!cut;
  $('elevation').value=cut?.elevation_deg??90;$('overdirection').value=cut?.overdirection_deg??0;
  document.querySelectorAll('.lift-only').forEach(el=>el.hidden=cut?.type!=='cut_lifted'||cut.guide?.type==='stationary');
  $('cut-hint').textContent=cut?.type==='cut_lifted'?'提拉姿态按头皮法向、角度和引导平面计算保留长度；引导平面可在 JSON 中编辑。':cut?.type==='thin'?'按原始发丝 ID 和种子确定打薄结果。概率和保留比例可在 JSON 中编辑。':'保留原发丝的曲线前缀；参数以固定工作坐标和估计鼻尖为参考。';
  $('perm-enabled').checked=!!perm;
  $('perm-enabled').disabled=draft.operations.filter(x=>x.type==='perm').length>1;
  const permRegions=perm?.selection?.regions||['all'];$('perm-region').value=permRegions.length===1?permRegions[0]:'all';$('perm-region').disabled=permRegions.length!==1;
  const fields={diameter:['rod_diameter_mm',24],time:['time_s',900],washes:['washes',0],pitch:['pitch_mm',8],handedness:['handedness',1],tau:['tau_set_s',600],'max-setting':['max_setting',.85],'wash-tau':['wash_decay_cycles',20],springback:['springback_fraction',0]};
  for(const [id,[key,fallback]] of Object.entries(fields)) $(id).value=perm?.[key]??fallback;
  $('tip-length').value=perm?.zone?.from_tip_mm??60;$('tip-length').disabled=!!perm&&!('from_tip_mm' in (perm.zone??{from_tip_mm:60}));
  $('wrap').value=perm?.wrap??'planar';
  document.querySelectorAll('.spiral-only').forEach(el=>el.hidden=$('wrap').value!=='spiral');
}
function choosePreset() {
  const selected=catalog.presets.find(x=>x.id===$('preset').value);
  if (!selected) return;
  draft=clone(selected.plan);draft.asset_id=$('asset').value;
  syncForm();writeDraft();$('error').hidden=true;
  $('draft-note').textContent='方案已修改，点击执行后更新画面';
}
function listPresets() {
  const primary=new Set(['cut_and_tip_perm','short_curly_cut_perm']);
  const available=catalog.presets.filter(x=>x.plan.asset_id===$('asset').value).sort((a,b)=>Number(primary.has(b.id))-Number(primary.has(a.id)));
  $('preset').replaceChildren(...available.map(x=>option(x.id,presetNames[x.id]||x.id)));
  choosePreset();
}
function changeForm() {
  try {
    // Always begin with the textarea, preserving additional operations the user added.
    draft=JSON.parse($('plan').value);draft.asset_id=$('asset').value;
    const cut=draft.operations.find(x=>x.type!=='perm');let perm=draft.operations.find(x=>x.type==='perm');
    if(cut) {
      if(!$('region').disabled) cut.selection={...(cut.selection||{}),regions:[$('region').value]};
      cut.min_keep_length_mm=Number($('minimum').value);
      if(!$('height').disabled) cut[cut.type==='cut_length'?'length_mm':'height_below_nose_mm']=Number($('height').value);
      if(cut.type==='cut_lifted'&&cut.guide?.type!=='stationary') {cut.elevation_deg=Number($('elevation').value);cut.overdirection_deg=Number($('overdirection').value);}
    }
    if(!$('perm-enabled').checked) { draft.operations=draft.operations.filter(x=>x!==perm);perm=null; }
    else {
      if(!perm) {perm={id:'tip_perm_'+draft.operations.length,type:'perm',zone:{from_tip_mm:70},root_protect_mm:30,transition_mm:10};draft.operations.push(perm);}
      if(!$('perm-region').disabled)perm.selection={...(perm.selection||{}),regions:[$('perm-region').value]};
      const map={diameter:'rod_diameter_mm',time:'time_s',washes:'washes',handedness:'handedness',tau:'tau_set_s','max-setting':'max_setting','wash-tau':'wash_decay_cycles',springback:'springback_fraction'};
      for(const [id,key] of Object.entries(map)) perm[key]=Number($(id).value);
      if(!$('tip-length').disabled) perm.zone={from_tip_mm:Number($('tip-length').value)};
      perm.wrap=$('wrap').value;perm.pitch_mm=perm.wrap==='spiral'?Number($('pitch').value):0;
    }
    writeDraft();document.querySelectorAll('.spiral-only').forEach(el=>el.hidden=$('wrap').value!=='spiral');$('error').hidden=true;
    $('draft-note').textContent='参数已修改，点击执行后播放新过程';
  } catch(error) { fail(new Error('请先修正方案 JSON：'+error.message)); }
}

let renderer, camera, controls, scenes, hairObjects=[], target, radius;
function initViewer() {
  renderer=new THREE.WebGLRenderer({antialias:true,alpha:true});renderer.setPixelRatio(Math.min(devicePixelRatio,2));
  renderer.setClearColor(0x000000,0);renderer.autoClear=false;
  $('viewport').prepend(renderer.domElement);renderer.domElement.setAttribute('aria-label','原始头发与编辑结果的三维对比');
  camera=new THREE.PerspectiveCamera(34,1,.005,30);camera.up.set(0,0,1);
  controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=true;controls.dampingFactor=.12;
  controls.addEventListener('start',()=>{if(mode==='process'){follow=false;$('process-follow').setAttribute('aria-pressed','false');}});
  scenes=[new THREE.Scene(),new THREE.Scene()];
  for(const scene of scenes) {const ambient=new THREE.HemisphereLight(0xd6e9ed,0x343239,2.1);ambient.layers.enable(1);scene.add(ambient);const light=new THREE.DirectionalLight(0xffead0,2.8);light.position.set(-1,-2,3);light.layers.enable(1);scene.add(light);}
  player=new ProcessPlayer(scenes[1],updateTransport);
  new ResizeObserver(()=>{const rect=$('viewport').getBoundingClientRect();renderer.setSize(rect.width,rect.height,false);}).observe($('viewport'));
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
      const nextYaw=yaw+delta*blend,nextElevation=elevation+(Math.atan2(.28,3.1)-elevation)*blend,nextDistance=distance+(radius*Math.hypot(3.1,.28)-distance)*blend;
      controls.target.lerp(look,blend);camera.position.copy(controls.target).add(new THREE.Vector3(Math.cos(nextYaw)*Math.cos(nextElevation),Math.sin(nextYaw)*Math.cos(nextElevation),Math.sin(nextElevation)).multiplyScalar(nextDistance));
    }
    controls.update();renderer.setScissorTest(false);renderer.clear();renderer.setScissorTest(true);
    const w=renderer.domElement.clientWidth,h=renderer.domElement.clientHeight,half=w/2;camera.aspect=(mode==='process'?w:half)/h;camera.updateProjectionMatrix();
    if(mode==='process'){renderer.setViewport(0,0,w,h);renderer.setScissor(0,0,w,h);renderer.render(scenes[1],camera);player.renderDetail(renderer,w,h,detailSize);}
    else for(let i=0;i<2;i++){renderer.setViewport(i*half,0,half,h);renderer.setScissor(i*half,0,half,h);renderer.render(scenes[i],camera);}
  });
}
function dispose(object) {object.traverse(node=>{node.geometry?.dispose();if(Array.isArray(node.material))node.material.forEach(x=>x.dispose());else node.material?.dispose();});object.removeFromParent();}
function parseArrays(descriptor, buffer) {
  const result={}, types={'<f4':Float32Array,'<u4':Uint32Array,'|i1':Int8Array};
  for(const [key,item] of Object.entries(descriptor.arrays)) {
    const Type=types[item.dtype],count=item.shape.reduce((a,b)=>a*b,1);
    if(!Type || !Number.isSafeInteger(count) || item.byte_length!==count*Type.BYTES_PER_ELEMENT || item.byte_offset%Type.BYTES_PER_ELEMENT || item.byte_offset<0 || item.byte_offset+item.byte_length>buffer.byteLength) throw new Error('预览二进制描述不合法：'+key);
    result[key]=new Type(buffer,item.byte_offset,count);
  }return result;
}
function curves(points,offsets,color) {
  const indices=[];
  for(let i=0;i<offsets.length-1;i++)for(let j=offsets[i];j<offsets[i+1]-1;j++)indices.push(j,j+1);
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(points,3));geometry.setIndex(indices);
  return new THREE.LineSegments(geometry,new THREE.LineBasicMaterial({color,transparent:true,opacity:.86}));
}
function setStage(index) {
  if(!loaded)return;stageIndex=index;
  for(const object of hairObjects)dispose(object);
  const {descriptor:d,arrays:a}=loaded,original=d.stages[0],selected=d.stages[index];
  hairObjects=[curves(a[original.current],a[original.offsets],0xa38c75),curves(a[selected[pose]],a[selected.offsets],0xd2a976)];
  scenes.forEach((scene,i)=>scene.add(hairObjects[i]));
  hairObjects.forEach(object=>object.visible=mode==='compare');
  $('stage-label').textContent=index===0?'原始参考':`${String(index).padStart(2,'0')} · ${selected.label}`;
  $('pose-label').textContent=pose==='rest'?'静止形状 · 未计重力与接触':'剪后当前姿态 · 尚未松弛';
  $('stages').replaceChildren(...d.stages.map((stage,i)=>{const b=document.createElement('button');b.textContent=i===0?'00 · 输入':`${String(i).padStart(2,'0')} · ${stage.label}`;b.classList.toggle('active',i===index);b.onclick=()=>setStage(i);return b;}));
}
function view(name) {
  if(!target)return;const directions={front:[0,-1,.08],back:[0,1,.08],side:[1,0,.08],reset:[.12,-1,.14]};
  camera.position.copy(target).add(new THREE.Vector3(...directions[name]).normalize().multiplyScalar(radius*(mode==='process'?3.1:3.9)));controls.target.copy(target);controls.update();
}
function setMode(next) {
  mode=next;$('viewport').classList.toggle('process-mode',next==='process');$('mode-process').classList.toggle('active',next==='process');$('mode-compare').classList.toggle('active',next==='compare');
  renderer.domElement.setAttribute('aria-label',next==='process'?'剪刀剪切与烫发棒卷绕的三维操作过程':'原始头发与编辑结果的三维对比');
  $('pose-tabs').hidden=next==='process';$('process-controls').hidden=next!=='process';$('comparison-stages').hidden=next==='process';
  camera.layers.set(0);if(next==='process')camera.layers.enable(1);
  player.setEnabled(next==='process');hairObjects.forEach(object=>object.visible=next==='compare');
  $('process-detail').hidden=next!=='process'||!player.focusPoint;
  $('viewer-help').textContent=next==='process'?'拖动旋转 · 滚轮缩放 · 发尾下落为展示动画':'拖动旋转 · 滚轮缩放 · 右键平移';
}
function updateTransport(state) {
  $('process-seek').max=state.duration;$('process-seek').value=state.time;
  $('process-time').textContent=`${state.time.toFixed(1)} / ${state.duration.toFixed(1)} s`;
  $('process-play').textContent=state.playing?'暂停':state.complete?'重播全过程':'播放全过程';$('process-play').setAttribute('aria-pressed',String(state.playing));
  $('process-phase').textContent=state.complete?'本次剪烫完成':state.phase.label;
  $('process-operation').textContent=state.complete?'完成 · 查看结果或重播':`${String(state.operation.index+1).padStart(2,'0')} · ${names[state.operation.type]} / ${state.operation.isPerm?'烫发棒与卷杠':'剪刀'}`;
  $('process-description').textContent=state.complete?'点击“结果对比”检查最终造型，或拖动时间线回看。':state.phase.detail;
  $('process-detail').hidden=mode!=='process'||!state.showTool;$('detail-tool').textContent=state.operation.isPerm?'卷杠缠绕 / 拆杠':'张开 / 闭合 / 剪落';
  $('playback-status').textContent=state.playing?'正在播放 · 可随时暂停或拖动进度':state.complete?'操作过程已播放完成':'拖动时间线，查看工具接触与发束变化';
  document.querySelectorAll('#process-milestones button[data-operation]').forEach(button=>button.classList.toggle('active',Number(button.dataset.operation)===state.operation.index));
}
function setupProcess(data,{autoplay=false,keepState=false}={}) {
  const resume=keepState&&player.process?{time:player.time,playing:player.playing}:null;
  const process=player.setData(data.descriptor,data.arrays,data.plan,data.manifest||{});
  $('process-play').disabled=false;$('process-seek').disabled=false;
  $('process-milestones').replaceChildren(...process.operations.map(op=>{const button=document.createElement('button');button.textContent=`${String(op.index+1).padStart(2,'0')} · ${op.isPerm?'卷杠烫发':'剪刀剪发'}`;button.dataset.operation=op.index;button.onclick=()=>{setMode('process');player.pause();player.seek(op.start);};return button;}));
  const end=document.createElement('button');end.textContent='完成造型';end.onclick=()=>{setMode('process');player.pause();player.seek(process.duration);};$('process-milestones').append(end);
  $('process-validation').textContent=data.preview?'本次抽样预览 · 完整资产正在计算':'完整资产已校验 · 工具路径与下落为过程示意';
  setMode(mode);if(resume){player.seek(resume.time);if(resume.playing)player.play();}else if(autoplay){setMode('process');view('front');player.play();}
  player.dirty=true;
}
function installBust(d,a) {
  for(const scene of scenes)for(const child of [...scene.children])if(child.userData.asset)dispose(child);
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(a.bust_v,3));geometry.setIndex(new THREE.BufferAttribute(a.bust_f,1));geometry.computeVertexNormals();
  for(const scene of scenes){const bust=new THREE.Mesh(geometry.clone(),new THREE.MeshStandardMaterial({color:0x738385,roughness:.84,metalness:.08,side:THREE.DoubleSide}));bust.userData.asset=true;scene.add(bust);}geometry.dispose();
  const box=new THREE.Box3().setFromArray(a[d.stages[0].current]);box.expandByPoint(new THREE.Vector3(0,0,0));target=box.getCenter(new THREE.Vector3());radius=box.getSize(new THREE.Vector3()).length()/2;
}
async function loadPreview(id,plan) {
  const generation=++loadGeneration,base='/runs/'+encodeURIComponent(id)+'/';
  const d=await json(base+'preview.json'),buffer=await(await request(base+'preview.bin')).arrayBuffer();if(generation!==loadGeneration)return;
  const a=parseArrays(d,buffer);loaded={id,descriptor:d,arrays:a,plan,preview:true};installBust(d,a);setStage(d.stages.length-1);setupProcess(loaded,{autoplay:true});
  $('empty').hidden=true;$('process-waiting').hidden=true;$('total').textContent=fmt(d.total_strands);$('cut-count').textContent='计算中';$('perm-count').textContent='计算中';$('verified').textContent='等待';$('verified').style.color='#bbac88';$('status').textContent='抽样预览';
  $('operation-records').textContent='已在同一批原始 ID 上执行本次方案，完整发丝正在后台计算与校验。';$('downloads').replaceChildren();
  $('sample-note').textContent=`固定 ${fmt(d.displayed_strands)} 根过程预览 · 后台计算 ${fmt(d.total_strands)} 根`;
  $('draft-note').textContent='本次流程已开始，完整资产在后台继续计算';
}
async function loadResult(id,options={}) {
  const generation=++loadGeneration;$('status').textContent='读取中';$('error').hidden=true;
  try {
    const base='/runs/'+encodeURIComponent(id)+'/';
    const [d,manifest,verification,resultPlan]=await Promise.all([json(base+'preview.json'),json(base+'manifest.json'),json(base+'verification.json'),json(base+'plan.json')]);
    const buffer=await (await request(base+'preview.bin')).arrayBuffer();
    if(generation!==loadGeneration)return;
    const a=parseArrays(d,buffer);loaded={id,descriptor:d,arrays:a,manifest,plan:resultPlan,verification};
    $('asset').value=manifest.asset_id;listPresets();draft=resultPlan;
    $('preset').append(option('__result','当前载入结果的方案'));$('preset').value='__result';syncForm();writeDraft();
    installBust(d,a);if(!options.keepState)view('front');
    setStage(d.stages.length-1);setupProcess(loaded,options);$('empty').hidden=true;$('process-waiting').hidden=true;
    $('draft-note').textContent='完整结果已通过检查；点击播放可重看剪烫过程';
    $('loaded-asset').textContent='输入 · '+manifest.asset_id;
    $('sample-note').textContent=`固定同一批 ${fmt(d.displayed_strands)} 根预览 / 全量 ${fmt(d.total_strands)} 根计算`;
    $('total').textContent=fmt(manifest.total_strands);$('cut-count').textContent=fmt(manifest.changed_length_strands);
    $('perm-count').textContent=fmt(manifest.operations.filter(x=>x.type==='perm').reduce((s,x)=>s+x.changed_strands,0));
    $('verified').textContent=verification.passed?'通过':'失败';$('verified').style.color=verification.passed?'#83d5bd':'#ffb8a1';$('status').textContent=verification.passed?'结果已检查':'检查失败';
    $('operation-records').replaceChildren(...manifest.operations.map((op,i)=>{
      const row=document.createElement('div');row.className='record';const detail=document.createElement('div'),title=document.createElement('div'),sub=document.createElement('small'),value=document.createElement('strong');
      title.textContent=`${String(i+1).padStart(2,'0')} · ${op.id} / ${names[op.type]}`;
      sub.textContent=`${op.elapsed_seconds.toFixed(1)} 秒 · 原始 ID 连续保留`+(op.type==='perm'?` · 有效定型 ${(100*op.effective_setting).toFixed(1)}%`:'');
      value.textContent=`${fmt(op.changed_strands)} 根`;detail.append(title,sub);row.append(detail,value);return row;
    }));
    const files={'plan.json':'操作方案','current.hair':'当前发丝','rest.hair':'静止发丝','rod_state.npz':'物理交接','length_map.npz':'保留长度图','material.json':'材料参数','manifest.json':'执行记录','verification.json':'检查报告'};
    $('downloads').replaceChildren(...Object.entries(files).map(([file,label])=>{const link=document.createElement('a');link.href=base+file+'?download=1';link.textContent=label;link.download=file;return link;}));
  }catch(error){fail(error);$('status').textContent='读取失败';}
}
function history() {
  $('history').replaceChildren(...catalog.history.map(item=>{const b=document.createElement('button'),label=document.createElement('div'),sub=document.createElement('small');label.textContent=`${item.asset_id} · ${item.operations.map(x=>names[x.type]).join(' → ')}`;sub.textContent=`${fmt(item.total_strands)} 根 · ${new Date(item.created_at).toLocaleString('zh-CN')} · ${item.id.slice(0,12)}`;b.append(label,sub);b.onclick=()=>loadResult(item.id);return b;}));
  if(!catalog.history.length)$('history').textContent='还没有生成结果。';
}
async function refresh() {catalog=await json('/api/catalog');history();}
async function run() {
  $('error').hidden=true;
  try {
    const plan=JSON.parse($('plan').value);
    if(plan.asset_id!==$('asset').value)throw new Error('方案中的 asset_id 与所选资产不同，请选择对应资产。');
    busy=true;$('run').disabled=true;document.querySelector('.controls-scroll').inert=true;$('job').hidden=false;$('progress').value=0;
    follow=true;$('process-follow').setAttribute('aria-pressed','true');setMode('process');player.pause();$('process-waiting').hidden=false;$('job-text').textContent='准备本次方案的过程预览';$('draft-note').textContent='正在准备，预览就绪后自动播放剪刀与卷杠操作';
    if(window.innerWidth<=720)document.querySelector('.workspace').scrollIntoView({behavior:'smooth',block:'start'});
    let previewLoaded=false;
    const {job_id}=await json('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({asset_id:$('asset').value,plan})});
    for(;;) {
      const job=await json('/api/jobs/'+job_id);$('job-text').textContent=job.message;$('job-percent').textContent=Math.round(100*job.progress)+'%';$('progress').value=job.progress;
      if(job.status==='failed')throw new Error(job.error);
      if(job.preview_run_id&&!previewLoaded){await loadPreview(job.preview_run_id,plan);previewLoaded=true;}
      if(job.status==='completed'){await refresh();await loadResult(job.run_id,{keepState:previewLoaded,autoplay:!previewLoaded});break;}
      await new Promise(resolve=>setTimeout(resolve,1000));
    }
  }catch(error){fail(error);$('process-validation').textContent='本次执行失败，请查看左侧错误信息';}finally{busy=false;$('run').disabled=false;document.querySelector('.controls-scroll').inert=false;$('process-waiting').hidden=true;}
}
$('asset').onchange=listPresets;$('preset').onchange=choosePreset;$('run').onclick=run;
for(const id of ['region','height','minimum','elevation','overdirection','perm-enabled','perm-region','diameter','tip-length','wrap','time','washes','pitch','handedness','tau','max-setting','wash-tau','springback'])$(id).addEventListener('change',changeForm);
function syncFromJson(showError) {try{const parsed=JSON.parse($('plan').value);if(!Array.isArray(parsed.operations))throw new Error('缺少 operations 数组');draft=parsed;syncForm();$('error').hidden=true;$('draft-note').textContent='方案已修改，执行后播放本次剪烫过程';}catch(error){if(showError)fail(error);}}
$('plan').addEventListener('input',()=>syncFromJson(false));
$('plan').addEventListener('change',()=>syncFromJson(true));
for(const key of ['rest','current'])$('show-'+key).onclick=()=>{pose=key;for(const p of ['rest','current'])$('show-'+p).classList.toggle('active',p===key);setStage(stageIndex);};
$('mode-process').onclick=()=>{setMode('process');view('front');};$('mode-compare').onclick=()=>{setMode('compare');view('front');};
$('process-play').onclick=()=>{if(!player.process)return;if(player.playing)player.pause();else player.play();};
$('process-replay').onclick=()=>{if(!player.process)return;setMode('process');player.seek(0);player.play();};
$('process-seek').oninput=()=>{const seconds=Number($('process-seek').value);player.pause();player.seek(seconds);};
$('process-speed').onchange=()=>{player.speed=Number($('process-speed').value);};
$('process-follow').onclick=()=>{follow=!follow;$('process-follow').setAttribute('aria-pressed',String(follow));};
document.querySelectorAll('[data-view]').forEach(button=>button.onclick=()=>{follow=false;$('process-follow').setAttribute('aria-pressed','false');view(button.dataset.view);});$('refresh').onclick=()=>refresh().catch(fail);
try {
  initViewer();await refresh();$('asset').replaceChildren(...catalog.assets.map(x=>option(x,x)));listPresets();
  const initial=catalog.history.find(x=>x.asset_id===$('asset').value)||catalog.history[0];
  if(initial)await loadResult(initial.id);
  if(!catalog.assets.length){$('run').disabled=true;throw new Error('assets/ 下尚未安装发丝资产，请先按说明准备素材。');}
}catch(error){fail(error);}
