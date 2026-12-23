#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILDER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

# shellcheck source=../config/clo.env
source "${BUILDER_DIR}/config/clo.env"
# shellcheck source=/dev/null
[[ -f "${BUILDER_DIR}/config/local.env" ]] && source "${BUILDER_DIR}/config/local.env"

if grep -qi microsoft /proc/version 2>/dev/null; then
  PATH="$(python3 -c 'import os; print(":".join(x for x in os.environ.get("PATH","").split(":") if x and not x.startswith("/mnt/")))')"
fi
export PATH="${HOME}/.local/bin:${PATH}"

RUN_EXTRACT="false"
RUN_KERNEL="false"
CLEAN_OUT="false"
ALLOW_TESTKEY_AVB="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --extract) RUN_EXTRACT="true"; shift ;;
    --kernel) RUN_KERNEL="true"; shift ;;
    --jobs) BUILD_JOBS="$2"; shift 2 ;;
    --no-gms) WITH_GMS="false"; shift ;;
    --clean) CLEAN_OUT="true"; shift ;;
    --allow-testkey-avb) ALLOW_TESTKEY_AVB="true"; shift ;;
    *) echo "[ERROR] Unknown argument: $1" >&2; exit 2 ;;
  esac
done

SRC_DIR="${WORKSPACE_DIR}/src"
KERNEL_DIR="${WORKSPACE_DIR}/kernel"
KERNEL_DIST_DIR="${WORKSPACE_DIR}/out-kernel"
DEVICE_DIR="${SRC_DIR}/device/xiaomi/dada"

if [[ ! -d "${DEVICE_DIR}" ]]; then
  echo "[ERROR] Missing ${DEVICE_DIR}. Run scripts/sync.sh first." >&2
  exit 1
fi

if [[ "${RUN_EXTRACT}" == "true" || ! -f "${SRC_DIR}/vendor/xiaomi/dada/dada-vendor.mk" ]]; then
  echo "[INFO] Extracting stock HyperOS blobs and firmware..."
  SEED_ARGS=()
  if [[ -n "${SEED_VENDOR_DIRS:-}" ]]; then
    # shellcheck disable=SC2206
    SEED_ARGS=(--seed-from ${SEED_VENDOR_DIRS})
  fi
  python3 "${DEVICE_DIR}/tools/extract/extract_blobs.py" \
    --firmware-cache "${FIRMWARE_CACHE_DIR}" \
    --out-vendor "${SRC_DIR}/vendor/xiaomi/dada" \
    --src-root "${SRC_DIR}" \
    "${SEED_ARGS[@]}"
fi

if [[ "${RUN_KERNEL}" == "true" || ! -f "${KERNEL_DIST_DIR}/Image" ]]; then
  echo "[INFO] Building standalone CLO kernel, DTBs, DTBO, and out-of-tree modules..."
  "${DEVICE_DIR}/tools/kernel/build-kernel.sh" \
    --src-root "${SRC_DIR}" \
    --kernel-root "${KERNEL_DIR}" \
    --out-dir "${KERNEL_DIST_DIR}" \
    --jobs "${BUILD_JOBS}"
fi

echo "[INFO] Applying minimal CLO HAL patches..."
"${BUILDER_DIR}/scripts/apply-patches.sh" --apply

echo "[INFO] Staging prebuilt kernel artifacts into device/xiaomi/dada/prebuilt-kernel..."
PREBUILT_STAGE="${DEVICE_DIR}/prebuilt-kernel"
mkdir -p "${PREBUILT_STAGE}"
rsync -a --delete \
  --exclude='obj/' --exclude='staging/' --exclude='dtb_base/' \
  --exclude='dtb_techpack/' --exclude='dtb_merged/' --exclude='host-bin/' --exclude='sm8750-modules/' \
  "${KERNEL_DIST_DIR}/" "${PREBUILT_STAGE}/"

