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
import route_receipt

TOOLS_DIR = Path(__file__).resolve().parent
RELEASE_ROOT = TOOLS_DIR.parents[0]

BRAND_RE = re.compile(r"gamersky|ziyu|游民星空|紫雨", re.I)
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
    route_receipt.verify_dist(RELEASE_ROOT, dist_dir, meta, json.loads(upstream.read_bytes()))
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
    recipes = ("build_en_i18n.py", "extract_release.py", "launch_detached_hud.py", "local_nav_builder.py", "package_for_publish.py",
               "portable_hud.py", "portable_payload.py", "route_receipt.py", "PortableFeatures.cs", "PortableFeedback.cs", "PortableHudPosition.cs", "PortableI18n.cs", "PortableSaveSelection.cs")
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
    (assets_dir / "SHA256SUMS.txt").write_text("\n".join(gh_sums) + "\n", encoding="utf-8", newline="\n")

    # Nexus .sha256 & BBCodes
    for f in sorted(nexus_dir.glob("*.zip")):
        digest = sha256_file(f)
        (nexus_dir / f"{f.name}.sha256").write_text(f"{digest}  {f.name}\n", encoding="utf-8", newline="\n")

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
        os.environ.get("SEVENZIP_EXE"),
        shutil.which("7z"),
        r"D:\WorkerHub\tools\7zip\7z.exe",
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ):
        if cand and Path(cand).is_file():
            return str(cand)
    raise FileNotFoundError("7z.exe not found; install 7-Zip or place 7z.exe + 7z.dll under D:\\WorkerHub\\tools\\7zip\\")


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
        tmp_sha.write_text(f"{digest} *{out_7z.name}\n", encoding="utf-8", newline="\n")
        os.replace(tmp_sha, sha_path)
    finally:
        tmp_sha.unlink(missing_ok=True)
    print(f"PORTABLE_7Z_OK path={out_7z} files={n_written} bytes={out_7z.stat().st_size} sha256={digest}", flush=True)
    return n_written, digest


def default_update_zip_path(publish_dir: Path, version: str | None) -> Path:
    """Return canonical versioned cumulative update ZIP path: <publish_dir>/WitcherGuide-Update-<version>.zip."""
    ver = validate_release_version(version)
    return publish_dir / f"WitcherGuide-Update-{ver}.zip"


def resolve_update_zip_path(publish_dir: Path, version: str | None, out_zip: str | Path | None) -> Path:
    """Resolve output path for --update-from, defaulting to <publish_dir>/WitcherGuide-Update-<version>.zip."""
    if out_zip is None:
        return default_update_zip_path(publish_dir, version)
    if version is not None:
        validate_release_version(version)
    raw = str(out_zip)
    if not raw or raw != raw.strip():
        raise ValueError(f"Invalid or unnormalized --out-update-zip path: {raw!r}")
    p = Path(raw)
    name = p.name
    if (
        not name
        or name != name.strip()
        or any(ch in ILLEGAL_FILENAME_CHARS or ord(ch) < 32 for ch in name)
        or p.suffix.lower() != ".zip"
        or not p.stem
        or p.stem != p.stem.strip()
        or p.stem in (".", "..")
        or p.stem.endswith(".")
    ):
        raise ValueError(f"--out-update-zip must end with .zip and have a normalized legal filename: {raw!r}")
    return p.resolve()


def _is_update_excluded_rel(rel: str) -> bool:
    logical = rel.replace("\\", "/").lstrip("./").casefold()
    return (
        logical == "user-config.json"
        or logical == "runtime"
        or logical.startswith("runtime/")
        or logical == "release-meta.json"
    )


def _normalize_rel_path(rel: str) -> str:
    norm = rel.replace("\\", "/")
    if not norm or norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        raise ValueError(f"Absolute path forbidden in manifest: {rel!r}")
    parts = norm.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"Unnormalized or traversal path forbidden in manifest: {rel!r}")
    return norm


