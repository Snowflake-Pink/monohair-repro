import {STAGES,mergeEvents} from './reconstruction-core.mjs';
const clamp=(v,lo,hi)=>Math.min(hi,Math.max(lo,v));
const PHASES={upload:'采集画面',preflight:'准备观测',extract:'抽取视角',mask:'分离主体',reconstruct:'多视角匹配',export:'生成真实网格',scalp:'头皮与面部融合',validate:'检查模型',hair:'适配试戴发型',load:'整理重建结果',completed:'重建完成'};
export function advanceClock(state,now,{paused=false,active=true,hidden=false,reduced=false}={}){
 const delta=Number.isFinite(state.last)?clamp((now-state.last)/1000,0,.1):0;
 return {last:now,time:state.time+(paused||!active||hidden||reduced?0:delta)};
}
export function presentationState(job){
 const stage=PHASES[job.stage]?job.stage:'upload',metrics={};
 for(const key of ['extracted','selected','masked','registered','rejected'])metrics[key]=Number.isFinite(job.counts?.[key])?Math.max(0,job.counts[key]):null;
 return {stage,title:PHASES[stage],progress:Number.isFinite(job.progress)?clamp(job.progress,0,1):null,metrics,
  stopped:['failed','cancelled','interrupted','cancelling'].includes(job.status),replay:!!job.replay};
}
const LENGTHS={upload:1.4,preflight:1.8,extract:10,mask:6,reconstruct:10,export:4,scalp:5,validate:3,hair:4,load:2,completed:1};
/** Compression changes presentation timing only; ordering/evidence remains actual. */
export function buildReplay(job){
 const events=mergeEvents([],job.events||[]),groups=[];let stage='upload';
 for(const event of events){stage=PHASES[event.stage]?event.stage:stage;let group=groups.at(-1);if(group?.stage!==stage){group={stage,events:[]};groups.push(group);}group.events.push(event);}
 let cursor=0;const steps=[],chapters=[];
 for(const group of groups){
  const length=LENGTHS[group.stage]||2,start=cursor,first=group.events[0].at,last=group.events.at(-1).at;
  chapters.push({stage:group.stage,title:PHASES[group.stage],start,duration:length});
  group.events.forEach((event,index)=>{
   const ratio=Number.isFinite(last-first)&&last>first?clamp((event.at-first)/(last-first),0,1):index/Math.max(1,group.events.length-1);
   steps.push({time:start+ratio*length*.94,event});
  });cursor+=length;
 }
 return {steps,chapters,duration:cursor};
}
export function replaySnapshot(job,track,time){
 const events=track.steps.filter(step=>step.time<=clamp(time,0,track.duration)).map(step=>step.event);
 let stage=track.chapters[0]?.stage||'upload',progress=null,message='',counts={};const artifacts={};
 for(const event of events){
  if(PHASES[event.stage]&&event.stage!==stage){stage=event.stage;progress=null;}
  if('progress' in event)progress=Number.isFinite(event.progress)?clamp(event.progress,0,1):null;
  if(event.message)message=event.message;
  if(event.counts)counts={...counts,...event.counts};
  if(event.kind==='frame')counts.extracted=(counts.extracted||0)+1;
  if(event.artifact&&job.artifacts?.[event.artifact])artifacts[event.artifact]={...job.artifacts[event.artifact]};
 }
 return {...job,replay:true,status:stage==='completed'?'completed':'running',stage,progress,message,counts,artifacts,events,sequence:events.at(-1)?.sequence||0,
  finished_at:events.at(-1)?.at??job.created_at};
}
export function sampleObservations(events,maximum=36){
 const groups=[[],[],[]],seen=new Set();
 for(const e of events)if(e.kind==='frame'&&typeof e.artifact==='string'&&!seen.has(e.artifact)&&[0,1,2].includes(e.video_index)){groups[e.video_index].push(e);seen.add(e.artifact);}
 const active=groups.filter(g=>g.length),result=[];let remaining=Math.max(0,Math.floor(maximum));
 active.forEach((group,index)=>{const count=Math.min(group.length,Math.ceil(remaining/(active.length-index)));for(let j=0;j<count;j++)result.push(group[Math.round(j*(group.length-1)/Math.max(1,count-1))]);remaining-=count;});
 return result;
}
export const MOTION_STAGES=STAGES.map(([id])=>id);

/** Ordered latitude bands on one sphere. Normals belong to the sphere, never the camera. */
export function sphericalObservation(video,index){
 const latitude=[0,.72,-.72][video]??0,angle=(index+(video===0?0:.5))/12*Math.PI*2;
 const normal=[Math.sin(angle)*Math.cos(latitude),Math.sin(latitude),Math.cos(angle)*Math.cos(latitude)];
 const center=[0,.135,0],radius=.245;
 return {center,radius,normal,latitude,angle,position:normal.map((value,i)=>center[i]+radius*value)};
}
