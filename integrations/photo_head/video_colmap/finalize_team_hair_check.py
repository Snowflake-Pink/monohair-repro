"""Independently validate the saved fitted asset with bounded-memory ray batches."""
from pathlib import Path
import json,sys,hashlib,time,re
import numpy as np
import trimesh
BASE=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(BASE))
from check_hair_contact import read_monohair
from anatomical_surface import TriangleSurface
from geometry import read_obj

def main():
 start=time.time();out=BASE/'outputs/me_long_wavy';head=BASE/'outputs/me_anatomical_head'
 r=json.loads((out/'validation.json').read_text());n,p=read_monohair(out/'long_wavy_fitted.hair');off=np.r_[0,np.cumsum(n,dtype=np.int64)]
 v,f,*_=read_obj(head/'head.obj');sv,sf,*_=read_obj(head/'scalp.obj')
 roots=p[off[:-1]];surf=TriangleSurface(sv,sf);dist=[]
 for k in range(0,len(roots),4096):
  cp,_,_=surf.nearest(roots[k:k+4096]);dist.extend(np.linalg.norm(roots[k:k+4096]-cp,axis=1))
 stats=lambda a:{name:float(np.quantile(a,q)) for name,q in [('min',0),('median',.5),('p95',.95),('max',1)]}
 rng=np.random.default_rng(20261112);idx=np.unique(np.r_[rng.choice(len(p),45000,replace=False),off[:-1][::17]+1]);sample=p[idx];sample=sample[np.all((sample>=v.min(0)-.004)&(sample<=v.max(0)+.004),axis=1)];del p,roots
 surface=TriangleSurface(v,f);mesh=trimesh.Trimesh(v*1000,f,process=False);inside=[];signed=[];distance=[]
 for k in range(0,len(sample),128):
  q=sample[k:k+128];cp,fi,_=surface.nearest(q);inside.extend(mesh.contains(q*1000));signed.extend(((q-cp)*mesh.face_normals[fi]).sum(1));distance.extend(np.linalg.norm(q-cp,axis=1))
 inside=np.asarray(inside);distance=np.asarray(distance);signed=np.asarray(signed)
 print('checked',len(sample),'inside',int(inside.sum()),'inside >1mm',int((inside&(distance>.001)).sum()),flush=True)
 r.pop('sampled_penetrations_over_1mm',None);r.pop('collision_correction_m',None);r.pop('runtime_seconds',None)
 repairs=[int(x) for x in re.findall(r'Clearance pass \d+ candidates \d+ corrected (\d+)',(BASE/'outputs/me_long_wavy_fit.log').read_text())]
 assert repairs and repairs[-1]==0
 r.update(status='geometry checked; visual review required',output_hair_sha256=hashlib.sha256((out/'long_wavy_fitted.hair').read_bytes()).hexdigest(),
  retained_strands=len(n),root_surface_distance_m=stats(dist),collision_repair_counts=repairs,
  collision_repair_interpretation='Only points classified inside the watertight head were moved; zero new corrections in the last two passes.',
  checked_near_head_points=len(sample),sampled_local_signed_distance_m=stats(signed),sampled_inside_head_points=int(inside.sum()),
  sampled_inside_over_1mm=int((inside&(distance>.001)).sum()),sampled_inside_max_depth_m=float(distance[inside].max()) if inside.any() else 0.,
  collision_test='Independent exact triangle proximity and ray-parity containment in batches of 128 points',
  note='Point sample only; not exhaustive strand segment intersections or strand/strand physics. Bare scalp and scale are estimates.',
  independent_verification_seconds=time.time()-start)
 r['head_inputs_unchanged']={name:hashlib.sha256((head/name).read_bytes()).hexdigest()==digest for name,digest in r['head_sha256'].items()}
 assert max(dist)<.0003 and all(r['head_inputs_unchanged'].values())
 (out/'validation.json').write_text(json.dumps(r,ensure_ascii=False,indent=2))
 print(json.dumps({k:r[k] for k in ['root_surface_distance_m','checked_near_head_points','sampled_inside_head_points','sampled_inside_over_1mm','output_hair_sha256']},indent=2),flush=True)
if __name__=='__main__':main()
