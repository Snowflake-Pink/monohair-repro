"""Replace the template face with the dense identity face and stitch boundaries."""
from collections import defaultdict
import numpy as np
from scipy.spatial import cKDTree
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from geometry import read_obj
from full_head import subdivide, smoothstep


def boundary_loops(faces):
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    _, inverse, counts = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True, return_counts=True)
    boundary = edges[counts[inverse] == 1]
    adjacent = defaultdict(list)
    for a, b in boundary:
        adjacent[int(a)].append(int(b))
        adjacent[int(b)].append(int(a))
    if any(len(neighbors) != 2 for neighbors in adjacent.values()):
        raise ValueError('Boundary is not a collection of simple manifold loops.')
    remaining, loops = set(adjacent), []
    while remaining:
        start = next(iter(remaining))
        loop, previous, current = [], None, start
        while current not in loop:
            loop.append(current)
            following = [i for i in adjacent[current] if i != previous][0]
            previous, current = current, following
        if current != start:
            raise ValueError('Self-intersecting boundary graph.')
        remaining.difference_update(loop)
        loops.append(np.asarray(loop, int))
    return loops


def ordered_loop(vertices, loop, center):
    p = vertices[loop, :2] - center
    area = np.sum(p[:, 0] * np.roll(p[:, 1], -1) - p[:, 1] * np.roll(p[:, 0], -1))
    if area < 0:
        loop = loop[::-1]
    theta = np.arctan2(vertices[loop, 1] - center[1], vertices[loop, 0] - center[0])
    start = np.argmin(np.abs(theta))
    loop = np.roll(loop, -start)
    theta = np.unwrap(np.arctan2(vertices[loop, 1] - center[1], vertices[loop, 0] - center[0]))
    theta = theta - theta[0]
    return loop, theta


def bridge_loops(vertices, outer, inner, center):
    outer, a = ordered_loop(vertices, outer, center)
    inner, b = ordered_loop(vertices, inner, center)
    a, b = np.r_[a, 2 * np.pi], np.r_[b, 2 * np.pi]
    i, j, faces = 0, 0, []
    while i < len(outer) or j < len(inner):
        oi, ij = outer[i % len(outer)], inner[j % len(inner)]
        if i < len(outer) and (j == len(inner) or a[i + 1] <= b[j + 1]):
            faces.append([oi, outer[(i + 1) % len(outer)], ij])
            i += 1
        else:
            faces.append([oi, inner[(j + 1) % len(inner)], ij])
            j += 1
    return np.asarray(faces, int)


def largest_component(vertices, faces, face_uv):
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    graph = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(len(vertices), len(vertices)))
    _, labels = connected_components(graph, directed=False)
    used = np.unique(faces)
    main = np.bincount(labels[used]).argmax()
    keep = labels[faces[:, 0]] == main
    return faces[keep], face_uv[keep]


