import {DYE_SWATCHES} from './hair-color.mjs';
import {primarySpec,setPrimary,supportsDirect} from './hand-tool.mjs';

const svgTag='http://www.w3.org/2000/svg';
const toolNames={cut_plane:'剪刀',cut_length:'剪刀',cut_lifted:'剪刀',thin:'剪刀',perm:'卷杠',dye:'染刷'};

export function toolName(op) {return toolNames[op.type]||'工具';}

export function toolArt(op) {
  const svg=document.createElementNS(svgTag,'svg');
  svg.setAttribute('viewBox','0 0 400 160');
  svg.setAttribute('aria-hidden','true');
  svg.setAttribute('fill','none');
  svg.setAttribute('stroke-linecap','round');
  svg.setAttribute('stroke-linejoin','round');
  if(op.type==='dye'){
    const color=/^#[\da-f]{6}$/i.test(op.color)?op.color:'#8b4a3d';
    svg.innerHTML=`<g transform="rotate(-14 200 80)">
      <path d="M123 67Q219 68 365 76Q386 81 366 86Q234 96 123 94Z" fill="#657181" stroke="#3a4555" stroke-width="1.4"/>
      <path d="M131 71L352 79" stroke="#b8c3d0"/>
      <path d="M132 64L123 96 82 116 77 46Z" fill="#adb7c5" stroke="#667285"/>
      <path d="M121 63L112 101M113 60L104 104" stroke="#697589"/>
      <path d="M80 46Q56 42 26 41L22 120Q58 123 82 115Z" fill="${color}" stroke="#4e5865"/>
      ${Array.from({length:18},(_,i)=>`<path d="M75 ${49+i*3.7}L${23+Math.sin(i*4)*4} ${43+i*4.4}" stroke="#f7f7f7" opacity=".27" stroke-width=".9"/>`).join('')}
      </g>`;
  }else if(op.type==='perm'){
    const diameter=op.rod_diameter_mm??24,height=17+32*Math.sqrt((diameter-4)/146);
    const wraps=op.wrap==='spiral'?5:7;
    svg.innerHTML=`<rect x="24" y="${80-height*.52}" width="352" height="${height*1.04}" rx="7" fill="#d0d6df" stroke="#687487"/>
      <rect x="47" y="${80-height}" width="306" height="${height*2}" rx="11" fill="#a3adbb" stroke="#505e6d"/>
      <path d="M57 ${84-height}H343" stroke="#eff3f8" stroke-width="3"/>
      ${Array.from({length:wraps},(_,i)=>{
        const x=62+i*268/(wraps-1);
        return `<path d="M${x-9} ${80-height}q9 ${height*.8} 15 ${height*2}" stroke="#4a5565" stroke-width="9"/><path d="M${x-10} ${80-height}q9 ${height*.8} 15 ${height*2}" stroke="#9eaabc" stroke-width="1.2"/>`;
      }).join('')}`;
  }else{
    const spec=primarySpec(op);
    const opening=7+Math.min(1,(spec?.value??55)/180)*16;
    const half=`<g>
      <path d="M169 72Q129 75 91 65L72 66 72 73Q98 75 110 81Q139 89 170 86Q261 82 365 77Q267 72 169 72Z" fill="#a8b3bf" stroke="#465362" stroke-width="1.65"/>
      <path d="M169 73Q262 71 365 77L172 80Z" fill="#f5f8fb"/>
      <ellipse cx="50" cy="68" rx="29" ry="18" stroke="#4f5d6d" stroke-width="5"/>
      <ellipse cx="50" cy="67" rx="28" ry="17" stroke="#b2bdca" stroke-width="1.8"/>
      </g>`;
    svg.innerHTML=`<g class="hand-blade" data-angle="${opening}" style="transform:rotate(${opening}deg)">${half}</g>
      <g class="hand-blade" data-angle="-${opening}" style="transform:rotate(-${opening}deg)"><g transform="translate(0 160) scale(1 -1)">${half}</g></g>
      <circle cx="169" cy="80" r="6.3" fill="#adb7c4" stroke="#4f5b6b"/>
      <path d="m166 82 6-4" stroke="#4e5a69"/>`;
  }
  return svg;
}

export function renderInstrument(host,{operation,diy,report}) {
  const focusId=host.contains(document.activeElement)?document.activeElement.id:'';
  const spec=primarySpec(operation);
  const art=toolArt(operation);
  const canDrag=supportsDirect(operation);
  const pickup=document.createElement('button');
  pickup.id='hand-instrument';
  pickup.type='button';
  pickup.className=canDrag?'can-drag':'';
  pickup.disabled=!canDrag;
  pickup.setAttribute('aria-label',canDrag?`拿起${toolName(operation)}`:toolName(operation));
  art.id='hand-art';
  pickup.append(art);
  pickup.onclick=()=>document.getElementById('hand-direct').click();
  host.replaceChildren(pickup);

  const commit=next=>{
    if(!next||JSON.stringify(next)===JSON.stringify(operation))return;
    try{diy.editOperation(next,{redraw:true});}
    catch(error){report(error.message,true);renderInstrument(host,{operation,diy,report});}
  };

  if(spec){
    const row=document.createElement('div');
    row.className='hand-reading';
    row.innerHTML=`<label for="hand-value">${spec.label}</label><div class="hand-value-row">
      <button type="button" id="hand-less" aria-label="${spec.label}减一">−</button>
      <div><input id="hand-value" type="number" inputmode="decimal" step="any" min="${spec.min}" max="${spec.max}" required><span>${spec.unit}</span></div>
      <button type="button" id="hand-more" aria-label="${spec.label}加一">+</button></div>`;
    host.append(row);
    const input=row.querySelector('input');
    const old=Number(spec.value.toFixed(3));
    input.value=old;
    input.onchange=()=>input.checkValidity()?commit(setPrimary(operation,input.valueAsNumber)):input.reportValidity();
    row.querySelector('#hand-less').onclick=()=>commit(setPrimary(operation,old-spec.step));
    row.querySelector('#hand-more').onclick=()=>commit(setPrimary(operation,old+spec.step));
    input.onkeydown=event=>{
      if(event.key==='Enter'){event.preventDefault();input.blur();}
      if(event.key==='Escape'){input.value=old;input.blur();}
    };
  }
  if(operation.type==='dye'){
    const palette=document.createElement('div');
    palette.className='hand-swatches';
    palette.setAttribute('role','group');palette.setAttribute('aria-label','常用发色');
    for(const [name,color] of DYE_SWATCHES){
      const button=document.createElement('button');
      button.type='button';button.title=name;button.setAttribute('aria-label',name);
      button.style.backgroundColor=color;
      button.setAttribute('aria-pressed',String(operation.color.toLowerCase()===color));
      button.onclick=()=>commit({...operation,color});
      palette.append(button);
    }
    host.append(palette);
  }
  if(focusId)document.getElementById(focusId)?.focus({preventScroll:true});
}
