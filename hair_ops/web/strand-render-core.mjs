// Presentation attributes only: geometry, IDs and saved dye colors stay intact.
export function fiberAttributes(points,offsets,ids){
  const result=new Float32Array(points.length/3*4);
  for(let i=0;i<offsets.length-1;i++){
    let hash=(ids?.[i]??i)>>>0;
    hash=Math.imul(hash^0x9e3779b9,0x85ebca6b)>>>0;
    hash=Math.imul(hash^(hash>>>13),0xc2b2ae35)>>>0;
    const variation=.35+(hash>>>0)/4294967295*1.5;
    for(let j=offsets[i];j<offsets[i+1];j++){
      const lo=Math.max(offsets[i],j-1)*3,hi=Math.min(offsets[i+1]-1,j+1)*3;
      let x=points[hi]-points[lo],y=points[hi+1]-points[lo+1],z=points[hi+2]-points[lo+2];
      const length=Math.hypot(x,y,z);
      if(length>1e-12){x/=length;y/=length;z/=length;}else{x=0;y=0;z=1;}
      result[j*4]=x;result[j*4+1]=y;result[j*4+2]=z;result[j*4+3]=variation;
    }
  }
  return result;
}
