"""Extract a clean, green portable WitcherGuide (女巫的指引) release bundle from games/elden-ring.

Excludes dev-only directories (work/, feedback/, compiled-graphs/, *.pdb, *.bak, *.pending)
so the portable distribution stays compact, auditable, and strictly reproducible.
Default cadence: every 3 days (or on-demand).
"""
import argparse
import datetime
import hashlib
import json
import pathlib
import re
import shutil
import struct
import sys
import tempfile
import os
import uuid
import zipfile
import contextlib
import subprocess
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from portable_payload import additional_files, raw_game_asset, finish_runtime, scan, verify_features, verify_route_worker, verify_library, verify_hud_self_test, write_portable_me3_profile
from portable_hud import build as build_portable_hud, build_hotkeys
from installer.build_installer import verify_installer_build
import route_receipt

RELEASE_ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = RELEASE_ROOT.parents[1]
DEV_ER_ROOT = WORKSPACE_ROOT / "games" / "elden-ring"
DIST_ROOT = RELEASE_ROOT / "dist"
MANIFEST_PATH = RELEASE_ROOT / "manifest" / "features-and-mods.json"

EXCLUDE_SUFFIXES = {".pdb", ".bak", ".pending", ".tmp", ".log", ".jsonl", ".sl2", ".co2"}
EXCLUDE_DIR_NAMES = {
    "compiled-graphs",
    "navigation-collision-cache",
    "__pycache__",
    "obj",
    "backups",
    "feedback",
    "save-backup-before-test",
    "vanish-events",
    "recordings",
    "yt_dlp",
}
EXCLUDE_EXACT_NAMES = {
    "icons-audit.json",
    "moonveil-pose-audit.json",
    "reserve-audit.json",
    "ngp-icons-preview.png",
}
STEAM64_RE = re.compile(r"76561(?:19|20)\d{10}")

def other_mod(rel):
    key = rel.replace(chr(92),"/").casefold()
    return key.startswith("mods/") and not key.startswith("mods/me3-0.13.0/")


# Exact source -> relative destination mapping inside dist/
# Strictly core WitcherGuide components + required open-source ME3 offline loader only (zero other mods).
COPY_RULES = [
    # Core first-party binaries & data
    ("outputs/elden-guide-lab/hud-bin", "app/hud-bin"),
    ("outputs/elden-guide-lab/memory-bin", "app/memory-bin"),
    ("outputs/elden-guide-lab/navigation", "app/navigation"),
    ("outputs/elden-guide-lab/data/guides", "app/data/guides"),
    ("outputs/elden-ring-kb/areas/fort-haight.json", "elden-ring-kb/areas/fort-haight.json"),
    ("outputs/elden-ring-kb/areas/mistwood-ruins.json", "elden-ring-kb/areas/mistwood-ruins.json"),
    ("outputs/elden-guide-lab/data/detection-catalog.json", "app/data/detection-catalog.json"),
    ("outputs/elden-guide-lab/data/feedback-categories.json", "app/data/feedback-categories.json"),
    # Start the portable dynamic watch window from the certified base list.
    ("outputs/elden-guide-lab/data/base-live-flag-ids.json", "app/data/live-flag-ids.json"),
    ("outputs/elden-ground-guide/bin-v45/elden_ground_guide.dll", "app/ground-guide/elden_ground_guide.dll"),
    # The renderer uses its own procedural textures when the local game r8 files are absent.
    ("outputs/elden-save-hotkeys/bin", "app/save-hotkeys"),
    ("outputs/elden-save-hotkeys/data", "app/save-hotkeys/data"),
    # Loader members come from the verified, previously distributed ME3 receipt.
]


PY_TRIM_PKGS_COMMON = ("pip", "setuptools", "_distutils_hack", "distutils-precedence.pth", "wheel", "typer")
PY_TRIM_PKGS_NON_SOULSTRUCT = ("soulstruct", "pygments", "rich", "markdown_it", "mdurl", "colorama", "wcwidth")
PY_TRIM_SUFFIXES = (".whl", ".pyc", ".pyo", ".pyi", ".pxd", ".h", ".c", ".f", ".a", ".lib", ".pdb")


