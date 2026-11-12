"""Local triangle queries and anatomical radial projection without a GPU."""
import numpy as np
import trimesh
from importlib.util import find_spec
from scipy.spatial import cKDTree
from trimesh.triangles import closest_point, points_to_barycentric


class TriangleSurface:
    def __init__(self, vertices, faces):
        self.vertices = np.asarray(vertices)
        self.faces = np.asarray(faces)
        self.triangles = self.vertices[self.faces]
        self.tree = cKDTree(self.triangles.mean(1))
        # trimesh's absolute dot-product tolerance is too large for sub-mm
        # triangles in meter coordinates. Query in millimeters, return meters.
        self.query_scale = 1000.
        self.mesh = trimesh.Trimesh(self.vertices*self.query_scale, self.faces, process=False)

    def nearest(self, points, k=24):
        # Exact bounding-box candidate search matters for long, thin UV-ring
        # triangles whose centroids can be far from a point on the triangle.
        if find_spec('rtree') is not None:
            cp, _, ids = trimesh.proximity.closest_point(self.mesh, np.asarray(points)*self.query_scale)
            bary = points_to_barycentric(self.triangles[ids]*self.query_scale, cp)
            return cp/self.query_scale, ids, bary
        result, face_ids, barycentric = [], [], []
        k = min(k, len(self.faces))
        for start in range(0, len(points), 1024):
            p = np.asarray(points[start:start+1024])
            _, ids = self.tree.query(p, k=k)
            ids = np.asarray(ids).reshape(len(p), k)
            tri = self.triangles[ids].reshape(-1, 3, 3)
            query = np.repeat(p, k, axis=0)
            cp = (closest_point(tri*self.query_scale, query*self.query_scale)/self.query_scale).reshape(-1, k, 3)
            best = np.argmin(np.sum((cp-p[:, None])**2, axis=2), axis=1)
            rows = np.arange(len(p))
            chosen, fid = cp[rows, best], ids[rows, best]
            bary = points_to_barycentric(self.triangles[fid]*self.query_scale, chosen*self.query_scale)
            result.append(chosen); face_ids.append(fid); barycentric.append(bary)
        return np.concatenate(result), np.concatenate(face_ids), np.concatenate(barycentric)


class RadialHead:
    def __init__(self, vertices, faces, origin):
        self.triangles = np.asarray(vertices)[faces]
        self.origin = np.asarray(origin)
        d = self.triangles.mean(1)-self.origin
        self.tree = cKDTree(d/np.linalg.norm(d, axis=1, keepdims=True))
        self.surface = TriangleSurface(vertices, faces)
        self.open_neck_fallbacks = 0

    def project(self, points):
        output = []
        for start in range(0, len(points), 512):
            p = np.asarray(points[start:start+512])
            d = p-self.origin
            d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-12)
            _, ids = self.tree.query(d, k=min(64, len(self.triangles)))
            ids = np.asarray(ids).reshape(len(p), -1)
            tri = self.triangles[ids]
            e1, e2 = tri[:, :, 1]-tri[:, :, 0], tri[:, :, 2]-tri[:, :, 0]
            h = np.cross(d[:, None], e2)
            det = (e1*h).sum(2)
            inv = np.divide(1., det, out=np.zeros_like(det), where=abs(det)>1e-12)
            s = self.origin-tri[:, :, 0]
            u = inv*(s*h).sum(2)
            q = np.cross(s, e1)
            v = inv*(d[:, None]*q).sum(2)
            t = inv*(e2*q).sum(2)
            valid = (abs(det)>1e-12)&(u>=-1e-6)&(v>=-1e-6)&(u+v<=1+1e-6)&(t>0)
            t[~valid] = np.inf
            radius = t.min(1)
            missing = []
            for row in np.flatnonzero(~np.isfinite(radius)):
                e1all = self.triangles[:, 1]-self.triangles[:, 0]
                e2all = self.triangles[:, 2]-self.triangles[:, 0]
                hh = np.cross(d[row], e2all)
                dd = (e1all*hh).sum(1)
                ii = np.divide(1., dd, out=np.zeros_like(dd), where=abs(dd)>1e-12)
                ss = self.origin-self.triangles[:, 0]
                uu = ii*(ss*hh).sum(1)
                qq = np.cross(ss, e1all)
                vv = ii*(d[row]*qq).sum(1)
                tt = ii*(e2all*qq).sum(1)
                ok = (abs(dd)>1e-12)&(uu>=-1e-6)&(vv>=-1e-6)&(uu+vv<=1+1e-6)&(tt>0)
                if not ok.any():
                    missing.append(row)
                    radius[row] = 0
                else:
                    radius[row] = tt[ok].min()
            projected = self.origin+d*radius[:, None]
            if missing:
                projected[missing] = self.surface.nearest(p[missing])[0]
                self.open_neck_fallbacks += len(missing)
            output.append(projected)
        return np.concatenate(output)
