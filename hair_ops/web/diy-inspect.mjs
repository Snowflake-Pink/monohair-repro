// Reference-view math follows model.select and the cut-plane coordinate convention.
export const REGION_ORDER=['right','back','left','front'];
/** Ordered root-neighbourhood painting; no stamps means an explicitly empty mask. */
export function rootBrushContains(root,stamps=[]) {
  let selected=false;
  for(const stamp of stamps) {
    const x=root[0]-stamp.center_mm[0]/1000,y=root[1]-stamp.center_mm[1]/1000,z=root[2]-stamp.center_mm[2]/1000;
    if(x*x+y*y+z*z<=(stamp.radius_mm/1000)**2)selected=stamp.mode==='add';
  }
  return selected;
}
/** Closest point on a projected line segment, including a zero-length segment. */
export function closestScreenSegment(x,y,ax,ay,bx,by) {
  const dx=bx-ax,dy=by-ay,length2=dx*dx+dy*dy;
  const t=length2>0?Math.max(0,Math.min(1,((x-ax)*dx+(y-ay)*dy)/length2)):0;
  const px=ax+t*dx,py=ay+t*dy;
  return {t,distance2:(x-px)**2+(y-py)**2,x:px,y:py};
}
export function selectedSamples(descriptor, arrays, selection={}) {
  const stage=descriptor.stages[0],points=arrays[stage.current],offsets=arrays[stage.offsets];
  const regions=selection.regions||['all'],ids=selection.strand_ids?new Set(selection.strand_ids):null;
  const center=descriptor.region_center_m,selected=[];
  for(let i=0;i<arrays.strand_ids.length;i++) {
    if(offsets[i+1]-offsets[i]<2||arrays.regions[i]<0)continue;
    if(!regions.includes('all')&&!regions.includes(REGION_ORDER[arrays.regions[i]]))continue;
    if(ids&&!ids.has(arrays.strand_ids[i]))continue;
    const p=offsets[i]*3;
    if(selection.root_height_mm) {
      const [lo,hi]=selection.root_height_mm;
      if(points[p+2]<lo/1000||points[p+2]>hi/1000)continue;
    }
    if(selection.azimuth_deg) {
      if(!center)throw new Error('原始模型缺少分区中心，请重新载入输入参考。');
      const [start,end]=selection.azimuth_deg;
      const phi=(Math.atan2(points[p+1]-center[1],points[p]-center[0])*180/Math.PI+360)%360;
      const span=Math.abs(end-start)>=360-1e-9?360:((end-start)%360+360)%360;
      if(((phi-start)%360+360)%360>=span)continue;
    }
    if(Object.prototype.hasOwnProperty.call(selection,'root_brush')&&!rootBrushContains(points.subarray(p,p+3),selection.root_brush))continue;
    selected.push(i);
  }
  return selected;
}
export function referencePlane(operation,noseZ) {
  if(operation.guide?.type==='plane') {
    const normal=operation.guide.normal,length=Math.hypot(...normal);
    if(!length)return null;
    return {point:operation.guide.point_mm.map(x=>x/1000),normal:normal.map(x=>x/length)};
  }
  if(operation.type!=='cut_plane'||!Number.isFinite(noseZ))return null;
  const slope=operation.slope||0,length=Math.hypot(slope,1);
  return {point:[0,0,noseZ-operation.height_below_nose_mm/1000],normal:[0,-slope/length,1/length]};
}
export function curveLengths(points,start,end) {
  const result=[0];
  for(let i=start*3+3;i<end*3;i+=3)result.push(result.at(-1)+Math.hypot(
    points[i]-points[i-3],points[i+1]-points[i-2],points[i+2]-points[i-1]));
  return result;
}
export function pointAtLength(points,start,lengths,distance) {
  distance=Math.max(0,Math.min(lengths.at(-1),distance));
  let i=1;while(i<lengths.length-1&&lengths[i]<distance)i++;
  if(lengths.length===1)return Array.from(points.slice(start*3,start*3+3));
  const span=lengths[i]-lengths[i-1],t=span>0?(distance-lengths[i-1])/span:0;
  return [0,1,2].map(k=>points[(start+i-1)*3+k]*(1-t)+points[(start+i)*3+k]*t);
}
export function zoneInterval(zone={},length) {
  let lo,hi;
  if('from_tip_mm'in zone){lo=length-zone.from_tip_mm/1000;hi=length;}
  else if('start_fraction'in zone){lo=length*zone.start_fraction;hi=length*zone.end_fraction;}
  else {lo=(zone.start_mm||0)/1000;hi=(zone.end_mm??length*1000)/1000;}
  return [Math.max(0,Math.min(length,lo)),Math.max(0,Math.min(length,hi))];
}
