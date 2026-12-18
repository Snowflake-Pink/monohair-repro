import * as THREE from './vendor/three.module.js';

// Kajiya-Kay style directional fiber light. Native one-device-pixel lines
// stay fine at 2x resolution; opaque depth testing avoids alpha accumulation.
export function strandMaterial(color=0xffffff,vertexColors=true,transition=null){
  return new THREE.ShaderMaterial({
    vertexColors,depthWrite:true,transparent:false,
    defines:transition?{STRAND_TRANSITION:1}:{},
    uniforms:{fiberTint:{value:new THREE.Color(color)},...transition},
    vertexShader:`
      attribute vec4 fiber;
      #ifdef STRAND_TRANSITION
        attribute float strandGroup;
        varying float vStrandGroup;
      #endif
      varying vec3 strandColor;
      varying vec3 strandTangent;
      varying vec3 strandPosition;
      varying float strandVariation;
      void main(){
        strandColor=vec3(1.0);
        #ifdef USE_COLOR
          strandColor=color;
        #endif
        strandTangent=mat3(modelMatrix)*fiber.xyz;
        strandVariation=fiber.w;
        #ifdef STRAND_TRANSITION
          vStrandGroup=strandGroup;
        #endif
        strandPosition=(modelMatrix*vec4(position,1.0)).xyz;
        gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.0);
      }`,
    fragmentShader:`
      uniform vec3 fiberTint;
      #ifdef STRAND_TRANSITION
        varying float vStrandGroup;
        uniform float strandProgress;
        uniform float strandResultStage;
        uniform vec2 strandEnvelope;
      #endif
      varying vec3 strandColor;
      varying vec3 strandTangent;
      varying vec3 strandPosition;
      varying float strandVariation;
      void main(){
        #ifdef STRAND_TRANSITION
          float reveal=smoothstep(strandEnvelope.x,strandEnvelope.y,strandProgress-vStrandGroup);
          float threshold=clamp((strandVariation-0.35)/1.5,0.001,0.999);
          if ((reveal>=threshold)!=(strandResultStage>0.5)) discard;
        #endif
        vec3 tangent=normalize(strandTangent);
        vec3 light=normalize(vec3(-0.5,-0.8,1.0));
        vec3 viewDirection=normalize(cameraPosition-strandPosition);
        vec3 halfDirection=normalize(light+viewDirection);
        float tl=dot(tangent,light),th=dot(tangent,halfDirection);
        float diffuse=sqrt(max(0.0,1.0-tl*tl));
        float sheen=pow(sqrt(max(0.0,1.0-th*th)),48.0);
        vec3 lit=strandColor*fiberTint*(0.32+0.85*diffuse)*strandVariation;
        lit+=vec3(0.13,0.115,0.095)*sheen*strandVariation;
        gl_FragColor=vec4(lit,1.0);
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
      }`
  });
}
