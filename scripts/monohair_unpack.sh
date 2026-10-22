#!/usr/bin/env bash
# Unpack the authors' Full/<case>.zip into /data/datasets/monohair/cases/<case> and move every file that
# PMVO / infer_inner / HairGrow would (re)generate out of the way, so our run cannot silently reuse them.
set -euo pipefail
case=$1
dst=/data/datasets/monohair/cases/$case
mkdir -p $dst
if [ ! -e $dst/.unpacked ]; then
  unzip -q -o /data/datasets/monohair/full_zips/$case.zip -d $dst -x 'colmap/images/*' 'colmap/video/*' 'colmap/colmap_text/*'
  touch $dst/.unpacked
fi
cd $dst
mkdir -p authors_bak/ours
[ -d output ] && [ ! -d output_authors ] && mv output output_authors
[ -d imgs ] && mv imgs authors_bak/imgs
for f in raw.npy voxels.dat Voxel_hair; do [ -e ours/$f ] && mv ours/$f authors_bak/ours/; done
# imgs/<view>/ mixes prepare_data outputs (origin.png, bust_hair_depth.png) with the four maps infer_inner renders;
# infer_inner's render_data does not create the view folders and cv2.imwrite fails silently, so put the
# prepare_data files back and leave the rendered ones for our run to regenerate.
for v in $(ls authors_bak/imgs); do mkdir -p imgs/$v && cp authors_bak/imgs/$v/origin.png authors_bak/imgs/$v/bust_hair_depth.png imgs/$v/; done
echo "UNPACKED $case"; du -sh $dst; ls $dst
