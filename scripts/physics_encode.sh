#!/usr/bin/env bash
# Encode the physics demo frames: 1080p master + 720p web copy, with a caption.
set -euo pipefail
cd /data/datasets/monohair/physics
n=$(ls final/*.png 2>/dev/null | wc -l)
[ "$n" -eq 300 ] || { echo "only $n/300 frames rendered"; exit 1; }
FONT=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf
printf '%s' 'MonoHair reconstruction with simple strand physics' > cap1.txt
printf '%s' 'elastic rods (70 um, E = 3 GPa)  ·  gravity  ·  head collision  ·  root support  ·  no hair-hair contact' > cap2.txt
VF="drawtext=fontfile=$FONT:textfile=cap1.txt:fontcolor=white:fontsize=30:x=48:y=h-96:alpha='min(1,t/0.8)',"
VF+="drawtext=fontfile=$FONT:textfile=cap2.txt:fontcolor=white@0.6:fontsize=21:x=48:y=h-56:alpha='min(1,t/0.8)'"
ffmpeg -loglevel error -y -framerate 24 -i final/%04d.png -vf "$VF" \
  -c:v libx264 -preset slow -crf 17 -pix_fmt yuv420p -movflags +faststart physics_demo_1080p.mp4
ffmpeg -loglevel error -y -i physics_demo_1080p.mp4 -vf scale=1280:-2 \
  -c:v libx264 -preset slow -crf 23 -pix_fmt yuv420p -movflags +faststart physics_demo_720p.mp4
ls -la physics_demo_*.mp4
echo ENCODE_DONE
