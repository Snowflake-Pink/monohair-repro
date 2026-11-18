"""Actual CPU COLMAP SfM on head-only image features, with resumable database."""
import argparse
import json
from pathlib import Path
import time
import numpy as np
import pycolmap

BASE=Path(__file__).resolve().parent


def main():
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['smoke','full']);args=p.parse_args()
    records=json.loads((BASE/'masked_frames.json').read_text())
    selected=([r for r in records if r['name'].startswith('v0_')][::2]
              if args.mode=='smoke' else records)
    names=[r['name'] for r in selected]
    output=BASE/('sfm_'+args.mode);output.mkdir(exist_ok=True)
    db=BASE/'head_features.db';started=time.monotonic()
    manifest={'status':'running','engine':'pycolmap '+pycolmap.__version__,'mode':args.mode,
              'images':len(names),'device':'CPU','head_masks':True,'image_names':names}
    dest=output/'manifest.json';dest.write_text(json.dumps(manifest,indent=2))
    reader=pycolmap.ImageReaderOptions();reader.mask_path=BASE/'masks'
    reader.camera_model='SIMPLE_RADIAL';reader.default_focal_length_factor=1.
    extract=pycolmap.FeatureExtractionOptions();extract.max_image_size=1600;extract.num_threads=4
    extract.sift.max_num_features=8192
    print('Extracting head features for',len(names),'images',flush=True)
    pycolmap.extract_features(db,BASE/'images',image_names=names,camera_mode=pycolmap.CameraMode.SINGLE,
        reader_options=reader,extraction_options=extract,device=pycolmap.Device.cpu)
    match=pycolmap.FeatureMatchingOptions();match.num_threads=4;match.guided_matching=True
    if args.mode=='smoke':
        pycolmap.match_exhaustive(db,matching_options=match,device=pycolmap.Device.cpu)
    else:
        pairs=set();groups={prefix:[n for n in names if n.startswith(prefix)] for prefix in ['v0_','v1_','v2_']}
        for group in groups.values():
            for i,a in enumerate(group):
                for delta in range(1,9):
                    b=group[(i+delta)%len(group)]
                    if a!=b:pairs.add(tuple(sorted([a,b])))
        gs=list(groups.values())
        # Broad cross-ring bridges do not assume constant orbit speed or pose.
        for i in range(3):
            for j in range(i+1,3):
                for a in gs[i][::3]:
                    for b in gs[j][::3]:pairs.add(tuple(sorted([a,b])))
        file=output/'pairs.txt';file.write_text(''.join(a+' '+b+'\n' for a,b in sorted(pairs)))
        options=pycolmap.ImportedPairingOptions();options.match_list_path=file
        pycolmap.match_image_pairs(db,matching_options=match,pairing_options=options,device=pycolmap.Device.cpu)
    opts=pycolmap.IncrementalPipelineOptions();opts.num_threads=4;opts.random_seed=42
    opts.image_names=names;opts.min_model_size=8;opts.max_num_models=4
    opts.mapper.init_min_num_inliers=50;opts.mapper.abs_pose_min_num_inliers=25
    opts.ba_local_max_num_iterations=25;opts.ba_global_max_num_iterations=50
    opts.ba_global_max_refinements=2;opts.max_runtime_seconds=900
    print('Recovering cameras and head points',flush=True)
    models=pycolmap.incremental_mapping(db,BASE/'images',output,options=opts)
    stats=[]
    for model_id,model in models.items():
        model.export_PLY(output/f'model_{model_id}.ply')
        stat={'model_id':model_id,'registered_images':model.num_reg_images(),'points':model.num_points3D(),
              'reprojection_error_px':model.compute_mean_reprojection_error(),
              'mean_track_length':model.compute_mean_track_length()}
        stats.append(stat);print(stat,flush=True)
    manifest.update(status='sfm_exported' if stats else 'no_model',models=stats,seconds=time.monotonic()-started)
    dest.write_text(json.dumps(manifest,indent=2))
    if not stats:raise RuntimeError('COLMAP could not form a consistent head model')


if __name__=='__main__':main()
