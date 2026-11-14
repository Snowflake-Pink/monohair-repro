"""Fit the CC BY-NC big_wavy1 wig to an unchanged personal head.

This is hairstyle transfer, NOT reconstruction of the user's actual hair.
Native coordinates: metres, Y up, +Z anterior. External file-based adapter only.
"""
import argparse, hashlib, json, sys, time
from pathlib import Path
import numpy as np
import trimesh
from scipy.spatial import cKDTree
from trimesh.triangles import closest_point, points_to_barycentric

BASE=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(BASE))
from geometry import read_obj, fit_similarity, transform_points, vertex_normals
from anatomical_surface import TriangleSurface
from check_hair_contact import read_monohair, write_monohair


def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def stats(x):
 x=np.asarray(x)
 return {k:float(np.quantile(x,q)) for k,q in [('min',0),('median',.5),('p95',.95),('max',1)]}

class FastSurface:
 """Nearest of 16 centroid candidates; final verification uses exact R-tree queries."""
 def __init__(self,v,f,n=None):
  self.tri=v[f];self.tree=cKDTree(self.tri.mean(1));self.n=vertex_normals(v,f) if n is None else n;self.f=f
 def nearest(self,p):
  output=[];ids=[];barys=[]
  for start in range(0,len(p),2048):
   q=p[start:start+2048];_,ix=self.tree.query(q,k=16)
   cp=closest_point(self.tri[ix].reshape(-1,3,3)*1000,np.repeat(q,16,axis=0)*1000).reshape(-1,16,3)/1000
   j=np.argmin(((cp-q[:,None])**2).sum(2),axis=1);rows=np.arange(len(q));out=cp[rows,j];fi=ix[rows,j]
   bary=points_to_barycentric(self.tri[fi]*1000,out*1000)
   output.append(out);ids.append(fi);barys.append(bary)
  return np.concatenate(output),np.concatenate(ids),np.concatenate(barys)
 def normals(self,fi,bary):
  n=(self.n[self.f[fi]]*bary[...,None]).sum(1);return n/np.maximum(np.linalg.norm(n,axis=1,keepdims=True),1e-12)


def registration(raw):
 seed_path=BASE/'assets/registration_seed.json'
 if seed_path.is_file():
  seed=json.loads(seed_path.read_text())
  if sha(raw/'bust_long_tsfm.obj')!=seed['source_bust_sha256'] or sha(BASE/'outputs/me_anatomical_head/head.obj')!=seed['head_sha256']['head.obj']:
   raise ValueError('Recorded registration only applies to the bundled head and wig; register changed inputs first')
  return np.asarray(seed['global_wig_to_head'],float),seed['initial_registration']
 sv,sf,*_=read_obj(raw/'bust_long_tsfm.obj');tv,tf,*_=read_obj(BASE/'assets/head_template.obj')
 top=float(sv[:,1].max());sv=sv[sv[:,1]>top-.24];tree=cKDTree(sv)
 M=np.eye(4);M[:3,3]=[(sv[:,0].min()+sv[:,0].max())/2,top-tv[:,1].max(),0]
 x=transform_points(tv,M);upper=tv[:,1]>1.405
 for _ in range(65):
  d,ids=tree.query(x);valid=upper&(d<.025)
  delta,e=fit_similarity(x[valid],sv[ids[valid]]);x=transform_points(x,delta);M=delta@M
 T=np.load(BASE/'video_colmap/anatomical_work/template_fit.npz')['matrix']
 return T@np.linalg.inv(M),dict(template_to_wig=M.tolist(),template_to_person=T.tolist(),trimmed_icp_rmse_m=e,
                                note='approximate anatomical initialization; root surface fitting follows')


