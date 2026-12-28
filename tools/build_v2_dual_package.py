"""Build WitcherGuide 2.0 zero-bundled-runtime split archives for Nexus Mods.

Produces:
  1. WitcherGuide-2.0-Core.zip (tiny code + guide JSONs; 0 bundled .NET/Python/me3, 0 nested zips)
  2. WitcherGuide-2.0-Optional-SaveHotkeys.zip (optional save backup utility)
  3. Pure-data tree verification report (app/data/navmesh + app/ernav: asserts 0 EXE/DLL/PYD/archives)
     Optional --build-data packs WitcherGuide-2.0-Data.7z via 7z.exe.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

FORBIDDEN_EXTS_IN_DATA = {".exe", ".dll", ".pyd", ".zip", ".7z", ".rar", ".bat", ".cmd", ".ps1"}
NESTED_ARCHIVE_EXTS = {".zip", ".7z", ".rar", ".tar", ".gz", ".xz"}
FORBIDDEN_TOP_PREFIXES = ("app/dotnet/", "app/python313/", "mods/me3")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def is_backup_or_junk(path: Path) -> bool:
    name = path.name.lower()
    if any(tok in name for tok in (".bak", ".prev", ".running.", ".dev-wrong", ".tmp", ".reset-")):
        return True
    if name in ("thumbs.db", "desktop.ini"):
        return True
    if "__pycache__" in path.parts or name.endswith((".pyc", ".pyo")):
        return True
    return False


def verify_pure_data_trees(app_root: Path) -> dict:
    report = {"trees": {}, "forbiddenFiles": []}
    targets = [
        ("app/data/navmesh", ("compiled-graphs",)),
        ("app/ernav/data", ()),
    ]
    for rel, skip_dirs in targets:
        base = app_root / rel
        if not base.exists():
            report["trees"][rel] = {"exists": False, "files": 0, "bytes": 0}
            continue
        files = 0
        total_bytes = 0
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            rparts = p.relative_to(base).parts
            if rparts and rparts[0].lower() in skip_dirs:
                continue
            files += 1
            total_bytes += p.stat().st_size
            if p.suffix.lower() in FORBIDDEN_EXTS_IN_DATA or p.suffix.lower() in {".py", ".pyc", ".pyo"}:
                report["forbiddenFiles"].append(str(p.relative_to(app_root)).replace("\\", "/"))
        report["trees"][rel] = {"exists": True, "files": files, "bytes": total_bytes}
    if report["forbiddenFiles"]:
        raise RuntimeError(f"Pure data trees contain forbidden files: {report['forbiddenFiles'][:10]}")
    return report


def add_file(zf: zipfile.ZipFile, src: Path, arcname: str, stats: list[str]) -> None:
    arc = arcname.replace("\\", "/")
    low = arc.lower()
    for pfx in FORBIDDEN_TOP_PREFIXES:
        if low.startswith(pfx):
            raise RuntimeError(f"Forbidden bundled runtime leaked into archive: {arc}")
    if Path(arc).suffix.lower() in NESTED_ARCHIVE_EXTS:
        raise RuntimeError(f"Nested archive forbidden in Nexus Core zip: {arc}")
    zf.write(src, arc)
    stats.append(arc)


def build_core_zip(app_root: Path, out_zip: Path, req_txt: Path, version_meta: dict) -> dict:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    if out_zip.exists():
        out_zip.unlink()

    files_added: list[str] = []
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("gracetrail-version.json", json.dumps(version_meta, ensure_ascii=False, indent=2) + "\n")
        files_added.append("gracetrail-version.json")

        # Root scripts & configs (no installer/settings/uninstall EXE shells!)
        for root_file in (
            "Start-GraceTrail.cmd",
            "Configure-GraceTrail.cmd",
            "Clear-Cache.cmd",
            "Export-Feedback.cmd",
            "Install-Dependencies.cmd",
            "Uninstall-GraceTrail.cmd",
            "Install-Dependencies.ps1",
            "Launch-WitcherGuide.ps1",
            "GuideRuntime.ps1",
            "Configure-WitcherGuide.ps1",
            "Clear-Cache.ps1",
            "witcherguide-mod.me3",
            "manifest/features-and-mods.json",
            "README.md",
            "README.zh-CN.md",
            "LICENSE",
        ):
            src = app_root / root_file
            if src.is_file():
                add_file(zf, src, root_file, files_added)

        # Native plugin + self-contained ngp-randomizer data
        gg_dll = app_root / "app/ground-guide/elden_ground_guide.dll"
        if not gg_dll.is_file():
            raise FileNotFoundError(f"Missing {gg_dll}")
        add_file(zf, gg_dll, "app/ground-guide/elden_ground_guide.dll", files_added)
        for rf in ("collectibles-classified.json", "conversion-rules.json"):
            src = app_root / "app/ground-guide/ngp-randomizer" / rf
            if not src.is_file():
                raise FileNotFoundError(f"Missing {src}")
            add_file(zf, src, f"app/ground-guide/ngp-randomizer/{rf}", files_added)

        # Minimal HUD binaries (runtimeconfig + deps + exe + dll)
        # Telemetry is now published directly in-process by elden_ground_guide.dll
        # over \\.\pipe\EldenGuideTelemetry-v1 (zero MemoryProbe.exe / zero ReadProcessMemory).
        for hf in (
            "GuideTestHud.exe",
            "GuideTestHud.dll",
            "GuideTestHud.deps.json",
            "GuideTestHud.runtimeconfig.json",
            "launch_detached_hud.py",
        ):
            src = app_root / "app/hud-bin" / hf
            if src.is_file():
                add_file(zf, src, f"app/hud-bin/{hf}", files_added)

        # Pure-text Python navigation scripts + ERNav helper scripts + requirements.txt
        nav_dir = app_root / "app/navigation"
        for p in sorted(nav_dir.rglob("*.py")):
            if is_backup_or_junk(p):
                continue
            rel = p.relative_to(nav_dir)
            add_file(zf, p, f"app/navigation/{rel}", files_added)
        ernav_tools_dir = app_root / "app/ernav/tools"
        if ernav_tools_dir.is_dir():
            for p in sorted(ernav_tools_dir.rglob("*.py")):
                if is_backup_or_junk(p):
                    continue
                rel = p.relative_to(ernav_tools_dir)
                add_file(zf, p, f"app/ernav/tools/{rel}", files_added)
        add_file(zf, req_txt, "app/navigation/requirements.txt", files_added)

        # Small guide JSONs & KB (strictly excluding 20 GB navmesh/ and backups)
        data_dir = app_root / "app/data"
        for p in sorted(data_dir.rglob("*")):
            if not p.is_file() or is_backup_or_junk(p):
                continue
            rel = p.relative_to(data_dir)
            if rel.parts and rel.parts[0].lower() == "navmesh":
                continue
            add_file(zf, p, f"app/data/{rel}", files_added)

        kb_dir = app_root / "elden-ring-kb/areas"
        if kb_dir.is_dir():
            for p in sorted(kb_dir.glob("*.json")):
                if not is_backup_or_junk(p):
                    add_file(zf, p, f"elden-ring-kb/areas/{p.name}", files_added)

    dlls = [f for f in files_added if f.lower().endswith(".dll")]
    exes = [f for f in files_added if f.lower().endswith(".exe")]
    return {
        "archive": str(out_zip),
        "bytes": out_zip.stat().st_size,
        "sha256": sha256_file(out_zip),
        "fileCount": len(files_added),
        "dllCount": len(dlls),
        "dlls": dlls,
        "exeCount": len(exes),
        "exes": exes,
        "nestedArchives": 0,
        "bundledRuntimes": 0,
    }


def build_save_hotkeys_zip(app_root: Path, out_zip: Path) -> dict:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    if out_zip.exists():
        out_zip.unlink()
    files_added: list[str] = []
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for sf in (
            "EldenSaveHotkeys.exe",
            "EldenSaveHotkeys.dll",
            "EldenSaveHotkeys.deps.json",
            "EldenSaveHotkeys.runtimeconfig.json",
        ):
            src = app_root / "app/save-hotkeys" / sf
            if src.is_file():
                add_file(zf, src, f"app/save-hotkeys/{sf}", files_added)
    return {
        "archive": str(out_zip),
        "bytes": out_zip.stat().st_size,
        "sha256": sha256_file(out_zip),
        "fileCount": len(files_added),
        "dllCount": sum(1 for f in files_added if f.lower().endswith(".dll")),
        "exeCount": sum(1 for f in files_added if f.lower().endswith(".exe")),
    }


def build_data_archive(app_root: Path, out_7z: Path) -> dict:
    seven_zip = shutil.which("7z") or r"C:\Program Files\7-Zip\7z.exe"
    if not Path(seven_zip).is_file():
        raise FileNotFoundError(f"7z.exe not found: {seven_zip}")
    out_7z.parent.mkdir(parents=True, exist_ok=True)
    if out_7z.exists():
        out_7z.unlink()
    cmd = [
        seven_zip, "a", "-t7z", "-mx=1", "-mmt=on",
        "-xr!compiled-graphs", "-xr!__pycache__", "-xr!*.pyc", "-xr!*.pyo",
        str(out_7z),
        "app/data/navmesh",
        "app/ernav/data",
    ]
    subprocess.run(cmd, cwd=app_root, check=True)
    return {
        "archive": str(out_7z),
        "bytes": out_7z.stat().st_size,
        "sha256": sha256_file(out_7z),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-root", required=True, type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--requirements", type=Path, default=Path(__file__).with_name("requirements-v2.txt"))
    ap.add_argument("--version", default="2.0.0-alpha")
    ap.add_argument("--archive-tag", default="2.0")
    ap.add_argument("--data-schema-version", type=int, default=1)
    ap.add_argument("--min-data-schema-version", type=int, default=1)
    ap.add_argument("--build-data", action="store_true")
    args = ap.parse_args()

    app_root = args.app_root.resolve()
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    version_meta = {
        "product": "GraceTrail",
        "version": args.version,
        "dataSchemaVersion": args.data_schema_version,
        "minDataSchemaVersion": args.min_data_schema_version,
    }
    data_audit = verify_pure_data_trees(app_root)
    core = build_core_zip(app_root, out_dir / f"GraceTrail-{args.archive_tag}-Core.zip", args.requirements.resolve(), version_meta)
    hotkeys = build_save_hotkeys_zip(app_root, out_dir / f"GraceTrail-{args.archive_tag}-Optional-SaveHotkeys.zip")
    data_pkg = build_data_archive(app_root, out_dir / f"GraceTrail-{args.archive_tag}-Data.7z") if args.build_data else None

    summary = {
        "schema": "gracetrail-v2-dual-package/1",
        "versionMeta": version_meta,
        "core": core,
        "optionalSaveHotkeys": hotkeys,
        "pureDataAudit": data_audit,
        "dataPackage": data_pkg,
    }
    report_path = out_dir / f"GraceTrail-{args.archive_tag}-Package-Report.json"
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
