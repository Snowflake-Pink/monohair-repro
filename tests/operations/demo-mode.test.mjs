import {planFingerprint} from '../../hair_ops/web/demo-core.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import {DemoMode} from '../../hair_ops/web/demo-mode.js';
import {DIYWorkbench} from '../../hair_ops/web/diy-workbench.js';
import {PlanHistory,createOperation} from '../../hair_ops/web/diy-core.mjs';
const makePlan=()=>({schema_version:'1.0',asset_id:'big_wavy1',units:'mm',coordinate_system:'blender_z_up_centered_v1',operations:[createOperation('cut_plane'),createOperation('perm')]});
function workbench(){
 const d=Object.create(DIYWorkbench.prototype),p=makePlan();
 d.activeAsset=p.asset_id;d.assets=[p.asset_id];d.sessions=new Map([[p.asset_id,{history:new PlanHistory(p),selected:p.operations[0].id}]]);
 d.$=id=>id==='asset'?{value:d.activeAsset}:null;d.render=()=>{};d.persist=()=>{};d.clearError=()=>{};d.requestEditView=async()=>{};
 return d;
}
test('headless workbench confirmations survive navigation and invalidate downstream changes',async()=>{
 const d=workbench();assert.deepEqual(d.draftSnapshot().confirmed,[]);
 const nav=d.confirmStep();assert.equal(nav.nextId,d.plan.operations[1].id);
 await d.goToStep(1);d.confirmStep();assert.equal(d.draftSnapshot().confirmed.length,2);
 const op=d.plan.operations[1];op.rod_diameter_mm+=1;d.editOperation(op,{redraw:true});
 assert.deepEqual(d.draftSnapshot().confirmed,[d.plan.operations[0].id]);
 await assert.rejects(d.goToStep(-1),/超出/);await assert.rejects(d.goToStep(2),/超出/);
 d.resetConfirmations();assert.deepEqual(d.draftSnapshot().confirmed,[]);
 d.setDisplayed({plan:d.plan});assert.equal(d.displayedMatchesDraft,true);
 const next=d.plan;next.operations[0].height_below_nose_mm+=5;d.commit(next);assert.equal(d.displayedMatchesDraft,false);
});
function mode(host){const m=Object.create(DemoMode.prototype);m.host=host;m.render=()=>{};m.launcher={open:false};m.generation=0;return m;}
test('preview reuses displayed or normalized matching history and falls back for changed parameters',async()=>{
 const plan=makePlan(),calls=[];
 const h={diy:{plan,displayedMatchesDraft:true},loaded:()=>({}),validateRemote:async p=>p,catalog:()=>({history:[{id:'r',asset_id:plan.asset_id,operations:plan.operations}]}),request:async()=>structuredClone(plan),loadResult:async id=>calls.push(id),runPreview:async()=>calls.push('preview')};
 const m=mode(h);await m.ensurePreview();assert.deepEqual(calls,[]);
 h.diy.displayedMatchesDraft=false;await m.ensurePreview();assert.deepEqual(calls,['r']);
 h.request=async()=>({...plan,operations:[]});await m.ensurePreview();assert.deepEqual(calls,['r','preview']);
 h.runPreview=async()=>{throw new Error('failed');};await assert.rejects(m.ensurePreview(),/failed/);
});
test('async guard releases after failure and suppresses continuation after exit generation changes',async()=>{
 const errors=[],m=mode({isBusy:()=>false,fail:e=>errors.push(e.message)});
 assert.equal(await m.task(async()=>{throw new Error('preview failed');}),false);assert.equal(m.pending,false);assert.equal(m.error,'preview failed');
 assert.equal(await m.task(async check=>{m.generation++;check();}),false);assert.equal(m.pending,false);assert.deepEqual(errors,['preview failed']);
});
test('manual final step delegates preview selection and keeps position on failure',async()=>{
 const d=workbench();await d.goToStep(1);const m=mode({diy:d,isBusy:()=>false,fail:()=>{}});
 m.style='manual';m.position=1;const calls=[];
 m.ensurePreview=async()=>assert.fail('next must not request preview itself');
 m.enterStyle=async(...args)=>calls.push(args.slice(0,2));
 await m.next();assert.deepEqual(calls,[['auto',0]]);
 m.enterStyle=async()=>{throw new Error('preview failed');};await m.next();assert.equal(m.position,1);assert.equal(m.style,'manual');assert.equal(m.pending,false);
});
test('unchanged adopted sample finishes directly into track without preview or mode change',async()=>{
 const d=workbench();await d.goToStep(1);const calls=[];
 const m=mode({diy:d,isBusy:()=>false,fail:e=>{throw e;},armTool:()=>{},player:()=>({pause:()=>{}}),setMode:()=>assert.fail('track must preserve mode'),runPreview:()=>assert.fail('unnecessary preview')});
 m.sample={canAuto:true};m.adopted=planFingerprint(d.plan);m.style='manual';m.position=1;
 m.track={open:async()=>calls.push('open'),m:{steps:[{title:'A'},{title:'B'}]},beats:[{start:0,step:{index:0}},{start:1,step:{index:1}}],player:{show:()=>{},seek:t=>calls.push(t),play:()=>calls.push('play')}};
 assert.equal(await m.next(),true);assert.deepEqual(calls,['open',.02,'play']);assert.equal(m.usingTrack,true);assert.equal(m.style,'auto');
});
test('manual view aligns only a single named region; sample titles retain operation tooltips',()=>{
 const d=workbench(),calls=[],m=mode({diy:d,view:r=>calls.push(r)});
 for(const regions of [['back'],['all'],['front','left']]){const p=d.plan;p.operations[0].selection={regions};d.session.history.reset(p);m.alignManualStep();}
 const snapshot=d.draftSnapshot.bind(d);d.draftSnapshot=()=>({operation:{selection:{regions:[]}}});m.alignManualStep();d.draftSnapshot=snapshot;
 assert.deepEqual(calls,['back']);m.sample={};m.adopted='fingerprint';m.sampleSteps=[{title:'两侧外轮廓'},{title:'发尾'}];
 assert.equal(m.steps[0].label,'两侧外轮廓');assert.ok(m.steps[0].title);m.sampleSteps.pop();assert.notEqual(m.steps[0].label,'两侧外轮廓');
});