export DADA_KERNEL_PREBUILT_DIR="device/xiaomi/dada/prebuilt-kernel"
export DADA_WITH_GMS="${WITH_GMS}"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
export BUILD_NUMBER="dada.${STAMP}"
export BUILD_USERNAME="builder"
export BUILD_HOSTNAME="dada-aosp"
export SDCLANG="${SDCLANG:-false}"
export SDCLANG_CONFIG="${SDCLANG_CONFIG:-device/xiaomi/dada/build/sdclang_config.json}"
export SDCLANG_CONFIG_AOSP="${SDCLANG_CONFIG_AOSP:-device/xiaomi/dada/build/sdclang_config.json}"
export SDCLANG_AE_CONFIG="${SDCLANG_AE_CONFIG:-device/xiaomi/dada/build/sdclang_ae_config.json}"

echo "[INFO] Building ${BUILD_TARGET}-${BUILD_RELEASE}-${BUILD_VARIANT} (jobs=${BUILD_JOBS}, gms=${WITH_GMS}, build=${BUILD_NUMBER})..."
(
  cd "${SRC_DIR}"
  set +u
  # shellcheck disable=SC1091
  source build/envsetup.sh
  lunch "${BUILD_TARGET}-${BUILD_RELEASE}-${BUILD_VARIANT}"
  set -u
  if [[ "${CLEAN_OUT}" == "true" ]]; then
    m installclean
  fi
  # Purge stale Make identity files that ignore BUILD_NUMBER changes on incremental builds; keep build_fingerprint*.txt (Kati rewrites it)
  rm -rf \
    "out/target/product/${BUILD_TARGET}/misc_info.txt" \
    "out/target/product/${BUILD_TARGET}/vendor/build.prop" \
    "out/target/product/${BUILD_TARGET}/obj/PACKAGING/target_files_intermediates"
  m -j"${BUILD_JOBS}" target-files-package otatools
)

EXPORT_DIR="${ARTIFACT_DIR}/${STAMP}"
mkdir -p "${EXPORT_DIR}"

TF_DIR="${SRC_DIR}/out/target/product/${BUILD_TARGET}/obj/PACKAGING/target_files_intermediates"
TARGET_FILES_ZIP="${TF_DIR}/${BUILD_TARGET}-target_files-${BUILD_NUMBER}.zip"
if [[ ! -f "${TARGET_FILES_ZIP}" ]]; then
  TARGET_FILES_ZIP="${TF_DIR}/${BUILD_TARGET}-target_files.zip"
fi
if [[ ! -f "${TARGET_FILES_ZIP}" ]]; then
  TARGET_FILES_ZIP="$(find "${TF_DIR}" -maxdepth 1 -name "*-target_files*.zip" -printf "%T@ %p\n" | sort -nr | head -n 1 | cut -d" " -f2-)"
fi
SIGNED_TF="${EXPORT_DIR}/${BUILD_TARGET}-signed-target_files.zip"
SIGNED_OTA="${EXPORT_DIR}/dada-aosp-17.0-${STAMP}.zip"

if [[ ! -f "${CERT_DIR}/releasekey.pk8" ]]; then
  echo "[ERROR] Missing release signing keys in ${CERT_DIR}" >&2
  exit 1
fi