def _load_baseline_doc(spec: str | Path, publish_dir: Path) -> tuple[str, dict]:
    """Load a baseline release-meta.json document from a version tag, .json, .7z, .zip, or directory."""
    raw = str(spec).strip()
    if not raw:
        raise ValueError("Empty --update-from baseline specification")

    p = Path(raw)
    label = raw
    if not p.exists():
        # Try resolving as a release version tag (e.g. v0.2.2-alpha -> publish/WitcherGuide-v0.2.2-alpha.7z)
        ver = validate_release_version(raw)
        label = ver
        candidates = [
            publish_dir / f"WitcherGuide-{ver}.7z",
            publish_dir / "manifests" / f"release-meta-{ver}.json",
            publish_dir / f"release-meta-{ver}.json",
            RELEASE_ROOT / "manifest" / "baselines" / f"{ver}-release-meta.json",
            publish_dir / f"WitcherGuide-EldenRing-PureGuide-{ver}.zip",
        ]
        found = route_receipt.baseline(RELEASE_ROOT, ver) or next((c for c in candidates if c.is_file()), None)
        if found is None:
            raise FileNotFoundError(
                f"Baseline {raw!r} not found as path or under {publish_dir} "
                f"(checked {[c.name for c in candidates]})"
            )
        p = found

    meta_text: str
    if p.is_dir():
        mp = p / "release-meta.json"
        if not mp.is_file():
            raise FileNotFoundError(f"Baseline directory missing release-meta.json: {p}")
        meta_text = mp.read_text(encoding="utf-8")
    elif p.suffix.lower() == ".json":
        meta_text = p.read_text(encoding="utf-8")
    elif p.suffix.lower() == ".zip":
        with zipfile.ZipFile(p, "r") as zf:
            names = set(zf.namelist())
            target_member = next((n for n in ("release-meta.json", "WitcherGuide/release-meta.json") if n in names), None)
            if target_member is None:
                raise ValueError(f"Baseline ZIP missing release-meta.json: {p}")
            meta_text = zf.read(target_member).decode("utf-8")
    elif p.suffix.lower() == ".7z":
        seven_z = _find_7z_exe()
        proc = subprocess.run(
            [seven_z, "e", "-so", str(p), "WitcherGuide/release-meta.json"],
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            proc = subprocess.run(
                [seven_z, "e", "-so", str(p), "release-meta.json"],
                capture_output=True,
                check=False,
            )
        if proc.returncode != 0 or not proc.stdout.strip():
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise ValueError(f"Failed to read release-meta.json from baseline 7z {p}: {err}")
        meta_text = proc.stdout.decode("utf-8")
    else:
        raise ValueError(f"Unsupported baseline format (expected version tag, .json, .7z, .zip, or dir): {p}")

    doc = json.loads(meta_text)
    raw_sha = doc.get("sha256")
    if not isinstance(raw_sha, dict) or not raw_sha:
        raise ValueError(f"Baseline manifest missing non-empty sha256 map: {p}")
    if not VERSION_RE.fullmatch(label):
        ver_from_doc = str(doc.get("version") or "").strip()
        if ver_from_doc and VERSION_RE.fullmatch(ver_from_doc):
            label = ver_from_doc
    return label, doc


def load_baseline_manifest(spec: str | Path, publish_dir: Path) -> tuple[str, dict[str, str]]:
    """Load a baseline release-meta.json sha256 inventory from a version tag, .json, .7z, .zip, or directory."""
    label, doc = _load_baseline_doc(spec, publish_dir)
    norm_sha = {_normalize_rel_path(str(k)): str(v) for k, v in doc["sha256"].items()}
    return label, norm_sha


def compute_cumulative_update_diff(
    current_index: dict[str, str],
    baselines: list[tuple[str, dict[str, str]]],
) -> tuple[list[str], list[str]]:
    """Compute cumulative (changed_or_added, removed) relative paths across 1+ baselines.

    - A current file is included if ANY baseline lacks it or has a different SHA-256.
    - A file is marked removed if ANY baseline had it and the current release no longer has it.
    - runtime/* and user-config.json are strictly excluded from both lists to preserve user data.
    """
    if not baselines:
        raise ValueError("At least one baseline is required for cumulative update diff")
    cur_norm = {_normalize_rel_path(k): str(v) for k, v in current_index.items()}
    changed_or_added: list[str] = []
    for rel, digest in sorted(cur_norm.items()):
        if _is_update_excluded_rel(rel):
            continue
        if any(base_map.get(rel) != digest for _, base_map in baselines):
            changed_or_added.append(rel)

    removed_set: set[str] = set()
    for _, base_map in baselines:
        for rel in base_map:
            if _is_update_excluded_rel(rel):
                continue
            if rel not in cur_norm:
                removed_set.add(rel)
    return changed_or_added, sorted(removed_set)


def verify_update_overlay(path, meta, baselines):
    """Reconstruct each post-update inventory from actual ZIP bytes, without running a user installer."""
    def payload(index):
        return {k: v for k, v in index.items() if not _is_update_excluded_rel(k)}

    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read("update-manifest.json"))
        raw = archive.read("release-meta.json")
        if json.loads(raw) != meta or hashlib.sha256(raw).hexdigest() != manifest["releaseMetaSha256"]:
            raise ValueError("Update contains a different release receipt")
        changed, removed = manifest["files"], manifest["removedFiles"]
        allowed = {"update-manifest.json", "release-meta.json", "Apply-Update.bat", "Apply-Update.ps1",
                   "Apply-Update-Cleanup.ps1", "UPDATE-README.txt", *changed}
        if len(archive.namelist()) != len(allowed) or set(archive.namelist()) != allowed:
            raise ValueError("Unexpected or duplicate update members")
        for rel in (*changed, *removed):
            if _normalize_rel_path(rel) != rel or _is_update_excluded_rel(rel):
                raise ValueError(f"Invalid managed update path: {rel}")
        for rel, expected in changed.items():
            with archive.open(rel) as member:
                if hashlib.file_digest(member, "sha256").hexdigest() != expected:
                    raise ValueError(f"Changed update member: {rel}")
        target = payload(meta["sha256"])
        for label, base in baselines:
            final = payload(base)
            final.update(changed)
            for rel in removed:
                final.pop(rel, None)
            if final != target:
                raise ValueError(f"Update overlay diverges from verified dist for baseline {label}")


def render_update_cleanup_ps1(version: str, removed_files: list[str]) -> str:
    """Render an idempotent, path-traversal-safe PowerShell cleanup script for obsolete files."""
    quoted_items = ",\n".join(f"    '{rel.replace(chr(39), chr(39) * 2)}'" for rel in removed_files)
    arr_body = f"@(\n{quoted_items}\n)" if removed_files else "@()"
    return (
        f"# WitcherGuide Cumulative Update Cleanup ({version})\n"
        "# Removes obsolete files superseded by this update. Never touches runtime/ or user-config.json.\n"
        "$ErrorActionPreference = 'Stop'\n"
        "$Root = [System.IO.Path]::GetFullPath((Split-Path -Parent $MyInvocation.MyCommand.Path)).TrimEnd('\\', '/')\n"
        f"$RemovedFiles = {arr_body}\n"
        "$Removed = 0\n"
        "foreach ($Rel in $RemovedFiles) {\n"
        "    if ([string]::IsNullOrWhiteSpace($Rel)) { continue }\n"
        "    $Norm = $Rel.Replace('\\', '/')\n"
        "    if ($Norm.StartsWith('/') -or $Norm -match '^[A-Za-z]:' -or $Norm -split '/' -contains '..') {\n"
        "        throw \"Refusing unsafe path: $Rel\"\n"
        "    }\n"
        "    $Low = $Norm.ToLowerInvariant()\n"
        "    if ($Low -eq 'user-config.json' -or $Low -eq 'runtime' -or $Low.StartsWith('runtime/')) {\n"
        "        throw \"Refusing protected user/runtime path: $Rel\"\n"
        "    }\n"
        "    $Target = [System.IO.Path]::GetFullPath((Join-Path $Root $Rel))\n"
        "    if (-not $Target.StartsWith($Root + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {\n"
        "        throw \"Refusing path escaping install root: $Rel\"\n"
        "    }\n"
        "    if (Test-Path -LiteralPath $Target -PathType Leaf) {\n"
        "        Remove-Item -LiteralPath $Target -Force\n"
        "        $Removed++\n"
        "        Write-Host \"Removed obsolete file: $Rel\"\n"
        "    }\n"
        "}\n"
        f"Write-Host \"WitcherGuide {version} cleanup complete (removed $Removed obsolete file(s)).\"\n"
    )


def render_apply_update_bat() -> str:
    """Render Option A double-click batch launcher for Apply-Update.ps1 (plain text, zero unsigned exe)."""
    return (
        "@echo off\r\n"
        "setlocal\r\n"
        "if exist \"%SystemRoot%\\System32\\chcp.com\" \"%SystemRoot%\\System32\\chcp.com\" 65001 >nul\r\n"
        "set \"PS_EXE=powershell\"\r\n"
        "if exist \"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe\" set \"PS_EXE=%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe\"\r\n"
        "\"%PS_EXE%\" -NoProfile -STA -ExecutionPolicy Bypass -File \"%~dp0Apply-Update.ps1\" %*\r\n"
        "set \"EXITCODE=%ERRORLEVEL%\"\r\n"
        "if \"%EXITCODE%\"==\"0\" exit /b 0\r\n"
        "echo.\r\n"
        "echo [WitcherGuide] Update did not complete - exit code %EXITCODE%. Press any key to close...\r\n"
        "pause >nul\r\n"
        "exit /b %EXITCODE%\r\n"
    )


