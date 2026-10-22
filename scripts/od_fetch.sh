#!/usr/bin/env bash
# Resumable download of MonoHair example zips from the authors' public OneDrive share.
# Usage: od_fetch.sh OUT_DIR ITEM_ID[:NAME] ...   (refreshes the short-lived download URL each round)
set -u
OUT=$1; shift
ARIA=/share/home/wenyandongLab/ftpincoli5001/programs/aria2/bin/aria2c
PROXY=${https_proxy:-http://127.0.0.1:17895}
mkdir -p "$OUT"
SHARE=$(printf %s 'https://1drv.ms/f/s!AhfQmEHzY54Ya2gGaslXnM2IPCk?e=phk5me' | base64 -w0 | tr '/+' '_-' | tr -d '=')
meta() {  # item id -> "name size url"
  local tok
  tok=$(curl -sS --max-time 30 -X POST https://api-badgerp.svc.ms/v1.0/token -H 'Content-Type: application/json' \
        -d '{"appId":"5cbed6ac-a083-4e14-b191-b4ba07653de2"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])') || return 1
  # a fresh token only gets access to the items after it has redeemed the share link
  curl -sS --max-time 60 -o /dev/null "https://my.microsoftpersonalcontent.com/_api/v2.0/shares/u!$SHARE/driveitem" \
       -H "Authorization: Badger $tok" -H "Prefer: autoredeem"
  curl -sS --max-time 60 "https://my.microsoftpersonalcontent.com/_api/v2.0/drives/189E63F34198D017/items/$1?authkey=" \
       -H "Authorization: Badger $tok" -H "Prefer: autoredeem" |
    python3 -c 'import sys,json;d=json.load(sys.stdin);print(d["name"],d["size"],d["@content.downloadUrl"])'
}
for id in "$@"; do
  for round in $(seq 1 20); do
    read -r name size url < <(meta "$id") || { echo "[$id] meta failed, retry"; sleep 20; continue; }
    have=$(stat -c %s "$OUT/$name" 2>/dev/null || echo 0)
    if [ "$have" = "$size" ] && [ ! -e "$OUT/$name.aria2" ]; then echo "[$name] complete ($size bytes)"; break; fi
    echo "[$name] round $round: have $have / $size"
    timeout 45m "$ARIA" -c -x16 -s16 -k8M --all-proxy="$PROXY" --file-allocation=none \
      --summary-interval=60 --console-log-level=warn -d "$OUT" -o "$name" "$url"
  done
done
echo ALL_DONE
