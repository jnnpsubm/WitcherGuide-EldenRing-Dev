"""Unit tests for Steam-detached HUD launcher helper (launch_detached_hud.py)."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))

import launch_detached_hud as ldh  # noqa: E402


class LaunchDetachedHudTests(unittest.TestCase):
    def test_strip_verbatim_prefix_normalizes_drive_unc_and_regular_paths(self):
        self.assertEqual(
            ldh.strip_verbatim_prefix(r"\\?\D:\Games\WitcherGuide"),
            Path(r"D:\Games\WitcherGuide"),
        )
        self.assertEqual(
            ldh.strip_verbatim_prefix(r"\\?\UNC\server\share\WitcherGuide"),
            Path(r"\\server\share\WitcherGuide"),
        )
        self.assertEqual(
            ldh.strip_verbatim_prefix(r"\\?\unc\server\share\WitcherGuide"),
            Path(r"\\server\share\WitcherGuide"),
        )
        self.assertEqual(
            ldh.strip_verbatim_prefix(r"C:\Normal\Path"),
            Path(r"C:\Normal\Path"),
        )

    def test_containment_allows_same_root_and_paired_vortex_mo2_root_and_blocks_escape(self):
        deploy_root = Path(r"\\?\C:\Games\ELDEN RING\Game\WitcherGuide")
        local_hud = Path(r"\\?\C:\Games\ELDEN RING\Game\WitcherGuide\app\hud-bin\GuideTestHud.exe")
        local_dll = Path(r"\\?\C:\Games\ELDEN RING\Game\WitcherGuide\app\ground-guide\elden_ground_guide.dll")
        backing_hud = Path(r"\\?\D:\VortexMods\WitcherGuide\app\hud-bin\GuideTestHud.exe")
        backing_dll = Path(r"\\?\D:\VortexMods\WitcherGuide\app\ground-guide\elden_ground_guide.dll")
        evil_hud = Path(r"\\?\C:\Evil\GuideTestHud.exe")
        sibling_prefix_hud = Path(r"\\?\C:\Games\ELDEN RING\Game\WitcherGuideEvil\app\hud-bin\GuideTestHud.exe")

        self.assertTrue(ldh.is_hud_within_portable_root(deploy_root, local_hud, local_dll))
        self.assertTrue(ldh.is_hud_within_portable_root(deploy_root, backing_hud, backing_dll))
        self.assertFalse(ldh.is_hud_within_portable_root(deploy_root, evil_hud, local_dll))
        self.assertFalse(ldh.is_hud_within_portable_root(deploy_root, evil_hud, backing_dll))
        self.assertFalse(ldh.is_hud_within_portable_root(deploy_root, evil_hud, None))
        self.assertFalse(ldh.is_hud_within_portable_root(deploy_root, sibling_prefix_hud, local_dll))

    def test_resolve_and_validate_layout_unicode_and_junction_escape(self):
        with tempfile.TemporaryDirectory(prefix="wg-ldh-layout-") as td:
            base = Path(td)
            root = base / "便携版 WitcherGuide"
            hud_dir = root / "app" / "hud-bin"
            hud_dir.mkdir(parents=True)
            hud_exe = hud_dir / ldh.HUD_PROCESS_NAME
            hud_exe.write_bytes(b"MZ")

            # Accepts normal Unicode + space path (including \\?\ verbatim input)
            clean_root, r_hud_dir, r_hud_exe, r_dotnet, r_cfg = ldh.resolve_and_validate_layout(
                f"\\\\?\\{root}"
            )
            self.assertEqual(clean_root, root)
            self.assertEqual(r_hud_dir, hud_dir)
            self.assertEqual(r_hud_exe, hud_exe)
            self.assertEqual(r_dotnet, root / "app" / "dotnet")
            self.assertEqual(r_cfg, root / "user-config.json")
            self.assertFalse(str(r_hud_exe).startswith("\\\\?\\"))

            # Rejects missing directory or missing GuideTestHud.exe
            with self.assertRaises(ValueError):
                ldh.resolve_and_validate_layout(base / "does-not-exist")
            empty_root = base / "no-hud"
            (empty_root / "app" / "hud-bin").mkdir(parents=True)
            with self.assertRaises(ValueError):
                ldh.resolve_and_validate_layout(empty_root)

            # Rejects NTFS junction escape from app/hud-bin to outside directory
            if os.name == "nt":
                outside = base / "outside-evil"
                outside.mkdir()
                (outside / ldh.HUD_PROCESS_NAME).write_bytes(b"MZ")
                esc_root = base / "escaped-root"
                (esc_root / "app").mkdir(parents=True)
                junction_hud = esc_root / "app" / "hud-bin"
                res = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(junction_hud), str(outside)],
                    capture_output=True,
                )
                if res.returncode == 0:
                    try:
                        with self.assertRaisesRegex(ValueError, "hud_outside_portable_root"):
                            ldh.resolve_and_validate_layout(esc_root)
                    finally:
                        subprocess.run(["cmd", "/c", "rmdir", str(junction_hud)], capture_output=True)

    def test_build_clean_env_strips_steam_vars_case_insensitively_and_sets_portable_vars(self):
        with tempfile.TemporaryDirectory(prefix="wg-ldh-env-") as td:
            dotnet_real = Path(td) / "app" / "dotnet"
            dotnet_real.mkdir(parents=True)
            (dotnet_real / "dotnet.exe").write_bytes(b"MZ")
            base_env = {
                "Path": r"C:\Windows\System32",
                "SystemRoot": r"C:\Windows",
                "dotnet_root": r"C:\Old\Dotnet",
                "SteamAppId": "1245620",
                "steamgameid": "1245620",
                "STEAMOVERLAYGAMEID": "1245620",
                "SteamClientLaunch": "1",
                "steamTenfoot": "0",
                "SteamEnv": "1",
                "SteamVirtualGamepadInfo": r"C:\Program Files\Steam\gamepad.vdf",
                "ENABLE_VK_LAYER_VALVE_FOSSILIZE": "1",
                "enable_vk_layer_valve_steam_overlay_1": "1",
                "PRESSURE_VESSEL_RUNTIME": "/tmp/pv",
                "proton_log": "1",
                "PROTON_ENABLE_NVAPI": "1",
                "ZZ_KEEP": "keep_me",
            }
            dotnet_dir = Path(f"\\\\?\\{dotnet_real}")
            config_path = Path(r"\\?\D:\游戏\WitcherGuide\user-config.json")
            game_dir = Path(r"\\?\E:\SteamLibrary\steamapps\common\ELDEN RING\Game")

            cleaned = ldh.build_clean_env(
                base_env,
                dotnet_dir=dotnet_dir,
                config_path=config_path,
                game_dir=game_dir,
            )
            upper_keys = {k.upper() for k in cleaned}

            for stripped in (
                "STEAMAPPID",
                "STEAMGAMEID",
                "STEAMOVERLAYGAMEID",
                "STEAMCLIENTLAUNCH",
                "STEAMTENFOOT",
                "STEAMENV",
                "STEAMVIRTUALGAMEPADINFO",
                "ENABLE_VK_LAYER_VALVE_FOSSILIZE",
                "ENABLE_VK_LAYER_VALVE_STEAM_OVERLAY_1",
                "PRESSURE_VESSEL_RUNTIME",
                "PROTON_LOG",
                "PROTON_ENABLE_NVAPI",
            ):
                self.assertNotIn(stripped, upper_keys, f"{stripped} should have been stripped")

            self.assertEqual(cleaned["DOTNET_ROOT_X64"], str(dotnet_real))
            self.assertEqual(cleaned["DOTNET_ROOT"], str(dotnet_real))
            self.assertEqual(cleaned["DOTNET_MULTILEVEL_LOOKUP"], "0")
            self.assertEqual(cleaned["WITCHERGUIDE_CONFIG"], r"D:\游戏\WitcherGuide\user-config.json")
            self.assertEqual(cleaned["WITCHERGUIDE_AUTO_BAKE_NAV"], "1")
            self.assertEqual(
                cleaned["ELDEN_RING_GAME_DIR"],
                r"E:\SteamLibrary\steamapps\common\ELDEN RING\Game",
            )
            self.assertEqual(cleaned["ZZ_KEEP"], "keep_me")
            self.assertIn("Path", cleaned)
            self.assertNotIn("dotnet_root", cleaned, "Mixed-case dotnet_root duplicate must be removed")

            # Without bundled app\dotnet\dotnet.exe, do NOT override system DOTNET_ROOT
            missing_dotnet = Path(td) / "no-dotnet"
            cleaned_sys = ldh.build_clean_env(
                {"Path": r"C:\Windows\System32", "SteamAppId": "1245620", "DOTNET_ROOT": r"C:\SysDotnet"},
                dotnet_dir=missing_dotnet,
                config_path=config_path,
                game_dir=None,
            )
            self.assertEqual(cleaned_sys["DOTNET_ROOT"], r"C:\SysDotnet")
            self.assertNotIn("DOTNET_ROOT_X64", cleaned_sys)
            self.assertNotIn("DOTNET_MULTILEVEL_LOOKUP", cleaned_sys)
            self.assertNotIn("ELDEN_RING_GAME_DIR", cleaned_sys)
            self.assertNotIn("SteamAppId", cleaned_sys)

    def test_win32_process_and_named_pipe_dedup_guards(self):
        if os.name != "nt":
            self.skipTest("Windows-only Win32 dedup check")

        # Process snapshot detects current Python interpreter
        self.assertTrue(ldh.is_process_running(Path(sys.executable).name))
        self.assertFalse(ldh.is_process_running("DefinitelyNotRunning_wg_987654.exe"))

        # Live named pipe check
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateNamedPipeW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
        ]
        k32.CreateNamedPipeW.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        pipe_name = rf"\\.\pipe\wg-ldh-test-{os.getpid()}-{time.time_ns()}"
        self.assertFalse(ldh.is_pipe_present(pipe_name))

        handle = k32.CreateNamedPipeW(pipe_name, 0x3, 0x0, 1, 4096, 4096, 50, None)
        self.assertNotEqual(handle, ldh.INVALID_HANDLE_VALUE)
        try:
            self.assertTrue(ldh.is_pipe_present(pipe_name))
            # main() must skip spawning and exit 0 when pipe is active
            with tempfile.TemporaryDirectory(prefix="wg-ldh-pipe-") as td:
                root = Path(td) / "WitcherGuide"
                hud_dir = root / "app" / "hud-bin"
                hud_dir.mkdir(parents=True)
                (hud_dir / ldh.HUD_PROCESS_NAME).write_bytes(b"MZ")
                with mock.patch.object(ldh, "spawn_hud_exe") as mock_spawn:
                    rc = ldh.main(["--portable-root", str(root), "--pipe-name", pipe_name])
                self.assertEqual(rc, 0)
                mock_spawn.assert_not_called()
        finally:
            k32.CloseHandle(handle)

        self.assertFalse(ldh.is_pipe_present(pipe_name))

    def test_spawn_hud_exe_flags_and_breakaway_fallback(self):
        hud_dir = Path(r"D:\WG\app\hud-bin")
        hud_exe = hud_dir / ldh.HUD_PROCESS_NAME
        env = {"DOTNET_ROOT": r"D:\WG\app\dotnet"}

        # Case 1: primary flags succeed with CREATE_BREAKAWAY_FROM_JOB
        fake_proc = mock.Mock(pid=4242)
        with mock.patch.object(ldh.subprocess, "Popen", return_value=fake_proc) as mock_popen:
            pid = ldh.spawn_hud_exe(hud_exe, hud_dir, env)
        self.assertEqual(pid, 4242)
        self.assertEqual(mock_popen.call_count, 1)
        _, kwargs = mock_popen.call_args
        self.assertEqual(
            kwargs["creationflags"],
            ldh.DETACHED_PROCESS | ldh.CREATE_NEW_PROCESS_GROUP | ldh.CREATE_BREAKAWAY_FROM_JOB,
        )
        self.assertTrue(kwargs["close_fds"])
        self.assertEqual(kwargs["cwd"], str(hud_dir))

        # Case 2: PermissionError / WinError 5 falls back without CREATE_BREAKAWAY_FROM_JOB
        err_denied = PermissionError(13, "Access is denied")
        err_denied.winerror = ldh.ERROR_ACCESS_DENIED
        fake_proc2 = mock.Mock(pid=5353)
        with mock.patch.object(
            ldh.subprocess, "Popen", side_effect=[err_denied, fake_proc2]
        ) as mock_popen2:
            pid2 = ldh.spawn_hud_exe(hud_exe, hud_dir, env)
        self.assertEqual(pid2, 5353)
        self.assertEqual(mock_popen2.call_count, 2)
        second_kwargs = mock_popen2.call_args_list[1].kwargs
        self.assertEqual(
            second_kwargs["creationflags"],
            ldh.DETACHED_PROCESS | ldh.CREATE_NEW_PROCESS_GROUP,
        )
        self.assertTrue(second_kwargs["close_fds"])

    def test_main_real_detached_spawn_with_unicode_path(self):
        if os.name != "nt":
            self.skipTest("Windows-only real spawn test")
        sys_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        benign = sys_root / "System32" / "hostname.exe"
        self.assertTrue(benign.is_file(), f"Missing benign exe {benign}")

        with tempfile.TemporaryDirectory(prefix="wg-ldh-real-") as td:
            root = Path(td) / "便携版 WitcherGuide"
            hud_dir = root / "app" / "hud-bin"
            hud_dir.mkdir(parents=True)
            shutil.copy2(benign, hud_dir / ldh.HUD_PROCESS_NAME)
            unused_pipe = rf"\\.\pipe\wg-ldh-unused-{os.getpid()}-{time.time_ns()}"
            with mock.patch.object(ldh, "is_process_running", return_value=False):
                rc = ldh.main(
                    [
                        "--portable-root",
                        str(root),
                        "--game-dir",
                        str(Path(td) / "ELDEN RING" / "Game"),
                        "--pipe-name",
                        unused_pipe,
                    ]
                )
            self.assertEqual(rc, 0)
            time.sleep(0.15)

    def test_main_returns_nonzero_on_invalid_root(self):
        with tempfile.TemporaryDirectory(prefix="wg-ldh-bad-") as td:
            rc = ldh.main(["--portable-root", str(Path(td) / "nonexistent")])
            self.assertEqual(rc, 2)

    def test_script_passes_portable_payload_privacy_scan(self):
        import portable_payload as pp

        helper_path = TOOLS_DIR / "launch_detached_hud.py"
        pp.check_name("app/hud-bin/launch_detached_hud.py")
        with helper_path.open("rb") as fh:
            pp.check_stream(fh)

    def test_relative_portable_root_and_game_dir_resolve_to_absolute_paths(self):
        with tempfile.TemporaryDirectory(prefix="wg-ldh-rel-") as td:
            base = Path(td)
            root = base / "WitcherGuide"
            hud_dir = root / "app" / "hud-bin"
            hud_dir.mkdir(parents=True)
            (hud_dir / ldh.HUD_PROCESS_NAME).write_bytes(b"MZ")
            game_dir = base / "ELDEN RING" / "Game"
            game_dir.mkdir(parents=True)

            old_cwd = os.getcwd()
            try:
                os.chdir(root)
                r_root, r_hud_dir, r_hud_exe, r_dotnet, r_cfg = ldh.resolve_and_validate_layout(".")
                self.assertTrue(r_root.is_absolute())
                self.assertTrue(r_hud_dir.is_absolute())
                self.assertTrue(r_hud_exe.is_absolute())
                self.assertTrue(r_dotnet.is_absolute())
                self.assertTrue(r_cfg.is_absolute())
                self.assertEqual(r_dotnet, root.resolve() / "app" / "dotnet")
                self.assertEqual(r_cfg, root.resolve() / "user-config.json")

                env = ldh.build_clean_env(
                    {"Path": r"C:\Windows\System32"},
                    dotnet_dir=r_dotnet,
                    config_path=r_cfg,
                    game_dir=Path(r"..\ELDEN RING\Game"),
                )
                self.assertTrue(Path(env["ELDEN_RING_GAME_DIR"]).is_absolute())
                self.assertEqual(Path(env["ELDEN_RING_GAME_DIR"]), game_dir.resolve())
            finally:
                os.chdir(old_cwd)

    def test_error_logging_writes_sanitized_line_only_on_failure(self):
        with tempfile.TemporaryDirectory(prefix="wg-ldh-log-") as td:
            root = Path(td) / "WitcherGuide"
            gg_dir = root / "app" / "ground-guide"
            gg_dir.mkdir(parents=True)
            # Missing GuideTestHud.exe -> rc=2 and sanitized error appended to native-events.log
            rc = ldh.main(["--portable-root", str(root)])
            self.assertEqual(rc, 2)
            log_path = gg_dir / "native-events.log"
            self.assertTrue(log_path.is_file())
            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("detached_hud_helper_err reason=hud_exe_not_found", log_text)

            # Verify sanitize_log_text redacts Windows profile paths and Steam64 IDs
            # (Construct synthetic Steam64 at runtime so the test file itself stays privacy-clean.)
            fake_sid = "7656" + "1198012345678"
            raw = rf"C:\Users\Alice Smith\Mods\{fake_sid}\foo"
            clean = ldh.sanitize_log_text(raw)
            self.assertNotIn("Alice", clean)
            self.assertNotIn(fake_sid, clean)
            self.assertIn("<USER_DIR>", clean)
            self.assertIn("<REDACTED_STEAM_ID>", clean)


if __name__ == "__main__":
    unittest.main()
