import {gsap} from './vendor/gsap/index.js';
import {advanceClock} from './reconstruction-motion-core.mjs';
export {gsap};

/** Owned, explicitly clocked timelines; no hidden or paused UI can remain faded. */
export class ReconstructionMotion{
 constructor(host){
  this.host=host;this.media=matchMedia('(prefers-reduced-motion: reduce)');this.records=[];this.active=true;this.paused=false;this.clock={time:0,last:null};
  const loop=now=>{this.clock=advanceClock(this.clock,now,{paused:this.paused,active:this.active,hidden:document.hidden,reduced:this.media.matches});
   this.records=this.records.filter(record=>{record.timeline.time(Math.max(0,this.clock.time-record.start),false);if(record.timeline.progress()>=1){record.timeline.kill();return false;}return true;});this.raf=requestAnimationFrame(loop);};
  this.raf=requestAnimationFrame(loop);
 }
 create(elements,from,to){
  const targets=Array.from(elements.length!==undefined&&!elements.nodeType?elements:[elements]).filter(Boolean);if(!targets.length)return;
  this.records=this.records.filter(record=>{if(record.targets.some(t=>targets.includes(t))){record.timeline.progress(1).kill();return false;}return true;});
  if(this.media.matches||this.paused||!this.active){gsap.set(targets,{clearProps:'transform,opacity,visibility'});return;}
  const timeline=gsap.timeline({paused:true}).fromTo(targets,from,to);this.records.push({timeline,targets,start:this.clock.time});
 }
 enter(element){this.create(element,{opacity:1,y:12},{opacity:1,y:0,duration:.28,ease:'power3.out',clearProps:'transform,opacity'});}
 cards(elements){this.create(elements,{opacity:0,y:18,rotationX:4},{opacity:1,y:0,rotationX:0,duration:.55,stagger:{amount:.16,ease:'power2.out'},ease:'power3.out',clearProps:'transform,opacity'});}
 phase(element){this.create(element,{opacity:.5,y:6},{opacity:1,y:0,duration:.25,ease:'power3.out',clearProps:'transform,opacity'});}
 frame(element){this.create(element,{opacity:0,y:9,scale:.96},{opacity:1,y:0,scale:1,duration:.38,ease:'power3.out',clearProps:'transform,opacity'});}
 finish(){for(const record of this.records){record.timeline.progress(1).kill();gsap.set(record.targets,{clearProps:'transform,opacity,visibility'});}this.records=[];}
 setPaused(value){this.paused=value;if(value)this.finish();}
 setActive(value){this.active=value;if(!value)this.finish();}
 dispose(){cancelAnimationFrame(this.raf);this.finish();}
}
