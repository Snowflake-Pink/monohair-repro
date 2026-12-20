export function stepNavigation(operations, selected) {
  const index=operations.findIndex(operation=>operation.id===selected);
  if(index<0)return null;
  const nextId=operations[index+1]?.id??null;
  return {index,nextId,preview:nextId===null};
}

// Changes earlier in the sequence change the input of every later step.
export function retainConfirmed(previous, next, confirmed, equal=(a,b)=>JSON.stringify(a)===JSON.stringify(b)) {
  const retained=new Set();
  for(let i=0;i<next.length&&i<previous.length;i++){
    if(!equal(previous[i],next[i]))break;
    if(confirmed.has(next[i].id))retained.add(next[i].id);
  }
  return retained;
}
