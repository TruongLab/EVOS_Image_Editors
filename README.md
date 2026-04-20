# EVOS_Image_Editors

Tools for EVOS image processing:
- apply ImageJ-like color handling to channel files
- group experiment folders by row/day
- generate cropped, superimposed TIFF subpanels with scale bars

## Requirements

- Python 3.9+ recommended
- `pip`
- [Pillow](https://pypi.org/project/Pillow/)
- Bash (for `.sh` scripts)

## Python virtual environment setup

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install pillow
```

### Windows (PowerShell)

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install pillow
```

### Windows (Command Prompt)

```bat
py -m venv .venv
.venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install pillow
```

To leave the environment:

```bash
deactivate
```

## Scripts

### `apply_lut_and_rgb_convert.sh`

Recursively processes TIFF files under a root directory:
- files matching `*d1.TIF`: converted to grayscale then mapped to red LUT (`R=intensity, G=0, B=0`)
- files matching `*d2.TIF`: converted to grayscale then mapped to green LUT (`R=0, G=intensity, B=0`)
- files matching `*d3.TIF`: converted to grayscale then mapped to a user-selected LUT color (default: `blue`)
- files matching `*d4.TIF`: converted to RGB
- output is saved back to the original file path as TIFF

Run:

```bash
bash apply_lut_and_rgb_convert.sh /path/to/root_dir
```

Specify a custom `d3` color:

```bash
bash apply_lut_and_rgb_convert.sh /path/to/root_dir yellow
```

If no arguments are passed:
- root directory defaults to current directory (`.`)
- `d3` color defaults to `blue`

Accepted `d3` color values:
- named: `blue`, `yellow`, `cyan`, `far-red`, `magenta`, `red`, `green`, `white`, `orange`
- RGB triplet: e.g. `255,255,0`

---

### `group_dirs_by_row_and_day.sh`

Groups immediate subdirectories into folders named:

`<row-label> day N`

How it works:
- extracts date from the first `.YYYY-MM-DD` in each folder name
- detects row token from first `A#`, `B#`, `C#`, or `D#`
- computes day index using:
  - `N = ((folder_date - start_date) in days) + 1`
- optionally renames row labels with `-A`, `-B`, `-C`, `-D`

Run:

```bash
bash group_dirs_by_row_and_day.sh -start_date 20260301 -root_dir /path/to/root -n
```

Remove `-n` / `--dry-run` to perform actual moves.

Example with custom row labels:

```bash
bash group_dirs_by_row_and_day.sh \
  -start_date 20260301 \
  -root_dir /path/to/root \
  -A a30iMac -B b30iMac -C c30iMac -D d30iMac
```

Note: this script uses macOS `date -j` parsing flags.

---

### `make_superimposed_subpanels.py`

Creates cropped superimposed subpanels from EVOS TIFF channel folders:
- uses `d4` as grayscale base
- overlays available `d1`, `d2`, `d3` channels with `alpha=0.5`
  - `d1` -> red
  - `d2` -> green
  - `d3` -> configurable color (`-d3_color`)
- crops to `-W`, `-H`, `-X`, `-Y`
- adds a white scale bar and label
- saves one output TIFF per processed folder

Magnification is inferred from folder name (`4X`, `10X`, `20X` only).

Run:

```bash
python make_superimposed_subpanels.py \
  -W 900 -H 700 -X 100 -Y 80 \
  -ScaleBar 50 \
  -root_dir /path/to/root \
  -d3_color blue
```

Optional output filename override:

```bash
python make_superimposed_subpanels.py \
  -W 900 -H 700 -X 100 -Y 80 \
  -root_dir /path/to/root \
  -output_name custom_panel.tif
```

Accepted `-d3_color` values:
- named: `blue`, `yellow`, `cyan`, `far-red`, `magenta`, `red`, `green`, `white`, `orange`
- RGB triplet: e.g. `255,255,0`
