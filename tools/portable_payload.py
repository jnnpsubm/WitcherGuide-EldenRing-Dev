"""Assemble the portable navigation inputs and check the staged distribution."""
import hashlib
import gzip
import json
import math
from pathlib import Path
import re
import shutil
import os
import subprocess
import sys
import tempfile
import zipfile

STEAM = re.compile(rb"76561(?:19|20)[0-9]{10}")
WIDE = re.compile(b"7\x006\x005\x006\x001\x00(?:1\x009|2\x000)\x00(?:[0-9]\x00){10}")
WIDE_BE = re.compile(b"\x007\x006\x005\x006\x001(?:\x001\x009|\x002\x000)(?:\x00[0-9]){10}")
SAVE = re.compile(r"\.(?:sl2|co2)(?:$|\.)",re.I)
ABS_WIN_PATH_RE = re.compile(r"[A-Za-z]:[\\/]")

PORTABLE_ME3_PROFILE_NAME = "witcherguide-mod.me3"
PORTABLE_ME3_PROFILE_TEXT = (
    "# WitcherGuide for ELDEN RING (女巫的指引) — Portable Mod Engine 3 (ME3) Profile\n"
    "#\n"
    "# [English]\n"
    "# Dual-mode launch & Mod Manager support (Standalone / ME3 Manager / Vortex / MO2):\n"
    "#   1. Standalone 1-click launch: run WitcherGuide.exe directly (starts HUD + offline game).\n"
    "#   2. External ME3 / ME3 Manager: run `me3 launch --profile witcherguide-mod.me3`\n"
    "#      (elden_ground_guide.dll automatically launches the sibling Guide HUD in-game).\n"
    "#   3. Co-exist with other mods (ME3 / Vortex / MO2): copy the two `[[natives]]` lines below\n"
    "#      into your own `.me3` profile (adjust `path` if your `.me3` is in another directory).\n"
    "#   * Offline single-player only (start_online = false, EAC disabled). Never play online.\n"
    "#\n"
    "# [简体中文]\n"
    "# 双模式启动与 Mod 管理器兼容说明（独立一键启动 / ME3 Manager / Vortex / MO2）：\n"
    "#   1. 独立一键启动：直接运行根目录 WitcherGuide.exe（自动拉起向导 HUD 并离线启动游戏）。\n"
    "#   2. 外部 ME3 / ME3 Manager：可直接执行 `me3 launch --profile witcherguide-mod.me3`\n"
    "#      （加载 elden_ground_guide.dll 后会在游戏内自动拉起同级向导 HUD，无需手动另开）。\n"
    "#   3. 与其他 Mod 共存（ME3 / Vortex / MO2）：将下方两行 `[[natives]]` 复制到你自己的 `.me3` 配置中\n"
    "#      （若你的 `.me3` 不在本目录，请将 `path` 改为指向本目录的 `app/ground-guide/elden_ground_guide.dll`）。\n"
    "#   * 仅限单机离线游玩（start_online = false，不开启反作弊系统 EAC），严禁用于官方联机。\n"
    "\n"
    'profileVersion = "v1"\n'
    "start_online = false\n"
    "disable_arxan = true\n"
    "debug_properties = {}\n"
    "\n"
    "[[supports]]\n"
    'game = "eldenring"\n'
    "\n"
    "# WitcherGuide 3D Ground Guidance + Auto-Launch Sibling Guide HUD\n"
    "[[natives]]\n"
    'path = "app/ground-guide/elden_ground_guide.dll"\n'
)


def write_portable_me3_profile(stage: Path) -> Path:
    """Write portable relative-path witcherguide-mod.me3 into the release root."""
    if ABS_WIN_PATH_RE.search(PORTABLE_ME3_PROFILE_TEXT):
        raise ValueError("Portable ME3 profile template unexpectedly contains an absolute Windows path")
    out = stage / PORTABLE_ME3_PROFILE_NAME
    out.write_text(PORTABLE_ME3_PROFILE_TEXT, encoding="utf-8", newline="\n")
    return out


def raw_game_asset(name):
    rel=str(name).replace(chr(92),"/").casefold()
    leaf=rel.split("/")[-1]
    return (leaf.endswith((".dcx",".bhd",".bdt",".msb",".emevd",".flver",".tpf"))
            or leaf=="regulation.bin" or leaf.startswith("oo2core_") and leaf.endswith(".dll")
            or "/grace-textures/" in "/"+rel)


def check_name(name):
    if raw_game_asset(name):
        raise ValueError("Raw game resource in portable payload: "+str(name))
    if SAVE.search(Path(name).name) or STEAM.search(name.encode()):
        raise ValueError("Privacy gate: a save or Steam64 identifier occurs in a packaged path")


def check_stream(stream):
    tail = b""
    while block := stream.read(1 << 20):
        buf = tail+block
        if STEAM.search(buf) or WIDE.search(buf) or WIDE_BE.search(buf):
            raise ValueError("Privacy gate: a Steam64 identifier occurs in packaged content")
        tail = buf[-40:]


def scan(root, hashes=None, cache_path=None):
    checker=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    cache=json.loads(cache_path.read_bytes()) if cache_path is not None and cache_path.is_file() else {}
    verified=set(cache.get("hashes",())) if cache.get("checker")==checker else set()
    n=0
    for p in root.rglob("*"):
        rel=p.relative_to(root)
        check_name(str(rel))
        if not p.is_file():
            continue
        n+=1
        sig=(hashes or {}).get(rel.as_posix())
        # Include container type: the same bytes under another suffix can require deeper inspection.
        token=p.suffix.lower()+":"+sig if sig else None
        if token and token in verified:
            continue
        with p.open("rb") as stream:
            check_stream(stream)
        if p.suffix.lower() in (".zip",".npz",".whl"):
            with zipfile.ZipFile(p) as z:
                for info in z.infolist():
                    check_name(info.filename)
                    with z.open(info) as stream:
                        check_stream(stream)
        if p.suffix.lower()==".gz":
            with gzip.open(p,"rb") as stream:
                check_stream(stream)
        if p.suffix.lower() in (".zst", ".eblk", ".ecmp", ".elkz", ".nvmb"):
            import io
            nav_dir = str(root / "app/navigation")
            if nav_dir not in sys.path:
                sys.path.insert(0, nav_dir)
            import slim_formats as _sf
            for chunk in _sf.iter_slim_decompressed_chunks(p):
                check_stream(io.BytesIO(chunk))
        if token:
            verified.add(token)
    if cache_path is not None:
        cache_path.parent.mkdir(parents=True,exist_ok=True)
        tmp=cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"checker":checker,"hashes":sorted(verified)}),encoding="utf8")
        os.replace(tmp,cache_path)
    return n


def desktop_runtime_files(lab):
    """Include the Windows x64 shared frameworks required by the actual guide apphosts."""
    exe=shutil.which("dotnet.exe")
    if not exe:
        raise FileNotFoundError("The build host's desktop runtime is missing")
    root=Path(exe).resolve().parent
    dest=Path("app/dotnet")
    cfg=json.loads((lab/"hud-bin/GuideTestHud.runtimeconfig.json").read_bytes())["runtimeOptions"]
    frameworks=cfg.get("frameworks") or [cfg["framework"]]
    homes=[]
    for framework in frameworks:
        name=framework["name"]
        if name not in ("Microsoft.NETCore.App","Microsoft.WindowsDesktop.App"):
            raise ValueError(f"Unrecognized player runtime: {name}")
        requested=tuple(map(int,framework["version"].split(".")))
        parent=root/"shared"/name
        choices=[(tuple(map(int,p.name.split("."))),p) for p in parent.iterdir()
                 if p.is_dir() and re.fullmatch(r"\d+\.\d+\.\d+",p.name)]
        installed=[p for version,p in sorted(choices) if version[:2]==requested[:2] and version>=requested]
        if not installed:
            raise ValueError(f"Missing compatible local runtime {name} {framework['version']}")
        homes.append(installed[-1])
    core=next(h for h in homes if h.parent.name=="Microsoft.NETCore.App")
    homes.append(root/"host/fxr"/core.name)
    for name in ("dotnet.exe","LICENSE.txt","ThirdPartyNotices.txt"):
        yield root/name,dest/name
    # Bilingual (zh/en) portable bundle: skip 11 non-zh/en WPF satellite locale folders (-14.62 MiB).
    skip_locales = {"cs", "de", "es", "fr", "it", "ja", "ko", "pl", "pt-br", "ru", "tr"}
    for home in homes:
        if not home.is_dir():
            raise FileNotFoundError(home)
        for f in sorted(home.rglob("*")):
            if f.is_file() and f.suffix.lower()!=".pdb" and f.parent.name.lower() not in skip_locales:
                yield f,dest/f.relative_to(root)