def render_apply_update_ps1(version: str) -> str:
    """Render Option A plaintext Apply-Update.ps1 per docs/qa-public-alpha-policy.md §4.

    Enforces all four mandatory checks:
      1. Target directory is a valid WitcherGuide portable install and base version is in supported range.
      2. Hard-blocks (exit 5) if eldenring.exe is running (never kills the game), and once closed
         automatically closes WitcherGuide companion processes (EldenSaveHotkeys, GuideTestHud,
         MemoryProbe, WitcherGuide, WitcherGuide-Settings) before copying any file.
      3. Preserves runtime/ and user-config.json while applying payload files and removing obsolete files.
      4. Verifies SHA-256 of every updated file and reports old -> new version.
    """
    return (
        f"# WitcherGuide Cumulative Update Applier ({version}) - Option A Plaintext Script\n"
        "# Validates install folder & base version, blocks if ELDEN RING is running, auto-closes\n"
        "# companion tray/HUD processes, preserves runtime/ & user-config.json, cleans obsolete files,\n"
        "# and verifies SHA-256 checksums.\n"
        "param(\n"
        "    [string]$TargetDir = '',\n"
        "    [switch]$NonInteractive,\n"
        "    [string[]]$SimulatedRunningProcesses = $null,\n"
        "    [string[]]$CompanionProcessNames = @('WitcherGuide', 'WitcherGuide-Settings', 'GuideTestHud', 'EldenSaveHotkeys', 'MemoryProbe')\n"
        ")\n"
        "$ErrorActionPreference = 'Stop'\n"
        "try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}\n"
        "$ScriptDir = [System.IO.Path]::GetFullPath((Split-Path -Parent $MyInvocation.MyCommand.Path)).TrimEnd('\\', '/')\n"
        "$ManifestPath = Join-Path $ScriptDir 'update-manifest.json'\n"
        "\n"
        "function Show-Alert([string]$Zh, [string]$En, [switch]$IsError) {\n"
        "    $Msg = \"$Zh`n`n$En\"\n"
        "    if ($IsError) { [Console]::Error.WriteLine($Msg) } else { Write-Host $Msg }\n"
        "    if (-not $NonInteractive) {\n"
        "        try {\n"
        "            Add-Type -AssemblyName PresentationFramework -ErrorAction SilentlyContinue\n"
        "            $Icon = if ($IsError) { [System.Windows.MessageBoxImage]::Error } else { [System.Windows.MessageBoxImage]::Information }\n"
        "            [System.Windows.MessageBox]::Show($Msg, 'WitcherGuide Updater', [System.Windows.MessageBoxButton]::OK, $Icon) | Out-Null\n"
        "        } catch {}\n"
        "    }\n"
        "}\n"
        "\n"
        "function Assert-SafeRelPath([string]$Rel) {\n"
        "    if ([string]::IsNullOrWhiteSpace($Rel)) { throw 'Empty relative path in update-manifest.json' }\n"
        "    $Norm = $Rel.Replace('\\', '/')\n"
        "    if ($Norm.StartsWith('/') -or $Norm -match '^[A-Za-z]:' -or ($Norm -split '/') -contains '..') {\n"
        "        throw \"Refusing unsafe path: $Rel\"\n"
        "    }\n"
        "    $Low = $Norm.ToLowerInvariant()\n"
        "    if ($Low -eq 'user-config.json' -or $Low -eq 'runtime' -or $Low.StartsWith('runtime/')) {\n"
        "        throw \"Refusing protected user/runtime path: $Rel\"\n"
        "    }\n"
        "    return $Norm\n"
        "}\n"
        "\n"
        "function Test-IsStandaloneUpdateDir([string]$Dir) {\n"
        "    if ([string]::IsNullOrWhiteSpace($Dir) -or -not (Test-Path -LiteralPath $Dir -PathType Container)) { return $false }\n"
        "    $UmPath = Join-Path $Dir 'update-manifest.json'\n"
        "    if (-not (Test-Path -LiteralPath $UmPath -PathType Leaf)) { return $false }\n"
        "    $MetaPath = Join-Path $Dir 'release-meta.json'\n"
        "    $UmObj = $null\n"
        "    try { $UmObj = Get-Content -LiteralPath $UmPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $UmObj = $null }\n"
        "    $PayloadSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)\n"
        "    if ($null -ne $UmObj -and $null -ne $UmObj.PSObject.Properties['files'] -and $null -ne $UmObj.files) {\n"
        "        foreach ($p in $UmObj.files.PSObject.Properties) {\n"
        "            $k = ([string]$p.Name).Replace('\\', '/')\n"
        "            while ($k.StartsWith('./')) { $k = $k.Substring(2) }\n"
        "            $k = $k.TrimStart('/')\n"
        "            if ($k) { [void]$PayloadSet.Add($k) }\n"
        "        }\n"
        "    }\n"
        "    $MetaObj = $null\n"
        "    if (Test-Path -LiteralPath $MetaPath -PathType Leaf) {\n"
        "        try { $MetaObj = Get-Content -LiteralPath $MetaPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $MetaObj = $null }\n"
        "    }\n"
        "    if ($null -ne $MetaObj -and $null -ne $MetaObj.PSObject.Properties['sha256'] -and $null -ne $MetaObj.sha256) {\n"
        "        $NonPayloadCount = 0\n"
        "        foreach ($p in $MetaObj.sha256.PSObject.Properties) {\n"
        "            $k = ([string]$p.Name).Replace('\\', '/')\n"
        "            while ($k.StartsWith('./')) { $k = $k.Substring(2) }\n"
        "            $k = $k.TrimStart('/')\n"
        "            if (-not $k) { continue }\n"
        "            $low = $k.ToLowerInvariant()\n"
        "            if ($low -eq 'user-config.json' -or $low -eq 'runtime' -or $low.StartsWith('runtime/') -or $low -eq 'release-meta.json') { continue }\n"
        "            if ($PayloadSet.Contains($k)) { continue }\n"
        "            $NonPayloadCount++\n"
        "            $Full = Join-Path $Dir ($k.Replace('/', '\\'))\n"
        "            if ([System.IO.File]::Exists($Full)) { return $false }\n"
        "        }\n"
        "        if ($NonPayloadCount -gt 0) { return $true }\n"
        "    }\n"
        "    $HasDotnet = [System.IO.File]::Exists((Join-Path $Dir 'app\\dotnet\\dotnet.exe'))\n"
        "    $HasKb = [System.IO.Directory]::Exists((Join-Path $Dir 'elden-ring-kb'))\n"
        "    if (-not $HasDotnet -and -not $HasKb) { return $true }\n"
        "    return $false\n"
        "}\n"
        "\n"
        "function Test-WitcherGuideDir([string]$Dir) {\n"
        "    if ([string]::IsNullOrWhiteSpace($Dir) -or -not (Test-Path -LiteralPath $Dir -PathType Container)) { return $false }\n"
        "    if (Test-IsStandaloneUpdateDir $Dir) { return $false }\n"
        "    $HasMeta = Test-Path -LiteralPath (Join-Path $Dir 'release-meta.json') -PathType Leaf\n"
        "    $HasMarker = (Test-Path -LiteralPath (Join-Path $Dir 'WitcherGuide.exe') -PathType Leaf) -or (Test-Path -LiteralPath (Join-Path $Dir 'app') -PathType Container)\n"
        "    return ($HasMeta -and $HasMarker)\n"
        "}\n"
        "\n"
        "if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {\n"
        "    Show-Alert '缺少 update-manifest.json，请先完整解压升级包后再运行 Apply-Update.bat。' 'Missing update-manifest.json. Extract the entire update ZIP before running Apply-Update.bat.' -IsError\n"
        "    exit 2\n"
        "}\n"
        "try {\n"
        "    $Manifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json\n"
        "} catch {\n"
        "    Show-Alert 'update-manifest.json 已损坏或无法解析，请重新下载并完整解压升级包。' 'update-manifest.json is corrupted or unreadable. Please re-download and extract the full update ZIP.' -IsError\n"
        "    exit 2\n"
        "}\n"
        "if ($null -eq $Manifest -or -not $Manifest.PSObject.Properties['targetVersion'] -or -not $Manifest.PSObject.Properties['files'] -or $null -eq $Manifest.files) {\n"
        "    Show-Alert 'update-manifest.json 缺少必要字段，请重新下载并完整解压升级包。' 'update-manifest.json is incomplete. Please re-download and extract the full update ZIP.' -IsError\n"
        "    exit 2\n"
        "}\n"
        "$TargetVersion = [string]$Manifest.targetVersion\n"
        "\n"
        "# 1. Resolve target WitcherGuide portable directory\n"
        "if ([string]::IsNullOrWhiteSpace($TargetDir)) {\n"
        "    if (Test-WitcherGuideDir $ScriptDir) {\n"
        "        $TargetDir = $ScriptDir\n"
        "    } else {\n"
        "        $Parent = Split-Path -Parent $ScriptDir\n"
        "        if (-not [string]::IsNullOrWhiteSpace($Parent) -and (Test-WitcherGuideDir $Parent)) {\n"
        "            $TargetDir = $Parent\n"
        "        } elseif (-not [string]::IsNullOrWhiteSpace($Parent) -and (Test-WitcherGuideDir (Join-Path $Parent 'WitcherGuide'))) {\n"
        "            $TargetDir = Join-Path $Parent 'WitcherGuide'\n"
        "        } elseif (-not $NonInteractive) {\n"
        "            try {\n"
        "                Add-Type -AssemblyName System.Windows.Forms\n"
        "                $Dlg = New-Object System.Windows.Forms.FolderBrowserDialog\n"
        "                $Dlg.Description = '选择现有的 WitcherGuide 便携版目录 / Select your existing WitcherGuide folder'\n"
        "                if ($Dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {\n"
        "                    $TargetDir = $Dlg.SelectedPath\n"
        "                }\n"
        "            } catch {}\n"
        "        }\n"
        "    }\n"
        "}\n"
        "if (-not (Test-WitcherGuideDir $TargetDir)) {\n"
        "    Show-Alert \"目标目录不是有效的 WitcherGuide 便携版安装目录（缺少 release-meta.json 或核心程序）：$TargetDir\" \"Target folder is not a valid WitcherGuide portable directory (missing release-meta.json or app files): $TargetDir\" -IsError\n"
        "    exit 3\n"
        "}\n"
        "$TargetRoot = [System.IO.Path]::GetFullPath($TargetDir).TrimEnd('\\', '/')\n"
        "$InPlace = [string]::Equals($ScriptDir, $TargetRoot, [System.StringComparison]::OrdinalIgnoreCase)\n"
        "\n"
        "# 2. Validate base version range in target release-meta.json\n"
        "$TargetMetaPath = Join-Path $TargetRoot 'release-meta.json'\n"
        "try {\n"
        "    $TargetMeta = Get-Content -LiteralPath $TargetMetaPath -Raw -Encoding UTF8 | ConvertFrom-Json\n"
        "} catch {\n"
        "    Show-Alert \"目标目录中的 release-meta.json 已损坏或无法解析：$TargetMetaPath\" \"Target release-meta.json is corrupted or unreadable: $TargetMetaPath\" -IsError\n"
        "    exit 3\n"
        "}\n"
        "if ($null -eq $TargetMeta) {\n"
        "    Show-Alert \"目标目录中的 release-meta.json 为空或无效：$TargetMetaPath\" \"Target release-meta.json is empty or invalid: $TargetMetaPath\" -IsError\n"
        "    exit 3\n"
        "}\n"
        "$OldVersionLabel = 'unknown'\n"
        "$BaseMatched = $false\n"
        "$CurVerProp = if ($TargetMeta.PSObject.Properties['version']) { [string]$TargetMeta.version } else { '' }\n"
        "$CurPortProp = if ($TargetMeta.PSObject.Properties['portableContentRelease']) { [string]$TargetMeta.portableContentRelease } else { '' }\n"
        "$CurGuideProp = if ($TargetMeta.PSObject.Properties['guideRelease']) { [string]$TargetMeta.guideRelease } else { '' }\n"
        "$CurUpSha = if ($TargetMeta.PSObject.Properties['upstreamContentManifestSha']) { [string]$TargetMeta.upstreamContentManifestSha } else { '' }\n"
        "$CurPackSha = if ($TargetMeta.PSObject.Properties['packagerSha']) { [string]$TargetMeta.packagerSha } else { '' }\n"
        "if ($CurVerProp -and $CurVerProp -eq $TargetVersion) { $BaseMatched = $true; $OldVersionLabel = $CurVerProp }\n"
        "elseif ($Manifest.targetPortableContentRelease -and $CurPortProp -and $CurPortProp -eq [string]$Manifest.targetPortableContentRelease) { $BaseMatched = $true; $OldVersionLabel = $TargetVersion }\n"
        "if (-not $BaseMatched -and $Manifest.baselineIdentities) {\n"
        "    foreach ($bi in $Manifest.baselineIdentities) {\n"
        "        $bLabel = [string]$bi.label\n"
        "        if ($CurVerProp -and $bLabel -and $CurVerProp -eq $bLabel) { $BaseMatched = $true; $OldVersionLabel = $bLabel; break }\n"
        "        if ($bi.version -and $CurVerProp -and $CurVerProp -eq [string]$bi.version) { $BaseMatched = $true; $OldVersionLabel = $bLabel; break }\n"
        "        if ($bi.portableContentRelease -and $CurPortProp -and $CurPortProp -eq [string]$bi.portableContentRelease) { $BaseMatched = $true; $OldVersionLabel = $bLabel; break }\n"
        "        if ($bi.guideRelease -and $CurGuideProp -and $CurGuideProp -eq [string]$bi.guideRelease -and (-not $bi.packagerSha -or -not $CurPackSha -or $CurPackSha -eq [string]$bi.packagerSha)) { $BaseMatched = $true; $OldVersionLabel = $bLabel; break }\n"
        "        if ($bi.upstreamContentManifestSha -and $CurUpSha -and $CurUpSha -eq [string]$bi.upstreamContentManifestSha -and (-not $bi.packagerSha -or -not $CurPackSha -or $CurPackSha -eq [string]$bi.packagerSha)) { $BaseMatched = $true; $OldVersionLabel = $bLabel; break }\n"
        "    }\n"
        "}\n"
        "if (-not $BaseMatched -and $Manifest.compatibleBaselines -and $CurVerProp) {\n"
        "    if ($Manifest.compatibleBaselines -contains $CurVerProp) { $BaseMatched = $true; $OldVersionLabel = $CurVerProp }\n"
        "}\n"
        "if (-not $BaseMatched) {\n"
        "    $Allowed = ($Manifest.compatibleBaselines -join ', ')\n"
        "    $Detected = if ($CurVerProp) { $CurVerProp } elseif ($CurPortProp) { $CurPortProp } elseif ($CurGuideProp) { $CurGuideProp } else { 'unknown' }\n"
        "    Show-Alert \"当前目录底包版本（$Detected）不在本升级包支持范围（$Allowed）内，已拒绝覆盖以避免损坏安装。请下载完整包。\" \"Installed base version ($Detected) is outside this update's supported range ($Allowed). Refusing to overwrite. Please download the full archive.\" -IsError\n"
        "    exit 4\n"
        "}\n"
        "\n"
        "# 3. Hard-block ONLY for eldenring.exe (never force-kill the player's game); once closed,\n"
        "# automatically close WitcherGuide's own companion processes (including tray-only EldenSaveHotkeys.exe).\n"
        "$GameBlocked = $false\n"
        "if ($null -ne $SimulatedRunningProcesses) {\n"
        "    if ($SimulatedRunningProcesses -contains 'eldenring') { $GameBlocked = $true }\n"
        "} else {\n"
        "    if (Get-Process -Name 'eldenring' -ErrorAction SilentlyContinue) { $GameBlocked = $true }\n"
        "}\n"
        "if ($GameBlocked) {\n"
        "    Show-Alert '检测到《艾尔登法环》（eldenring.exe）仍在运行。请先完全关闭游戏后再重试更新。' 'ELDEN RING (eldenring.exe) is still running. Please close the game completely and try again.' -IsError\n"
        "    exit 5\n"
        "}\n"
        "$ClosedCompanions = New-Object 'System.Collections.Generic.List[string]'\n"
        "$SurvivingCompanions = New-Object 'System.Collections.Generic.List[string]'\n"
        "if ($null -ne $SimulatedRunningProcesses) {\n"
        "    foreach ($cn in $CompanionProcessNames) {\n"
        "        if ($SimulatedRunningProcesses -contains $cn) { [void]$SurvivingCompanions.Add($cn) }\n"
        "    }\n"
        "} else {\n"
        "    foreach ($cn in $CompanionProcessNames) {\n"
        "        $procs = @(Get-Process -Name $cn -ErrorAction SilentlyContinue)\n"
        "        if ($procs.Count -eq 0) { continue }\n"
        "        $closedThis = $false\n"
        "        foreach ($p in $procs) {\n"
        "            if ($p.Id -eq $PID) { continue }\n"
        "            $procId = $p.Id\n"
        "            try {\n"
        "                if ($p.CloseMainWindow()) {\n"
        "                    [void]$p.WaitForExit(3000)\n"
        "                }\n"
        "            } catch {}\n"
        "            if (Get-Process -Id $procId -ErrorAction SilentlyContinue) {\n"
        "                Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue\n"
        "                try { [void]$p.WaitForExit(3000) } catch {}\n"
        "                $deadline = [DateTime]::UtcNow.AddMilliseconds(3000)\n"
        "                while ((Get-Process -Id $procId -ErrorAction SilentlyContinue) -and ([DateTime]::UtcNow -lt $deadline)) {\n"
        "                    Start-Sleep -Milliseconds 100\n"
        "                }\n"
        "            }\n"
        "            if (-not (Get-Process -Id $procId -ErrorAction SilentlyContinue)) {\n"
        "                $closedThis = $true\n"
        "            }\n"
        "        }\n"
        "        if ($closedThis) { [void]$ClosedCompanions.Add($cn) }\n"
        "    }\n"
        "    if ($ClosedCompanions.Count -gt 0) {\n"
        "        $ClosedList = ($ClosedCompanions -join ', ')\n"
        "        Write-Host \"已自动关闭向导辅助进程：$ClosedList / Automatically closed companion process(es): $ClosedList\"\n"
        "        Start-Sleep -Milliseconds 200\n"
        "    }\n"
        "    foreach ($cn in $CompanionProcessNames) {\n"
        "        $still = @(Get-Process -Name $cn -ErrorAction SilentlyContinue | Where-Object { $_.Id -ne $PID })\n"
        "        if ($still.Count -gt 0) { [void]$SurvivingCompanions.Add($cn) }\n"
        "    }\n"
        "}\n"
        "if ($SurvivingCompanions.Count -gt 0) {\n"
        "    $List = ($SurvivingCompanions -join ', ')\n"
        "    Show-Alert \"以下向导辅助进程无法自动关闭（可能以管理员权限运行）：$List。请手动关闭后重试。\" \"Could not automatically close companion process(es) (may be elevated): $List. Please close them manually and try again.\" -IsError\n"
        "    exit 5\n"
        "}\n"
        "\n"
        "function Get-Sha256Hex([string]$FilePath) {\n"
        "    $Sha = [System.Security.Cryptography.SHA256]::Create()\n"
        "    try {\n"
        "        $Stream = [System.IO.File]::OpenRead($FilePath)\n"
        "        try { return ([System.BitConverter]::ToString($Sha.ComputeHash($Stream)).Replace('-', '').ToLowerInvariant()) }\n"
        "        finally { $Stream.Dispose() }\n"
        "    } finally { $Sha.Dispose() }\n"
        "}\n"
        "\n"
        "$FileProps = @($Manifest.files.PSObject.Properties)\n"
        "# 3b. Pre-verify extracted payload SHA-256 before mutating target install (prevents partial overwrite on corrupted ZIP)\n"
        "if (-not $InPlace) {\n"
        "    foreach ($prop in $FileProps) {\n"
        "        $Rel = Assert-SafeRelPath $prop.Name\n"
        "        $Expected = ([string]$prop.Value).ToLowerInvariant()\n"
        "        $Src = [System.IO.Path]::GetFullPath((Join-Path $ScriptDir $Rel))\n"
        "        if (-not (Test-Path -LiteralPath $Src -PathType Leaf)) {\n"
        "            Show-Alert \"升级包不完整：缺少文件 $Rel，请重新完整解压升级包。未修改原安装目录。\" \"Incomplete update package: missing $Rel. Re-extract the full ZIP. Existing installation was not modified.\" -IsError\n"
        "            exit 6\n"
        "        }\n"
        "        $SrcActual = Get-Sha256Hex $Src\n"
        "        if ($SrcActual -ne $Expected) {\n"
        "            Show-Alert \"升级包文件损坏（SHA256 不匹配）：$Rel，已中止且未修改原安装目录。\" \"Update payload SHA256 mismatch for $Rel. Aborted before modifying existing installation.\" -IsError\n"
        "            exit 6\n"
        "        }\n"
        "    }\n"
        "    if ($Manifest.releaseMetaSha256) {\n"
        "        $SrcMetaCheck = Join-Path $ScriptDir 'release-meta.json'\n"
        "        if (-not (Test-Path -LiteralPath $SrcMetaCheck -PathType Leaf) -or (Get-Sha256Hex $SrcMetaCheck) -ne ([string]$Manifest.releaseMetaSha256).ToLowerInvariant()) {\n"
        "            Show-Alert '升级包 release-meta.json 缺失或校验失败，已中止且未修改原安装目录。' 'Update payload release-meta.json missing or SHA256 mismatch. Aborted before modifying existing installation.' -IsError\n"
        "            exit 6\n"
        "        }\n"
        "    }\n"
        "}\n"
        "\n"
        "# 4. Apply payload files (strictly skipping runtime/ and user-config.json)\n"
        "$AppliedCount = 0\n"
        "foreach ($prop in $FileProps) {\n"
        "    $Rel = Assert-SafeRelPath $prop.Name\n"
        "    $Dst = [System.IO.Path]::GetFullPath((Join-Path $TargetRoot $Rel))\n"
        "    if (-not $Dst.StartsWith($TargetRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {\n"
        "        throw \"Refusing path escaping install root: $Rel\"\n"
        "    }\n"
        "    if (-not $InPlace) {\n"
        "        $Src = [System.IO.Path]::GetFullPath((Join-Path $ScriptDir $Rel))\n"
        "        if (-not (Test-Path -LiteralPath $Src -PathType Leaf)) {\n"
        "            throw \"Missing update payload file: $Rel\"\n"
        "        }\n"
        "        $ParentDir = Split-Path -Parent $Dst\n"
        "        if (-not (Test-Path -LiteralPath $ParentDir -PathType Container)) {\n"
        "            New-Item -ItemType Directory -Path $ParentDir -Force | Out-Null\n"
        "        }\n"
        "        Copy-Item -LiteralPath $Src -Destination $Dst -Force\n"
        "    }\n"
        "    $AppliedCount++\n"
        "}\n"
        "if (-not $InPlace) {\n"
        "    $SrcMeta = Join-Path $ScriptDir 'release-meta.json'\n"
        "    if (Test-Path -LiteralPath $SrcMeta -PathType Leaf) {\n"
        "        Copy-Item -LiteralPath $SrcMeta -Destination $TargetMetaPath -Force\n"
        "    }\n"
        "}\n"
        "\n"
        "# 5. Remove obsolete files declared in update-manifest.json\n"
        "$RemovedCount = 0\n"
        "if ($Manifest.removedFiles) {\n"
        "    foreach ($RawRel in $Manifest.removedFiles) {\n"
        "        $Rel = Assert-SafeRelPath ([string]$RawRel)\n"
        "        $Target = [System.IO.Path]::GetFullPath((Join-Path $TargetRoot $Rel))\n"
        "        if (-not $Target.StartsWith($TargetRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {\n"
        "            throw \"Refusing path escaping install root: $Rel\"\n"
        "        }\n"
        "        if (Test-Path -LiteralPath $Target -PathType Leaf) {\n"
        "            Remove-Item -LiteralPath $Target -Force\n"
        "            $RemovedCount++\n"
        "        }\n"
        "    }\n"
        "}\n"
        "\n"
        "# 6. Verify SHA-256 of every updated file + release-meta.json\n"
        "$VerifiedCount = 0\n"
        "foreach ($prop in $FileProps) {\n"
        "    $Rel = Assert-SafeRelPath $prop.Name\n"
        "    $Expected = ([string]$prop.Value).ToLowerInvariant()\n"
        "    $Dst = [System.IO.Path]::GetFullPath((Join-Path $TargetRoot $Rel))\n"
        "    if (-not (Test-Path -LiteralPath $Dst -PathType Leaf)) {\n"
        "        Show-Alert \"校验失败：缺少更新后的文件 $Rel\" \"Verification failed: missing updated file $Rel\" -IsError\n"
        "        exit 6\n"
        "    }\n"
        "    $Actual = Get-Sha256Hex $Dst\n"
        "    if ($Actual -ne $Expected) {\n"
        "        Show-Alert \"SHA256 校验失败：$Rel（预期 $Expected，实际 $Actual）\" \"SHA256 mismatch for $Rel (expected $Expected, got $Actual)\" -IsError\n"
        "        exit 6\n"
        "    }\n"
        "    $VerifiedCount++\n"
        "}\n"
        "if ($Manifest.releaseMetaSha256) {\n"
        "    $ActualMeta = Get-Sha256Hex $TargetMetaPath\n"
        "    if ($ActualMeta -ne ([string]$Manifest.releaseMetaSha256).ToLowerInvariant()) {\n"
        "        Show-Alert 'SHA256 校验失败：release-meta.json 校验不匹配。' 'SHA256 mismatch for release-meta.json.' -IsError\n"
        "        exit 6\n"
        "    }\n"
        "}\n"
        "\n"
        "Show-Alert \"升级成功！$OldVersionLabel -> $TargetVersion（已更新并校验 $VerifiedCount 个文件，清理 $RemovedCount 个旧文件；已保留 runtime/ 与 user-config.json）。\" \"Update complete! $OldVersionLabel -> $TargetVersion ($VerifiedCount file(s) verified, $RemovedCount obsolete file(s) removed; runtime/ and user-config.json preserved).\"\n"
        "exit 0\n"
    )


