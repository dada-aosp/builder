#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILDER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

# shellcheck source=../config/clo.env
source "${BUILDER_DIR}/config/clo.env"
# shellcheck source=/dev/null
[[ -f "${BUILDER_DIR}/config/local.env" ]] && source "${BUILDER_DIR}/config/local.env"

MODE="apply"
SRC_DIR="${WORKSPACE_DIR}/src"
PATCHES_DIR="${BUILDER_DIR}/patches"
BASE_REF="refs/dada-aosp/patch-base"

# Path allowlist: keep CLO upstream frameworks/build unpatched; Settings allowed strictly for CLC, BatteryInfo, and face-enroll preview fixes
ALLOWED_PREFIXES=(
  "hardware/qcom/"
  "vendor/qcom/opensource/"
  "device/qcom/"
  "bootable/recovery"
  "vendor/st/opensource/"
  "packages/apps/Settings"
)

usage() {
  cat <<USAGE
Usage: $(basename "$0") [--src <dir>] [--patches <dir>] [--check | --apply | --revert]
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --src) SRC_DIR="$2"; shift 2 ;;
    --patches) PATCHES_DIR="$2"; shift 2 ;;
    --check) MODE="check"; shift ;;
    --apply) MODE="apply"; shift ;;
    --revert) MODE="revert"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

is_allowed_repo() {
  local rel="$1"
  for prefix in "${ALLOWED_PREFIXES[@]}"; do
    if [[ "$rel" == "$prefix"* ]]; then
      return 0
    fi
  done
  return 1
}

if [[ ! -d "${PATCHES_DIR}" ]]; then
  echo "[INFO] No patches directory at ${PATCHES_DIR}; nothing to do."
  exit 0
fi

if ! git config user.name >/dev/null 2>&1; then
  export GIT_COMMITTER_NAME="${GIT_COMMITTER_NAME:-dada-aosp builder}"
  export GIT_AUTHOR_NAME="${GIT_AUTHOR_NAME:-dada-aosp builder}"
fi
if ! git config user.email >/dev/null 2>&1; then
  export GIT_COMMITTER_EMAIL="${GIT_COMMITTER_EMAIL:-builder@dada-aosp.local}"
  export GIT_AUTHOR_EMAIL="${GIT_AUTHOR_EMAIL:-builder@dada-aosp.local}"
fi