def runtime_env(app):
    home=str((app/"dotnet").resolve())
    return dict(os.environ,DOTNET_ROOT=home,DOTNET_ROOT_X64=home,DOTNET_MULTILEVEL_LOOKUP="0",
                DOTNET_NOLOGO="1",DOTNET_CLI_TELEMETRY_OPTOUT="1")


def additional_files(workspace,lab,lite_mode=False,*,field_passages):
    yield from desktop_runtime_files(lab)
    # Only documented navigation data consumed by the portable Python runtime.
    registry=lab/"data/guides/phase-navmesh.json"
    variants={v["cache"] for v in json.loads(registry.read_bytes()).get("variants",[])} if registry.is_file() else set()
    for f in (lab/"data/navmesh").glob("*.json"):
        is_block_mesh=bool(re.fullmatch(r"m\d\d_\d\d_\d\d_\d\d\.json",f.name) or f.name in variants)
        if lite_mode and is_block_mesh:
            continue
        if is_block_mesh or f.name in (
            "native-edge-setups.json","native-topology-decoded.json","native-traversal-catalogue.json",
            "surface-separations.json","source-manifest.json"):
            yield f,Path("app/data/navmesh")/f.name
    # regional-roads/ (286.42 MiB, 3,498 files) has 0/3,498 valid hits in dist/ because prepare_portable_router edits route_server.py.
    for sub in ("verified-links",):
        for f in (lab/"data/navmesh"/sub).glob("*.json"):
            yield f,Path("app/data/navmesh")/sub/f.name
    # Other HUD data are curated source catalogues. Runtime flags, slot state and
    # editor snapshots never enter this allowlist.
    for name in ("base-live-flag-ids","collection-policy","detector-source-index","feedback-categories",
                 "flag-labels","itemlot-detectors","location-notes","mappings","preparation-catalog",
                 "progression-policy","rules","shop-detectors","shop-stock-detectors","shop-stock-sources"):
        f=lab/"data"/(name+".json")
        if f.exists():
            yield f,Path("app/data")/f.name
    # Never borrow unverified tools, geometry or metadata from a previous dist.
    # These are precisely the stores covered by the worker's route identity.
    game_er_data=workspace/"games/elden-ring/ernav/data"
    package=Path("app/ernav")
    for rel in ("tools/audit_baked_dungeons.py","tools/dungeon_connections.py","tools/ernav/__init__.py",
                "tools/ernav/blocks.py","tools/ernav/blockroute.py","tools/ernav/dungeon_corridor.py",
                "tools/ernav/local_passages.py","tools/ernav/slim_formats.py"):
        local=workspace/"games/elden-ring/ernav"/rel
        yield local,package/rel
    yield game_er_data/"export/transitions.json",package/"data/export/transitions.json"
    transitions_m61=game_er_data/"export/transitions-m61.json"
    if transitions_m61.is_file():
        yield transitions_m61,package/"data/export/transitions-m61.json"
    cat_root=game_er_data/"imports/ernav-catalog"
    latest=max((d for d in cat_root.glob("v-*") if d.is_dir()),key=lambda d:d.stat().st_mtime)/"mechanisms.jsonl.gz"
    yield latest,package/"data"/latest.relative_to(game_er_data)
    cave=game_er_data/"navblocks-cave"
    for f in field_passages.glob("*.json"):
        yield f,package/"data/navblocks-cave/field-passages"/f.name
    m60_nb=game_er_data/"navblocks-prod"
    m61_nb=game_er_data/"navblocks-m61"
    for nb,dst_nb in (
        (cave,package/"data/navblocks-cave"),
        (m60_nb,package/"data/navblocks"),
        (m61_nb,package/"data/navblocks-m61"),
    ):
        if not (nb/"blocks").is_dir():
            raise FileNotFoundError(f"Missing active ERNav store: {nb}")
        if dst_nb.name=="navblocks-cave":
            ids=sorted(p.name for p in (nb/"blocks").glob("m*") if p.is_dir() and re.fullmatch(r"m\d\d_\d\d_\d\d_\d\d",p.name))
            if not ids:
                raise ValueError("Missing authenticated cave blocks")
        else:
            manifest=nb/"manifest.json"
            ids=json.loads(manifest.read_bytes())["blocks"]
            link_files=("summary.json","regions.json","vias.json") if lite_mode else ("links.npz","summary.json","regions.json","vias.json")
            if (nb/"links/foot-default/inter-block.json").is_file():
                link_files+=("inter-block.json",)
            cap=nb/"capability.json"
            if dst_nb.name=="navblocks" and not cap.is_file():
                cap=game_er_data/"navblocks/capability.json"
            if not cap.is_file():
                raise FileNotFoundError(f"Missing current {dst_nb.name} mounted capability profile")
            yield manifest,dst_nb/"manifest.json"
            yield cap,dst_nb/"capability.json"
            for s in link_files:
                lf=nb/"links/foot-default"/s
                yield lf,dst_nb/"links/foot-default"/s
            if dst_nb.name=="navblocks-m61":
                for name in ("transitions.json","native-evidence.json","native-source-sha.json"):
                    f=nb/name
                    if f.is_file():
                        yield f,dst_nb/name
        if lite_mode:
            continue
        for bid in ids:
            block=nb/"blocks"/bid
            blk_leaf = "block.json.gz" if (block/"block.json.gz").is_file() else "block.eblk"
            cm_leaf = "cellmap.bin.gz" if (block/"cellmap.bin.gz").is_file() else "cellmap.ecmp"
            for leaf in (blk_leaf, cm_leaf, "meta.json"):
                yield block/leaf,dst_nb/"blocks"/bid/leaf
            tf=nb/"torrent"/f"{bid}.npz"
            if tf.is_file():
                yield tf,dst_nb/"torrent"/f"{bid}.npz"


def prepare_portable_router(router):
    from portable_hud import replace_once
    raw = router.read_bytes()
    if b"\r\r\n" in raw:
        router.write_bytes(raw.replace(b"\r\r\n", b"\n"))
    replace_once(router,
                 " if result.get('state') in ('navmesh_disconnected','endpoint_off_navmesh') and not over():\n"
                 "  from collision_fallback import live as collision_fallback\n"
                 "  generated,proof=collision_fallback(req,ROOT)\n"
                 "  if generated is not None:\n"
                 "   generated['collisionRecovery']=proof\n"
                 "   return generated\n"
                 "  if proof.get('state') not in ('disabled','collision_scene_not_applicable'):\n"
                 "   result['collisionRecovery']=proof",
                 " if result.get('state') in ('navmesh_disconnected','endpoint_off_navmesh') and not over():\n"
                 "  if (ROOT/'generated-collision-scenes.json').is_file():\n"
                 "   from collision_fallback import live as collision_fallback\n"
                 "   generated,proof=collision_fallback(req,ROOT)\n"
                 "   if generated is not None:\n"
                 "    generated['collisionRecovery']=proof\n"
                 "    return generated\n"
                 "   if proof.get('state') not in ('disabled','collision_scene_not_applicable'):\n"
                 "    result['collisionRecovery']=proof\n"
                 "  else:\n"
                 "   result['collisionRecovery']={'state':'native_gap_unavailable'}")
    # The distributed meshes are pre-built. The source-project import worker and
    # scene rebaker depend on developer tools and raw geometry outside the package.
    replace_once(router,
                 " from cache_builder import CacheBuilder\n builder=CacheBuilder()\n if __import__('os').environ.get('AUTO_COLLISION_REFRESH','1')!='0':\n  from automatic_collision_links import CollisionRefresh\n  collision_refresher=CollisionRefresh(ROOT)\n",
                 "")
    replace_once(router,
                 "_rows=_lift_json(ROOT.parents[3]/'outputs/elden-guide-lab/data/guides/lift-links.json') or []",
                 "_rows=_lift_json(ROOT.parents[3]/'outputs/elden-guide-lab/data/guides/lift-links.json') or _lift_json(ROOT.parent/'guides/lift-links.json') or []")




