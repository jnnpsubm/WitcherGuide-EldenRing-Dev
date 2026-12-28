"""Build lightweight incremental hotfix ZIPs against a frozen release baseline manifest.

Usage:
  1. Freeze baseline manifest snapshot (e.g. release v0.1.0):
     python -B -X utf8 make_hotfix.py --save-baseline manifest/baselines/v0.1.0-release-meta.json

  2. Build incremental hotfix ZIP containing ONLY changed/added files (typically 1-5 MiB):
     python -B -X utf8 make_hotfix.py --baseline manifest/baselines/v0.1.0-release-meta.json \
       --hotfix-id v0.1.0-hf1 --out publish/WitcherGuide-hotfix-v0.1.0-hf1.zip

  3. Self-test:
     python -B -X utf8 make_hotfix.py --self-test
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import pathlib
import shutil
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from portable_payload import check_name, check_stream, raw_game_asset
import package_for_publish as package
import route_receipt

RELEASE_ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_DIST = RELEASE_ROOT / "dist"


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_meta(path: pathlib.Path) -> dict:
    doc = json.loads(path.read_bytes())
    if not isinstance(doc.get("sha256"), dict):
        raise ValueError(f"Missing sha256 inventory in {path}")
    return doc


def compute_delta(baseline_meta: dict, current_meta: dict) -> tuple[list[str], list[str], list[str]]:
    base_map: dict[str, str] = baseline_meta["sha256"]
    cur_map: dict[str, str] = current_meta["sha256"]
    added = sorted(k for k in cur_map if k not in base_map)
    changed = sorted(k for k in cur_map if k in base_map and cur_map[k].lower() != base_map[k].lower())
    removed = sorted(k for k in base_map if k not in cur_map)
    return added, changed, removed


def build_hotfix_zip(
    baseline_path: pathlib.Path,
    dist_dir: pathlib.Path,
    out_zip: pathlib.Path,
    hotfix_id: str,
    notes: str = "",
    force_include: list[str] | None = None,
) -> dict:
    base_meta = load_meta(baseline_path)
    cur_meta_path = dist_dir / "release-meta.json"
    route_receipt.check_label(hotfix_id)
    cur_meta, _ = package.check_dist(dist_dir)
    added, changed, removed = compute_delta(base_meta, cur_meta)
    obsolete = [rel for rel in removed if rel.replace("\\", "/").casefold().startswith(
        ("app/navigation/", "app/ernav/", "app/data/", "app/python313/"))]
    if obsolete:
        raise ValueError(f"Overlay hotfix would leave obsolete route files. Use --update-from: {obsolete[:3]}")
    forced = sorted({p.replace("\\", "/").lstrip("/") for p in (force_include or []) if p.strip()})
    include_rels = sorted(set(added + changed + forced))
    if "release-meta.json" not in include_rels:
        include_rels.append("release-meta.json")

    file_records: dict[str, dict] = {}
    total_raw_bytes = 0
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = out_zip.with_suffix(".zip.tmp")

    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for rel in include_rels:
                rel_posix = package._normalize_rel_path(rel)
                if rel_posix != "release-meta.json" and rel_posix not in cur_meta["sha256"]:
                    raise ValueError(f"Hotfix file not tracked in release-meta.json: {rel_posix}")
                if raw_game_asset(rel_posix) or "/__pycache__/" in f"/{rel_posix}" or rel_posix.lower().endswith((".pyc", ".pyo")):
                    raise ValueError(f"Forbidden file in hotfix: {rel_posix}")
                check_name(rel_posix)
                src = dist_dir / rel_posix
                if not src.is_file():
                    raise FileNotFoundError(f"Hotfix file missing in dist/: {rel_posix}")
                with src.open("rb") as fh:
                    check_stream(fh)
                digest = sha256_file(src)
                expected = cur_meta["sha256"].get(rel_posix)
                if rel_posix == "release-meta.json":
                    if load_meta(src) != cur_meta:
                        raise ValueError("Portable metadata changed during hotfix packaging")
                elif digest.lower() != expected.lower():
                    raise ValueError(f"SHA256 mismatch vs release-meta.json for {rel_posix}")
                sz = src.stat().st_size
                total_raw_bytes += sz
                file_records[rel_posix] = {"sha256": digest, "bytes": sz}
                zf.write(src, f"WitcherGuide/{rel_posix}")

            manifest = {
                "schemaVersion": 1,
                "hotfixId": hotfix_id,
                "createdAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "author": "鱼店音乐人 / Floundering Musician",
                "baselineGuideRelease": base_meta.get("guideRelease"),
                "baselineReleaseSha256": base_meta.get("releaseSha256"),
                "targetGuideRelease": cur_meta.get("guideRelease"),
                "targetReleaseSha256": cur_meta.get("releaseSha256"),
                "notes": notes,
                "counts": {
                    "added": len(added),
                    "changed": len(changed),
                    "removed": len(removed),
                    "packagedFiles": len(file_records),
                },
                "added": added,
                "changed": changed,
                "forceIncluded": forced,
                "removed": removed,
                "files": file_records,
            }
            zf.writestr("WitcherGuide/HOTFIX-MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
            readme = (
                f"WitcherGuide Hotfix: {hotfix_id}\n"
                f"Author / 作者: 鱼店音乐人 / Floundering Musician\n"
                f"Baseline / 基线: {base_meta.get('guideRelease')} ({base_meta.get('releaseSha256')})\n"
                f"Target / 目标:   {cur_meta.get('guideRelease')} ({cur_meta.get('releaseSha256')})\n"
                f"Files / 包含文件: {len(file_records)} (added={len(added)}, changed={len(changed)}, removed={len(removed)})\n\n"
                "安装说明 (中文):\n"
                "  1. 先关闭正在运行的《艾尔登法环》与向导 HUD；\n"
                "  2. 将本压缩包内的 WitcherGuide\\ 文件夹直接解压覆盖到你的安装目录（例如 D:\\WitcherGuide\\）；\n"
                "  3. 重新双击 WitcherGuide.exe 启动即可。\n\n"
                "How to Apply (English):\n"
                "  1. Close Elden Ring and WitcherGuide HUD if running;\n"
                "  2. Extract the WitcherGuide\\ folder from this ZIP over your existing install directory;\n"
                "  3. Launch WitcherGuide.exe as usual.\n"
            )
            if removed:
                readme += "\nRemoved files (optional cleanup / 已移除文件):\n" + "".join(f"  - {r}\n" for r in removed)
            zf.writestr("WitcherGuide/APPLY-HOTFIX.txt", readme)

        with zipfile.ZipFile(tmp_zip) as verify:
            for rel, info in file_records.items():
                with verify.open(f"WitcherGuide/{rel}") as payload:
                    if hashlib.file_digest(payload, "sha256").hexdigest() != info["sha256"]:
                        raise ValueError(f"Hotfix payload changed during packaging: {rel}")
        tmp_zip.replace(out_zip)
    finally:
        tmp_zip.unlink(missing_ok=True)

    zip_sha = sha256_file(out_zip)
    zip_bytes = out_zip.stat().st_size
    sha_path = pathlib.Path(f"{out_zip}.sha256")
    tmp_sha = pathlib.Path(f"{out_zip}.sha256.tmp")
    try:
        tmp_sha.write_text(f"{zip_sha} *{out_zip.name}\n", encoding="utf-8")
        tmp_sha.replace(sha_path)
    finally:
        tmp_sha.unlink(missing_ok=True)
    route_receipt.archive(RELEASE_ROOT, dist_dir, hotfix_id, out_zip, zip_sha, kind="hotfix")
    return {
        "ok": True,
        "hotfixId": hotfix_id,
        "outZip": str(out_zip),
        "sha256File": str(sha_path),
        "zipBytes": zip_bytes,
        "zipSha256": zip_sha,
        "rawBytes": total_raw_bytes,
        "added": len(added),
        "changed": len(changed),
        "removed": len(removed),
        "packagedFiles": len(file_records),
    }


def run_self_test() -> int:
    # This fixture exercises the delta writer only. test_route_receipt also
    # runs the public entry point with real sealed and tampered distributions.
    from unittest.mock import patch
    with patch.object(package, "check_dist", side_effect=lambda d: (load_meta(d / "release-meta.json"), {})), \
            patch.object(route_receipt, "archive"):
        return _self_test_delta()


def _self_test_delta() -> int:
    with tempfile.TemporaryDirectory(prefix="wg-hotfix-selftest-") as td:
        root = pathlib.Path(td)
        dist = root / "dist"
        (dist / "app/ground-guide").mkdir(parents=True)
        (dist / "app/hud-bin").mkdir(parents=True)
        f1 = dist / "app/ground-guide/elden_ground_guide.dll"
        f2 = dist / "app/hud-bin/GuideTestHud.dll"
        f3 = dist / "app/hud-bin/new_helper.txt"
        f1.write_bytes(b"DLL_V2_PAYLOAD")
        f2.write_bytes(b"HUD_SAME_PAYLOAD")
        f3.write_text("added file\n", encoding="utf-8")

        base_meta = {
            "guideRelease": "release-v0.1.0",
            "releaseSha256": "a" * 64,
            "sha256": {
                "app/ground-guide/elden_ground_guide.dll": hashlib.sha256(b"DLL_V1_PAYLOAD").hexdigest(),
                "app/hud-bin/GuideTestHud.dll": sha256_file(f2),
                "app/hud-bin/obsolete.txt": "0" * 64,
            },
        }
        cur_meta = {
            "guideRelease": "release-v0.1.0-hf1",
            "releaseSha256": "b" * 64,
            "sha256": {
                "app/ground-guide/elden_ground_guide.dll": sha256_file(f1),
                "app/hud-bin/GuideTestHud.dll": sha256_file(f2),
                "app/hud-bin/new_helper.txt": sha256_file(f3),
            },
        }
        base_p = root / "baseline.json"
        base_p.write_text(json.dumps(base_meta), encoding="utf-8")
        (dist / "release-meta.json").write_text(json.dumps(cur_meta), encoding="utf-8")

        out_zip = root / "hotfix.zip"
        res = build_hotfix_zip(base_p, dist, out_zip, "v0.1.0-hf1", notes="self-test")
        assert res["added"] == 1 and res["changed"] == 1 and res["removed"] == 1
        assert res["packagedFiles"] == 3  # 1 added + 1 changed + release-meta.json
        sha_p = pathlib.Path(res["sha256File"])
        assert sha_p.is_file() and sha_p.read_text(encoding="utf-8").strip() == f"{res['zipSha256']} *hotfix.zip"
        with zipfile.ZipFile(out_zip, "r") as zf:
            names = set(zf.namelist())
            assert "WitcherGuide/app/ground-guide/elden_ground_guide.dll" in names
            assert "WitcherGuide/app/hud-bin/new_helper.txt" in names
            assert "WitcherGuide/app/hud-bin/GuideTestHud.dll" not in names  # unchanged omitted!
            assert "WitcherGuide/HOTFIX-MANIFEST.json" in names
            assert "WitcherGuide/APPLY-HOTFIX.txt" in names
            mf = json.loads(zf.read("WitcherGuide/HOTFIX-MANIFEST.json"))
            assert mf["removed"] == ["app/hud-bin/obsolete.txt"]
        out_zip2 = root / "hotfix-forced.zip"
        res2 = build_hotfix_zip(base_p, dist, out_zip2, "v0.1.0-hf1", notes="self-test-forced", force_include=["app/hud-bin/GuideTestHud.dll"])
        assert res2["packagedFiles"] == 4
        with zipfile.ZipFile(out_zip2, "r") as zf:
            assert "WitcherGuide/app/hud-bin/GuideTestHud.dll" in set(zf.namelist())
            mf2 = json.loads(zf.read("WitcherGuide/HOTFIX-MANIFEST.json"))
            assert mf2["forceIncluded"] == ["app/hud-bin/GuideTestHud.dll"]
        # Untracked --include file must be rejected
        untracked = dist / "app/hud-bin/untracked.txt"
        untracked.write_text("rogue\n", encoding="utf-8")
        try:
            build_hotfix_zip(base_p, dist, root / "hotfix-bad.zip", "v0.1.0-hf1", force_include=["app/hud-bin/untracked.txt"])
            raise AssertionError("Expected untracked --include to fail")
        except ValueError as exc:
            assert "not tracked" in str(exc)
    print("MAKE_HOTFIX_SELF_TEST_OK")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Create lightweight WitcherGuide hotfix ZIPs against a frozen baseline.")
    ap.add_argument("--dist", type=pathlib.Path, default=DEFAULT_DIST, help="Current dist/ directory.")
    ap.add_argument("--save-baseline", type=pathlib.Path, help="Snapshot dist/release-meta.json to this baseline path.")
    ap.add_argument("--baseline", type=pathlib.Path, help="Frozen baseline release-meta.json to diff against.")
    ap.add_argument("--hotfix-id", default="", help="Hotfix identifier (e.g. v0.1.0-hf1).")
    ap.add_argument("--notes", default="", help="Optional release notes recorded in HOTFIX-MANIFEST.json.")
    ap.add_argument("--include", action="append", default=[], help="Extra relative path inside dist/ to force-include even if unchanged vs baseline.")
    ap.add_argument("--out", type=pathlib.Path, help="Output ZIP path.")
    ap.add_argument("--self-test", action="store_true", help="Run built-in unit self-test.")
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()

    if args.save_baseline:
        src = args.dist / "release-meta.json"
        package.check_dist(args.dist)
        args.save_baseline.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, args.save_baseline)
        print(f"BASELINE_SAVED -> {args.save_baseline} (sha256={sha256_file(args.save_baseline)[:16]})")
        return 0

    if not args.baseline:
        ap.error("--baseline is required unless --save-baseline or --self-test is specified")
    hf_id = args.hotfix_id or datetime.datetime.now().strftime("hf-%Y%m%d-%H%M")
    out_zip = args.out or (RELEASE_ROOT / "publish" / f"WitcherGuide-hotfix-{hf_id}.zip")
    res = build_hotfix_zip(args.baseline, args.dist, out_zip, hf_id, notes=args.notes, force_include=args.include)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
