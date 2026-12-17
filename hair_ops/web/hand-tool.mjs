const clamp=(value,low,high)=>Math.max(low,Math.min(high,value));
const tidy=(n,step)=>Number((Math.round(n/step)*step).toFixed(3));

export function primarySpec(op) {
  if(op.type==='cut_plane'&&!op.guide)return {label:'剪线高度',key:'height_below_nose_mm',min:0,max:600,step:1,unit:'mm',value:op.height_below_nose_mm};
  if(op.type==='cut_length')return {label:'保留弧长',key:'length_mm',min:.1,max:2000,step:1,unit:'mm',value:op.length_mm};
  if(op.type==='cut_lifted'&&op.guide?.type!=='stationary')return {label:'提拉角度',key:'elevation_deg',min:0,max:180,step:1,unit:'°',value:op.elevation_deg??90};
  if(op.type==='thin')return {label:'打薄比例',key:'probability',min:0,max:100,step:1,unit:'%',value:op.probability*100,scale:100};
  if(op.type==='perm')return {label:'卷杠直径',key:'rod_diameter_mm',min:4,max:150,step:1,unit:'mm',value:op.rod_diameter_mm};
  if(op.type==='dye')return {label:'染色强度',key:'strength',min:0,max:100,step:1,unit:'%',value:(op.strength??1)*100,scale:100};
  return null;
}

export function setPrimary(op,value) {
  const spec=primarySpec(op);
  if(!spec||!Number.isFinite(value))return null;
  return {...op,[spec.key]:clamp(tidy(value,.001),spec.min,spec.max)/(spec.scale??1)};
}

export function supportsDirect(op) {
  return ['cut_plane','cut_length','perm','dye'].includes(op?.type);
}

export function toolAtHit(op,hit,noseZ) {
  if(!hit)return null;
  if(op.type==='cut_plane'){
    if(op.guide)return {...op,guide:{...op.guide,point_mm:hit.point.map(x=>tidy(x*1000,.1))}};
    const [,y,z]=hit.point;
    const below=(noseZ+(op.slope??0)*y-z)*1000;
    return Number.isFinite(below)&&below>=0&&below<=600?{...op,height_below_nose_mm:tidy(below,.1)}:null;
  }
  if(op.type==='cut_length'){
    const length=tidy(hit.along*1000,.1);
    return length>=Math.max(.1,op.min_keep_length_mm??20)&&length<=2000?{...op,length_mm:length}:null;
  }
  if(op.type==='perm'){
    const start=Math.max(hit.along,(op.root_protect_mm??20)/1000);
    const length=tidy((hit.length-start)*1000,.1);
    return length>=.1?{...op,zone:{from_tip_mm:Math.min(2000,length)}}:null;
  }
  return null;
}
