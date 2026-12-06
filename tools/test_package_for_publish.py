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
            raw_sha_bytes = sha_file.read_bytes()
            self.assertNotIn(b"\r", raw_sha_bytes, ".sha256 sidecar must use LF newlines for sha256sum -c compatibility")
            self.assertEqual(raw_sha_bytes.decode("utf-8"), f"{digest} *WitcherGuide-v0.2.0-alpha.7z\n")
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

    def test_cumulative_update_diff_multi_baseline_excludes_runtime_and_user_config(self):
        # Simulate v0.2.0-alpha, v0.2.1-alpha, v0.2.2-alpha -> v0.2.3-alpha
        h_same = _sha256_bytes(b"unchanged")
        h_v0 = _sha256_bytes(b"v0")
        h_v1 = _sha256_bytes(b"v1")
        h_v2 = _sha256_bytes(b"v2")
        h_v3 = _sha256_bytes(b"v3")

        base_020 = {
            "app/nav/same.py": h_same,
            "app/nav/changed_in_021.py": h_v0,
            "app/nav/changed_in_023.py": h_v0,
            "app/nav/obsolete_020.py": h_v0,
            "runtime/cache/.keep": h_same,
            "user-config.json": h_v0,
        }
        base_021 = {
            "app/nav/same.py": h_same,
            "app/nav/changed_in_021.py": h_v1,
            "app/nav/changed_in_023.py": h_v1,
            "app/nav/obsolete_021.py": h_v1,
            "runtime/cache/.keep": h_same,
        }
        base_022 = {
            "app/nav/same.py": h_same,
            "app/nav/changed_in_021.py": h_v1,
            "app/nav/changed_in_023.py": h_v2,
            "runtime/cache/.keep": h_same,
        }
        current_023 = {
            "app/nav/same.py": h_same,
            "app/nav/changed_in_021.py": h_v1,  # differs from v0.2.0 -> MUST be included!
            "app/nav/changed_in_023.py": h_v3,  # differs from all -> MUST be included!
            "app/nav/added_in_023.py": h_v3,
            "runtime/cache/.keep": _sha256_bytes(b"new-keep"),  # MUST be excluded!
            "user-config.json": h_v3,  # MUST be excluded!
        }

        changed, removed = pfp.compute_cumulative_update_diff(
            current_023,
            [("v0.2.0-alpha", base_020), ("v0.2.1-alpha", base_021), ("v0.2.2-alpha", base_022)],
        )
        self.assertEqual(
            changed,
            ["app/nav/added_in_023.py", "app/nav/changed_in_021.py", "app/nav/changed_in_023.py"],
        )
        self.assertEqual(
            removed,
            ["app/nav/obsolete_020.py", "app/nav/obsolete_021.py"],
        )

    def test_build_cumulative_update_zip_end_to_end_and_cleanup_script(self):
        import zipfile

        with tempfile.TemporaryDirectory(prefix="wg-pfp-upd-") as td:
            root = Path(td)
            dist = root / "dist"
            pub = root / "publish"
            (dist / "app/nav").mkdir(parents=True)
            (dist / "runtime/cache").mkdir(parents=True)
            pub.mkdir()

            same_b = b"same-content"
            chg_b = b"new-router-code-v023"
            add_b = b"new-file-v023"
            keep_b = b""
            (dist / "app/nav/same.py").write_bytes(same_b)
            (dist / "app/nav/router.py").write_bytes(chg_b)
            (dist / "app/nav/helper.py").write_bytes(add_b)
            (dist / "runtime/cache/.keep").write_bytes(keep_b)
            (dist / "user-config.json").write_text('{"language":"zh"}\n', encoding="utf-8")

            cur_meta = {
                "guideRelease": "agy-round208-dev",
                "upstreamContentManifestSha": "abc123",
                "sha256": {
                    "app/nav/same.py": _sha256_bytes(same_b),
                    "app/nav/router.py": _sha256_bytes(chg_b),
                    "app/nav/helper.py": _sha256_bytes(add_b),
                    "runtime/cache/.keep": _sha256_bytes(keep_b),
                },
            }
            (dist / "release-meta.json").write_text(json.dumps(cur_meta), encoding="utf-8")
            manifest = {"categories": [{"id": "guide_core"}], "items": [{"id": "guide_hud", "category": "guide_core", "required": True}]}

            # Create two baseline sources: a JSON manifest for v0.2.0-alpha and a ZIP for v0.2.2-alpha
            b020_json = pub / "release-meta-v0.2.0-alpha.json"
            b020_json.write_text(
                json.dumps({
                    "sha256": {
                        "app/nav/same.py": _sha256_bytes(same_b),
                        "app/nav/router.py": _sha256_bytes(b"old-router-v020"),
                        "app/nav/legacy.py": _sha256_bytes(b"obsolete-v020"),
                        "runtime/cache/.keep": _sha256_bytes(keep_b),
                    }
                }),
                encoding="utf-8",
            )
            b022_zip = pub / "WitcherGuide-EldenRing-PureGuide-v0.2.2-alpha.zip"
            with zipfile.ZipFile(b022_zip, "w") as zf:
                zf.writestr(
                    "release-meta.json",
                    json.dumps({
                        "sha256": {
                            "app/nav/same.py": _sha256_bytes(same_b),
                            "app/nav/router.py": _sha256_bytes(b"old-router-v022"),
                            "runtime/cache/.keep": _sha256_bytes(keep_b),
                        }
                    }),
                )

            # Frozen 7z sentinel must remain untouched
            frozen_7z = pub / "WitcherGuide-v0.2.2-alpha.7z"
            frozen_7z.write_bytes(b"FROZEN_022_DO_NOT_TOUCH")

            out_zip = pfp.resolve_update_zip_path(pub, "v0.2.3-alpha", None)
            self.assertEqual(out_zip, pub / "WitcherGuide-Update-v0.2.3-alpha.zip")

            with mock.patch.object(pfp, "check_dist", return_value=(cur_meta, manifest)):
                n_chg, n_rem, digest = pfp.build_cumulative_update_zip(
                    dist,
                    out_zip,
                    "v0.2.3-alpha",
                    ["v0.2.0-alpha", str(b022_zip)],
                    pub,
                )

            self.assertEqual(n_chg, 2)
            self.assertEqual(n_rem, 1)
            self.assertTrue(out_zip.is_file())
            self.assertEqual(frozen_7z.read_bytes(), b"FROZEN_022_DO_NOT_TOUCH")
            sha_sidecar = pub / "WitcherGuide-Update-v0.2.3-alpha.zip.sha256"
            raw_upd_sha = sha_sidecar.read_bytes()
            self.assertNotIn(b"\r", raw_upd_sha, "Update .sha256 sidecar must use LF newlines for sha256sum -c compatibility")
            self.assertEqual(raw_upd_sha.decode("utf-8"), f"{digest} *WitcherGuide-Update-v0.2.3-alpha.zip\n")

            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("app/nav/router.py", names)
                self.assertIn("app/nav/helper.py", names)
                self.assertIn("release-meta.json", names)
                self.assertIn("update-manifest.json", names)
                self.assertIn("Apply-Update-Cleanup.ps1", names)
                self.assertIn("UPDATE-README.txt", names)
                self.assertNotIn("app/nav/same.py", names)
                self.assertNotIn("user-config.json", names)
                self.assertFalse(any(n.startswith("runtime/") for n in names))
                um = json.loads(zf.read("update-manifest.json").decode("utf-8"))
                self.assertEqual(um["targetVersion"], "v0.2.3-alpha")
                self.assertEqual(um["removedFiles"], ["app/nav/legacy.py"])
                ps1_text = zf.read("Apply-Update-Cleanup.ps1").decode("utf-8")
                self.assertIn("app/nav/legacy.py", ps1_text)

                # Execute Apply-Update-Cleanup.ps1 on a temp simulated install root
                sim = root / "sim-install"
                (sim / "app/nav").mkdir(parents=True)
                (sim / "runtime").mkdir(parents=True)
                (sim / "app/nav/legacy.py").write_bytes(b"delete-me")
                (sim / "app/nav/same.py").write_bytes(same_b)
                (sim / "user-config.json").write_text('{"language":"zh"}\n', encoding="utf-8")
                (sim / "runtime/keep.log").write_text("keep", encoding="utf-8")
                zf.extractall(sim)

            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(sim / "Apply-Update-Cleanup.ps1")],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("removed 1 obsolete file", proc.stdout)
            self.assertFalse((sim / "app/nav/legacy.py").exists())
            self.assertEqual((sim / "app/nav/router.py").read_bytes(), chg_b)
            self.assertEqual((sim / "user-config.json").read_text(encoding="utf-8").strip(), '{"language":"zh"}')
            self.assertEqual((sim / "runtime/keep.log").read_text(encoding="utf-8"), "keep")

    def test_load_baseline_manifest_from_7z_and_path_validation(self):
        with tempfile.TemporaryDirectory(prefix="wg-pfp-7zbase-") as td:
            pub = Path(td)
            fake_7z = pub / "WitcherGuide-v0.2.1-alpha.7z"
            fake_7z.write_bytes(b"7z")
            sample = json.dumps({"sha256": {"WitcherGuide.exe": "aa" * 32}}).encode("utf-8")
            fake_proc = subprocess.CompletedProcess(args=["7z"], returncode=0, stdout=sample, stderr=b"")
            with mock.patch.object(pfp, "_find_7z_exe", return_value="7z.exe"), \
                 mock.patch.object(pfp.subprocess, "run", return_value=fake_proc):
                label, sha_map = pfp.load_baseline_manifest("v0.2.1-alpha", pub)
            self.assertEqual(label, "v0.2.1-alpha")
            self.assertEqual(sha_map, {"WitcherGuide.exe": "aa" * 32})

            with self.assertRaises(ValueError):
                pfp.resolve_update_zip_path(pub, None, None)
            with self.assertRaises(ValueError):
                pfp.resolve_update_zip_path(pub, "v0.2.3-alpha", str(pub / "bad.7z"))
            with self.assertRaises(ValueError):
                pfp._normalize_rel_path("../escape.txt")

            # Also verify real 7z.exe extraction when 7z is installed (no subprocess mock)
            try:
                seven_z = pfp._find_7z_exe()
            except FileNotFoundError:
                return
            real_stage = pub / "stage_real"
            (real_stage / "WitcherGuide").mkdir(parents=True)
            (real_stage / "WitcherGuide/release-meta.json").write_text(
                json.dumps({"sha256": {"WitcherGuide.exe": "bb" * 32}}),
                encoding="utf-8",
            )
            real_7z = pub / "WitcherGuide-v0.2.2-alpha.7z"
            subprocess.run([seven_z, "a", "-t7z", str(real_7z), "WitcherGuide"], cwd=real_stage, check=True, capture_output=True)
            r_label, r_map = pfp.load_baseline_manifest("v0.2.2-alpha", pub)
            self.assertEqual(r_label, "v0.2.2-alpha")
            self.assertEqual(r_map, {"WitcherGuide.exe": "bb" * 32})

    def test_main_supports_combined_package_7z_and_update_from(self):
        with tempfile.TemporaryDirectory(prefix="wg-pfp-combo-") as td:
            root = Path(td)
            dist = root / "dist"
            pub = root / "publish"
            dist.mkdir()
            pub.mkdir()
            calls = []

            def fake_7z(d, out):
                calls.append(("7z", out.name))
                return (1, "aa" * 32)

            def fake_upd(d, out, ver, specs, pdir):
                calls.append(("update", out.name, ver, list(specs)))
                return (1, 0, "bb" * 32)

            argv = [
                "package_for_publish.py",
                "--version", "v0.2.3-alpha",
                "--dist-dir", str(dist),
                "--publish-dir", str(pub),
                "--package-7z",
                "--update-from", "v0.2.0-alpha,v0.2.2-alpha",
            ]
            with mock.patch.object(sys, "argv", argv), \
                 mock.patch.object(pfp, "build_portable_7z", side_effect=fake_7z), \
                 mock.patch.object(pfp, "build_cumulative_update_zip", side_effect=fake_upd):
                pfp.main()

            self.assertEqual(
                calls,
                [
                    ("7z", "WitcherGuide-v0.2.3-alpha.7z"),
                    ("update", "WitcherGuide-Update-v0.2.3-alpha.zip", "v0.2.3-alpha", ["v0.2.0-alpha", "v0.2.2-alpha"]),
                ],
            )

    def test_launch_witcherguide_ps1_syntax_and_me3_exe_space_path_quoting(self):
        release_root = TOOLS_DIR.parent
        launch_ps1 = release_root / "Launch-WitcherGuide.ps1"
        self.assertTrue(launch_ps1.is_file(), f"Missing {launch_ps1}")

        with tempfile.TemporaryDirectory(prefix="wg-ps1-me3-") as td:
            root = Path(td)
            probe_py = root / "argv_probe.py"
            probe_py.write_text(
                "import json, sys\nprint(json.dumps(sys.argv[1:], ensure_ascii=False))\n",
                encoding="utf-8",
            )
            out_log = root / "probe-out.txt"
            err_log = root / "probe-err.txt"
            test_profile = r"C:\My Games\Witcher Guide 测试\runtime\witcherguide.me3"
            test_exe = r"C:\ELDEN RING\Game\eldenring.exe"

            ps_script = f"""
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile('{str(launch_ps1).replace("'", "''")}', [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) {{
    throw ("PS1 syntax errors: " + (($errors | ForEach-Object {{ $_.Message }}) -join '; '))
}}
$fnAsts = $ast.FindAll({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -in @('Format-Win32Argument', 'Build-Me3LaunchArguments') }}, $true)
if ($fnAsts.Count -lt 2) {{
    throw "Expected Format-Win32Argument and Build-Me3LaunchArguments in Launch-WitcherGuide.ps1"
}}
foreach ($fn in $fnAsts) {{
    Invoke-Expression $fn.Extent.Text
}}

$me3Args = Build-Me3LaunchArguments -ProfilePath '{test_profile}' -GameExePath '{test_exe}'
$pyArgs = @((Format-Win32Argument '{str(probe_py).replace("'", "''")}')) + $me3Args
$p = Start-Process -FilePath '{sys.executable.replace("'", "''")}' -ArgumentList $pyArgs -RedirectStandardOutput '{str(out_log).replace("'", "''")}' -RedirectStandardError '{str(err_log).replace("'", "''")}' -NoNewWindow -Wait -PassThru
if ($p.ExitCode -ne 0) {{
    throw "argv probe exited $($p.ExitCode): $(Get-Content -LiteralPath '{str(err_log).replace("'", "''")}' -Raw)"
}}

# Also test no-space path and trailing-backslash path
$plainArgs = Build-Me3LaunchArguments -ProfilePath 'D:\\WG\\runtime\\witcherguide.me3' -GameExePath 'D:\\ER\\Game\\eldenring.exe'
$outPlain = Join-Path '{str(root).replace("'", "''")}' 'probe-plain.txt'
$p2 = Start-Process -FilePath '{sys.executable.replace("'", "''")}' -ArgumentList (@((Format-Win32Argument '{str(probe_py).replace("'", "''")}')) + $plainArgs) -RedirectStandardOutput $outPlain -NoNewWindow -Wait -PassThru
if ($p2.ExitCode -ne 0) {{ throw "plain probe exited $($p2.ExitCode)" }}

$bsQuoted = Format-Win32Argument 'C:\\ELDEN RING\\Game\\'
$outBs = Join-Path '{str(root).replace("'", "''")}' 'probe-bs.txt'
$p3 = Start-Process -FilePath '{sys.executable.replace("'", "''")}' -ArgumentList @((Format-Win32Argument '{str(probe_py).replace("'", "''")}'), $bsQuoted) -RedirectStandardOutput $outBs -NoNewWindow -Wait -PassThru
if ($p3.ExitCode -ne 0) {{ throw "bs probe exited $($p3.ExitCode)" }}
"""
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc.returncode, 0, f"PS1 test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")

            got_space = json.loads(out_log.read_text(encoding="utf-8").strip())
            self.assertEqual(
                got_space,
                ["launch", "--profile", test_profile, "--exe", test_exe],
            )
            got_plain = json.loads((root / "probe-plain.txt").read_text(encoding="utf-8").strip())
            self.assertEqual(
                got_plain,
                ["launch", "--profile", r"D:\WG\runtime\witcherguide.me3", "--exe", r"D:\ER\Game\eldenring.exe"],
            )
            got_bs = json.loads((root / "probe-bs.txt").read_text(encoding="utf-8").strip())
            self.assertEqual(got_bs, [r"C:\ELDEN RING\Game\\"[0:-1]])

            # End-to-end -DryRun against a synthetic game folder containing spaces
            fake_game = root / "ELDEN RING" / "Game"
            fake_game.mkdir(parents=True)
            fake_exe = fake_game / "eldenring.exe"
            fake_exe.write_bytes(b"MZ-SYNTHETIC-NON-STEAM-PATH")
            dry = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(launch_ps1),
                    "-GameDir",
                    str(fake_game),
                    "-SkipVersionCheck",
                    "-DryRun",
                ],
                cwd=str(release_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(dry.returncode, 0, f"DryRun failed:\nSTDOUT:\n{dry.stdout}\nSTDERR:\n{dry.stderr}")
            self.assertIn("LAUNCH_DRY_RUN_OK", dry.stdout)
            json_start = dry.stdout.index("{")
            json_end = dry.stdout.rindex("}") + 1
            plan = json.loads(dry.stdout[json_start:json_end])
            self.assertEqual(Path(plan["gameExe"]).resolve(), fake_exe.resolve())
            self.assertIn("--exe", plan["me3LaunchArgs"])
            exe_idx = plan["me3LaunchArgs"].index("--exe")
            self.assertEqual(plan["me3LaunchArgs"][exe_idx + 1], f'"{fake_exe.resolve()}"')


if __name__ == "__main__":
    unittest.main()
