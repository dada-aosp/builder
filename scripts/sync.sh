#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILDER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

# shellcheck source=../config/clo.env
source "${BUILDER_DIR}/config/clo.env"
# shellcheck source=/dev/null
[[ -f "${BUILDER_DIR}/config/local.env" ]] && source "${BUILDER_DIR}/config/local.env"

export PATH="${HOME}/.local/bin:${PATH}"

SYNC_JOBS="${SYNC_JOBS:-8}"
SRC_DIR="${WORKSPACE_DIR}/src"
KERNEL_DIR="${WORKSPACE_DIR}/kernel"
MANIFEST_URL="${DADA_GITHUB_URL}/manifest.git"

mkdir -p "${SRC_DIR}" "${KERNEL_DIR}"

if [[ -d "${SRC_DIR}/.repo" ]]; then
  echo "[INFO] Reverting local patches before repo sync..."
  "${SCRIPT_DIR}/apply-patches.sh" --src "${SRC_DIR}" --revert || true
fi

echo "[INFO] Syncing unified CLO + dada-aosp tree into ${SRC_DIR} ..."
(
  cd "${SRC_DIR}"
  repo init -u "${MANIFEST_URL}" -b "${MANIFEST_BRANCH}" -m default.xml --depth=1 --no-clone-bundle
  repo sync -c --no-tags --no-clone-bundle --optimized-fetch --prune -j"${SYNC_JOBS}"
)

echo "[INFO] Syncing sibling kernel workspace into ${KERNEL_DIR} ..."
(
  cd "${KERNEL_DIR}"
  repo init -u "${MANIFEST_URL}" -b "${MANIFEST_BRANCH}" -m kernel.xml --depth=1 --no-clone-bundle
  repo sync -c --no-tags --no-clone-bundle --optimized-fetch --prune -j4
)

if [[ "${WITH_GMS}" == "true" ]]; then
  if [[ -d "${GMS_CACHE_DIR}/gms" ]]; then
    mkdir -p "${SRC_DIR}/vendor/pixel"
    for pkg in gms launcher gsans sounds themepicker clocks; do
      if [[ -d "${GMS_CACHE_DIR}/${pkg}" ]]; then
        dst="${SRC_DIR}/vendor/pixel/${pkg}"
        [[ -L "${dst}" ]] && rm -f "${dst}"
        rsync -a --delete --exclude='.git' "${GMS_CACHE_DIR}/${pkg}/" "${dst}/"
      fi
    done
    if [[ -n "${BOOTANIMATION_ZIP:-}" && -f "${BOOTANIMATION_ZIP}" ]]; then
      mkdir -p "${SRC_DIR}/vendor/pixel/bootanimation"
      cp -f "${BOOTANIMATION_ZIP}" "${SRC_DIR}/vendor/pixel/bootanimation/bootanimation.zip"
    fi
    echo "[INFO] Synced local Pixel/GMS packages as real directories (gms, launcher, gsans, sounds, themepicker, clocks)."
  else
    echo "[WARN] GMS_CACHE_DIR (${GMS_CACHE_DIR}) missing gms/; building without GMS."
  fi
fi

echo "[INFO] Applying builder patches..."
"${SCRIPT_DIR}/apply-patches.sh" --src "${SRC_DIR}" --apply
echo "[INFO] Sync complete."
