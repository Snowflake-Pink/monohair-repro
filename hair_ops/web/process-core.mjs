// Display choreography driven by the before/after files. No force/chemistry solver.
import {stageColors} from './hair-color.mjs';
export const clamp = (x,a=0,b=1)=>Math.max(a,Math.min(b,x));
export const smooth = x=>{x=clamp(x);return x*x*(3-2*x);};
export const mix = (a,b,t)=>a+(b-a)*t;
const add=(a,b)=>a.map((v,i)=>v+b[i]), sub=(a,b)=>a.map((v,i)=>v-b[i]);
const mul=(a,k)=>a.map(v=>v*k), dot=(a,b)=>a.reduce((s,v,i)=>s+v*b[i],0);
const cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
const norm=a=>Math.hypot(...a);
export const unit=(a,fallback=[0,0,1])=>norm(a)>1e-10?mul(a,1/norm(a)):fallback.slice();
const point=(p,i)=>Array.from(p.subarray(i*3,i*3+3));
export function arc(points) {
  const s=new Float64Array(points.length/3);
  for(let j=1;j<s.length;j++)s[j]=s[j-1]+Math.hypot(points[j*3]-points[j*3-3],points[j*3+1]-points[j*3-2],points[j*3+2]-points[j*3-1]);
  return s;
}
export function at(points,s,d) {
  if(!s.length)return [0,0,0];if(s.length===1)return point(points,0);
  d=clamp(d,0,s.at(-1));let lo=0,hi=s.length-1;
  while(hi-lo>1){const m=(lo+hi)>>1;if(s[m]<=d)lo=m;else hi=m;}
  const w=(d-s[lo])/Math.max(1e-12,s[hi]-s[lo]);
  return [0,1,2].map(k=>mix(points[lo*3+k],points[hi*3+k],w));
}
export function resample(points,count=96,start=0,end=null) {
  const s=arc(points),length=s.at(-1)||0;end=end??length;
  const result=new Float32Array(count*3);
  for(let j=0;j<count;j++)result.set(at(points,s,mix(start,end,j/Math.max(1,count-1))),j*3);
  return result;
}
function normalTo(t,preference) {
  let n=sub(preference,mul(t,dot(t,preference)));
  if(norm(n)<1e-8){const axis=Math.abs(t[0])<.8?[1,0,0]:[0,1,0];n=sub(axis,mul(t,dot(axis,t)));}
  return unit(n);
}
export function rodGeometry(before,operation,preference) {
  const s=arc(before),length=s.at(-1)||0,zone=operation.zone||{from_tip_mm:60};
  let lo,hi;
  if('from_tip_mm' in zone){lo=Math.max(0,length-zone.from_tip_mm/1000);hi=length;}
  else if('start_fraction' in zone){lo=length*zone.start_fraction;hi=length*zone.end_fraction;}
  else {lo=zone.start_mm/1000;hi=Math.min(length,zone.end_mm/1000);}
  lo=Math.max(lo,(operation.root_protect_mm??20)/1000);hi=Math.max(lo,hi);
  const anchor=at(before,s,lo),t=unit(sub(at(before,s,Math.min(length,lo+.002)),anchor),[0,0,-1]);
  const n=normalTo(t,mul(preference,operation.direction==='outward'?1:-1)),b=cross(t,n);
  const radius=operation.rod_diameter_mm/2000,pitch=operation.wrap==='spiral'?(operation.pitch_mm||0)/1000:0;
  const h=pitch/(2*Math.PI),den=radius*radius+h*h,k=radius/den,tau=(operation.handedness??1)*h/den;
  const omega=Math.hypot(k,tau),axis=unit(add(mul(b,k),mul(t,tau)));
  const axial=dot(t,axis),perp=sub(t,mul(axis,axial)),turn=cross(axis,t);
  const coil=d=>add(anchor,add(add(mul(perp,Math.sin(omega*d)/omega),mul(turn,(1-Math.cos(omega*d))/omega)),mul(axis,axial*d)));
  const end=coil(hi-lo),beforeEnd=at(before,s,hi),wrapped=new Float32Array(before.length);
  for(let j=0;j<s.length;j++) {
    const p=s[j]<=lo?point(before,j):s[j]<=hi?coil(s[j]-lo):add(point(before,j),sub(end,beforeEnd));
    wrapped.set(p,j*3);
  }
  return {wrapped,anchor,center:add(anchor,mul(n,radius)),axis,normal:n,tangent:t,radius,lo,hi,turns:(hi-lo)*omega/(2*Math.PI)};
}
function liftedDirection(normal,operation,root) {
  if(operation.guide?.type==='stationary')return unit(sub(operation.guide.point_mm.map(x=>x/1000),root));
  const n=unit(normal),fall=normalTo(n,[0,0,-1]),across=cross(n,fall);
  const e=(operation.elevation_deg??90)*Math.PI/180,p=(operation.overdirection_deg??0)*Math.PI/180;
  return unit(add(mul(add(mul(fall,Math.cos(p)),mul(across,Math.sin(p))),Math.cos(e)),mul(n,Math.sin(e))));
}
function groupTracks(tracks,maximum) {
  const changed=tracks.filter(t=>t.changed);
  changed.sort((a,b)=>a.angle-b.angle||a.id-b.id);
  const groups=Array.from({length:Math.min(maximum,changed.length)},()=>[]);
  changed.forEach((track,i)=>{track.group=Math.min(groups.length-1,Math.floor(i*groups.length/changed.length));groups[track.group].push(track);});
  // Prefer an outer visible strand, rather than a network-inferred interior
  // strand that would put the representative tool inside the head mesh.
  for(const group of groups)group.representative=group.slice().sort((a,b)=>a.radius-b.radius)[Math.floor((group.length-1)*.85)];
  return groups;
}
export function buildProcess(descriptor,arrays,plan,manifest={},toolSamples=null) {
  if(descriptor.stages.length!==plan.operations.length+1)throw new Error('过程预览的操作步骤与方案不一致');
  const ids=arrays.strand_ids,count=ids.length;
  const pointLimit=descriptor.preview_points_per_strand??180;
  const baseSamples=toolSamples?Array.from(toolSamples):Array.from(ids.keys());
  const byId=toolSamples?new Map():null;
  if(byId)ids.forEach((id,i)=>byId.set(id,i));
  const first=descriptor.stages[0],initial=arrays[first.current],firstOff=arrays[first.offsets];
  const center=[0,1,2].map(k=>baseSamples.reduce((sum,i)=>sum+initial[firstOff[i]*3+k],0)/Math.max(baseSamples.length,1));
  let cursor=0;
  const operations=plan.operations.map((operation,index)=>{
    const from=descriptor.stages[index],to=descriptor.stages[index+1],fo=arrays[from.offsets],toff=arrays[to.offsets];
    const fromColors=stageColors(from,arrays,count),toColors=stageColors(to,arrays,count);
    const tracks=[];let vertexOffset=0;
    const samples=byId&&to.motion_ids
      ? new Set([...baseSamples,...to.motion_ids.filter(id=>byId.has(id)).map(id=>byId.get(id))])
      : baseSamples;
    for(const i of samples) {
      const beforeRaw=arrays[from.rest].subarray(fo[i]*3,fo[i+1]*3),afterRaw=arrays[to.rest].subarray(toff[i]*3,toff[i+1]*3);
      const beforeS=arc(beforeRaw),afterS=arc(afterRaw),length=beforeS.at(-1)||0,kept=afterS.at(-1)||0;
      const n=Math.max(2,Math.min(180,pointLimit,Math.ceil(length/.0025)+1));
      const before=resample(beforeRaw,n),after=resample(afterRaw,n);
      let displacement=0;for(let j=0;j<before.length;j++)displacement=Math.max(displacement,Math.abs(before[j]-after[j]));
      const beforeColor=Array.from(fromColors.subarray(i*3,i*3+3)),afterColor=Array.from(toColors.subarray(i*3,i*3+3));
      const isPerm=operation.type==='perm',isDye=operation.type==='dye',changed=isDye?afterColor.some((x,k)=>Math.abs(x-beforeColor[k])>1e-7):isPerm?displacement>5e-6:length-kept>1e-6;
      const root=point(initial,firstOff[i]),normal=arrays.root_normals?Array.from(arrays.root_normals.subarray(i*3,i*3+3)):unit([root[0]-center[0],root[1]-center[1],.03]);
      const track={id:Number(ids[i]),sampleIndex:i,before,after,beforeColor,afterColor,n,offset:vertexOffset,length,kept,changed,root,normal,group:-1};
      vertexOffset+=n;
      if(changed) {
        track.cutPoint=isDye?point(before,Math.floor(n/2)):point(after,n-1);
        if(isPerm)track.rod=rodGeometry(before,operation,normal);
        else if(!isDye) {
          track.tail=resample(beforeRaw,40,kept,length);
          if(operation.type==='cut_lifted') {
            const direction=liftedDirection(normal,operation,root);
            track.liftBefore=new Float32Array(before.length);track.liftAfter=new Float32Array(after.length);
            for(let j=0;j<n;j++)for(let k=0;k<3;k++) {
              track.liftBefore[j*3+k]=root[k]+direction[k]*length*j/(n-1);
              track.liftAfter[j*3+k]=root[k]+direction[k]*kept*j/(n-1);
            }
            track.cutPoint=point(track.liftAfter,n-1);
            for(let j=0;j<40;j++)for(let k=0;k<3;k++)track.tail[j*3+k]=track.cutPoint[k]+direction[k]*(length-kept)*j/39;
          }
        }
        const focus=isPerm?track.rod.anchor:track.cutPoint;
        track.angle=(Math.atan2(focus[1]-center[1],focus[0]-center[0])+Math.PI/2+Math.PI*2)%(Math.PI*2);
        track.radius=Math.hypot(focus[0]-center[0],focus[1]-center[1]);
      }
      tracks.push(track);
    }
    const isPerm=operation.type==='perm',isDye=operation.type==='dye',groups=groupTracks(tracks,isDye?8:isPerm?10:18),interval=isDye?1.1:isPerm?1.65:.38,intro=1.,outro=isPerm||isDye?1.:1.4;
    const duration=groups.length?intro+groups.length*interval+outro:1.8;
    const result={...operation,index,tracks,groups,vertexCount:vertexOffset,isPerm,isDye,interval,intro,outro,start:cursor,duration,
      fullChanged:manifest.operations?.[index]?.changed_strands??null};cursor+=duration;return result;
  });
  return {operations,duration:cursor,center,displayedStrands:count,totalStrands:descriptor.total_strands};
}
export function operationAt(process,seconds) {
  seconds=clamp(seconds,0,process.duration);
  const operation=process.operations.find(op=>seconds<op.start+op.duration)||process.operations.at(-1);
  return {operation,local:seconds-operation.start,complete:seconds>=process.duration};
}
export function phaseAt(operation,local) {
  if(!operation.groups.length)return {label:'没有发束需要修改',detail:'本次操作保持原样',group:-1,u:0};
  const x=(local-operation.intro)/operation.interval;
  if(operation.isDye){
    const group=Math.max(0,Math.min(operation.groups.length-1,Math.floor(x)));
    const u=clamp(x-group,0,1);
    return {label:x<0?'准备染发刷，定位选区':x>=operation.groups.length?'刷染完成，检查发色':u<.1?'染发刷对准发束':u<.85?'沿发束涂抹染色':'抬刷，换下一束',
      detail:`第 ${group+1} / ${operation.groups.length} 束 · ${operation.color.toUpperCase()} · 强度 ${Math.round((operation.strength??1)*100)}%`,group,u};
  }
  if(x<0)return {label:operation.isPerm?'分束，准备卷杠':'定位剪线，梳理发束',detail:operation.isPerm?'按本次方案选择作用区间':'剪点来自本次实际保留长度',group:0,u:0};
  if(x>=operation.groups.length)return {label:operation.isPerm?'拆杠完成，检查卷曲':'修剪完成，查看保留发丝',detail:operation.isPerm?'显示计算得到的静止形状':'剪下的发尾已与保留发丝分离',group:operation.groups.length-1,u:1};
  const group=Math.floor(x),u=x-group;
  if(operation.isPerm) {
    const label=u<.12?'烫发棒接近发束':u<.48?'将发尾缠绕到卷杠':u<.67?'保持定型':u<.90?'拆杠，显露卷曲':'完成这一束';
    return {label,detail:`第 ${group+1} / ${operation.groups.length} 束 · 卷杠 ${operation.rod_diameter_mm} mm · 处理 ${operation.time_s} s（压缩演示）`,group,u};
  }
  return {label:u<.5?(operation.type==='cut_lifted'?'提拉发束，剪刀对准引导位置':'剪刀张开，对准剪点'):'剪刀闭合，发尾剪落',
    detail:`第 ${group+1} / ${operation.groups.length} 束 · 逐束保留本次计算的长度`,group,u};
}
function blendInto(destination,offset,a,b,t) {for(let i=0;i<a.length;i++)destination[offset+i]=mix(a[i],b[i],t);}
export function sampleOperation(operation,local,positions,tails,colors,tailColors,showTail) {
  const phase=phaseAt(operation,local),active=operation.groups[phase.group]?.representative;
  let tailCount=0;
  for(const track of operation.tracks) {
    const offset=track.offset*3,u=(local-operation.intro)/operation.interval-track.group;
    if(colors)for(let j=0;j<track.n;j++){
      const amount=operation.isDye?(u<=0?0:u>=1?1:smooth((clamp((u-.08)/.75)*1.18-j/(track.n-1))/.18)):1;
      for(let k=0;k<3;k++)colors[offset+j*3+k]=mix(track.beforeColor[k],track.afterColor[k],amount);
    }
    if(operation.isDye){positions.set(track.before,offset);continue;}
    if(!track.changed || u<=0) {positions.set(track.before,offset);continue;}
    if(u>=1)positions.set(track.after,offset);
    else if(operation.isPerm) {
      if(u<.48)blendInto(positions,offset,track.before,track.rod.wrapped,smooth((u-.12)/.36));
      else if(u<.67)positions.set(track.rod.wrapped,offset);
      else blendInto(positions,offset,track.rod.wrapped,track.after,smooth((u-.67)/.23));
    } else if(track.liftBefore) {
      if(u<.5)blendInto(positions,offset,track.before,track.liftBefore,smooth(u/.35));
      else blendInto(positions,offset,track.liftAfter,track.after,smooth((u-.65)/.30));
    } else positions.set(u<.5?track.before:track.after,offset);
    if(!operation.isPerm && u>=.5 && tails && (!showTail || showTail(track))) {
      const age=(local-operation.intro-(track.group+.5)*operation.interval)*.7;
      if(age>.75)continue;
      const pivot=track.cutPoint,spin=age*1.4,cs=Math.cos(spin),sn=Math.sin(spin);
      const source=track.tail;
      for(let j=0;j<source.length/3-1;j++)for(const v of [j,j+1]) {
        if(tailCount*3+3>tails.length)break;
        const dx=source[v*3]-source[0],dy=source[v*3+1]-source[1],dz=source[v*3+2]-source[2];
        tails[tailCount*3]=pivot[0]+dx*cs-dz*sn;
        tails[tailCount*3+1]=pivot[1]+dy+age*.016;
        tails[tailCount*3+2]=pivot[2]+dx*sn+dz*cs-4.905*age*age;
        if(tailColors)tailColors.set(track.beforeColor,tailCount*3);
        tailCount++;
      }
    }
  }
  return {phase,active,tailCount};
}
