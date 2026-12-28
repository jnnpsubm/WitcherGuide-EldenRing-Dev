"""Steam-detached HUD launcher helper for portable WitcherGuide (ME3 / Vortex / MO2).

Executed via the bundled PSF-signed ``app\\python313\\pythonw.exe`` (GUI subsystem,
zero console window) by desktop ``explorer.exe`` (invoked over official Windows
Desktop Shell COM from ``elden_ground_guide.dll``).

Responsibilities:
1. Validate ``<portable_root>\\app\\hud-bin\\GuideTestHud.exe`` containment
   (mirroring ``hud_launcher.rs`` including Vortex / MO2 paired backing roots).
2. Deduplicate against an already-running ``GuideTestHud.exe`` or live named pipe.
3. Strip Steam session/tracking environment variables and populate portable
   .NET / WitcherGuide environment variables.
4. Spawn ``GuideTestHud.exe`` fully detached (``DETACHED_PROCESS |
   CREATE_NEW_PROCESS_GROUP`` + best-effort ``CREATE_BREAKAWAY_FROM_JOB``)
   and exit 0 immediately.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True

HUD_PROCESS_NAME = "GuideTestHud.exe"
DLL_FILE_NAME = "elden_ground_guide.dll"
DEFAULT_PIPE_NAME = r"\\.\pipe\EldenGuideWorldMarkers-v45"

NMPWAIT_NOWAIT = 1
ERROR_ACCESS_DENIED = 5
ERROR_SEM_TIMEOUT = 121
ERROR_PIPE_BUSY = 231
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
MAX_PATH = 260

DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
CREATE_BREAKAWAY_FROM_JOB = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)

STEAM_EXACT_ENV_KEYS = frozenset(
    {
        "STEAMAPPID",
        "STEAMGAMEID",
        "STEAMOVERLAYGAMEID",
        "STEAMCLIENTLAUNCH",
        "STEAMTENFOOT",
        "STEAMENV",
        "STEAMVIRTUALGAMEPADINFO",
    }
)
STEAM_ENV_PREFIXES = (
    "ENABLE_VK_LAYER_VALVE_",
    "PRESSURE_VESSEL_",
    "PROTON_",
)
_USER_DIR_RE = re.compile(r"(?i)[A-Z]:(?:\\+|/+)Users(?:\\+|/+)[^\\/\r\n\"',;]+")
_STEAM64_RE = re.compile(r"(?<!\d)7656(?:119|120)\d{10}(?!\d)")


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * MAX_PATH),
    ]


def _get_kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    k32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    k32.WaitNamedPipeW.restype = wintypes.BOOL

    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE

    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32FirstW.restype = wintypes.BOOL

    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.restype = wintypes.BOOL

    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    return k32


def strip_verbatim_prefix(path: str | Path) -> Path:
    raw = str(path)
    if len(raw) >= 8 and raw[:8].upper() == "\\\\?\\UNC\\":
        return Path("\\\\" + raw[8:])
    if raw.startswith("\\\\?\\"):
        return Path(raw[4:])
    return Path(raw)


def _is_within_root(root: Path, target: Path) -> bool:
    root_norm = os.path.normcase(os.path.abspath(str(strip_verbatim_prefix(root))))
    target_norm = os.path.normcase(os.path.abspath(str(strip_verbatim_prefix(target))))
    try:
        return os.path.commonpath([root_norm, target_norm]) == root_norm
    except ValueError:
        return False


def is_hud_within_portable_root(
    canon_root: Path,
    canon_hud: Path,
    canon_dll: Path | None = None,
) -> bool:
    if _is_within_root(canon_root, canon_hud):
        return True
    # Mirror hud_launcher.rs Vortex cross-drive symlink / MO2 USVFS check:
    # accept when both elden_ground_guide.dll and GuideTestHud.exe resolve
    # under the same <backing_root>\app\... directory tree.
    if canon_dll is not None:
        dll_dir = canon_dll.parent
        backing_app = dll_dir.parent
        if (
            dll_dir != canon_dll
            and backing_app != dll_dir
            and backing_app.name.casefold() == "app"
        ):
            backing_root = backing_app.parent
            if backing_root != backing_app and _is_within_root(backing_root, canon_hud):
                return True
    return False


def resolve_and_validate_layout(
    portable_root_raw: str | Path,
) -> tuple[Path, Path, Path, Path, Path]:
    """Validate portable root and return (root, hud_dir, hud_exe, dotnet_dir, config_path)."""
    raw_str = str(portable_root_raw).strip()
    if not raw_str:
        raise ValueError("portable_root_not_found")
    # Convert relative paths (e.g. "." or "..\\WitcherGuide") to absolute paths without
    # collapsing Vortex symlinks (abspath preserves symlink location; realpath is used
    # below strictly for containment validation).
    clean_root = Path(os.path.abspath(str(strip_verbatim_prefix(raw_str))))
    if not clean_root.is_dir():
        raise ValueError("portable_root_not_found")

    clean_app = clean_root / "app"
    clean_hud_dir = clean_app / "hud-bin"
    clean_hud_exe = clean_hud_dir / HUD_PROCESS_NAME
    if not clean_hud_exe.is_file():
        raise ValueError("hud_exe_not_found")

    try:
        canon_root = strip_verbatim_prefix(os.path.realpath(str(clean_root), strict=True))
        canon_hud = strip_verbatim_prefix(os.path.realpath(str(clean_hud_exe), strict=True))
    except OSError as exc:
        raise ValueError(f"canonicalize_failed:{exc}") from exc

    dll_cand = clean_app / "ground-guide" / DLL_FILE_NAME
    canon_dll: Path | None = None
    if dll_cand.exists():
        try:
            canon_dll = strip_verbatim_prefix(os.path.realpath(str(dll_cand), strict=True))
        except OSError:
            canon_dll = None

    if not is_hud_within_portable_root(canon_root, canon_hud, canon_dll):
        raise ValueError("hud_outside_portable_root")

    return (
        clean_root,
        clean_hud_dir,
        clean_hud_exe,
        clean_app / "dotnet",
        clean_root / "user-config.json",
    )


def should_strip_steam_env_key(key: str) -> bool:
    upper = key.upper()
    if upper in STEAM_EXACT_ENV_KEYS:
        return True
    return any(upper.startswith(prefix) for prefix in STEAM_ENV_PREFIXES)


def build_clean_env(
    base_env: dict[str, str] | os._Environ[str],
    *,
    dotnet_dir: Path,
    config_path: Path,
    game_dir: Path | None = None,
) -> dict[str, str]:
    overrides: dict[str, str] = {
        "WITCHERGUIDE_CONFIG": str(strip_verbatim_prefix(config_path)),
        "WITCHERGUIDE_AUTO_BAKE_NAV": "1",
    }
    clean_dotnet = strip_verbatim_prefix(dotnet_dir)
    if (clean_dotnet / "dotnet.exe").is_file():
        # Only override DOTNET_ROOT when a private portable runtime is actually bundled;
        # otherwise let GuideTestHud.exe resolve the player's system .NET 10 Desktop Runtime.
        overrides["DOTNET_ROOT_X64"] = str(clean_dotnet)
        overrides["DOTNET_ROOT"] = str(clean_dotnet)
        overrides["DOTNET_MULTILEVEL_LOOKUP"] = "0"
    if game_dir is not None:
        raw_gd = str(game_dir).strip()
        if raw_gd:
            overrides["ELDEN_RING_GAME_DIR"] = os.path.abspath(str(strip_verbatim_prefix(raw_gd)))

    override_upper = {k.upper() for k in overrides}
    cleaned: dict[str, str] = {}
    seen_upper: set[str] = set()
    for k, v in base_env.items():
        if not k:
            continue
        upper = k.upper()
        if should_strip_steam_env_key(k):
            continue
        if upper in override_upper or upper in seen_upper:
            continue
        seen_upper.add(upper)
        cleaned[k] = v

    cleaned.update(overrides)
    return cleaned


def is_pipe_present(pipe_name: str) -> bool:
    if os.name != "nt" or not pipe_name:
        return False
    k32 = _get_kernel32()
    ctypes.set_last_error(0)
    if k32.WaitNamedPipeW(pipe_name, NMPWAIT_NOWAIT):
        return True
    err = ctypes.get_last_error()
    return err in (ERROR_SEM_TIMEOUT, ERROR_PIPE_BUSY, ERROR_ACCESS_DENIED)


def is_process_running(target_exe: str) -> bool:
    if os.name != "nt" or not target_exe:
        return False
    k32 = _get_kernel32()
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return False
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        target_fold = target_exe.casefold()
        if k32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                if entry.szExeFile.casefold() == target_fold:
                    return True
                if not k32.Process32NextW(snap, ctypes.byref(entry)):
                    break
        return False
    finally:
        k32.CloseHandle(snap)


def is_hud_running(pipe_name: str = DEFAULT_PIPE_NAME) -> bool:
    return is_pipe_present(pipe_name) or is_process_running(HUD_PROCESS_NAME)


def spawn_hud_exe(hud_exe: Path, hud_dir: Path, env: dict[str, str]) -> int:
    base_flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    primary_flags = base_flags | CREATE_BREAKAWAY_FROM_JOB
    argv = [str(strip_verbatim_prefix(hud_exe))]
    cwd = str(strip_verbatim_prefix(hud_dir))
    try:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            creationflags=primary_flags,
            close_fds=True,
        )
        return int(proc.pid)
    except OSError as exc:
        if isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == ERROR_ACCESS_DENIED:
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                creationflags=base_flags,
                close_fds=True,
            )
            return int(proc.pid)
        raise


def sanitize_log_text(text: str) -> str:
    working = text
    profile = os.environ.get("USERPROFILE", "").rstrip("\\/")
    if len(profile) >= 4:
        for variant in (profile, profile.replace("\\", "/"), profile.replace("\\", "\\\\")):
            working = re.sub(re.escape(variant), "<USER_DIR>", working, flags=re.IGNORECASE)
    working = _USER_DIR_RE.sub("<USER_DIR>", working)
    working = _STEAM64_RE.sub("<REDACTED_STEAM_ID>", working)
    return working


def _log_helper_error(portable_root_raw: str | Path, reason: str) -> None:
    """Best-effort sanitized error logging into existing app\\ground-guide\\native-events.log."""
    try:
        raw_str = str(portable_root_raw).strip()
        if not raw_str:
            return
        clean_root = Path(os.path.abspath(str(strip_verbatim_prefix(raw_str))))
        log_dir = clean_root / "app" / "ground-guide"
        if not log_dir.is_dir():
            return
        ts_ms = int(time.time() * 1000)
        safe_reason = sanitize_log_text(reason).replace("\r", " ").replace("\n", " ")
        with (log_dir / "native-events.log").open("a", encoding="utf-8") as fh:
            fh.write(f"{ts_ms} detached_hud_helper_err reason={safe_reason}\n")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Launch WitcherGuide HUD detached from Steam process tracking."
    )
    parser.add_argument("--portable-root", required=True, help="Portable WitcherGuide root directory.")
    parser.add_argument("--game-dir", default=None, help="Optional ELDEN RING Game directory.")
    parser.add_argument(
        "--pipe-name",
        default=DEFAULT_PIPE_NAME,
        help="Optional named pipe path used for duplicate-instance detection.",
    )
    args = parser.parse_args(argv)

    try:
        _root, hud_dir, hud_exe, dotnet_dir, config_path = resolve_and_validate_layout(args.portable_root)
    except ValueError as exc:
        _log_helper_error(args.portable_root, str(exc))
        return 2

    if is_hud_running(args.pipe_name):
        return 0

    game_dir = Path(args.game_dir) if args.game_dir else None
    env = build_clean_env(
        os.environ,
        dotnet_dir=dotnet_dir,
        config_path=config_path,
        game_dir=game_dir,
    )
    try:
        spawn_hud_exe(hud_exe, hud_dir, env)
    except OSError as exc:
        _log_helper_error(args.portable_root, f"spawn_failed:{exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
