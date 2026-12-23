import os
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

BUILDER_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BUILDER_DIR / "scripts"


class TestManifestGenerator(unittest.TestCase):
    def test_merge_manifests_filters_and_detects_overlaps(self):
        import sys
        sys.path.insert(0, str(SCRIPTS_DIR))
        import bump_clo_manifest as bcm

        qssi_xml = """<manifest>
          <remote name="clo-la" fetch="https://git.codelinaro.org/clo/la"/>
          <default remote="clo-la" revision="dummy"/>
          <project path="build/make" name="platform/build" revision="rev1"/>
          <project path="device/qcom/kalama" name="platform/cts" revision="rev2"/>
          <project path="device/qcom/qssi_64" name="device/qcom/qssi_64" revision="rev3"/>
        </manifest>"""

        vendor_xml = """<manifest>
          <remote name="clo-la" fetch="https://git.codelinaro.org/clo/la"/>
          <default remote="clo-la" revision="dummy"/>
          <project path="device/qcom/sun" name="platform/vendor/qcom/sun" revision="rev4"/>
          <project path="device/qcom/pineapple" name="platform/vendor/qcom/pineapple" revision="rev5"/>
          <project path="vendor/nxp/opensource/halimpl" name="platform/vendor/nxp/opensource/halimpl" revision="rev6"/>
          <project path="vendor/st/opensource/halimpl" name="platform/vendor/st/opensource/halimpl" revision="rev7"/>
          <project path="vendor/qcom/opensource/power" name="platform/vendor/qcom-opensource/power" revision="rev8"/>
        </manifest>"""

        tp_xml = """<manifest>
          <remote name="clo-la" fetch="https://git.codelinaro.org/clo/la"/>
          <default remote="clo-la" revision="dummy"/>
          <project path="hardware/qcom/display" name="platform/hardware/qcom/display" revision="rev9"/>
          <project path="vendor/codeaurora/packages/apps/SnapdragonCamera" name="platform/packages/apps/SnapdragonCamera" revision="rev10"/>
          <project path="vendor/qcom/opensource/mmrm-driver-test" name="platform/vendor/opensource/mmrm-driver-test" revision="rev11"/>
        </manifest>"""

        merged_xml = bcm.build_unified_manifest_xml(
            manifest_sources=[
                ("qssi", qssi_xml),
                ("vendor", vendor_xml),
                ("display", tp_xml),
            ],
            dada_org="dada-aosp",
            manifest_branch="clo-17",
            clo_qssi_tag="LA.QSSI.17.0.r1-13400-qssi.0",
            clo_vendor_tag="LA.VENDOR.15.4.0.r1-22500-pakala.QSSI16.0",
        )
        root = ET.fromstring(merged_xml)
        paths = {p.attrib["path"] for p in root.findall("project")}

        self.assertIn("build/make", paths)
        self.assertIn("device/qcom/sun", paths)
        self.assertIn("vendor/qcom/opensource/power", paths)
        self.assertNotIn("vendor/st/opensource/halimpl", paths)
        self.assertIn("hardware/qcom/display", paths)
        self.assertIn("device/xiaomi/dada", paths)
        self.assertIn("hardware/xiaomi", paths)

        # Excluded noisy/conflicting projects must be absent
        self.assertNotIn("device/qcom/kalama", paths)
        self.assertNotIn("device/qcom/pineapple", paths)
        self.assertNotIn("vendor/nxp/opensource/halimpl", paths)
        self.assertNotIn("vendor/codeaurora/packages/apps/SnapdragonCamera", paths)
        self.assertNotIn("vendor/qcom/opensource/mmrm-driver-test", paths)

        # Overlap must raise ValueError
        dup_xml = """<manifest>
          <remote name="clo-la" fetch="https://git.codelinaro.org/clo/la"/>
          <project path="build/make" name="platform/build" revision="revX"/>
        </manifest>"""
        with self.assertRaises(ValueError):
            bcm.build_unified_manifest_xml(
                manifest_sources=[("qssi", qssi_xml), ("dup", dup_xml)],
                dada_org="dada-aosp",
                manifest_branch="clo-17",
                clo_qssi_tag="T1",
                clo_vendor_tag="T2",
            )


