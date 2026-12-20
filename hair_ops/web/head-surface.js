import * as THREE from './vendor/three.module.js';

// Compute smooth normals before splitting UV seams. Operators and picking keep
// the original bust_v / bust_f arrays; only the displayed mesh is expanded.
export function headGeometry(arrays) {
  let geometry=new THREE.BufferGeometry();
  geometry.setAttribute('position',new THREE.BufferAttribute(arrays.bust_v,3));
  geometry.setIndex(new THREE.BufferAttribute(arrays.bust_f,1));
  geometry.computeVertexNormals();
  if(arrays.bust_uv&&arrays.bust_texture_png) {
    const indexed=geometry;geometry=indexed.toNonIndexed();indexed.dispose();
    geometry.setAttribute('uv',new THREE.BufferAttribute(arrays.bust_uv,2));
  }
  return geometry;
}

export function headMesh(arrays,onTextureReady) {
  const geometry=headGeometry(arrays);
  let material;
  if(arrays.bust_uv&&arrays.bust_texture_png) {
    const url=URL.createObjectURL(new Blob([arrays.bust_texture_png],{type:'image/png'}));
    const texture=new THREE.TextureLoader().load(url,()=>{
      URL.revokeObjectURL(url);
      onTextureReady?.();
    },undefined,()=>URL.revokeObjectURL(url));
    texture.colorSpace=THREE.SRGBColorSpace;
    // The photographic atlas already contains illumination from capture.
    material=new THREE.MeshBasicMaterial({map:texture,side:THREE.DoubleSide});
    material.addEventListener('dispose',()=>{texture.dispose();URL.revokeObjectURL(url);});
  } else {
    material=new THREE.MeshStandardMaterial({color:0x738385,roughness:.84,metalness:.08,side:THREE.DoubleSide});
  }
  return new THREE.Mesh(geometry,material);
}

export function hairSourceNotice(descriptor) {
  return descriptor.input_hair_kind==='procedural_test'?' · 程序短发验证，非本人头发重建':'';
}