def build_cumulative_update_zip(
    dist_dir: Path,
    out_zip: Path,
    version: str,
    baseline_specs: list[str],
    publish_dir: Path,
) -> tuple[int, int, str]:
    """Build single cumulative update ZIP (WitcherGuide-Update-<version>.zip + .sha256) against 1+ baselines.

    Option A (docs/qa-public-alpha-policy.md §4): excludes runtime/ and user-config.json, embeds
    update-manifest.json, plaintext Apply-Update.bat + Apply-Update.ps1 (plus Apply-Update-Cleanup.ps1),
    and verifies every written member's SHA-256 against dist/release-meta.json.
    """
    from portable_payload import raw_game_asset

    ver = validate_release_version(version)
    meta, _ = check_dist(dist_dir)
    index = {_normalize_rel_path(k): str(v) for k, v in meta["sha256"].items()}
    baseline_docs = [_load_baseline_doc(spec, publish_dir) for spec in baseline_specs]
    baselines = [
        (label, {_normalize_rel_path(str(k)): str(v) for k, v in doc["sha256"].items()})
        for label, doc in baseline_docs
    ]
    baseline_identities = [
        {
            "label": label,
            "version": doc.get("version") or (label if VERSION_RE.fullmatch(label) else None),
            "portableContentRelease": doc.get("portableContentRelease"),
            "guideRelease": doc.get("guideRelease"),
            "upstreamContentManifestSha": doc.get("upstreamContentManifestSha"),
            "packagerSha": doc.get("packagerSha"),
        }
        for label, doc in baseline_docs
    ]
    changed_files, removed_files = compute_cumulative_update_diff(index, baselines)

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = out_zip.with_suffix(".zip.tmp")
    if tmp_zip.exists():
        tmp_zip.unlink()

    included_hashes: dict[str, str] = {}
    dist_resolved = dist_dir.resolve()
    try:
        with zipfile.ZipFile(tmp_zip, "w", allowZip64=True) as archive:
            for rel in changed_files:
                expected = index[rel]
                src = (dist_dir / rel).resolve()
                if not src.is_relative_to(dist_resolved) or not src.is_file():
                    raise ValueError(f"Missing or outside portable payload: {rel}")
                logical = rel.casefold()
                if logical == "dist" or logical.startswith("dist/") or "/dist/" in f"/{logical}/":
                    raise ValueError(f"Nested dist/ path forbidden in update archive: {rel}")
                if raw_game_asset(rel):
                    raise ValueError(f"Raw game resource in release receipt: {rel}")
                if logical.startswith("mods/") and not logical.startswith("mods/me3-0.13.0/"):
                    raise ValueError(f"Unapproved mod in release receipt: {rel}")
                if _is_update_excluded_rel(rel):
                    raise ValueError(f"Excluded user/runtime path leaked into update archive: {rel}")
                if logical == "witcherguide.me3" or logical.endswith("/witcherguide.me3"):
                    raise ValueError(f"Host-path witcherguide.me3 forbidden in update archive: {rel}")
                if logical == "witcherguide-mod.me3":
                    me3_text = src.read_text(encoding="utf-8", errors="strict")
                    if re.search(r"[A-Za-z]:[\\/]", me3_text):
                        raise ValueError(f"Host absolute path leaked in portable witcherguide-mod.me3: {rel}")
                    if "start_online = false" not in me3_text or 'path = "app/ground-guide/elden_ground_guide.dll"' not in me3_text:
                        raise ValueError(f"Invalid portable witcherguide-mod.me3 content: {rel}")
                if "/" not in logical and logical.endswith(".dll"):
                    raise ValueError(f"Top-level DLL forbidden in update archive root: {rel}")
                if "/__pycache__/" in f"/{logical}/" or logical.endswith((".pyc", ".pyo")):
                    raise ValueError(f"Python bytecode forbidden in update archive: {rel}")

                info = zipfile.ZipInfo.from_file(src, arcname=rel)
                info.compress_type = zipfile.ZIP_STORED if src.suffix.lower() in ALREADY_COMPRESSED else zipfile.ZIP_DEFLATED
                h = hashlib.sha256()
                with src.open("rb") as stream, archive.open(info, "w", force_zip64=True) as member:
                    for chunk in iter(lambda: stream.read(1 << 20), b""):
                        h.update(chunk)
                        member.write(chunk)
                if h.hexdigest() != expected:
                    raise ValueError(f"Payload changed after extraction: {rel}")
                included_hashes[rel] = expected

            release_meta_path = dist_dir / "release-meta.json"
            release_meta_sha = sha256_file(release_meta_path)
            archive.write(release_meta_path, "release-meta.json", compress_type=zipfile.ZIP_DEFLATED)
            compatible_labels = list(dict.fromkeys(label for label, _ in baselines))
            update_manifest = {
                "schemaVersion": 2,
                "minBaseVersion": compatible_labels[0],
                "compatibleBaselines": compatible_labels,
                "baselines": compatible_labels,
                "baselineIdentities": baseline_identities,
                "targetVersion": ver,
                "targetPortableContentRelease": meta.get("portableContentRelease"),
                "targetGuideRelease": meta.get("guideRelease"),
                "guideRelease": meta.get("guideRelease"),
                "upstreamContentManifestSha": meta.get("upstreamContentManifestSha"),
                "releaseMetaSha256": release_meta_sha,
                "excludedPaths": ["runtime/", "user-config.json"],
                "addedOrChangedCount": len(changed_files),
                "removedCount": len(removed_files),
                "files": included_hashes,
                "removedFiles": removed_files,
            }
            archive.writestr(
                "update-manifest.json",
                json.dumps(update_manifest, ensure_ascii=False, indent=2) + "\n",
                compress_type=zipfile.ZIP_DEFLATED,
            )
            archive.writestr(
                "Apply-Update.bat",
                render_apply_update_bat(),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            archive.writestr(
                "Apply-Update.ps1",
                b"\xef\xbb\xbf" + render_apply_update_ps1(ver).encode("utf-8"),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            archive.writestr(
                "Apply-Update-Cleanup.ps1",
                render_update_cleanup_ps1(ver, removed_files),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            readme_txt = (
                f"WitcherGuide Cumulative Update Package ({ver})\n"
                f"Supported baselines: {', '.join(compatible_labels)}\n"
                f"Changed/added files: {len(changed_files)} | Obsolete files to clean: {len(removed_files)}\n\n"
                "English:\n"
                "1. Close ELDEN RING completely. Once ELDEN RING is closed, Apply-Update.bat automatically closes the tray\n"
                "   Save Hotkeys manager (EldenSaveHotkeys.exe), HUD (GuideTestHud.exe), and other WitcherGuide companion tools.\n"
                "2. Option 1 (Recommended): Extract this ZIP into a temporary folder and double-click Apply-Update.bat\n"
                "   (auto-detects a sibling/parent WitcherGuide folder or prompts you to select it; preserves runtime/\n"
                "    and user-config.json, removes obsolete files, and verifies SHA-256 checksums before and after copying).\n"
                "3. Option 2 (Direct In-Place Overwrite): Extract this ZIP directly into your existing WitcherGuide/\n"
                "   folder (replace all files) and double-click Apply-Update.bat inside WitcherGuide/ to verify SHA-256.\n\n"
                "简体中文：\n"
                "1. 先完全关闭《艾尔登法环》。确认游戏已关闭后，Apply-Update.bat 会自动关闭后台托盘存档快捷键工具\n"
                "   （EldenSaveHotkeys.exe）、攻略 HUD（GuideTestHud.exe）及其他向导辅助进程，无需手动退出托盘。\n"
                "2. 方式一（推荐）：将本升级包解压到任意临时文件夹，双击运行 Apply-Update.bat（自动识别同级/上级\n"
                "   WitcherGuide 目录或弹窗选择；保留 runtime/ 与 user-config.json，覆盖前后校验 SHA-256）。\n"
                "3. 方式二（直接原地覆盖）：将本升级包直接解压覆盖到现有 WitcherGuide/ 根目录（全部替换），\n"
                "   然后双击目录内的 Apply-Update.bat 完成旧文件清理与 SHA-256 校验。\n"
            )
            archive.writestr("UPDATE-README.txt", readme_txt, compress_type=zipfile.ZIP_DEFLATED)
        verify_update_overlay(tmp_zip, meta, baselines)
        os.replace(tmp_zip, out_zip)
    finally:
        tmp_zip.unlink(missing_ok=True)

    digest = sha256_file(out_zip)
    sha_path = out_zip.with_name(out_zip.name + ".sha256")
    tmp_sha = out_zip.with_name(out_zip.name + ".sha256.tmp")
    try:
        tmp_sha.write_text(f"{digest} *{out_zip.name}\n", encoding="utf-8", newline="\n")
        os.replace(tmp_sha, sha_path)
    finally:
        tmp_sha.unlink(missing_ok=True)
    print(
        f"UPDATE_ZIP_OK path={out_zip} changed={len(changed_files)} removed={len(removed_files)} "
        f"bytes={out_zip.stat().st_size} sha256={digest}",
        flush=True,
    )
    return len(changed_files), len(removed_files), digest


def main():
    ap = argparse.ArgumentParser(description="Package copyright-clean PureGuide staging artifacts for GitHub & Nexus Mods.")
    ap.add_argument("--version", default=None, help="Normalized release version tag (required for --package-7z and --update-from, e.g. v0.2.3-alpha; default v1.0.0 for full staging).")
    ap.add_argument("--dist-dir", default=str(RELEASE_ROOT / "dist"))
    ap.add_argument("--publish-dir", default=str(RELEASE_ROOT / "publish"))
    ap.add_argument("--check-only",action="store_true",help="Validate dist and installer provenance without creating archives.")
    ap.add_argument("--package-7z", action="store_true", help="Build WitcherGuide-<version>.7z (+ .sha256) with top-level WitcherGuide/ (zero dist/ nesting) and exit.")
    ap.add_argument("--out-7z", default=None, help="Explicit output path for --package-7z (defaults to <publish-dir>/WitcherGuide-<version>.7z).")
    ap.add_argument("--update-from", action="append", default=None, help="Build a single cumulative WitcherGuide-Update-<version>.zip against one or more baseline versions/manifests/archives (repeatable or comma-separated, e.g. --update-from v0.2.0-alpha --update-from v0.2.1-alpha --update-from v0.2.2-alpha).")
    ap.add_argument("--out-update-zip", default=None, help="Explicit output path for --update-from (defaults to <publish-dir>/WitcherGuide-Update-<version>.zip).")
    args = ap.parse_args()

    dist_dir = Path(args.dist_dir).resolve()
    publish_dir = Path(args.publish_dir).resolve()
    installer_bin_dir = TOOLS_DIR / "installer" / "bin"
    publish_installer_dir = publish_dir / "installer"

    github_repo_dir = publish_dir / "github-repo"
    github_assets_dir = publish_dir / "github-assets"
    nexus_dir = publish_dir / "nexus"

    if args.check_only:
        check_dist(dist_dir)
        print("PUBLISH_INPUTS_OK")
        return
    version = validate_release_version(args.version) if args.version is not None or args.package_7z or args.update_from else "v1.0.0"
    route_receipt.check_version(dist_dir, version)
    if args.package_7z or args.update_from:
        if args.package_7z:
            out_7z = resolve_portable_7z_path(publish_dir, args.version, args.out_7z)
            _, digest = build_portable_7z(dist_dir, out_7z)
            route_receipt.archive(RELEASE_ROOT, dist_dir, version, out_7z, digest, kind="7z")
        if args.update_from:
            specs: list[str] = []
            for raw_item in args.update_from:
                for part in raw_item.split(","):
                    part = part.strip()
                    if part:
                        specs.append(part)
            if not specs:
                raise ValueError("--update-from requires at least one non-empty baseline version or manifest path")
            ver = validate_release_version(args.version)
            out_zip = resolve_update_zip_path(publish_dir, ver, args.out_update_zip)
            _, _, digest = build_cumulative_update_zip(dist_dir, out_zip, ver, specs, publish_dir)
            route_receipt.archive(RELEASE_ROOT, dist_dir, ver, out_zip, digest, kind="update")
            print("UPGRADE_PROOF_PENDING verify_route_upgrade.py must verify each baseline before distribution",flush=True)
        return
    check_dist(dist_dir)
    ready=json.loads((dist_dir/"app/data/guides/content-release.json").read_bytes())["ready"]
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
    full_zip = publish_dir / "nexus" / pure_zip_name
    route_receipt.archive(RELEASE_ROOT, dist_dir, version, full_zip, sha256_file(full_zip), kind="zip")
    print(f"PACKAGE_FOR_PUBLISH_OK root={publish_dir}",flush=True)

if __name__ == "__main__":
    main()
