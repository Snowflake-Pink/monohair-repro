"""Coordinate and identity protection must be derived from the current person."""
import numpy as np
import pytest
from integrations.photo_head.reconstruction_source.workbench_pipeline.scalp import anatomical_frame, protected_vertices


def landmarks():
    lm = np.zeros((68, 3)); lm[:, 1] = .12; lm[:, 2] = .08
    lm[36:42, 0] = -.0315; lm[42:48, 0] = .0315
    lm[30] = [0, .10, .11]; lm[8] = [0, .03, .07]
    lm[0] = [-.07, .09, .01]; lm[16] = [.07, .09, .01]
    lm[17:27, 1] = .15
    return lm


def test_anatomical_frame_follows_new_subject_instead_of_legacy_constants():
    lm = landmarks(); result = anatomical_frame(lm)
    shifted = lm*1.2+np.array([.04, -.02, .01]); second = anatomical_frame(shifted)
    assert second['scale'] == pytest.approx(result['scale']*1.2)
    assert second['eye_y'] == pytest.approx(result['eye_y']*1.2-.02)
    with pytest.raises(ValueError):
        anatomical_frame(np.zeros((68, 3)))


def test_actual_features_remain_protected_but_crown_hair_is_replaceable():
    lm = landmarks(); frame = anatomical_frame(lm)
    vertices = np.array([[0,.10,.10], [-.01,.11,.10], [.01,.11,.10], [0,.22,-.01], [-.01,.22,-.01],[.01,.22,-.01]])
    faces = np.array([[0,1,2],[3,4,5]])
    votes = np.zeros((2, 19)); votes[0, 11] = 100; votes[1, 17] = 100
    mask = protected_vertices(vertices, faces, votes, frame)
    assert mask[:3].all() and not mask[3:].any()


def test_neck_crop_uses_current_observed_chin_and_eye_spacing():
    from integrations.photo_head.reconstruction_source.workbench_pipeline.scan import observed_neck_plane
    points = np.zeros((68,2)); points[:,0] = 450
    points[36:42] = [400,200]; points[42:48] = [500,200]; points[8] = [450,360]
    first = observed_neck_plane(points, np.array([0.,1.,0.]), .9, 900)
    assert first == pytest.approx(1.-(360-450)*.9/900-.65*.1)
    second = observed_neck_plane(points, np.array([0.,2.,0.]), 1.8, 900)
    assert second == pytest.approx(first*2)
