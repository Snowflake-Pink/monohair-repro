"""Small orthographic CPU rasterizer for reproducible visual acceptance."""
import numpy as np
import cv2
from geometry import vertex_normals


def render_mesh(vertices, faces, colors=None, yaw=0., size=560, bounds=None, clay=False,
                uv=None, texture=None):
    angle = np.radians(yaw)
    rotation = np.array([[np.cos(angle), 0, np.sin(angle)], [0, 1, 0],
                         [-np.sin(angle), 0, np.cos(angle)]])
    points = np.asarray(vertices, float) @ rotation.T
    normal = vertex_normals(vertices, faces) @ rotation.T
    # Some third-party OBJ exports use the opposite winding convention.
    front = points[:, 2] > np.quantile(points[:, 2], .7)
    if np.median(normal[front, 2]) < 0:
        normal = -normal
    if bounds is None:
        lo, hi = points.min(0), points.max(0)
        center = (lo + hi) / 2
        span = max(hi[0] - lo[0], hi[1] - lo[1]) * 1.18
    else:
        center, span = bounds
    xy = np.column_stack([(points[:, 0] - center[0]) / span * size + size / 2,
                          -(points[:, 1] - center[1]) / span * size + size / 2])
    light = np.array([-.35, .5, 1.])
    light /= np.linalg.norm(light)
    shade = .42 + .58 * np.maximum(normal @ light, 0)
    if colors is None or clay:
        colors = np.tile([187, 197, 211], (len(points), 1))
        colors = colors * shade[:, None]
    else:
        colors = np.asarray(colors) * (.78 + .22 * shade[:, None])
    yy = np.linspace(0, 1, size)[:, None, None]
    image = np.broadcast_to(np.array([245, 247, 250])[None, None, :] - yy * 15,
                            (size, size, 3)).copy().astype(np.float64)
    zbuffer = np.full((size, size), -np.inf)
    for face in faces:
        triangle = xy[face]
        minxy = np.maximum(np.floor(triangle.min(0)).astype(int), 0)
        maxxy = np.minimum(np.ceil(triangle.max(0)).astype(int), size - 1)
        if np.any(minxy > maxxy):
            continue
        a, b, c = triangle
        det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(det) < 1e-10:
            continue
        x, y = np.meshgrid(np.arange(minxy[0], maxxy[0] + 1) + .5,
                           np.arange(minxy[1], maxxy[1] + 1) + .5)
        u = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / det
        v = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / det
        w = 1 - u - v
        depth = u * points[face[0], 2] + v * points[face[1], 2] + w * points[face[2], 2]
        target_z = zbuffer[minxy[1]:maxxy[1] + 1, minxy[0]:maxxy[0] + 1]
        visible = (u >= -1e-6) & (v >= -1e-6) & (w >= -1e-6) & (depth > target_z)
        if not visible.any():
            continue
        rgb = (u[..., None] * colors[face[0]] + v[..., None] * colors[face[1]]
               + w[..., None] * colors[face[2]])
        if texture is not None and uv is not None and not clay:
            from geometry import sample_texture
            pixel_uv = u[..., None] * uv[face[0]] + v[..., None] * uv[face[1]] + w[..., None] * uv[face[2]]
            rgb = sample_texture(texture, pixel_uv.reshape(-1, 2)).reshape(*u.shape, 3)
            lighting = .78 + .22 * (u * shade[face[0]] + v * shade[face[1]] + w * shade[face[2]])
            rgb *= lighting[..., None]
        target = image[minxy[1]:maxxy[1] + 1, minxy[0]:maxxy[0] + 1]
        target[visible], target_z[visible] = rgb[visible], depth[visible]
    return np.clip(image, 0, 255).astype(np.uint8)


def add_label(image, text):
    cv2.putText(image, text, (20, 32), cv2.FONT_HERSHEY_SIMPLEX, .65, (35, 45, 60), 1, cv2.LINE_AA)
    return image


def save_rgb(path, image):
    if not cv2.imwrite(str(path), cv2.cvtColor(image, cv2.COLOR_RGB2BGR)):
        raise OSError(f'Could not save {path}')
