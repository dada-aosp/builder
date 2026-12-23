#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILDER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

EXTRA_SCAN_PATHS=()
STRICT_XML="false"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --extra-scan) EXTRA_SCAN_PATHS+=("$2"); shift 2 ;;
    --strict) STRICT_XML="true"; shift ;;
    *) echo "[ERROR] Unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [[ "${#EXTRA_SCAN_PATHS[@]}" -eq 0 ]]; then
  for sibling in \
    "${BUILDER_DIR}/../dada-aosp-repos/device_xiaomi_dada" \
    "${BUILDER_DIR}/../dada-aosp-repos/hardware_xiaomi" \
    "${BUILDER_DIR}/../dada-aosp-repos/manifest"; do
    if [[ -d "${sibling}" ]]; then
      EXTRA_SCAN_PATHS+=("$(cd "${sibling}" && pwd)")
    fi
  done
fi

echo "[INFO] 1/5 Shell syntax checks..."
for sh_file in "${BUILDER_DIR}"/scripts/*.sh; do
  bash -n "${sh_file}"
done
if command -v shellcheck >/dev/null 2>&1; then
  shellcheck -x -P "${BUILDER_DIR}/scripts" "${BUILDER_DIR}"/scripts/*.sh
else
  echo "[INFO] shellcheck not installed; bash -n passed."
fi

echo "[INFO] 2/5 Python syntax checks..."
python3 -m py_compile "${BUILDER_DIR}"/scripts/*.py "${BUILDER_DIR}"/tests/*.py

echo "[INFO] 3/5 Unit tests..."
python3 -m unittest discover -s "${BUILDER_DIR}/tests" -v

echo "[INFO] 4/5 Static repository hygiene lint..."
SCAN_ARGS=("${BUILDER_DIR}")
if [[ "${#EXTRA_SCAN_PATHS[@]}" -gt 0 ]]; then
  SCAN_ARGS+=("${EXTRA_SCAN_PATHS[@]}")
fi
python3 "${BUILDER_DIR}/scripts/lint_repo.py" "${SCAN_ARGS[@]}"

echo "[INFO] 5/5 XML well-formedness check..."
python3 - "${STRICT_XML}" "${#EXTRA_SCAN_PATHS[@]}" "${SCAN_ARGS[@]}" <<'PY'
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

strict_xml = sys.argv[1] == "true"
extra_count = int(sys.argv[2])
skip_dirs = {".git", ".repo", "out", ".agent", "__pycache__"}
checked = 0
errors = []
for root_arg in sys.argv[3:]:
    root = Path(root_arg)
    if not root.exists():
        continue
    for p in sorted(root.rglob("*.xml")):
        if any(part in skip_dirs for part in p.parts):
            continue
        checked += 1
        try:
            ET.parse(p)
        except Exception as exc:
            errors.append(f"{p}: {exc}")

if errors:
    for err in errors:
        print(f"[ERROR] Invalid XML: {err}", file=sys.stderr)
    sys.exit(1)
if checked == 0 and (strict_xml or extra_count > 0):
    print("[ERROR] XML check found 0 files despite --strict or extra/sibling repositories present.", file=sys.stderr)
    sys.exit(1)
print(f"[INFO] XML check PASS ({checked} file(s) valid)")
PY

echo "[INFO] All builder verification gates PASSED."
