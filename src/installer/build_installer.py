"""Build the .NET 10 WPF installer and standalone utility executables (run on worker)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
RELEASE_ROOT = HERE.parents[1]
BIN_DIR = HERE / "bin"
PUBLISH_INSTALLER_DIR = RELEASE_ROOT / "publish" / "installer"
MANIFEST_PATH = RELEASE_ROOT / "manifest" / "features-and-mods.json"

PROJECTS = [
    ("WitcherGuide/WitcherGuide.csproj", "WitcherGuide.exe", BIN_DIR, False),
    ("WitcherGuideSettings/WitcherGuide-Settings.csproj", "WitcherGuide-Settings.exe", BIN_DIR, False),
    ("UninstallWitcherGuide/Uninstall-WitcherGuide.csproj", "Uninstall-WitcherGuide.exe", BIN_DIR, False),
    ("WitcherGuideSetup/WitcherGuide-Setup.csproj", "WitcherGuide-Setup.exe", PUBLISH_INSTALLER_DIR, True),
]


UTILITY_NAMES = ("WitcherGuide.exe", "WitcherGuide-Settings.exe", "Uninstall-WitcherGuide.exe")
RECEIPT = PUBLISH_INSTALLER_DIR / "installer-build.json"


def digest(path):
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def source_hashes():
    sources = [Path(__file__).resolve(), HERE/"InstallerCore.cs", HERE/"WpfUiHelpers.cs", MANIFEST_PATH]
    for project, *_ in PROJECTS:
        csproj = HERE/project
        sources.extend([csproj, *sorted(csproj.parent.glob("*.cs"))])
    return {p.relative_to(RELEASE_ROOT).as_posix(): digest(p) for p in sources}


def verify_installer_build():
    receipt = json.loads(RECEIPT.read_text(encoding="utf8"))
    if receipt["sources"] != source_hashes():
        raise ValueError("Installer build predates the current sources/feature manifest")
    for _, name, directory, _ in PROJECTS:
        if digest(directory/name) != receipt["executables"][name]:
            raise ValueError(f"Installer executable differs from build receipt: {name}")
    return receipt


def verify_installer_sources():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    cats = [c["id"] for c in manifest.get("categories", [])]
    if cats != ["guide_core"]:
        raise ValueError(f"Installer build blocked: expected only ['guide_core'] category, got {cats}")
    non_core = [i["id"] for i in manifest.get("items", []) if i.get("category") != "guide_core"]
    if non_core:
        raise ValueError(f"Installer build blocked: non-core mod items present in manifest: {non_core}")
    if not manifest.get("launchNotice") or not manifest.get("launchNoticeEn"):
        raise ValueError("Installer build blocked: manifest missing bilingual launchNotice")
    notice = manifest.get("authorLocalModsNotice") or {}
    if not notice.get("disclaimer") or not notice.get("disclaimerEn") or not notice.get("mods"):
        raise ValueError("Installer build blocked: manifest missing authorLocalModsNotice details")
    for rel_proj, _, _, _ in PROJECTS:
        proj_path = HERE / rel_proj
        if not proj_path.is_file():
            raise FileNotFoundError(f"Missing installer project: {proj_path}")
    print(f"INSTALLER_PREFLIGHT_OK manifest_items={len(manifest['items'])} author_local_mod_refs={len(notice['mods'])}", flush=True)


def publish_one(csproj: Path, exe_name: str, out_dir: Path, work_dir: Path, self_contained: bool) -> Path:
    stage_out = work_dir / exe_name.replace(".exe", "")
    stage_out.mkdir(parents=True, exist_ok=True)
    env = dict(
        os.environ,
        DOTNET_CLI_HOME=str(work_dir / "cli"),
        DOTNET_NOLOGO="1",
        DOTNET_CLI_TELEMETRY_OPTOUT="1",
        DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1",
    )
    cmd = [
        "dotnet", "publish", str(csproj),
        "-c", "Release",
        "-r", "win-x64",
        "--self-contained", "true" if self_contained else "false",
        "-p:PublishSingleFile=true",
        "-p:DebugType=None",
        "-p:DebugSymbols=false",
        "--disable-build-servers",
        "-o", str(stage_out),
    ]
    if self_contained:
        cmd.extend([
            "-p:EnableCompressionInSingleFile=true",
            "-p:IncludeNativeLibrariesForSelfExtract=true",
        ])
    else:
        cmd.extend([
            "-p:AppHostRelativeDotNet=app/dotnet",
        ])
    subprocess.run(cmd, cwd=HERE, env=env, check=True)
    built = stage_out / exe_name
    if not built.is_file():
        raise FileNotFoundError(f"Expected published executable missing: {built}")
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / exe_name
    shutil.copy2(built, dest)
    return dest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work-dir", default=None)
    ap.add_argument("--check-only", action="store_true", help="Run manifest/source preflight checks without compiling EXEs.")
    ap.add_argument("--check-built", action="store_true", help="Verify current executables against the installer build receipt.")
    args = ap.parse_args()

    verify_installer_sources()
    if args.check_built:
        verify_installer_build()
        print("INSTALLER_BUILD_RECEIPT_OK")
        return
    if args.check_only:
        return

    BIN_DIR.mkdir(parents=True, exist_ok=True)
    PUBLISH_INSTALLER_DIR.mkdir(parents=True, exist_ok=True)

    before = source_hashes()
    with tempfile.TemporaryDirectory(prefix=".installer-build-", dir=args.work_dir) as tmp:
        work = Path(tmp)
        for rel_proj, exe_name, out_dir, self_contained in PROJECTS:
            dest = publish_one(HERE / rel_proj, exe_name, out_dir, work, self_contained)
            size_mb = dest.stat().st_size / (1024 * 1024)
            print(f"BUILT {dest} ({size_mb:.2f} MiB)", flush=True)

    # Keep companion tools-bin beside WitcherGuide-Setup.exe so Setup can install them standalone
    tools_bin = PUBLISH_INSTALLER_DIR / "tools-bin"
    tools_bin.mkdir(parents=True, exist_ok=True)
    for name in ("WitcherGuide.exe", "WitcherGuide-Settings.exe", "Uninstall-WitcherGuide.exe"):
        shutil.copy2(BIN_DIR / name, tools_bin / name)

    if before != source_hashes():
        raise ValueError("Installer sources changed during compilation")
    receipt = {"sources": before, "executables": {name: digest(d/name) for _, name, d, _ in PROJECTS}}
    tmp=RECEIPT.with_suffix(".tmp")
    tmp.write_text(json.dumps(receipt,indent=2),encoding="utf8")
    tmp.replace(RECEIPT)
    verify_installer_build()
    print("INSTALLER_SUITE_BUILD_OK", flush=True)


if __name__ == "__main__":
    main()
