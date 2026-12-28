"""Build a zero-script, zero-bundled-runtime minimal Core zip for Nexus / ME3 launch.

- Strictly 0 .cmd / .ps1 / .bat / .vbs / .msi / .pdb / nested archives.
- Strictly 0 bundled .NET / Python / ME3 runtimes.
- Strictly 0 MemoryProbe.exe (telemetry is published in-process by elden_ground_guide.dll).
- Launches directly via Mod Engine 3 (`me3 launch --profile gracetrail.me3`).
- Reads GuideTestHud.{exe,dll,deps.json,runtimeconfig.json}, app/navigation/*.py,
  app/ernav/tools/*.py, app/data/guides/*, and elden-ring-kb/areas/*.json from a
  clean verified release dist tree (v0.3.0-alpha), plus the rebuilt elden_ground_guide.dll.
- Runs a strict static security, script-pattern, and privacy audit after building.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile

FORBIDDEN_EXTS = {
    ".cmd", ".ps1", ".bat", ".vbs", ".msi", ".pdb",
    ".zip", ".7z", ".rar", ".tar", ".gz", ".xz",
    ".sl2", ".co2",
}
FORBIDDEN_TOP_PREFIXES = ("app/dotnet/", "app/python313/", "mods/me3")

# Patterns checked across all script/text/config files inside the generated archive.
# Note: Python navigation code legitimately has identifiers like `allow_curated_bypass`;
# we check strictly for PowerShell/dropper/downloader/auto-installer patterns!
RISK_PATTERNS = [
    ("Invoke-Expression", re.compile(r"\bInvoke-Expression\b", re.I)),
    ("iex_cmd", re.compile(r"(?:^|[;\s|])iex(?:\s|$)", re.I)),
    ("char_concat", re.compile(r"\[string\]\s*\[char\]", re.I)),
    ("ExecutionPolicy", re.compile(r"ExecutionPolicy", re.I)),
    ("PS_Bypass", re.compile(r"-ExecutionPolicy\s+Bypass", re.I)),
    ("Invoke-WebRequest", re.compile(r"\bInvoke-WebRequest\b", re.I)),
    ("Invoke-RestMethod", re.compile(r"\bInvoke-RestMethod\b", re.I)),
    ("winget_install", re.compile(r"\bwinget\b", re.I)),
    ("GRACETRAIL_SELF", re.compile(r"GRACETRAIL_SELF", re.I)),
]
STEAM64_RE = re.compile(rb"76561(?:19|20)\d{10}")
USER_PATH_RE = re.compile(rb"[A-Za-z]:(?:\\+|/+)Users(?:\\+|/+)[^/\\\"\r\n']+")

def redact_user_paths(raw: bytes) -> tuple[bytes, bool]:
    """Redact local developer profile paths in packaged JSON/text metadata."""
    new = USER_PATH_RE.sub(b"<USER_DIR>", raw)
    return new, (new != raw)

GRACETRAIL_ME3 = """\
# GraceTrail (赐福引路) — Minimal Offline Mod Engine 3 (ME3) Profile (v0.3.0-alpha)
#
# Launch directly via Mod Engine 3:
#   - Official me3 installer: double-click `gracetrail.me3`
#   - Portable me3 (CLI):     me3 launch --profile gracetrail.me3
#
# Co-exist with other mods: copy the two `[[natives]]` lines below into your own
# `.me3` profile (adjust `path` to point to `app/ground-guide/elden_ground_guide.dll`).
#
# Strictly offline single-player ONLY (start_online = false, EAC disabled).

profileVersion = "v1"
start_online = false
disable_arxan = true
debug_properties = {}

[[supports]]
game = "eldenring"

# GraceTrail 3D ground path + in-process telemetry + auto-launch sibling GuideTestHud.exe
[[natives]]
path = "app/ground-guide/elden_ground_guide.dll"
"""

README_EN = """\
# GraceTrail v0.3.0-alpha (ELDEN RING Companion — Offline Single-Player)

Minimal, **zero-script**, **zero-auto-download** release package designed for direct **Mod Engine 3 (me3)** launch.

