/** Add compact, ordered brush stamps without changing caller data. */
export function appendBrushCenters(stamps,centers,radius,mode,{limit=128}={}) {
  const next=stamps.map(stamp=>({...stamp,center_mm:[...stamp.center_mm]}));
  for(const center of centers){
    // Coalesce nearby same-action samples, without crossing an opposite action.
    let covered=false;
    for(let i=next.length-1;i>=0&&next[i].mode===mode;i--){
      const previous=next[i],distance=Math.hypot(...center.map((n,k)=>n-previous.center_mm[k]));
      if(distance+radius<=previous.radius_mm+1e-8||(previous.radius_mm>=radius&&distance<=radius*.75)){covered=true;break;}
    }
    if(covered)continue;
    if(next.length>=limit)throw new Error('局部选区已达到 128 个选点。本笔未保存；请撤销部分选区，或适当增大发束范围后重新涂选。');
    next.push({center_mm:[...center],radius_mm:radius,mode});
  }
  return next;
}
export function strokeSamples(from,to,radius){
  const distance=Math.hypot(to.x-from.x,to.y-from.y),count=Math.max(1,Math.ceil(distance/Math.max(5,radius*.7)));
  return Array.from({length:count},(_,i)=>({x:from.x+(to.x-from.x)*(i+1)/count,y:from.y+(to.y-from.y)*(i+1)/count}));
}