def should_skip_python_slim(path: pathlib.Path, *, keep_soulstruct: bool = False) -> bool:
    low_parts = [p.lower() for p in path.parts]
    if "tests" in low_parts or "test" in low_parts or "__pycache__" in low_parts:
        return True
    if path.suffix.lower() in PY_TRIM_SUFFIXES:
        return True
    if "site-packages" in low_parts:
        sp_idx = low_parts.index("site-packages")
        if sp_idx + 1 < len(low_parts):
            top = low_parts[sp_idx + 1]
            if any(top == p or top.startswith(p + "-") for p in PY_TRIM_PKGS_COMMON):
                return True
            if not keep_soulstruct and any(top == p or top.startswith(p + "-") or top.startswith(p + "_") for p in PY_TRIM_PKGS_NON_SOULSTRUCT):
                return True
    return False


def should_skip(path: pathlib.Path, dst_rel_root: str = "") -> bool:
    name_low = path.name.lower()
    if raw_game_asset(path) or (dst_rel_root=="app/data/guides" and name_low.endswith("source-snapshot.html")):
        return True
    if any(part.lower() in EXCLUDE_DIR_NAMES or part.lower().startswith("yt_dlp") for part in path.parts):
        return True
    if path.suffix.lower() in EXCLUDE_SUFFIXES:
        return True
    if dst_rel_root == "app/python313" and path.suffix.lower() == ".whl":
        return True
    if dst_rel_root == "app/python313" and os.environ.get("WG_SLIM_MODE", "none") != "none":
        if should_skip_python_slim(path, keep_soulstruct=(os.environ.get("WG_SLIM_MODE") == "hybrid_a")):
            return True
    if dst_rel_root == "app/data/guides" and name_low == "door-interaction-policy.json":
        # Select one upstream-certified copy below, preferring the active policy.
        return True
    if name_low in EXCLUDE_EXACT_NAMES:
        return True
    if any(s in name_low for s in (".bak-", ".failed-rollback-", ".before-", ".prev-", ".old-", ".rolledback-", ".sl2.", ".co2.")):
        return True
    if dst_rel_root == "app/navigation" and name_low.startswith("test_") and name_low.endswith(".py"):
        return True
    return False


def iter_files(src: pathlib.Path, dst_rel_root: str = ""):
    if src.is_file():
        if not should_skip(src, dst_rel_root):
            yield src, pathlib.Path(src.name)
        return
    for p in sorted(src.rglob("*")):
        if p.is_file() and not should_skip(p, dst_rel_root):
            yield p, p.relative_to(src)


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def packager_sha():
    h=hashlib.sha256()
    for rel in ("tools/extract_release.py","tools/portable_payload.py","tools/route_receipt.py","tools/portable_hud.py","tools/launch_detached_hud.py","tools/PortableFeatures.cs",
                "tools/PortableFeedback.cs","tools/PortableHudPosition.cs","tools/PortableI18n.cs","tools/build_en_i18n.py","tools/PortableSaveSelection.cs",
                "Configure-WitcherGuide.ps1","Launch-WitcherGuide.ps1","GuideRuntime.ps1",
                "Clear-Cache.ps1","README.md","README.zh-CN.md","manifest/features-and-mods.json"):
        h.update(rel.encode())
        h.update((RELEASE_ROOT/rel).read_bytes())
    for path in sorted((RELEASE_ROOT/"tools/installer").rglob("*")):
        if path.suffix.lower() in {".py",".csproj",".cs"} and not {"obj","bin","__pycache__"}.intersection(path.parts):
            h.update(path.relative_to(RELEASE_ROOT).as_posix().encode())
            h.update(path.read_bytes())
    return h.hexdigest()


