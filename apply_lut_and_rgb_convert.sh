#!/usr/bin/env bash

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: apply_lut_and_rgb_convert.sh [ROOT_DIR] [D3_COLOR]

Recursively processes TIFF files under ROOT_DIR (default: .):
  d1–d4 single-channel exports: prefers *Plate_R_* (raw), else *Plate_D_* (display).
  Skips *Plate_M_* (merged false-color). Legacy names without Plate_* still match.

  d1 -> red LUT (R=intensity, G=0, B=0)
  d2 -> green LUT (R=0, G=intensity, B=0)
  d3 -> user-selected LUT color (default: blue)
  d4 -> RGB conversion only

D3_COLOR can be a named color:
  blue, yellow, cyan, far-red, magenta, red, green, white, orange
or an RGB triplet:
  R,G,B (e.g. 255,255,0)
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

ROOT_DIR="${1:-.}"
D3_COLOR="${2:-blue}"

processed_d1=0
processed_d2=0
processed_d3=0
processed_d4=0

# Print null-separated paths for channel dN: Plate_R first, else Plate_D, else legacy *dN.tif without Plate_*.
gather_channel_tifs() {
  local root="$1"
  local dn="$2"
  if find "$root" -type f \( -iname "*plate_r_*${dn}.tif" -o -iname "*plate_r_*${dn}.tiff" \) ! -iname "*plate_m_*" -print -quit 2>/dev/null | grep -q .; then
    find "$root" -type f \( -iname "*plate_r_*${dn}.tif" -o -iname "*plate_r_*${dn}.tiff" \) ! -iname "*plate_m_*" -print0 2>/dev/null
    return 0
  fi
  if find "$root" -type f \( -iname "*plate_d_*${dn}.tif" -o -iname "*plate_d_*${dn}.tiff" \) ! -iname "*plate_m_*" -print -quit 2>/dev/null | grep -q .; then
    find "$root" -type f \( -iname "*plate_d_*${dn}.tif" -o -iname "*plate_d_*${dn}.tiff" \) ! -iname "*plate_m_*" -print0 2>/dev/null
    return 0
  fi
  find "$root" -type f \( -iname "*${dn}.tif" -o -iname "*${dn}.tiff" \) ! -iname "*plate_*" -print0 2>/dev/null
}

process_file() {
  local file_path="$1"
  local mode="$2"
  local d3_color="$3"

  python3 - "$file_path" "$mode" "$d3_color" <<'PYCODE'
import sys
from PIL import Image

path = sys.argv[1]
mode = sys.argv[2]
d3_color_str = sys.argv[3]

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


def parse_color(color_str):
    lower = color_str.strip().lower()
    if lower in COLOR_MAP:
        return COLOR_MAP[lower]
    parts = [p.strip() for p in color_str.split(",")]
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        rgb = tuple(int(v) for v in parts)
        if all(0 <= v <= 255 for v in rgb):
            return rgb
    raise ValueError(
        "Unsupported d3 color. Use one of: "
        + ", ".join(sorted(COLOR_MAP))
        + " or R,G,B."
    )

img = Image.open(path)

if mode == "d1":
    gray = img.convert("L")
    zero = Image.new("L", gray.size, 0)
    out = Image.merge("RGB", (gray, zero, zero))
elif mode == "d2":
    gray = img.convert("L")
    zero = Image.new("L", gray.size, 0)
    out = Image.merge("RGB", (zero, gray, zero))
elif mode == "d3":
    gray = img.convert("L")
    r, g, b = parse_color(d3_color_str)
    r_chan = gray.point(lambda p: (p * r) // 255)
    g_chan = gray.point(lambda p: (p * g) // 255)
    b_chan = gray.point(lambda p: (p * b) // 255)
    out = Image.merge("RGB", (r_chan, g_chan, b_chan))
elif mode == "d4":
    out = img.convert("RGB")
else:
    raise ValueError(f"Unsupported mode: {mode}")

out.save(path, format="TIFF")
PYCODE
}

while IFS= read -r -d '' file; do
  process_file "$file" "d1" "$D3_COLOR"
  processed_d1=$((processed_d1 + 1))
  printf 'Processed d1: %s\n' "$file"
done < <(gather_channel_tifs "$ROOT_DIR" "d1")

while IFS= read -r -d '' file; do
  process_file "$file" "d2" "$D3_COLOR"
  processed_d2=$((processed_d2 + 1))
  printf 'Processed d2: %s\n' "$file"
done < <(gather_channel_tifs "$ROOT_DIR" "d2")

while IFS= read -r -d '' file; do
  process_file "$file" "d3" "$D3_COLOR"
  processed_d3=$((processed_d3 + 1))
  printf 'Processed d3 (%s): %s\n' "$D3_COLOR" "$file"
done < <(gather_channel_tifs "$ROOT_DIR" "d3")

while IFS= read -r -d '' file; do
  process_file "$file" "d4" "$D3_COLOR"
  processed_d4=$((processed_d4 + 1))
  printf 'Processed d4: %s\n' "$file"
done < <(gather_channel_tifs "$ROOT_DIR" "d4")

printf '\nDone.\n'
printf 'd1 files processed (red LUT + RGB): %d\n' "$processed_d1"
printf 'd2 files processed (green LUT + RGB): %d\n' "$processed_d2"
printf 'd3 files processed (custom LUT + RGB): %d\n' "$processed_d3"
printf 'd4 files processed (RGB only): %d\n' "$processed_d4"
