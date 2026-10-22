"""Time PMVO.forward at several chunk sizes and check the results do not depend on the chunk size.

Run from the MonoHair repo root:  python pmvo_chunk_bench.py big_wavy1 5000,20000,50000
Mirrors PMVO.py's __main__ up to the optimize() call, without modifying the repo.
"""
import os
import sys
import time

import numpy as np
import torch

case, sizes = sys.argv[1], [int(s) for s in sys.argv[2].split(',')]
sys.argv = ['PMVO.py', f'--yaml=configs/reconstruct/{case}', '--name=bench']
sys.path.insert(0, os.getcwd())
import PMVO as P  # noqa: E402  (its __main__ block does not run on import)
from scipy.spatial import KDTree  # noqa: E402

args = P.config_parser()
t0 = time.time()
vertices, faces, normals = P.load_bust(args.data.bust_path)
vertices += args.bust_to_origin
camera = P.parsing_camera(P.load_cam(args.image_camera_path), os.path.join(args.data.root, 'capture_images'))
depths = P.load_depth(camera, args.data.depth_path)
Ori, Conf = P.Load_Ori_And_Conf(camera, args.data.Ori2D_path, args.data.Conf_path)
masks = P.load_mask(camera, args.data.mask_path)
pmvo = P.PMVO(camera, depths, Ori, Conf, masks, device=args.device, image_size=args.data.image_size,
              patch_size=args.PMVO.patch_size, visible_threshold=args.PMVO.visible_threshold,
              conf_threshold=args.PMVO.conf_threshold)
points = P.load_colmap_points(args.data.raw_points_path, args.bbox_min, args.bust_to_origin, 0.005 / 4,
                              [512, 512, 384], True, args.PMVO.num_sample_per_grid)
_, points, _ = P.filter_negative_points(points, pmvo, args)
print(f'loaded {len(camera)} views, {len(points)} surface points in {time.time() - t0:.0f}s', flush=True)

ref = None
for n in sizes:
    sub = points[:n]
    torch.cuda.synchronize(); torch.cuda.reset_peak_memory_stats()
    t = time.time()
    try:
        sp, so, loss, hc = pmvo.forward(sub)
    except torch.cuda.OutOfMemoryError:
        print(f'chunk={n}: OOM', flush=True); torch.cuda.empty_cache(); continue
    torch.cuda.synchronize()
    dt = time.time() - t
    so, loss = so.cpu().numpy(), loss.cpu().numpy()
    line = (f'chunk={n:6d}  {dt:7.2f}s  {dt / n * 1e3:.3f} ms/pt  '
            f'peak_gpu={torch.cuda.max_memory_allocated() / 2**30:.1f}GiB')
    if ref is None:
        ref = (so[:sizes[0]], loss[:sizes[0]])
    else:
        k = sizes[0]
        line += (f'  vs chunk={k}: max|d_ori|={np.nanmax(np.abs(so[:k] - ref[0])):.2e} '
                 f'max|d_loss|={np.nanmax(np.abs(loss[:k] - ref[1])):.2e}')
    print(line, flush=True)
print('BENCH_DONE')
