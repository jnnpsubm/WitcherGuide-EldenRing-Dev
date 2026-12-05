"""Prepare clean copyright-safe local staging packages for GitHub & Nexus Mods.

Strictly local staging ONLY — NEVER runs git push, GitHub API uploads, or Nexus uploads.
Run heavy compression/checksums on LAN compute worker (`worker`).
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid
import sys
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parent))

TOOLS_DIR = Path(__file__).resolve().parent
RELEASE_ROOT = TOOLS_DIR.parents[0]

BRAND_RE = re.compile(r"guide-ref|route-ref|guide-ref|route-ref", re.I)
VERSION_RE = re.compile(r"^v?\d+(?:\.\d+)+(?:-[0-9A-Za-z]+(?:\.[0-9A-Za-z]+)*)?$", re.ASCII)
ILLEGAL_FILENAME_CHARS = frozenset('<>:"|?*')
ALREADY_COMPRESSED = {".gz", ".npz", ".zip", ".png", ".jpg", ".7z", ".xz", ".webp", ".zst", ".eblk", ".ecmp", ".elkz", ".nvmb"}
MAX_GITHUB_ASSET_BYTES = int(1.88 * 1024 * 1024 * 1024)  # strictly < 1.90 GiB


def validate_release_version(version: str | None) -> str:
    """Validate a normalized release version tag suitable for archive filenames."""
    if not isinstance(version, str) or not version:
        raise ValueError("Release version is required and must be non-empty (e.g. v0.2.0-alpha)")
    if version != version.strip():
        raise ValueError(f"Release version must be normalized without leading/trailing whitespace: {version!r}")
    if any(ch in version for ch in ("/", "\\", ":", "*", "?", '"', "<", ">", "|")) or ".." in version:
        raise ValueError(f"Illegal path/filename characters in release version: {version!r}")
    if not VERSION_RE.fullmatch(version):
        raise ValueError(f"Invalid or unnormalized release version (expected e.g. v0.2.0-alpha): {version!r}")
    return version


def default_portable_7z_path(publish_dir: Path, version: str | None) -> Path:
    """Return canonical versioned portable 7z path: <publish_dir>/WitcherGuide-<version>.7z."""
    ver = validate_release_version(version)
    out = publish_dir / f"WitcherGuide-{ver}.7z"
    if out.name.casefold() == "witcherguide.7z":
        raise ValueError("Default portable 7z path must include version and must never overwrite unversioned WitcherGuide.7z")
    return out


def resolve_portable_7z_path(publish_dir: Path, version: str | None, out_7z: str | Path | None) -> Path:
    """Resolve output path for --package-7z, defaulting to <publish_dir>/WitcherGuide-<version>.7z."""
    if out_7z is None:
        return default_portable_7z_path(publish_dir, version)
    if version is not None:
        validate_release_version(version)
    raw = str(out_7z)
    if not raw or raw != raw.strip():
        raise ValueError(f"Invalid or unnormalized --out-7z path: {raw!r}")
    p = Path(raw)
    name = p.name
    if (
        not name
        or name != name.strip()
        or any(ch in ILLEGAL_FILENAME_CHARS or ord(ch) < 32 for ch in name)
        or p.suffix.lower() != ".7z"
        or not p.stem
        or p.stem != p.stem.strip()
        or p.stem in (".", "..")
        or p.stem.endswith(".")
    ):
        raise ValueError(f"--out-7z must end with .7z and have a normalized legal filename: {raw!r}")
    return p.resolve()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_clean_dir(path: Path):
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def check_dist(dist_dir: Path):
    # Validate identity before clearing any existing staging directories.
    from extract_release import DEV_ER_ROOT, packager_sha
    from installer.build_installer import verify_installer_build
    meta=json.loads((dist_dir/"release-meta.json").read_text(encoding="utf8"))
    manifest=json.loads((dist_dir/"manifest/features-and-mods.json").read_text(encoding="utf8"))
    if [c["id"] for c in manifest["categories"]]!=["guide_core"] or any(i["category"]!="guide_core" for i in manifest["items"]):
        raise ValueError("Refresh dist: installer feature manifest contains non-core mods")
    upstream=DEV_ER_ROOT/"outputs/elden-guide-lab/data/guides/content-release.json"
    if meta.get("upstreamContentManifestSha")!=sha256_file(upstream) or meta.get("packagerSha")!=packager_sha():
        raise ValueError("Refresh dist: upstream release or portable build recipe changed")
    proof=meta.get("privacyScan") or {}
    inventory=json.dumps(meta["sha256"],ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf8")
    if (proof.get("violations")!=0 or proof.get("scannedFiles")!=len(meta["sha256"])+1
            or proof.get("inventorySha256")!=hashlib.sha256(inventory).hexdigest()
            or proof.get("checkerSha256")!=sha256_file(TOOLS_DIR/"portable_payload.py")):
        raise ValueError("Refresh dist: privacy evidence does not cover this payload")
    verify_installer_build()
    return meta,manifest


def build_pureguide_zip(dist_dir: Path, installer_bin_dir: Path, out_zip: Path, version: str):
    from portable_payload import raw_game_asset
    meta,manifest=check_dist(dist_dir)
    index=meta["sha256"]
    for name in ("WitcherGuide.exe","WitcherGuide-Settings.exe","Uninstall-WitcherGuide.exe"):
        if index.get(name)!=sha256_file(installer_bin_dir/name):
            raise ValueError(f"Refresh dist: stale companion executable {name}")
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip=out_zip.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(tmp_zip,"w",allowZip64=True) as archive:
            for rel,expected in sorted(index.items()):
                src=(dist_dir/rel).resolve()
                if not src.is_relative_to(dist_dir.resolve()) or not src.is_file():
                    raise ValueError(f"Missing or outside portable payload: {rel}")
                logical=rel.replace(chr(92),"/").casefold()
                if raw_game_asset(rel):
                    raise ValueError(f"Raw game resource in release receipt: {rel}")
                if logical.startswith("mods/") and not logical.startswith("mods/me3-0.13.0/"):
                    raise ValueError(f"Unapproved mod in release receipt: {rel}")
                if logical=="user-config.json" or logical.startswith("runtime/") and logical!="runtime/cache/.keep":
                    raise ValueError(f"Runtime/user data in release receipt: {rel}")
                # Digest the actual bytes written, rather than trusting an earlier preflight.
                info=zipfile.ZipInfo.from_file(src,arcname=rel)
                info.compress_type=zipfile.ZIP_STORED if src.suffix.lower() in ALREADY_COMPRESSED else zipfile.ZIP_DEFLATED
                h=hashlib.sha256()
                with src.open("rb") as stream, archive.open(info,"w",force_zip64=True) as member:
                    for chunk in iter(lambda:stream.read(1<<20),b""):
                        h.update(chunk)
                        member.write(chunk)
                if h.hexdigest()!=expected:
                    raise ValueError(f"Payload changed after extraction: {rel}")
            archive.write(dist_dir/"release-meta.json","release-meta.json",compress_type=zipfile.ZIP_DEFLATED)
            enabled={i["id"]:bool(i.get("required") or i.get("defaultEnabled")) for i in manifest["items"]}
            archive.writestr("user-config.json",json.dumps({"schemaVersion":2,"language":"auto","enabled":enabled},indent=2))
        os.replace(tmp_zip,out_zip)
    finally:
        tmp_zip.unlink(missing_ok=True)
    return len(index)+2


def build_installer_zip(publish_installer_dir: Path, out_zip: Path):
    setup_exe = publish_installer_dir / "WitcherGuide-Setup.exe"
    if not setup_exe.is_file():
        raise FileNotFoundError(f"WitcherGuide-Setup.exe missing: {setup_exe}")
    tmp_zip = out_zip.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp_zip, "w", allowZip64=True) as zf:
        zf.write(setup_exe, "WitcherGuide-Setup.exe", compress_type=zipfile.ZIP_DEFLATED, compresslevel=3)
        zf.writestr("PAYLOAD.txt",
                    "Place the matching WitcherGuide-EldenRing-PureGuide ZIP next to Setup before launching it.\n"
                    "启动安装向导前，请把同版 WitcherGuide-EldenRing-PureGuide ZIP 放在安装器旁。\n")
        for doc in ("README.md", "README.zh-CN.md", "LICENSE"):
            src = RELEASE_ROOT / doc
            if src.is_file():
                zf.write(src, doc, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    os.replace(tmp_zip, out_zip)


def stage_github_repo(repo_dir: Path):
    ensure_clean_dir(repo_dir)
    for rel in ("README.md", "README.zh-CN.md", "LICENSE", "GuideRuntime.ps1",
                "Configure-WitcherGuide.ps1", "Launch-WitcherGuide.ps1", "Clear-Cache.ps1"):
        src = RELEASE_ROOT / rel
        if src.is_file():
            shutil.copy2(src, repo_dir / rel)
    from installer.build_installer import source_hashes
    # The source staging tree contains only project-maintained scripts and installer sources.
    recipes = ("build_en_i18n.py", "extract_release.py", "local_nav_builder.py", "package_for_publish.py",
               "portable_hud.py", "portable_payload.py", "PortableFeatures.cs", "PortableFeedback.cs", "PortableHudPosition.cs", "PortableI18n.cs", "PortableSaveSelection.cs")
    for rel in sorted({*source_hashes(), *("tools/"+name for name in recipes)}):
        src=RELEASE_ROOT/rel
        dst=repo_dir/rel
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(src,dst)

    (repo_dir / ".gitignore").write_text(
        "dist/\npublish/\nruntime/\nwork/\n*.exe\n*.dll\n__pycache__/\nbin/\nobj/\nuser-config.json\n",
        encoding="utf-8",
    )

    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "WitcherGuide Release"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "release@witcherguide.local"], cwd=repo_dir, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "commit", "-m", "chore: stage bilingual WitcherGuide PureGuide sources & installer"],
        cwd=repo_dir, check=True, capture_output=True,
    )


def write_publish_github_ps1(publish_dir: Path, version: str):
    script = f"""param(
    [string]$Repo = "",
    [string]$Tag = "{version}",
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoDir = Join-Path $Here 'github-repo'
$AssetsDir = Join-Path $Here 'github-assets'

if (-not $Repo) {{
    throw "Specify -Repo 'owner/WitcherGuide-EldenRing' when ready to publish manually."
}}
$Files = Get-ChildItem -LiteralPath $AssetsDir -File | Sort-Object Name | ForEach-Object {{ $_.FullName }}
if ($DryRun) {{
    Write-Host "DRY_RUN repo=$Repo tag=$Tag repoDir=$RepoDir assets=$($Files.Count)"
    $Files | ForEach-Object {{ Write-Host "  asset: $_" }}
    exit 0
}}
git -C $RepoDir remote add origin ("https://github.com/$Repo.git") 2>$null
git -C $RepoDir push -u origin main
gh release create $Tag $Files --repo $Repo --title "WitcherGuide for ELDEN RING $Tag (PureGuide)" --notes-file (Join-Path $AssetsDir 'RELEASE-NOTES.md')
"""
    (publish_dir / "Publish-GitHub.ps1").write_text(script, encoding="utf-8")


def split_file_for_github(src_zip: Path, assets_dir: Path) -> list[Path]:
    size = src_zip.stat().st_size
    if size <= MAX_GITHUB_ASSET_BYTES:
        dst = assets_dir / src_zip.name
        shutil.copy2(src_zip, dst)
        return [dst]

    parts = []
    idx = 1
    with src_zip.open("rb") as f:
        while True:
            chunk_path = assets_dir / f"{src_zip.name}.{idx:03d}"
            remaining = MAX_GITHUB_ASSET_BYTES
            wrote = 0
            with chunk_path.open("wb") as out:
                while remaining > 0:
                    buf = f.read(min(1 << 22, remaining))
                    if not buf:
                        break
                    out.write(buf)
                    wrote += len(buf)
                    remaining -= len(buf)
            if wrote == 0:
                chunk_path.unlink(missing_ok=True)
                break
            parts.append(chunk_path)
            idx += 1

    # Add simple cross-tool reassembly helper
    bat_lines = [
        "@echo off",
        f"copy /b {src_zip.name}.* {src_zip.name}",
        f"echo Reassembled {src_zip.name}. Verify SHA256 against SHA256SUMS.txt before extracting.",
    ]
    reassemble_bat = assets_dir / "Reassemble-PureGuide-Zip.bat"
    reassemble_bat.write_text("\r\n".join(bat_lines) + "\r\n", encoding="utf-8")
    parts.append(reassemble_bat)
    return parts


def write_docs_and_checksums(publish_dir: Path, assets_dir: Path, nexus_dir: Path, version: str, pure_zip_name: str, inst_zip_name: str, ready: int):
    manifest = json.loads((RELEASE_ROOT / "manifest" / "features-and-mods.json").read_text(encoding="utf-8"))
    local_mods = (manifest.get("authorLocalModsNotice") or {}).get("mods", [])
    mods_md_en = "\n".join(f"  - `{m.get('nameEn', m['name'])}`: {m.get('noteEn', m.get('note', ''))}" for m in local_mods)
    mods_md_zh = "\n".join(f"  - `{m['name']}`：{m.get('note', '')}" for m in local_mods)
    mods_bb_en = "\n".join(f"[*][b]{m.get('nameEn', m['name'])}[/b]: {m.get('noteEn', m.get('note', ''))}" for m in local_mods)
    mods_bb_zh = "\n".join(f"[*][b]{m['name']}[/b]：{m.get('note', '')}" for m in local_mods)

    release_notes = f"""# WitcherGuide for ELDEN RING {version} (PureGuide Edition)

## English

- **Bilingual Adaptive UI (`zh` / `en`)**: Automatically switches between Simplified Chinese and English according to Windows OS UI language (override via `WITCHERGUIDE_LANG=zh|en` or `user-config.json`).
- **Core Guide Only — Zero Other Mods Bundled**: Contains ONLY first-party core guide features (`guide_hud`, `ground_guide_dx12`, `guide_auto_advance`, `guide_map_markers`, `offline_nav_planner`, `ernav_experimental`, `save_hotkeys`, plus open-source `me3-0.13.0`). All other mods have been completely removed from the installer and portable package.
- **Launch Requirement & No Anti-Cheat (EAC)**: **You MUST launch the game using the shortcut created by WitcherGuide (`WitcherGuide` / `WitcherGuide.exe`).** Launching through our shortcut **does NOT enable Easy Anti-Cheat (EAC)** (`start_online = false`). Strictly offline single-player only — never play online.
- **Note on Other Mods Used Locally by the Author (Not Included)**:
  - During local development/testing, the author used the mods listed below (some may have been locally modified by the author; any behavior or issues from those mods are issues with the mods themselves rather than compatibility issues with WitcherGuide).
  - If you install other mods yourself and encounter conflicts, you may contact the author, **but compatibility with other mods is not guaranteed**.
{mods_md_en}
- **Native Windows Installer & Tools**: Includes `WitcherGuide-Setup.exe`, `WitcherGuide.exe`, `WitcherGuide-Settings.exe`, and `Uninstall-WitcherGuide.exe`.

> If split `.zip.001` / `.zip.002` ... files are attached for GitHub's 2 GiB limit, download all parts and run `Reassemble-PureGuide-Zip.bat` (or open `.zip.001` with 7-Zip), then check `SHA256SUMS.txt`.

---

## 简体中文

- **中英双语自动适配（`zh` / `en`）**：依据系统界面语言自动切换简体中文与全英文官方译名界面（可通过 `WITCHERGUIDE_LANG=zh|en` 或 `user-config.json` 覆盖）。
- **纯净向导版 · 已去除所有其他 Mod**：仅包含向导核心组件与必需的开源 `me3-0.13.0` 离线加载器，安装程序与便携包中**不包含任何其他 Mod**。
- **启动方式与反作弊说明（必读）**：**使用本向导时必须通过本向导创建的快捷方式（女巫的指引 / `WitcherGuide.exe`）启动游戏；我们的启动方式不开启反作弊系统（EAC）**，仅限单机离线游玩，严禁用于官方联机。
- **作者本地测试曾使用过的其他 Mod 说明（安装包不包含）**：
  - 作者本地测试曾使用过以下其他 Mod（作者本地可能对这些 Mod 有过修改，相关表现属于 Mod 本身的问题，而不是与本向导的兼容问题）。
  - 如果您在自行搭配其他 Mod 时遇到冲突问题，可以联系作者反馈，但**不保证兼容其他 Mod**。
{mods_md_zh}
- **原生 Windows 安装向导与工具集**：附带 `WitcherGuide-Setup.exe`、`WitcherGuide.exe`、`WitcherGuide-Settings.exe`、`Uninstall-WitcherGuide.exe`。

> 若因 GitHub 单文件 2 GiB 上限拆分为 `.zip.001` / `.zip.002` 等分卷，请全部下载后运行 `Reassemble-PureGuide-Zip.bat` 合并（或用 7-Zip 打开 `.zip.001`），并按 `SHA256SUMS.txt` 校验。
"""
    (assets_dir / "RELEASE-NOTES.md").write_text(release_notes, encoding="utf-8")

    # GitHub SHA256SUMS.txt
    gh_sums = []
    for f in sorted(assets_dir.iterdir()):
        if f.is_file() and f.name != "SHA256SUMS.txt":
            gh_sums.append(f"{sha256_file(f)}  {f.name}")
    (assets_dir / "SHA256SUMS.txt").write_text("\n".join(gh_sums) + "\n", encoding="utf-8")

    # Nexus .sha256 & BBCodes
    for f in sorted(nexus_dir.glob("*.zip")):
        digest = sha256_file(f)
        (nexus_dir / f"{f.name}.sha256").write_text(f"{digest}  {f.name}\n", encoding="utf-8")

    bb_en = f"""[size=5][b]WitcherGuide for ELDEN RING ({version} - PureGuide Edition)[/b][/size]
[b]Author:[/b] Floundering Musician

[b]System-adaptive Bilingual (English / Simplified Chinese) Offline Progression HUD & 3D Ground Pathfinding Guide for Steam ELDEN RING 2.7.2.0.[/b]

[size=4][b]Key Features[/b][/size]
[list]
[*][b]Read-Only Progression HUD[/b]: Tracks {ready:,} ready steps across 3 full-collection & ending routes in real time with read-only detection.
[*][b]DX12 3D Ground Guidance[/b]: Renders cyan arrows, Grace trails, or Starry Trail particles in-world alongside nearby collectible markers.
[*][b]ERNav + Offline Pathfinding[/b]: Multi-region baked voxel & navmesh route planner covering overworld, caves, legacy dungeons, and Shadow of the Erdtree.
[*][b]Bilingual Auto-Detection[/b]: Displays official English ELDEN RING names/terminology on non-Chinese Windows, and Simplified Chinese on Chinese Windows.
[*][b]Core Guide Only (Zero Other Mods)[/b]: Ships ONLY first-party guide components + required open-source ModEngine 3 (`me3-0.13.0`). No other mods are bundled or installed.
[/list]

[size=4][b]Important Launch & Anti-Cheat Notice[/b][/size]
[b]YOU MUST LAUNCH THE GAME VIA THE SHORTCUT CREATED BY WITCHERGUIDE.[/b] Our shortcut launches ELDEN RING strictly offline [b]without Easy Anti-Cheat (EAC)[/b] (`start_online = false`). Do NOT attempt to play online.

[size=4][b]Note on Other Mods (Not Included)[/b][/size]
This installer and package do [b]NOT[/b] include any other mods. For reference only, the author locally used the mods below during testing (the author may have local modifications; any issues with those mods belong to the mods themselves rather than a compatibility issue with WitcherGuide). If you run into conflicts with other mods, you may contact the author, [b]but compatibility with other mods is not guaranteed[/b]:
[list]
{mods_bb_en}
[/list]

[size=4][b]Installation[/b][/size]
[list=1]
[*]Download [b]{pure_zip_name}[/b] (portable) or [b]{inst_zip_name}[/b] (Setup Wizard).
[*]Extract to a clean folder (e.g. [code]C:\\Games\\WitcherGuide[/code]) and run [b]WitcherGuide.exe[/b] (or place the reassembled portable ZIP beside [b]WitcherGuide-Setup.exe[/b], run Setup and use the desktop shortcut).
[*]Verify SHA256 against the included [code].sha256[/code] file.
[/list]
"""
    bb_zh = f"""[size=5][b]女巫的指引（WitcherGuide）—《艾尔登法环》纯净向导版 {version}[/b][/size]
[b]作者：[/b]鱼店音乐人（Floundering Musician）

[b]支持 Steam《艾尔登法环》2.7.2.0 的全流程进度 HUD + DX12 地面三维寻路向导，自动识别系统语言（简体中文 / 官方英文）。[/b]

[size=4][b]核心特性[/b][/size]
[list]
[*][b]只读进度跟踪 HUD[/b]：覆盖全收集与多结局分支共 {ready:,} 个可执行步骤，绝不修改存档或写入内存。
[*][b]DX12 地面三维寻路指引[/b]：游戏内实时渲染路径箭头、赐福引导流光与附近 80 米收集物标记。
[*][b]ERNav 二代体素寻路[/b]：内置交界地、洞窟与幽影之地完整烘焙导航数据，完全离线本地计算。
[*][b]中英双语自动切换[/b]：中文系统默认全中文界面，非中文系统自动切换官方英文译名与攻略提示。
[*][b]纯净向导版（不含其他 Mod）[/b]：仅含向导核心程序与必需的开源 ModEngine 3（me3-0.13.0），已彻底去除其他 Mod。
[/list]

[size=4][b]启动方式与反作弊说明（必读）[/b][/size]
[b]使用本向导必须通过本向导创建的快捷方式启动游戏。[/b]通过我们的快捷方式启动时[b]不开启反作弊系统（EAC）[/b]（`start_online = false`），仅限单机离线游玩，严禁用于任何联机场景。

[size=4][b]关于其他 Mod 的说明（安装包不包含）[/b][/size]
本安装程序与便携包[b]不包含任何其他 Mod[/b]。以下仅说明作者本地测试时曾使用过的其他 Mod（作者本地可能有修改，但相关表现属于 Mod 本身的问题，而不是与本向导的兼容问题）。如果您在与其他 Mod 共同使用时遇到冲突问题，可以联系作者反馈，但[b]不保证兼容其他 Mod[/b]：
[list]
{mods_bb_zh}
[/list]

[size=4][b]安装与使用[/b][/size]
[list=1]
[*]下载便携包 [b]{pure_zip_name}[/b] 或安装向导包 [b]{inst_zip_name}[/b]。
[*]解压至合适目录（如 [code]C:\\Games\\WitcherGuide[/code]）或运行 [b]WitcherGuide-Setup.exe[/b] 安装，之后务必通过桌面创建的 [b]女巫的指引[/b] 快捷方式（或 [b]WitcherGuide.exe[/b]）启动游戏。
[/list]
"""
    (nexus_dir / "nexus-description-en.bbcode").write_text(bb_en, encoding="utf-8")
    (nexus_dir / "nexus-description-zh.bbcode").write_text(bb_zh, encoding="utf-8")
    (nexus_dir / "UPLOAD-GUIDE.md").write_text(
        f"""# Nexus Mods Manual Staging Checklist ({version})

- Main file: `{pure_zip_name}` (with `{pure_zip_name}.sha256`)
- Optional installer file: `{inst_zip_name}` (with `{inst_zip_name}.sha256`)
- Descriptions: `nexus-description-en.bbcode` / `nexus-description-zh.bbcode`
- **Do NOT upload automatically** — inspect SHA256 and descriptions manually before submitting on Nexus Mods.
""",
        encoding="utf-8",
    )

    # Hygiene guard: zero brand strings in staging text
    for doc in [assets_dir / "RELEASE-NOTES.md", nexus_dir / "nexus-description-en.bbcode", nexus_dir / "nexus-description-zh.bbcode"]:
        text = doc.read_text(encoding="utf-8")
        hits = BRAND_RE.findall(text)
        if hits:
            raise ValueError(f"Brand leak in {doc.name}: {hits}")


def _find_7z_exe() -> str:
    for cand in (
        shutil.which("7z"),
        r"<worker-hub>\tools\7zip\7z.exe",
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ):
        if cand and Path(cand).is_file():
            return str(cand)
    raise FileNotFoundError("7z.exe not found; install 7-Zip or place 7z.exe + 7z.dll under <worker-hub>\\tools\\7zip\\")


def build_portable_7z(dist_dir: Path, out_7z: Path, *, level: int = 5, threads: int = 6) -> tuple[int, str]:
    """Pack verified portable dist/ into WitcherGuide-<version>.7z with top-level WitcherGuide/ (NEVER dist/)."""
    from portable_payload import raw_game_asset
    meta, manifest = check_dist(dist_dir)
    index = meta["sha256"]
    seven_z = _find_7z_exe()
    out_7z.parent.mkdir(parents=True, exist_ok=True)
    tmp_7z = out_7z.with_suffix(".7z.tmp")
    if tmp_7z.exists():
        tmp_7z.unlink()

    with tempfile.TemporaryDirectory(prefix=".wg7z-", dir=out_7z.parent) as work:
        stage = Path(work)
        top = stage / "WitcherGuide"
        top.mkdir(parents=True, exist_ok=True)
        n_written = 0
        has_launcher_exe = False
        for rel, expected in sorted(index.items()):
            src = (dist_dir / rel).resolve()
            if not src.is_relative_to(dist_dir.resolve()) or not src.is_file():
                raise ValueError(f"Missing or outside portable payload: {rel}")
            logical = rel.replace(chr(92), "/").casefold()
            if logical == "dist" or logical.startswith("dist/") or "/dist/" in f"/{logical}/":
                raise ValueError(f"Nested dist/ path forbidden in portable archive: {rel}")
            if raw_game_asset(rel):
                raise ValueError(f"Raw game resource in release receipt: {rel}")
            if logical.startswith("mods/") and not logical.startswith("mods/me3-0.13.0/"):
                raise ValueError(f"Unapproved mod in release receipt: {rel}")
            if logical == "user-config.json" or (logical.startswith("runtime/") and logical != "runtime/cache/.keep"):
                raise ValueError(f"Runtime/user data in release receipt: {rel}")
            if logical == "witcherguide.me3" or logical.endswith("/witcherguide.me3"):
                raise ValueError(f"Host-path witcherguide.me3 forbidden in portable archive: {rel}")
            if logical == "witcherguide-mod.me3":
                me3_text = src.read_text(encoding="utf-8", errors="strict")
                if re.search(r"[A-Za-z]:[\\/]", me3_text):
                    raise ValueError(f"Host absolute path leaked in portable witcherguide-mod.me3: {rel}")
                if "start_online = false" not in me3_text or 'path = "app/ground-guide/elden_ground_guide.dll"' not in me3_text:
                    raise ValueError(f"Invalid portable witcherguide-mod.me3 content: {rel}")
            if "/" not in logical and logical.endswith(".dll"):
                raise ValueError(f"Top-level DLL forbidden in portable archive root (breaks Mod Managers): {rel}")
            if "/__pycache__/" in f"/{logical}/" or logical.endswith((".pyc", ".pyo")):
                raise ValueError(f"Python bytecode forbidden in portable archive: {rel}")
            if sha256_file(src) != expected:
                raise ValueError(f"Payload changed after extraction: {rel}")
            if logical == "witcherguide.exe":
                has_launcher_exe = True
            dst = top / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
            n_written += 1
        if not has_launcher_exe:
            raise ValueError("Portable payload missing top-level WitcherGuide.exe")
        shutil.copy2(dist_dir / "release-meta.json", top / "release-meta.json")
        enabled = {i["id"]: bool(i.get("required") or i.get("defaultEnabled")) for i in manifest["items"]}
        (top / "user-config.json").write_text(
            json.dumps({"schemaVersion": 2, "language": "auto", "enabled": enabled}, indent=2) + "\n",
            encoding="utf-8",
        )
        n_written += 2

        try:
            subprocess.run(
                [seven_z, "a", "-t7z", f"-mx={level}", f"-mmt={threads}", "-ms=on", str(tmp_7z), "WitcherGuide"],
                cwd=stage, check=True,
            )

            listing = subprocess.run(
                [seven_z, "l", "-slt", str(tmp_7z)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
            )
            list_lines = listing.stdout.splitlines()
            sep_idx = next((i for i, ln in enumerate(list_lines) if ln.strip().startswith("----------")), None)
            if sep_idx is not None:
                paths = [ln.split(" = ", 1)[1].strip() for ln in list_lines[sep_idx + 1:] if ln.startswith("Path = ")]
            else:
                paths = [ln.split(" = ", 1)[1].strip() for ln in list_lines if ln.startswith("Path = ")][1:]
            if not paths:
                raise ValueError("7z archive listing is empty")
            bad_root = [p for p in paths if not (p == "WitcherGuide" or p.startswith(("WitcherGuide\\", "WitcherGuide/")))]
            dist_leak = [p for p in paths if p.replace("\\", "/").lower().startswith(("dist/", "witcherguide/dist/")) or p.replace("\\", "/").lower() in ("dist", "witcherguide/dist")]
            me3_leak = [p for p in paths if p.replace("\\", "/").lower() == "witcherguide.me3" or p.replace("\\", "/").lower().endswith("/witcherguide.me3")]
            root_dll_leak = [
                p for p in paths
                if p.replace("\\", "/").lower().startswith("witcherguide/")
                and "/" not in p.replace("\\", "/")[len("witcherguide/"):]
                and p.lower().endswith(".dll")
            ]
            pyc_leak = [p for p in paths if "/__pycache__/" in ("/" + p.replace("\\", "/").lower() + "/") or p.lower().endswith((".pyc", ".pyo"))]
            if bad_root or dist_leak or me3_leak or root_dll_leak or pyc_leak:
                raise ValueError(
                    f"Invalid 7z archive contents: bad_root={bad_root[:3]} dist_leak={dist_leak[:3]} "
                    f"me3_leak={me3_leak[:3]} root_dll_leak={root_dll_leak[:3]} pyc_leak={pyc_leak[:3]}"
                )
            if not any(p.replace("/", "\\").lower() == "witcherguide\\witcherguide.exe" for p in paths):
                raise ValueError("7z archive missing top-level WitcherGuide\\WitcherGuide.exe")

            os.replace(tmp_7z, out_7z)
        finally:
            tmp_7z.unlink(missing_ok=True)
    digest = sha256_file(out_7z)
    sha_path = out_7z.with_name(out_7z.name + ".sha256")
    tmp_sha = out_7z.with_name(out_7z.name + ".sha256.tmp")
    try:
        tmp_sha.write_text(f"{digest} *{out_7z.name}\n", encoding="utf-8")
        os.replace(tmp_sha, sha_path)
    finally:
        tmp_sha.unlink(missing_ok=True)
    print(f"PORTABLE_7Z_OK path={out_7z} files={n_written} bytes={out_7z.stat().st_size} sha256={digest}", flush=True)
    return n_written, digest


def main():
    ap = argparse.ArgumentParser(description="Package copyright-clean PureGuide staging artifacts for GitHub & Nexus Mods.")
    ap.add_argument("--version", default=None, help="Normalized release version tag (required for --package-7z when --out-7z is omitted, e.g. v0.2.0-alpha; default v1.0.0 for full staging).")
    ap.add_argument("--dist-dir", default=str(RELEASE_ROOT / "dist"))
    ap.add_argument("--publish-dir", default=str(RELEASE_ROOT / "publish"))
    ap.add_argument("--check-only",action="store_true",help="Validate dist and installer provenance without creating archives.")
    ap.add_argument("--package-7z", action="store_true", help="Build WitcherGuide-<version>.7z (+ .sha256) with top-level WitcherGuide/ (zero dist/ nesting) and exit.")
    ap.add_argument("--out-7z", default=None, help="Explicit output path for --package-7z (defaults to <publish-dir>/WitcherGuide-<version>.7z).")
    args = ap.parse_args()

    dist_dir = Path(args.dist_dir).resolve()
    publish_dir = Path(args.publish_dir).resolve()
    installer_bin_dir = TOOLS_DIR / "installer" / "bin"
    publish_installer_dir = publish_dir / "installer"

    github_repo_dir = publish_dir / "github-repo"
    github_assets_dir = publish_dir / "github-assets"
    nexus_dir = publish_dir / "nexus"

    if args.package_7z:
        out_7z = resolve_portable_7z_path(publish_dir, args.version, args.out_7z)
        build_portable_7z(dist_dir, out_7z)
        return
    version = validate_release_version(args.version) if args.version is not None else "v1.0.0"
    check_dist(dist_dir)
    ready=json.loads((dist_dir/"app/data/guides/content-release.json").read_bytes())["ready"]
    if args.check_only:
        print("PUBLISH_INPUTS_OK")
        return
    publish_dir.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".distribution-",dir=publish_dir) as work:
        stage=Path(work)
        github_repo_dir=stage/"github-repo"
        github_assets_dir=stage/"github-assets"
        nexus_dir=stage/"nexus"
        ensure_clean_dir(github_assets_dir)
        ensure_clean_dir(nexus_dir)

        pure_zip_name = f"WitcherGuide-EldenRing-PureGuide-{version}.zip"
        inst_zip_name = f"WitcherGuide-Setup-Installer-{version}.zip"

        nexus_pure_zip = nexus_dir / pure_zip_name
        nexus_inst_zip = nexus_dir / inst_zip_name

        n_files = build_pureguide_zip(dist_dir, installer_bin_dir, nexus_pure_zip, version)
        print(f"PUREGUIDE_ZIP_OK path={nexus_pure_zip} files={n_files} bytes={nexus_pure_zip.stat().st_size}", flush=True)

        build_installer_zip(publish_installer_dir, nexus_inst_zip)
        print(f"INSTALLER_ZIP_OK path={nexus_inst_zip} bytes={nexus_inst_zip.stat().st_size}", flush=True)

        parts = split_file_for_github(nexus_pure_zip, github_assets_dir)
        for part in parts:
            sz = part.stat().st_size
            if sz > MAX_GITHUB_ASSET_BYTES:
                raise ValueError(f"GitHub asset exceeds size budget ({sz}): {part}")
        shutil.copy2(nexus_inst_zip, github_assets_dir / inst_zip_name)

        stage_github_repo(github_repo_dir)
        write_publish_github_ps1(stage, version)
        write_docs_and_checksums(stage, github_assets_dir, nexus_dir, version, pure_zip_name, inst_zip_name, ready)




        # Keep complete previous local outputs if a generation is replaced.
        targets=["github-assets","github-repo","nexus","Publish-GitHub.ps1"]
        previous=publish_dir/(".previous-"+uuid.uuid4().hex)
        previous.mkdir()
        old=[];new=[]
        try:
            for name in targets:
                dest=publish_dir/name
                if dest.exists():
                    dest.replace(previous/name)
                    old.append(name)
                (stage/name).replace(dest)
                new.append(name)
        except BaseException:
            for name in reversed(new):
                (publish_dir/name).replace(stage/name)
            for name in reversed(old):
                (previous/name).replace(publish_dir/name)
            raise
        if not old:previous.rmdir()
        print(f"PACKAGE_FOR_PUBLISH_OK root={publish_dir}",flush=True)

if __name__ == "__main__":
    main()
