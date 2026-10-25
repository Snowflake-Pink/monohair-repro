import numpy as np
import pytest

from hair_ops.geometry import arclength, curvature_fields, helix_parameters, perm_batch, truncate_pair, unit
from hair_ops.operators import lifted_directions, setting_amount, stable_random


@pytest.mark.parametrize("pitch,hand", [(0,1),(6,1),(6,-1),(25,1)])
def test_rod_limits_preserve_length_and_recover_analytic_curvature_torsion(pitch,hand):
    ds=.0003
    p=np.column_stack((np.zeros(1001),np.zeros(1001),np.arange(1001)*ds))
    k,t=helix_parameters(24,pitch,hand)
    q=perm_batch([p],[[1,0,0]],curvature=k,torsion=t,amount=1,transition_m=0)[0]
    lengths, curvature, torsion, valid=curvature_fields(q,np.array([0,len(q)]))
    assert np.max(np.abs(lengths[:-1]-ds))<1e-12
    assert np.array_equal(q[:2],p[:2])
    assert np.median(curvature[3:-3])==pytest.approx(k,rel=.001)
    assert np.median(torsion[3:-3])==pytest.approx(t,rel=.002,abs=1e-8)


def test_zero_setting_is_exact_identity_and_batch_is_independent():
    rng=np.random.default_rng(6)
    curves=[np.cumsum(rng.normal(size=(n,3))*.001,axis=0) for n in [4,19,37]]
    result=perm_batch(curves,np.tile([1,0,0],(3,1)),curvature=50,torsion=5,amount=0,transition_m=.01)
    assert all(np.array_equal(a,b) for a,b in zip(curves,result))
    batch=perm_batch(curves,np.tile([1,0,0],(3,1)),curvature=50,torsion=5,amount=.7,transition_m=.01)
    for p,q in zip(curves,batch):
        single=perm_batch([p],[[1,0,0]],curvature=50,torsion=5,amount=.7,transition_m=.01)[0]
        assert np.allclose(q,single,atol=1e-14)
        assert np.allclose(np.linalg.norm(np.diff(p,axis=0),axis=1),np.linalg.norm(np.diff(q,axis=0),axis=1),atol=1e-13)


@pytest.mark.parametrize("elevation,expected",[(0,[0,0,-1]),(90,[1,0,0]),(180,[0,0,1])])
def test_elevation_convention(elevation,expected):
    result=lifted_directions([[1,0,0]],elevation,0)[0]
    assert np.allclose(result,expected,atol=1e-12)


def test_overdirection_turns_within_scalp_tangent_plane():
    result=lifted_directions([[1,0,0]],0,90)[0]
    assert np.allclose(result,[0,1,0],atol=1e-12)
    assert np.isfinite(lifted_directions([[0,0,1]],0,30)).all()


def test_setting_endpoints_time_washes_and_empirical_loss():
    assert setting_amount(0)==0
    assert setting_amount(1e6,tau_set_s=600,max_setting=.85)==pytest.approx(.85)
    assert setting_amount(100,washes=3)<setting_amount(100,washes=0)
    assert setting_amount(100,springback_fraction=.2)==pytest.approx(setting_amount(100)*.8)


def test_randomness_is_original_id_based():
    ids=np.array([1,13,9,20])
    assert np.array_equal(stable_random(ids,7),stable_random(np.arange(30),7)[ids])
    assert not np.array_equal(stable_random(ids,7),stable_random(ids,8))


def test_truncate_uses_material_arc_and_interpolates_both_states():
    current=np.array([[0.,0,0],[0,0,1],[1,0,1]])
    rest=np.array([[0.,0,0],[1,0,0],[1,1,0]])
    c,r,s=truncate_pair(current,rest,np.array([0.,1,2]),1.5)
    assert np.array_equal(c[-1],[.5,0,1])
    assert np.array_equal(r[-1],[1,.5,0])
    assert s[-1]==1.5


def test_curvature_does_not_join_independent_strands_or_emit_nan_at_duplicates():
    points=np.array([[0,0,0],[0,0,1],[0,0,1],[100,0,0],[100,0,1]],float)
    lengths,k,t,valid=curvature_fields(points,np.array([0,3,5]))
    assert lengths[2]==0 and lengths[-1]==0
    assert np.isfinite(k).all() and np.isfinite(t).all()
    assert np.max(k)==0


def test_exact_reversal_marks_curvature_as_undefined():
    p=np.array([[0.,0,0],[1.,0,0],[0.,0,0]])
    lengths,k,t,valid,curvature_valid=curvature_fields(p,np.array([0,3]),return_valid=True)
    assert not curvature_valid.any() and np.isfinite(k).all()
