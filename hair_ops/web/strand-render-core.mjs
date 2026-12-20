// Presentation attributes only: geometry, IDs and saved dye colors stay intact.
function strandHash(id) {
  const hash = Math.imul(id ^ 0x9e3779b9, 0x85ebca6b);
  return Math.imul(hash ^ (hash >>> 13), 0xc2b2ae35) >>> 0;
}

export function strandsForDensity(total, percent) {
  return Math.round(total * Math.max(0, Math.min(100, percent)) / 100);
}

// Grow and shrink a stable sample distributed across the entire scalp.
export function strandDisplayOrder(ids) {
  const hashes = Uint32Array.from(ids, strandHash);
  const order = Uint32Array.from(ids, (_, index) => index).sort((a, b) => hashes[a] - hashes[b]);
  const rank = new Uint32Array(ids.length);
  order.forEach((index, position) => { rank[index] = position; });
  return {order, rank};
}

export function strandLineIndices(offsets, order) {
  const ends = new Uint32Array(order.length + 1);
  order.forEach((i, rank) => {
    ends[rank+1] = ends[rank] + 2 * Math.max(0, offsets[i+1] - offsets[i] - 1);
  });
  const indices = new Uint32Array(ends.at(-1));
  let index = 0;
  for (const i of order) {
    for (let j=offsets[i]; j<offsets[i+1]-1; j++) {
      indices[index++] = j;
      indices[index++] = j+1;
    }
  }
  return {indices, ends};
}

export function fiberAttributes(points,offsets,ids){
  const result=new Float32Array(points.length/3*4);
  for(let i=0;i<offsets.length-1;i++){
    const variation=.35+strandHash(ids?.[i]??i)/4294967295*1.5;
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