- **Download / Manager Compatibility**: **Manual download** is recommended. Compatible with **ME3 Manager** (import `gracetrail.me3` after merging both archives). **Vortex / MO2** can download the files, but default extensions will **not** automatically merge the two split archives (`Core.zip` + `Data.7z`), register the `.me3` profile, or install `.NET 10` / `Python` packages — use an ME3 extension or merge manually.

## Security & Privacy Declaration
- **Strictly offline single-player only** (`start_online = false`, EAC disabled). Never use online.
- **Zero installer / wrapper scripts**: contains **0 `.cmd`**, **0 `.ps1`**, **0 `.bat`** files.
- **Zero auto-download / zero bundled runtimes / zero telemetry**: does not call `winget`, `pip`, GitHub API, or any external server. All pathfinding and telemetry stay strictly local (in-process named pipe between `elden_ground_guide.dll` and `GuideTestHud.exe`).
- **Only 3 binaries**: `elden_ground_guide.dll`, `GuideTestHud.exe`, and `GuideTestHud.dll`. No `.pdb`, no nested archives.
- **No copyrighted game assets** are included (`Data.7z` contains pure baked navigation tables derived offline).

## Prerequisites (Install Manually from Official Sources)
1. **7-Zip** (to extract `GraceTrail-2.0-Data.7z`): https://www.7-zip.org/download.html
2. **Mod Engine 3 (`me3`)**: https://github.com/garyttierney/me3/releases
3. **.NET 10 Desktop Runtime (x64)**: https://dotnet.microsoft.com/en-us/download/dotnet/10.0
4. **Python 3.11–3.13 (x64)**: https://www.python.org/downloads/windows/
   Then install the 3 required Python packages once (in PowerShell or Command Prompt):
   ```text
   pip install numpy scipy zstandard
   ```
   (Or run `pip install -r app/navigation/requirements.txt` from the extracted GraceTrail folder. Versions: `numpy>=2.0`, `scipy>=1.13`, `zstandard>=0.22`.)

## Installation (Manual Download Recommended)
1. Extract **`GraceTrail-0.3.0-alpha-Core.zip`** and **`GraceTrail-2.0-Data.7z`** into the **same folder** (so `app/data/navmesh`, `app/ernav/data`, `app/data/guides`, `app/navigation`, `app/hud-bin`, `app/ground-guide`, and `gracetrail.me3` merge under one root).
   - **Data compatibility**: `GraceTrail-2.0-Data.7z` (pure data, unchanged) is directly compatible with `v0.3.0-alpha`.
2. Verify Steam **ELDEN RING** version **`2.7.2.0`** (compatible `2.7.1.0`).

## How to Launch (Directly via ME3)
- **Recommended (official `me3` installer)**: simply **double-click `gracetrail.me3`**.
- **Portable `me3` fallback (CLI)**:
  ```text
  me3 launch --profile gracetrail.me3
  ```
- Or merge the two `[[natives]]` lines from `gracetrail.me3` into your existing `.me3` profile / ME3 Manager setup (adjusting `path` if the profile lives in another folder).
- Once the game loads, `elden_ground_guide.dll` automatically starts the sibling `app/hud-bin/GuideTestHud.exe` HUD (using your system `.NET 10 Desktop Runtime` and system `Python 3.11–3.13`). You may also launch `app/hud-bin/GuideTestHud.exe` manually if preferred.

## Notes
- This is an **alpha public test build**. All 5,630 steps are completable, though route order is continuously refined based on player feedback. Story-only mode and heavy manual-skipping remain less tested.
- License: see `LICENSE`.
"""

README_ZH = """\
# GraceTrail（赐福引路）v0.3.0-alpha — 纯净离线精简版

本包为**零脚本、零自动下载、直接走 Mod Engine 3（me3）启动**的精简版。

- **下载与管理器兼容说明**：推荐 **Manual download（手动下载）**。直接兼容 **ME3 Manager**（合并两个包后导入 `gracetrail.me3`）。**Vortex / MO2** 仅可作为下载辅助，默认扩展**不会**自动合并两个分包（`Core.zip` + `Data.7z`）、配置 `.me3` 或安装 `.NET 10` / `Python` 依赖——需配合 ME3 扩展或手动合并。