echo "[INFO] Signing target_files with ${CERT_DIR} ..."
(
  cd "${SRC_DIR}"
  export PATH="${SRC_DIR}/prebuilts/jdk/jdk21/linux-x86/bin:${SRC_DIR}/out/host/linux-x86/bin:${PATH}"
  export TMPDIR="${WORKSPACE_DIR}/.tmp"
  mkdir -p "${TMPDIR}"

  if [[ -e "${SRC_DIR}/dada_certs" && ! -L "${SRC_DIR}/dada_certs" ]]; then
    echo "[ERROR] Refusing to overwrite non-symlink path ${SRC_DIR}/dada_certs" >&2
    exit 1
  fi
  trap 'rm -f "${SRC_DIR}/dada_certs"; rm -rf "${TMPDIR}"' EXIT
  ln -sfn "${CERT_DIR}" "${SRC_DIR}/dada_certs"
  REL_CERT_DIR="dada_certs"

  AVB_PEM="${CERT_DIR}/avb_rsa4096.pem"
  if [[ ! -f "${AVB_PEM}" && -f "${CERT_DIR}/avb.pk8" ]]; then
    openssl pkcs8 -inform DER -in "${CERT_DIR}/avb.pk8" -nocrypt -out "${AVB_PEM}"
    chmod 600 "${AVB_PEM}"
  fi
  AVB_ARGS=()
  if [[ -f "${AVB_PEM}" ]]; then
    REL_AVB_PEM="${REL_CERT_DIR}/avb_rsa4096.pem"
    AVB_ARGS+=(
      --avb_vbmeta_key "${REL_AVB_PEM}" --avb_vbmeta_algorithm SHA256_RSA4096
      --avb_vbmeta_system_key "${REL_AVB_PEM}" --avb_vbmeta_system_algorithm SHA256_RSA4096
      --avb_boot_key "${REL_AVB_PEM}" --avb_boot_algorithm SHA256_RSA4096
      --avb_recovery_key "${REL_AVB_PEM}" --avb_recovery_algorithm SHA256_RSA4096
    )
  elif [[ "${ALLOW_TESTKEY_AVB}" == "true" ]]; then
    echo "[WARN] Missing ${AVB_PEM}; signing AVB with AOSP testkey (--allow-testkey-avb)." >&2
  else
    echo "[ERROR] Missing private AVB key ${AVB_PEM} (and ${CERT_DIR}/avb.pk8). Pass --allow-testkey-avb to override." >&2
    exit 1
  fi

  out/host/linux-x86/bin/sign_target_files_apks \
    -o -d "${REL_CERT_DIR}" \
    "${AVB_ARGS[@]}" \
    --extra_apks AdServicesApk.apk="${REL_CERT_DIR}/releasekey" \
    --extra_apks FederatedCompute.apk="${REL_CERT_DIR}/releasekey" \
    --extra_apks HalfSheetUX.apk="${REL_CERT_DIR}/releasekey" \
    --extra_apks HealthConnectBackupRestore.apk="${REL_CERT_DIR}/releasekey" \
    --extra_apks HealthConnectController.apk="${REL_CERT_DIR}/releasekey" \
    --extra_apks OsuLogin.apk="${REL_CERT_DIR}/releasekey" \
    --extra_apks SafetyCenterResources.apk="${REL_CERT_DIR}/releasekey" \
    --extra_apks ServiceConnectivityResources.apk="${REL_CERT_DIR}/releasekey" \
    --extra_apks ServiceUwbResources.apk="${REL_CERT_DIR}/releasekey" \
    --extra_apks ServiceWifiResources.apk="${REL_CERT_DIR}/releasekey" \
    --extra_apks WifiDialog.apk="${REL_CERT_DIR}/releasekey" \
    "${TARGET_FILES_ZIP}" "${SIGNED_TF}"

  out/host/linux-x86/bin/ota_from_target_files \
    -k "${REL_CERT_DIR}/releasekey" \
    --block \
    "${SIGNED_TF}" "${SIGNED_OTA}"

  echo "[INFO] Running post-build artifact verification gates..."
  python3 - \
    "${SIGNED_TF}" \
    "${SIGNED_OTA}" \
    "${BUILD_NUMBER}" \
    "${CERT_DIR}" \
    "${AVB_PEM}" \
    "${ALLOW_TESTKEY_AVB}" \
    "${WITH_GMS}" \
    "${SRC_DIR}/out/host/linux-x86/bin/avbtool" \
    "${TMPDIR}" <<'PY'
import hashlib
import io
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

signed_tf = Path(sys.argv[1])
signed_ota = Path(sys.argv[2])
build_number = sys.argv[3]
cert_dir = Path(sys.argv[4])
avb_pem = Path(sys.argv[5])
allow_testkey_avb = sys.argv[6] == "true"
with_gms = sys.argv[7] == "true"
avbtool = sys.argv[8]
tmpdir = Path(sys.argv[9])

errors: list[str] = []

# 1. OTA metadata post-build-incremental
with zipfile.ZipFile(signed_ota) as oz:
    meta = oz.read("META-INF/com/android/metadata").decode("utf-8", errors="replace")
    m = re.search(r"^post-build-incremental=(.+)$", meta, re.M)
    if not m or m.group(1).strip() != build_number:
        errors.append(f"OTA metadata post-build-incremental mismatch: got {m.group(1).strip() if m else None}, expected {build_number}")

gate_dir = tmpdir / "gate_imgs"
if gate_dir.exists():
    shutil.rmtree(gate_dir)
gate_dir.mkdir(parents=True)

try:
    with zipfile.ZipFile(signed_tf) as zf:
        names = zf.namelist()

        # 2. All **/build.prop and RECOVERY/RAMDISK/prop.default carry single BUILD_NUMBER
        prop_members = [n for n in names if n.endswith("/build.prop") or n == "RECOVERY/RAMDISK/prop.default"]
        if len(prop_members) < 10:
            errors.append(f"Expected >=10 build.prop/prop.default members in signed target_files, found {len(prop_members)}")
        for pm in prop_members:
            txt = zf.read(pm).decode("utf-8", errors="replace")
            for ln in txt.splitlines():
                if re.match(r"^ro\.(?:[a-z0-9_]+\.)*build\.(?:fingerprint|version\.incremental)=", ln):
                    if build_number not in ln:
                        errors.append(f"Stale BUILD_NUMBER in {pm}: {ln}")

        # 3. All AB IMAGES/*.img (skip super_empty.img) carry single BUILD_NUMBER; vbmeta Flags==3 & AVB pubkey SHA-1
        img_members = sorted(n for n in names if n.startswith("IMAGES/") and n.endswith(".img") and n != "IMAGES/super_empty.img")
        if len(img_members) < 14:
            errors.append(f"Expected >=14 AB partition images in signed target_files, found {len(img_members)}")
        avb_checked = 0
        for im in img_members:
            out_img = gate_dir / Path(im).name
            out_img.write_bytes(zf.read(im))
            res = subprocess.run([avbtool, "info_image", "--image", str(out_img)], capture_output=True, text=True, check=False)
            if res.returncode != 0:
                errors.append(f"avbtool info_image failed on {im}: {res.stderr.strip()}")
                continue
            avb_checked += 1
            info = res.stdout
            for m_fp in re.finditer(r"Prop:\s+com\.android\.build\.[a-z0-9_]+\.fingerprint\s+->\s+'([^']+)'", info):
                if build_number not in m_fp.group(1):
                    errors.append(f"Stale AVB fingerprint in {im}: {m_fp.group(1)}")
            if im == "IMAGES/vbmeta.img":
                header = info.split("Descriptors:", 1)[0]
                if not re.search(r"^Flags:\s+3\s*$", header, re.M):
                    errors.append(f"vbmeta.img top-level Flags != 3:\n{header}")
                if not allow_testkey_avb:
                    m_pk = re.search(r"^Public key \(sha1\):\s*([0-9a-fA-F]{40})\s*$", header, re.M)
                    pk_bytes = subprocess.check_output([avbtool, "extract_public_key", "--key", str(avb_pem), "--output", "-"])
                    exp_sha1 = hashlib.sha1(pk_bytes).hexdigest()
                    if not m_pk or m_pk.group(1).lower() != exp_sha1:
                        errors.append(f"vbmeta.img pubkey sha1 mismatch: got {m_pk.group(1) if m_pk else None}, expected {exp_sha1}")
                else:
                    print("[WARN] Skipping vbmeta private public-key check (--allow-testkey-avb).")

        # 4. All */otacerts.zip path and certificate match
        otacert_members = sorted(n for n in names if n.endswith("/otacerts.zip"))
        for req_ota in ("SYSTEM/etc/security/otacerts.zip", "RECOVERY/RAMDISK/system/etc/security/otacerts.zip"):
            if req_ota not in otacert_members:
                errors.append(f"Missing expected {req_ota} in signed target_files")
        expected_cert_bytes = (cert_dir / "releasekey.x509.pem").read_bytes()
        for om in otacert_members:
            with zipfile.ZipFile(io.BytesIO(zf.read(om))) as cz:
                cnames = cz.namelist()
                if cnames != ["dada_certs/releasekey.x509.pem"]:
                    errors.append(f"Unexpected otacerts.zip member list in {om}: {cnames}")
                for cn in cnames:
                    if cn.startswith("/") or "home/" in cn.lower() or not cn.startswith("dada_certs/"):
                        errors.append(f"Non-relative or host path leaked in {om}: {cn}")
                if "dada_certs/releasekey.x509.pem" in cnames:
                    if cz.read("dada_certs/releasekey.x509.pem") != expected_cert_bytes:
                        errors.append(f"Certificate byte mismatch in {om}")

        # 5. SnapDMAAllocator SMMU proxy compiled in
        snap_member = "VENDOR/lib64/vendor.qti.hardware.display.snapalloc-impl.so"
        if snap_member not in names:
            errors.append(f"Missing {snap_member} in signed target_files")
        elif b"Failed to open smmu proxy node" not in zf.read(snap_member):
            errors.append(f"{snap_member} missing TARGET_USES_SMMU_PROXY code path")

        # 6. Audio hygiene when GMS Pixel sounds are enabled
        if with_gms:
            forbidden_aosp_audio = {"OnTheHunt.ogg", "Alarm_Classic.ogg", "Ring_Synth_04.ogg", "ANDROMEDA.ogg", "Argon.ogg"}
            for n in names:
                for sub in ("PRODUCT/media/audio/ringtones/", "PRODUCT/media/audio/notifications/", "PRODUCT/media/audio/alarms/"):
                    if n.startswith(sub) and Path(n).name in forbidden_aosp_audio:
                        errors.append(f"AOSP sound leaked into product audio: {n}")
            for req_ui in ("PRODUCT/media/audio/ui/KeypressInvalid.ogg", "PRODUCT/media/audio/ui/Trusted.ogg"):
                if req_ui not in names:
                    errors.append(f"Missing required framework UI sound: {req_ui}")
            if "VENDOR/build.prop" in names:
                vprop = zf.read("VENDOR/build.prop").decode("utf-8", errors="replace")
                for bad in ("OnTheHunt.ogg", "Alarm_Classic.ogg"):
                    if re.search(rf"^ro\.config\.\w+={re.escape(bad)}$", vprop, re.M):
                        errors.append(f"Dead AOSP audio default leaked into VENDOR/build.prop: {bad}")
finally:
    shutil.rmtree(gate_dir, ignore_errors=True)

if errors:
    for e in errors:
        print(f"[ERROR] Post-build gate: {e}", file=sys.stderr)
    sys.exit(1)

print(
    f"[INFO] Post-build gates PASS (build={build_number}, props={len(prop_members)}, "
    f"avb_imgs={avb_checked}, otacerts={len(otacert_members)}, smmu_proxy=ok, gms_audio={with_gms})"
)
PY
)

sha256sum "${SIGNED_OTA}" > "${EXPORT_DIR}/SHA256SUMS.txt"
rm -f "${SIGNED_TF}"
echo "[INFO] Signed OTA ready: ${SIGNED_OTA}"
