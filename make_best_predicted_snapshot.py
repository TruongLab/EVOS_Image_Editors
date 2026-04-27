#!/usr/bin/env python3
"""
MVP auto-crop for EVOS snapshot panels: score candidate W×H windows on a
user-chosen channel (d0–d4, R/D single-channel exports per collect_channels),
pick the best (x, y), then render the usual d4+d1–d3 composite crop + scale bar.

Output file name:
  BestPredictedSnapshot_W{W}_H{H}_{x}-{y}_SB{scale}.tif
so a future timeline pass can glob or match these alongside fixed-crop snapshots.

Scoring (simple): ImageStat stddev + small weight × FIND_EDGES mean on
autocontrast-normalized reference grayscale, over a strided grid of top-left
positions.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps, ImageStat

from make_superimposed_subpanels import (
    add_scale_bar,
    build_composite_rgb,
    collect_channels,
    format_scale_for_filename,
    parse_color,
)


def best_predicted_output_name(width: int, height: int, x: int, y: int, scale_um: float) -> str:
    scale_part = format_scale_for_filename(scale_um)
    return f"BestPredictedSnapshot_W{width}_H{height}_{x}-{y}_SB{scale_part}.tif"


def score_crop_gray(crop: Image.Image, edge_weight: float) -> float:
    st = ImageStat.Stat(crop)
    std = float(st.stddev[0])
    edges = crop.filter(ImageFilter.FIND_EDGES)
    et = ImageStat.Stat(edges)
    em = float(et.mean[0])
    return std + edge_weight * em


def pick_best_xy(
    channels: dict[str, Path],
    score_channel: str,
    width: int,
    height: int,
    stride: int,
    edge_weight: float,
) -> tuple[int, int]:
    """Top-left (x, y) maximizing score on the chosen channel (same pixel grid as composite)."""
    key = score_channel.strip().lower()
    if key not in channels:
        raise ValueError(
            f"no usable {key} TIFF in folder (need Plate_R or Plate_D export; "
            f"Plate_M merged files are skipped). Keys present: {sorted(channels)}"
        )
    path = channels[key]
    ref = Image.open(path).convert("L")
    ref = ImageOps.autocontrast(ref)
    rw, rh = ref.size
    if width > rw or height > rh:
        raise ValueError(f"Crop {width}×{height} larger than reference {rw}×{rh}")

    best_x, best_y = 0, 0
    best_score = -1.0
    step = max(1, stride)
    for y in range(0, rh - height + 1, step):
        for x in range(0, rw - width + 1, step):
            crop = ref.crop((x, y, x + width, y + height))
            s = score_crop_gray(crop, edge_weight)
            if s > best_score:
                best_score = s
                best_x, best_y = x, y
    return best_x, best_y


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "MVP best W×H crop from a chosen channel saliency; write BestPredictedSnapshot_*.tif"
        )
    )
    p.add_argument(
        "-score_channel",
        required=True,
        choices=[f"d{i}" for i in range(5)],
        metavar="dN",
        help="Channel (d0–d4) used for sliding-window scoring (e.g. d0 GFP, d2 BFP).",
    )
    p.add_argument("-W", type=int, default=650, help="Panel width (default: 650)")
    p.add_argument("-H", type=int, default=650, help="Panel height (default: 650)")
    p.add_argument(
        "-SB",
        "-ScaleBar",
        type=float,
        default=100.0,
        dest="ScaleBar",
        help="Scale bar length in µm (default: 100)",
    )
    p.add_argument(
        "-stride",
        type=int,
        default=64,
        help="Pixel stride when scanning candidate top-left positions (default: 64)",
    )
    p.add_argument(
        "-edge_weight",
        type=float,
        default=0.02,
        help="Weight on FIND_EDGES mean vs stddev (default: 0.02)",
    )
    p.add_argument("-root_dir", default=".", help="Root to scan (default: .)")
    p.add_argument(
        "-d3_color",
        default="blue",
        help="d3 color (same as make_superimposed_subpanels; default: blue).",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()
    root = Path(args.root_dir).resolve()
    if not root.is_dir():
        print(f"ERROR: -root_dir not a directory: {root}", file=sys.stderr)
        return 1
    try:
        d3 = parse_color(args.d3_color)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    score_ch = args.score_channel.lower()
    w, h = args.W, args.H
    candidate_folders: list[Path] = []
    for path in [root, *root.rglob("*")]:
        if not path.is_dir():
            continue
        ch = collect_channels(path)
        if ch:
            candidate_folders.append(path)

    if not candidate_folders:
        print("No folders with channel TIFFs found.")
        return 1

    ok = 0
    failed = 0
    for folder in sorted(candidate_folders):
        channels = collect_channels(folder)
        if "d4" not in channels:
            print(f"ERROR: missing d4 in {folder}")
            failed += 1
            continue
        try:
            x, y = pick_best_xy(
                channels, score_ch, w, h, args.stride, args.edge_weight
            )
            composite, mag = build_composite_rgb(folder, d3)
        except ValueError as exc:
            print(f"ERROR: {folder}: {exc}")
            failed += 1
            continue
        except OSError as exc:
            print(f"ERROR: {folder}: {exc}")
            failed += 1
            continue

        if x < 0 or y < 0 or x + w > composite.width or y + h > composite.height:
            print(f"ERROR: {folder}: chosen crop ({x},{y},{w},{h}) out of bounds")
            failed += 1
            continue

        try:
            panel = composite.crop((x, y, x + w, y + h))
            panel = add_scale_bar(panel, scale_um=float(args.ScaleBar), mag=mag)
        except ValueError as exc:
            print(f"ERROR: {folder}: {exc}")
            failed += 1
            continue

        out_name = best_predicted_output_name(w, h, x, y, float(args.ScaleBar))
        out_path = folder / out_name
        panel.save(out_path, format="TIFF")
        print(f"OK: {folder} -> {out_name}  (score={score_ch} pick {x},{y})")
        ok += 1

    print("\nDone.")
    print(f"Processed: {ok}")
    print(f"Failed: {failed}")
    return 0 if ok > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
