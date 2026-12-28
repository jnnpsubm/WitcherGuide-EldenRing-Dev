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
                 mock.patch.object(pfp.route_receipt, "check_version"), \
                 mock.patch.object(pfp.route_receipt, "archive") as archived, \
                 mock.patch.object(pfp, "build_portable_7z", side_effect=fake_7z), \
                 mock.patch.object(pfp, "build_cumulative_update_zip", side_effect=fake_upd):
                pfp.main()
            self.assertEqual([x.kwargs["kind"] for x in archived.call_args_list], ["7z", "update"])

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
                "import json, sys\n"
                "if hasattr(sys.stdout, 'reconfigure'):\n"
                "    sys.stdout.reconfigure(encoding='utf-8')\n"
                "print(json.dumps(sys.argv[1:], ensure_ascii=False))\n",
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

    def test_option_a_apply_update_scripts_and_all_four_guards(self):
        import zipfile

        with tempfile.TemporaryDirectory(prefix="wg-pfp-optA-") as td:
            root = Path(td)
            dist = root / "dist"
            pub = root / "publish"
            (dist / "app/nav").mkdir(parents=True)
            (dist / "runtime/cache").mkdir(parents=True)
            pub.mkdir()

            same_b = b"same-content"
            chg_b = b"new-router-code-v025"
            add_b = b"new-file-v025"
            keep_b = b""
            (dist / "WitcherGuide.exe").write_bytes(b"MZ-WG-V025")
            (dist / "app/nav/same.py").write_bytes(same_b)
            (dist / "app/nav/router.py").write_bytes(chg_b)
            (dist / "app/nav/helper.py").write_bytes(add_b)
            (dist / "runtime/cache/.keep").write_bytes(keep_b)

            cur_meta = {
                "product": "女巫的指引 (WitcherGuide)",
                "guideRelease": "agy-round211-dev",
                "portableContentRelease": "agy-round211-dev-portable-abc",
                "upstreamContentManifestSha": "sha211",
                "packagerSha": "pack211",
                "sha256": {
                    "WitcherGuide.exe": _sha256_bytes(b"MZ-WG-V025"),
                    "app/nav/same.py": _sha256_bytes(same_b),
                    "app/nav/router.py": _sha256_bytes(chg_b),
                    "app/nav/helper.py": _sha256_bytes(add_b),
                    "runtime/cache/.keep": _sha256_bytes(keep_b),
                },
            }
            (dist / "release-meta.json").write_text(json.dumps(cur_meta, ensure_ascii=False), encoding="utf-8")
            manifest = {"categories": [{"id": "guide_core"}], "items": [{"id": "guide_hud", "category": "guide_core", "required": True}]}

            b020_json = pub / "release-meta-v0.2.0-alpha.json"
            b020_meta = {
                "product": "女巫的指引 (WitcherGuide)",
                "guideRelease": "agy-round200-dev",
                "portableContentRelease": "agy-round200-dev-portable-020",
                "upstreamContentManifestSha": "sha200",
                "packagerSha": "pack020",
                "sha256": {
                    "WitcherGuide.exe": _sha256_bytes(b"MZ-WG-V020"),
                    "app/nav/same.py": _sha256_bytes(same_b),
                    "app/nav/router.py": _sha256_bytes(b"old-router-v020"),
                    "app/nav/legacy.py": _sha256_bytes(b"obsolete-v020"),
                    "runtime/cache/.keep": _sha256_bytes(keep_b),
                },
            }
            b020_json.write_text(json.dumps(b020_meta, ensure_ascii=False), encoding="utf-8")

            out_zip = pfp.resolve_update_zip_path(pub, "v0.2.5-alpha", None)
            with mock.patch.object(pfp, "check_dist", return_value=(cur_meta, manifest)):
                pfp.build_cumulative_update_zip(dist, out_zip, "v0.2.5-alpha", ["v0.2.0-alpha"], pub)

            extracted = root / "extracted-update"
            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("Apply-Update.bat", names)
                self.assertIn("Apply-Update.ps1", names)
                self.assertIn("update-manifest.json", names)
                um = json.loads(zf.read("update-manifest.json").decode("utf-8"))
                self.assertEqual(um["schemaVersion"], 2)
                self.assertEqual(um["minBaseVersion"], "v0.2.0-alpha")
                self.assertEqual(um["compatibleBaselines"], ["v0.2.0-alpha"])
                self.assertEqual(um["targetVersion"], "v0.2.5-alpha")
                self.assertTrue(um["releaseMetaSha256"])
                zf.extractall(extracted)

            ps1 = extracted / "Apply-Update.ps1"

            def run_apply(target_dir: Path | str, sim_procs: list[str] | None = None) -> subprocess.CompletedProcess:
                target_str = str(target_dir)
                cmd = [
                    "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(ps1),
                    "-TargetDir", target_str,
                    "-NonInteractive",
                ]
                if sim_procs is not None:
                    if sim_procs:
                        cmd += ["-SimulatedRunningProcesses", ",".join(sim_procs)]
                    else:
                        # Pass empty array via wrapper so real running game/HUD on host never flakes this unit test
                        ps_cmd = f"& '{str(ps1).replace(chr(39), chr(39)*2)}' -TargetDir '{target_str.replace(chr(39), chr(39)*2)}' -NonInteractive -SimulatedRunningProcesses @(); exit $LASTEXITCODE"
                        return subprocess.run(
                            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                        )
                return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")

            # Verify Apply-Update.bat uses -STA for FolderBrowserDialog compatibility
            bat_text = (extracted / "Apply-Update.bat").read_text(encoding="utf-8")
            self.assertIn("-STA", bat_text)

            # Guard 1a: Wrong/non-WitcherGuide directory refused (exit 3)
            wrong_dir = root / "random-folder"
            wrong_dir.mkdir()
            r_wrong = run_apply(wrong_dir, [])
            self.assertEqual(r_wrong.returncode, 3, f"Expected exit 3 for wrong dir:\n{r_wrong.stdout}\n{r_wrong.stderr}")

            # Guard 1b: Unsupported old base version (v0.1.0-alpha) refused (exit 4)
            bad_ver_dir = root / "old-v010"
            (bad_ver_dir / "app").mkdir(parents=True)
            (bad_ver_dir / "WitcherGuide.exe").write_bytes(b"MZ-V010")
            (bad_ver_dir / "release-meta.json").write_text(
                json.dumps({"guideRelease": "agy-round100-old", "portableContentRelease": "v0.1.0-alpha-old"}),
                encoding="utf-8",
            )
            r_badver = run_apply(bad_ver_dir, [])
            self.assertEqual(r_badver.returncode, 4, f"Expected exit 4 for unsupported base:\n{r_badver.stdout}\n{r_badver.stderr}")
            self.assertEqual((bad_ver_dir / "WitcherGuide.exe").read_bytes(), b"MZ-V010")

            # Prepare valid simulated v0.2.0-alpha install
            sim = root / "WitcherGuide"
            (sim / "app/nav").mkdir(parents=True)
            (sim / "runtime").mkdir(parents=True)
            (sim / "WitcherGuide.exe").write_bytes(b"MZ-WG-V020")
            (sim / "app/nav/same.py").write_bytes(same_b)
            (sim / "app/nav/router.py").write_bytes(b"old-router-v020")
            (sim / "app/nav/legacy.py").write_bytes(b"obsolete-v020")
            (sim / "user-config.json").write_text('{"language":"zh","custom":true}\n', encoding="utf-8")
            (sim / "runtime/progress.json").write_text('{"slot":1}\n', encoding="utf-8")
            (sim / "release-meta.json").write_text(json.dumps(b020_meta, ensure_ascii=False), encoding="utf-8")

            # Guard 2: Running eldenring.exe / WitcherGuide.exe / MemoryProbe.exe refused (exit 5) without modifying install
            for proc_name in ("eldenring", "WitcherGuide", "MemoryProbe"):
                r_proc = run_apply(sim, [proc_name])
                self.assertEqual(r_proc.returncode, 5, f"Expected exit 5 when {proc_name} running:\n{r_proc.stdout}\n{r_proc.stderr}")
                self.assertEqual((sim / "app/nav/router.py").read_bytes(), b"old-router-v020")

            # Happy path with trailing backslash (e.g. tab-completed path): applies update, preserves runtime/ & user-config.json, removes legacy.py, verifies SHA256
            r_ok = run_apply(str(sim) + "\\", [])
            self.assertEqual(r_ok.returncode, 0, f"Expected exit 0 with trailing backslash:\nSTDOUT:\n{r_ok.stdout}\nSTDERR:\n{r_ok.stderr}")
            self.assertIn("v0.2.0-alpha -> v0.2.5-alpha", r_ok.stdout)
            self.assertEqual((sim / "app/nav/router.py").read_bytes(), chg_b)
            self.assertEqual((sim / "app/nav/helper.py").read_bytes(), add_b)
            self.assertFalse((sim / "app/nav/legacy.py").exists())
            self.assertEqual((sim / "user-config.json").read_text(encoding="utf-8").strip(), '{"language":"zh","custom":true}')
            self.assertEqual((sim / "runtime/progress.json").read_text(encoding="utf-8").strip(), '{"slot":1}')

            # Guard 4: Tampered payload file caught BEFORE overwriting healthy target install (exit 6, target intact!)
            (extracted / "app/nav/router.py").write_bytes(b"CORRUPTED-BYTES")
            r_corrupt = run_apply(sim, [])
            self.assertEqual(r_corrupt.returncode, 6, f"Expected exit 6 on SHA256 mismatch:\n{r_corrupt.stdout}\n{r_corrupt.stderr}")
            self.assertEqual((sim / "app/nav/router.py").read_bytes(), chg_b, "Corrupted update must not overwrite existing healthy file")

            # Guard 5: Real Apply-Update.bat execution via cmd.exe (catches cmd.exe parenthesis parse bugs like rc=255!)
            bat_upd_dir = root / "更新 包 (v0.2.5)"
            with zipfile.ZipFile(out_zip, "r") as zf:
                zf.extractall(bat_upd_dir)
            bat_file = bat_upd_dir / "Apply-Update.bat"
            sim_bat_parent = root / "测试 游戏 目录"
            sim_bat = sim_bat_parent / "WitcherGuide"
            (sim_bat / "app/nav").mkdir(parents=True)
            (sim_bat / "runtime").mkdir(parents=True)
            (sim_bat / "WitcherGuide.exe").write_bytes(b"MZ-WG-V020")
            (sim_bat / "app/nav/same.py").write_bytes(same_b)
            (sim_bat / "app/nav/router.py").write_bytes(b"old-router-v020")
            (sim_bat / "app/nav/legacy.py").write_bytes(b"obsolete-v020")
            (sim_bat / "user-config.json").write_text('{"language":"zh","batSentinel":true}\n', encoding="utf-8")
            (sim_bat / "runtime/progress.json").write_text('{"slot":2}\n', encoding="utf-8")
            (sim_bat / "release-meta.json").write_text(json.dumps(b020_meta, ensure_ascii=False), encoding="utf-8")

            # Pass clean environment with no running-proc simulation by wrapping via non-matching proc list
            bat_cmd_ok = f'cmd.exe /c ""{bat_file}" -TargetDir "{sim_bat}" -NonInteractive -SimulatedRunningProcesses none"'
            r_bat_ok = subprocess.run(bat_cmd_ok, capture_output=True)
            bat_out_ok = r_bat_ok.stdout.decode("utf-8", errors="replace")
            bat_err_ok = r_bat_ok.stderr.decode("utf-8", errors="replace")
            self.assertEqual(r_bat_ok.returncode, 0, f"Apply-Update.bat happy path failed:\nSTDOUT:\n{bat_out_ok}\nSTDERR:\n{bat_err_ok}")
            self.assertIn("升级成功", bat_out_ok)
            self.assertIn("v0.2.0-alpha -> v0.2.5-alpha", bat_out_ok)
            self.assertEqual((sim_bat / "app/nav/router.py").read_bytes(), chg_b)
            self.assertFalse((sim_bat / "app/nav/legacy.py").exists())
            self.assertIn('"batSentinel":true', (sim_bat / "user-config.json").read_text(encoding="utf-8"))

            # Error path via Apply-Update.bat must propagate exit code 3 (never crash with cmd.exe parse error 255)
            bat_cmd_err = f'cmd.exe /c ""{bat_file}" -TargetDir "{wrong_dir}" -NonInteractive -SimulatedRunningProcesses none"'
            r_bat_err = subprocess.run(bat_cmd_err, input=b"\r\n", capture_output=True)
            self.assertEqual(
                r_bat_err.returncode,
                3,
                f"Apply-Update.bat error path must return 3 (not 255):\nSTDOUT:\n{r_bat_err.stdout.decode('utf-8', errors='replace')}\nSTDERR:\n{r_bat_err.stderr.decode('utf-8', errors='replace')}",
            )

            # Guard 6 (v0.2.6 regression): Standalone temp update dir WITH release-meta.json + WitcherGuide.exe + app/
            # next to sibling WitcherGuide/ -> running Apply-Update.bat with NO -TargetDir MUST update sibling WitcherGuide/
            # (NOT self-verify the temp folder!).
            sib_parent = root / "测试目录 (v0.2.6)"
            sib_upd = sib_parent / "更新包"
            sib_wg = sib_parent / "WitcherGuide"
            with zipfile.ZipFile(out_zip, "r") as zf:
                zf.extractall(sib_upd)
            self.assertTrue((sib_upd / "release-meta.json").is_file())
            self.assertTrue((sib_upd / "WitcherGuide.exe").is_file())
            self.assertTrue((sib_upd / "app").is_dir())
            (sib_wg / "app/nav").mkdir(parents=True)
            (sib_wg / "runtime").mkdir(parents=True)
            (sib_wg / "WitcherGuide.exe").write_bytes(b"MZ-WG-V020")
            (sib_wg / "app/nav/same.py").write_bytes(same_b)
            (sib_wg / "app/nav/router.py").write_bytes(b"old-router-v020")
            (sib_wg / "app/nav/legacy.py").write_bytes(b"obsolete-v020")
            (sib_wg / "user-config.json").write_text('{"language":"zh","siblingSentinel":true}\n', encoding="utf-8")
            (sib_wg / "runtime/progress.json").write_text('{"slot":3}\n', encoding="utf-8")
            (sib_wg / "release-meta.json").write_text(json.dumps(b020_meta, ensure_ascii=False), encoding="utf-8")

            sib_cmd = f'cmd.exe /c ""{sib_upd / "Apply-Update.bat"}" -NonInteractive -SimulatedRunningProcesses none"'
            r_sib = subprocess.run(sib_cmd, capture_output=True)
            sib_out = r_sib.stdout.decode("utf-8", errors="replace")
            sib_err = r_sib.stderr.decode("utf-8", errors="replace")
            self.assertEqual(r_sib.returncode, 0, f"Standalone sibling auto-discovery failed:\nSTDOUT:\n{sib_out}\nSTDERR:\n{sib_err}")
            self.assertIn("v0.2.0-alpha -> v0.2.5-alpha", sib_out)
            self.assertEqual((sib_wg / "WitcherGuide.exe").read_bytes(), b"MZ-WG-V025")
            self.assertEqual((sib_wg / "app/nav/router.py").read_bytes(), chg_b)
            self.assertEqual((sib_wg / "app/nav/helper.py").read_bytes(), add_b)
            self.assertEqual((sib_wg / "app/nav/same.py").read_bytes(), same_b)
            self.assertFalse((sib_wg / "app/nav/legacy.py").exists())
            self.assertIn('"siblingSentinel":true', (sib_wg / "user-config.json").read_text(encoding="utf-8"))
            self.assertEqual((sib_wg / "runtime/progress.json").read_text(encoding="utf-8").strip(), '{"slot":3}')

            # Guard 7 (v0.2.6 regression): Standalone temp update dir with NO sibling WitcherGuide/ in -NonInteractive
            # MUST exit with code 3 (refusing fake self-success!).
            orphan_parent = root / "isolated-temp-only"
            orphan_upd = orphan_parent / "Update-Only"
            with zipfile.ZipFile(out_zip, "r") as zf:
                zf.extractall(orphan_upd)
            orphan_cmd = f'cmd.exe /c ""{orphan_upd / "Apply-Update.bat"}" -NonInteractive -SimulatedRunningProcesses none"'
            r_orphan = subprocess.run(orphan_cmd, input=b"\r\n", capture_output=True)
            self.assertEqual(
                r_orphan.returncode,
                3,
                f"Standalone update dir with no target must exit 3 (not fake 0):\nSTDOUT:\n{r_orphan.stdout.decode('utf-8', errors='replace')}\nSTDERR:\n{r_orphan.stderr.decode('utf-8', errors='replace')}",
            )

            # Guard 8 (v0.2.6 regression): Direct in-place extract over existing WitcherGuide/ install ->
            # Apply-Update.bat with NO -TargetDir MUST detect in-place, clean legacy.py, verify SHA-256, and exit 0.
            inplace_wg = root / "InPlace-WitcherGuide"
            (inplace_wg / "app/nav").mkdir(parents=True)
            (inplace_wg / "runtime").mkdir(parents=True)
            (inplace_wg / "WitcherGuide.exe").write_bytes(b"MZ-WG-V020")
            (inplace_wg / "app/nav/same.py").write_bytes(same_b)
            (inplace_wg / "app/nav/router.py").write_bytes(b"old-router-v020")
            (inplace_wg / "app/nav/legacy.py").write_bytes(b"obsolete-v020")
            (inplace_wg / "user-config.json").write_text('{"language":"zh","inPlaceSentinel":true}\n', encoding="utf-8")
            (inplace_wg / "runtime/progress.json").write_text('{"slot":4}\n', encoding="utf-8")
            (inplace_wg / "release-meta.json").write_text(json.dumps(b020_meta, ensure_ascii=False), encoding="utf-8")
            with zipfile.ZipFile(out_zip, "r") as zf:
                zf.extractall(inplace_wg)
            inplace_cmd = f'cmd.exe /c ""{inplace_wg / "Apply-Update.bat"}" -NonInteractive -SimulatedRunningProcesses none"'
            r_inplace = subprocess.run(inplace_cmd, capture_output=True)
            inplace_out = r_inplace.stdout.decode("utf-8", errors="replace")
            inplace_err = r_inplace.stderr.decode("utf-8", errors="replace")
            self.assertEqual(r_inplace.returncode, 0, f"In-place extract Apply-Update.bat failed:\nSTDOUT:\n{inplace_out}\nSTDERR:\n{inplace_err}")
            self.assertEqual((inplace_wg / "WitcherGuide.exe").read_bytes(), b"MZ-WG-V025")
            self.assertEqual((inplace_wg / "app/nav/router.py").read_bytes(), chg_b)
            self.assertEqual((inplace_wg / "app/nav/helper.py").read_bytes(), add_b)
            self.assertEqual((inplace_wg / "app/nav/same.py").read_bytes(), same_b)
            self.assertFalse((inplace_wg / "app/nav/legacy.py").exists())
            self.assertIn('"inPlaceSentinel":true', (inplace_wg / "user-config.json").read_text(encoding="utf-8"))
            self.assertEqual((inplace_wg / "runtime/progress.json").read_text(encoding="utf-8").strip(), '{"slot":4}')

            # Guard 9 (v0.2.6 review fix): Standalone temp update dir with CORRUPTED/TRUNCATED release-meta.json
            # beside a valid sibling WitcherGuide/ MUST still detect standalone dir -> find sibling -> fail pre-verify
            # with clean exit code 6 (NOT raw ConvertFrom-Json crash rc=1!) and leave sibling untouched.
            corrupt_sib_parent = root / "corrupt-meta-sibling"
            corrupt_sib_upd = corrupt_sib_parent / "Update-Corrupt"
            corrupt_sib_wg = corrupt_sib_parent / "WitcherGuide"
            with zipfile.ZipFile(out_zip, "r") as zf:
                zf.extractall(corrupt_sib_upd)
            (corrupt_sib_upd / "release-meta.json").write_text("{truncated json", encoding="utf-8")
            (corrupt_sib_wg / "app/nav").mkdir(parents=True)
            (corrupt_sib_wg / "WitcherGuide.exe").write_bytes(b"MZ-WG-V020")
            (corrupt_sib_wg / "app/nav/same.py").write_bytes(same_b)
            (corrupt_sib_wg / "app/nav/router.py").write_bytes(b"old-router-v020")
            (corrupt_sib_wg / "release-meta.json").write_text(json.dumps(b020_meta, ensure_ascii=False), encoding="utf-8")
            r_csib = subprocess.run(
                f'cmd.exe /c ""{corrupt_sib_upd / "Apply-Update.bat"}" -NonInteractive -SimulatedRunningProcesses none"',
                input=b"\r\n", capture_output=True,
            )
            self.assertEqual(
                r_csib.returncode,
                6,
                f"Corrupt release-meta.json with sibling must exit 6 (not 1):\nSTDOUT:\n{r_csib.stdout.decode('utf-8', errors='replace')}\nSTDERR:\n{r_csib.stderr.decode('utf-8', errors='replace')}",
            )
            self.assertEqual((corrupt_sib_wg / "app/nav/router.py").read_bytes(), b"old-router-v020")

            # Guard 10 (v0.2.6 review fix): Orphan standalone temp update dir with CORRUPTED release-meta.json
            # and NO sibling MUST exit cleanly with code 3 (NOT raw ConvertFrom-Json crash rc=1).
            corrupt_orphan_upd = root / "corrupt-meta-orphan" / "Update-Corrupt"
            with zipfile.ZipFile(out_zip, "r") as zf:
                zf.extractall(corrupt_orphan_upd)
            (corrupt_orphan_upd / "release-meta.json").write_text("{truncated json", encoding="utf-8")
            r_corph = subprocess.run(
                f'cmd.exe /c ""{corrupt_orphan_upd / "Apply-Update.bat"}" -NonInteractive -SimulatedRunningProcesses none"',
                input=b"\r\n", capture_output=True,
            )
            self.assertEqual(
                r_corph.returncode,
                3,
                f"Orphan corrupt release-meta.json must exit 3 (not 1):\nSTDOUT:\n{r_corph.stdout.decode('utf-8', errors='replace')}\nSTDERR:\n{r_corph.stderr.decode('utf-8', errors='replace')}",
            )

            # Guard 11 (v0.2.6 review fix): Corrupted update-manifest.json MUST exit cleanly with code 2 (NOT rc=1).
            corrupt_um_upd = root / "corrupt-manifest" / "Update-BadManifest"
            with zipfile.ZipFile(out_zip, "r") as zf:
                zf.extractall(corrupt_um_upd)
            (corrupt_um_upd / "update-manifest.json").write_text("{bad manifest", encoding="utf-8")
            r_cum = subprocess.run(
                f'cmd.exe /c ""{corrupt_um_upd / "Apply-Update.bat"}" -NonInteractive -SimulatedRunningProcesses none"',
                input=b"\r\n", capture_output=True,
            )
            self.assertEqual(
                r_cum.returncode,
                2,
                f"Corrupt update-manifest.json must exit 2 (not 1):\nSTDOUT:\n{r_cum.stdout.decode('utf-8', errors='replace')}\nSTDERR:\n{r_cum.stderr.decode('utf-8', errors='replace')}",
            )

            # Guard 12 (v0.2.6 review fix): Update extracted into a SUBFOLDER inside WitcherGuide/
            # (e.g. WitcherGuide/Update-v026/) MUST auto-discover parent WitcherGuide/ and update cleanly.
            sub_wg = root / "NestedParent" / "WitcherGuide"
            sub_upd = sub_wg / "Update-v026"
            (sub_wg / "app/nav").mkdir(parents=True)
            (sub_wg / "runtime").mkdir(parents=True)
            (sub_wg / "WitcherGuide.exe").write_bytes(b"MZ-WG-V020")
            (sub_wg / "app/nav/same.py").write_bytes(same_b)
            (sub_wg / "app/nav/router.py").write_bytes(b"old-router-v020")
            (sub_wg / "app/nav/legacy.py").write_bytes(b"obsolete-v020")
            (sub_wg / "user-config.json").write_text('{"language":"zh","subSentinel":true}\n', encoding="utf-8")
            (sub_wg / "runtime/progress.json").write_text('{"slot":5}\n', encoding="utf-8")
            (sub_wg / "release-meta.json").write_text(json.dumps(b020_meta, ensure_ascii=False), encoding="utf-8")
            with zipfile.ZipFile(out_zip, "r") as zf:
                zf.extractall(sub_upd)
            r_sub = subprocess.run(
                f'cmd.exe /c ""{sub_upd / "Apply-Update.bat"}" -NonInteractive -SimulatedRunningProcesses none"',
                capture_output=True,
            )
            self.assertEqual(
                r_sub.returncode,
                0,
                f"Nested subfolder auto-parent discovery failed:\nSTDOUT:\n{r_sub.stdout.decode('utf-8', errors='replace')}\nSTDERR:\n{r_sub.stderr.decode('utf-8', errors='replace')}",
            )
            self.assertEqual((sub_wg / "WitcherGuide.exe").read_bytes(), b"MZ-WG-V025")
            self.assertEqual((sub_wg / "app/nav/router.py").read_bytes(), chg_b)
            self.assertFalse((sub_wg / "app/nav/legacy.py").exists())
            self.assertIn('"subSentinel":true', (sub_wg / "user-config.json").read_text(encoding="utf-8"))

    def test_detached_hud_helper_is_wired_and_passes_privacy_and_allowlist_checks(self):
        import portable_payload as pp

        helper_src = TOOLS_DIR / "launch_detached_hud.py"
        self.assertTrue(helper_src.is_file(), f"Missing {helper_src}")
        extract_src = (TOOLS_DIR / "extract_release.py").read_text(encoding="utf-8")
        self.assertIn("tools/launch_detached_hud.py", extract_src)
        self.assertIn("app/hud-bin/launch_detached_hud.py", extract_src)

        with tempfile.TemporaryDirectory(prefix="wg-pfp-dhud-") as td:
            root = Path(td)
            dist = root / "dist"
            pub = root / "publish"
            (dist / "app/hud-bin").mkdir(parents=True)
            pub.mkdir()
            exe = dist / "WitcherGuide.exe"
            exe.write_bytes(b"MZ-DUMMY")
            helper_dst = dist / "app/hud-bin/launch_detached_hud.py"
            helper_bytes = helper_src.read_bytes()
            helper_dst.write_bytes(helper_bytes)

            hashes = {
                "WitcherGuide.exe": _sha256_bytes(exe.read_bytes()),
                "app/hud-bin/launch_detached_hud.py": _sha256_bytes(helper_bytes),
            }
            scanned = pp.scan(dist, hashes=hashes)
            self.assertEqual(scanned, 2)

            meta = {"sha256": hashes}
            manifest = {
                "categories": [{"id": "guide_core"}],
                "items": [{"id": "guide_hud", "category": "guide_core", "required": True}],
            }
            (dist / "release-meta.json").write_text(json.dumps(meta), encoding="utf-8")

            try:
                pfp._find_7z_exe()
            except FileNotFoundError:
                return
            out_7z = pfp.resolve_portable_7z_path(pub, "v0.2.6-alpha", None)
            with mock.patch.object(pfp, "check_dist", return_value=(meta, manifest)):
                n_files, _ = pfp.build_portable_7z(dist, out_7z, level=1, threads=2)
            self.assertEqual(n_files, 4)
            self.assertTrue(out_7z.is_file())

    def test_apply_update_auto_closes_windowless_companion_and_hard_blocks_eldenring(self):
        import shutil
        import zipfile

        with tempfile.TemporaryDirectory(prefix="wg-pfp-tray-") as td:
            root = Path(td)
            dist = root / "dist"
            pub = root / "publish"
            (dist / "app/nav").mkdir(parents=True)
            (dist / "runtime/cache").mkdir(parents=True)
            pub.mkdir()

            same_b = b"same-content"
            chg_b = b"new-router-v027"
            keep_b = b""
            (dist / "WitcherGuide.exe").write_bytes(b"MZ-WG-V027")
            (dist / "app/nav/same.py").write_bytes(same_b)
            (dist / "app/nav/router.py").write_bytes(chg_b)
            (dist / "runtime/cache/.keep").write_bytes(keep_b)

            cur_meta = {
                "product": "女巫的指引 (WitcherGuide)",
                "version": "v0.2.7-alpha",
                "guideRelease": "agy-round216-dev",
                "portableContentRelease": "agy-round216-dev-portable-abc",
                "upstreamContentManifestSha": "sha216",
                "packagerSha": "pack216",
                "sha256": {
                    "WitcherGuide.exe": _sha256_bytes(b"MZ-WG-V027"),
                    "app/nav/same.py": _sha256_bytes(same_b),
                    "app/nav/router.py": _sha256_bytes(chg_b),
                    "runtime/cache/.keep": _sha256_bytes(keep_b),
                },
            }
            (dist / "release-meta.json").write_text(json.dumps(cur_meta, ensure_ascii=False), encoding="utf-8")
            manifest = {"categories": [{"id": "guide_core"}], "items": [{"id": "guide_hud", "category": "guide_core", "required": True}]}

            b026_meta = {
                "product": "女巫的指引 (WitcherGuide)",
                "version": "v0.2.6-alpha",
                "guideRelease": "agy-round214-dev",
                "portableContentRelease": "agy-round214-dev-portable-026",
                "upstreamContentManifestSha": "sha214",
                "packagerSha": "pack026",
                "sha256": {
                    "WitcherGuide.exe": _sha256_bytes(b"MZ-WG-V026"),
                    "app/nav/same.py": _sha256_bytes(same_b),
                    "app/nav/router.py": _sha256_bytes(b"old-router-v026"),
                    "runtime/cache/.keep": _sha256_bytes(keep_b),
                },
            }
            (pub / "release-meta-v0.2.6-alpha.json").write_text(json.dumps(b026_meta, ensure_ascii=False), encoding="utf-8")

            out_zip = pfp.resolve_update_zip_path(pub, "v0.2.7-alpha", None)
            with mock.patch.object(pfp, "check_dist", return_value=(cur_meta, manifest)):
                pfp.build_cumulative_update_zip(dist, out_zip, "v0.2.7-alpha", ["v0.2.6-alpha"], pub)

            extracted = root / "upd-v027"
            with zipfile.ZipFile(out_zip, "r") as zf:
                readme_text = zf.read("UPDATE-README.txt").decode("utf-8")
                self.assertIn("EldenSaveHotkeys.exe", readme_text)
                zf.extractall(extracted)

            ps1 = extracted / "Apply-Update.ps1"
            ps1_text = ps1.read_text(encoding="utf-8-sig")
            for proc_name in ("EldenSaveHotkeys", "GuideTestHud", "MemoryProbe", "WitcherGuide", "WitcherGuide-Settings"):
                self.assertIn(f"'{proc_name}'", ps1_text)

            sim = root / "WitcherGuide"
            (sim / "app/nav").mkdir(parents=True)
            (sim / "runtime").mkdir(parents=True)
            (sim / "WitcherGuide.exe").write_bytes(b"MZ-WG-V026")
            (sim / "app/nav/same.py").write_bytes(same_b)
            (sim / "app/nav/router.py").write_bytes(b"old-router-v026")
            (sim / "user-config.json").write_text('{"language":"zh"}\n', encoding="utf-8")
            (sim / "release-meta.json").write_text(json.dumps(b026_meta, ensure_ascii=False), encoding="utf-8")

            # 1) Hard-block eldenring (exit 5) and simulated unclosable tray companion (exit 5)
            for sim_proc in ("eldenring", "EldenSaveHotkeys", "WitcherGuide-Settings"):
                r_blk = subprocess.run(
                    [
                        "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(ps1),
                        "-TargetDir", str(sim),
                        "-NonInteractive",
                        "-SimulatedRunningProcesses", sim_proc,
                    ],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                self.assertEqual(r_blk.returncode, 5, f"Expected exit 5 for {sim_proc}:\n{r_blk.stdout}\n{r_blk.stderr}")
                self.assertEqual((sim / "app/nav/router.py").read_bytes(), b"old-router-v026")

            # 2) REAL auto-close of a windowless background companion process whose EXACT executable
            # inside the target install folder is being overwritten (mirrors tray EldenSaveHotkeys.exe).
            import os
            dummy_exe = sim / "WgDummyTrayTest.exe"
            shutil.copy2(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "ping.exe", dummy_exe)
            new_dummy_b = b"MZ-WG-V027-OVERWRITTEN-TRAY-BIN"
            (extracted / "WgDummyTrayTest.exe").write_bytes(new_dummy_b)
            um_path = extracted / "update-manifest.json"
            um_doc = json.loads(um_path.read_text(encoding="utf-8"))
            um_doc["files"]["WgDummyTrayTest.exe"] = _sha256_bytes(new_dummy_b)
            um_path.write_text(json.dumps(um_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            # 2a) Unclosable protected/elevated process MUST exit 5 with ZERO false-positive "closed" stdout
            r_elev = subprocess.run(
                [
                    "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(ps1),
                    "-TargetDir", str(sim),
                    "-NonInteractive",
                    "-CompanionProcessNames", "Registry",
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(r_elev.returncode, 5, f"Expected exit 5 for unclosable Registry:\n{r_elev.stdout}\n{r_elev.stderr}")
            self.assertNotIn("已自动关闭向导辅助进程", r_elev.stdout)
            self.assertNotIn("Automatically closed companion process(es)", r_elev.stdout)
            self.assertEqual((sim / "app/nav/router.py").read_bytes(), b"old-router-v026")

            create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            dummy_proc = subprocess.Popen(
                [str(dummy_exe), "127.0.0.1", "-n", "60"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=create_no_window,
            )
            try:
                self.assertIsNone(dummy_proc.poll(), "Dummy windowless companion should be running")
                r_auto = subprocess.run(
                    [
                        "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(ps1),
                        "-TargetDir", str(sim),
                        "-NonInteractive",
                        "-CompanionProcessNames", "WgDummyTrayTest",
                    ],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                self.assertEqual(
                    r_auto.returncode, 0,
                    f"Real auto-close companion update failed:\nSTDOUT:\n{r_auto.stdout}\nSTDERR:\n{r_auto.stderr}",
                )
                self.assertIn("已自动关闭向导辅助进程：WgDummyTrayTest", r_auto.stdout)
                self.assertIn("Automatically closed companion process(es): WgDummyTrayTest", r_auto.stdout)
                self.assertIsNotNone(dummy_proc.poll(), "Windowless companion process should have been terminated by Apply-Update.ps1")
                self.assertEqual(dummy_exe.read_bytes(), new_dummy_b, "Previously locked companion EXE must be cleanly overwritten")
                self.assertEqual((sim / "app/nav/router.py").read_bytes(), chg_b)
                self.assertEqual((sim / "WitcherGuide.exe").read_bytes(), b"MZ-WG-V027")
            finally:
                if dummy_proc.poll() is None:
                    dummy_proc.kill()
                    dummy_proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
