"""Compare existing flat/soft geometry renders at identical framing and sampling.

This only lays out actual preview panels with a shared head-area zoom. It does
not synthesize hair pixels or change any geometry, material, camera or strand.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def compose_comparison(flat_session, soft_summary, out_dir):
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.image import imread

    def read(path):
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))

    flat, soft = read(flat_session), read(soft_summary)
    if any(s.get('status') not in {'completed', 'partial'} for s in (flat, soft)):
        raise ValueError('both source runs must have finished')
    a, b = flat['preview'], soft['preview']
    for key in ('sampled_strands', 'total_strands', 'seed', 'framing', 'coordinate_system'):
        if a[key] != b[key]:
            raise ValueError(f'preview comparison would not be fair: different {key}')
    if flat['inspection']['hair_sha256'] != soft['inspection']['hair_sha256']:
        raise ValueError('preview runs use different original hair assets')
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=False)
    fig = Figure(figsize=(16, 8.8), dpi=120, facecolor='#f6f4f0')
    canvas = FigureCanvasAgg(fig)
    sources = []
    for row, (label, preview) in enumerate((('Flat edge', a), ('Soft edge', b))):
        for col, view in enumerate(('front', 'side', 'back')):
            path = Path(preview['paths'][f'after_{view}'])
            pixels = imread(path)
            h, w = pixels.shape[:2]
            ax = fig.add_axes((.018 + col * .326, .51 - row * .45, .312, .40))
            ax.imshow(pixels)
            # Same normalized window in every panel. The hair crown and all cut
            # ends stay visible; only empty margins and lower bust are omitted.
            ax.set_xlim(w * .10, w * .90)
            ax.set_ylim(h * .57, h * .095)
            ax.set_axis_off()
            ax.set_title(f'{label} - {view}', fontsize=15, fontweight='bold', pad=7)
            sources.append(str(path.resolve()))
    fig.text(.5, .975, 'Same original hair, cut length, camera and strand IDs',
             ha='center', va='top', fontsize=16, color='#302a25')
    fig.text(.5, .025, f"Actual geometry renders | {a['sampled_strands']:,} sampled strands | shared head-area zoom | no physics",
             ha='center', fontsize=11, color='#5b554e')
    path = out / 'flat_vs_soft.png'
    canvas.print_png(str(path))
    fig.clear()
    result = {'comparison': str(path.resolve()), 'source_panels': sources,
              'sampled_strands': a['sampled_strands'], 'seed': a['seed'],
              'shared_window_fraction': {'x': [.10, .90], 'y': [.095, .57]},
              'interpretation': 'Top: previous flat cut. Bottom: soft edge. Shared head-area zoom of unmodified geometry renders.'}
    (out / 'manifest.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--flat-session', required=True)
    ap.add_argument('--soft-summary', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()
    result = compose_comparison(args.flat_session, args.soft_summary, args.out)
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
