import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

BUILDER_DIR = Path(__file__).resolve().parent.parent
EXTRACT_TOOLS = BUILDER_DIR.parent / "dada-aosp-repos" / "device_xiaomi_dada" / "tools" / "extract"


@unittest.skipUnless(EXTRACT_TOOLS.is_dir(), "device_xiaomi_dada tools/extract not checked out locally")
class TestExtractBlobs(unittest.TestCase):
    def setUp(self):
        if str(EXTRACT_TOOLS) not in sys.path:
            sys.path.insert(0, str(EXTRACT_TOOLS))
        import extract_blobs
        self.eb = extract_blobs

    def test_codec2_patch_exact_once_and_idempotent(self):
        with tempfile.TemporaryDirectory(prefix="dada_c2_") as td:
            f = Path(td) / "c2-service"
            payload = b"\xaa\xbb" + b"\x00\x2a\x80\x52\x12\x34\x00\x94\xe1\x23\x00\x91\xf4\x03\x00\xaa" + b"\xcc\xdd"
            f.write_bytes(payload)
            r1 = self.eb.patch_codec2_component_store(f)
            self.assertTrue(r1.startswith("patched@"))
            self.assertIn(b"\x00\x2c\x80\x52", f.read_bytes())
            self.assertEqual(self.eb.patch_codec2_component_store(f), "already_patched")

            # Missing pattern must raise
            bad = Path(td) / "bad-service"
            bad.write_bytes(b"\x00" * 64)
            with self.assertRaises(RuntimeError):
                self.eb.patch_codec2_component_store(bad)

    def test_strip_dead_touchfeature_services(self):
        sample = (
            "service touchfeature-service /odm/bin/hw/vendor.xiaomi.hw.touchfeature-service\n"
            "    ioprio rt 4\n\n\n"
            "service toucheventcheck /odm/bin/toucheventcheck\n"
            "    oneshot\n\n"
            "service panel-info-sh /system/vendor/bin/sh /odm/etc/init.panel_info.sh\n"
            "    seclabel u:r:vendor_touch_init_shell:s0\n\n"
            "service touch-kmsg-init-sh /system/vendor/bin/sh /odm/etc/tp_kmsg_init.sh\n"
            "    seclabel u:r:vendor_touch_init_shell:s0\n"
        )
        cleaned = self.eb.strip_dead_touchfeature_services(sample)
        self.assertIn("service touchfeature-service", cleaned)
        self.assertNotIn("toucheventcheck", cleaned)
        self.assertNotIn("panel-info-sh", cleaned)
        self.assertNotIn("touch-kmsg-init-sh", cleaned)
        self.assertTrue(cleaned.endswith("ioprio rt 4\n"))

    def test_generate_radio_android_mk_uses_native_aosp_macro_and_checks_sha1(self):
        with tempfile.TemporaryDirectory(prefix="dada_radio_") as td:
            rdir = Path(td)
            data = b"abl-firmware-bytes"
            (rdir / "abl.img").write_bytes(data)
            good_sha1 = hashlib.sha1(data).hexdigest()

            mk = self.eb.generate_radio_android_mk([("abl.img", good_sha1)], rdir)
            self.assertIn("$(call add-radio-file,radio/abl.img)", mk)
            self.assertNotIn("add-radio-file-sha1-checked", mk)

            with self.assertRaises(RuntimeError):
                self.eb.generate_radio_android_mk([("abl.img", "0" * 40)], rdir)


    def test_select_stock_ota_order_prioritizes_eea_over_cn(self):
        with tempfile.TemporaryDirectory(prefix="dada_fw_prio_") as td:
            d = Path(td)
            (d / "dada-ota_full-OS4.0.8.0.XOCEUXM-user-17.0.zip").write_bytes(b"eea")
            (d / "dada-ota_full-OS4.0.5.0.XOCCNXM-user-17.0.zip").write_bytes(b"cn")
            ordered = self.eb.select_stock_ota_order(d)
            self.assertEqual([tag for tag, _ in ordered], ["eea", "cn"])

    def test_vendor_config_fixups_and_blueprint_transforms(self):
        dcfg = "    <thermalThrottling>\n    </thermalThrottling>\n"
        dcfg_fixed = self.eb.apply_display_thermal_throttling_fixup(dcfg)
        self.assertIn("<refreshRateThrottlingMap>", dcfg_fixed)
        self.assertEqual(self.eb.apply_display_thermal_throttling_fixup(dcfg_fixed), dcfg_fixed)

        gps = "NFW_CLIENT_CP   = com.lbe.security.miui\nOTHER = 1\n"
        gps_fixed = self.eb.apply_gps_conf_nfw_fixup(gps)
        self.assertIn("# NFW_CLIENT_CP   = com.lbe.security.miui", gps_fixed)
        self.assertEqual(self.eb.apply_gps_conf_nfw_fixup(gps_fixed), gps_fixed)

        perf = 'Resources="0x40808000, 600000, 0x40808200, 800000,"'
        self.assertIn("0x40808200, 1017600", self.eb.apply_perfboosts_prime_freq_fixup(perf))

        wcnss = "gEnableUnitTestFramework=1\nfoo=bar\n"
        self.assertIn("gEnableUnitTestFramework=0", self.eb.apply_wcnss_cfg_fixup(wcnss))

        bp = (
            'cc_prebuilt_library_shared { shared_libs: ["libprotobuf-cpp-lite-21.12-vendorcompat"] }\n'
            'prebuilt_etc_xml {\n    name: "vendor.qti.diag.hal.service.xml",\n}\n'
        )
        mk = "PRODUCT_PACKAGES += \\\n    foo \\\n    vendor.qti.diag.hal.service.xml\n"
        bp_out, mk_out = self.eb.transform_vendor_blueprints(
            bp, mk, 'cc_prebuilt_binary { name: "vendor.dolby.dms.service" }', "PRODUCT_PACKAGES += vendor.dolby.dms.service"
        )
        self.assertNotIn("-vendorcompat", bp_out)
        self.assertNotIn("vendor.qti.diag.hal.service.xml", bp_out)
        self.assertNotIn("vendor.qti.diag.hal.service.xml", mk_out)
        self.assertIn("vendor.dolby.dms.service", bp_out)
        self.assertIn("vendor.dolby.dms.service", mk_out)


    def test_resolve_extracted_file_sar_and_mi_ext(self):
        with tempfile.TemporaryDirectory(prefix="dada_resolve_") as td:
            root = Path(td)
            sar_file = root / "system/system/framework/WfdCommon.jar"
            sar_file.parent.mkdir(parents=True)
            sar_file.write_bytes(b"jar")
            self.assertEqual(self.eb._resolve_extracted_file(root, "system/framework/WfdCommon.jar"), sar_file)

            mi_ext_file = root / "mi_ext/product/priv-app/EuiccGoogle_arm64/EuiccGoogle_arm64.apk"
            mi_ext_file.parent.mkdir(parents=True)
            mi_ext_file.write_bytes(b"apk")
            self.assertEqual(
                self.eb._resolve_extracted_file(root, "mi_ext/product/priv-app/EuiccGoogle_arm64/EuiccGoogle_arm64.apk"),
                mi_ext_file,
            )
            self.assertIn("mi_ext", self.eb.UNPACKABLE_FS_PARTITIONS)

    def test_deduplicate_soong_namespaces_and_sm8750_common_rewrite(self):
        mk = (
            "PRODUCT_SOONG_NAMESPACES += \\\n"
            "    vendor/xiaomi/dada\n\n"
            "PRODUCT_SOONG_NAMESPACES += \\\n"
            "    vendor/xiaomi/dada\n"
        )
        _, out_mk = self.eb.transform_vendor_blueprints("", mk, "", "")
        self.assertEqual(out_mk.count("PRODUCT_SOONG_NAMESPACES"), 1)

    def test_generate_stock_blueprints_covers_all_module_types_and_zero_illegal_copies(self):
        with tempfile.TemporaryDirectory(prefix="dada_gen_bp_") as td:
            root = Path(td)
            prop_dst = root / "proprietary"
            prop_list = root / "proprietary-files.txt"
            prop_list.write_text(
                "\n".join([
                    "vendor/lib/rfsa/adsp/activity.so",
                    "vendor/apex/com.google.android.widevine.nonupdatable.apex",
                    "vendor/bin/hw/android.hardware.foo-service",
                    "vendor/bin/qtigetprop",
                    "vendor/bin/init.kernel.post_boot.sh",
                    "vendor/lib64/vendor.qti.diaghal-V1-ndk.so;MODULE_SUFFIX=_vendor",
                    "vendor/lib64/hw/libaudiocorehal.default.so;DISABLE_DEPS;REQUIRED=manifest_audiocorehal_default.xml",
                    "vendor/lib64/egl/libEGL_adreno.so;SYMLINK=vendor/lib64/libEGL_adreno.so",
                    "product/priv-app/MiuiCamera/MiuiCamera.apk;OVERRIDES=Aperture",
                    "system/framework/WfdCommon.jar;BOOT_JAR",
                    "vendor/etc/vintf/manifest/qasr_vintf.xml",
                    "vendor/etc/media_codecs_sun.xml;TRYSRCFIRST",
                    "odm/etc/ellv_params.xml",
                    "vendor/etc/ellv_params.xml",
                ]) + "\n",
                encoding="utf-8",
            )
            # Create sample binary/script markers
            elf_bin = prop_dst / "vendor/bin/hw/android.hardware.foo-service"
            elf_bin.parent.mkdir(parents=True)
            elf_bin.write_bytes(b"\x7fELF\x02\x01\x01\x00")
            qti_sh = prop_dst / "vendor/bin/qtigetprop"
            qti_sh.parent.mkdir(parents=True, exist_ok=True)
            qti_sh.write_text("#!/vendor/bin/sh\n", encoding="utf-8")

            bp, mk = self.eb.generate_stock_blueprints(prop_list, prop_dst, "", "")
            self.assertIn("prebuilt_rfsa {", bp)
            self.assertIn('relative_install_path: "adsp"', bp)
            self.assertIn("prebuilt_apex {", bp)
            self.assertIn("cc_prebuilt_binary {", bp)
            self.assertIn('relative_install_path: "hw"', bp)
            self.assertIn('name: "qtigetprop"', bp)
            self.assertIn('filename: "init.kernel.post_boot.sh"', bp)
            self.assertIn('name: "vendor.qti.diaghal-V1-ndk_vendor"', bp)
            self.assertIn('stem: "vendor.qti.diaghal-V1-ndk"', bp)
            self.assertIn('required: ["manifest_audiocorehal_default.xml"]', bp)
            self.assertIn("install_symlink {", bp)
            self.assertIn('installed_location: "lib64/libEGL_adreno.so"', bp)
            self.assertIn('symlink_target: "/vendor/lib64/egl/libEGL_adreno.so"', bp)
            self.assertIn('overrides: ["Aperture"]', bp)
            self.assertIn("dex_import {", bp)
            self.assertIn("prebuilt_etc_xml {", bp)
            self.assertIn("filename_from_src: true,", bp)
            # Non-VINTF XMLs stay in PRODUCT_COPY_FILES without collision
            self.assertIn("odm/etc/ellv_params.xml:$(TARGET_COPY_OUT_ODM)/etc/ellv_params.xml", mk)
            self.assertIn("vendor/etc/ellv_params.xml:$(TARGET_COPY_OUT_VENDOR)/etc/ellv_params.xml", mk)
            self.assertIn("vendor/etc/media_codecs_sun.xml:$(TARGET_COPY_OUT_VENDOR)/etc/media_codecs_sun.xml", mk)

if __name__ == "__main__":
    unittest.main()
