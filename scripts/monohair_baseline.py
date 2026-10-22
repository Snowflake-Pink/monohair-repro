"""Run-to-run baseline: compare the authors' two released big_wavy1 results (full vs full1) and ours vs each."""
import json
import sys
sys.path.insert(0, '/data/src/monohair_scripts')
import monohair_viz as v

root = '/data/datasets/monohair/cases/big_wavy1/output'
h = {'ours': v.load_hair(f'{root}/10-16/full/connected_strands.hair'),
     'authors_full': v.load_hair(f'{root}_authors/10-16/full/connected_strands.hair'),
     'authors_full1': v.load_hair(f'{root}_authors/10-16/full1/connected_strands.hair')}
res = {k: {'strands': int(len(o) - 1), 'points': int(len(p))} for k, (p, o) in h.items()}
for a, b in [('authors_full1', 'authors_full'), ('ours', 'authors_full'), ('ours', 'authors_full1')]:
    res[f'{a}_vs_{b}'] = v.compare(h[a], h[b])
json.dump(res, open('/data/datasets/monohair/report/baseline_big_wavy1.json', 'w'), indent=1)
print(json.dumps(res, indent=1))
