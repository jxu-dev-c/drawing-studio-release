"""Offline diagnostics for H3 test clips in either orientation. See docs/H3_T4.md and docs/H3_L4.md.

Optional analysis environment only. Never loads models into the running studio.
The source is a still, so no score is a ground truth for motion or prompt fidelity.
"""
import argparse
import hashlib
import json
from pathlib import Path

import cv2
import lpips
import numpy as np
import torch
from transformers import AutoImageProcessor, SiglipVisionModel


ENCODER = 'google/siglip2-base-patch16-384'
REVISION = 'f775b65a79762255128c981547af89addcfe0f88'
CASES = json.loads((Path(__file__).parent / 'benchmarks' / 'h3.json').read_text(encoding='utf-8'))


def detail_pair(source, first_frame, row):
    """Pair the same region at either delivery or HD display size with the source.

    The x4 pass crops to the delivery aspect. Display resizing adds no further crop.
    """
    height, width = first_frame.shape[:2]
    cx, cy = CASES[row['case']]['detail_center']
    side = min(512, width, height)
    x = min(width - side, max(0, round(cx * width) - side // 2))
    y = min(height - side, max(0, round(cy * height) - side // 2))
    patch = first_frame[y:y + side, x:x + side]
    w, h = row['native_width'] * 4, row['native_height'] * 4
    crop_w = min(w, round(h * row['width'] / row['height']))
    crop_h = min(h, round(w * row['height'] / row['width']))
    pixels = np.arange(side, dtype=np.float32) + 0.5
    xx = ((x + pixels) * crop_w / width + (w - crop_w) // 2) * source.shape[1] / w - 0.5
    yy = ((y + pixels) * crop_h / height + (h - crop_h) // 2) * source.shape[0] / h - 0.5
    ref = cv2.remap(source, *np.meshgrid(xx, yy), cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)
    return np.stack([ref, cv2.cvtColor(patch, cv2.COLOR_BGR2RGB)])


def read_clip(directory, row, size, reference, musiq=None):
    path = directory / (row['case'] + '.mp4')
    if hashlib.sha256(path.read_bytes()).hexdigest() != row['video_sha256']:
        raise ValueError(f'Video hash mismatch for {path}')
    frames, edges, scores = [], [], []
    sample_indices = set(np.linspace(0, row['frames'] - 1, 9).round().astype(int))
    display = (1920, 1080) if row['width'] > row['height'] else (1080, 1920)
    video = cv2.VideoCapture(str(path))
    try:
        while True:
            ok, raw = video.read()
            if not ok:
                break
            if raw.shape[:2] != (row['height'], row['width']):
                raise ValueError(f'Unexpected size in {path}')
            if not frames:
                detail = detail_pair(reference, raw, row)
            # Compare edge contrast at a common HD display size.
            interpolation = cv2.INTER_LANCZOS4 if row['height'] < display[1] else cv2.INTER_AREA
            hd = cv2.resize(raw, display, interpolation=interpolation)
            if not frames:
                display_detail = detail_pair(reference, hd, row)
            if musiq is not None and len(frames) in sample_indices:
                rgb = torch.from_numpy(cv2.cvtColor(hd, cv2.COLOR_BGR2RGB))
                scores.append(musiq(rgb.permute(2, 0, 1)[None].float() / 255).item())
            y = cv2.cvtColor(hd, cv2.COLOR_BGR2GRAY)
            edges.append(cv2.absdiff(y, cv2.GaussianBlur(y, (0, 0), 1.0)).mean())
            frames.append(cv2.cvtColor(cv2.resize(raw, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB))
    finally:
        video.release()
    if len(frames) != row['frames']:
        raise ValueError(f'Incomplete video for {path}')
    return np.stack(frames), float(np.mean(edges)), detail, display_detail, scores


def motion(gray):
    # Warp the preceding frame onto the current one. Residual includes cuts, occlusion
    # and flow errors as well as flicker. Check motion and residual together.
    h, w = gray.shape[1:]
    grid = np.stack(np.meshgrid(np.arange(w), np.arange(h)), axis=-1).astype(np.float32)
    flow, residual, repeats = [], [], 0
    for a, b in zip(gray, gray[1:]):
        delta = cv2.calcOpticalFlowFarneback(b, a, None, 0.5, 4, 17, 3, 5, 1.2, 0)
        flow.append(np.linalg.norm(delta, axis=2).mean())
        aligned = cv2.remap(a, grid + delta, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        residual.append(cv2.absdiff(aligned, b).mean())
        repeats += int(np.array_equal(a, b))
    return dict(flow_px=float(np.mean(flow)), warp_mae=float(np.mean(residual)),
                warp_p95=float(np.percentile(residual, 95)), repeated_pairs=repeats)


@torch.inference_mode()
def assess(row, directory, inputs, encoder, processor, metric, musiq=None):
    source = inputs / (row['case'] + '.png')
    if hashlib.sha256(source.read_bytes()).hexdigest() != row['input_sha256']:
        raise ValueError(f'Input hash mismatch for {source}')
    # MiniMaxH3ImageToVideo stretches the first frame to its native canvas.
    reference = cv2.cvtColor(cv2.imread(str(source)), cv2.COLOR_BGR2RGB)
    size = (512, 288) if row['width'] > row['height'] else (288, 512)
    frames, edge, detail, display_detail, scores = read_clip(directory, row, size, reference, musiq)
    reference = cv2.resize(reference, size, interpolation=cv2.INTER_AREA)
    gray = [cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY) for frame in frames]
    if min(float(f.std()) for f in gray) < 2:
        raise ValueError(f'Blank or near-uniform frame in {directory}/{row["case"]}')
    batch = np.concatenate([reference[None], frames])
    features = []
    for group in np.array_split(batch, (len(batch) + 7) // 8):
        inputs = processor(images=list(group), return_tensors='pt')
        features.append(encoder(**inputs).pooler_output)
    vectors = torch.nn.functional.normalize(torch.cat(features), dim=1)
    similarity = vectors[1:] @ vectors[0]
    pair = torch.from_numpy(batch[:2]).permute(0, 3, 1, 2).float() / 255
    patch = torch.from_numpy(detail).permute(0, 3, 1, 2).float() / 255
    hd_patch = torch.from_numpy(display_detail).permute(0, 3, 1, 2).float() / 255
    values = dict(first_lpips=metric(pair[:1], pair[1:], normalize=True).item(),
                  detail_lpips=metric(patch[:1], patch[1:], normalize=True).item(),
                  hd_detail_lpips=metric(hd_patch[:1], hd_patch[1:], normalize=True).item(),
                  source_cosine=similarity.mean().item(), last_cosine=similarity[-1].item(),
                  edge_mae=edge, **motion(np.stack(gray)))
    if scores:
        values['musiq_mean'] = float(np.mean(scores))
        values['musiq_min'] = min(scores)
    return {k: round(v, 6) for k, v in values.items()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--inputs', required=True, type=Path)
    p.add_argument('--musiq', action='store_true', help='Score nine evenly spaced HD frames with pyiqa MUSIQ (KonIQ)')
    p.add_argument('runs', type=Path, nargs='+', help='One or more benchmark output directories')
    args = p.parse_args()
    torch.set_num_threads(4)
    cv2.setNumThreads(3)
    processor = AutoImageProcessor.from_pretrained(ENCODER, revision=REVISION)
    encoder = SiglipVisionModel.from_pretrained(ENCODER, revision=REVISION).eval()
    metric = lpips.LPIPS(net='alex', verbose=False).eval()
    musiq = None
    if args.musiq:
        import pyiqa
        musiq = pyiqa.create_metric('musiq', device=torch.device('cpu'))
    for directory in args.runs:
        rows = (directory / 'timings.jsonl').read_text(encoding='utf-8').splitlines()
        for row in map(json.loads, rows):
            scores = assess(row, directory, args.inputs, encoder, processor, metric, musiq)
            result = dict(case=row['case'], workflow=row['workflow'], video_sha256=row['video_sha256'], **scores)
            (directory / (row['case'] + '.quality.json')).write_text(json.dumps(result, indent=2) + '\n')
            print(directory.name, row['case'], scores, flush=True)


if __name__ == '__main__':
    main()
