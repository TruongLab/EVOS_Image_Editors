#!/usr/bin/env bash

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: group_dirs_by_row_and_day.sh -start_date YYYYMMDD [-root_dir PATH] [-A NAME] [-B NAME] [-C NAME] [-D NAME] [--dry-run|-n]

Groups subdirectories in root_dir into folders named:
  <row-label> day N

Rules:
- Extract date from directory name using the first .YYYY-MM-DD pattern.
- Detect row from directory name by finding the first uppercase A#/B#/C#/D# token (e.g. A1, C2, 20XD1).
- Compute N relative to -start_date as: day_index + 1.
- Override row labels with flags, e.g. -A a30iMac gives "a30iMac day N".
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

while [[ $# -gt 0 ]]; do
  case "$1" in
    -start_date)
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

if ! [[ "$start_date" =~ ^[0-9]{8}$ ]]; then
  echo "Error: -start_date must be in YYYYMMDD format." >&2
  exit 1
fi

if [[ ! -d "$root_dir" ]]; then
  echo "Error: root directory not found: $root_dir" >&2
  exit 1
fi

start_epoch="$(date -j -f "%Y%m%d" "$start_date" "+%s" 2>/dev/null || true)"
if [[ -z "$start_epoch" ]]; then
  echo "Error: invalid -start_date value: $start_date" >&2
  exit 1
fi

moved_count=0
skipped_count=0

while IFS= read -r -d '' dir_path; do
  dir_name="$(basename "$dir_path")"

  if ! [[ "$dir_name" =~ \.([0-9]{4}-[0-9]{2}-[0-9]{2}) ]]; then
    printf 'Skipping (no date): %s\n' "$dir_name"
    skipped_count=$((skipped_count + 1))
    continue
  fi
  dir_date="${BASH_REMATCH[1]}"

  if [[ "$dir_name" =~ ([ABCD])[0-9]+ ]]; then
    row="${BASH_REMATCH[1]}"
  else
    printf 'Skipping (no row A#/B#/C#/D# token): %s\n' "$dir_name"
    skipped_count=$((skipped_count + 1))
    continue
  fi

  dir_epoch="$(date -j -f "%Y-%m-%d" "$dir_date" "+%s" 2>/dev/null || true)"
  if [[ -z "$dir_epoch" ]]; then
    printf 'Skipping (invalid date): %s\n' "$dir_name"
    skipped_count=$((skipped_count + 1))
    continue
  fi

  day_offset_seconds=$((dir_epoch - start_epoch))
  if (( day_offset_seconds < 0 )); then
    printf 'Skipping (before start date): %s\n' "$dir_name"
    skipped_count=$((skipped_count + 1))
    continue
  fi

  day_number=$((day_offset_seconds / 86400 + 1))
  case "$row" in
    A) row_label="$label_A" ;;
    B) row_label="$label_B" ;;
    C) row_label="$label_C" ;;
    D) row_label="$label_D" ;;
    *)
      printf 'Skipping (unsupported row): %s\n' "$dir_name"
      skipped_count=$((skipped_count + 1))
      continue
      ;;
  esac

  target_group="$root_dir/$row_label day $day_number"

  if (( dry_run )); then
    printf 'DRY RUN: %s -> %s/\n' "$dir_name" "$target_group"
  else
    mkdir -p "$target_group"
    mv "$dir_path" "$target_group/"
    printf 'Moved: %s -> %s/\n' "$dir_name" "$target_group"
  fi
  moved_count=$((moved_count + 1))
done < <(find "$root_dir" -mindepth 1 -maxdepth 1 -type d -print0)

printf '\nDone.\n'
if (( dry_run )); then
  printf 'Mode: dry run (no changes made)\n'
fi
printf 'Moved: %d\n' "$moved_count"
printf 'Skipped: %d\n' "$skipped_count"