def build_stitched_head(base):
    hv, hf, huv, hft = read_obj(base / 'head_proxy.obj')
    fv, ff, fuv, _ = read_obj(base / 'face.obj')
    hf, hft = largest_component(hv, hf, hft)  # Remove internal eyeball components; photo supplies eyes.
    hv, hf, _ = subdivide(hv, hf, np.zeros((len(hv), 2)))
    huv, hft, _ = subdivide(huv, hft, np.zeros_like(huv))
    centers = hv[hf].mean(1)
    inside = (centers[:, 0] / .069) ** 2 + ((centers[:, 1] + .026) / .092) ** 2 < 1
    remove = inside & (centers[:, 2] > -.065)
    hf, hft = hf[~remove], hft[~remove]
    hf, hft = largest_component(hv, hf, hft)
    loops = boundary_loops(hf)
    face_hole = max(loops, key=len)
    dense_centers = fv[ff].mean(1)
    dense_keep = (dense_centers[:, 0] / .062) ** 2 + ((dense_centers[:, 1] + .026) / .081) ** 2 < 1
    ff = ff[dense_keep]
    outer = max(boundary_loops(ff), key=len)
    vertices = np.concatenate([hv, fv])
    head_uv = huv * [.48, .48] + [.01, .51]
    face_uv = fuv * [.48, .98] + [.51, .01]
    uv = np.concatenate([head_uv, face_uv])
    faces = np.concatenate([hf, ff + len(hv)])
    face_uv_ids = np.concatenate([hft, ff + len(huv)])
    # The seam has its own planar chart, so UV interpolation never crosses charts.
    all_seam_ids = np.r_[face_hole, outer + len(hv)]
    seam_xy = vertices[all_seam_ids, :2]
    lo, hi = seam_xy.min(0), seam_xy.max(0)
    seam_uv = (seam_xy - lo) / (hi - lo) * [.46, .46] + [.02, .02]
    seam_uv_map = {int(i): int(j + len(uv)) for j, i in enumerate(all_seam_ids)}
    uv = np.concatenate([uv, seam_uv])
    bridge = bridge_loops(vertices, face_hole, outer + len(hv), np.array([0., -.025]))
    bridge_uv = np.array([[seam_uv_map[int(i)] for i in face] for face in bridge])
    faces, face_uv_ids = np.concatenate([faces, bridge]), np.concatenate([face_uv_ids, bridge_uv])
    # Close the base of the neck, unused ear recess holes and inner mouth.
    for loop in boundary_loops(faces):
        center = vertices[loop].mean(0)
        mouth = np.abs(center[0]) < .03 and -.10 < center[1] < -.05
        if mouth:
            center[2] -= .010
        center_id, texture_id = len(vertices), len(uv)
        vertices = np.vstack([vertices, center])
        uv = np.vstack([uv, [.495, .505] if mouth else [.495, .495]])
        # Reverse the directed boundary edge winding for each cap.
        directed = {(int(a), int(b)) for face in faces for a, b in zip(face, np.roll(face, -1))}
        cap = []
        for a, b in zip(loop, np.roll(loop, -1)):
            cap.append([b, a, center_id] if (int(a), int(b)) in directed else [a, b, center_id])
        faces = np.vstack([faces, cap])
        face_uv_ids = np.vstack([face_uv_ids, np.full((len(cap), 3), texture_id)])
    # Compact geometry while retaining a part label for source face and connector.
    part = np.r_[np.zeros(len(hf), int), np.ones(len(ff), int), np.full(len(bridge), 2),
                 np.full(len(faces) - len(hf) - len(ff) - len(bridge), 3)]
    source_face_ids = np.arange(len(hv), len(hv) + len(fv))
    used, inverse = np.unique(faces, return_inverse=True)
    index = np.full(len(vertices), -1, int)
    index[used] = np.arange(len(used))
    compact_v, compact_f = vertices[used], inverse.reshape(-1, 3)
    seam = np.r_[index[outer + len(hv)], index[face_hole]]
    distance = cKDTree(compact_v[seam]).query(compact_v)[0]
    weight = smoothstep((.020 - distance) / .012)
    edges = np.unique(np.sort(np.concatenate([compact_f[:, [0, 1]], compact_f[:, [1, 2]],
                                             compact_f[:, [2, 0]]]), axis=1), axis=0)
    edges = np.concatenate([edges, edges[:, ::-1]])
    adjacency = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])),
                           shape=(len(compact_v), len(compact_v))).tocsr()
    degree = np.asarray(adjacency.sum(1)).ravel()
    original = compact_v.copy()
    for _ in range(100):
        for alpha in [.5, -.45]:
            compact_v += alpha * weight[:, None] * (adjacency @ compact_v / degree[:, None] - compact_v)
    return dict(vertices=compact_v, original=original, faces=compact_f, uv=uv, face_uv=face_uv_ids,
                face_source_ids=index[source_face_ids], part=part,
                seam_inner=index[outer + len(hv)], seam_outer=index[face_hole])
