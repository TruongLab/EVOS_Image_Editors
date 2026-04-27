#!/usr/bin/env python3

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps


CALIBRATION = {
    4: (650.0, 419.0),   # um, px
    10: (275.0, 442.0),
    20: (150.0, 481.0),
}

ARIAL_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "Arial.ttf",
)

COLOR_MAP = {
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "cyan": (0, 255, 255),
    "far-red": (255, 40, 0),
    "magenta": (255, 0, 255),
    "red": (255, 0, 0),
    "green": (0, 255, 0),
    "white": (255, 255, 255),
    "orange": (255, 165, 0),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create cropped superimposed subpanels from EVOS channel images "
            "(d1-d3 overlays at 50%% opacity on d4), with a white scale bar. "
            "Per-channel files are chosen with Plate_R (raw) preferred over Plate_D "
            "(display); Plate_M (merged) exports are ignored."
        )
    )
    parser.add_argument("-W", type=int, required=True, help="Subpanel width in pixels")
    parser.add_argument("-H", type=int, required=True, help="Subpanel height in pixels")
    parser.add_argument("-X", type=int, required=True, help="Top-left X of subpanel")
    parser.add_argument("-Y", type=int, required=True, help="Top-left Y of subpanel")
    parser.add_argument(
        "-ScaleBar",
        "-SB",
        type=float,
        default=50.0,
        help="Scale bar length in um (default: 50)",
    )
    parser.add_argument(
        "-root_dir",
        default=".",
        help="Root directory to scan for image folders (default: .)",
    )
    parser.add_argument(
        "-output_name",
        default=None,
        help=(
            "Output file name for each processed folder. "
            "Default: W{W}_H{H}_{X}-{Y}_SB{ScaleBar}.tif"
        ),
    )
    parser.add_argument(
        "-d3_color",
        default="blue",
        help=(
            "Color for d3 channel (default: blue). "
            "Named values: blue, yellow, cyan, far-red, magenta, red, green, white, orange. "
            "You can also pass RGB as R,G,B (e.g. 255,255,0)."
        ),
    )
    return parser.parse_args()


def find_arial_font(size: int) -> ImageFont.FreeTypeFont:
    for path in ARIAL_CANDIDATES:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    raise RuntimeError(
        "Arial font not found. Install Arial or update ARIAL_CANDIDATES in script."
    )


def detect_magnification(folder_name: str) -> int:
    match = re.search(r"(\d+)\s*X", folder_name, re.IGNORECASE)
    if not match:
        raise ValueError(f"Could not detect magnification (e.g. 4X/10X/20X) in: {folder_name}")
    mag = int(match.group(1))
    if mag not in CALIBRATION:
        raise ValueError(
            f"Unsupported magnification {mag}X in '{folder_name}'. Supported: 4X, 10X, 20X."
        )
    return mag


def auto_tune_brightness_contrast(img_gray: Image.Image) -> Image.Image:
    tuned = ImageOps.autocontrast(img_gray)
    stat = ImageStatCompat(tuned)
    mean_value = stat.mean
    if mean_value <= 0:
        return tuned
    factor = max(0.5, min(2.0, 128.0 / mean_value))
    return ImageEnhance.Brightness(tuned).enhance(factor)


class ImageStatCompat:
    def __init__(self, image: Image.Image):
        hist = image.histogram()
        total = sum(hist)
        if total == 0:
            self.mean = 0.0
            return
        weighted = sum(i * count for i, count in enumerate(hist))
        self.mean = weighted / total


def parse_color(color_str: str) -> tuple[int, int, int]:
    lower = color_str.strip().lower()
    if lower in COLOR_MAP:
        return COLOR_MAP[lower]
    rgb_match = re.fullmatch(r"\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*", color_str)
    if rgb_match:
        rgb = tuple(int(v) for v in rgb_match.groups())
        if all(0 <= v <= 255 for v in rgb):
            return rgb
    raise ValueError(
        f"Unsupported color '{color_str}'. Use named colors "
        f"{', '.join(sorted(COLOR_MAP.keys()))} or R,G,B."
    )