def prepare_portable_lift_shafts(stage, lab):
    """Export dev-computed dynamic lift-shaft footprints and bind portable guide paths so
    portable routes match dev bit-for-bit on dynamic lift barriers (e.g. state/lift/b)
    without shipping raw work/navigation-collision-cache assets.
    """
    from portable_hud import replace_once
    import importlib.util

    dev_root = lab.parents[1]
    ls_src = lab / "navigation" / "lift_shafts.py"
    ll_path = lab / "data/guides/lift-links.json"
    footprints = {}
    if ls_src.is_file() and ll_path.is_file():
        spec = importlib.util.spec_from_file_location("_dev_lift_shafts", ls_src)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        links = json.loads(ll_path.read_bytes()).get("links", [])
        for link in links:
            if link.get("fromMap") == link.get("toMap") and link.get("platformEntity"):
                fp = mod.footprint(dev_root, link)
                if fp is not None:
                    key = f"{link['fromMap']}:{int(link['platformEntity'])}"
                    footprints[key] = {
                        "part": fp["part"],
                        "model": fp["model"],
                        "yaw": fp["yaw"],
                        "center": [fp["center"][0], fp["center"][1]],
                        "half": [fp["half"][0], fp["half"][1]],
                    }
    fp_out = stage / "app/data/guides/lift-shaft-footprints.json"
    fp_out.write_text(
        json.dumps({"footprints": dict(sorted(footprints.items()))}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    ls_dst = stage / "app/navigation/lift_shafts.py"
    if ls_dst.is_file():
        raw = ls_dst.read_bytes()
        if b"\r\r\n" in raw:
            ls_dst.write_bytes(raw.replace(b"\r\r\n", b"\n"))
        replace_once(
            ls_dst,
            "def footprint(Y,link):\n part=_parts(Y,link['fromMap']).get(int(link.get('platformEntity') or 0))",
            "def footprint(Y,link):\n _pf=_json(pathlib.Path(__file__).resolve().parent.parent/'data/guides/lift-shaft-footprints.json')\n if isinstance(_pf,dict):\n  _rec=(_pf.get('footprints') or {}).get(f\"{link.get('fromMap')}:{int(link.get('platformEntity') or 0)}\")\n  if isinstance(_rec,dict):\n   return dict(part=_rec['part'],model=_rec['model'],yaw=float(_rec['yaw']),center=(float(_rec['center'][0]),float(_rec['center'][1])),half=(float(_rec['half'][0]),float(_rec['half'][1])))\n part=_parts(Y,link['fromMap']).get(int(link.get('platformEntity') or 0))",
        )
        replace_once(
            ls_dst,
            "def barriers(Y,req):\n Y=pathlib.Path(Y);links=_json(Y/'outputs/elden-guide-lab/data/guides/lift-links.json') or []",
            "def barriers(Y,req):\n Y=pathlib.Path(Y);links=_json(Y/'outputs/elden-guide-lab/data/guides/lift-links.json') or _json(pathlib.Path(__file__).resolve().parent.parent/'data/guides/lift-links.json') or []",
        )

    es_dst = stage / "app/navigation/ernav_stages.py"
    if es_dst.is_file():
        replace_once(
            es_dst,
            '_rows = _lift_json(_NAVMESH_ROOT.parents[3] / "outputs/elden-guide-lab/data/guides/lift-links.json") or []',
            '_rows = _lift_json(_NAVMESH_ROOT.parents[3] / "outputs/elden-guide-lab/data/guides/lift-links.json") or _lift_json(_NAVMESH_ROOT.parent / "guides/lift-links.json") or []',
        )

    lt_dst = stage / "app/navigation/lift_traces.py"
    if lt_dst.is_file():
        replace_once(
            lt_dst,
            "_rows=_lift_json(root.parents[3]/'outputs/elden-guide-lab/data/guides/lift-links.json') or []",
            "_rows=_lift_json(root.parents[3]/'outputs/elden-guide-lab/data/guides/lift-links.json') or _lift_json(root.parent/'guides/lift-links.json') or []",
        )

    fv_src = dev_root / "claude/regression/field-verified-links.json"
    if fv_src.is_file():
        fv_raw = json.loads(fv_src.read_bytes())
        minimal_fv = [
            {k: fl[k] for k in ("id", "map", "from", "to", "coveredBy", "supersededBy", "goalId", "source") if k in fl and fl[k] is not None}
            for fl in (fv_raw.get("links") or ())
            if isinstance(fl, dict) and fl.get("id")
        ]
        (stage / "app/data/guides/field-verified-links.json").write_text(
            json.dumps({"links": minimal_fv}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        er_dst = stage / "app/navigation/ernav_router.py"
        if er_dst.is_file():
            replace_once(
                er_dst,
                'fv_path = _REPO_ROOT / "claude" / "regression" / "field-verified-links.json"',
                'fv_path = _REPO_ROOT / "claude" / "regression" / "field-verified-links.json"\n    if not fv_path.is_file():\n        fv_path = pathlib.Path(__file__).resolve().parent.parent / "data" / "guides" / "field-verified-links.json"',
            )
        if es_dst.is_file():
            replace_once(
                es_dst,
                'fv_path = _NAV_DIR.parents[2] / "claude" / "regression" / "field-verified-links.json"',
                'fv_path = _NAV_DIR.parents[2] / "claude" / "regression" / "field-verified-links.json"\n    if not fv_path.is_file():\n        fv_path = _NAV_DIR.parent / "data" / "guides" / "field-verified-links.json"',
            )


def public_guide_sources(path):
    # Older evidence strings occasionally refer to the developer's retired checkout.
    # Keep the project-relative evidence path and original native goal identifiers.
    doc=json.loads(path.read_bytes())
    user_root=re.compile(r"(?i)[a-z]:[\\/]users[\\/][^\\/]+[\\/]")
    old_checkout=re.compile(r"(?i)[a-z]:[\\/]users[\\/][^\\/]+[\\/]documents[\\/]codex[\\/]\d{4}-\d{2}-\d{2}[\\/]y[\\/]")
    changed=False
    def clean(value, evidence=False):
        nonlocal changed
        if isinstance(value,dict):
            return {key:clean(v,evidence or key in ("sources","source","evidence")) for key,v in value.items()}
        if isinstance(value,list):
            return [clean(v,evidence) for v in value]
        if isinstance(value,str) and user_root.search(value):
            if not evidence:
                raise ValueError("Personal path in an executable guide field; portable binding needs review")
            changed=True
            return user_root.sub("<profile>/",old_checkout.sub("",value))
        return value
    result=clean(doc)
    if changed:
        path.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")


def _slim_one_block(args):
    nav_dir, bdir_str, is_cave = args
    if nav_dir not in sys.path:
        sys.path.insert(0, nav_dir)
    import slim_formats as _sf
    bdir = Path(bdir_str)
    bj_p = bdir / "block.json.gz"
    cm_p = bdir / "cellmap.bin.gz"
    if not (bj_p.is_file() and cm_p.is_file()):
        return
    with gzip.open(bj_p, "rt", encoding="utf8") as fh:
        bj = json.load(fh)
    with gzip.open(cm_p, "rb") as fh:
        cm_raw = fh.read()
    eblk = _sf.encode_block_eblk(bj, keep_ledges=is_cave, quant_01mm=False, level=9)
    dec_b = _sf.decode_block_eblk(eblk)
    ecmp = _sf.encode_cellmap_ecmp(
        cm_raw, dec_b["rx"], dec_b["rz"], dec_b["rw"], dec_b["rh"], dec_b["cy"],
        quant_01mm=False, omit_ceil=(not is_cave), need_poly_residual=is_cave, level=9,
    )
    (bdir / "block.eblk").write_bytes(eblk)
    (bdir / "cellmap.ecmp").write_bytes(ecmp)
    bj_p.unlink(); cm_p.unlink()


def _slim_one_navmesh(args):
    nav_dir, fp_str = args
    if nav_dir not in sys.path:
        sys.path.insert(0, nav_dir)
    import slim_formats as _sf
    f = Path(fp_str)
    doc = json.loads(f.read_bytes())
    (f.parent / (f.stem + ".nvmb")).write_bytes(_sf.encode_navmesh_nvmb(doc, level=9))
    f.unlink()


def convert_stage_to_slim(stage: Path, slim_mode: str, certified_files: dict | None = None) -> None:
    """Convert staged ERNav blocks/cellmaps/links, navmeshes, and surfaces into Track C compact formats."""
    if slim_mode == "none":
        return
    nav_dir = str(stage / "app/navigation")
    if nav_dir not in sys.path:
        sys.path.insert(0, nav_dir)
    import slim_formats as _sf
    import zstandard as _zstd
    from concurrent.futures import ProcessPoolExecutor
    max_w = max(1, min(int(os.environ.get("WG_SLIM_WORKERS", "2")), os.cpu_count() or 2))
    er_data = stage / "app/ernav/data"
    # 1. Convert ERNav block.json.gz + cellmap.bin.gz -> block.eblk + cellmap.ecmp in parallel
    blk_jobs = []
    for grp in ("navblocks", "navblocks-m61", "navblocks-cave"):
        broot = er_data / grp / "blocks"
        if not broot.is_dir():
            continue
        is_cave = (grp == "navblocks-cave")
        for bdir in sorted(broot.iterdir()):
            if (bdir / "block.json.gz").is_file() and (bdir / "cellmap.bin.gz").is_file():
                blk_jobs.append((nav_dir, str(bdir), is_cave))
    if blk_jobs:
        with ProcessPoolExecutor(max_workers=max_w) as ex:
            list(ex.map(_slim_one_block, blk_jobs))
    # 2. Convert links.npz -> row-exact links.elkz
    for grp in ("navblocks", "navblocks-m61"):
        ld = er_data / grp / "links/foot-default"
        lp = ld / "links.npz"
        if lp.is_file():
            (ld / "links.elkz").write_bytes(_sf.encode_links_elkz(lp, ld / "vias.json", quant_01mm=False, level=9))
            lp.unlink()
    # 3. Convert navmesh/m*.json -> .nvmb (protect certified content-release navmeshes in hybrid_a!)
    certified_nm = {k.split("/")[-1] for k in (certified_files or {}) if k.startswith("data/navmesh/")}
    nm_dir = stage / "app/data/navmesh"
    nm_jobs = []
    for f in sorted(nm_dir.glob("m*.json")):
        is_ow_base = f.name.startswith(("m60_", "m61_")) and f.name.endswith("_00.json")
        if slim_mode == "hybrid_a" and is_ow_base and f.name not in certified_nm:
            f.unlink()
            continue
        nm_jobs.append((nav_dir, str(f)))
    if nm_jobs:
        with ProcessPoolExecutor(max_workers=max_w) as ex:
            list(ex.map(_slim_one_navmesh, nm_jobs))
    # 4. Compress guides/surfaces/*.json -> .json.zst (raw JSON SHA256 preserved on read)
    c9 = _zstd.ZstdCompressor(level=9)
    for f in sorted((stage / "app/data/guides/surfaces").glob("*.json")):
        (f.with_name(f.name + ".zst")).write_bytes(c9.compress(f.read_bytes()))
        f.unlink()



def prepare_portable_dungeon_cache(ernav_router_path):
    """Preserve float64 geometry/ledge arrays in portable dungeon .npz caches.

    In slim portable builds (`cellmap.ecmp`), decoded dungeon cellmaps reside in RAM
    rather than `np.memmap`, so large dungeons such as `m12_02_00_00` can be evicted
    by `_MAX_CACHED_DUNGEON_BYTES` and reloaded from `.npz` mid-session. Saving the
    block centroid/rect/subdiv/ledge arrays as `float64` (matching cold build and
    `_load_dungeon_npz`'s `float64` runtime dtype) guarantees bit-exact cold vs warm
    parity and bumps `_DUNGEON_NPZ_SCHEMA` so legacy `float32` caches are ignored.
    """
    src = ernav_router_path.read_text(encoding="utf8")
    old_schema = '_DUNGEON_NPZ_SCHEMA = "ernav-dgraph-v17-mmap-r212"'
    new_schema = '_DUNGEON_NPZ_SCHEMA = "ernav-dgraph-v17-mmap-r212-f64"'
    if old_schema in src:
        if src.count(old_schema) != 1:
            raise ValueError("Portable dungeon cache schema binding needs review")
        src = src.replace(old_schema, new_schema, 1)
    elif new_schema not in src:
        raise ValueError("Portable dungeon cache schema constant missing")

    old_block = (
        '            "ledge_drop": np.asarray(mesh.ledge_drop, dtype=np.float32),\n'
        '            "ledge_kind_vocab": vocab_arr,\n'
        '            "ledge_kind_codes": lk_codes,\n'
        '            "ledge_anchors": np.asarray(getattr(mesh, "ledge_anchors", np.empty((0, 2, 3), dtype=np.float32)), dtype=np.float32),\n'
        '            "src": np.asarray(mesh.src, dtype=np.int32),\n'
        '            "dst": np.asarray(mesh.dst, dtype=np.int32),\n'
        '            "b_meta": np.array([float(blk.ox), float(blk.oz), float(blk.cs)], dtype=np.float64),\n'
        '            "b_ints": np.array([int(blk.bw), int(blk.bh), int(blk.n), int(getattr(blk, "_rev_n0", blk.n)), has_rev], dtype=np.int64),\n'
        '            "b_cx": np.asarray(blk.cx, dtype=np.float32),\n'
        '            "b_cy": np.asarray(blk.cy, dtype=np.float32),\n'
        '            "b_cz": np.asarray(blk.cz, dtype=np.float32),\n'
        '            "b_rx0": np.asarray(blk.rx0, dtype=np.float32),\n'
        '            "b_rx1": np.asarray(blk.rx1, dtype=np.float32),\n'
        '            "b_rz0": np.asarray(blk.rz0, dtype=np.float32),\n'
        '            "b_rz1": np.asarray(blk.rz1, dtype=np.float32),'
    )
    new_block = old_block.replace("dtype=np.float32", "dtype=np.float64")
    if old_block in src:
        if src.count(old_block) != 1:
            raise ValueError("Portable dungeon cache _save_dungeon_npz block needs review")
        src = src.replace(old_block, new_block, 1)
    elif new_block not in src:
        raise ValueError("Portable dungeon cache _save_dungeon_npz block missing")

    old_dsub = (
        '            arrays["dsub_orx0"] = np.asarray(ds_orx0, dtype=np.float32)\n'
        '            arrays["dsub_orz0"] = np.asarray(ds_orz0, dtype=np.float32)\n'
        '            arrays["dsub_dx"] = np.asarray(ds_dx, dtype=np.float32)\n'
        '            arrays["dsub_dz"] = np.asarray(ds_dz, dtype=np.float32)'
    )
    new_dsub = old_dsub.replace("dtype=np.float32", "dtype=np.float64")
    if old_dsub in src:
        if src.count(old_dsub) != 1:
            raise ValueError("Portable dungeon cache dsub block needs review")
        src = src.replace(old_dsub, new_dsub, 1)
    elif new_dsub not in src:
        raise ValueError("Portable dungeon cache dsub block missing")

    ernav_router_path.write_text(src, encoding="utf8")



def finish_runtime(stage,lab,lite_mode=False,slim_mode="none",certified_files=None):
    prepare_portable_router(stage/"app/navigation/route_server.py")
    prepare_portable_lift_shafts(stage, lab)
    prepare_portable_dungeon_cache(stage/"app/navigation/ernav_router.py")
    er=stage/"app/ernav"
    # The portable router loads baked files only. Its runtime needs these two paths.
    (er/"tools/ernav/gamefs.py").write_text('from pathlib import Path\nROOT = Path(__file__).resolve().parents[2]\nEXPORT = ROOT / "data/export"\n',encoding="utf8")
    audit=er/"tools/audit_baked_dungeons.py"
    src=audit.read_text(encoding="utf8")
    old="ROOT.parents[1] / 'games/elden-ring/outputs/elden-guide-lab/data/guides'"
    bound="ROOT.parent / 'data/guides'"
    if src.count(old)==1:
        audit.write_text(src.replace(old,bound),encoding="utf8")
    elif src.count(bound)!=1:
        raise ValueError("Portable guide directory binding needs review")
    data=stage/"app/data"
    guides=data/"guides"
    public_guide_sources(guides/"library.json")
    if not lite_mode:
        registry=json.loads((guides/"phase-navmesh.json").read_bytes())
        for variant in registry.get("variants",[]):
            name=variant["cache"]
            if not re.fullmatch(r"m\d\d_\d\d_\d\d_\d\d(?:_[A-Za-z0-9_-]+)?\.json",name):
                raise ValueError("Unexpected phase geometry filename")
            if not (data/"navmesh"/name).is_file():
                shutil.copy2(lab/"data/navmesh"/name,data/"navmesh"/name)
    surfaces=json.loads((guides/"source-reviewed-surfaces.json").read_bytes())
    for row in surfaces.get("surfaces",[]):
        if row.get("status")=="source_reviewed" and row.get("file"):
            f=(guides/row["file"]).resolve()
            if not f.is_relative_to(data.resolve()) or not f.is_file():
                raise ValueError(f"Reviewed surface missing from distribution: {row['file']}")
    from build_en_i18n import build_glossaries
    en_bundle,_=build_glossaries(stage/"app")
    en_out=data/"i18n/en.json"
    en_out.parent.mkdir(parents=True,exist_ok=True)
    en_out.write_text(json.dumps(en_bundle,ensure_ascii=False,indent=2),encoding="utf8")
    if not lite_mode and slim_mode != "none":
        convert_stage_to_slim(stage, slim_mode, certified_files=certified_files)
    verify_stores(er,lite_mode=lite_mode)


def verify_stores(er,lite_mode=False):
    for group in ("navblocks","navblocks-m61"):
        store=er/"data"/group
        if store.exists():
            links=store/"links/foot-default"
            summary=json.loads((links/"summary.json").read_bytes())
            manifest=(store/"manifest.json").read_bytes()
            rows=json.loads(manifest)["blocks"]
            if hashlib.sha256(manifest).hexdigest()!=summary["blocksManifestSha"] or len(rows)!=summary["blocks"]:
                raise ValueError(f"Concurrent ERNav publication detected: {group}")
            if lite_mode:
                if (store/"blocks").exists() or (links/"links.npz").exists():
                    raise ValueError(f"Lite store unexpectedly contains pre-baked blocks or links.npz: {group}")
                continue
            import numpy as np
            if {f.name for f in (store/"blocks").iterdir() if f.is_dir()}!=set(rows):
                raise ValueError(f"Incomplete staged ERNav block set: {group}")
            for bid,entry in rows.items():
                d=store/"blocks"/bid
                info=json.loads((d/"meta.json").read_bytes())
                has_blk = ((d/"block.eblk").is_file() and (d/"block.eblk").stat().st_size > 0) or ((d/"block.json.gz").is_file() and (d/"block.json.gz").stat().st_size > 0)
                has_cm  = ((d/"cellmap.ecmp").is_file() and (d/"cellmap.ecmp").stat().st_size > 0) or ((d/"cellmap.bin.gz").is_file() and (d/"cellmap.bin.gz").stat().st_size > 0)
                if info.get("block")!=bid or info.get("polys")!=entry["polys"] or not (has_blk and has_cm):
                    raise ValueError(f"Inconsistent ERNav block: {group}/{bid}")
            if (links/"links.elkz").is_file():
                nav_dir = str(er.parent / "navigation")
                if nav_dir not in sys.path:
                    sys.path.insert(0, nav_dir)
                import slim_formats as _sf
                z = _sf.decode_links_elkz(links/"links.elkz")
                if z["blocks"].tolist()!=sorted(rows) or len(z["type"])!=summary["links"]:
                    raise ValueError(f"Link index differs from staged blocks: {group}")
            else:
                with np.load(links/"links.npz",allow_pickle=False) as z:
                    if z["blocks"].tolist()!=sorted(rows) or len(z["type"])!=summary["links"]:
                        raise ValueError(f"Link index differs from staged blocks: {group}")


def verify_features(stage):
    manifest_data=json.loads((stage/"manifest/features-and-mods.json").read_bytes())
    if [c["id"] for c in manifest_data["categories"]]!=["guide_core"]:
        raise ValueError("Unexpected feature categories (only guide_core is allowed)")
    if any(item.get("category")!="guide_core" for item in manifest_data["items"]):
        raise ValueError("Non-core mod item found in manifest/features-and-mods.json")
    if not manifest_data.get("launchNotice") or not manifest_data.get("authorLocalModsNotice"):
        raise ValueError("Manifest missing required launchNotice or authorLocalModsNotice")
    flags=("guide_hud","ground_guide_dx12","guide_auto_advance","guide_map_markers",
           "offline_nav_planner","ernav_experimental","trajectory_recording")
    hud=stage/"app/hud-bin/GuideTestHud.exe"
    with tempfile.TemporaryDirectory(prefix="便携版 [配置] ",dir=stage.parent) as scratch:
        test=Path(scratch)
        for file in ("Configure-WitcherGuide.ps1","GuideRuntime.ps1","Launch-WitcherGuide.ps1"):
            shutil.copy2(stage/file,test/file)
        shutil.copytree(stage/"manifest",test/"manifest")
        def ps(file, switch):
            argv=["powershell","-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",test/file,switch]
            fixture=os.environ.get("WITCHERGUIDE_VERIFY_GAME_DIR")
            if fixture and file=="Launch-WitcherGuide.ps1" and switch=="-DryRun":
                argv.extend(["-GameDir",str(Path(fixture).resolve())])
                if os.environ.get("WITCHERGUIDE_VERIFY_SKIP_HASH")=="1":
                    argv.append("-SkipVersionCheck")
            result=subprocess.run(argv,cwd=test,capture_output=True)
            if result.returncode:
                raise RuntimeError(f"{file} {switch}: " + result.stderr.decode("utf8",errors="replace")[-1600:])
            return result.stdout.decode("utf8",errors="replace")
        config=test/"user-config.json"
        script=(test/"Configure-WitcherGuide.ps1").read_text(encoding="utf-8-sig")
        anchor="$win.ShowDialog() | Out-Null"
        if script.count(anchor)!=1:
            raise ValueError("Configurator UI entry changed")
        # Exercise the real WPF handlers without displaying a window or starting any components.
        exercise=r'''
if ($checks.Count -ne $manifest.items.Count) { throw "Missing checkboxes" }
$checks['offline_nav_planner'].IsChecked = $false
if ($checks['ernav_experimental'].IsEnabled) { throw "ERNav dependency remained enabled" }
$checks['offline_nav_planner'].IsChecked = $true
if (-not $checks['ernav_experimental'].IsEnabled) { throw "ERNav dependency failed to enable" }
$checks['guide_hud'].IsChecked = $false
$checks['trajectory_recording'].IsChecked = $true
$btnSave.RaiseEvent([Windows.RoutedEventArgs]::new([Windows.Controls.Button]::ClickEvent))
$savedTest=Get-Content -Raw -Encoding UTF8 -LiteralPath $configPath | ConvertFrom-Json
if ($savedTest.enabled.guide_hud -or -not $savedTest.enabled.trajectory_recording) { throw "WPF save failed" }
$btnDefaultPreset.RaiseEvent([Windows.RoutedEventArgs]::new([Windows.Controls.Button]::ClickEvent))
foreach ($item in $manifest.items) {
    $expected = if ($item.required) { $true } else { [bool]$item.defaultEnabled }
    if ([bool]$checks[$item.id].IsChecked -ne $expected) { throw "Default preset mismatch: $($item.id)" }
}
$btnSave.RaiseEvent([Windows.RoutedEventArgs]::new([Windows.Controls.Button]::ClickEvent))
$savedPure=Get-Content -Raw -Encoding UTF8 -LiteralPath $configPath | ConvertFrom-Json
foreach ($item in $manifest.items) {
    $expected = if ($item.required) { $true } else { [bool]$item.defaultEnabled }
    if ([bool]$savedPure.enabled.($item.id) -ne $expected) { throw "Saved default preset mismatch: $($item.id)" }
}
$win.Close()
Write-Host "WPF_SELECTION_OK"
'''
        fixture=test/"UiCheck.ps1"
        fixture.write_text(script.replace(anchor,exercise),encoding="utf-8-sig")
        checked=subprocess.run(["powershell","-STA","-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass",
                                "-File",fixture],cwd=test,capture_output=True)
        if checked.returncode or b"WPF_SELECTION_OK" not in checked.stdout:
            raise ValueError("WPF control verification failed: "+checked.stderr.decode("utf8",errors="replace")[-1200:])
        print("WPF_SELECTION_OK",flush=True)
        pure_out=ps("Configure-WitcherGuide.ps1","-PureGuide")
        if "PURE_GUIDE_OK" not in pure_out:
            raise ValueError("PureGuide configuration failed")
        pure_cfg=json.loads(config.read_bytes())["enabled"]
        for item in manifest_data["items"]:
            expected=bool(item.get("required") or item.get("defaultEnabled"))
            if pure_cfg[item["id"]]!=expected:
                raise ValueError(f"PureGuide default mismatch for guide_core: {item['id']}")
        pure_profile=(test/"runtime/witcherguide.me3").read_text(encoding="utf-8-sig")
        if "elden_ground_guide.dll" not in pure_profile or "mods/" in pure_profile or "mods\\" in pure_profile or "[[packages]]" in pure_profile:
            raise ValueError("PureGuide ME3 profile contains unexpected mods or packages")
        # Real me3.exe schema validation on both Configure-WitcherGuide.ps1 and WitcherGuide.exe generated profiles!
        me3_exe = stage / "mods/me3-0.13.0/bin/me3.exe"
        if not me3_exe.is_file():
            raise FileNotFoundError(f"me3.exe missing from staged distribution: {me3_exe}")
        def _validate_me3_file(profile_file: Path, label: str):
            r_me3 = subprocess.run([str(me3_exe), "profile", "show", "--file", str(profile_file)],
                                   cwd=test, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            combined_me3 = (r_me3.stdout or "") + "\n" + (r_me3.stderr or "")
            if r_me3.returncode != 0 or "EldenRing: Supported" not in combined_me3 or "Start Online: false" not in combined_me3:
                raise ValueError(f"ME3 schema validation failed ({label}) rc={r_me3.returncode}: {combined_me3[-1200:]}")
        _validate_me3_file(test / "runtime/witcherguide.me3", "Configure-WitcherGuide.ps1")
        # Validate portable relative-path witcherguide-mod.me3 in both Chinese-path and ASCII-path directories
        portable_me3 = stage / PORTABLE_ME3_PROFILE_NAME
        if not portable_me3.is_file():
            raise FileNotFoundError(f"Portable ME3 profile missing from staged distribution: {portable_me3}")
        portable_me3_text = portable_me3.read_text(encoding="utf-8")
        if ABS_WIN_PATH_RE.search(portable_me3_text):
            raise ValueError("Portable witcherguide-mod.me3 leaked an absolute Windows path")
        for req_tok in ('profileVersion = "v1"', "start_online = false", 'game = "eldenring"', 'path = "app/ground-guide/elden_ground_guide.dll"'):
            if req_tok not in portable_me3_text:
                raise ValueError(f"Portable witcherguide-mod.me3 missing required line: {req_tok}")
        shutil.copy2(portable_me3, test / PORTABLE_ME3_PROFILE_NAME)
        _validate_me3_file(test / PORTABLE_ME3_PROFILE_NAME, "portable witcherguide-mod.me3 (Unicode path)")
        with tempfile.TemporaryDirectory(prefix="wg-me3-ascii-", dir=stage.parent) as ascii_scratch:
            ascii_me3 = Path(ascii_scratch) / PORTABLE_ME3_PROFILE_NAME
            shutil.copy2(portable_me3, ascii_me3)
            _validate_me3_file(ascii_me3, "portable witcherguide-mod.me3 (ASCII path)")
        # Also validate the profile written by compiled WitcherGuide.exe (--dry-run) using InstallerCore.SaveConfigAndProfile!
        wg_exe = stage / "WitcherGuide.exe"
        if wg_exe.is_file():
            dummy_game = test / "dummy-game"
            dummy_game.mkdir(exist_ok=True)
            (dummy_game / "eldenring.exe").write_bytes(b"MZ")
            stage_me3 = stage / "runtime/witcherguide.me3"
            had_stage_me3 = stage_me3.is_file()
            wg_env = dict(runtime_env(stage / "app"), WITCHERGUIDE_CONFIG=str(test / "wg-user-config.json"))
            try:
                r_wg = subprocess.run(
                    [str(wg_exe), "--dry-run", "--game-dir", str(dummy_game), "--skip-version-check"],
                    cwd=stage, env=wg_env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                if r_wg.returncode != 0 or not stage_me3.is_file():
                    raise ValueError(f"WitcherGuide.exe --dry-run failed rc={r_wg.returncode}: {(r_wg.stderr or '')[-800:]} {(r_wg.stdout or '')[-800:]}")
                _validate_me3_file(stage_me3, "WitcherGuide.exe")
                r_diag = subprocess.run(
                    [str(wg_exe), "--test-diagnostics"],
                    cwd=stage, env=wg_env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                if r_diag.returncode != 0 or "LAUNCHER_DIAGNOSTICS_TEST_OK" not in (r_diag.stdout or ""):
                    raise ValueError(f"WitcherGuide.exe --test-diagnostics failed rc={r_diag.returncode}: {(r_diag.stderr or '')[-800:]} {(r_diag.stdout or '')[-800:]}")
                print("LAUNCHER_DIAGNOSTICS_TEST_OK", flush=True)
            finally:
                if not had_stage_me3 and stage_me3.is_file():
                    stage_me3.unlink(missing_ok=True)
        # Negative control: ensure broken app_id=1245620 profile is rejected by me3.exe
        bad_me3 = test / "runtime/bad-negctrl.me3"
        bad_me3.write_text('profileVersion = "v1"\nstart_online = false\n\n[[supports]]\napp_id = 1245620\n', encoding="utf-8")
        r_bad = subprocess.run([str(me3_exe), "profile", "show", "--file", str(bad_me3)],
                               cwd=test, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if r_bad.returncode == 0:
            raise ValueError("ME3 negative control unexpectedly accepted invalid app_id schema")
        print("ME3_PROFILE_SCHEMA_OK", flush=True)
        print("PURE_GUIDE_OK",flush=True)
        i18n_rc=subprocess.run([hud,"--verify-i18n","--data-root",str(stage/"app")],cwd=test,
                               env=runtime_env(stage/"app"),capture_output=True,encoding="utf8",errors="replace",check=True)
        if "VERIFY_I18N_OK" not in i18n_rc.stdout:
            raise ValueError("HUD i18n verification failed")
        print("VERIFY_I18N_OK",flush=True)
        for forced_lang in ("en","zh"):
            lang_env=dict(os.environ,WITCHERGUIDE_LANG=forced_lang)
            hv=subprocess.run(["powershell","-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass",
                               "-File",str(test/"Configure-WitcherGuide.ps1"),"-HeadlessVerify"],
                              cwd=test,env=lang_env,capture_output=True,encoding="utf8",errors="replace",check=True)
            if f"lang={forced_lang}" not in hv.stdout:
                raise ValueError(f"HeadlessVerify did not honor WITCHERGUIDE_LANG={forced_lang}")
            dry_argv=["powershell","-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass",
                      "-File",str(test/"Launch-WitcherGuide.ps1"),"-DryRun"]
            fixture_dir=os.environ.get("WITCHERGUIDE_VERIFY_GAME_DIR")
            if fixture_dir:
                dry_argv.extend(["-GameDir",str(Path(fixture_dir).resolve())])
                if os.environ.get("WITCHERGUIDE_VERIFY_SKIP_HASH")=="1":
                    dry_argv.append("-SkipVersionCheck")
            dr=subprocess.run(dry_argv,cwd=test,env=lang_env,capture_output=True,encoding="utf8",errors="replace",check=True)
            dr_plan=json.loads(dr.stdout[dr.stdout.index("{"):dr.stdout.rindex("}")+1])
            if dr_plan.get("language")!=forced_lang:
                raise ValueError(f"Launch-WitcherGuide -DryRun did not honor WITCHERGUIDE_LANG={forced_lang}")
        print("BILINGUAL_PS_OK",flush=True)
        for selected in (set(), set(flags), *({flag} for flag in flags)):
            requested={key:key in selected for key in flags}
            config.write_text(json.dumps({"schemaVersion":1,"enabled":requested}),encoding="utf8")
            if "HEADLESS_VERIFY_OK" not in ps("Configure-WitcherGuide.ps1","-HeadlessVerify"):
                raise ValueError("Headless configuration failed")
            saved=json.loads(config.read_bytes())["enabled"]
            profile=(test/"runtime/witcherguide.me3").read_text(encoding="utf-8-sig")
            if ("elden_ground_guide.dll" in profile)!=requested["ground_guide_dx12"]:
                raise ValueError("Ground renderer selection differs from the offline game profile")
            result=subprocess.run([hud,"--print-portable-features"],cwd=test,
                                  env=dict(runtime_env(stage/"app"),WITCHERGUIDE_CONFIG=str(config)),capture_output=True,check=True)
            decoded=dict(line.split("=") for line in result.stdout.decode().splitlines())
            if any(saved[k]!=requested[k] or decoded[k].lower()!=str(requested[k]).lower() for k in flags):
                raise ValueError("Runtime switch or migration mismatch")
            preview=ps("Launch-WitcherGuide.ps1","-DryRun")
            if "LAUNCH_DRY_RUN_OK" not in preview:
                raise ValueError("Launch preview failed")
            plan=json.loads(preview[preview.index("{"):preview.rindex("}")+1])["guideFeatures"]
            names=("panel","groundParticles","autoAdvance","mapMarkers","offlinePlanner",None,"recordTrajectory")
            if any(plan[n]!=requested[k] for k,n in zip(flags,names) if n):
                raise ValueError("Launch preview flags differ from saved config")
            primary=requested["offline_nav_planner"] and requested["ernav_experimental"]
            if plan["ernavMode"]!=("primary" if primary else "off"):
                raise ValueError("Unexpected ERNav mode")
    print("FEATURE_MATRIX_OK cases=9",flush=True)


def verify_route_worker(stage,lite_mode=False):
    app=stage/"app"
    py=app/"python313/python.exe"
    if not py.is_file():
        return
    if lite_mode:
        if any(p.name.lower()=="oo2core_6_win64.dll" for p in stage.rglob("*.dll")):
            raise ValueError("oo2core_6_win64.dll must never be bundled in lite release")
        builder=app/"tools/local_nav_builder.py"
        if not builder.is_file():
            raise ValueError("Lite release missing app/tools/local_nav_builder.py")
        subprocess.run([py,"-B","-X","utf8",str(builder),"--help"],
                       cwd=app,env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1"),
                       capture_output=True,timeout=60,check=True)
        subprocess.run([py,"-B","-c","import pathlib,sys; p=pathlib.Path(sys.argv[1]); compile(p.read_bytes(),str(p),'exec')",str(app/"navigation/route_server.py")],
                       cwd=app,env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1"),
                       capture_output=True,timeout=60,check=True)
        print("PORTABLE_LITE_BUILDER_OK",flush=True)
        return
    with tempfile.TemporaryDirectory(dir=stage.parent) as tmp:
        private=Path(tmp)/"app"
        shutil.copytree(app/"navigation",private/"navigation",copy_function=os.link)
        shutil.copytree(app/"data/guides",private/"data/guides",copy_function=os.link)
        for f in (app/"data").glob("*.json"):
            os.link(f,private/"data"/f.name)
        data=private/"data/navmesh"
        data.mkdir()
        mid="m31_01_00_00"
        nav_dir = str(app/"navigation")
        if nav_dir not in sys.path:
            sys.path.insert(0, nav_dir)
        import slim_formats as _sf
        src=_sf.resolve_navmesh_file(app/"data/navmesh"/(mid+".json"))
        if src is None:
            raise ValueError(f"Missing control navmesh for {mid}")
        os.link(src,data/src.name)
        for metadata in src.parent.glob("*.json"):
            if not re.fullmatch(r"m\d\d_\d\d_\d\d_\d\d\.json",metadata.name):
                os.link(metadata,data/metadata.name)
        mesh=_sf.load_navmesh_doc(src)
        vertices=mesh["vertices"]
        def center(i):
            pts=[vertices[v] for v in mesh["polygons"][i]]
            return [sum(p[a] for p in pts)/len(pts) for a in range(3)]
        first,second=next((center(i),center(j)) for i,adj in enumerate(mesh["adjacency"])
                          for j in adj if j>=0 and 1<math.dist(center(i),center(j))<12)
        req=dict(id="portable-native-edge",map=mid,targetMap=mid,start=first,target=second,
                 goalId="portable-native-edge",targetKind="item",ernavMode="off",recoveryGraces=[])
        bad=dict(req,id="portable-off-mesh",target=[second[0],second[1]+10000,second[2]])
        ernav_req=dict(req,id="portable-ernav-primary",ernavMode="primary")
        env=dict(os.environ,ERNAV_ROOT=str(app/"ernav"),PYTHONDONTWRITEBYTECODE="1")
        for q in (req,bad,ernav_req):
            result=subprocess.run([py,"-B","-X","utf8",private/"navigation/route_server.py"],
                                  input=json.dumps(q)+"\n",encoding="utf8",cwd=private,env=env,
                                  capture_output=True,timeout=180,check=True)
            replies=[json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
            reply=next((r for r in reversed(replies) if r.get("id")==q["id"]),{})
            if not reply or reply.get("state")=="error":
                raise ValueError(f"Portable planner failed {q['id']}: {reply.get('error',result.stderr[-500:])}")
            if q==req:
                pts=reply.get("points") or []
                staged=any(reply.get(k) for k in ("partialRoute","gateOperation","recovery","stageTarget","waitingForLift","handoffGrace"))
                if reply.get("state")!="ready" or staged or not pts or math.dist(pts[0],first)>2 or math.dist(pts[-1],second)>2:
                    raise ValueError(f"Native positive control failed: {reply.get('state')}")
            elif q==ernav_req:
                pts=reply.get("points") or []
                if reply.get("state")!="ready" or not str(reply.get("engine","")).startswith("ernav_") or not pts:
                    raise ValueError(f"ERNav primary cave control failed: state={reply.get('state')} engine={reply.get('engine')}")
            elif reply.get("state")=="ready" and not reply.get("partialRoute"):
                raise ValueError("Planner accepted an unreachable control endpoint")
    print("PORTABLE_ROUTE_WORKER_OK native_edge_unreachable_and_ernav_primary",flush=True)


def verify_hud_self_test(stage,lab,runtime_app=None):
    """Exercise all shipped HUD self-tests with test-only captured fixtures outside the distributable."""
    app=stage/"app";runtime=runtime_app or app
    with tempfile.TemporaryDirectory(prefix=".hud-selftest-",dir=stage.parent) as temp_name:
        working=Path(temp_name);copy=working/"app";temp=working/"temp";temp.mkdir()
        shutil.copytree(app/"hud-bin",copy/"hud-bin")
        # Both the normal HUD and its validation code read these area definitions relative to Hud.Root.
        for area in ("fort-haight.json","mistwood-ruins.json"):
            rel=Path("elden-ring-kb/areas")/area
            (working/rel).parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(stage/rel,working/rel)
        shutil.copytree(app/"data",copy/"data",ignore=shutil.ignore_patterns("navmesh","compiled-graphs"))
        for f in app.glob("*.json"):shutil.copy2(f,copy/f.name)
        (working/"work").mkdir()
        env=dict(runtime_env(runtime),TEMP=str(temp),TMP=str(temp),DOTNET_CLI_HOME=str(temp))
        # 1. Verify standalone portable --self-test WITHOUT dev-only fixtures/ (exact clean-VM environment!)
        rc_standalone=subprocess.run([runtime/"dotnet/dotnet.exe","exec",copy/"hud-bin/GuideTestHud.dll","--self-test"],
                                     cwd=working,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=160,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        if rc_standalone.returncode:
            out_sa=rc_standalone.stdout.decode("utf8",errors="replace")
            raise ValueError("Standalone portable HUD self-test (no fixtures) failed: "+out_sa[-2400:])
        print("PORTABLE_HUD_STANDALONE_SELF_TEST_OK",flush=True)
        # 2. Verify full dev-fixture --self-test WITH private regression captures in isolated scratch
        (copy/"fixtures").mkdir()
        for fixture in ("tower-stall.json","preparation-observed.json"):
            if (app/"fixtures"/fixture).exists():
                raise ValueError("Private HUD regression capture reached the distributable")
            shutil.copy2(lab/"fixtures"/fixture,copy/"fixtures"/fixture)
        rc=subprocess.run([runtime/"dotnet/dotnet.exe","exec",copy/"hud-bin/GuideTestHud.dll","--self-test"],
                          cwd=working,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=160,
                          creationflags=subprocess.CREATE_NO_WINDOW)
        if rc.returncode:
            output=rc.stdout.decode("utf8",errors="replace")
            raise ValueError("Packaged HUD self-test failed: "+output[-2400:])
        print("PORTABLE_HUD_SELF_TEST_OK",flush=True)
        # 3. Verify portable EldenSaveHotkeys silent single-save / zero-save selection logic (in isolated working copy!)
        hotkeys_dir = app / "save-hotkeys"
        if (hotkeys_dir / "EldenSaveHotkeys.dll").is_file():
            shutil.copytree(hotkeys_dir, copy / "save-hotkeys")
            rc_hk=subprocess.run([runtime/"dotnet/dotnet.exe","exec",copy/"save-hotkeys/EldenSaveHotkeys.dll","--test-portable-save-selection"],
                                 cwd=working,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            out_hk=rc_hk.stdout.decode("utf8",errors="replace")
            if rc_hk.returncode or "PORTABLE_SAVE_SELECTION_TEST_OK" not in out_hk:
                raise ValueError("Portable EldenSaveHotkeys selection self-test failed: "+out_hk[-1200:])
            print("PORTABLE_SAVE_SELECTION_TEST_OK",flush=True)
            if not (copy / "save-hotkeys/data/item-names.json").is_file():
                raise ValueError("Portable EldenSaveHotkeys missing app/save-hotkeys/data/item-names.json (7264e242)")
            rc_rn=subprocess.run([runtime/"dotnet/dotnet.exe","exec",copy/"save-hotkeys/EldenSaveHotkeys.dll","--self-test"],
                                 cwd=working,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            out_rn=rc_rn.stdout.decode("utf8",errors="replace")
            if rc_rn.returncode:
                raise ValueError("Portable EldenSaveHotkeys --self-test (ReasonNames) failed: "+out_rn[-1200:])
            print("PORTABLE_SAVE_HOTKEYS_REASON_NAMES_OK",flush=True)
        fb_dir=working/"user-feedback-test"
        fb_dir.mkdir()
        rc_fb=subprocess.run([runtime/"dotnet/dotnet.exe","exec",copy/"hud-bin/GuideTestHud.dll","--test-portable-feedback","--out-dir",str(fb_dir)],
                             cwd=working,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        if rc_fb.returncode:
            out_fb=rc_fb.stdout.decode("utf8",errors="replace")
            raise ValueError("Packaged HUD portable feedback self-test failed: "+out_fb[-2400:])
        pkgs=list(fb_dir.glob("*.wgfb.zip"))
        if len(pkgs)!=1:
            raise ValueError(f"Expected 1 .wgfb.zip from --test-portable-feedback, found {len(pkgs)}")
        # Cross-verify C#-generated .wgfb.zip with Python extractor (import_external_feedback.py)
        imp_script=lab.parents[1]/"tools/feedback-issues/import_external_feedback.py"
        if imp_script.is_file():
            ext_data=working/"ext-import-data"
            rc_imp=subprocess.run([sys.executable,"-X","utf8",str(imp_script),str(pkgs[0]),
                                   "--data",str(ext_data),"--json"],
                                  cwd=working,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=60)
            if rc_imp.returncode:
                raise ValueError("External feedback extractor rejected C# .wgfb.zip: "+rc_imp.stderr[-1200:]+rc_imp.stdout[-1200:])
            imp_doc=json.loads(rc_imp.stdout)
            if len(imp_doc.get("imported") or [])!=1 or len(imp_doc.get("rejected") or [])!=0:
                raise ValueError(f"Unexpected external import result: {imp_doc}")
        print("PORTABLE_FEEDBACK_E2E_OK",flush=True)


def verify_library(stage):
    app=stage/"app"
    with tempfile.TemporaryDirectory(dir=stage.parent) as folder:
        work=Path(folder)/"work"
        work.mkdir()
        trace=work/"host-trace.txt"
        env=dict(runtime_env(app),DOTNET_HOST_TRACE="1",DOTNET_HOST_TRACEFILE=str(trace),
                 COREHOST_TRACE="1",COREHOST_TRACEFILE=str(trace))
        rc=subprocess.run([app/"hud-bin/GuideTestHud.exe","--validate-library","--data-root",app],
                          cwd=folder,capture_output=True,env=env,timeout=240)
        result=json.loads((work/"regional-library-validation.json").read_bytes())
        if rc.returncode or result.get("passed") is not True:
            raise ValueError(f"Packaged HUD rejected the guide: {result.get('error','unknown')}")
        evidence=trace.read_text(encoding="utf-8-sig",errors="replace").replace("/","\\").lower()
        prefix=str((app/"dotnet").resolve()).replace("/","\\").lower()
        for f in ("host\\fxr\\","shared\\microsoft.netcore.app\\","shared\\microsoft.windowsdesktop.app\\"):
            if prefix+"\\"+f not in evidence:
                raise ValueError(f"The HUD did not resolve its packaged runtime: {f}")
        print("PORTABLE_DOTNET_HOST_OK",flush=True)
        print("PORTABLE_LIBRARY_OK",result["ready"],flush=True)
        return result["ready"]
