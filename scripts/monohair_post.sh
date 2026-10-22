#!/usr/bin/env bash
# After the H100 jobs: render ours vs authors for each case, compute agreement, export the web bundle,
# and summarize GPU usage. Output: /data/datasets/monohair/report/<case>/ and report/gpu_stats.txt
set -euo pipefail
DEBIAN_FRONTEND=noninteractive dpkg -i /data/envs/monohair-debs/*.deb > /dev/null 2>&1 || true   # pod overlay resets on restart
cd /data/src/MonoHair
PY=/data/envs/monohair/bin/python
OUT=/data/datasets/monohair/report
mkdir -p $OUT
declare -A COLOR=([big_wavy1]=0.62,0.44,0.20 [short_curly1]=0.36,0.24,0.14)
pids=()
for c in ${CASES:-big_wavy1 short_curly1}; do
  PYTHONUNBUFFERED=1 $PY /data/src/monohair_scripts/monohair_viz.py --case_root data/$c \
    --hair ours=data/$c/output/10-16/full/connected_strands.hair \
    --hair authors=data/$c/output_authors/10-16/full/connected_strands.hair \
    --out $OUT/$c --yaws 0,90,180,315 --hair_color ${COLOR[$c]} > $OUT/viz_$c.log 2>&1 &
  pids+=($!)
done
wait "${pids[@]}"
for c in ${CASES:-big_wavy1 short_curly1}; do tail -n 2 $OUT/viz_$c.log; done
$PY - <<'PY' > $OUT/gpu_stats.txt
import glob, csv
for f in sorted(glob.glob('/data/inbox/monohair_gpu_*.csv')):
    rows = [r for r in csv.reader(open(f)) if len(r) == 3]
    if len(rows) < 3: continue
    util = [float(r[1].strip().rstrip(' %')) for r in rows]
    mem = [float(r[2].strip().split()[0]) for r in rows]
    busy = [u for u in util if u > 0]
    print(f"{f} samples={len(rows)} start={rows[0][0].strip()} end={rows[-1][0].strip()} "
          f"util_mean_all={sum(util)/len(util):.1f} util_mean_busy={sum(busy)/max(1,len(busy)):.1f} "
          f"frac_busy={len(busy)/len(util):.2f} mem_peak_MiB={max(mem):.0f}")
PY
cat $OUT/gpu_stats.txt
echo POST_DONE
