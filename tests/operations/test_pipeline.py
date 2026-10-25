from copy import deepcopy
import json
import subprocess
import sys

import numpy as np
import pytest

from hair_ops import io
from hair_ops.model import load_asset,select
from hair_ops.operators import execute
from hair_ops.pipeline import apply_plan,verify_bundle
from hair_ops.plan import validate_plan
from conftest import make_plan


def test_cut_then_perm_has_unchanged_observed_pose_and_changed_rest(asset):
    plan=make_plan({'id':'cut','type':'cut_length','length_mm':180},
                   {'id':'tips','type':'perm','rod_diameter_mm':24,'time_s':1200,'zone':{'from_tip_mm':60}})
    before=io.digest(asset['directory']/'source.hair')
    result=apply_plan(asset['config'],plan,asset['root']/'result',root=asset['root'])
    assert result['status']=='ready' and result['operations'][0]['changed_strands']==8
    assert result['operations'][1]['changed_strands']==8
    assert io.digest(asset['directory']/'source.hair')==before
    assert verify_bundle(asset['root']/'result',asset_config=asset['config'],root=asset['root'])['passed']
    current,off=io.read_hair(asset['root']/'result/current.hair');rest,ro=io.read_hair(asset['root']/'result/rest.hair')
    assert np.array_equal(off,ro) and not np.array_equal(current,rest)
    for i in range(8):
        assert np.array_equal(current[off[i]],rest[off[i]])
        assert np.all(current[off[i]:off[i+1],0]==current[off[i],0])
    assert off[-1]==len(current)


def test_multiple_cuts_are_cumulative_and_cannot_regrow(asset):
    plan=make_plan({'id':'first','type':'cut_length','length_mm':180},
                   {'id':'longer','type':'cut_length','length_mm':250},
                   {'id':'shorter','type':'cut_length','length_mm':100})
    result=apply_plan(asset['config'],plan,asset['root']/'result',root=asset['root'])
    assert [r['changed_strands'] for r in result['operations']]==[8,0,8]
    with np.load(asset['root']/'result/length_map.npz') as d:
        assert np.allclose(d['keep_lengths_m'][:8],.1)


def test_root_sectors_fixed_after_perming_and_selection_excludes_other_regions(asset):
    state=load_asset(asset['config'],asset['root']); labels=state.labels.copy()
    selection={'regions':['back']}; mask=select(state,selection)
    before=[q.copy() for q in state.current]
    execute(state,{'id':'cut','type':'cut_length','length_mm':100,'selection':selection},asset['root'])
    for i in np.flatnonzero(~mask): assert np.array_equal(state.current[i],before[i])
    execute(state,{'id':'curl','type':'perm','rod_diameter_mm':24,'time_s':900,'selection':selection},asset['root'])
    assert np.array_equal(state.labels,labels)
    for i in np.flatnonzero(~mask): assert np.array_equal(state.rest[i],before[i])


def test_lifted_plane_matches_ray_intersection(asset):
    state=load_asset(asset['config'],asset['root'])
    state.root_normals[:]=[1,0,0]
    original=state.lengths()
    execute(state,{'id':'lift','type':'cut_lifted','elevation_deg':90,'guide':{'type':'plane','point_mm':[200,0,0],'normal':[1,0,0]}},asset['root'])
    assert np.allclose(state.lengths()[:8],.2-state.roots[:8,0])
    assert np.all(state.lengths()<=original+1e-10)


def test_stationary_guide_gathers_to_one_world_point(asset):
    state=load_asset(asset['config'],asset['root']);point=np.array([0.,0.,.4])
    execute(state,{'id':'guide','type':'cut_lifted','guide':{'type':'stationary','point_mm':(point*1000).tolist()}},asset['root'])
    assert np.allclose(state.lengths()[:8],np.linalg.norm(point-state.roots[:8],axis=1))


def test_minimum_length_protects_instead_of_cutting_to_minimum(asset):
    state=load_asset(asset['config'],asset['root']);before=[q.copy() for q in state.current]
    report=execute(state,{'id':'protect','type':'cut_length','length_mm':10,'min_keep_length_mm':30},asset['root'])
    assert report['changed_strands']==0 and report['protected']>=8
    assert all(np.array_equal(q,p) for q,p in zip(state.current,before))


def test_thinning_is_reproducible_and_bounded(asset):
    op={'id':'thin','type':'thin','probability':1,'keep_fraction_range':[.5,.75],'seed':7}
    a,b=load_asset(asset['config'],asset['root']),load_asset(asset['config'],asset['root'])
    before=a.lengths();execute(a,op,asset['root']);execute(b,op,asset['root'])
    assert all(np.array_equal(q,p) for q,p in zip(a.current,b.current))
    assert np.all(a.lengths()[:8]>=before[:8]*.5) and np.all(a.lengths()[:8]<=before[:8]*.75)


def test_middle_perm_rigidly_transports_tail_without_stretching(asset):
    state=load_asset(asset['config'],asset['root']);before=state.rest[0].copy()
    execute(state,{'id':'mid','type':'perm','rod_diameter_mm':18,'time_s':1200,'zone':{'start_mm':100,'end_mm':180},'selection':{'strand_ids':[0]}},asset['root'])
    c,r=state.current[0],state.rest[0]
    assert np.allclose(np.linalg.norm(np.diff(c,axis=0),axis=1),np.linalg.norm(np.diff(r,axis=0),axis=1),atol=1e-10)
    assert not np.array_equal(r[-1],before[-1])