## 安全与隐私声明
- **仅限单机离线游玩**（`start_online = false`，不开启 EAC），严禁用于官方联机。
- **零安装/启动脚本**：包内含 **0 个 `.cmd`**、**0 个 `.ps1`**、**0 个 `.bat`**。
- **零自动下载 / 零捆绑运行时 / 零联网遥测**：不会调用 `winget`、`pip`、GitHub API 或任何外部服务器；导航计算与遥测完全在本机完成（`elden_ground_guide.dll` 与 `GuideTestHud.exe` 通过本机命名管道通信）。
- **仅 3 个二进制文件**：`elden_ground_guide.dll`、`GuideTestHud.exe`、`GuideTestHud.dll`（无 `.pdb`、无嵌套压缩包）。
- **不含游戏原始版权资源**（`Data.7z` 为纯离线烘焙导航数据）。

## 前置依赖（请自行从官方下载安装）
1. **7-Zip**（用于解压 `Data.7z`）：https://www.7-zip.org/download.html
2. **Mod Engine 3 (`me3`)**：https://github.com/garyttierney/me3/releases
3. **.NET 10 Desktop Runtime (x64)**：https://dotnet.microsoft.com/en-us/download/dotnet/10.0
4. **Python 3.11–3.13 (x64)**：https://www.python.org/downloads/windows/
   安装完 Python 后在终端手动执行一次依赖安装：
   ```text
   pip install numpy scipy zstandard
   ```
   （或在解压后的根目录执行 `pip install -r app/navigation/requirements.txt`；版本要求 `numpy>=2.0`、`scipy>=1.13`、`zstandard>=0.22`。）

## 安装方式（推荐手动下载解压）
1. 将 **`GraceTrail-0.3.0-alpha-Core.zip`** 与 **`GraceTrail-2.0-Data.7z`** 解压到**同一个根目录**，让 `app/` 目录合并（`app/data/navmesh`、`app/ernav/data`、`app/data/guides`、`app/navigation`、`app/hud-bin`、`app/ground-guide`、`gracetrail.me3` 在同一层）。
   - `GraceTrail-2.0-Data.7z`（纯数据，已通过 Nexus 扫描）可直接与 `v0.3.0-alpha` 配合使用，无需重下。
2. 适用 Steam 版《艾尔登法环》**`2.7.2.0`**（兼容 `2.7.1.0`）。

## 启动方式（直接用 me3 启动）
- **推荐（官方 `me3` 安装版）**：直接**双击 `gracetrail.me3`** 启动。
- **便携版 `me3` 兜底（命令行）**：
  ```text
  me3 launch --profile gracetrail.me3
  ```
- 若与其他 Mod 共存，直接将 `gracetrail.me3` 里的两行 `[[natives]]` 合并进你自己的 `.me3` 配置（按实际路径调整 `path`）。
- 进游戏加载 `elden_ground_guide.dll` 后会自动拉起同级 `app/hud-bin/GuideTestHud.exe`（自动使用你系统安装的 `.NET 10 Desktop Runtime` 与 `Python 3.11–3.13`）；也可手动双击 `app/hud-bin/GuideTestHud.exe`。

