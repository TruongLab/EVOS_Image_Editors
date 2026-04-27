#!/usr/bin/env python3
"""
Build per-sample timeline figures: a horizontal day axis, and under each day a
grid of well columns (any plate format: 6w, 12w, 24w, 96w, etc.) with 4X / 10X /
20X snapshot panels per cell (same logic as make_superimposed_subpanels). Each
well row has its own day axis above it, with a horizontal rule between rows.

Only wells that have at least one acquisition anywhere on the timeline appear
as rows. For a given day, if that well has no data, the cell is left blank (no
“missing” tiles). If the well has data that day but is missing one or more
magnifications, gray placeholders are shown only for those missing objectives.

Before generating snapshots, run a crop preflight against raw d4 dimensions.
Default snapshot crop is 650×650 at (650,650) with 100 µm scale bar; if the crop
exceeds the raw d4, exit with a clear message unless -skip_snapshot_preflight.

Use -use_best_predicted (or -snapshot_glob) to assemble timelines from existing
BestPredictedSnapshot_W{W}_H{H}_*_SB*.tif files (see make_best_predicted_snapshot.py).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from make_superimposed_subpanels import (
    default_output_name,
    format_scale_for_filename,
    parse_color,
    process_folder,
    collect_channels,
)

MAGS: tuple[int, int, int] = (4, 10, 20)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Assemble a timeline map per sample from plate day folders.")
    p.add_argument(
        "-root_dir",
        default=".",
        help="Plate root (contains '… day N' folders). Default: .",
    )
    p.add_argument(
        "-out_dir",
        default="timeline_maps",
        help="Output directory for combined PNGs (under root by default is relative to cwd).",
    )
    p.add_argument(
        "-W", type=int, default=650, help="Snapshot crop width in pixels (default: 650)"
    )
    p.add_argument(
        "-H", type=int, default=650, help="Snapshot crop height in pixels (default: 650)"
    )
    p.add_argument("-X", type=int, default=650, help="Snapshot crop left (default: 650)")
    p.add_argument("-Y", type=int, default=650, help="Snapshot crop top (default: 650)")
    p.add_argument(
        "-SB",
        "-ScaleBar",
        type=float,
        default=100.0,
        dest="ScaleBar",
        help="Scale bar in µm for each panel (default: 100)",
    )
    p.add_argument(
        "-d3_color",
        default="blue",
        help="d3 color for make_superimposed_subpanels (default: blue).",
    )
    p.add_argument(
        "-cell_max_width",
        type=int,
        default=360,
        help="Max width in px for each 4X/10X/20X strip in the map (keeps the figure a reasonable size).",
    )
    p.add_argument(
        "-snapshots_only",
        action="store_true",
        help="Only run snapshot step; do not build composite PNGs.",
    )
    p.add_argument(
        "-no_snapshots",
        action="store_true",
        help="Only build composites from already-rendered snapshot TIFFs (must exist in each folder).",
    )
    p.add_argument(
        "-skip_snapshot_preflight",
        action="store_true",
        help="Do not check raw d4 bounds before snapshot (not recommended).",
    )
    p.add_argument(
        "-snapshot_glob",
        default=None,
        metavar="PATTERN",
        help=(
            "Per acquisition folder, load the first TIFF matching this glob (e.g. "
            "BestPredictedSnapshot_W650_H650_*_SB100.tif) instead of the fixed name "
            "from -W/-H/-X/-Y/-SB. Implies skipping snapshot generation and crop preflight."
        ),
    )
    p.add_argument(
        "-use_best_predicted",
        action="store_true",
        help=(
            "Shorthand: set -snapshot_glob to BestPredictedSnapshot_W{W}_H{H}_*_SB{scale}.tif "
            "from current -W/-H/-SB (same scale formatting as make_best_predicted_snapshot)."
        ),
    )
    return p.parse_args()


def parse_parent_day(name: str) -> tuple[str, int] | None:
    m = re.match(r"^(.+?)\s+day\s+(\d+)\s*$", name.strip(), re.I)
    if not m:
        return None
    return m.group(1).strip(), int(m.group(2))


def parse_mag_and_well(acq_name: str) -> tuple[int, str] | None:
    """
    Return (4|10|20, well_id) from folder names like '4X B1 …', '20XA12 …',
    '10X H06 …'. Well = row letter(s) + column number (no leading-zero padding
    in the canonical id, e.g. H06 -> H6).
    """
    m = re.search(
        r"(\d+)\s*[xX]\s*([A-Za-z]{1,3})([0-9]{1,2})\b",
        acq_name,
        re.I,
    )
    if not m:
        return None
    mag = int(m.group(1))
    if mag not in MAGS:
        return None
    letters = m.group(2).upper()
    num = int(m.group(3))
    if num < 1:
        return None
    well = f"{letters}{num}"
    return mag, well


def well_sort_key(well: str) -> tuple[str, int]:
    m = re.fullmatch(r"([A-Za-z]+)([0-9]+)", well)
    if not m:
        return (well, 0)
    return (m.group(1).upper(), int(m.group(2)))


def wells_union(by_day: dict[int, dict[str, dict[int, list[Path]]]]) -> list[str]:
    """Wells that appear on at least one day (any magnification)."""
    found: set[str] = set()
    for day_wells in by_day.values():
        found.update(day_wells.keys())
    return sorted(found, key=well_sort_key)


def build_index(
    root: Path,
) -> dict[str, dict[int, dict[str, dict[int, list[Path]]]]]:
    """
    sample -> day -> well -> mag -> [paths] (duplicates as list for user visibility).
    """
    out: dict[str, dict[int, dict[str, dict[int, list[Path]]]]] = {}
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        parsed = parse_parent_day(child.name)
        if not parsed:
            continue
        sample, day = parsed
        out.setdefault(sample, {}).setdefault(day, {})
        for acq in sorted(child.iterdir()):
            if not acq.is_dir():
                continue
            mw = parse_mag_and_well(acq.name)
            if not mw:
                continue
            mag, well = mw
            if not any(acq.glob("*.TIF")) and not any(acq.glob("*.tif")):
                continue
            ch = collect_channels(acq)
            if not ch:
                continue
            out[sample].setdefault(day, {}).setdefault(well, {}).setdefault(mag, []).append(acq)
    return out


def output_name_for_snapshot(
    w: int, h: int, x: int, y: int, scale_um: float, explicit: str | None
) -> str:
    if explicit:
        return explicit
    return default_output_name(w, h, x, y, scale_um)


def resolve_snapshot_tif(
    folder: Path, out_name: str | None, snapshot_glob: str | None
) -> Path | None:
    """Pick snapshot path: glob (first sorted match) or fixed out_name in folder."""
    if snapshot_glob:
        matches = sorted(folder.glob(snapshot_glob))
        return matches[0] if matches else None
    if not out_name:
        return None
    p = folder / out_name
    return p if p.is_file() else None


def preflight_crops(
    root: Path, w: int, h: int, x: int, y: int
) -> tuple[bool, str | None]:
    """Return (ok, error_message) using d4 from the first folder that has one."""
    for folder in root.rglob("*"):
        if not folder.is_dir():
            continue
        ch = collect_channels(folder)
        if "d4" not in ch:
            continue
        try:
            im = Image.open(ch["d4"])
        except OSError as exc:  # noqa: BLE001
            return False, f"Could not read d4: {ch['d4']}: {exc}"
        W, H = im.size
        if x < 0 or y < 0 or w <= 0 or h <= 0:
            return False, f"W/H must be > 0 and X/Y must be >= 0 (got {w}x{h} at {x},{y})"
        if x + w > W or y + h > H:
            return (
                False,
                f"Crop {w}x{h} at ({x},{y}) does not fit in {W}x{H} d4 in {folder}.\n"
                f"  Example: EVOS d4 is often 2048×1536, so y+h must be ≤ 1536; -Y 800 with -H 800 gives 1600 > 1536.\n"
                f"  Try e.g. -X 400 -Y 0 -W 1200 -H 1536 or -Y 368 -H 800.",
            )
        return True, None
    return False, "No d4 channel found under -root_dir for preflight."


def pick_folder(paths: list[Path]) -> Path:
    if len(paths) == 1:
        return paths[0]
    with_d4 = [p for p in paths if "d4" in collect_channels(p)]
    pool = with_d4 if with_d4 else paths
    return sorted(pool, key=lambda p: p.name)[0]


def run_snapshots(
    index: dict[str, dict[int, dict[str, dict[int, list[Path]]]]],
    w: int,
    h: int,
    x: int,
    y: int,
    scale_um: float,
    d3_rgb: tuple[int, int, int],
    out_name: str,
) -> tuple[int, int, list[str]]:
    ok, bad = 0, 0
    notes: list[str] = []
    for sample, days in index.items():
        for day, wells in days.items():
            for well, mags in wells.items():
                for mag, plist in mags.items():
                    folder = pick_folder(plist)
                    if len(plist) > 1:
                        notes.append(
                            f"Multiple folders for {sample} day{day} {well} {mag}X, using: {folder.name}"
                        )
                    if process_folder(
                        folder, w, h, x, y, scale_um, out_name, d3_rgb
                    ):
                        ok += 1
                    else:
                        bad += 1
    return ok, bad, notes


def find_arial(size: int) -> ImageFont.ImageFont:
    for path in (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
    ):
        try:
            return ImageFont.truetype(path, size=size)  # type: ignore[return-value]
        except OSError:
            continue
    return ImageFont.load_default()


def load_snapshot_image(
    folder: Path,
    cell_w: int,
    out_name: str | None,
    snapshot_glob: str | None,
) -> Image.Image | None:
    """
    Scale to `cell_w` width; height follows aspect ratio.
    Returns None if the snapshot TIFF is missing (same as “no acquisition” in the
    map: _build_cell will show a “no {mag}X” tile). A one-line note is printed to
    stderr so you can run make_timeline_map without -no_snapshots or fix out_name.
    """
    tif = resolve_snapshot_tif(folder, out_name, snapshot_glob)
    if tif is None or not tif.is_file():
        hint = snapshot_glob or (folder / (out_name or ""))
        print(f"Note: expected snapshot missing: {hint}", file=sys.stderr)
        return None
    im = Image.open(tif).convert("RGB")
    h = max(1, int(im.height * (cell_w / im.width)))
    return im.resize((cell_w, h), Image.Resampling.LANCZOS)


def _fit_panel_to_slot(im: Image.Image, slot_w: int, slot_h: int) -> Image.Image:
    """Letterbox so the panel is exactly slot_w×slot_h (same box for real images and placeholders)."""
    fit = ImageOps.contain(im, (slot_w, slot_h), Image.Resampling.LANCZOS)
    out = Image.new("RGB", (slot_w, slot_h), (255, 255, 255))
    ox = (slot_w - fit.width) // 2
    oy = (slot_h - fit.height) // 2
    out.paste(fit, (ox, oy))
    return out


def _missing_panel(slot_w: int, slot_h: int, text: str) -> Image.Image:
    out = Image.new("RGB", (slot_w, slot_h), (40, 40, 40))
    d = ImageDraw.Draw(out)
    f = find_arial(14)
    tw = _text_width(d, text, f)
    d.text(((slot_w - tw) // 2, (slot_h - 14) // 2), text, fill=(200, 200, 200), font=f)
    return out


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
    if hasattr(draw, "textlength"):
        return int(draw.textlength(text, font=font))  # type: ignore[no-untyped-call]
    x0, _y0, x1, _y1 = draw.textbbox((0, 0), text, font=font)
    return int(x1 - x0)


def _build_cell(
    by_day: dict[int, dict[str, dict[int, list[Path]]]],
    day: int,
    well: str,
    out_name: str | None,
    cell_w: int,
    snapshot_glob: str | None,
) -> Image.Image | None:
    """
    None if this well has no acquisitions on this day (leave blank in the grid).
    Otherwise stack 4X/10X/20X; use placeholders only for magnifications that
    are missing while at least one other mag exists for this well-day.
    """
    mags_d = by_day.get(day, {}).get(well, {})
    if not any(mags_d.get(m) for m in MAGS):
        return None
    f_lab = find_arial(12)
    raw: list[tuple[int, Image.Image | None]] = []
    for mag in MAGS:
        plist = mags_d.get(mag, [])
        if not plist:
            raw.append((mag, None))
        else:
            thumb = load_snapshot_image(
                pick_folder(plist), cell_w, out_name, snapshot_glob
            )
            raw.append((mag, thumb))

    heights = [im.height for _m, im in raw if im is not None]
    slot_h = max(heights) if heights else max(1, cell_w)
    slot_w = cell_w

    stack: list[tuple[int, Image.Image]] = []
    for mag, im in raw:
        if im is None:
            part = _missing_panel(slot_w, slot_h, f"no {mag}X")
        else:
            part = _fit_panel_to_slot(im, slot_w, slot_h)
        stack.append((mag, part))
    gap = 6
    wmax = max(p.width for _m, p in stack)
    total_h = sum(14 + p.height for _m, p in stack) + gap * (len(stack) - 1)
    cell = Image.new("RGB", (wmax, total_h), (255, 255, 255))
    d = ImageDraw.Draw(cell)
    y = 0
    for mag, part in stack:
        d.text((0, y), f"{well}  {mag}X", fill=(50, 50, 50), font=f_lab)
        cell.paste(part, (0, y + 14))
        y += 14 + part.height + gap
    return cell


def _draw_row_timeline(
    draw: ImageDraw.ImageDraw,
    y_top: int,
    col_x: list[int],
    col_w: list[int],
    days_sorted: list[int],
    f_axis: ImageFont.ImageFont,
    row_axis_h: int,
) -> None:
    """Day labels and horizontal axis aligned over one well row."""
    label_y = y_top + 2
    line_y = y_top + row_axis_h - 8
    x0 = col_x[0]
    x1 = col_x[-1] + col_w[-1]
    draw.line([(x0, line_y), (x1, line_y)], fill=(0, 0, 0), width=2)
    for di, d in enumerate(days_sorted):
        t = f"day {d}"
        tw = _text_width(draw, t, f_axis)
        cx = col_x[di] + (col_w[di] - tw) // 2
        draw.text((cx, label_y), t, fill=(0, 0, 0), font=f_axis)


def build_composite(
    sample: str,
    by_day: dict[int, dict[str, dict[int, list[Path]]]],
    out_name: str | None,
    cell_w: int,
    out_path: Path,
    snapshot_glob: str | None,
) -> None:
    days_sorted = sorted(by_day.keys())
    wells_list = wells_union(by_day)
    if not wells_list:
        print(f"Skipping composite (no wells with data): {sample}", file=sys.stderr)
        return

    margin = 12
    row_axis_h = 46
    between_row_sep_h = 10
    f_title = find_arial(18)
    f_axis = find_arial(15)
    f_well = find_arial(15)

    cells: dict[tuple[int, str], Image.Image | None] = {}
    for d in days_sorted:
        for wn in wells_list:
            cells[(d, wn)] = _build_cell(
                by_day, d, wn, out_name, cell_w, snapshot_glob
            )

    col_w: list[int] = []
    for d in days_sorted:
        widths = [cells[(d, wn)].width for wn in wells_list if cells[(d, wn)] is not None]
        col_w.append(max(widths) if widths else cell_w)

    row_h: list[int] = []
    for wn in wells_list:
        heights = [cells[(d, wn)].height for d in days_sorted if cells[(d, wn)] is not None]
        row_h.append(max(heights) if heights else 1)

    draw_tmp = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    left_well = max(36, max(_text_width(draw_tmp, wn, f_well) for wn in wells_list) + 8)

    col_x: list[int] = []
    x = left_well
    for di in range(len(days_sorted)):
        col_x.append(x)
        x += col_w[di] + margin
    total_w = x + margin
    title_block = margin + 28
    total_h = title_block + margin
    for ri in range(len(wells_list)):
        if ri > 0:
            total_h += 1 + between_row_sep_h
        total_h += row_axis_h + row_h[ri] + margin
    total_h += margin

    canvas = Image.new("RGB", (total_w, total_h), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    title_src = snapshot_glob or out_name or "snapshot"
    draw.text(
        (margin, 6),
        f"{sample}  —  {title_src}  (panel width {cell_w}px in map)",
        fill=0,
        font=f_title,
    )

    y = title_block + margin
    for ri, wn in enumerate(wells_list):
        if ri > 0:
            draw.line([(margin, y), (total_w - margin, y)], fill=(160, 160, 160), width=1)
            y += 1 + between_row_sep_h

        _draw_row_timeline(draw, y, col_x, col_w, days_sorted, f_axis, row_axis_h)
        y += row_axis_h

        x = left_well
        for di, d in enumerate(days_sorted):
            cw = col_w[di]
            cim = cells[(d, wn)]
            if cim is None:
                blank = Image.new("RGB", (cw, row_h[ri]), (255, 255, 255))
                canvas.paste(blank, (x, y))
            else:
                ox = x + (cw - cim.width) // 2
                oy = y + (row_h[ri] - cim.height) // 2
                canvas.paste(cim, (ox, oy))
            x += cw + margin
        draw.text((4, y + (row_h[ri] - 12) // 2), wn, fill=0, font=f_well)
        y += row_h[ri] + margin

    canvas.save(out_path, format="PNG", optimize=True)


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
    if args.no_snapshots and args.snapshots_only:
        print("ERROR: -no_snapshots and -snapshots_only are mutually exclusive.", file=sys.stderr)
        return 1
    if args.snapshot_glob and args.use_best_predicted:
        print(
            "ERROR: pass only one of -snapshot_glob or -use_best_predicted.",
            file=sys.stderr,
        )
        return 1

    snapshot_glob: str | None = args.snapshot_glob
    if args.use_best_predicted:
        sp = format_scale_for_filename(float(args.ScaleBar))
        snapshot_glob = (
            f"BestPredictedSnapshot_W{args.W}_H{args.H}_*_SB{sp}.tif"
        )

    out_name: str | None = None
    if snapshot_glob:
        out_name = None
    else:
        out_name = output_name_for_snapshot(
            args.W, args.H, args.X, args.Y, args.ScaleBar, explicit=None
        )

    skip_snapshots = args.no_snapshots or bool(snapshot_glob)
    if skip_snapshots and args.snapshots_only:
        print(
            "ERROR: -snapshots_only cannot be used with -snapshot_glob / -use_best_predicted.",
            file=sys.stderr,
        )
        return 1

    if not skip_snapshots and not args.skip_snapshot_preflight:
        ok, err = preflight_crops(root, args.W, args.H, args.X, args.Y)
        if not ok and err:
            print(f"Snapshot preflight failed:\n{err}", file=sys.stderr)
            return 1
        if not ok:
            print("Snapshot preflight failed.", file=sys.stderr)
            return 1

    index = build_index(root)
    if not index:
        print("No (sample, day) folders with parseable 4/10/20X wells found.", file=sys.stderr)
        return 1

    if not skip_snapshots:
        assert out_name is not None
        ok, bad, notes = run_snapshots(
            index, args.W, args.H, args.X, args.Y, float(args.ScaleBar), d3, out_name
        )
        for n in notes:
            print(n)
        print(f"Snapshots: OK {ok}, failed {bad}, file name: {out_name}")
        if args.snapshots_only:
            return 0 if bad == 0 else 1
    elif snapshot_glob:
        print(f"Using existing snapshots (glob): {snapshot_glob}")

    out_dir = (root / args.out_dir).resolve() if not Path(args.out_dir).is_absolute() else Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    for sample, by_day in index.items():
        tag = re.sub(r"[^\w.+-]+", "_", sample, flags=re.UNICODE).strip("_")
        outp = out_dir / f"timeline_{tag}.png"
        build_composite(
            sample, by_day, out_name, args.cell_max_width, outp, snapshot_glob
        )
        print(f"Wrote {outp}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
