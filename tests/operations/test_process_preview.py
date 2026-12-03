import numpy as np

from hair_ops import io
from hair_ops.pipeline import apply_plan
from hair_ops.preview import build_process_preview
from conftest import make_plan


def arrays(folder):
    descriptor=io.read_json(folder/'preview.json');raw=(folder/'preview.bin').read_bytes()
    values={name:np.frombuffer(raw,field['dtype'],count=int(np.prod(field['shape'])),offset=field['byte_offset']).reshape(field['shape'])
            for name,field in descriptor['arrays'].items()}
    return descriptor,values


def test_early_process_preview_matches_complete_asset_on_the_same_original_ids(asset):
    plan=make_plan({'id':'cut','type':'cut_length','length_mm':180,'selection':{'strand_ids':[0,1,3,6]}},
                   {'id':'curl','type':'perm','rod_diameter_mm':24,'time_s':900,'selection':{'regions':['back']}})
    preview=asset['root']/'preview';final=asset['root']/'final'
    build_process_preview(asset['config'],plan,preview,root=asset['root'],preview_strands=3)
    apply_plan(asset['config'],plan,final,root=asset['root'],preview_strands=3)
    d,a=arrays(preview);fd,b=arrays(final)
    assert np.array_equal(a['strand_ids'],b['strand_ids'])
    assert len(d['stages'])==len(fd['stages'])==3
    for p,q in zip(d['stages'],fd['stages']):
        for key in ['current','rest','offsets']:assert np.allclose(a[p[key]],b[q[key]],atol=1e-9)
    assert not (preview/'current.hair').exists() and not (preview/'verification.json').exists()


def test_preview_does_not_silently_drop_invalid_original_ids(asset):
    import pytest
    plan=make_plan({'id':'bad','type':'cut_length','length_mm':100,'selection':{'strand_ids':[999]}})
    with pytest.raises(ValueError):build_process_preview(asset['config'],plan,asset['root']/'bad',root=asset['root'])
