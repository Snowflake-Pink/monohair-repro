import numpy as np

from hair_ops import styling


def slab(length=.08, rows=12):
    """Target strands lying along +x in a thin slab: x in [0, length], y in [-.02, .02], z = 0."""
    x = np.linspace(0, length, 41)
    strands = [np.c_[x, np.full_like(x, y), np.zeros_like(x)] for y in np.linspace(-.02, .02, rows)]
    points = np.vstack(strands)
    offsets = np.arange(0, len(points) + 1, len(x))
    return points, offsets


def test_flow_field_reads_the_smoothed_direction_and_is_empty_away_from_hair():
    points, offsets = slab()
    flow = styling.FlowField(points, offsets)
    direction, weight = flow(np.array([[.04, 0, 0], [.04, 0, .2]]))
    assert weight[0] > 1 and weight[1] == 0
    assert direction[0, 0] / np.linalg.norm(direction[0]) > .99


def test_paths_follow_the_flow_and_leave_the_volume_where_the_hair_ends():
    points, offsets = slab(length=.08)
    flow, volume = styling.FlowField(points, offsets), styling.Volume(points)
    roots = np.array([[0., -.01, 0], [0., .01, 0]])
    normals = np.tile([0, 0, 1.], (2, 1))
    paths, exit_at = styling.trace(roots, normals, np.full(2, .14), flow, volume=volume)
    assert paths.shape == (2, 71, 3) and np.allclose(paths[:, 0], roots)
    assert np.all(paths[:, 30, 0] > .045)                      # carried along +x
    assert np.all(np.abs(exit_at - .08) < .02)                 # out where the slab (grown by a few cells) ends
    resampled = styling.resample_paths(paths, np.full(2, .05), count=11)
    arc = np.linalg.norm(np.diff(resampled, axis=1), axis=2).sum(1)
    assert np.allclose(arc, .05, rtol=.05)


def test_paths_with_no_hair_around_fall():
    points, offsets = slab()
    flow = styling.FlowField(points, offsets)
    roots = np.array([[0., 0, .3]])
    paths, exit_at = styling.trace(roots, np.array([[1., 0, 0]]), np.array([.06]), flow)
    assert paths[0, -1, 2] < roots[0, 2] - .02 and exit_at[0] == .06
