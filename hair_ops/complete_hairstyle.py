"""Transfer every source curve using each person's existing dense fitted wig.

Existing fitted curves are copied exactly. Previously omitted source fragments
follow the local deformation of nearby fitted hair; no head geometry is edited.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import time

import numpy as np
from scipy.spatial import cKDTree

from . import io


def correspondence(points, offsets, retained_ids):
    mask = np.repeat(np.isin(np.arange(len(offsets)-1), retained_ids), np.diff(offsets))
    kept = points[mask]
    missing = np.flatnonzero(~mask)
    tree = cKDTree(kept)
    k = min(4, len(kept))
    neighbors = np.empty((len(missing), k), dtype=np.uint32)
    weights = np.empty((len(missing), k), dtype=np.float32)
    gaps = np.empty(len(missing), dtype=np.float32)
    for start in range(0, len(missing), 50000):
        stop = min(start+50000, len(missing))
        distance, ids = tree.query(points[missing[start:stop]], k=k, workers=2)
        distance, ids = distance.reshape(-1, k), ids.reshape(-1, k)
        weight = 1/np.maximum(distance, 1e-9)**2
        neighbors[start:stop] = ids
        weights[start:stop] = weight/weight.sum(1, keepdims=True)
        gaps[start:stop] = distance[:, 0]
    return dict(mask=mask, kept=kept, missing=missing, neighbors=neighbors, weights=weights,
                nearest_gap_mm={key:float(np.quantile(gaps, q)*1000) for key,q in [('median',.5),('p95',.95),('max',1)]}
                if len(gaps) else {})


def transfer_complete(points, offsets, retained_ids, fitted, fitted_offsets, mapping):
    if not np.array_equal(np.diff(offsets)[retained_ids], np.diff(fitted_offsets)):
        raise ValueError('fitted hair topology does not match source strand IDs')
    kept, missing = mapping['kept'], mapping['missing']
    if len(kept) != len(fitted):
        raise ValueError('fitted hair topology differs from retained points')
    sample = np.linspace(0, len(kept)-1, min(20000, len(kept))).astype(int)
    affine = np.linalg.lstsq(np.c_[kept[sample], np.ones(len(sample))], fitted[sample], rcond=None)[0]
    output = np.empty_like(points)
    output[mapping['mask']] = fitted
    for start in range(0, len(missing), 50000):
        stop = min(start+50000, len(missing))
        ids = mapping['neighbors'][start:stop]
        local_delta = fitted[ids]-(kept[ids]@affine[:3]+affine[3])
        residual = (local_delta*mapping['weights'][start:stop, :, None]).sum(1)
        original_ids = missing[start:stop]
        output[original_ids] = points[original_ids]@affine[:3]+affine[3]+residual
    if not np.isfinite(output).all():
        raise ValueError('non-finite transferred geometry')
    return output, dict(total_strands=len(offsets)-1, retained_strands=len(retained_ids),
                        added_strands=len(offsets)-1-len(retained_ids), total_points=len(output),
                        retained_points_unchanged=bool(np.array_equal(output[mapping['mask']], fitted)),
                        source_neighbor_gap_mm=mapping['nearest_gap_mm'], affine=affine.tolist(),
                        method='exact existing fitted curves plus spatially interpolated deformation of omitted source fragments',
                        contact_limitations='original fitted roots preserved; newly included fragments are not new scalp roots; no physical collision proof')


def upgrade(root):
    root = Path(root).resolve()
    run = root/'runs/full_hair_upgrade'/time.strftime('%Y%m%d_%H%M%S')
    run.mkdir(parents=True, exist_ok=False)
    configs = sorted((root/'assets').glob('*/asset.json'))
    source_cfg = io.read_json(root/'assets/big_wavy1/asset.json')
    source_file = root/source_cfg['hair_path']
    source_hash = io.digest(source_file)
    points, offsets = io.read_hair(source_file)
    registration = np.load(root/'outputs/me_long_wavy/registration.npz')
    retained_ids = registration['source_strand_ids']
    if not np.array_equal(registration['source_counts'], np.diff(offsets)):
        raise ValueError('source registration counts mismatch')
    print('Building shared full-source correspondence', flush=True)
    mapping = correspondence(points, offsets, retained_ids)
    report = dict(source=str(source_file), source_sha256=source_hash, total_strands=len(offsets)-1,
                  backup_directory=str(run), assets=[])
    for config_file in configs:
        config = io.read_json(config_file)
        if config['asset_id']=='big_wavy1':
            continue
        previous = config.get('head_adapter', {}).get('full_hairstyle_transfer', {})
        destination = config_file.parent/'full_big_wavy1.hair'
        if destination.is_file() and previous.get('hair_sha256')==io.digest(destination):
            report['assets'].append(previous)
            print('Already complete '+config['asset_id'], flush=True)
            continue
        resolve = lambda key: Path(config[key]) if Path(config[key]).is_absolute() else root/config[key]
        protected = {key:io.digest(resolve(key)) for key in ('bust_path','scalp_path','bust_texture_path') if key in config}
        fitted_source = resolve('hair_path')
        previous_hair_path = config['hair_path']
        if not fitted_source.is_file() and previous.get('previous_hair_path'):
            previous_hair_path = previous['previous_hair_path']
            fitted_source = Path(previous_hair_path)
            if not fitted_source.is_absolute():
                fitted_source = root/fitted_source
        fitted, fitted_offsets = io.read_hair(fitted_source)
        print('Transferring '+config['asset_id'], flush=True)
        complete, item = transfer_complete(points, offsets, retained_ids, fitted, fitted_offsets, mapping)
        if destination.exists():
            raise FileExistsError(destination)
        io.write_hair(destination, complete, offsets)
        saved, saved_offsets = io.read_hair(destination)
        if not np.array_equal(offsets, saved_offsets) or not np.array_equal(saved, complete):
            raise ValueError('serialized complete hair differs from transfer')
        if any(io.digest(resolve(key))!=digest for key,digest in protected.items()):
            raise ValueError('head input changed during transfer')
        backup = run/config['asset_id']; backup.mkdir()
        shutil.copyfile(config_file, backup/'asset.json')
        item.update(asset_id=config['asset_id'], hair_path=str(destination.relative_to(root)),
                    hair_sha256=io.digest(destination), previous_hair_path=previous_hair_path,
                    head_inputs_unchanged=True, protected_head_hashes=protected)
        config.update(hair_path=item['hair_path'], preview_strands='all', preview_points_per_strand=64)
        meta = config.setdefault('head_adapter', {})
        meta.update(source_hairstyle='big_wavy1', source_hair_sha256=source_hash,
                    full_hairstyle_transfer=item, real_hair_contact_verified=False)
        io.save_json(backup/'transfer.json', item)
        io.save_json(config_file, config)
        report['assets'].append(item)
        io.save_json(run/'report.json', report)
        print('Ready '+config['asset_id']+': '+str(item['total_strands'])+' strands', flush=True)
        del complete, saved, fitted
    # Keep review acceptance tied to the new declared input without changing
    # any head revision, selection, geometry hash or confirmation decision.
    updated = {item['asset_id']:item for item in report['assets']}
    for review_file in (root/'runs/reconstruction').glob('*/review.json'):
        review = io.read_json(review_file)
        changed = False
        for rev in review.get('revisions', []):
            directory = Path(rev['asset_directory'])
            file = directory/'asset.json'
            if not file.is_file():
                continue
            config = io.read_json(file); item = updated.get(config['asset_id'])
            if item:
                rev.setdefault('asset_hashes', {})['hair_path'] = item['hair_sha256']
                cached = review_file.parent/'review'/('hair-'+rev['id']+'.json')
                if cached.is_file():
                    backup = run/'review_cache'; backup.mkdir(exist_ok=True)
                    shutil.move(str(cached), str(backup/(review_file.parent.name+'-'+cached.name)))
                changed = True
        if changed:
            shutil.copyfile(review_file, run/(review_file.parent.name+'-review.json'))
            io.save_json(review_file, review)
    io.save_json(run/'report.json', report)
    print('REPORT '+str(run/'report.json'), flush=True)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    upgrade(parser.parse_args().root)
