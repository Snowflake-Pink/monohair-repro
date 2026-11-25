import {HeadReview} from './head-review.js';
import {ReconstructionView} from './reconstruction-view.js';
import {STAGES,TERMINAL,stageState,mergeEvents} from './reconstruction-core.mjs';

const labels={level:['01','平视','相机与眼睛同高'],high:['02','略高','从略高处拍清头顶'],low:['03','略低','从略低处拍清下巴与鼻底']};
const statuses={completed:'已完成',running:'重建中',queued:'等待中',ready:'视频已上传',uploading:'待上传',failed:'未完成',cancelled:'已取消',interrupted:'已中断',cancelling:'正在取消'};
const api='/api/reconstruction';
async function json(url,options){const response=await fetch(url,options);const result=await response.json();if(!response.ok)throw new Error(result.error||'请求未完成');return result;}
const post=(url,body={})=>json(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
const storage={get(key){try{return localStorage.getItem(key);}catch{return null;}},set(key,value){try{localStorage.setItem(key,value);}catch{}}};

export class ReconstructionFlow{
 constructor({onReady,onSample,canOpen=()=>true}){
  this.onReady=onReady;this.onSample=onSample;this.canOpen=canOpen;this.files={};this.urls={};this.events=[];this.lastSequence=0;this.frameKeys=new Set();this.closed=false;
  this.host=document.createElement('section');this.host.className='recon-shell';this.host.setAttribute('role','dialog');this.host.setAttribute('aria-modal','true');this.host.setAttribute('aria-labelledby','recon-title');
  this.host.innerHTML=`<header class="recon-top"><a class="recon-brand" href="/">HAIR LAB <span>/</span></a><span id="recon-journey">采集视频 <i>→</i> 正在重建 <i>→</i> 检查与调整 <i>→</i> 发型工作台</span><button id="recon-sample" class="recon-text-button">使用现有模型 ↗</button></header>
   <div id="recon-welcome" class="recon-welcome"><div class="recon-heading"><div class="recon-kicker">FROM EVERY ANGLE</div><h1 id="recon-title">先认识你，<br><em>再定义你的发型。</em></h1><p>用三段视频，把真实面孔带进三维工作台。<br>我们会整理每个视角，重建头部，再开始剪、烫、染。</p></div>
   <div class="recon-capture-guide"><span class="recon-orbit-guide">↻</span><div><b>人保持不动，让相机绕头一周。</b><p>同一人、同次拍摄，保持睁眼、自然表情；三段都从正面开始并结束。拍全双耳、后脑、头顶和下巴，避免头发挡住眉眼。</p></div></div>
   <div class="recon-upload-grid">${Object.entries(labels).map(([slot,[number,title,hint]])=>`<label class="recon-upload" data-slot="${slot}"><input type="file" accept=".mov,.mp4,.m4v,video/mp4,video/quicktime" aria-label="${title}绕头视频"><div class="recon-upload-top"><span>${number} / ${title}</span><span class="recon-file-mark">＋</span></div><video controls muted playsinline preload="metadata" hidden></video><div class="recon-upload-empty"><span class="recon-orbit-icon">◌</span><b>${title}绕头视频</b><small>${hint}</small></div><div class="recon-file-name">选择 MOV / MP4 <span>↗</span></div></label>`).join('')}</div>
   <div class="recon-start-row"><label>人物名称<input id="recon-name" maxlength="60" value="我的头部" aria-label="人物名称"></label><label>完成后试戴的发型<select id="recon-hairstyle" aria-label="试戴发型"><option>正在检查已安装发型…</option></select></label><button id="recon-start" class="recon-primary" disabled>开始重建 <span>→</span></button></div>
   <div id="recon-capabilities" class="recon-capabilities" role="status">正在检查重建环境…</div><p class="recon-privacy">视频与模型保存在本机。裸头皮为估计补全；头发使用适配后的试戴发型。</p><div id="recon-history" class="recon-history"></div></div>
   <div id="recon-processing" class="recon-processing" hidden><aside class="recon-sidebar"><div class="recon-kicker">CAPTURE → CREATE</div><h2>每个视角，<br>逐渐成为你。</h2><ol class="recon-stage-list">${STAGES.filter(([id])=>id!=='completed').map(([id,title,description],i)=>`<li data-stage="${id}"><span>${String(i+1).padStart(2,'0')}</span><div><b>${title}</b><small>${description}</small></div><i>○</i></li>`).join('')}</ol><p class="recon-privacy">真实视频 → 照片纹理头部<br>→ 自然头皮 → 发型工作台</p></aside>
   <div class="recon-visual"><div class="recon-live-heading"><span id="recon-phase">准备开始</span><span id="recon-elapsed">00:00</span></div><div class="recon-canvas" id="recon-canvas"><div class="recon-view-label" id="recon-view-label">实际视频画面 · 多视角整理示意</div><div class="recon-current-frame"><img id="recon-current" alt="本次视频实际抽取的画面" hidden><span id="recon-current-time"></span><i></i></div><div class="recon-model-tools"><button id="recon-clay">白模</button><button id="recon-reset">正面</button><button id="recon-pause">暂停动画</button></div></div>
   <div class="recon-evidence-heading"><span>OBSERVED FRAMES / 实际抽帧</span><b id="recon-frame-count">0 张</b></div><div class="recon-filmstrip" id="recon-filmstrip"></div><div class="recon-stage-status"><div><strong id="recon-message">正在上传视频</strong><span id="recon-percent"></span></div><progress id="recon-progress" max="1"></progress><p id="recon-counts">等待实际处理结果</p></div><div class="recon-bottom"><span id="recon-engine-note">动画展示当前阶段，进度由实际计算提供。</span><button id="recon-cancel">取消本次重建</button><button id="recon-new" hidden>重新选择视频</button><button id="recon-use" class="recon-primary" hidden>进入我的工作台 →</button></div></div></div><div id="recon-review" class="head-review" hidden></div><div id="recon-error" class="recon-error" role="alert" hidden></div>`;
  document.body.append(this.host);this.$=id=>this.host.querySelector('#'+id);
  this.review=new HeadReview(this.$('recon-review'),{onAccepted:async job=>{await this.onReady(job);this.hide();},onBack:()=>this.welcome(),onError:error=>this.error(error)});
  const detail=document.createElement('aside');detail.className='recon-detail';detail.innerHTML='<div class="recon-kicker">LIVE RECONSTRUCTION</div><h2 id="recon-detail-title">准备视频</h2><p id="recon-detail-description">等待本次视频的实际处理结果。</p><p id="recon-detail-counts" aria-live="polite">等待实际数量</p><div class="recon-detail-note">进度与数量来自本次实际计算。模型完成后，你可以先检查、调整并确认，再进入发型工作台。</div>';this.$('recon-processing').append(detail);
  const retry=document.createElement('button');retry.id='recon-retry';retry.textContent='使用原视频重试';retry.hidden=true;this.host.querySelector('.recon-bottom').append(retry);
  retry.onclick=async()=>{retry.disabled=true;try{const next=await post(api+'/jobs/'+this.job.id+'/retry');await this.follow(next.id);await post(api+'/jobs/'+next.id+'/start');await this.follow(next.id);}catch(error){this.error(error);}finally{retry.disabled=false;}};
  for(const input of this.host.querySelectorAll('input[type=file]'))input.addEventListener('change',()=>this.select(input));
  this.$('recon-start').onclick=()=>this.start().catch(error=>this.error(error));
  this.$('recon-sample').onclick=()=>this.sample().catch(error=>this.error(error));
  this.$('recon-cancel').onclick=()=>this.cancel().catch(error=>this.error(error));
  this.$('recon-new').onclick=()=>this.welcome();
  this.$('recon-use').onclick=()=>this.openReview().catch(error=>this.error(error));
  this.$('recon-pause').onclick=()=>{if(!this.view)return;this.view.paused=!this.view.paused;this.host.classList.toggle('recon-paused',this.view.paused);this.$('recon-pause').textContent=this.view.paused?'播放动画':'暂停动画';};
  this.$('recon-clay').onclick=()=>{this.clay=!this.clay;this.view?.setClay(this.clay);this.$('recon-clay').textContent=this.clay?'照片纹理':'白模';};
  this.$('recon-reset').onclick=()=>this.view?.reset();
  this.host.addEventListener('keydown',event=>{if(event.key==='Tab'){const items=[...this.host.querySelectorAll('button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),summary,a[href]')].filter(e=>e.getClientRects().length);if(!items.length)return;const first=items[0],last=items.at(-1);if(event.shiftKey&&document.activeElement===first){last.focus();event.preventDefault();}else if(!event.shiftKey&&document.activeElement===last){first.focus();event.preventDefault();}}});
  this.ready=this.initialize().catch(error=>this.error(error));this.show();
  window.addEventListener('pagehide',()=>{this.stopPoll();this.view?.dispose();this.review.dispose();Object.values(this.urls).forEach(URL.revokeObjectURL);},{once:true});
 }
 show(){if(!this.canOpen())return;this.host.hidden=false;document.body.classList.add('recon-open');document.querySelector('main.lab-layout')?.setAttribute('inert','');this.closed=false;if(this.view)this.view.active=!this.$('recon-processing').hidden;if(this.review.view)this.review.view.active=!this.$('recon-review').hidden;this.$('recon-sample').focus();}
 hide(){this.host.hidden=true;document.body.classList.remove('recon-open');document.querySelector('main.lab-layout')?.removeAttribute('inert');this.closed=true;if(this.view)this.view.active=false;if(this.review.view)this.review.view.active=false;document.getElementById('rebuild-head')?.focus();}
 async initialize(){
  this.capabilities=await json(api+'/capabilities');const caps=this.capabilities;
  this.$('recon-capabilities').textContent=caps.available?'本机重建已就绪 · MOV / MP4 · 每段最多 1 GiB、180 秒':caps.missing.join('；');
  this.$('recon-capabilities').classList.toggle('recon-unavailable',!caps.available);
  this.$('recon-hairstyle').replaceChildren(...caps.hairstyles.map(item=>new Option(item.id==='me_long_wavy_sample'?'长卷发 · 试戴样例':item.name,item.id)));
  this.enableStart();const history=await this.history();
  const remembered=storage.get('hair-ops.reconstruction.active.v1');const active=history.find(j=>j.id===remembered&&(!TERMINAL.has(j.status)||j.status==='completed'))||history.find(j=>['running','queued','cancelling'].includes(j.status));
  if(active)await this.follow(active.id);
 }
 async history(){const {jobs}=await json(api+'/jobs');this.$('recon-history').replaceChildren();if(jobs.length){const title=document.createElement('h3');title.textContent='本机人物与重建记录';this.$('recon-history').append(title);}for(const item of jobs.slice(0,8)){const button=document.createElement('button'),name=document.createElement('b'),state=document.createElement('span');name.textContent=item.name;state.textContent=statuses[item.status]||item.status;button.append(name,state);button.onclick=()=>this.follow(item.id).catch(error=>this.error(error));this.$('recon-history').append(button);}return jobs;}
 select(input){const slot=input.closest('[data-slot]').dataset.slot,file=input.files?.[0];if(!file)return;
  if(!/\.(mov|mp4|m4v)$/i.test(file.name)){this.error(new Error('请选择 MOV / MP4 视频'));input.value='';return;}
  if(file.size>(this.capabilities?.maximum_video_bytes||1024**3)){this.error(new Error('每段视频最多 1 GiB'));input.value='';return;}
  this.files[slot]=file;if(this.urls[slot])URL.revokeObjectURL(this.urls[slot]);this.urls[slot]=URL.createObjectURL(file);
  const card=input.closest('[data-slot]'),video=card.querySelector('video');video.src=this.urls[slot];video.hidden=false;card.querySelector('.recon-upload-empty').hidden=true;card.querySelector('.recon-file-name').textContent=file.name+' · '+(file.size/1024**2).toFixed(1)+' MB';card.classList.add('has-video');this.$('recon-error').hidden=true;this.enableStart();
 }
 enableStart(){this.$('recon-start').disabled=!this.capabilities?.available||Object.keys(this.files).length!==3;}
 processing(){this.review.close();this.$('recon-welcome').hidden=true;this.$('recon-processing').hidden=false;this.$('recon-error').hidden=true;if(!this.view)this.view=new ReconstructionView(this.$('recon-canvas'));this.view.active=true;this.$('recon-cancel').hidden=false;this.$('recon-use').hidden=true;this.$('recon-new').hidden=true;this.$('recon-retry').hidden=true;}
 resetPreview(){this.lastSequence=0;this.events=[];this.frameKeys.clear();this.loadedModel=null;this.$('recon-filmstrip').replaceChildren();this.$('recon-frame-count').textContent='0 张';if(this.view){this.view.dispose();this.view.renderer.domElement.remove();this.view=null;}this.$('recon-current').hidden=true;this.$('recon-current-time').textContent='';this.$('recon-view-label').textContent='实际视频画面 · 多视角整理示意';}
 async welcome(){if(this.job&&!TERMINAL.has(this.job.status)){this.error(new Error('请先取消本次重建，再选择新视频'));return;}this.stopPoll();this.review.close();this.job=null;this.jobId=null;this.resetPreview();this.$('recon-processing').hidden=true;this.$('recon-welcome').hidden=false;this.$('recon-error').hidden=true;this.enableStart();await this.history();}
 async start(){
  this.$('recon-start').disabled=true;await this.ready;
  if(Object.keys(this.files).length!==3)throw new Error('请选择三段视频');
  this.resetPreview();this.processing();this.job=await post(api+'/jobs',{name:this.$('recon-name').value.trim()||'我的头部',hairstyle:this.$('recon-hairstyle').value});this.jobId=this.job.id;storage.set('hair-ops.reconstruction.active.v1',this.job.id);
  try{for(const slot of ['level','high','low'])await this.upload(slot);this.job=await post(api+'/jobs/'+this.job.id+'/start');await this.follow(this.job.id);}catch(error){this.$('recon-new').hidden=false;this.$('recon-cancel').hidden=false;throw error;}
 }
 upload(slot){return new Promise((resolve,reject)=>{const request=new XMLHttpRequest();this.uploadRequest=request;request.open('PUT',api+'/jobs/'+this.job.id+'/videos/'+slot);request.setRequestHeader('Content-Type','application/octet-stream');request.setRequestHeader('X-Video-Filename',encodeURIComponent(this.files[slot].name));request.upload.onprogress=event=>{this.$('recon-message').textContent='正在上传'+labels[slot][1]+'视频';this.$('recon-progress').value=event.loaded/event.total;this.$('recon-percent').textContent=Math.round(event.loaded/event.total*100)+'%';};request.onload=()=>{this.uploadRequest=null;try{const result=JSON.parse(request.responseText);if(request.status>=400)reject(new Error(result.error));else resolve(result);}catch(error){reject(error);}};request.onerror=()=>reject(new Error('上传连接中断，请重试'));request.onabort=()=>reject(new Error('上传已取消'));request.send(this.files[slot]);});}
 stopPoll(){clearTimeout(this.timer);this.pollGeneration=(this.pollGeneration||0)+1;}
 async follow(id){
  this.show();if(this.jobId!==id)this.resetPreview();
  this.processing();this.stopPoll();this.jobId=id;storage.set('hair-ops.reconstruction.active.v1',id);const generation=this.pollGeneration;
  const tick=async()=>{try{const job=await json(api+'/jobs/'+id+'?after='+this.lastSequence);if(generation!==this.pollGeneration)return;this.job=job;await this.render(job);if(!TERMINAL.has(job.status))this.timer=setTimeout(tick,1000);}catch(error){this.error(error);if(generation===this.pollGeneration)this.timer=setTimeout(tick,3500);}};
  await tick();
 }
 async render(job){
  this.events=mergeEvents(this.events,job.events);this.lastSequence=job.sequence;const stage=stageState(job);
  this.$('recon-detail-title').textContent=stage.label;this.$('recon-detail-description').textContent=stage.description;this.$('recon-phase').textContent=stage.label+' / '+(statuses[job.status]||'处理中');this.$('recon-message').textContent=job.message;
  this.$('recon-percent').textContent=stage.percent===null?'':stage.percent+'%';if(stage.percent===null)this.$('recon-progress').removeAttribute('value');else this.$('recon-progress').value=stage.percent/100;
  const seconds=Math.max(0,Math.round((job.finished_at||Date.now()/1000)-(job.started_at||job.created_at)));this.$('recon-elapsed').textContent=String(Math.floor(seconds/60)).padStart(2,'0')+':'+String(seconds%60).padStart(2,'0');
  for(const li of this.host.querySelectorAll('[data-stage]')){const index=STAGES.findIndex(([id])=>id===li.dataset.stage);li.classList.toggle('active',index===stage.index);li.classList.toggle('done',index<stage.index);li.querySelector('i').textContent=index<stage.index?'✓':index===stage.index?'●':'○';}
  const counts=job.counts||{};this.$('recon-counts').textContent=Object.entries({extracted:'候选画面',selected:'入选画面',masked:'有效掩膜',rejected:'已剔除',registered:'已注册视角'}).filter(([key])=>counts[key]!==undefined).map(([key,label])=>label+' '+counts[key]).join(' · ')||'正在处理本次上传的实际视频';this.$('recon-detail-counts').textContent=this.$('recon-counts').textContent;
  for(const event of job.events){if(event.artifact&&event.kind==='frame'&&!this.frameKeys.has(event.artifact))this.addFrame(job.id,event);}
  const artifacts=Object.entries(job.artifacts),head=artifacts.find(([,a])=>a.kind==='head')||artifacts.find(([,a])=>a.kind==='scan');
  if(head&&this.loadedModel!==job.id+'/'+head[0]){this.loadedModel=job.id+'/'+head[0];try{await this.view.load('/reconstruction/'+job.id+'/'+head[0],{clay:head[1].kind==='scan'});if(this.jobId!==job.id)return;this.$('recon-view-label').textContent=head[1].kind==='head'?'本次重建的完整无发头部 · 照片纹理':'本次摄影测量的真实扫描网格 · 白模';this.$('recon-current').hidden=true;this.$('recon-current-time').textContent='';}catch(error){if(this.jobId!==job.id)return;this.loadedModel=null;this.error(error);}}
  if(this.jobId!==job.id)return;
  const mask=job.events.filter(e=>e.kind==='mask'&&e.artifact).at(-1);if(mask&&!head){this.$('recon-current').src='/reconstruction/'+job.id+'/'+mask.artifact;this.$('recon-current').hidden=false;this.$('recon-current-time').textContent=['平视','略高','略低'][mask.video_index]+' / '+mask.time_seconds.toFixed(1)+'s';this.$('recon-view-label').textContent='实际头部掩膜 · 多视角整理示意';}
  this.$('recon-cancel').hidden=TERMINAL.has(job.status);this.$('recon-new').hidden=!TERMINAL.has(job.status);this.$('recon-use').hidden=job.status!=='completed';this.$('recon-use').textContent='检查与调整头部 →';
  this.$('recon-retry').hidden=!['failed','interrupted','cancelled','ready'].includes(job.status)||Object.keys(job.videos).length!==3;
  if(job.status==='failed'||job.status==='interrupted')this.error(new Error(job.error||job.message));
  if(job.status==='completed')await this.openReview();
 }
 addFrame(jobId,event){this.frameKeys.add(event.artifact);const url='/reconstruction/'+jobId+'/'+event.artifact;
  // Keep rendering bounded while preserving counts of all actual extracted frames.
  if(this.frameKeys.size%Math.max(1,Math.floor(this.frameKeys.size/80))===0){const image=document.createElement('img');image.src=url;image.alt=`第 ${event.video_index+1} 段 · ${event.time_seconds.toFixed(1)} 秒`;image.loading='lazy';image.title=image.alt;this.$('recon-filmstrip').append(image);while(this.$('recon-filmstrip').children.length>80)this.$('recon-filmstrip').firstChild.remove();}
  this.$('recon-frame-count').textContent=this.frameKeys.size+' 张';this.$('recon-current-time').textContent=['平视','略高','略低'][event.video_index]+' / '+event.time_seconds.toFixed(1)+'s';if(!this.loadedModel){this.$('recon-current').src=url;this.$('recon-current').hidden=false;}if(this.frameKeys.size%10===1)this.view?.addFrame(url);
  if(!this.view?.paused)this.$('recon-filmstrip').scrollLeft=this.$('recon-filmstrip').scrollWidth;
 }
 async openReview(){
  if(this.job?.status!=='completed')throw new Error('模型尚未完成');
  this.$('recon-welcome').hidden=true;this.$('recon-processing').hidden=true;if(this.view)this.view.active=false;
  await this.review.open(this.job,{pose:this.loadedModel?this.view?.getPose():null});
 }
 async sample(){if(this.job&&!TERMINAL.has(this.job.status))throw new Error('请先取消当前重建，或等待它完成');if(!this.canOpen())throw new Error('请等待当前剪烫染任务结束');await this.onSample();this.hide();}
 async cancel(){this.uploadRequest?.abort();if(!this.job)return;await post(api+'/jobs/'+this.job.id+'/cancel');await this.follow(this.job.id);}
 error(error){this.$('recon-error').textContent=error.message||String(error);this.$('recon-error').hidden=false;}
}
