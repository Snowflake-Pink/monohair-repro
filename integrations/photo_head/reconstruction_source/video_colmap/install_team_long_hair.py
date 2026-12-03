"""Install the externally fitted wig without modifying group repository code."""
import sys,json
from pathlib import Path
BASE=Path(__file__).resolve().parent.parent
REPO=BASE.parent/'monohair-repro'
sys.path.insert(0,str(REPO))
from hair_ops.import_head import import_head
from hair_ops.plan import validate_plan
from hair_ops.io import digest

def main():
 fit=BASE/'outputs/me_long_wavy';report=json.loads((fit/'validation.json').read_text())
 assert all(report['head_inputs_unchanged'].values())
 assert report['root_surface_distance_m']['max']<.0003
 root=BASE/'outputs/team_workbench';asset='me_long_wavy_sample';out=root/'assets'/asset
 if not out.exists():
  import_head(BASE/'outputs/me_anatomical_head',fit/'long_wavy_fitted.hair',out,
              asset_id=asset,hair_kind='reconstructed',hair_in_head_space=True)
 cfg=json.loads((out/'asset.json').read_text());cfg['base_color_hex']='#34251f'
 cfg['description']='本人头部 + big_wavy1 长卷发假发样例移植，非本人头发重建'
 cfg['head_adapter']['sources']['hair']['sha256']=digest(fit/'long_wavy_fitted.hair')
 cfg['head_adapter']['sample_wig_transplant']=True
 cfg['head_adapter']['personal_hair_reconstruction']=False
 cfg['head_adapter']['fitting_report']=str(fit/'validation.json')
 cfg['head_adapter']['source_hair']={'url':report['source_url'],'case':'big_wavy1','license':report['license'],
  'sha256':report['source_hair_sha256'],'attribution':report['attribution']}
 cfg['head_adapter']['source_provenance']['hair_integration']='big_wavy1 sample wig transplanted; see fitting_report'
 # This flag remains false: local contact sampling is not a complete physical acceptance test.
 cfg['head_adapter']['real_hair_contact_verified']=False
 (out/'asset.json').write_text(json.dumps(cfg,ensure_ascii=False,indent=2))
 plans={
  'me_long_wavy_demo':dict(schema_version='1.0',asset_id=asset,units='mm',coordinate_system='blender_z_up_centered_v1',
   operations=[dict(id='long_cut',type='cut_length',length_mm=320,min_keep_length_mm=10),
               dict(id='long_dye',type='dye',color='#593b30',strength=.55)]),
  'me_long_wavy_color_check':dict(schema_version='1.0',asset_id=asset,units='mm',coordinate_system='blender_z_up_centered_v1',
   operations=[dict(id='color_check',type='dye',color='#593b30',strength=.25)])}
 for name,plan in plans.items():
  validate_plan(plan)
  folder=root/'examples/operations' if name.endswith('_demo') else root/'checks'
  folder.mkdir(parents=True,exist_ok=True)
  (folder/f'{name}.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2))
 print(out/'asset.json')
if __name__=='__main__':main()