def colorize_gray(img_gray: Image.Image, color: tuple[int, int, int]) -> Image.Image:
    gray = img_gray.convert("L")
    r = gray.point(lambda p: (p * color[0]) // 255)
    g = gray.point(lambda p: (p * color[1]) // 255)
    b = gray.point(lambda p: (p * color[2]) // 255)
    return Image.merge("RGB", (r, g, b))


def format_scale_for_filename(scale_um: float) -> str:
    if float(scale_um).is_integer():
        return str(int(scale_um))
    return str(scale_um).replace(".", "p")


def default_output_name(width: int, height: int, x: int, y: int, scale_um: float) -> str:
    scale_part = format_scale_for_filename(scale_um)
    return f"W{width}_H{height}_{x}-{y}_SB{scale_part}.tif"


def parse_evos_tif_name(low_name: str) -> tuple[str, str] | None:
    """
    Parse EVOS export stem: channel d0–d4 at end, and Plate_R / Plate_D / Plate_M
    (raw / display / merged). Returns (d_index, modality) with modality in
    {'r','d','m'}; legacy names without a plate token are treated as display ('d').
    """
    m_ch = re.search(r"(d[0-4])(?:\.[^.]+)?$", low_name)
    if not m_ch:
        return None
    dn = m_ch.group(1)
    m_plate = re.search(r"_plate_([dmr])_", low_name)
    if m_plate:
        mod = m_plate.group(1).lower()
    else:
        mod = "d"
    return dn, mod


def collect_channels(folder: Path) -> dict[str, Path]:
    """
    One Path per d0–d4: prefer Plate_R (raw) over Plate_D (display) for the same
    channel. Files with Plate_M (merged false-color stack) are ignored here so
    per-channel overlays use only raw/display single-channel exports.
    """
    rank = {"r": 0, "d": 1}
    buckets: dict[str, list[tuple[int, str, Path]]] = {}
    for tif in folder.iterdir():
        if not tif.is_file():
            continue
        suffix = tif.suffix.lower()
        if suffix not in (".tif", ".tiff"):
            continue
        low_name = tif.name.lower()
        parsed = parse_evos_tif_name(low_name)
        if not parsed:
            continue
        dn, mod = parsed
        if mod == "m":
            continue
        buckets.setdefault(dn, []).append((rank.get(mod, 1), tif.name.lower(), tif))

    out: dict[str, Path] = {}
    for dn, items in buckets.items():
        items.sort(key=lambda t: (t[0], t[1]))
        out[dn] = items[0][2]
    return out


def build_composite_rgb(
    folder: Path, d3_color: tuple[int, int, int]
) -> tuple[Image.Image, int]:
    """
    Build the full d4 + d1–d3 blend (same as process_folder before crop).
    Raises ValueError if required channels are missing.
    """
    channels = collect_channels(folder)
    if "d4" not in channels:
        raise ValueError(f"missing d4 in {folder}")
    if not any(channels.get(k) for k in ("d1", "d2", "d3")):
        raise ValueError(f"missing all d1/d2/d3 overlays in {folder}")

    mag = detect_magnification(folder.name)

    base = Image.open(channels["d4"]).convert("L")
    base = ImageOps.autocontrast(base).convert("RGB")

    composite = base
    for channel_name in ("d1", "d2", "d3"):
        if channel_name not in channels:
            continue
        overlay_path = channels[channel_name]
        overlay = Image.open(overlay_path).convert("L")
        overlay = auto_tune_brightness_contrast(overlay)
        if channel_name == "d1":
            overlay_rgb = colorize_gray(overlay, (255, 0, 0))
        elif channel_name == "d2":
            overlay_rgb = colorize_gray(overlay, (0, 255, 0))
        else:
            overlay_rgb = colorize_gray(overlay, d3_color)
        composite = Image.blend(composite, overlay_rgb, alpha=0.5)

    return composite, mag


def add_scale_bar(panel: Image.Image, scale_um: float, mag: int) -> Image.Image:
    um_ref, px_ref = CALIBRATION[mag]
    px_per_um = px_ref / um_ref
    bar_width = max(1, int(round(scale_um * px_per_um)))
    bar_height = 15
    margin = 20

    draw = ImageDraw.Draw(panel)
    font = find_arial_font(size=24)

    x0 = margin
    y0 = panel.height - margin - bar_height
    x1 = x0 + bar_width
    y1 = y0 + bar_height

    if x1 >= panel.width - margin:
        raise ValueError(
            f"Scale bar ({bar_width}px) too wide for panel width {panel.width}px."
        )
    if y0 <= margin:
        raise ValueError("Panel too short to place scale bar with configured margins.")

    draw.rectangle([x0, y0, x1, y1], fill="white")

    label = f"{int(scale_um) if float(scale_um).is_integer() else scale_um} um"
    text_bbox = draw.textbbox((0, 0), label, font=font)
    text_w = text_bbox[2] - text_bbox[0]
    text_h = text_bbox[3] - text_bbox[1]
    text_x = x0 + max(0, (bar_width - text_w) // 2)
    text_y = y0 - text_h - 8
    draw.text((text_x, text_y), label, fill="white", font=font)
    return panel


def process_folder(
    folder: Path,
    width: int,
    height: int,
    x: int,
    y: int,
    scale_um: float,
    output_name: str,
    d3_color: tuple[int, int, int],
) -> bool:
    try:
        composite, mag = build_composite_rgb(folder, d3_color)
    except ValueError as exc:
        print(f"ERROR: {exc}")
        return False

    if x < 0 or y < 0 or width <= 0 or height <= 0:
        raise ValueError("W/H must be > 0 and X/Y must be >= 0.")
    if x + width > composite.width or y + height > composite.height:
        raise ValueError(
            f"Crop rectangle ({x},{y},{width},{height}) exceeds image bounds "
            f"({composite.width}x{composite.height}) in {folder}."
        )

    panel = composite.crop((x, y, x + width, y + height))
    panel = add_scale_bar(panel, scale_um=scale_um, mag=mag)

    out_path = folder / output_name
    panel.save(out_path, format="TIFF")
    print(f"OK: {folder} -> {out_path.name}")
    return True


def main() -> int:
    args = parse_args()
    root = Path(args.root_dir).resolve()
    if not root.is_dir():
        print(f"ERROR: root directory not found: {root}", file=sys.stderr)
        return 1
    try:
        d3_color = parse_color(args.d3_color)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    output_name = args.output_name or default_output_name(
        width=args.W,
        height=args.H,
        x=args.X,
        y=args.Y,
        scale_um=args.ScaleBar,
    )

    candidate_folders = []
    for path in [root, *root.rglob("*")]:
        if not path.is_dir():
            continue
        channels = collect_channels(path)
        if channels:
            candidate_folders.append(path)

    if not candidate_folders:
        print("No folders with d0-d4 TIFF channels found.")
        return 1

    success = 0
    failed = 0
    for folder in sorted(candidate_folders):
        try:
            if process_folder(
                folder=folder,
                width=args.W,
                height=args.H,
                x=args.X,
                y=args.Y,
                scale_um=args.ScaleBar,
                output_name=output_name,
                d3_color=d3_color,
            ):
                success += 1
            else:
                failed += 1
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR: {folder}: {exc}")
            failed += 1

    print("\nDone.")
    print(f"Processed: {success}")
    print(f"Failed: {failed}")
    return 0 if success > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