def portable_content_stamp(stage,stamped,recipe,ready,lite_mode=False,release_version=None):
    source=json.loads(stamped)
    app=stage/"app"
    files={}
    for rel in source["files"]:
        path=app/rel
        if not path.resolve().is_relative_to(app.resolve()):
            raise ValueError("Upstream release key leaves the portable app directory")
        if path.is_file():
            files[rel]=sha256_file(path)
        elif rel.endswith(".json") and ((app / (rel[:-5] + ".nvmb")).is_file() or (app / (rel + ".zst")).is_file()):
            cand = (app / (rel[:-5] + ".nvmb")) if (app / (rel[:-5] + ".nvmb")).is_file() else (app / (rel + ".zst"))
            files[cand.relative_to(app).as_posix()] = sha256_file(cand)
        elif lite_mode and re.fullmatch(r"data/navmesh/m\d{2}_\d{2}_\d{2}_\d{2}(?:_[A-Za-z0-9_-]+)?\.json",rel):
            continue  # The lite installer derives these files on the player's machine.
        elif not (rel.startswith(("hud/","memory/","shared/","navigation/test_")) or path.suffix.lower()==".pdb"):
            raise ValueError(f"Certified runtime file missing from portable release: {rel}")
    for f in (app/"navigation").glob("*.py"):
        files[f.relative_to(app).as_posix()]=sha256_file(f)
    doc=dict(at=source.get("at"),name=source["name"]+"-portable-"+recipe[:10],files=files,ready=ready,upstreamReady=source.get("ready"),
             upstreamName=source["name"],upstreamManifestSha=hashlib.sha256(stamped).hexdigest())
    if release_version:
        doc["releaseVersion"] = release_version
    # Keep the portable provenance check without shipping absolute developer paths from externalAssets.
    public_stamp={key:source[key] for key in ("name","at","ready","files") if key in source}
    doc["routeIsolation"]=public_stamp["routeIsolation"]=route_receipt.proof_from(source)
    public_stamp["upstreamManifestSha"]=doc["upstreamManifestSha"]
    (stage/"manifest/upstream-content-release.json").write_text(json.dumps(public_stamp,indent=2),encoding="utf8")
    (app/"data/guides/content-release.json").write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding="utf8")
    return doc


def portable_in_use(target_dist):
    script=("Get-CimInstance Win32_Process -Filter \"Name='GuideTestHud.exe' OR Name='EldenSaveHotkeys.exe'\" "
            "| ForEach-Object {$_.ExecutablePath}")
    p=subprocess.run(["powershell","-NoProfile","-NonInteractive","-Command",
                      "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"+script],
                     capture_output=True,encoding="utf8",check=True)
    return any(pathlib.Path(s.strip()).is_relative_to(target_dist) for s in p.stdout.splitlines() if s.strip())