shopt -s nullglob
group_dirs=("${PATCHES_DIR}"/*/)
shopt -u nullglob

if [[ "${#group_dirs[@]}" -eq 0 ]]; then
  echo "[INFO] No patch groups configured (mode=${MODE})."
  exit 0
fi

for group_dir in "${group_dirs[@]}"; do
  group_name="$(basename "${group_dir}")"
  rel_repo="${group_name//__/\/}"
  if ! is_allowed_repo "${rel_repo}"; then
    echo "[ERROR] Patch target '${rel_repo}' is outside allowed HAL/vendor allowlist." >&2
    exit 1
  fi

  repo_dir="${SRC_DIR}/${rel_repo}"
  if [[ ! -d "${repo_dir}/.git" && ! -f "${repo_dir}/.git" ]]; then
    echo "[ERROR] Missing target git repo: ${repo_dir}" >&2
    exit 1
  fi

  shopt -s nullglob
  patch_files=("${group_dir}"*.patch)
  shopt -u nullglob
  [[ "${#patch_files[@]}" -eq 0 ]] && continue

  echo "[INFO] [${rel_repo}] (${#patch_files[@]} patch(es), mode=${MODE})"

  if [[ "${MODE}" == "revert" ]]; then
    if git -C "${repo_dir}" show-ref --verify --quiet "${BASE_REF}"; then
      base_sha="$(git -C "${repo_dir}" rev-parse "${BASE_REF}")"
      git -C "${repo_dir}" reset --hard "${base_sha}" >/dev/null
      git -C "${repo_dir}" clean -fd >/dev/null
      git -C "${repo_dir}" update-ref -d "${BASE_REF}"
      echo "  [REVERT] Restored ${rel_repo} to ${base_sha:0:12}"
    else
      echo "  [SKIP] No recorded patch base ref in ${rel_repo}"
    fi
    continue
  fi

  # Check if all patches in this group are already applied (handles stacked patches editing adjacent hunks)
  all_applied="true"
  for p in "${patch_files[@]}"; do
    if ! git -C "${repo_dir}" apply --reverse --check "$p" >/dev/null 2>&1; then
      all_applied="false"
      break
    fi
  done
  if [[ "${all_applied}" == "false" && "${#patch_files[@]}" -gt 1 ]]; then
    rev_tree="$(mktemp -d)"
    trap 'rm -rf "${rev_tree:-}" "${tmp_tree:-}" "${verify_base:-}" "${verify_head:-}"' EXIT
    git -C "${repo_dir}" archive HEAD | tar -x -C "${rev_tree}"
    all_applied="true"
    for (( idx=${#patch_files[@]}-1; idx>=0; idx-- )); do
      if ! git -C "${rev_tree}" apply --reverse "${patch_files[$idx]}" >/dev/null 2>&1; then
        all_applied="false"
        break
      fi
    done
    rm -rf "${rev_tree}"
    rev_tree=""
    trap - EXIT
  fi

  if [[ "${all_applied}" == "true" ]]; then
    if [[ "${MODE}" == "apply" ]] && ! git -C "${repo_dir}" show-ref --verify --quiet "${BASE_REF}"; then
      n_patches="${#patch_files[@]}"
      if ! cand_base="$(git -C "${repo_dir}" rev-parse --verify --quiet "HEAD~${n_patches}")"; then
        echo "  [ERROR] Patches already applied in ${rel_repo}, but ${BASE_REF} is missing and HEAD~${n_patches} does not exist." >&2
        exit 1
      fi
      verify_base="$(mktemp -d)"
      verify_head="$(mktemp -d)"
      trap 'rm -rf "${verify_base:-}" "${verify_head:-}"' EXIT
      git -C "${repo_dir}" archive "${cand_base}" | tar -x -C "${verify_base}"
      git -C "${repo_dir}" archive HEAD | tar -x -C "${verify_head}"
      git -C "${verify_base}" init -q
      git -C "${verify_base}" add -A
      git -C "${verify_base}" commit -q -m "base"
      backfill_ok="true"
      for p in "${patch_files[@]}"; do
        if ! git -C "${verify_base}" apply "$p" >/dev/null 2>&1; then
          backfill_ok="false"
          break
        fi
      done
      if [[ "${backfill_ok}" == "true" ]] && diff -rq -x .git "${verify_base}" "${verify_head}" >/dev/null 2>&1; then
        git -C "${repo_dir}" update-ref "${BASE_REF}" "${cand_base}"
        echo "  [BACKFILL] Verified HEAD~${n_patches} (${cand_base:0:12}) and recorded ${BASE_REF}"
      else
        rm -rf "${verify_base}" "${verify_head}"
        verify_base=""
        verify_head=""
        trap - EXIT
        echo "  [ERROR] Patches appear applied in ${rel_repo}, but replaying them on HEAD~${n_patches} does not match HEAD tree; cannot backfill ${BASE_REF}." >&2
        exit 1
      fi
      rm -rf "${verify_base}" "${verify_head}"
      verify_base=""
      verify_head=""
      trap - EXIT
    fi
    echo "  [SKIP] All patches already applied in ${rel_repo}"
    continue
  fi

  if [[ "${MODE}" == "check" ]]; then
    # Dry-run full series sequentially via a temporary index without touching worktree
    tmp_tree="$(mktemp -d)"
    trap 'rm -rf "${tmp_tree}"' EXIT
    git -C "${repo_dir}" archive HEAD | tar -x -C "${tmp_tree}"
    git -C "${tmp_tree}" init -q
    git -C "${tmp_tree}" add -A
    git -C "${tmp_tree}" commit -q -m "check-base"
    for p in "${patch_files[@]}"; do
      pname="$(basename "$p")"
      if git -C "${tmp_tree}" apply --reverse --check "$p" >/dev/null 2>&1; then
        echo "  [SKIP] Already applied: ${pname}"
        continue
      fi
      if git -C "${tmp_tree}" apply --check "$p" >/dev/null 2>&1; then
        git -C "${tmp_tree}" apply "$p"
        git -C "${tmp_tree}" add -A
        git -C "${tmp_tree}" commit -q -m "check-${pname}"
        echo "  [OK] Cleanly applies: ${pname}"
      else
        echo "  [ERROR] Conflict detected in ${rel_repo}: ${pname}" >&2
        git -C "${tmp_tree}" apply --check "$p" || true
        rm -rf "${tmp_tree}"
        tmp_tree=""
        trap - EXIT
        exit 1
      fi
    done
    rm -rf "${tmp_tree}"
    trap - EXIT
  else
    if ! git -C "${repo_dir}" show-ref --verify --quiet "${BASE_REF}"; then
      git -C "${repo_dir}" update-ref "${BASE_REF}" HEAD
    fi
    for p in "${patch_files[@]}"; do
      pname="$(basename "$p")"
      if git -C "${repo_dir}" apply --reverse --check "$p" >/dev/null 2>&1; then
        echo "  [SKIP] Already applied: ${pname}"
        continue
      fi
      echo "  [APPLY] ${pname}"
      if ! git -C "${repo_dir}" am --keep-cr "$p"; then
        git -C "${repo_dir}" am --abort >/dev/null 2>&1 || true
        echo "  [ERROR] Failed to apply ${pname} in ${rel_repo}" >&2
        exit 1
      fi
    done
  fi
done

echo "[INFO] Patch processing completed cleanly (mode=${MODE})."
