#!/bin/bash
# A small two-pass H.264 copy of a rendered frame sequence, for attaching to a page or a message.
#   bash examples/film/encode_web.sh <frames dir with %05d.jpg> <out.mp4> [height: 540] [kbit/s: 480] [ffmpeg]
# 207 s at 540p and 480 kbit/s is about 14 MB. ffmpeg defaults to the one imageio-ffmpeg ships (pip install -e '.[film]').
set -e
frames=$1; out=$2; height=${3-540}; rate=${4-480}
ff=${5-$(python -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())")}
log=$(mktemp -d)/pass
common=(-y -loglevel error -framerate 30 -i "$frames/%05d.jpg" -vf "scale=-2:$height:flags=lanczos" -c:v libx264 -preset slow -b:v "${rate}k")
"$ff" "${common[@]}" -pass 1 -passlogfile "$log" -an -f null /dev/null
"$ff" "${common[@]}" -maxrate "$((rate * 2))k" -bufsize "$((rate * 4))k" -pass 2 -passlogfile "$log" -pix_fmt yuv420p -movflags +faststart "$out"
rm -rf "$(dirname "$log")"