def run(raw,out):
 start=time.time();out.mkdir(parents=True,exist_ok=True)
 head=BASE/'outputs/me_anatomical_head'
 hashes={name:sha(head/name) for name in ['head.obj','scalp.obj','head_texture.png']}
 expected='8eb42eeaafaeb53a4c2e8448a1aa6eeb96b7582de6a5a79a769c5814666b1e23'
 assert sha(raw/'connected_strands.hair')==expected,'source hash mismatch'
 M,reg=registration(raw);print('Registration',reg['trimmed_icp_rmse_m'],flush=True)
 lengths,p=read_monohair(raw/'connected_strands.hair');off=np.r_[0,np.cumsum(lengths,dtype=np.int64)]
 sv,sf,*_=read_obj(raw/'scalp_tsfm.obj');source=TriangleSurface(sv,sf)
 roots=p[off[:-1]];tips=p[off[1:]-1]
 cp,_,_=source.nearest(roots);d=np.linalg.norm(cp-roots,axis=1)
 # Original fragments have no root. Do not manufacture roots for floating pieces.
 keep=d<=.008
 print('Rooted',int(keep.sum()),'of',len(keep),'source root distances',stats(d),flush=True)
 ids=np.flatnonzero(keep);counts=lengths[keep];point_keep=np.repeat(keep,lengths)
 p=transform_points(p[point_keep],M).astype(np.float32);off=np.r_[0,np.cumsum(counts,dtype=np.int64)]
 rid=np.repeat(np.arange(len(counts)),counts)
 hv,hf,*_=read_obj(head/'head.obj');scv,scf,*_=read_obj(head/'scalp.obj')
 mapping=np.load(head/'source_mapping.npz')
 pn=vertex_normals(mapping['physical_vertices'],mapping['physical_faces'])
 normals=pn[mapping['vertex_to_physical']]
 scalp_normals=normals[mapping['growth_head_vertex_ids']]
 target=TriangleSurface(scv,scf);roots=p[off[:-1]].copy()
 cp,fi,bary=target.nearest(roots)
 n=(scalp_normals[scf[fi]]*bary[...,None]).sum(1);n/=np.linalg.norm(n,axis=1,keepdims=True)
 target_roots=cp+n*.00015
 delta=target_roots-roots
 seg=np.linalg.norm(np.diff(p,axis=0),axis=1);seg[off[1:-1]-1]=0
 acc=np.r_[0,np.cumsum(seg,dtype=np.float64)];s=acc-acc[off[:-1]][rid]
 # Root adjustment decays smoothly over 12 cm, retaining distal wig curls.
 p+=delta[rid]*np.exp(-s/.12)[:,None]
 p[off[:-1]]=target_roots
 print('Root displacement',stats(np.linalg.norm(delta,axis=1)),flush=True)
 surface=FastSurface(hv,hf,normals);exact_head=TriangleSurface(hv,hf);head_mesh=trimesh.Trimesh(hv*1000,hf,process=False);lo=hv.min(0)-.004;hi=hv.max(0)+.004
 correction_total=np.zeros_like(p);repair_counts=[]
 for iteration in range(3):
  candidate_mask=np.all((p>=lo)&(p<=hi),axis=1);candidate_mask[off[:-1]]=False
  candidates=np.flatnonzero(candidate_mask);correction=np.zeros_like(p)
  for start2 in range(0,len(candidates),20000):
   ix=candidates[start2:start2+20000];near,face,b=surface.nearest(p[ix]);nn=surface.normals(face,b)
   signed=((p[ix]-near)*nn).sum(1)
   uncertain=signed<.0005
   if uncertain.any():
    ex,ef,eb=exact_head.nearest(p[ix[uncertain]])
    near[uncertain]=ex;face[uncertain]=ef;b[uncertain]=eb;nn[uncertain]=surface.normals(ef,eb)
    signed[uncertain]=((p[ix[uncertain]]-ex)*nn[uncertain]).sum(1)
   inside=np.zeros(len(ix),bool)
   potential=np.flatnonzero(signed<.0005)
   if len(potential):
    inside[potential]=head_mesh.contains(p[ix[potential]]*1000)
   # Use true containment to avoid false positives near the closed neck cap.
   out_normal=head_mesh.face_normals[face[inside]]
   correction[ix[inside]]=near[inside]+out_normal*.001-p[ix[inside]]
  correction[off[:-1]]=0
  active=np.linalg.norm(correction,axis=1)>0
  repair_counts.append(int(active.sum()))
  # Spread correction to neighbouring points of the SAME strand; no cross-root leakage.
  for _ in range(3):
   sm=correction.copy();same=rid[1:]==rid[:-1]
   sm[1:]+=np.where(same[:,None],correction[:-1],0)*.5
   sm[:-1]+=np.where(same[:,None],correction[1:],0)*.5
   sm/=(1+np.r_[0,same]*.5+np.r_[same,0]*.5)[:,None]
   correction=sm
  correction[off[:-1]]=0;p+=correction;correction_total+=correction;p[off[:-1]]=target_roots
  print('Clearance pass',iteration+1,'candidates',len(candidates),'corrected',repair_counts[-1],flush=True)
  if repair_counts[-1]==0:break
 assert np.isfinite(p).all()
 write_monohair(out/'long_wavy_fitted.hair',counts,p)
 np.savez_compressed(out/'registration.npz',source_strand_ids=ids,filtered_source_strand_ids=np.flatnonzero(~keep),
                     scalp_face_ids=fi,root_barycentric=bary,root_normal=n,root_displacement=delta,
                     global_wig_to_head=M,source_counts=lengths)
 # Independent exact-surface check on serialized roots and a stratified deterministic point sample.
 saved_counts,saved=read_monohair(out/'long_wavy_fitted.hair');assert np.array_equal(counts,saved_counts)
 rr=saved[off[:-1]];check,_,_=target.nearest(rr);rd=np.linalg.norm(rr-check,axis=1)
 rng=np.random.default_rng(20261112)
 sampled=np.unique(np.r_[rng.choice(len(p),min(45000,len(p)),replace=False),off[:-1][::17]+1])
 sample=saved[sampled];valid=np.all((sample>=lo)&(sample<=hi),axis=1);sample=sample[valid]
 exact=TriangleSurface(hv,hf);near,face,b=exact.nearest(sample);nn=surface.normals(face,b)
 signed=((sample-near)*head_mesh.face_normals[face]).sum(1)
 contained=np.concatenate([head_mesh.contains(sample[k:k+128]*1000) for k in range(0,len(sample),128)])
 report=dict(status='fitted; visual review required',source_url='https://huggingface.co/PincoLi/monohair-repro',
 source_revision='a401e37bb58f1455635038426fa31e7b511bdd44',source_case='big_wavy1',license='CC BY-NC 4.0',
 attribution='PincoLi/monohair-repro, MonoHair big_wavy1 reconstruction',
 personal_hair_reconstruction=False,description='Real reconstructed sample wig transplanted onto a personal scanned face + estimated head',
 units='metres',axes='Y up, +Z face',source_hair_sha256=expected,output_hair_sha256=sha(out/'long_wavy_fitted.hair'),
 source_strands=len(lengths),retained_strands=len(counts),filtered_by_root_distance=int((~keep).sum()),
 filter_interpretation='Root distance threshold rejects unrooted or poorly attached source fragments; not a ground-truth fragment classification',
 source_root_threshold_m=.008,global_wig_to_head=M.tolist(),initial_registration=reg,
 source_root_distance_m=stats(d),root_displacement_m=stats(np.linalg.norm(delta,axis=1)),
 root_surface_distance_m=stats(rd),collision_repair_counts=repair_counts,
 collision_correction_m=stats(np.linalg.norm(correction_total,axis=1)),
 checked_near_head_points=len(sample),sampled_local_signed_distance_m=stats(signed),
 sampled_signed_distance_candidates_over_1mm=int((signed<-.001).sum()),
 sampled_inside_head_points=int(contained.sum()),
 sampled_inside_over_1mm=int((contained&(np.linalg.norm(sample-near,axis=1)>.001)).sum()),
 collision_test='R-tree exact nearest surface + watertight ray-parity containment on sampled points',
 note='Point-sampled watertight containment; not exhaustive segment intersection or strand/strand physics. Bare scalp and scale are estimates.',
 head_inputs_unchanged={name:sha(head/name)==digest for name,digest in hashes.items()},head_sha256=hashes,
 runtime_seconds=time.time()-start)
 assert all(report['head_inputs_unchanged'].values())
 assert rd.max()<.0003
 (out/'validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
 (out/'README.md').write_text('# 本人头部 + 长卷发样例移植\n\n真实来源为 PincoLi/monohair-repro 的 big_wavy1 假发重建，CC BY-NC 4.0。不是本人实际头发重建。\n\n本人头部、脸部和照片纹理均未修改。以配套头模做初始配准，再将发根贴合本人估计头皮，平滑调整近根段并修正头部附近的穿插。过滤无根碎发，映射见 registration.npz；数值检查见 validation.json。发丝之间的碰撞及完整动力学未验收。\n\n重现：\n```bash\n'+sys.executable+' '+str(Path(__file__).resolve())+'\n```\n')
 print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)

if __name__=='__main__':
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--raw',type=Path,default=BASE/'assets/team_hair/big_wavy1');parser.add_argument('--out',type=Path,default=BASE/'outputs/me_long_wavy')
 a=parser.parse_args();run(a.raw,a.out)