def extract(cleanup):
    ap = argparse.ArgumentParser(description="Extract green portable WitcherGuide release bundle.")
    ap.add_argument("--dry-run", action="store_true", help="Inventory and size report without copying files.")
    ap.add_argument("--include-python", action="store_true", help="Also bundle embedded Python 3.13 (~45 MB) into dist/app/python313.")
    ap.add_argument("--lite-game-derived", action="store_true", help="Exclude pre-baked meshes; include zero-Oodle local game-derived nav builder.")
    ap.add_argument("--slim-mode", choices=("none", "plan_b", "hybrid_a"), default="plan_b", help="Track C portable slimming mode (plan_b: <=2.99 GiB self-contained 813 .nvmb; hybrid_a: <=2.79 GiB with lazy OW .nvm).")
    ap.add_argument("--package-lite-exe", action="store_true", help="Build single-file SFX WitcherGuide-Lite-Setup.exe (with WGLITE01 ZIP trailer).")
    ap.add_argument("--lite-exe-out", default=str(WORKSPACE_ROOT / "publish/group-beta/WitcherGuide-Lite-Setup.exe"), help="Output path for single-file lite installer EXE.")
    ap.add_argument("--runtime-seed", type=pathlib.Path, default=DIST_ROOT, help="Previous certified dist providing ME3 and the independently certified door policy.")
    ap.add_argument("--release-version", default=None, help="Optional public release version tag (e.g. v0.2.7-alpha) stamped into release-meta.json and portable content-release.json.")
    args = ap.parse_args()
    release_version = (args.release_version or "").strip() or None

    lite_mode = bool(args.lite_game_derived)
    if args.package_lite_exe and (lite_mode or not args.include_python) and not args.dry_run:
        raise ValueError("The lite image lacks replayable geometry. Use --include-python with a full portable image for release.")
    os.environ["WG_SLIM_MODE"] = "none" if lite_mode else args.slim_mode
    target_dist = (RELEASE_ROOT / "dist-lite") if lite_mode else DIST_ROOT
    rules = list(COPY_RULES)
    if args.include_python:
        rules.append(("work/offline-nav-tools/python313", "app/python313"))

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    lab = DEV_ER_ROOT / "outputs/elden-guide-lab"
    release_path = lab / "data/guides/content-release.json"
    stamped = release_path.read_bytes()
    recipe = packager_sha()
    certified = json.loads(stamped)
    seed = args.runtime_seed.resolve()
    seed_hashes = json.loads((seed / "release-meta.json").read_bytes())["sha256"]
    policy_key = "data/guides/door-interaction-policy.json"
    policy_rel = "app/" + policy_key
    policy_src = lab / policy_key
    if not policy_src.is_file() or sha256_file(policy_src) != certified["files"][policy_key]:
        if seed_hashes.get(policy_rel) != certified["files"][policy_key]:
            raise ValueError("No matching certified door policy in the active release or portable seed")
        policy_src = seed / policy_rel
    missing = []
    planned = []
    total_bytes = 0

    for src_rel, dst_rel in rules:
        src = DEV_ER_ROOT / src_rel
        if not src.exists():
            missing.append(src_rel)
            continue
        if src.is_file():
            if not should_skip(src, dst_rel):
                sz = src.stat().st_size
                total_bytes += sz
                planned.append((src, target_dist / dst_rel, sz))
        else:
            for f, rel in iter_files(src, dst_rel):
                sz = f.stat().st_size
                total_bytes += sz
                planned.append((f, target_dist / dst_rel / rel, sz))

    detached_helper = RELEASE_ROOT / "tools" / "launch_detached_hud.py"
    if not detached_helper.is_file():
        missing.append("tools/launch_detached_hud.py")
    else:
        dh_sz = detached_helper.stat().st_size
        total_bytes += dh_sz
        planned.append((detached_helper, target_dist / "app/hud-bin/launch_detached_hud.py", dh_sz))

    if lite_mode:
        lite_tools = ("local_nav_builder.py", "erlib_lite", "ernav_lite_meta", "erx_lite", "navgrid_lite")
        for tool_rel in lite_tools:
            src = RELEASE_ROOT / "tools" / tool_rel
            if not src.exists():
                missing.append(f"tools/{tool_rel}")
                continue
            dst_rel = f"app/tools/{tool_rel}"
            if src.is_file():
                sz = src.stat().st_size
                total_bytes += sz
                planned.append((src, target_dist / dst_rel, sz))
            else:
                for f, rel in iter_files(src, dst_rel):
                    sz = f.stat().st_size
                    total_bytes += sz
                    planned.append((f, target_dist / dst_rel / rel, sz))

    loader_members=sorted(n for n in seed_hashes if n.startswith("mods/me3-0.13.0/"))
    for required in ("bin/me3.exe","bin/me3_mod_host.dll","LICENSE-MIT","LICENSE-APACHE"):
        if "mods/me3-0.13.0/"+required not in loader_members:
            raise ValueError("Previous release lacks the licensed ME3 loader")
    seed_inputs=[(seed/n,pathlib.Path(n)) for n in loader_members]
    seed_inputs.append((policy_src, pathlib.Path(policy_rel)))
    gate_path = str(DEV_ER_ROOT / "claude/tools")
    sys.path.insert(0, gate_path)
    cleanup.callback(sys.path.remove, gate_path)
    from route_identity import check_packaging, field_passages
    passages = field_passages(DEV_ER_ROOT)
    for src, rel in [*seed_inputs,*additional_files(WORKSPACE_ROOT, lab, lite_mode=lite_mode, field_passages=passages)]:
        size = src.stat().st_size
        planned.append((src, target_dist / rel, size))
        total_bytes += size

    # Privacy & hygiene fail-fast guard: never allow personal save files, Steam64 IDs, or excluded other mods in dist/
    privacy_violations = [
        str(src) for src, _, _ in planned
        if src.suffix.lower() in {".sl2", ".co2"} or STEAM64_RE.search(str(src))
    ]
    if privacy_violations:
        print("PRIVACY_GUARD_FAILED:", privacy_violations[:5], file=sys.stderr)
        return 2
    forbidden_mod_hits = [
        dst.relative_to(target_dist).as_posix()
        for _, dst, _ in planned
        if other_mod(dst.relative_to(target_dist).as_posix())
    ]
    if forbidden_mod_hits:
        print("FORBIDDEN_MOD_GUARD_FAILED:", forbidden_mod_hits[:5], file=sys.stderr)
        return 3
    if [c.get("id") for c in manifest.get("categories",[])]!=["guide_core"] or any(item.get("category") != "guide_core" for item in manifest.get("items", [])):
        print("MANIFEST_NON_CORE_MOD_GUARD_FAILED", file=sys.stderr)
        return 4

    print(f"Product: {manifest['productName']} ({manifest['game']} {manifest['supportedSteamBuilds'][0]['version']})")
    print(f"Matched rules: {len(rules) - len(missing)}/{len(rules)}, files: {len(planned)}, size: {total_bytes / (1024 * 1024):.2f} MB")
    print("Other mods bundled: 0 (core guide + required ME3 only)")
    if missing:
        raise FileNotFoundError(f"Required source paths missing: {missing}")

    if args.dry_run:
        print("DRY_RUN_OK")
        return 0

    if not DEV_ER_ROOT.resolve().is_relative_to(pathlib.Path("D:/WorkerHub")):
        raise ValueError("Run extraction and portable replay on worker under D:/WorkerHub. Use --dry-run for local inventory.")
    verify_installer_build()
    private=RELEASE_ROOT/".s"
    private.mkdir(parents=True,exist_ok=True)
    stage = pathlib.Path(cleanup.enter_context(tempfile.TemporaryDirectory(
        dir=private,prefix="d",ignore_cleanup_errors=True)))
    rollback_dirs = sorted((DEV_ER_ROOT / "work/releases").glob("*rollback"),key=lambda p:p.stat().st_mtime,reverse=True)
    backups = [root for folder in rollback_dirs for root in (folder/"outputs/elden-guide-lab",folder) if root.is_dir()]
    matching_backups = [b for b in backups if (b/"data/guides/content-release.json").is_file()
                        and (b/"data/guides/content-release.json").read_bytes()==stamped]
    def released_source(src):
        if src.is_relative_to(seed):
            if src.relative_to(seed).as_posix() not in seed_hashes:
                raise ValueError(f"Portable seed member absent from receipt: {src.relative_to(seed)}")
            return src
        if not src.is_relative_to(lab):
            return src
        key=src.relative_to(lab).as_posix()
        expected=certified["files"].get(key)
        candidates=[b/key for b in matching_backups]+[src]
        if expected:
            candidates += [b/key for b in backups]
        for candidate in candidates:
            if candidate.is_file() and (not expected or sha256_file(candidate)==expected):
                return candidate
        raise ValueError(f"Published source unavailable during staging: {key}")

    # Check before packaging or transforming any files. An old release
    # summary for a different planner must not authorize this candidate.
    verified = check_packaging(DEV_ER_ROOT, certified, released_source)

    file_hashes = {}
    for src, dst, _ in planned:
        rel = dst.relative_to(target_dist)
        out = stage / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(released_source(src), out)
        expected = None
        if src.is_relative_to(seed):
            expected=seed_hashes[src.relative_to(seed).as_posix()]
        elif src.is_relative_to(lab):
            expected=certified["files"].get(src.relative_to(lab).as_posix())
        if expected and sha256_file(out).lower() != expected.lower():
            raise ValueError(f"Source changed during extraction: {rel.as_posix()}")


    # Copy top-level portable entry scripts & docs into dist/
    top_files = ["README.md", "README.zh-CN.md", "LICENSE", "Configure-WitcherGuide.ps1", "Launch-WitcherGuide.ps1", "Clear-Cache.ps1", "GuideRuntime.ps1"]
    if lite_mode:
        top_files.append("Initialize-WitcherGuideNav.ps1")
    for top in top_files:
        src_top = RELEASE_ROOT / top
        if src_top.is_file():
            shutil.copy2(src_top, stage / top)
    installer_bin = RELEASE_ROOT / "tools" / "installer" / "bin"
    for exe_name in ("WitcherGuide.exe", "WitcherGuide-Settings.exe", "Uninstall-WitcherGuide.exe"):
        exe_src = installer_bin / exe_name
        if exe_src.is_file():
            shutil.copy2(exe_src, stage / exe_name)
    write_portable_me3_profile(stage)
    # Strip internal developer ticket assignments from portable feedback-categories.json
    # so only public schemaVersion + categories (with labelEn/templateEn) ship in dist/.
    fb_cats_path = stage / "app" / "data" / "feedback-categories.json"
    if fb_cats_path.is_file():
        fb_cats_doc = json.loads(fb_cats_path.read_text(encoding="utf-8-sig"))
        if isinstance(fb_cats_doc, dict) and fb_cats_doc.get("assignments"):
            fb_cats_doc["assignments"] = {}
            fb_cats_path.write_text(
                json.dumps(fb_cats_doc, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
    (stage / "manifest").mkdir(exist_ok=True)
    shutil.copy2(MANIFEST_PATH, stage / "manifest" / "features-and-mods.json")
    (stage / "runtime" / "cache").mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hud-src-",dir=private) as folder:
        snapshot=pathlib.Path(folder)
        route_receipt.snapshot_hud(DEV_ER_ROOT,snapshot,released_source,verified["hud"])
        build_portable_hud(snapshot, RELEASE_ROOT, stage / "app/hud-bin")
    build_hotkeys(DEV_ER_ROOT, RELEASE_ROOT, stage / "app/save-hotkeys")
    finish_runtime(stage, lab, lite_mode=lite_mode, slim_mode=args.slim_mode, certified_files=certified.get("files") or {})
    portable_stamp = portable_content_stamp(stage, stamped, recipe, verify_library(stage), lite_mode, release_version=release_version)
    verify_features(stage)
    verify_route_worker(stage, lite_mode=lite_mode)
    verify_hud_self_test(stage, lab)
    # Purge any __pycache__ / *.pyc created during staging imports or verification runs (Opus 18:22 QA P1)
    for pyc_dir in sorted(stage.rglob("__pycache__"), reverse=True):
        if pyc_dir.is_dir():
            shutil.rmtree(pyc_dir, ignore_errors=True)
    for pyc_file in list(stage.rglob("*.pyc")) + list(stage.rglob("*.pyo")):
        if pyc_file.is_file():
            pyc_file.unlink(missing_ok=True)
    leftover_pyc = [p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.name == "__pycache__" or p.suffix.lower() in {".pyc", ".pyo"}]
    if leftover_pyc:
        raise ValueError(f"Residual Python bytecode forbidden in portable bundle: {leftover_pyc[:5]}")
    payload_bytes = 0
    for f in stage.rglob("*"):
        if f.is_file():
            rel_posix = f.relative_to(stage).as_posix()
            if raw_game_asset(rel_posix):
                raise ValueError(f"Copyrighted binary forbidden in bundle: {rel_posix}")
            if other_mod(rel_posix):
                raise ValueError(f"Excluded third-party/other mod forbidden in bundle: {rel_posix}")
            if lite_mode and (
                "/blocks/" in rel_posix
                or rel_posix.endswith(("/links.npz", "/links.elkz"))
                or re.fullmatch(r"app/data/navmesh/m\d\d_\d\d_\d\d_\d\d.*\.(?:json|nvmb)", rel_posix)
            ):
                raise ValueError(f"Pre-baked/excluded file forbidden in lite bundle: {rel_posix}")
            file_hashes[rel_posix] = sha256_file(f)
            payload_bytes += f.stat().st_size
    if any(file_hashes.get("app/"+rel)!=expected for rel,expected in portable_stamp["files"].items()):
        raise ValueError("Portable HUD hot-reload manifest failed readback")
    witnesses = None
    if args.include_python and not lite_mode:
        summary, approvals, known_defects, witnesses = route_receipt.verified_evidence(DEV_ER_ROOT, verified, stage)
    else:
        print("DEVELOPMENT_ONLY: missing embedded Python or baked geometry. Not eligible for packaging.",flush=True)

    capability_hashes={}
    for name,source_store in (("navblocks","navblocks-prod"),("navblocks-m61","navblocks-m61")):
        active=DEV_ER_ROOT/"ernav/data"/source_store/"capability.json"
        if name=="navblocks" and not active.is_file():
            active=DEV_ER_ROOT/"ernav/data/navblocks/capability.json"
        key=f"app/ernav/data/{name}/capability.json"
        expected=sha256_file(active)
        if expected!=file_hashes.get(key):
            raise ValueError(f"Packaged {name} mounted capabilities differ from active runtime")
        capability_hashes[name]=expected

    now = datetime.datetime.now(datetime.timezone.utc)
    meta = {
        "product": manifest["productName"],
        "extractedAt": now.isoformat(),
        "nextScheduledExtractAfter": (now + datetime.timedelta(days=manifest.get("releaseCadenceDays", 3))).isoformat(),
        "steamBuild": manifest["supportedSteamBuilds"][0],
        "guideRelease": certified["name"],
        "releaseSha256": portable_stamp["upstreamManifestSha"],
        "hudSelfTest": True,
        "areaChecklists": ["fort-haight","mistwood-ruins"],
        "packagerSha": recipe,
        "routeIsolation": portable_stamp["routeIsolation"],
        "portableRouteIsolation": witnesses,
        "movementCapabilitySha256": capability_hashes,
        "portableContentRelease": portable_stamp["name"],
        "upstreamContentManifestSha": portable_stamp["upstreamManifestSha"],
        "desktopRuntime": {p.name: sorted(v.name for v in p.iterdir() if v.is_dir())
                           for p in (stage/"app/dotnet/shared").iterdir() if p.is_dir()},
        "offlineOnly": True,
        "liteGameDerived": lite_mode,
        "eacBypassedByProject": True,
        "fileCount": len(file_hashes),
        "totalBytes": payload_bytes,
        "sha256": file_hashes,
    }
    if release_version:
        meta["version"] = release_version
    (stage / "release-meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    scan_cache=RELEASE_ROOT/"work/privacy-scan-cache.json"
    scanned=scan(stage,file_hashes,scan_cache)
    inventory=json.dumps(file_hashes,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf8")
    meta["privacyScan"]={"violations":0,"scannedFiles":scanned,"inventorySha256":hashlib.sha256(inventory).hexdigest(),
                         "checkerSha256":sha256_file(RELEASE_ROOT/"tools/portable_payload.py")}
    meta_path=stage/"release-meta.json"
    meta_path.write_text(json.dumps(meta,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    from portable_payload import check_stream
    with meta_path.open("rb") as stream:
        check_stream(stream)
    print("PRIVACY_GUARD_OK files=",scanned,"violations=0",flush=True)
    if release_path.read_bytes()!=stamped or packager_sha()!=recipe:
        raise ValueError("Guide or packaging inputs changed during extraction; retry with new revision")
    if witnesses:
        if verified != check_packaging(DEV_ER_ROOT, certified, released_source):
            raise ValueError("Protected route inputs changed while verifying the staged portable runtime")
        route_receipt.seal(RELEASE_ROOT, stage, summary, approvals, known_defects)
        route_receipt.verify_dist(RELEASE_ROOT, stage, meta, certified)
    if portable_in_use(target_dist):
        print("Portable installation is in use; verified distribution swap deferred.")
        return 75

    if target_dist.exists():
        history = RELEASE_ROOT/".h"
        history.mkdir(parents=True,exist_ok=True)
        old = history/(target_dist.name+"-"+uuid.uuid4().hex[:8])
        target_dist.replace(old)
        try:
            stage.replace(target_dist)
        except BaseException:
            old.replace(target_dist)
            raise
    else:
        stage.replace(target_dist)

    print(f"EXTRACT_OK -> {target_dist} ({len(file_hashes)} payload files, {payload_bytes / (1024 * 1024):.2f} MiB)")

    if args.package_lite_exe:
        route_receipt.verify_dist(RELEASE_ROOT, target_dist, meta, certified)
        setup_stub = next(
            (p for p in (
                RELEASE_ROOT / "publish" / "installer" / "WitcherGuide-Setup.exe",
                installer_bin / "WitcherGuide-Setup.exe",
                installer_bin / "WitcherGuideSetup.exe",
            ) if p.is_file()),
            None,
        )
        if setup_stub is None:
            raise FileNotFoundError(f"Setup stub missing (build installer first): {RELEASE_ROOT / 'publish/installer/WitcherGuide-Setup.exe'}")
        out_exe = pathlib.Path(args.lite_exe_out)
        out_exe.parent.mkdir(parents=True, exist_ok=True)
        zip_tmp = out_exe.with_suffix(".payload.zip")
        with zipfile.ZipFile(zip_tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for rel in sorted([*file_hashes,"release-meta.json"]):
                zf.write(target_dist/rel, rel)
        stub_bytes = setup_stub.read_bytes()
        offset = len(stub_bytes)
        length = zip_tmp.stat().st_size
        tmp_exe = out_exe.with_suffix(".exe.tmp")
        with tmp_exe.open("wb") as fh:
            fh.write(stub_bytes)
            with zip_tmp.open("rb") as zf_in:
                shutil.copyfileobj(zf_in, fh, 1024 * 1024)
            fh.write(b"WGLITE01" + struct.pack("<qq", offset, length))
        zip_tmp.unlink(missing_ok=True)
        tmp_exe.replace(out_exe)
        route_receipt.archive(RELEASE_ROOT, target_dist, release_version or verified["run"],
                              out_exe, sha256_file(out_exe), kind="sfx")
        exe_mb = out_exe.stat().st_size / (1024 * 1024)
        print(f"LITE_EXE_OK -> {out_exe} ({exe_mb:.2f} MiB, raw={payload_bytes / (1024 * 1024):.2f} MiB, zip={length / (1024 * 1024):.2f} MiB)")
    return 0


def main():
    with contextlib.ExitStack() as cleanup:
        return extract(cleanup)


if __name__ == "__main__":
    import msvcrt
    (RELEASE_ROOT/"runtime").mkdir(exist_ok=True)
    with (RELEASE_ROOT/"runtime/extract.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            print("Portable release extraction is already running.")
            raise SystemExit(75)
        raise SystemExit(main())
