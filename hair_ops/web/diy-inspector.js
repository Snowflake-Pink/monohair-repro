import * as THREE from './vendor/three.module.js';
import {headMesh} from './head-surface.js';
import {REGION_ORDER,selectedSamples,referencePlane,curveLengths,pointAtLength,zoneInterval,closestScreenSegment} from './diy-inspect.mjs';
import {referenceColors,stageColors,pointColors} from './hair-color.mjs';
import {fiberAttributes,strandDisplayOrder,strandLineIndices,strandsForDensity} from './strand-render-core.mjs';
import {strandMaterial} from './strand-material.js';

const free=object=>{object.traverse(node=>{node.geometry?.dispose();node.material?.dispose();});object.removeFromParent();};
function lines(points,indices,color,opacity=1,colors,fibers) {
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(points,3));geometry.setIndex(indices);
  if(colors)geometry.setAttribute('color',new THREE.BufferAttribute(colors,3));
  if(fibers)geometry.setAttribute('fiber',fibers);
  return new THREE.LineSegments(geometry,fibers?strandMaterial(color,!!colors):new THREE.LineBasicMaterial({color,vertexColors:!!colors,transparent:true,opacity,depthWrite:false}));
}
function projectPoints(points,matrix,width,height) {
  const projected=new Float64Array(points.length/3*4),e=matrix.elements;
  for(let i=0;i<points.length/3;i++) {
    const x=points[i*3],y=points[i*3+1],z=points[i*3+2],w=e[3]*x+e[7]*y+e[11]*z+e[15];
    projected[i*4]=((e[0]*x+e[4]*y+e[8]*z+e[12])/w+1)*width/2;
    projected[i*4+1]=(1-(e[1]*x+e[5]*y+e[9]*z+e[13])/w)*height/2;
    projected[i*4+2]=(e[2]*x+e[6]*y+e[10]*z+e[14])/w;
    projected[i*4+3]=w;
  }
  return projected;
}
// Pixel-space triangle bins avoid raycasting the entire head for every painted curve.
function headProjection(points,faces,matrix,width,height) {
  const projected=projectPoints(points,matrix,width,height),tileSize=32,columns=Math.ceil(width/tileSize),rows=Math.ceil(height/tileSize),bins=[];
  for(let i=0;i<faces.length;i+=3) {
    const ia=faces[i]*4,ib=faces[i+1]*4,ic=faces[i+2]*4;
    if(projected[ia+3]<=0||projected[ib+3]<=0||projected[ic+3]<=0)continue;
    const ax=projected[ia],ay=projected[ia+1],az=projected[ia+2],bx=projected[ib],by=projected[ib+1],bz=projected[ib+2],cx=projected[ic],cy=projected[ic+1],cz=projected[ic+2];
    const denominator=(by-cy)*(ax-cx)+(cx-bx)*(ay-cy);
    if(Math.abs(denominator)<1e-10)continue;
    const left=Math.max(0,Math.floor(Math.min(ax,bx,cx)/tileSize)),right=Math.min(columns-1,Math.floor(Math.max(ax,bx,cx)/tileSize));
    const top=Math.max(0,Math.floor(Math.min(ay,by,cy)/tileSize)),bottom=Math.min(rows-1,Math.floor(Math.max(ay,by,cy)/tileSize));
    const triangle={ax,ay,az,bx,by,bz,cx,cy,cz,denominator};
    for(let row=top;row<=bottom;row++)for(let col=left;col<=right;col++)(bins[row*columns+col]??=[]).push(triangle);
  }
  return {bins,columns,tileSize};
}
function headDepthAt(index,x,y) {
  const triangles=index.bins[Math.floor(y/index.tileSize)*index.columns+Math.floor(x/index.tileSize)]||[];
  let nearest=Infinity;
  for(const t of triangles) {
    const u=((t.by-t.cy)*(x-t.cx)+(t.cx-t.bx)*(y-t.cy))/t.denominator;
    const v=((t.cy-t.ay)*(x-t.cx)+(t.ax-t.cx)*(y-t.cy))/t.denominator,w=1-u-v;
    if(u<-.000001||v<-.000001||w<-.000001)continue;
    const depth=u*t.az+v*t.bz+w*t.cz;
    if(depth>=-1&&depth<=1&&depth<nearest)nearest=depth;
  }
  return nearest;
}
export class DIYInspector {
  constructor(scene,onTextureReady){this.root=new THREE.Group();scene.add(this.root);this.guides=new THREE.Group();this.root.add(this.guides);this.enabled=true;this.onTextureReady=onTextureReady;}
  setSource(descriptor,arrays) {
    for(const child of [...this.root.children])if(child!==this.guides)free(child);
    this.descriptor=descriptor;this.arrays=arrays;this.projectionCache=null;this.highlight=null;this.selectionDraws=[];this.dyesKey='[]';
    const stage=descriptor.stages[0],points=arrays[stage.current],offsets=arrays[stage.offsets];
    this.display=strandDisplayOrder(arrays.strand_ids);
    const {indices,ends}=strandLineIndices(offsets,this.display.order);
    this.baseEnds=ends;
    this.owner=new Uint32Array(indices.length/2);
    this.display.order.forEach((i,rank)=>this.owner.fill(i,ends[rank]/2,ends[rank+1]/2));
    this.fibers=new THREE.BufferAttribute(fiberAttributes(points,offsets,arrays.strand_ids),4);
    this.base=lines(points,new THREE.BufferAttribute(indices,1),0xffffff,1,pointColors(stageColors(stage,arrays,arrays.strand_ids.length),offsets),this.fibers);this.root.add(this.base);
    this.bust=headMesh(arrays,this.onTextureReady);this.root.add(this.bust);
    this.bounds=new THREE.Box3().setFromArray(points);this.center=this.bounds.getCenter(new THREE.Vector3());
    this.setDensity(this.density ?? 100);
  }
  setDensity(percent) {
    this.density=percent;
    if(!this.display)return;
    const total=this.descriptor.total_strands??this.display.order.length;
    this.visibleCount=Math.min(this.display.order.length,strandsForDensity(total,percent));
    this.base.geometry.setDrawRange(0,this.baseEnds[this.visibleCount]);
    for(const {object,ends} of this.selectionDraws) object.geometry.setDrawRange(0,ends[this.visibleCount]);
  }
  setOperation(operation,{showGuides=true,showSelection=true,operations=[operation]}={}) {
    if(!this.descriptor||!operation)return null;
    if(this.highlight)free(this.highlight);for(const child of [...this.guides.children])free(child);
    const d=this.descriptor,a=this.arrays,s=d.stages[0],points=a[s.current],offsets=a[s.offsets];
    const dye=operation.type==='dye',colors=this.base.geometry.attributes.color;
    const dyes=operations.filter(op=>op.type==='dye'),dyesKey=JSON.stringify(dyes);
    if(this.dyesKey!==dyesKey){
      pointColors(referenceColors(d,a,dyes),offsets,colors.array);
      colors.needsUpdate=true;
      this.dyesKey=dyesKey;
    }
    const selected=selectedSamples(d,a,operation.selection),indices=[],markers=[],zoneLines=[];
    const {order}=this.display;
    const highlightEnds=new Uint32Array(order.length+1),markerEnds=new Uint32Array(order.length+1),zoneEnds=new Uint32Array(order.length+1);
    const useStrandGuides=showGuides&&(operation.type==='cut_length'||operation.type==='perm');
    this.selectionDraws=[];
    if(showSelection||useStrandGuides) {
      const selectedSet=new Set(selected);
      order.forEach((i,rank)=>{
        if(selectedSet.has(i)) {
          const start=offsets[i],end=offsets[i+1];
          if(showSelection)for(let j=start;j<end-1;j++)indices.push(j,j+1);
          // Keep the guide overlay readable when many thousands of strands are visible.
          if(useStrandGuides&&rank<6000) {
            const lengths=curveLengths(points,start,end),length=lengths.at(-1);
            if(operation.type==='cut_length') {
              const wanted=operation.length_mm/1000;
              if(wanted>=(operation.min_keep_length_mm??20)/1000&&wanted<length)markers.push(...pointAtLength(points,start,lengths,wanted));
            }else{
              let [lo,hi]=zoneInterval(operation.zone??{from_tip_mm:60},length);lo=Math.max(lo,(operation.root_protect_mm??20)/1000);
              if(hi>lo)for(let j=0;j<10;j++)zoneLines.push(...pointAtLength(points,start,lengths,lo+(hi-lo)*j/10),...pointAtLength(points,start,lengths,lo+(hi-lo)*(j+1)/10));
            }
          }
        }
        highlightEnds[rank+1]=indices.length;
        markerEnds[rank+1]=markers.length/3;
        zoneEnds[rank+1]=zoneLines.length/3;
      });
    }
    this.highlight=showSelection?lines(points,indices,dye?0xffffff:0x91e6c6,.95,dye?colors.array:undefined,this.fibers):null;
    if(this.highlight){this.root.add(this.highlight);this.selectionDraws.push({object:this.highlight,ends:highlightEnds});}
    this.base.material.opacity=dye?.9:showSelection?.25:.8;
    const plane=referencePlane(operation,d.nose_z_m);
    if(plane) {
      const normal=new THREE.Vector3(...plane.normal),anchor=new THREE.Vector3(...plane.point);
      const center=this.center.clone().addScaledVector(normal,anchor.clone().sub(this.center).dot(normal));
      const size=Math.max(.2,this.bounds.getSize(new THREE.Vector3()).length()*.8);
      const geometry=new THREE.PlaneGeometry(size,size),surface=new THREE.Mesh(geometry,new THREE.MeshBasicMaterial({color:0x8ae1c8,transparent:true,opacity:.1,side:THREE.DoubleSide,depthWrite:false}));
      surface.quaternion.setFromUnitVectors(new THREE.Vector3(0,0,1),normal);surface.position.copy(center);
      const edge=new THREE.LineSegments(new THREE.EdgesGeometry(geometry),new THREE.LineBasicMaterial({color:0x9df1d5,transparent:true,opacity:.8}));surface.add(edge);this.guides.add(surface);
    }
    if(markers.length){
      const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(markers,3));
      const object=new THREE.Points(g,new THREE.PointsMaterial({color:0xffd09a,size:.0035,sizeAttenuation:true,depthWrite:false}));
      this.guides.add(object);this.selectionDraws.push({object,ends:markerEnds});
    }
    if(zoneLines.length){
      const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(zoneLines,3));
      const object=new THREE.LineSegments(g,new THREE.LineBasicMaterial({color:0xffd09a,transparent:true,opacity:.95,depthWrite:false}));
      this.guides.add(object);this.selectionDraws.push({object,ends:zoneEnds});
    }
    this.setDensity(this.density);
    this.guides.visible=showGuides;
    let hint=operation.type==='cut_plane'?'半透明平面是参考剪线；实际剪口在预览后计算。':operation.type==='cut_lifted'?'平面是提拉引导面，提起后的实际剪口请看过程预览。':operation.type==='cut_length'?'橙点是原始发丝上的保留弧长参考；发尾变化将在执行时计算。':operation.type==='perm'?'橙色段是原始发丝上的作用区间；卷曲与过渡请看过程预览。':'高亮是候选区域；实际随机打薄数量在执行时确定。';
    if(operation.guide?.type==='stationary')hint='使用固定引导点；提拉和实际剪口请看过程预览。';
    if(dye)hint='即时试色：画笔选中的发束整根上色。颜色随方案保存，执行后可回放并与原色对比。';
    return {selected:selected.length,total:a.strand_ids.length,hint};
  }
  pickRegion(pointer,camera) {
    if(!this.enabled||!this.visibleCount)return null;const ray=new THREE.Raycaster();ray.params.Line.threshold=.004;ray.setFromCamera(pointer,camera);
    const hit=ray.intersectObject(this.base,false)[0];
    if(!hit)return null;
    const bustHit=ray.intersectObject(this.bust,false)[0];if(bustHit&&bustHit.distance+.004<hit.distance)return null;
    return REGION_ORDER[this.arrays.regions[this.owner[Math.floor(hit.index/2)]]];
  }
  /** Pick visible display curves, then return their ORIGINAL roots for full-asset painting. */
  pickBrush({x,y,radius,width,height,maxCenters=24,minRootDistanceMm=1.5,surface=false},camera,selection={}) {
    if(!this.enabled||!this.visibleCount||![x,y,radius,width,height].every(Number.isFinite)||radius<=0||width<=0||height<=0)return [];
    const d=this.descriptor,a=this.arrays,s=d.stages[0],points=a[s.current],offsets=a[s.offsets];
    const {root_brush:ignored,...filters}=selection;
    const eligible=selectedSamples(d,a,surface?selection:filters);
    camera.updateMatrixWorld();
    const vp=new THREE.Matrix4().multiplyMatrices(camera.projectionMatrix,camera.matrixWorldInverse);
    this.bust.updateWorldMatrix(true,false);
    const key=[width,height,...vp.elements,...this.bust.matrixWorld.elements].join(',');
    if(this.projectionCache?.key!==key) {
      const projected=projectPoints(points,vp,width,height),bounds=new Float64Array((offsets.length-1)*4);
      for(let i=0;i<offsets.length-1;i++) {
        let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
        for(let j=offsets[i];j<offsets[i+1];j++)if(projected[j*4+3]>0){minX=Math.min(minX,projected[j*4]);maxX=Math.max(maxX,projected[j*4]);minY=Math.min(minY,projected[j*4+1]);maxY=Math.max(maxY,projected[j*4+1]);}
        bounds.set([minX,minY,maxX,maxY],i*4);
      }
      const bustMatrix=new THREE.Matrix4().multiplyMatrices(vp,this.bust.matrixWorld);
      this.projectionCache={key,projected,bounds,head:headProjection(a.bust_v,a.bust_f,bustMatrix,width,height)};
    }
    const {projected,bounds,head}=this.projectionCache,candidates=[];
    for(const i of eligible) {
      if(this.display.rank[i]>=this.visibleCount)continue;
      if(bounds[i*4]>x+radius||bounds[i*4+2]<x-radius||bounds[i*4+1]>y+radius||bounds[i*4+3]<y-radius)continue;
      let closest=null;
      for(let j=offsets[i];j<offsets[i+1]-1;j++) {
        const k=j*4,l=(j+1)*4;
        if(projected[k+3]<=0||projected[l+3]<=0||projected[k+2]<-1||projected[k+2]>1||projected[l+2]<-1||projected[l+2]>1)continue;
        if(Math.min(projected[k],projected[l])>x+radius||Math.max(projected[k],projected[l])<x-radius||Math.min(projected[k+1],projected[l+1])>y+radius||Math.max(projected[k+1],projected[l+1])<y-radius)continue;
        const hit=closestScreenSegment(x,y,projected[k],projected[k+1],projected[l],projected[l+1]);
        if(hit.x<0||hit.x>width||hit.y<0||hit.y>height)continue;
        if(hit.distance2<=radius*radius&&(!closest||hit.distance2<closest.distance2))closest={...hit,segment:j};
      }
      if(closest)candidates.push({...closest,sample:i});
    }
    candidates.sort((left,right)=>left.distance2-right.distance2||projected[left.segment*4+2]-projected[right.segment*4+2]);
    const centers=[],ray=new THREE.Raycaster(),worldPoint=new THREE.Vector3(),headPoint=new THREE.Vector3(),pointer=new THREE.Vector2();
    const cap=Math.max(1,Math.min(64,Math.floor(maxCenters)||24)),spacing=Math.max(0,minRootDistanceMm)/1000;
    for(const candidate of candidates.slice(0,Math.max(96,cap*4))) {
      const j=candidate.segment,p=j*3,rawT=candidate.t;
      // Perspective-correct interpolation: screen-space t is not world-space t.
      const wa=projected[j*4+3],wb=projected[(j+1)*4+3],den=(1-rawT)/wa+rawT/wb;
      const t=den>0?(rawT/wb)/den:rawT;
      worldPoint.set(points[p]*(1-t)+points[p+3]*t,points[p+1]*(1-t)+points[p+4]*t,points[p+2]*(1-t)+points[p+5]*t);
      pointer.set(candidate.x/width*2-1,1-candidate.y/height*2);ray.setFromCamera(pointer,camera);
      const headDepth=headDepthAt(head,candidate.x,candidate.y);
      if(Number.isFinite(headDepth)) {
        headPoint.set(pointer.x,pointer.y,headDepth).unproject(camera);
        if(ray.ray.origin.distanceTo(headPoint)+.004<ray.ray.origin.distanceTo(worldPoint))continue;
      }
      if(surface){
        const start=offsets[candidate.sample],lengths=curveLengths(points,start,offsets[candidate.sample+1]);
        const along=lengths[j-start]*(1-t)+lengths[j-start+1]*t;
        return [{point:worldPoint.toArray(),along,length:lengths.at(-1)}];
      }
      const root=offsets[candidate.sample]*3,center=[points[root]*1000,points[root+1]*1000,points[root+2]*1000];
      if(centers.some(previous=>((previous[0]-center[0])/1000)**2+((previous[1]-center[1])/1000)**2+((previous[2]-center[2])/1000)**2<spacing*spacing))continue;
      centers.push(center);
      if(centers.length>=cap)break;
    }
    return centers;
  }
  setEnabled(enabled){this.enabled=enabled;this.root.visible=enabled;}
}
