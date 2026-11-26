import numpy as np
from hair_ops.complete_hairstyle import correspondence, transfer_complete


def test_complete_transfer_preserves_ids_existing_fit_and_affine_fragments():
    source = np.array([[0,0,0],[0,0,1],[1,0,0],[1,0,1],
                       [0,1,0],[0,1,1],[.4,.4,.2],[.4,.4,.8]], dtype=np.float32)
    offsets = np.arange(0,9,2)
    retained = np.array([0,1,2])
    fitted = source[:6]*np.array([1.1,.9,1.2])+[.3,-.2,.4]
    mapping = correspondence(source, offsets, retained)
    output, report = transfer_complete(source, offsets, retained, fitted.astype(np.float32),
                                       np.arange(0,7,2), mapping)
    assert np.array_equal(output[:6], fitted.astype(np.float32))
    assert np.allclose(output[6:], source[6:]*[1.1,.9,1.2]+[.3,-.2,.4], atol=1e-6)
    assert len(output)==len(source)
    assert report['retained_strands']==3 and report['added_strands']==1
    assert report['retained_points_unchanged'] is True


def test_incompatible_fitted_strand_counts_are_rejected():
    import pytest
    p=np.array([[0,0,0],[0,0,1],[1,0,0],[1,0,1],[0,1,0],[0,1,1]],np.float32)
    off=np.array([0,2,4,6]);ids=np.array([0,1])
    mapping=correspondence(p,off,ids)
    with pytest.raises(ValueError,match='topology'):
        transfer_complete(p,off,ids,p[:3],np.array([0,2,3]),mapping)