class TestApplyPatchesIdempotency(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dada_patch_test_"))
        self.src = self.tmp / "src"
        self.repo = self.src / "vendor" / "qcom" / "opensource" / "power"
        self.repo.mkdir(parents=True)
        self._git(self.repo, "init", "-b", "main")
        self._git(self.repo, "config", "user.name", "Test User")
        self._git(self.repo, "config", "user.email", "test@example.com")
        (self.repo / "power.c").write_text("int mode = 1;\n", encoding="utf-8")
        self._git(self.repo, "add", "power.c")
        self._git(self.repo, "commit", "-m", "initial")
        self.base_sha = self._git(self.repo, "rev-parse", "HEAD").strip()

        # Create a valid patch file in a temporary patches dir
        (self.repo / "power.c").write_text("int mode = 2;\n", encoding="utf-8")
        self._git(self.repo, "add", "power.c")
        self._git(self.repo, "commit", "-m", "power: switch mode to 2")
        self.patches_dir = self.tmp / "patches"
        target_patch_dir = self.patches_dir / "vendor__qcom__opensource__power"
        target_patch_dir.mkdir(parents=True)
        self._git(self.repo, "format-patch", "-1", "-o", str(target_patch_dir))
        # Reset repo back to base
        self._git(self.repo, "reset", "--hard", self.base_sha)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _git(self, cwd: Path, *args: str) -> str:
        res = subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        return res.stdout

    def test_check_apply_idempotent_revert_and_conflict(self):
        script = SCRIPTS_DIR / "apply-patches.sh"
        self.assertTrue(script.is_file(), "apply-patches.sh must exist")

        # 1. --check passes on clean base
        subprocess.run(
            ["bash", str(script), "--src", str(self.src), "--patches", str(self.patches_dir), "--check"],
            check=True,
        )
        # 2. --apply succeeds and modifies file
        subprocess.run(
            ["bash", str(script), "--src", str(self.src), "--patches", str(self.patches_dir), "--apply"],
            check=True,
        )
        self.assertEqual((self.repo / "power.c").read_text(encoding="utf-8"), "int mode = 2;\n")

        # 3. Second --apply is strictly idempotent
        subprocess.run(
            ["bash", str(script), "--src", str(self.src), "--patches", str(self.patches_dir), "--apply"],
            check=True,
        )
        self.assertEqual((self.repo / "power.c").read_text(encoding="utf-8"), "int mode = 2;\n")

        # 4. --check on already-applied passes
        subprocess.run(
            ["bash", str(script), "--src", str(self.src), "--patches", str(self.patches_dir), "--check"],
            check=True,
        )

        # 5. --revert restores exact base SHA and content
        subprocess.run(
            ["bash", str(script), "--src", str(self.src), "--patches", str(self.patches_dir), "--revert"],
            check=True,
        )
        self.assertEqual(self._git(self.repo, "rev-parse", "HEAD").strip(), self.base_sha)
        self.assertEqual((self.repo / "power.c").read_text(encoding="utf-8"), "int mode = 1;\n")

        # 6. Conflicting change causes --check to fail non-zero
        (self.repo / "power.c").write_text("int mode = 999;\n", encoding="utf-8")
        self._git(self.repo, "add", "power.c")
        self._git(self.repo, "commit", "-m", "conflict")
        res = subprocess.run(
            ["bash", str(script), "--src", str(self.src), "--patches", str(self.patches_dir), "--check"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertNotEqual(res.returncode, 0)


class TestRepoLinter(unittest.TestCase):
    def test_repo_linter_catches_external_tree_tokens(self):
        import sys
        sys.path.insert(0, str(SCRIPTS_DIR))
        import lint_repo

        with tempfile.TemporaryDirectory(prefix="dada_lint_") as td:
            root = Path(td)
            clean_file = root / "dada.mk"
            clean_file.write_text("PRODUCT_NAME := dada\n", encoding="utf-8")
            self.assertEqual(lint_repo.scan_paths([root]), [])

            bad_file = root / "bad.mk"
            bad_file.write_text(
                "$(call inherit-product, vendor/lineage/config/common.mk)\n"
                "$(call add-radio-file-sha1-checked,radio/abl.img,1234)\n",
                encoding="utf-8",
            )
            findings = lint_repo.scan_paths([root])
            self.assertGreaterEqual(len(findings), 2)

    def test_repo_linter_catches_disallowed_tokens_in_patches(self):
        import sys
        sys.path.insert(0, str(SCRIPTS_DIR))
        import lint_repo

        with tempfile.TemporaryDirectory(prefix="dada_lint_patch_") as td:
            root = Path(td)
            pfile = root / "0001-test.patch"
            pfile.write_text("+vendor.lineage.foo=1\n", encoding="utf-8")
            findings = lint_repo.scan_paths([root])
            self.assertEqual(len(findings), 1)
            self.assertIn("vendor.lineage.", findings[0])

    def test_apply_patches_check_succeeds_when_stacked_group_partially_applied(self):
        with tempfile.TemporaryDirectory(prefix="dada_partial_patch_") as td:
            root = Path(td)
            src = root / "src"
            repo = src / "vendor/qcom/opensource/power"
            repo.mkdir(parents=True)
            patches = root / "patches/vendor__qcom__opensource__power"
            patches.mkdir(parents=True)

            env = os.environ.copy()
            env["GIT_AUTHOR_NAME"] = "Test"
            env["GIT_AUTHOR_EMAIL"] = "test@example.com"
            env["GIT_COMMITTER_NAME"] = "Test"
            env["GIT_COMMITTER_EMAIL"] = "test@example.com"

            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, env=env)
            target = repo / "demo.txt"
            target.write_text("line1\nline2\n", encoding="utf-8")
            subprocess.run(["git", "add", "demo.txt"], cwd=repo, check=True, env=env)
            subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True, env=env)
            base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

            target.write_text("line1-a\nline2\n", encoding="utf-8")
            subprocess.run(["git", "commit", "-q", "-am", "patch1"], cwd=repo, check=True, env=env)
            target.write_text("line1-a\nline2-b\n", encoding="utf-8")
            subprocess.run(["git", "commit", "-q", "-am", "patch2"], cwd=repo, check=True, env=env)
            subprocess.run(["git", "format-patch", "-o", str(patches), f"{base_sha}..HEAD"], cwd=repo, check=True, env=env)

            # Reset to patch1 applied (patch2 not yet applied)
            subprocess.run(["git", "reset", "--hard", "HEAD~1"], cwd=repo, check=True, env=env)
            res = subprocess.run(
                [str(SCRIPTS_DIR / "apply-patches.sh"), "--src", str(src), "--patches", str(root / "patches"), "--check"],
                capture_output=True, text=True, check=False, env=env,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


    def test_repo_linter_catches_external_paths_and_host_home(self):
        import sys
        sys.path.insert(0, str(SCRIPTS_DIR))
        import lint_repo

        with tempfile.TemporaryDirectory(prefix="dada_lint_ext_") as td:
            root = Path(td)
            # local.env and copyright lines must be exempted
            (root / "local.env").write_text(
                'GMS_CACHE_DIR="/home/alice/android/pixelos/vendor/pixel"\n',
                encoding="utf-8",
            )
            (root / "notice.mk").write_text(
                "# SPDX-FileCopyrightText: 2024 PixelOS Contributors\n"
                "# Copyright (C) 2024 The LineageOS Project\n"
                "PRODUCT_NAME := dada\n",
                encoding="utf-8",
            )
            self.assertEqual(lint_repo.scan_paths([root]), [])

            (root / "leak.sh").write_text(
                "CERT=/home/alice/.android-certs/PixelOS-dada\n",
                encoding="utf-8",
            )
            findings = lint_repo.scan_paths([root])
            self.assertTrue(any("pixelos" in f for f in findings), findings)
            self.assertTrue(any("host-home-path" in f for f in findings), findings)

    def test_apply_patches_backfills_missing_base_ref_and_rejects_mismatched_history(self):
        with tempfile.TemporaryDirectory(prefix="dada_backfill_") as td:
            root = Path(td)
            src = root / "src"
            repo = src / "vendor/qcom/opensource/usb"
            repo.mkdir(parents=True)
            patches = root / "patches/vendor__qcom__opensource__usb"
            patches.mkdir(parents=True)

            env = os.environ.copy()
            env["GIT_AUTHOR_NAME"] = "Test"
            env["GIT_AUTHOR_EMAIL"] = "test@example.com"
            env["GIT_COMMITTER_NAME"] = "Test"
            env["GIT_COMMITTER_EMAIL"] = "test@example.com"

            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, env=env)
            target = repo / "usb.c"
            target.write_text("int a = 1;\n", encoding="utf-8")
            subprocess.run(["git", "add", "usb.c"], cwd=repo, check=True, env=env)
            subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True, env=env)
            base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

            target.write_text("int a = 2;\n", encoding="utf-8")
            subprocess.run(["git", "commit", "-q", "-am", "patch1"], cwd=repo, check=True, env=env)
            subprocess.run(["git", "format-patch", "-o", str(patches), f"{base_sha}..HEAD"], cwd=repo, check=True, env=env)

            # Patches are already applied at HEAD, but refs/dada-aosp/patch-base is missing
            res = subprocess.run(
                ["bash", str(SCRIPTS_DIR / "apply-patches.sh"), "--src", str(src), "--patches", str(root / "patches"), "--apply"],
                capture_output=True, text=True, check=False, env=env,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            recorded = subprocess.check_output(
                ["git", "rev-parse", "refs/dada-aosp/patch-base"], cwd=repo, text=True
            ).strip()
            self.assertEqual(recorded, base_sha)

            # Corrupt history (extra unrelated commit on top) without base ref must fail loudly
            subprocess.run(["git", "update-ref", "-d", "refs/dada-aosp/patch-base"], cwd=repo, check=True, env=env)
            (repo / "extra.txt").write_text("unrelated\n", encoding="utf-8")
            subprocess.run(["git", "add", "extra.txt"], cwd=repo, check=True, env=env)
            subprocess.run(["git", "commit", "-q", "-m", "extra"], cwd=repo, check=True, env=env)
            res_bad = subprocess.run(
                ["bash", str(SCRIPTS_DIR / "apply-patches.sh"), "--src", str(src), "--patches", str(root / "patches"), "--apply"],
                capture_output=True, text=True, check=False, env=env,
            )
            self.assertNotEqual(res_bad.returncode, 0)

if __name__ == "__main__":
    unittest.main()
