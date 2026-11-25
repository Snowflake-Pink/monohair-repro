import numpy as np
import pytest


def test_smoothing_is_local_capped_and_keeps_connectivity():
    from hair_ops.head_adjust import deform
    import trimesh
    m=trimesh.creation.icosphere(subdivisions=2,radius=.1)
    v=np.asarray(m.vertices).copy();v[0]*=1.08
    weights=np.clip((v[:,2]-.02)/.04,0,1)
    out=deform(v,m.faces,weights,kind='smooth',strength=1,amount_mm=2)
    assert np.array_equal(out[weights==0],v[weights==0])
    assert np.linalg.norm(out-v,axis=1).max()<=.00200001
    assert np.any(out!=v)
    assert trimesh.Trimesh(out,m.faces,process=False).is_watertight


def test_texture_paint_never_changes_pixels_outside_weighted_triangle():
    from hair_ops.head_adjust import paint_field
    image=np.full((64,64,3),100,np.uint8)
    uv=np.array([[.1,.1],[.4,.1],[.1,.4]])
    result,mask=paint_field(image,np.array([[0,1,2]]),uv,np.ones(3),np.tile([180,130,110],(3,1)),.5)
    assert mask.any() and np.any(result!=image)
    assert np.array_equal(result[mask==0],image[mask==0])
    assert np.array_equal(result[:20],image[:20])


def test_review_operation_rejects_nonfinite_or_unsupported_adjustments():
    from hair_ops.head_review import operation
    for op in [{'type':'smooth','region':'nose','strength':float('nan')}, {'type':'offset','region':'nose','amount_mm':3}, {'type':'scalp_blend','region':'nose'}]:
        with pytest.raises(ValueError):operation(op)


def test_observed_frame_alignment_rejects_incompatible_faces():
    from hair_ops.head_texture import alignment
    rng=np.random.default_rng(8);points=rng.normal(size=(68,2))*20+[200,200]
    points[36:42]=[-30,0]+np.array([200,200]);points[42:48]=[30,0]+np.array([200,200])
    target=points*1.4+[50,-20]
    matrix,error=alignment(points,target)
    assert error<.001
    assert np.allclose(np.c_[points,np.ones(len(points))]@matrix.T,target,atol=1e-3)
    with pytest.raises(ValueError):alignment(points,rng.normal(size=(68,2))*100)