@pytest.mark.parametrize('damage',['current','rest','plan','npz'])
def test_file_tampering_is_rejected(asset,damage):
    folder=asset['root']/'result'
    apply_plan(asset['config'],make_plan({'id':'cut','type':'cut_length','length_mm':150}),folder,root=asset['root'])
    filename={'current':'current.hair','rest':'rest.hair','plan':'plan.json','npz':'rod_state.npz'}[damage]
    with (folder/filename).open('ab') as f:f.write(b'bad')
    assert not verify_bundle(folder,asset_config=asset['config'],root=asset['root'])['passed']


def test_output_cannot_overwrite_previous_bundle(asset):
    folder=asset['root']/'result';folder.mkdir();(folder/'keep').write_text('saved')
    with pytest.raises(FileExistsError):apply_plan(asset['config'],make_plan({'id':'cut','type':'cut_length','length_mm':100}),folder,root=asset['root'])
    assert (folder/'keep').read_text()=='saved'


@pytest.mark.parametrize('patch',[
    {'units':'m'}, {'schema_version':'2.0'}, {'extra':1},
    {'operations':[{'id':'x','type':'perm','rod_diameter_mm':0,'time_s':100}]},
    {'operations':[{'id':'x','type':'cut_length','length_mm':True}]},
    {'operations':[{'id':'x','type':'perm','rod_diameter_mm':24,'time_s':float('nan')}]},
    {'operations':[{'id':'x','type':'cut_length','length_mm':100,'selection':{'regions':['all','back']}}]},
    {'operations':[{'id':'x','type':'cut_lifted','guide':{'type':'plane','point_mm':[0,0,0],'normal':[0,0,0]}}]},
    {'operations':[{'id':'x','type':'perm','rod_diameter_mm':24,'time_s':100,'zone':{'start_fraction':.9,'end_fraction':.2}}]},
])
def test_invalid_plan_fails_before_execution(patch):
    plan=make_plan({'id':'cut','type':'cut_length','length_mm':100});plan.update(patch)
    with pytest.raises(ValueError):validate_plan(plan)


def test_length_map_uses_original_ids_and_requires_complete_selected_coverage(asset):
    state=load_asset(asset['config'],asset['root']);ids=np.arange(state.count)
    np.savez(asset['root']/'map.npz',strand_ids=ids,keep_length_m=np.full(len(ids),.15))
    execute(state,{'id':'map','type':'cut_length','length_map':'map.npz'},asset['root'])
    assert np.allclose(state.lengths()[:8],.15)
    np.savez(asset['root']/'bad.npz',strand_ids=np.array([0]),keep_length_m=np.array([.1]))
    with pytest.raises(ValueError,match='cover every'):execute(state,{'id':'map','type':'cut_length','length_map':'bad.npz'},asset['root'])


def test_regions_and_azimuth_share_the_same_original_scalp_center(asset):
    state=load_asset(asset['config'],asset['root'])
    assert np.array_equal(select(state,{'regions':['back']}), select(state,{'azimuth_deg':[45,135]}))


def test_zero_exposure_is_exact_identity_without_resampling(asset):
    state=load_asset(asset['config'],asset['root']);before=[q.copy() for q in state.current]
    report=execute(state,{'id':'noop','type':'perm','rod_diameter_mm':24,'time_s':0},asset['root'])
    assert report['changed_strands']==0
    assert all(np.array_equal(c,r) and np.array_equal(c,o) for c,r,o in zip(state.current,state.rest,before))


def test_failed_operation_never_publishes_a_ready_bundle(asset):
    folder=asset['root']/'failure'
    plan=make_plan({'id':'bad','type':'cut_length','length_mm':150,'selection':{'strand_ids':[9999]}})
    with pytest.raises(ValueError):apply_plan(asset['config'],plan,folder,root=asset['root'])
    assert io.read_json(folder/'manifest.json')['status']=='failed'
    assert not verify_bundle(folder)['passed']


def test_verifier_rejects_changed_source_mesh(asset):
    folder=asset['root']/'result'
    apply_plan(asset['config'],make_plan({'id':'cut','type':'cut_length','length_mm':150}),folder,root=asset['root'])
    with (asset['directory']/'scalp.obj').open('a') as f:f.write('# changed source\n')
    result=verify_bundle(folder,asset_config=asset['config'],root=asset['root'])
    assert not result['passed'] and not result['checks']['source_scalp_hash']


def test_sequence_perm_cut_then_perm_keeps_length_and_identity(asset):
    plan=make_plan({'id':'p1','type':'perm','rod_diameter_mm':24,'time_s':600},
                   {'id':'cut','type':'cut_length','length_mm':160},
                   {'id':'p2','type':'perm','rod_diameter_mm':18,'wrap':'spiral','pitch_mm':8,'time_s':900})
    folder=asset['root']/'sequence'
    result=apply_plan(asset['config'],plan,folder,root=asset['root'])
    assert result['total_strands']==11 and verify_bundle(folder,asset_config=asset['config'],root=asset['root'])['passed']


def test_calibration_rejects_unknown_parameter_injection(asset):
    io.save_json(asset['root']/'bad.json',{'schema_version':'1.0','model':'first_order_effective_curvature','parameters':{'tau_set_s':300,'arbitrary':1}})
    state=load_asset(asset['config'],asset['root'])
    with pytest.raises(ValueError,match='exactly'):
        execute(state,{'id':'p','type':'perm','rod_diameter_mm':24,'time_s':600,'calibration_file':'bad.json'},asset['root'])
