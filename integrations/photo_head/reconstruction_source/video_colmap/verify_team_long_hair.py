"""Check serialized fit, adapter identity and complete-asset dye ingestion."""
import sys,json,hashlib,time
from pathlib import Path
import numpy as np
BASE=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(BASE.parent/'monohair-repro'))
from hair_ops.model import load_asset
from hair_ops.operators import execute
from hair_ops.io import digest,read_hair,read_obj
from hair_ops.geometry import arclength

def main():
 root=BASE/'outputs/team_workbench';asset=root/'assets/me_long_wavy_sample/asset.json'
 cfg=json.loads(asset.read_text());before={k:digest(Path(cfg[k])) for k in ['hair_path','bust_path','scalp_path','bust_texture_path']}
 p,o=read_hair(cfg['hair_path']);v,f=read_obj(cfg['bust_path']);head_v,head_f=read_obj(BASE/'outputs/me_anatomical_head/head.obj')
 assert np.array_equal(f,head_f) and np.max(np.abs(v-head_v))<1e-10
 assert digest(cfg['bust_texture_path'])==digest(BASE/'outputs/me_anatomical_head/head_texture.png')
 start=time.time();state=load_asset(asset,root);assert state.count==len(o)-1
 colors=state.colors_linear.copy();originals=[q.copy() for q in state.current]
 report=execute(state,{'id':'full_asset_dye_check','type':'dye','color':'#593b30','strength':.25},root)
 assert len(report['changed_ids'])==state.count
 assert np.all(np.any(state.colors_linear!=colors,axis=1))
 assert all(np.array_equal(a,b) for a,b in zip(originals,state.current))
 cut=execute(state,{'id':'full_cut_check','type':'cut_length','length_mm':320,'min_keep_length_mm':10},root)
 assert all(np.array_equal(a[0],b[0]) for a,b in zip(originals,state.current))
 lengths=state.lengths();assert lengths.max()<=.320001
 eligible=np.flatnonzero(lengths>.140);selected=eligible[np.linspace(0,len(eligible)-1,min(64,len(eligible)),dtype=int)]
 pre_edges={i:np.linalg.norm(np.diff(state.current[i],axis=0),axis=1) for i in selected}
 perm=execute(state,{'id':'perm_check','type':'perm','rod_diameter_mm':36,'time_s':600,'root_protect_mm':20,'zone':{'from_tip_mm':80},'selection':{'strand_ids':selected.tolist()}},root)
 assert all(np.array_equal(a[0],b[0]) for a,b in zip(originals,state.current))
 assert all(np.isclose(pre_edges[i].sum(),np.linalg.norm(np.diff(state.current[i],axis=0),axis=1).sum(),atol=2e-6) for i in selected)
 assert all(before[k]==digest(cfg[k]) for k in before)
 result=dict(passed=True,asset_id=cfg['asset_id'],total_strands=state.count,total_points=len(p),
  full_asset_dye_operator_changed_strands=len(report['changed_ids']),
  full_asset_cut_operator_changed_strands=len(cut['changed_ids']),perm_checked_strands=len(selected),perm_changed_strands=len(perm['changed_ids']),
  roots_and_input_files_unchanged=True,
  head_geometry_identity_verified=True,photo_texture_identity_verified=True,
  execution='complete-asset cut and dye, perm on 64 selected eligible strands in memory; no full physical/rod-state export',elapsed_seconds=time.time()-start)
 (BASE/'outputs/me_long_wavy/workbench_validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
