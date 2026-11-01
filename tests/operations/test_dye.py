import copy
import numpy as np
import pytest

from hair_ops import io
from hair_ops.appearance import hex_to_linear
from hair_ops.model import load_asset, select
from hair_ops.operators import execute
from hair_ops.pipeline import apply_plan, verify_bundle
from hair_ops.plan import validate_plan
from hair_ops.preview import build_process_preview
from conftest import make_plan


@pytest.mark.parametrize('operation', [
    {'color':'#fff'}, {'color':'red'}, {'color':'#gg2233'}, {'color':True},
    {'color':'#ffffff','strength':-0.1}, {'color':'#ffffff','strength':1.1},
    {'color':'#ffffff','strength':True}, {'color':'#ffffff','strength':float('nan')},
])
def test_invalid_dye_rejected(operation):
    with pytest.raises(ValueError):validate_plan(make_plan({'id':'dye','type':'dye',**operation}))


def test_brush_dye_changes_only_selected_colors_and_no_geometry(asset):
    state=load_asset(asset['config'],asset['root'])
    before=[q.copy() for q in state.current];rest=[q.copy() for q in state.rest]
    colors=state.colors_linear.copy()
    center=state.roots[0]*1000
    selection={'root_brush':[{'mode':'add','center_mm':center.tolist(),'radius_mm':3}]}
    selected=select(state,selection)
    result=execute(state,{'id':'color','type':'dye','color':'#e477a9','strength':.5,'selection':selection},asset['root'])
    assert result['changed_strands']==selected.sum()==1
    np.testing.assert_array_equal(state.colors_linear[~selected],colors[~selected])
    np.testing.assert_allclose(state.colors_linear[selected],(colors[selected]+hex_to_linear('#e477a9'))/2)
    for old,new,old_rest,new_rest in zip(before,state.current,rest,state.rest):
        np.testing.assert_array_equal(old,new);np.testing.assert_array_equal(old_rest,new_rest)
    # Recoloring, zero intensity and an explicitly cleared brush are distinct.
    execute(state,{'id':'d','type':'dye','color':'#ffffff','selection':selection},asset['root'])
    assert execute(state,{'id':'d','type':'dye','color':'#ffffff','selection':selection},asset['root'])['changed_strands']==0
    assert execute(state,{'id':'d','type':'dye','color':'#000000','strength':0},asset['root'])['changed_strands']==0
    assert execute(state,{'id':'d','type':'dye','color':'#000000','selection':{'root_brush':[]}},asset['root'])['changed_strands']==0


def test_ordered_dyes_cut_and_perm_keep_original_strand_colors(asset):
    state=load_asset(asset['config'],asset['root']);baseline=state.colors_linear.copy()
    execute(state,{'id':'a','type':'dye','color':'#ff0000','selection':{'strand_ids':[0,1]}},asset['root'])
    execute(state,{'id':'b','type':'dye','color':'#0000ff','strength':.5,'selection':{'strand_ids':[1]}},asset['root'])
    colors=state.colors_linear.copy()
    np.testing.assert_array_equal(colors[0],[1,0,0]);np.testing.assert_array_equal(colors[1],[.5,0,.5])
    np.testing.assert_array_equal(colors[2:],baseline[2:])
    execute(state,{'id':'cut','type':'cut_length','length_mm':150},asset['root'])
    execute(state,{'id':'perm','type':'perm','rod_diameter_mm':24,'time_s':900},asset['root'])
    np.testing.assert_array_equal(state.colors_linear,colors)


def test_full_and_sampled_color_handover_survive_serialization(asset):
    plan=make_plan({'id':'dye','type':'dye','color':'#55b8db','selection':{'strand_ids':[0,2,4]}},
                   {'id':'trim','type':'cut_length','length_mm':180})
    full=asset['root']/'full';preview=asset['root']/'sample'
    apply_plan(asset['config'],plan,full,root=asset['root'])
    build_process_preview(asset['config'],copy.deepcopy(plan),preview,root=asset['root'],preview_strands=5)
    assert verify_bundle(full,root=asset['root'])['passed']
    with np.load(full/'strand_colors.npz') as data:rgb=data['colors_linear_rgb'];np.testing.assert_array_equal(data['strand_ids'],np.arange(len(rgb)))
    for folder in [full,preview]:
        descriptor=io.read_json(folder/'preview.json');raw=(folder/'preview.bin').read_bytes()
        def array(name):
            spec=descriptor['arrays'][name]
            return np.frombuffer(raw,spec['dtype'],offset=spec['byte_offset'],count=int(np.prod(spec['shape']))).reshape(spec['shape'])
        ids=array('strand_ids')
        np.testing.assert_array_equal(array(descriptor['stages'][-1]['colors']),rgb[ids])
        np.testing.assert_array_equal(array(descriptor['stages'][1]['colors']),array(descriptor['stages'][2]['colors']))
    # The independent verifier also checks RGB ranges after hashes are updated.
    rgb[0]=[2,0,0];np.savez_compressed(full/'strand_colors.npz',strand_ids=np.arange(len(rgb)),colors_linear_rgb=rgb)
    manifest=io.read_json(full/'manifest.json');manifest['files']['strand_colors.npz']={'sha256':io.digest(full/'strand_colors.npz'),'bytes':(full/'strand_colors.npz').stat().st_size};io.save_json(full/'manifest.json',manifest)
    assert not verify_bundle(full,root=asset['root'])['passed']


def test_saved_cut_perm_dye_is_one_bundle_with_all_intermediate_stages(asset):
    plan=make_plan({'id':'cut','type':'cut_length','length_mm':180},
                   {'id':'perm','type':'perm','rod_diameter_mm':24,'time_s':900},
                   {'id':'dye','type':'dye','color':'#55b8db','selection':{'strand_ids':[0,2]}})
    folder=asset['root']/'complete-workflow'
    manifest=apply_plan(asset['config'],plan,folder,root=asset['root'])
    assert [op['type'] for op in manifest['operations']]==['cut_length','perm','dye']
    assert io.read_json(folder/'plan.json')==plan
    assert verify_bundle(folder,root=asset['root'])['passed']
    descriptor=io.read_json(folder/'preview.json');assert len(descriptor['stages'])==4
    assert [stage['label'] for stage in descriptor['stages']]==['Original','cut','perm','dye']
    raw=(folder/'preview.bin').read_bytes()
    def array(name):
        spec=descriptor['arrays'][name]
        return np.frombuffer(raw,spec['dtype'],offset=spec['byte_offset'],count=int(np.prod(spec['shape']))).reshape(spec['shape'])
    stages=descriptor['stages']
    np.testing.assert_array_equal(array(stages[2]['rest']),array(stages[3]['rest']))
    assert not np.array_equal(array(stages[1]['rest']),array(stages[2]['rest']))
    assert not np.array_equal(array(stages[2]['colors']),array(stages[3]['colors']))