// A small DOM double checks the actual renderer's structure, not a parallel layout description.
test('render keeps identical first-row slots across manual, process and sample playback',()=>{
 class Node {
  constructor(){this.children=[];this.dataset={};this.attrs={};this.classList={add(){},toggle(){}};this.style={setProperty(){}};}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  setAttribute(k,v){this.attrs[k]=v;}
  contains(){return false;}
  getBoundingClientRect(){return {bottom:220};}
  querySelector(selector){return this.children.find(n=>selector.startsWith('#')?n.id===selector.slice(1):selector.startsWith('.')?n.className===selector.slice(1):false)||this.children.map(n=>n.querySelector?.(selector)).find(Boolean)||null;}
 }
 const original=globalThis.document;globalThis.document={createElement:()=>new Node(),body:new Node()};
 try {
  const d=workbench(),m=mode({diy:d,isBusy:()=>false,toolState:()=>({available:true,name:'剪刀'}),player:()=>({playing:false})});
  m._active=true;m.position=0;m.bar=new Node();m.capability=()=>({canManual:true,canAuto:true});m.render=DemoMode.prototype.render;
  m.density=50;m.densityInput=new Node();m.densityValue=new Node();m.densityCount=new Node();
  m.densityControl=new Node();m.densityControl.className='demo-density';
  m.track={m:{target:true},beats:[{title:'总览',start:0}],player:{playing:true,densityStats:()=>null}};
  const layouts=[];
  // second row: nothing when cutting by hand; the workbench-animation / hand-playback switch for a plan in auto;
  // the sample's own playback buttons (剪前/过程/剪后/目标/跟随镜头), plus the switch when the track is the plan's own.
  for(const [style,usingTrack,trackKind,extras] of [['manual',false,null,0],['auto',false,null,2],['auto',true,'sample',5],['auto',true,'plan',7]]){
   m.style=style;m.usingTrack=usingTrack;m.trackKind=trackKind;m.render();
   const row=m.bar.querySelector('.demo-bar-controls');
   layouts.push(row.children.map(n=>['demo-tool','demo-play'].includes(n.id)?'transport-slot':n.id));
   assert.equal(m.bar.querySelector('.demo-bar-navigation').children[0].id,'demo-steps');
   assert.equal(m.bar.querySelector('.demo-track-controls').children.length,extras);
   assert.equal(m.bar.querySelector('.demo-density'),m.densityControl);
   assert.equal(m.densityValue.value,'50%');
  }
  assert.deepEqual(layouts[0],['demo-title','demo-style-manual','demo-style-auto','demo-prev','demo-next','transport-slot','demo-switch','demo-exit']);
  for(const layout of layouts.slice(1))assert.deepEqual(layout,layouts[0]);
 } finally {globalThis.document=original;}
});
test('exit closes launcher and requests the current draft edit view',async()=>{
 const calls=[],original=globalThis.document;
 globalThis.document={body:{classList:{remove(){}},style:{removeProperty(){}}}};
 try {
  const m=mode({armTool:()=>{},getMode:()=> 'compare',diy:{requestEditView:async()=>calls.push('edit')},fail:e=>calls.push(e.message)});
  m._active=true;m.track={close:()=>calls.push('close track')};m.bar={};m.launcher.open=true;m.closeLauncher=()=>calls.push('close launcher');
  m.exit();await Promise.resolve();assert.equal(m.active,false);assert.deepEqual(calls,['close track','close launcher','edit']);
  m.host.diy.requestEditView=async()=>{throw new Error('busy');};m.exit();await Promise.resolve();assert.equal(calls.at(-1),'busy');
 } finally {globalThis.document=original;}
});

