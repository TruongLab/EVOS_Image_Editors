#!/usr/bin/env bash

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: group_dirs_by_row_and_day.sh -start_date YYYYMMDD|MMDD [-root_dir PATH] [-A NAME] [-B NAME] [-C NAME] [-D NAME] [--dry-run|-n]

Groups subdirectories in root_dir into folders named:
  <row-label> day N

Rules:
- Extract date from directory name using the first .YYYY-MM-DD pattern.
- Compute N relative to -start_date as: day_index + 1.
- Override row labels with flags, e.g. -A a30iMac gives "a30iMac day N".
- Existing grouped folders (e.g. "20X A1.2026-04-23-20-19-22") are moved as a whole.
- Raw timestamp folders (e.g. "4X.2026-04-23-20-19-22") are split by TIFF well token
  (_A01f.., _B02f.., ...), then moved into:
  <row-label> day N/<mag> <well>.<canonical timestamp for that date+well+mag>
- For raw folders, all files for the same date + well + magnification are merged even
  if they came from different acquisition times.
- Use --dry-run (or -n) to preview moves without changing files.
EOF
}

start_date=""
root_dir="."
label_A="A"
label_B="B"
label_C="C"
label_D="D"
dry_run=0
canonical_map_file="$(mktemp)"
trap 'rm -f "$canonical_map_file"' EXIT

get_row_label() {
  local row="$1"
  case "$row" in
    A) printf '%s\n' "$label_A" ;;
    B) printf '%s\n' "$label_B" ;;
    C) printf '%s\n' "$label_C" ;;
    D) printf '%s\n' "$label_D" ;;
    *) printf '%s\n' "$row" ;;
  esac
}

resolve_start_epoch_for_dir_date() {
  local dir_date="$1"
  local start="$start_date"
  local local_start_epoch=""

  if [[ "$start" =~ ^[0-9]{8}$ ]]; then
    local_start_epoch="$(date -j -f "%Y%m%d" "$start" "+%s" 2>/dev/null || true)"
    printf '%s\n' "$local_start_epoch"
    return
  fi

  if [[ "$start" =~ ^[0-9]{4}$ ]]; then
    local year month day
    year="${dir_date:0:4}"
    month="${start:0:2}"
    day="${start:2:2}"
    local_start_epoch="$(date -j -f "%Y-%m-%d" "$year-$month-$day" "+%s" 2>/dev/null || true)"
    printf '%s\n' "$local_start_epoch"
    return
  fi

  printf '\n'
}

