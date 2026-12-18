import * as THREE from './vendor/three.module.js';
import {pointColors,stageColors} from './hair-color.mjs';
import {fiberAttributes,strandLineIndices} from './strand-render-core.mjs';
import {strandMaterial} from './strand-material.js';

function timedCurves(stage, arrays, order, groups, operation) {
  const offsets=arrays[stage.offsets];
  const {indices,ends}=strandLineIndices(offsets,order);
  const geometry=new THREE.BufferGeometry();
  const points=arrays[stage.rest];
  geometry.setAttribute('position',new THREE.BufferAttribute(points,3));
  geometry.setAttribute('fiber',new THREE.BufferAttribute(fiberAttributes(points,offsets,arrays.strand_ids),4));
  geometry.setAttribute('color',new THREE.BufferAttribute(pointColors(stageColors(stage,arrays,order.length),offsets),3));
  geometry.setIndex(new THREE.BufferAttribute(indices,1));
  const timing=new Float32Array(offsets.at(-1));
  groups.forEach((group,i)=>timing.fill(group,offsets[i],offsets[i+1]));
  geometry.setAttribute('strandGroup',new THREE.BufferAttribute(timing,1));
  const progress={value:0}, resultStage={value:0};
  const envelope={value:operation.isDye?[.08,.8]:operation.isPerm?[.24,.82]:[.48,.56]};
  const material=strandMaterial(0xffffff,true,{strandProgress:progress,strandResultStage:resultStage,strandEnvelope:envelope});
  const object=new THREE.LineSegments(geometry,material);
  object.frustumCulled=false;
  return {object,ends,progress,resultStage};
}

export class DenseProcessHair {
  constructor(root,descriptor,arrays,displayOrder) {
    this.root=root;
    this.descriptor=descriptor;
    this.arrays=arrays;
    this.displayOrder=displayOrder;
    this.layers=[];
  }
  setOperation(operation,center) {
    this.clear();
    const {stages}=this.descriptor;
    const first=stages[0],points=this.arrays[first.current],offsets=this.arrays[first.offsets];
    const boundaries=operation.groups.slice(0,-1).map(group=>group.at(-1).angle);
    const groupByStrand=offsets.slice(0,-1).map(index=>{
      const angle=(Math.atan2(points[index*3+1]-center[1],points[index*3]-center[0])+Math.PI/2+Math.PI*2)%(Math.PI*2);
      const group=boundaries.findIndex(boundary=>angle<=boundary);
      return group<0?boundaries.length:group;
    });
    this.layers=[stages[operation.index],stages[operation.index+1]].map((stage,index)=>{
      const layer=timedCurves(stage,this.arrays,this.displayOrder,groupByStrand,operation);
      layer.resultStage.value=index;
      this.root.add(layer.object);
      return layer;
    });
  }
  setVisibleCount(count) {
    for(const {object,ends} of this.layers)object.geometry.setDrawRange(0,ends[count]);
  }
  update(operation,local) {
    const progress=operation.groups.length?(local-operation.intro)/operation.interval:local/operation.duration;
    this.layers.forEach(({object,progress:uniform},i)=>{
      uniform.value=progress;
      object.visible=i===0?progress<Math.max(1,operation.groups.length):progress>0;
    });
  }
  clear() {
    for(const {object} of this.layers) {
      object.removeFromParent();
      object.geometry.dispose();
      object.material.dispose();
    }
    this.layers=[];
  }
}
