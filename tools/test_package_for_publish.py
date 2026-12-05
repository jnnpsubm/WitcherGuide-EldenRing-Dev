"""Unit tests for versioned portable 7z packaging rules in package_for_publish.py."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))
import package_for_publish as pfp


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class PackageForPublishVersionTests(unittest.TestCase):
    def test_validate_release_version_accepts_normalized_versions(self):
        for ver in ("v0.2.0-alpha", "v1.0.0", "0.2.0", "v0.2.0-rc.1", "v1.2.3-beta1"):
            self.assertEqual(pfp.validate_release_version(ver), ver)

    def test_validate_release_version_rejects_empty_and_unnormalized(self):
        bad = (
            None,
            "",
            "   ",
            " v0.2.0-alpha",
            "v0.2.0-alpha ",
            "v0.2.0 alpha",
            "../v0.2.0",
            "v0.2.0/foo",
            r"v0.2.0\foo",
            "v0.2.0..1",
            "v0.2.0:1",
            "v0.2.0*",
            "alpha",
            "v0.2.0-",
            "v0.2.0--alpha",
            "v0.2.0-alpha.",
            "v０.２.０",
            "v0.2.0\u0660",
        )
        for ver in bad:
            with self.subTest(ver=ver):
                with self.assertRaises(ValueError):
                    pfp.validate_release_version(ver)

    def test_default_portable_7z_path_includes_version_and_never_unversioned(self):
        with tempfile.TemporaryDirectory(prefix="wg-pfp-path-") as td:
            pub = Path(td) / "publish"
            p = pfp.default_portable_7z_path(pub, "v0.2.0-alpha")
            self.assertEqual(p, pub / "WitcherGuide-v0.2.0-alpha.7z")
            self.assertNotEqual(p.name.casefold(), "witcherguide.7z")

            p2 = pfp.resolve_portable_7z_path(pub, "v0.2.0-alpha", None)
            self.assertEqual(p2, pub / "WitcherGuide-v0.2.0-alpha.7z")

            with self.assertRaises(ValueError):
                pfp.resolve_portable_7z_path(pub, None, None)
            with self.assertRaises(ValueError):
                pfp.resolve_portable_7z_path(pub, "", None)
            with self.assertRaises(ValueError):
                pfp.resolve_portable_7z_path(pub, "v0.2.0-alpha", str(pub / "bad.zip"))
            with self.assertRaises(ValueError):
                pfp.resolve_portable_7z_path(pub, "v0.2.0-alpha", "  " + str(pub / "x.7z"))
            for bad_out in (
                str(pub / " .7z"),
                str(pub / "foo .7z"),
                str(pub / "foo*.7z"),
                str(pub / "..7z"),
                str(pub / "bar..7z"),
            ):
                with self.subTest(bad_out=bad_out):
                    with self.assertRaises(ValueError):
                        pfp.resolve_portable_7z_path(pub, "v0.2.0-alpha", bad_out)
            with self.assertRaises(ValueError):
                pfp.resolve_portable_7z_path(pub, "../evil", str(pub / "custom.7z"))

    def test_cli_package_7z_refuses_missing_version_and_preserves_unversioned_archive(self):
        with tempfile.TemporaryDirectory(prefix="wg-pfp-cli-") as td:
            pub = Path(td) / "publish"
            pub.mkdir()
            legacy = pub / "WitcherGuide.7z"
            legacy.write_bytes(b"FROZEN_V010_ARCHIVE")

            for extra_args in ([], ["--version", ""], ["--version", " v0.2.0-alpha"], ["--version", "../bad"]):
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-X",
                        "utf8",
                        str(TOOLS_DIR / "package_for_publish.py"),
                        "--package-7z",
                        "--publish-dir",
                        str(pub),
                        *extra_args,
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(proc.returncode, 0, f"Expected failure for args={extra_args}")
            self.assertEqual(legacy.read_bytes(), b"FROZEN_V010_ARCHIVE")

    def test_build_portable_7z_rejects_me3_and_pyc_leaks(self):
        with tempfile.TemporaryDirectory(prefix="wg-pfp-guard-") as td:
            root = Path(td)
            dist = root / "dist"
            pub = root / "publish"
            (dist / "runtime").mkdir(parents=True)
            (dist / "app/navigation/__pycache__").mkdir(parents=True)
            (dist / "dist").mkdir(parents=True)
            exe = dist / "WitcherGuide.exe"
            exe.write_bytes(b"MZ-DUMMY")
            me3 = dist / "witcherguide.me3"
            me3.write_text('path = "D:/leak"\n', encoding="utf-8")
            pyc = dist / "app/navigation/__pycache__/foo.pyc"
            pyc.write_bytes(b"PYC")
            nested = dist / "dist/nested.txt"
            nested.write_text("nested", encoding="utf-8")

            manifest = {"categories": [{"id": "guide_core"}], "items": [{"id": "guide_hud", "category": "guide_core", "required": True}]}

            for bad_rel, bad_bytes, err_substr in (
                ("witcherguide.me3", me3.read_bytes(), "witcherguide.me3"),
                ("app/navigation/__pycache__/foo.pyc", pyc.read_bytes(), "bytecode"),
                ("dist/nested.txt", nested.read_bytes(), "dist/"),
            ):
                meta = {
                    "sha256": {
                        "WitcherGuide.exe": _sha256_bytes(exe.read_bytes()),
                        bad_rel: _sha256_bytes(bad_bytes),
                    }
                }
                (dist / "release-meta.json").write_text(json.dumps(meta), encoding="utf-8")
                with mock.patch.object(pfp, "check_dist", return_value=(meta, manifest)), \
                     mock.patch.object(pfp, "_find_7z_exe", return_value="7z.exe"):
                    with self.assertRaisesRegex(ValueError, err_substr):
                        pfp.build_portable_7z(dist, pub / "WitcherGuide-v0.2.0-alpha.7z")

            # Missing top-level WitcherGuide.exe fails fast before invoking 7z
            readme = dist / "README.md"
            readme.write_text("hi", encoding="utf-8")
            meta_no_exe = {"sha256": {"README.md": _sha256_bytes(readme.read_bytes())}}
            (dist / "release-meta.json").write_text(json.dumps(meta_no_exe), encoding="utf-8")
            with mock.patch.object(pfp, "check_dist", return_value=(meta_no_exe, manifest)), \
                 mock.patch.object(pfp, "_find_7z_exe", return_value="7z.exe"):
                with self.assertRaisesRegex(ValueError, "WitcherGuide.exe"):
                    pfp.build_portable_7z(dist, pub / "WitcherGuide-v0.2.0-alpha.7z")

    def test_build_portable_7z_cleans_up_tmp_on_7z_failure(self):
        with tempfile.TemporaryDirectory(prefix="wg-pfp-tmp-") as td:
            root = Path(td)
            dist = root / "dist"
            pub = root / "publish"
            dist.mkdir()
            pub.mkdir()
            exe = dist / "WitcherGuide.exe"
            exe.write_bytes(b"MZ-DUMMY")
            meta = {"sha256": {"WitcherGuide.exe": _sha256_bytes(exe.read_bytes())}}
            manifest = {"categories": [{"id": "guide_core"}], "items": [{"id": "guide_hud", "category": "guide_core", "required": True}]}
            (dist / "release-meta.json").write_text(json.dumps(meta), encoding="utf-8")
            out_7z = pub / "WitcherGuide-v0.2.0-alpha.7z"
            tmp_7z = out_7z.with_suffix(".7z.tmp")

            def fake_run(cmd, **kwargs):
                tmp_7z.write_bytes(b"PARTIAL")
                raise subprocess.CalledProcessError(2, cmd)

            with mock.patch.object(pfp, "check_dist", return_value=(meta, manifest)), \
                 mock.patch.object(pfp, "_find_7z_exe", return_value="7z.exe"), \
                 mock.patch.object(pfp.subprocess, "run", side_effect=fake_run):
                with self.assertRaises(subprocess.CalledProcessError):
                    pfp.build_portable_7z(dist, out_7z)
            self.assertFalse(tmp_7z.exists(), ".7z.tmp must be removed when 7z fails")
            self.assertFalse(out_7z.exists())

    def test_build_portable_7z_end_to_end_when_7z_available(self):
        try:
            pfp._find_7z_exe()
        except FileNotFoundError:
            self.skipTest("7z.exe not installed on this machine")

        with tempfile.TemporaryDirectory(prefix="wg-pfp-e2e-") as td:
            root = Path(td)
            dist = root / "dist"
            pub = root / "publish"
            dist.mkdir()
            pub.mkdir()
            legacy = pub / "WitcherGuide.7z"
            legacy.write_bytes(b"LEGACY_UNTOUCHED")

            exe = dist / "WitcherGuide.exe"
            exe.write_bytes(b"MZ-DUMMY-PORTABLE")
            meta = {"sha256": {"WitcherGuide.exe": _sha256_bytes(exe.read_bytes())}}
            manifest = {"categories": [{"id": "guide_core"}], "items": [{"id": "guide_hud", "category": "guide_core", "required": True}]}
            (dist / "release-meta.json").write_text(json.dumps(meta), encoding="utf-8")

            out_7z = pfp.resolve_portable_7z_path(pub, "v0.2.0-alpha", None)
            with mock.patch.object(pfp, "check_dist", return_value=(meta, manifest)):
                n_files, digest = pfp.build_portable_7z(dist, out_7z, level=1, threads=2)

            self.assertEqual(n_files, 3)  # WitcherGuide.exe + release-meta.json + user-config.json
            self.assertEqual(out_7z.name, "WitcherGuide-v0.2.0-alpha.7z")
            self.assertTrue(out_7z.is_file())
            sha_file = pub / "WitcherGuide-v0.2.0-alpha.7z.sha256"
            self.assertTrue(sha_file.is_file())
            self.assertEqual(sha_file.read_text(encoding="utf-8").strip(), f"{digest} *WitcherGuide-v0.2.0-alpha.7z")
            self.assertEqual(legacy.read_bytes(), b"LEGACY_UNTOUCHED")

    def test_portable_me3_profile_allowed_clean_and_guards_host_paths_and_root_dlls(self):
        import portable_payload as pp

        with tempfile.TemporaryDirectory(prefix="wg-pfp-me3-") as td:
            root = Path(td)
            dist = root / "dist"
            pub = root / "publish"
            dist.mkdir()
            pub.mkdir()
            exe = dist / "WitcherGuide.exe"
            exe.write_bytes(b"MZ-DUMMY")
            manifest = {"categories": [{"id": "guide_core"}], "items": [{"id": "guide_hud", "category": "guide_core", "required": True}]}

            # 1. Host absolute path inside witcherguide-mod.me3 must be rejected
            bad_me3 = dist / "witcherguide-mod.me3"
            bad_me3.write_text(
                'profileVersion = "v1"\nstart_online = false\n[[supports]]\ngame = "eldenring"\n[[natives]]\npath = "D:/Work/leak/elden_ground_guide.dll"\n',
                encoding="utf-8",
            )
            meta_bad_me3 = {
                "sha256": {
                    "WitcherGuide.exe": _sha256_bytes(exe.read_bytes()),
                    "witcherguide-mod.me3": _sha256_bytes(bad_me3.read_bytes()),
                }
            }
            (dist / "release-meta.json").write_text(json.dumps(meta_bad_me3), encoding="utf-8")
            with mock.patch.object(pfp, "check_dist", return_value=(meta_bad_me3, manifest)), \
                 mock.patch.object(pfp, "_find_7z_exe", return_value="7z.exe"):
                with self.assertRaisesRegex(ValueError, "absolute path"):
                    pfp.build_portable_7z(dist, pub / "WitcherGuide-v0.2.1-alpha.7z")

            # 2. Stray root-level DLL must be rejected (prevents Vortex/Mod Manager blind loading)
            bad_me3.unlink()
            stray_dll = dist / "stray_native.dll"
            stray_dll.write_bytes(b"MZ-STRAY")
            meta_dll = {
                "sha256": {
                    "WitcherGuide.exe": _sha256_bytes(exe.read_bytes()),
                    "stray_native.dll": _sha256_bytes(stray_dll.read_bytes()),
                }
            }
            (dist / "release-meta.json").write_text(json.dumps(meta_dll), encoding="utf-8")
            with mock.patch.object(pfp, "check_dist", return_value=(meta_dll, manifest)), \
                 mock.patch.object(pfp, "_find_7z_exe", return_value="7z.exe"):
                with self.assertRaisesRegex(ValueError, "Top-level DLL"):
                    pfp.build_portable_7z(dist, pub / "WitcherGuide-v0.2.1-alpha.7z")

            # 3. Valid portable relative-path witcherguide-mod.me3 packs cleanly when 7z is available
            stray_dll.unlink()
            pp.write_portable_me3_profile(dist)
            good_me3 = dist / "witcherguide-mod.me3"
            meta_ok = {
                "sha256": {
                    "WitcherGuide.exe": _sha256_bytes(exe.read_bytes()),
                    "witcherguide-mod.me3": _sha256_bytes(good_me3.read_bytes()),
                }
            }
            (dist / "release-meta.json").write_text(json.dumps(meta_ok), encoding="utf-8")
            try:
                pfp._find_7z_exe()
            except FileNotFoundError:
                return
            out_7z = pfp.resolve_portable_7z_path(pub, "v0.2.1-alpha", None)
            with mock.patch.object(pfp, "check_dist", return_value=(meta_ok, manifest)):
                n_files, _ = pfp.build_portable_7z(dist, out_7z, level=1, threads=2)
            self.assertEqual(n_files, 4)
            self.assertTrue(out_7z.is_file())


if __name__ == "__main__":
    unittest.main()