## 说明
- 当前为 **Alpha 公开测试版**；100% 收集可达但路线仍在持续优化，纯剧情模式与大量跳过暂未充分测试。
- 许可协议见 `LICENSE`。
"""

REQ_TXT = """\
# Required Python packages for GraceTrail offline pathfinding (Python 3.11-3.13 x64)
numpy>=2.0
scipy>=1.13
zstandard>=0.22
"""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def is_junk(path: Path) -> bool:
    low = path.name.lower()
    if any(t in low for t in (".bak", ".prev", ".running.", ".dev-wrong", ".tmp", ".reset-")):
        return True
    if low in ("thumbs.db", "desktop.ini"):
        return True
    if "__pycache__" in path.parts or low.endswith((".pyc", ".pyo")):
        return True
    return False


def add_file(zf: zipfile.ZipFile, src: Path, arc: str, added: list[str]) -> None:
    arc = arc.replace("\\", "/")
    low = arc.lower()
    if Path(arc).suffix.lower() in FORBIDDEN_EXTS:
        raise RuntimeError(f"Forbidden extension in minimal Core zip: {arc}")
    if any(low.startswith(p) for p in FORBIDDEN_TOP_PREFIXES):
        raise RuntimeError(f"Forbidden bundled runtime path: {arc}")
    zf.write(src, arc)
    added.append(arc)


def build_and_audit(dist_dir: Path, gg_dll: Path, out_zip: Path, version: str, ngp_dir: Path | None = None) -> dict:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    if out_zip.exists():
        out_zip.unlink()

    added: list[str] = []
    version_meta = {
        "product": "GraceTrail",
        "version": version,
        "dataSchemaVersion": 1,
        "minDataSchemaVersion": 1,
    }
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        def put_text(arc: str, text: str) -> None:
            zf.writestr(arc, text.replace("\r\n", "\n").encode("utf-8"))
            added.append(arc)

        put_text("gracetrail-version.json", json.dumps(version_meta, ensure_ascii=False, indent=2) + "\n")
        put_text("gracetrail.me3", GRACETRAIL_ME3)
        put_text("README.md", README_EN)
        put_text("README.zh-CN.md", README_ZH)
        put_text("app/navigation/requirements.txt", REQ_TXT)

        lic = dist_dir / "LICENSE"
        if lic.is_file():
            add_file(zf, lic, "LICENSE", added)

        feat = dist_dir / "manifest/features-and-mods.json"
        if feat.is_file():
            add_file(zf, feat, "manifest/features-and-mods.json", added)

        # Native DLL (rebuilt with conditional DOTNET_ROOT guard)
        add_file(zf, gg_dll, "app/ground-guide/elden_ground_guide.dll", added)
        ngp_base = ngp_dir if ngp_dir is not None else (dist_dir / "app/ground-guide/ngp-randomizer")
        for rf in ("collectibles-classified.json", "conversion-rules.json"):
            src = ngp_base / rf
            if not src.is_file():
                raise FileNotFoundError(f"Missing required ngp-randomizer file: {src}")
            add_file(zf, src, f"app/ground-guide/ngp-randomizer/{rf}", added)

        # Minimal HUD binaries (no MemoryProbe.exe, no .pdb)
        for hf in (
            "GuideTestHud.exe",
            "GuideTestHud.dll",
            "GuideTestHud.deps.json",
            "GuideTestHud.runtimeconfig.json",
            "launch_detached_hud.py",
        ):
            src = dist_dir / "app/hud-bin" / hf
            if not src.is_file():
                raise FileNotFoundError(f"Missing required HUD file: {src}")
            add_file(zf, src, f"app/hud-bin/{hf}", added)

        # Pure-text navigation Python files
        nav_dir = dist_dir / "app/navigation"
        for p in sorted(nav_dir.rglob("*.py")):
            if not is_junk(p):
                add_file(zf, p, f"app/navigation/{p.relative_to(nav_dir).as_posix()}", added)

        et_dir = dist_dir / "app/ernav/tools"
        if et_dir.is_dir():
            for p in sorted(et_dir.rglob("*.py")):
                if not is_junk(p):
                    add_file(zf, p, f"app/ernav/tools/{p.relative_to(et_dir).as_posix()}", added)

        # Guide JSONs (strictly excluding navmesh/ and backups).
        # Redact local developer profile paths in provenance strings and keep
        # app/data/guides/content-release.json hashes consistent inside the ZIP.
        data_dir = dist_dir / "app/data"
        redacted_hashes: dict[str, str] = {}
        deferred_cr: tuple[Path, str] | None = None
        for p in sorted(data_dir.rglob("*")):
            if not p.is_file() or is_junk(p):
                continue
            rel = p.relative_to(data_dir)
            if rel.parts and rel.parts[0].lower() == "navmesh":
                continue
            arc = f"app/data/{rel.as_posix()}"
            if arc == "app/data/guides/content-release.json":
                deferred_cr = (p, arc)
                continue
            if p.suffix.lower() in {".json", ".txt", ".md"}:
                raw = p.read_bytes()
                clean, changed = redact_user_paths(raw)
                if changed:
                    # Validate redacted JSON stays parseable
                    if p.suffix.lower() == ".json":
                        json.loads(clean.decode("utf-8-sig"))
                    zf.writestr(arc, clean)
                    added.append(arc)
                    redacted_hashes[f"data/{rel.as_posix()}"] = hashlib.sha256(clean).hexdigest()
                    continue
            add_file(zf, p, arc, added)

        if deferred_cr is not None:
            cr_path, cr_arc = deferred_cr
            cr_doc = json.loads(cr_path.read_text("utf-8-sig"))
            for rel_key, new_sha in redacted_hashes.items():
                if isinstance(cr_doc.get("files"), dict) and rel_key in cr_doc["files"]:
                    cr_doc["files"][rel_key] = new_sha
            cr_bytes = (json.dumps(cr_doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            cr_bytes, _ = redact_user_paths(cr_bytes)
            zf.writestr(cr_arc, cr_bytes)
            added.append(cr_arc)

        kb_dir = dist_dir / "elden-ring-kb/areas"
        if kb_dir.is_dir():
            for p in sorted(kb_dir.glob("*.json")):
                if not is_junk(p):
                    add_file(zf, p, f"elden-ring-kb/areas/{p.name}", added)

    # Strict audit on the finished ZIP
    ext_violations = []
    risk_hits = []
    privacy_hits = []
    dlls = []
    exes = []
    with zipfile.ZipFile(out_zip) as zf:
        for name in zf.namelist():
            sfx = Path(name).suffix.lower()
            if sfx in FORBIDDEN_EXTS:
                ext_violations.append(name)
            if sfx == ".dll":
                dlls.append(name)
            if sfx == ".exe":
                exes.append(name)
            if sfx in {".py", ".json", ".me3", ".md", ".txt", ".cmd", ".ps1", ".bat"}:
                raw = zf.read(name)
                if STEAM64_RE.search(raw):
                    privacy_hits.append(f"steam64:{name}")
                if USER_PATH_RE.search(raw):
                    privacy_hits.append(f"userpath:{name}")
                if name not in ("README.md", "README.zh-CN.md"):
                    txt = raw.decode("utf-8", errors="replace")
                    for label, rx in RISK_PATTERNS:
                        for i, line in enumerate(txt.splitlines(), 1):
                            if rx.search(line):
                                risk_hits.append(f"{label}:{name}:{i}:{line.strip()[:100]}")

    report = {
        "archive": str(out_zip),
        "version": version,
        "bytes": out_zip.stat().st_size,
        "sha256": sha256_file(out_zip),
        "fileCount": len(added),
        "dlls": sorted(dlls),
        "exes": sorted(exes),
        "dllSha256": {
            "elden_ground_guide.dll": sha256_file(gg_dll),
            "GuideTestHud.dll": sha256_file(dist_dir / "app/hud-bin/GuideTestHud.dll"),
            "GuideTestHud.exe": sha256_file(dist_dir / "app/hud-bin/GuideTestHud.exe"),
        },
        "extViolations": ext_violations,
        "riskHits": risk_hits,
        "privacyHits": privacy_hits,
        "redactedFiles": sorted(redacted_hashes.keys()),
        "cmdCount": sum(1 for n in added if n.lower().endswith(".cmd")),
        "ps1Count": sum(1 for n in added if n.lower().endswith(".ps1")),
        "batCount": sum(1 for n in added if n.lower().endswith(".bat")),
        "pdbCount": sum(1 for n in added if n.lower().endswith(".pdb")),
        "nestedArchives": 0,
        "bundledRuntimes": 0,
    }
    out_rep = out_zip.with_suffix(".audit.json")
    out_rep.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if ext_violations or risk_hits or privacy_hits or len(dlls) != 2 or len(exes) != 1:
        raise SystemExit(f"AUDIT FAILED: ext={len(ext_violations)} risk={len(risk_hits)} priv={len(privacy_hits)} dlls={dlls} exes={exes}")
    print("MINIMAL_CORE_AUDIT_OK")
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist-dir", type=Path, required=True)
    ap.add_argument("--gg-dll", type=Path, required=True)
    ap.add_argument("--ngp-dir", type=Path, default=None)
    ap.add_argument("--out-zip", type=Path, required=True)
    ap.add_argument("--version", default="0.3.0-alpha")
    args = ap.parse_args()
    build_and_audit(args.dist_dir, args.gg_dll, args.out_zip, args.version, ngp_dir=args.ngp_dir)


if __name__ == "__main__":
    main()