test('auto for a plan prefers the hand playback, falls back to the workbench animation, and starts dye plans there', async () => {
  const d = workbench();
  const calls = [];
  const process = {operations: [{start: 0}, {start: 5}], duration: 9};
  const player = {process, seek: t => calls.push(['seek', t]), play: () => calls.push('play'), pause() {}};
  const m = mode({diy: d, isBusy: () => false, fail: e => { throw e; }, armTool() {}, player: () => player,
                  setMode: x => calls.push(['mode', x]), toast() {}});
  m.track = {
    open: async spec => { calls.push(['open', spec.trackId]); m.track.m = {steps: d.plan.operations.map((op, i) => ({id: op.id, type: op.type, index: i}))}; m.track.beats = [{start: 0}, {start: 1, step: m.track.m.steps[0]}, {start: 4, step: m.track.m.steps[1]}, {start: 8}]; },
    close: () => calls.push('close'),
    player: {show() {}, seek: t => calls.push(['track-seek', t]), play: () => calls.push('track-play')},
  };
  m.ensureHandTrack = async plan => { calls.push(['track-plan', plan.operations.map(op => op.type)]); return 'job1'; };
  m.ensurePreview = async () => calls.push('preview');

  await m.enterStyle('auto', 1, () => {});                    // cut + perm: hand playback at the perm step
  assert.deepEqual(calls.slice(0, 2), [['track-plan', ['cut_plane', 'perm']], ['open', 'job1']]);
  assert.equal(m.showingHands, true);
  assert.equal(m.position, 2);
  assert.deepEqual(calls.at(-2), ['track-seek', 4.02]);

  calls.length = 0;                                           // the track cannot be made: the workbench's animation
  m.closeTrack();
  m.ensureHandTrack = async () => { throw new Error('KeyError'); };
  await m.enterStyle('auto', 1, () => {});
  assert.ok(calls.includes('preview'));
  assert.deepEqual(calls.filter(c => c[0] === 'mode'), [['mode', 'process']]);
  assert.match(m.notice, /KeyError/);
  assert.equal(m.showingHands, false);

  calls.length = 0;                                           // a plan with dye starts in the workbench's animation
  const withDye = d.plan;
  withDye.operations.push(createOperation('dye'));
  d.commit(withDye);
  m.ensureHandTrack = async () => assert.fail('dye plans start in the workbench animation');
  assert.equal(m.autoView, 'process');
  await m.enterStyle('auto', 0, () => {});
  assert.ok(calls.includes('preview'));
  m.autoViewChoice = 'hands';
  assert.equal(m.autoView, 'hands');
});

test('the result of an unedited sample in manual is its playback, not a preview of the cut-only plan', async () => {
  const d = workbench();
  const calls = [];
  const m = mode({diy: d, isBusy: () => false, fail: e => { throw e; }});
  m.style = 'manual';
  m.position = 1;
  m.sample = {canAuto: true};
  m.adopted = planFingerprint(d.plan);
  m.ensurePreview = async () => calls.push('preview');
  m.enterStyle = async (style, index) => { calls.push([style, index]); m.position = 9; };
  assert.equal(m.sampleUnchanged, true);
  await m.navigate('result', () => {});
  assert.deepEqual(calls, [['auto', 'result']]);
  assert.equal(m.position, 9);                                // left as the playback put it

  calls.length = 0;                                           // once edited, the result is the edited plan's own
  const edited = d.plan;
  edited.operations[0].height_below_nose_mm += 10;
  d.commit(edited);
  assert.equal(m.sampleUnchanged, false);
  m.host.player = () => ({pause() {}});
  m.host.setMode = x => calls.push(['mode', x]);
  m.host.setStage = () => {};
  m.host.stageCount = () => 2;
  await m.navigate('result', () => {});
  assert.deepEqual(calls, ['preview', ['mode', 'compare']]);
  assert.equal(m.position, 'result');
});