get_canonical_stamp() {
  local key="$1"
  local candidate="$2"
  local found_key found_stamp

  while IFS=$'\t' read -r found_key found_stamp; do
    if [[ "$found_key" == "$key" ]]; then
      printf '%s\n' "$found_stamp"
      return
    fi
  done < "$canonical_map_file"

  printf '%s\t%s\n' "$key" "$candidate" >> "$canonical_map_file"
  printf '%s\n' "$candidate"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -start_date|-startdate)
      if [[ $# -lt 2 ]]; then
        echo "Error: -start_date requires a value." >&2
        usage
        exit 1
      fi
      start_date="$2"
      shift 2
      ;;
    -root_dir)
      if [[ $# -lt 2 ]]; then
        echo "Error: -root_dir requires a value." >&2
        usage
        exit 1
      fi
      root_dir="$2"
      shift 2
      ;;
    -A)
      if [[ $# -lt 2 ]]; then
        echo "Error: -A requires a value." >&2
        usage
        exit 1
      fi
      label_A="$2"
      shift 2
      ;;
    -B)
      if [[ $# -lt 2 ]]; then
        echo "Error: -B requires a value." >&2
        usage
        exit 1
      fi
      label_B="$2"
      shift 2
      ;;
    -C)
      if [[ $# -lt 2 ]]; then
        echo "Error: -C requires a value." >&2
        usage
        exit 1
      fi
      label_C="$2"
      shift 2
      ;;
    -D)
      if [[ $# -lt 2 ]]; then
        echo "Error: -D requires a value." >&2
        usage
        exit 1
      fi
      label_D="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -n|--dry-run)
      dry_run=1
      shift
      ;;
    *)
      echo "Error: Unknown argument: $1" >&2
      usage
      exit 1
      ;;
  esac
done

if [[ -z "$start_date" ]]; then
  echo "Error: -start_date is required." >&2
  usage
  exit 1
fi

if ! [[ "$start_date" =~ ^([0-9]{8}|[0-9]{4})$ ]]; then
  echo "Error: -start_date must be YYYYMMDD or MMDD (e.g. 20260331 or 0331)." >&2
  exit 1
fi

if [[ ! -d "$root_dir" ]]; then
  echo "Error: root directory not found: $root_dir" >&2
  exit 1
fi

moved_count=0
skipped_count=0
split_count=0

while IFS= read -r -d '' dir_path; do
  dir_name="$(basename "$dir_path")"

  if ! [[ "$dir_name" =~ \.([0-9]{4}-[0-9]{2}-[0-9]{2}) ]]; then
    printf 'Skipping (no date): %s\n' "$dir_name"
    skipped_count=$((skipped_count + 1))
    continue
  fi
  dir_date="${BASH_REMATCH[1]}"

  dir_epoch="$(date -j -f "%Y-%m-%d" "$dir_date" "+%s" 2>/dev/null || true)"
  if [[ -z "$dir_epoch" ]]; then
    printf 'Skipping (invalid date): %s\n' "$dir_name"
    skipped_count=$((skipped_count + 1))
    continue
  fi

  start_epoch_for_dir="$(resolve_start_epoch_for_dir_date "$dir_date")"
  if [[ -z "$start_epoch_for_dir" ]]; then
    printf 'Skipping (invalid -start_date for date context): %s\n' "$dir_name"
    skipped_count=$((skipped_count + 1))
    continue
  fi

  day_offset_seconds=$((dir_epoch - start_epoch_for_dir))
  if (( day_offset_seconds < 0 )); then
    printf 'Skipping (before start date): %s\n' "$dir_name"
    skipped_count=$((skipped_count + 1))
    continue
  fi

  day_number=$((day_offset_seconds / 86400 + 1))

  # Existing grouped folder style: contains explicit A1/B2/etc token in folder name.
  if [[ "$dir_name" =~ ([A-Z])([0-9]+) ]]; then
    row="${BASH_REMATCH[1]}"
    row_label="$(get_row_label "$row")"
    target_group="$root_dir/$row_label day $day_number"

    if (( dry_run )); then
      printf 'DRY RUN: %s -> %s/\n' "$dir_name" "$target_group"
    else
      mkdir -p "$target_group"
      mv "$dir_path" "$target_group/"
      printf 'Moved: %s -> %s/\n' "$dir_name" "$target_group"
    fi
    moved_count=$((moved_count + 1))
    continue
  fi

  # Raw timestamp folder style: 4X.2026-... or 10X.2026-... etc.
  if ! [[ "$dir_name" =~ ^([0-9]+X)\.([0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{2}) ]]; then
    printf 'Skipping (no well token and not raw <mag>.<timestamp> folder): %s\n' "$dir_name"
    skipped_count=$((skipped_count + 1))
    continue
  fi

  mag_token="${BASH_REMATCH[1]}"
  timestamp_token="${BASH_REMATCH[2]}"

  moved_any_from_raw=0
  while IFS= read -r -d '' tif_path; do
    tif_name="$(basename "$tif_path")"
    if ! [[ "$tif_name" =~ _([A-Z])([0-9]{2})f[0-9]+d[0-9]+ ]]; then
      printf 'Skipping TIFF (no _A01f.. style well token): %s\n' "$tif_name"
      skipped_count=$((skipped_count + 1))
      continue
    fi

    row="${BASH_REMATCH[1]}"
    col_raw="${BASH_REMATCH[2]}"
    col_num=$((10#$col_raw))
    well="${row}${col_num}"

    row_label="$(get_row_label "$row")"
    target_group="$root_dir/$row_label day $day_number"

    canonical_key="${dir_date}|${mag_token}|${well}"
    canonical_stamp="$(get_canonical_stamp "$canonical_key" "$timestamp_token")"
    target_subdir="$target_group/$mag_token $well.$canonical_stamp"

    if (( dry_run )); then
      printf 'DRY RUN: %s -> %s/\n' "$tif_name" "$target_subdir"
    else
      mkdir -p "$target_subdir"
      mv "$tif_path" "$target_subdir/"
      printf 'Moved TIFF: %s -> %s/\n' "$tif_name" "$target_subdir"
    fi
    moved_any_from_raw=1
    split_count=$((split_count + 1))
  done < <(find "$dir_path" -type f \( -iname '*.tif' -o -iname '*.tiff' \) -print0)

  if (( moved_any_from_raw )); then
    if (( dry_run )); then
      printf 'DRY RUN: would remove empty source folder if no files remain: %s\n' "$dir_name"
    else
      rmdir "$dir_path" 2>/dev/null || true
    fi
  else
    printf 'Skipping (raw folder had no moveable TIFFs): %s\n' "$dir_name"
    skipped_count=$((skipped_count + 1))
  fi
done < <(find "$root_dir" -mindepth 1 -maxdepth 1 -type d -print0)

printf '\nDone.\n'
if (( dry_run )); then
  printf 'Mode: dry run (no changes made)\n'
fi
printf 'Moved: %d\n' "$moved_count"
printf 'Split TIFF files moved: %d\n' "$split_count"
printf 'Skipped: %d\n' "$skipped_count"
