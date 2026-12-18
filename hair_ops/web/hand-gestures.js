import {appendBrushCenters,strokeSamples} from './diy-brush-stroke.mjs';
import {supportsDirect,toolAtHit} from './hand-tool.mjs';
import {toolArt,toolName} from './hand-instrument.js';

export function installGestures({canvas,host,toggle,getState,renderInspection,report}) {
  const floating=document.createElement('div');
  floating.className='hand-floating';floating.hidden=true;floating.setAttribute('aria-hidden','true');
  document.body.append(floating);
  let active=null,timeout=0,fade=null;

  const local=event=>{
    const rect=canvas.getBoundingClientRect();
    const x=event.clientX-rect.left,y=event.clientY-rect.top;
    return {x,y,width:rect.width,height:rect.height,inside:x>=0&&y>=0&&x<rect.width&&y<rect.height};
  };
  const valid=(a,state)=>!state.busy&&state.mode==='edit'&&!state.brushLocked&&a.snapshot===state.draftSnapshot&&a.source===state.sourceData;
  function place(event){
    const op=active.op;
    const anchor=op.type==='dye'?24:op.type==='perm'?91:79;
    floating.style.transform=`translate(${event.clientX-anchor}px,${event.clientY-37}px)`;
  }
  function sample(event) {
    const state=getState(),stroke=active;
    if(!stroke)return;
    if(!valid(stroke,state)){finish(false);return;}
    const point=local(event);stroke.inside=point.inside;
    if(!point.inside){stroke.last=null;floating.classList.remove('engaged');return;}
    const op=stroke.op;
    if(op.type==='dye'){
      const radius=Number(document.getElementById('brush-size').value)/2;
      const rootRadius=Number(document.getElementById('root-brush-radius').value);
      const points=stroke.last?strokeSamples(stroke.last,point,radius):[point];
      let stamps=stroke.stamps;
      for(const next of points){
        const centers=state.inspector.pickBrush({...next,width:point.width,height:point.height,radius,maxCenters:3,minRootDistanceMm:rootRadius},state.camera,op.selection||{});
        stamps=appendBrushCenters(stamps,centers,rootRadius,'add');
      }
      stroke.last=point;
      if(stamps.length!==stroke.stamps.length){
        stroke.stamps=stamps;stroke.next={...op,selection:{...op.selection,root_brush:stamps}};
        renderInspection(stroke.next);
      }
      floating.classList.toggle('engaged',!!stroke.next);
      floating.lastElementChild.textContent=stroke.next?`${stamps.length} 个局部选点`:'对准本步选区发丝';
      return;
    }

    const [hit]=state.inspector.pickBrush({...point,surface:true,radius:16,maxCenters:1},state.camera,op.selection||{});
    const next=toolAtHit(op,hit,state.sourceData.descriptor.nose_z_m);
    floating.classList.toggle('engaged',!!next);
    floating.lastElementChild.textContent=next?(next.type==='perm'?`发尾 ${next.zone.from_tip_mm} mm`:next.guide?'移动引导面':`${next.height_below_nose_mm??next.length_mm} mm`):'对准本步选区发丝';
    if(JSON.stringify(stroke.next)===JSON.stringify(next))return;
    stroke.next=next;
    renderInspection(next||undefined);
  }
  function finish(save,event) {
    if(!active)return;
    clearTimeout(timeout);timeout=0;
    const stroke=active,state=getState();
    try{
      if(save&&event)sample(event);
      if(active!==stroke)return;
      active=null;
      const changed=save&&valid(stroke,state)&&stroke.next&&
        (stroke.op.type==='dye'||stroke.inside)&&JSON.stringify(stroke.next)!==JSON.stringify(stroke.op);
      if(changed){
        if(stroke.op.type==='dye')state.diy.setRootBrush(stroke.stamps,{assetId:stroke.snapshot.plan.asset_id,operationId:stroke.op.id});
        else state.diy.editOperation(stroke.next,{redraw:true});
        report(stroke.op.type==='dye'?'这一笔已保存，试色随选区更新。':'参数已写入本步。点「完成本步」继续，或「快速预览」看效果。');
        if(stroke.op.type.startsWith('cut')&&!matchMedia('(prefers-reduced-motion:reduce)').matches){
          for(const blade of floating.querySelectorAll('.hand-blade')){
            blade.animate([{transform:`rotate(${blade.dataset.angle}deg)`},{transform:'rotate(0deg)'}],{duration:130,fill:'forwards'});
          }
        }
      }else{
        renderInspection();
        if(save&&event&&stroke.capture===host&&Math.hypot(event.clientX-stroke.startX,event.clientY-stroke.startY)<6){
          if(toggle.getAttribute('aria-pressed')!=='true')toggle.click();
        }else report(save?'这次没有修改。请对准当前发区里的发丝。':'已取消本次操作。');
      }
    }catch(error){
      active=null;renderInspection();report(error.message,true);
    }finally{
      if(!active){
        if(stroke.capture.hasPointerCapture(stroke.id))stroke.capture.releasePointerCapture(stroke.id);
        state.controls.enabled=stroke.orbitEnabled;document.body.classList.remove('hand-dragging');
        if(matchMedia('(prefers-reduced-motion:reduce)').matches)floating.hidden=true;
        else{fade=floating.animate([{opacity:1},{opacity:0}],{duration:180});fade.onfinish=()=>{floating.hidden=true;};}
      }
    }
  }
  function down(event,origin) {
    if(event.button!==0||!event.isPrimary||active)return;
    const fromCanvas=origin===canvas;
    if(fromCanvas?toggle.getAttribute('aria-pressed')!=='true':!event.target.closest('.can-drag'))return;
    event.preventDefault();event.stopImmediatePropagation();
    const state=getState(),snapshot=state.draftSnapshot,op=snapshot?.operation;
    if(state.mode!=='edit'||state.busy||state.brushLocked||!snapshot||!supportsDirect(op)||state.sourceData?.descriptor.asset_id!==snapshot.plan.asset_id){
      report('请在三维参考载入后使用工具。',true);return;
    }
    try{state.diy.guard();}catch(error){report(error.message,true);return;}
    fade?.cancel();
    origin.setPointerCapture(event.pointerId);
    active={capture:origin,id:event.pointerId,startX:event.clientX,startY:event.clientY,snapshot,op,source:state.sourceData,orbitEnabled:state.controls.enabled,stamps:op.selection?.root_brush||[],next:null};
    state.controls.enabled=false;floating.replaceChildren(toolArt(op),document.createElement('span'));floating.hidden=false;
    floating.classList.remove('engaged');floating.lastElementChild.textContent=toolName(op);
    document.body.classList.add('hand-dragging');place(event);
    try{if(fromCanvas)sample(event);}catch(error){finish(false);report(error.message,true);}
  }
  for(const origin of [canvas,host]){
    origin.addEventListener('pointerdown',event=>down(event,origin),true);
    origin.addEventListener('pointermove',event=>{
      if(active?.id!==event.pointerId)return;
      event.stopImmediatePropagation();place(event);active.pending=event;
      if(!timeout)timeout=setTimeout(()=>{timeout=0;try{sample(active?.pending);}catch(error){finish(false);report(error.message,true);}},55);
    },true);
    origin.addEventListener('pointerup',event=>{
      if(active?.id!==event.pointerId)return;
      event.stopImmediatePropagation();finish(true,event);
    },true);
    for(const name of ['lostpointercapture','pointercancel'])
      origin.addEventListener(name,event=>{if(active?.id===event.pointerId)finish(false);},true);
  }
  host.addEventListener('click',event=>{if(event.detail&&event.target.closest('.can-drag')){event.preventDefault();event.stopImmediatePropagation();}},true);
  window.addEventListener('blur',()=>finish(false));
  document.addEventListener('keydown',event=>{
    if(active&&(event.key==='Escape'||((event.metaKey||event.ctrlKey)&&/^[zy]$/i.test(event.key)))){
      event.preventDefault();event.stopImmediatePropagation();finish(false);
    }
  },true);
  return {cancel:()=>finish(false)};
}
