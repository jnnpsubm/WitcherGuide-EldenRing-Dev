"""Native ERNav stage state machines & first-class curated/field-verified link integration.

Migrates door-operations (own_operation + before_locked_gate -> gateOperation / doorOperationTarget),
waygate-routes, lift-traces (gate_boarding + moving_route + shaft_continuation), linked-lift-routes,
cyclic-transports, indoor-transports, platform-approaches, legacy-exits, cross-map-transports,
tower_lift, tactical-routes, authored-terminal-routes, midlink-rejoin, and curated/field-verified
traversal-links into ERNav's native routing pipeline without touching read-only prototypes/ERNav/.
"""
from __future__ import annotations

import copy
import json
import math
import os
import pathlib
import shutil
import time
import numpy as np
import slim_formats as _sf
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra


def _is_dev_strict() -> bool:
    return os.environ.get("ERNAV_DEV_STRICT") == "1"

_NAV_DIR = pathlib.Path(__file__).resolve().parent
_GUIDES_DIR = _NAV_DIR.parent / "data" / "guides"
# R178: authored grace warps are optional; a walking route up to this length is offered instead of a forced warp.
WALK_FIRST_MAX_M = 1000.0
# R182/R183: Monotonic wall-clearance penalty by voxel clearance tier (0=open >=0.4m+, 1=near, 2=narrow, 3=hugging wall).
DUNGEON_CLR_COST = np.array([0.0, 0.50, 1.85, 4.20], dtype=np.float64)
_NAVMESH_ROOT = _NAV_DIR.parent / "data" / "navmesh"

_GENERIC_PREFIXES = ("gen.", "seam.", "native-gap.", "cap.", "native.", "ernav.")
_STAGE_JSON_CACHE: dict[tuple, object] = {}
_VERIFIED_WALKS_CACHE: dict[str, list[tuple[str, list[list[float]]]]] | None = None
_VERIFIED_WALKS_SIG: tuple | None = None
_OW_REV_PATCH_CACHE: dict[tuple[str, str], dict] = {}
_OW_REV_PATCH_SIG: tuple | None = None
_OW_PHASE_PATCH_CACHE: dict[tuple[str, str], dict] = {}
_OW_CAP_TILE_CACHE: dict[str, dict[tuple[int, int], list[dict]]] = {}
_OW_CAP_TILE_SIG: tuple | None = None


def _jcached(path: pathlib.Path):
    rp = _sf.resolve_navmesh_file(path)
    if rp is None:
        return {}
    st = rp.stat()
    k = (str(rp), st.st_mtime_ns, st.st_size)
    if k not in _STAGE_JSON_CACHE:
        if len(_STAGE_JSON_CACHE) > 64:
            _STAGE_JSON_CACHE.clear()
        _STAGE_JSON_CACHE[k] = _sf.load_navmesh_doc(rp)
    return _STAGE_JSON_CACHE[k]


def is_torrent_unavailable(req: dict) -> bool:
    """Return True if Torrent is explicitly unavailable or forbidden by an active flag in torrent-unavailable-flags.json."""
    if req.get("torrentUnavailable"):
        return True
    open_raw = req.get("openEntranceFlags") or ()
    if not open_raw:
        return False
    tuf = _jcached(_GUIDES_DIR / "torrent-unavailable-flags.json")
    ban = {str(f).strip() for f in (tuf.get("flags") or ()) if str(f).strip()}
    if not ban:
        return False
    return any(str(f).strip() in ban for f in open_raw)


def _is_ow_torrent_forbidden(world: str, pt_guide) -> bool:
    """Return True if an Overworld (m60/m61) guide point lies inside a native Torrent-forbidden zone."""
    if world not in ("m60_00_00_00", "m61_00_00_00"):
        return False
    try:
        import ernav_router as _er
        return bool(_er.is_ow_point_torrent_forbidden(pt_guide))
    except Exception:
        return False


def _load_verified_walks(world: str) -> list[tuple[str, list[list[float]]]]:
    """Load forward-only recorded walks from data/navmesh/verified-links/*.json matching source-manifest exeHash (disabled in ERNAV_DEV_STRICT=1)."""
    if _is_dev_strict():
        return []
    global _VERIFIED_WALKS_CACHE, _VERIFIED_WALKS_SIG
    vdir = _NAVMESH_ROOT / "verified-links"
    sm_p = _NAVMESH_ROOT / "source-manifest.json"
    if not vdir.is_dir() or not sm_p.is_file():
        return []
    sm_st = sm_p.stat()
    vd_st = vdir.stat()
    sig = (sm_st.st_mtime_ns, sm_st.st_size, vd_st.st_mtime_ns)
    if _VERIFIED_WALKS_CACHE is None or _VERIFIED_WALKS_SIG != sig:
        by_map: dict[str, list[tuple[str, list[list[float]]]]] = {}
        expected = str(_jcached(sm_p).get("exeHash") or "").lower()
        if expected:
            for fp in sorted(vdir.glob("*.json")):
                try:
                    d = json.loads(fp.read_text(encoding="utf-8-sig"))
                except Exception:
                    continue
                pts = d.get("points") or []
                mp = str(d.get("map") or "")
                if str(d.get("exeHash") or "").lower() != expected or not mp or len(pts) < 2:
                    continue
                if any(abs(float(b[1]) - float(a[1])) > 0.65 for a, b in zip(pts, pts[1:])):
                    continue
                by_map.setdefault(mp, []).append((f"verified:{fp.stem[:12]}", [[float(v) for v in p] for p in pts]))
        _VERIFIED_WALKS_CACHE = by_map
        _VERIFIED_WALKS_SIG = sig
    return _VERIFIED_WALKS_CACHE.get(world, [])


def _is_static_wall_pt(blk, wx: float, wy: float, wz: float) -> bool:
    """Return True if (wx, wy, wz) falls inside a static poly < 0 obstacle/pillar cell not covered by reviewed tris."""
    if hasattr(blk, "sub_entries"):
        in_any = False
        for sb, off_sb, _ in blk.sub_entries:
            sx, sy, sz = wx + float(off_sb[0]), wy + float(off_sb[1]), wz + float(off_sb[2])
            if sb.ox <= sx < sb.ox + sb.bw * sb.cs and sb.oz <= sz < sb.oz + sb.bh * sb.cs:
                in_any = True
                if not _is_static_wall_pt(sb, sx, sy, sz):
                    return False
        return in_any
    if not hasattr(blk, "first") or getattr(blk, "bw", 0) <= 0 or getattr(blk, "bh", 0) <= 0:
        return False
    gx_i = int(math.floor((wx - blk.ox) / blk.cs))
    gz_i = int(math.floor((wz - blk.oz) / blk.cs))
    if not (0 <= gx_i < blk.bw and 0 <= gz_i < blk.bh):
        return False
    va = getattr(blk, "_r223_voxel_arrays", None)
    if va is None:
        import ernav_router as _er_sw
        va = _er_sw._get_block_voxel_arrays(blk)
    first_arr, flr_arr, poly_arr, ceil_arr = va
    cell_i = gz_i * blk.bw + gx_i
    f0, f1 = int(first_arr[cell_i]), int(first_arr[cell_i + 1])
    has_neg = False
    for ci in range(f0, f1):
        if abs(float(flr_arr[ci]) - wy) <= 0.95:
            if int(poly_arr[ci]) >= 0:
                return False
            has_neg = True
    if has_neg:
        # Baked voxel explicitly recorded poly < 0 (wall / eroded obstacle) here; never allow _rev_tris to override it.
        return True
    # Open air above a lower floor (e.g. drop/balcony/stairwell over lower room) is NOT a solid wall!
    if ceil_arr is not None:
        for ci in range(f0, f1):
            if float(flr_arr[ci]) < wy and float(ceil_arr[ci]) >= wy + 0.50:
                return False
    # Empty column at wy (spans=[] or inside solid rock/ceiling): only passable if explicitly covered by _rev_tris.
    rgrid = getattr(blk, "_rev_grid", None)
    rtris = getattr(blk, "_rev_tris", None)
    if rgrid and rtris is not None:
        cand_r = rgrid.get((int(math.floor(wx * 0.5)), int(math.floor(wz * 0.5)))) or ()
        for kr in cand_r:
            if kr < len(rtris):
                tri = rtris[kr]
                ymin_t = float(min(tri[0][1], tri[1][1], tri[2][1])) - 0.6
                ymax_t = float(max(tri[0][1], tri[1][1], tri[2][1])) + 0.6
                if ymin_t <= wy <= ymax_t:
                    return False
    return True


def _pt_in_box(pt, box) -> bool:
    if not isinstance(box, dict) or "min" not in box or "max" not in box:
        return False
    mn, mx = box["min"], box["max"]
    return bool(mn and mx and all(float(mn[k]) <= float(pt[k]) <= float(mx[k]) for k in range(3)))


def _polyline_len(pts) -> float:
    if not pts or len(pts) < 2:
        return 0.0
    return float(sum(math.dist(a, b) for a, b in zip(pts, pts[1:])))


def _scoped_goals_for_req(req: dict) -> set[str]:
    gid = str(req.get("goalId") or "")
    scoped = {gid} if gid else set()
    if gid.startswith("visit.return:"):
        anchor = gid[len("visit.return:"):]
        vp = _jcached(_GUIDES_DIR / "visit-plans.json")
        for visit in (vp.get("plans") or ()):
            if (visit.get("exit") or {}).get("anchorStepId") == anchor:
                scoped.update(str(x) for x in (visit.get("stepIds") or ()))
    return scoped


def compute_graph_sources(world: str) -> dict[str, int]:
    """Return mtime provenance dict (zero manual surface patches in pure player-navmesh mode)."""
    out: dict[str, int] = {}
    base = _NAVMESH_ROOT.parent.resolve()
    nm = _sf.resolve_navmesh_file(_NAVMESH_ROOT / f"{world}.json")
    if nm is not None:
        out[nm.resolve().relative_to(base).as_posix()] = nm.stat().st_mtime_ns
    if not _is_dev_strict():
        srs = _jcached(_GUIDES_DIR / "source-reviewed-surfaces.json")
        shared_groups = (
            {"m21_00_00_00", "m21_01_00_00", "m21_02_00_00"},
            {"m12_02_00_00", "m12_07_00_00"},
        )
        allowed_maps = {world}
        for grp in shared_groups:
            if world in grp:
                allowed_maps |= grp
        for s in (srs.get("surfaces") or ()):
            if s.get("status") == "source_reviewed" and s.get("map") in allowed_maps and s.get("file"):
                fp = _sf.resolve_navmesh_file((_GUIDES_DIR / s["file"]).resolve())
                if fp is not None:
                    try:
                        out[fp.relative_to(base).as_posix()] = fp.stat().st_mtime_ns
                    except ValueError:
                        pass
    return out


# Single-mechanism exemption (ticket 20261226-171128-adac32de): forge.m42_02.gate2-ride
# is the toggleable sluice gate AEG449_016_0501 itself (asset:42021603 == door:42020601),
# so riding it must not be blocked by its own closed-gate box while keeping plain walks gated.
_SPECIAL_RIDDEN_DOOR_EXEMPTIONS: dict[str, str] = {
    "asset:42021603": "door:42020601",
}


def _ridden_lift_pids(actions_or_sources) -> set[str]:
    """Extract platform numeric IDs ('10001510' from 'lift:10001510') for ridden lifts."""
    pids: set[str] = set()
    lt_doc = _jcached(_GUIDES_DIR / "lift-traces.json")
    trace_to_lift = {
        str(r.get("id")): str(r.get("liftId") or "")
        for r in (lt_doc.get("traces") or ())
        if isinstance(r, dict) and r.get("id")
    }
    for item in actions_or_sources:
        if isinstance(item, dict):
            if item.get("kind") not in ("lift_a", "lift_b"):
                continue
            cands = (item.get("liftId"), item.get("transport"), item.get("source"), item.get("id"))
        else:
            cands = (item,)
        for raw in cands:
            s = str(raw or "")
            if not s:
                continue
            base = s.split(":")[0] if not s.startswith("lift:") else s
            if base in trace_to_lift:
                s = trace_to_lift[base]
            if s.startswith("lift:"):
                parts = s.split(":")
                if len(parts) >= 2 and parts[1]:
                    pids.add(parts[1])
            elif s in _SPECIAL_RIDDEN_DOOR_EXEMPTIONS:
                pids.add(s)
    return pids


def filter_doors_for_ridden_lifts(doors: list[dict], ridden_pids: set[str]) -> list[dict]:
    if not ridden_pids:
        return doors
    exempt_dids = {_SPECIAL_RIDDEN_DOOR_EXEMPTIONS[p] for p in ridden_pids if p in _SPECIAL_RIDDEN_DOOR_EXEMPTIONS}
    out = []
    for d in doors:
        did = str(d.get("id") or "")
        if did.startswith("liftshaft:"):
            parts = did.split(":")
            if len(parts) >= 3 and parts[2] in ridden_pids:
                continue
        elif did in exempt_dids:
            continue
        out.append(d)
    return out


def augment_closed_threshold_doors(
    doors: list[dict],
    req: dict | None,
    world: str | None,
    *,
    preview_door_flags: set[str] | None = None,
) -> list[dict]:
    """Synthesize closed doorway barriers for unopened reusablePhysicalPassage / entrance-operations walk_gap thresholds
    that have no explicit box in door-links.json (e.g. Sellen cellar 1044368540, Summonwater seal 1045390570)."""
    if req is None or not world:
        return doors
    open_str = {str(x).strip() for x in (req.get("openEntranceFlags") or ()) if str(x).strip()}
    if preview_door_flags:
        open_str |= {str(x).strip() for x in preview_door_flags if str(x).strip()}
    covered_flags = {str(d.get("openFlag") or "") for d in doors if d.get("openFlag")}
    eop_doc = _jcached(_GUIDES_DIR / "entrance-operations.json")
    eflags = {str(o.get("openFlag") or "") for o in (eop_doc.get("operations") or ()) if o.get("openFlag")}
    tl_doc = _jcached(_GUIDES_DIR / "traversal-links.json")
    scoped_goals = _scoped_goals_for_req(req)
    extra = []
    for link in (tl_doc.get("links") or ()):
        if link.get("status") != "released" or link.get("map") != world or link.get("kind") != "walk_gap":
            continue
        req_fl = str(link.get("requiredOpenFlag") or "").strip()
        if not req_fl or req_fl == "60100" or req_fl.endswith("0800"):
            continue
        if req_fl in open_str or req_fl in covered_flags:
            continue
        if not (link.get("reusablePhysicalPassage") or req_fl in eflags):
            continue
        gids = link.get("goalIds")
        if gids and not link.get("reusablePhysicalPassage") and not scoped_goals.intersection(gids):
            continue
        frm, to = link.get("from"), link.get("to")
        if not (isinstance(frm, list) and isinstance(to, list) and len(frm) == 3 and len(to) == 3):
            continue
        dx = float(to[0]) - float(frm[0])
        dy = float(to[1]) - float(frm[1])
        dz = float(to[2]) - float(frm[2])
        dh = math.hypot(dx, dz)
        if not (0.05 <= dh <= 2.2 and abs(dy) <= 0.65):
            continue
        yaw = math.degrees(math.atan2(dx, dz))
        extra.append({
            "id": f"threshold:{link['id']}",
            "map": world,
            "position": [0.5 * (float(frm[0]) + float(to[0])), min(float(frm[1]), float(to[1])) - 0.15, 0.5 * (float(frm[2]) + float(to[2]))],
            "yaw": yaw,
            "halfWidth": 1.45,
            "height": 2.6,
            "halfDepth": max(0.35, 0.55 * dh),
            "openFlag": req_fl,
            "state": "closed",
            "staticBarrier": False,
        })
    return doors + extra if extra else doors


def split_projected_doors(
    raw_doors: list[dict],
    *,
    req: dict | None = None,
    world: str | None = None,
    preview_door_flags: set[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Separate bossarena seal records from physical/fog door blockers (never treating entryDoor as a wall)."""
    arenas = [d for d in raw_doors if d.get("arenaFaces")]
    # Exclude AEG099_231_9005 (hkx_L camera/bullet sheet only, zero hkx_H player collision; proven passable by native navmesh & live trace-20261111-090009-930)
    doors = [d for d in raw_doors if not d.get("arenaFaces") and d.get("id") != "static:m20_00_00_00:AEG099_231_9005"]
    if req is not None and world:
        doors = augment_closed_threshold_doors(doors, req, world, preview_door_flags=preview_door_flags)
    return arenas, doors


def violates_arena_entry_seal(points: list[list[float]], arenas: list[dict], crosses_door_fn) -> bool:
    """When Boss is alive and entry fog is active, entering the arena from outside MUST cross entryDoor."""
    if not arenas or not points or len(points) < 2:
        return False
    p_start = points[0]
    p_end = points[-1]
    for ar in arenas:
        entry = ar.get("entryDoor")
        faces = ar.get("arenaFaces") or ()
        if not entry or not faces:
            continue
        f_arr = np.asarray(faces, dtype=np.float64)
        d_s = float(np.min(np.linalg.norm(f_arr - np.asarray(p_start, dtype=np.float64), axis=1)))
        d_e = float(np.min(np.linalg.norm(f_arr - np.asarray(p_end, dtype=np.float64), axis=1)))
        # Start outside arena (>3.0m from all arena face centroids) and end inside arena (<=3.5m)
        if d_s > 3.0 and d_e <= 3.5:
            if not any(crosses_door_fn(a, b, entry) for a, b in zip(points, points[1:])):
                return True
    return False


def crosses_any_active_entry_fog(points: list[list[float]], raw_doors: list[dict], crosses_door_fn) -> bool:
    if not points or len(points) < 2:
        return False
    for d in raw_doors:
        if d.get("arenaFaces") and d.get("entryDoor"):
            entry = d["entryDoor"]
            if any(crosses_door_fn(a, b, entry) for a, b in zip(points, points[1:])):
                return True
    return False


def _clamp_in_poly(b, offset, poly: int, pt, inset: float = 0.05):
    w = np.asarray(pt, float) + offset
    if hasattr(b, "clamp_in_poly_world"):
        cw = b.clamp_in_poly_world(poly, float(w[0]), float(w[1]), float(w[2]), inset=inset)
        return np.asarray(cw, float) - offset
    x0, x1 = float(b.rx0[poly]), float(b.rx1[poly])
    z0, z1 = float(b.rz0[poly]), float(b.rz1[poly])
    ix = min(inset, max(0.0, (x1 - x0) * 0.25))
    iz = min(inset, max(0.0, (z1 - z0) * 0.25))
    wx = min(max(float(w[0]), x0 + ix), x1 - ix)
    wz = min(max(float(w[2]), z0 + iz), z1 - iz)
    floor = b.floor_at(wx, float(w[1]), wz, up=1.5, down=1.5)
    if floor is None:
        floor = b.floor_at(wx, float(b.cy[poly]), wz, up=1.5, down=1.5)
    wy = float(b.cy[poly]) if floor is None else float(floor)
    return np.array([wx, wy, wz], float) - offset


def _fv_canonical_ids() -> set[str]:
    fv_path = _NAV_DIR.parents[2] / "claude" / "regression" / "field-verified-links.json"
    doc = _jcached(fv_path)
    return {str(x.get("id")) for x in (doc.get("links") or ()) if isinstance(x, dict) and x.get("id")}


def _separated_poly_components(mesh) -> tuple[np.ndarray | None, set[tuple[int, int]]]:
    cached = getattr(mesh, "_sep_comp_cache", None)
    if cached is not None:
        return cached
    sep_doc = _jcached(_NAVMESH_ROOT / "surface-separations.json")
    mids_s = set(getattr(mesh, "sub_mids", (mesh.mid,)))
    rules = [r for r in (sep_doc.get("rules") or ()) if r.get("map") in mids_s]
    if not rules:
        res = (None, set())
        setattr(mesh, "_sep_comp_cache", res)
        return res
    from scipy.sparse.csgraph import connected_components
    n_poly = mesh.block.n
    nwalk = len(mesh.src) - mesh.ledges_used
    w_src = mesh.src[:nwalk]
    w_dst = mesh.dst[:nwalk]
    g_walk = csr_matrix((np.ones(len(w_src), dtype=np.int8), (w_src, w_dst)), shape=(n_poly, n_poly))
    _, labels = connected_components(g_walk, directed=False)
    pairs: set[tuple[int, int]] = set()
    for r in rules:
        pa, pb = mesh.snap([r["a"], r["b"]], 0.6)
        if pa >= 0 and pb >= 0:
            ca, cb = int(labels[pa]), int(labels[pb])
            if ca != cb:
                pairs.add((ca, cb))
                pairs.add((cb, ca))
    res = (labels, pairs)
    setattr(mesh, "_sep_comp_cache", res)
    return res


_M34_12_GRAPH_CACHE = None


def _m34_12_standing_endpoint(req_t) -> list[float] | None:
    global _M34_12_GRAPH_CACHE
    try:
        if _M34_12_GRAPH_CACHE is None:
            import route_server as rs
            nm = _sf.resolve_navmesh_file(_NAVMESH_ROOT / "m34_12_00_00.json")
            if nm is None:
                return None
            _M34_12_GRAPH_CACHE = rs.Graph([nm])
        near = _M34_12_GRAPH_CACHE.nearest(np.asarray(req_t, dtype=np.float64))
        if near is not None:
            return [float(v) for v in near[2]]
    except Exception:
        return None
    return None


def _edge_detail(edge, reverse: bool, req: dict):
    """Extract (line_pts_np, segment_kinds, seg_action_dicts) with full route_server action fidelity."""
    from lift_shafts import footprint
    from lift_traces import two_way

    row = edge.row
    lid = str(row.get("id") or "")
    open_flags = set(req.get("openEntranceFlags") or ())
    live_lifts = {str(x.get("id")): str(x.get("state") or "unknown") for x in (req.get("lifts") or ()) if isinstance(x, dict)}

    if edge.kind == "lift" and row.get("rideGeometry"):
        line = list(row["rideGeometry"])
        kinds = list(row["rideKinds"])
    elif edge.kind == "trace_lift":
        line = list(row["points"])
        bstate = str(row.get("boardingState") or "a")
        kinds = list(row.get("segmentKinds") or [f"lift_{bstate}"] * (len(line) - 1))
    elif edge.kind == "lift":
        from lift_shafts import canonical_lift_polyline
        a, b = edge.start, edge.end
        fpos_row = row.get("fromPosition")
        fshift = (float(a[0]) - float(fpos_row[0]), float(a[2]) - float(fpos_row[2])) if isinstance(fpos_row, (list, tuple)) and len(fpos_row) >= 3 else None
        line = canonical_lift_polyline(_GUIDES_DIR.parents[3], row, a, b, frame_shift=fshift)
        kinds = ["lift_a"] * (len(line) - 1)
    else:
        line = list(row.get("points") or [edge.start, edge.end])
        default = {"ladder": "ladder", "door": "walk", "cyclic": "lift_b", "waygate": "waygate", "transport": "transport"}.get(edge.kind, row.get("kind", "walk_gap"))
        kinds = list(row.get("segmentKinds") or [default] * (len(line) - 1))

    if len(kinds) != len(line) - 1:
        return None

    seg_link_ids = list(row.get("segmentLinkIds") or ())
    if reverse:
        line = line[::-1]
        kinds = ["lift_b" if k == "lift_a" else ("lift_a" if k == "lift_b" else k) for k in kinds[::-1]]
        if seg_link_ids and len(seg_link_ids) == len(kinds):
            seg_link_ids = seg_link_ids[::-1]
    if edge.kind == "trace_lift":
        _b0_cl = str(row.get("boardingState") or "a")
        _bd_cl = ("b" if _b0_cl == "a" else "a") if reverse else _b0_cl
        _lid_cl = str(row.get("liftId") or "")
        _call_pt = row.get("callToApproach") if reverse else row.get("callFromApproach")
        if (
            isinstance(_call_pt, (list, tuple))
            and len(_call_pt) == 3
            and live_lifts.get(_lid_cl, "unknown") not in (_bd_cl, "moving")
            and math.dist([float(v) for v in _call_pt], [float(v) for v in line[0]]) > 0.25
        ):
            line = [[float(v) for v in _call_pt], *line]
            kinds = [f"lift_{_bd_cl}", *kinds]
            if seg_link_ids:
                seg_link_ids = [f"{lid}:call", *seg_link_ids]

    has_explicit_points = bool(row.get("points"))
    meta_list = []
    for i, k in enumerate(kinds):
        if k in (None, "", "walk"):
            meta_list.append(None)
            continue
        if seg_link_ids and i < len(seg_link_ids):
            act_id = str(seg_link_ids[i])
        elif edge.kind == "trace_lift":
            act_id = f"{lid}:{'return' if reverse else 'forward'}:{i}" if len(kinds) > 1 else f"{lid}:{'return' if reverse else 'forward'}"
        elif edge.kind == "lift":
            act_id = f"{lid}:{'b' if reverse else 'a'}:{i}" if len(kinds) > 1 else f"{lid}:{'b' if reverse else 'a'}"
        elif has_explicit_points:
            act_id = f"{lid}:{i}"
        else:
            act_id = lid

        m = {
            "id": act_id,
            "kind": k,
            "source": lid,
            "ruleId": "",
            "nonRule": not lid.startswith(_GENERIC_PREFIXES),
        }
        if row.get("interaction"):
            m["interaction"] = row["interaction"]
        if row.get("instruction"):
            m["instruction"] = row["instruction"]
        if row.get("difficulty"):
            m["difficulty"] = row["difficulty"]
        if row.get("scriptedFall"):
            m["scriptedFall"] = True
        if row.get("requiredMovingPassage"):
            m["requiredMovingPassage"] = row["requiredMovingPassage"]
        if row.get("nativeEdgeId"):
            m["nativeEdgeId"] = row["nativeEdgeId"]
        if edge.kind == "cyclic":
            m["cyclicId"] = lid
            if row.get("instruction"):
                m["operation"] = row["instruction"]
        elif edge.kind in ("waygate", "transport"):
            m["teleportKind"] = edge.kind
            m["operation"] = row.get("instruction") or ("调查前方传送门前往目标区域。" if edge.kind == "waygate" else "调查前方传送装置前往目标区域。")
        elif edge.kind == "lift":
            m["liftId"] = lid
        elif edge.kind == "trace_lift":
            b0 = str(row.get("boardingState") or "a")
            boarding = ("b" if b0 == "a" else "a") if reverse else b0
            lift_id = str(row.get("liftId") or "")
            m.update(
                transport=lid,
                liftId=lift_id,
                transportState=live_lifts.get(lift_id, "unknown"),
                boardingState=boarding,
                twoWayCall=two_way(lift_id, open_flags),
                operatorControlled=bool(row.get("operatorControlled", False)),
                operation=row.get("instruction"),
                points=[[float(v) for v in p] for p in line],
            )
        meta_list.append(m)

    return np.asarray(line, dtype=np.float64), kinds, lid, meta_list


def _planner_checkpoint() -> None:
    try:
        import planner_jobs
        planner_jobs.checkpoint()
    except ImportError:
        pass


_BCACHE_SCHEMA = "ernav-bcache-v1-r226r3"
_BCACHE_MMAP_ARRAYS = (
    "cost_full",
    "w_dcy",
    "steep_sill_mask",
    "cell_order",
    "cell_key_sorted",
    "arc_x_lo",
    "arc_x_hi",
    "mid_x",
    "mid_y",
    "mid_z",
    "dedup_idx",
)


def _bcache_path_for(mesh):
    cp = getattr(mesh, "_cache_path", None)
    if cp is None:
        return None
    sub_mids = tuple(getattr(mesh, "sub_mids", (mesh.mid,)))
    if len(sub_mids) == 1:
        return cp.with_name(f"{cp.stem}.bcache-v1.npz")
    if len(sub_mids) > 1:
        return cp.with_name(f"combined_{'+'.join(sub_mids)}.bcache-v1.npz")
    return None


def _bcache_mmap_dir_for(bc_path: pathlib.Path) -> pathlib.Path:
    return bc_path.with_suffix(".mmap-v1")


def _write_bcache_mmap(
    bc_dir: pathlib.Path,
    *,
    nbase: int,
    nwalk: int,
    sub_mids: tuple[str, ...],
    cost_full: np.ndarray,
    w_dcy: np.ndarray,
    steep_sill_mask: np.ndarray,
    cell_order: np.ndarray,
    cell_key_sorted: np.ndarray,
    arc_x_lo: np.ndarray,
    arc_x_hi: np.ndarray,
    mid_x: np.ndarray,
    mid_y: np.ndarray,
    mid_z: np.ndarray,
    dedup_idx: np.ndarray,
    roof_bridges: list[tuple[int, int, np.ndarray, np.ndarray, float]],
) -> None:
    """Persist base-edge cache as individual .npy files for zero-copy mmap_mode='r' loading.

    Quantizes cost_full through float32->float64 so loaded values are bit-identical to legacy
    .bcache-v1.npz while allowing direct float64 memmap reads without heap allocation on reload.
    """
    tmp_dir = bc_dir.with_name(f".{bc_dir.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        bc_dir.parent.mkdir(parents=True, exist_ok=True)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        arrays = {
            "cost_full": cost_full.astype(np.float32, copy=False).astype(np.float64, copy=False),
            "w_dcy": w_dcy.astype(np.float32, copy=False),
            "steep_sill_mask": steep_sill_mask.astype(bool, copy=False),
            "cell_order": cell_order.astype(np.int32, copy=False),
            "cell_key_sorted": cell_key_sorted.astype(np.int64, copy=False),
            "arc_x_lo": arc_x_lo.astype(np.float32, copy=False),
            "arc_x_hi": arc_x_hi.astype(np.float32, copy=False),
            "mid_x": mid_x.astype(np.float32, copy=False),
            "mid_y": mid_y.astype(np.float32, copy=False),
            "mid_z": mid_z.astype(np.float32, copy=False),
            "dedup_idx": dedup_idx.astype(np.int32, copy=False),
        }
        for name, arr in arrays.items():
            np.save(tmp_dir / f"{name}.npy", arr, allow_pickle=False)
        has_rb = bool(roof_bridges)
        if has_rb:
            np.save(tmp_dir / "rb_uv.npy", np.asarray([(r[0], r[1]) for r in roof_bridges], dtype=np.int32), allow_pickle=False)
            np.save(tmp_dir / "rb_pa.npy", np.asarray([r[2] for r in roof_bridges], dtype=np.float64), allow_pickle=False)
            np.save(tmp_dir / "rb_pb.npy", np.asarray([r[3] for r in roof_bridges], dtype=np.float64), allow_pickle=False)
            np.save(tmp_dir / "rb_w.npy", np.asarray([r[4] for r in roof_bridges], dtype=np.float64), allow_pickle=False)
        meta = {
            "schema": _BCACHE_SCHEMA,
            "nbase": int(nbase),
            "nwalk": int(nwalk),
            "sub_mids": list(sub_mids),
            "has_rb": has_rb,
        }
        (tmp_dir / "meta.json").write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
        if bc_dir.exists():
            shutil.rmtree(bc_dir, ignore_errors=True)
        if not bc_dir.exists():
            os.rename(tmp_dir, bc_dir)
    except MemoryError:
        raise
    except Exception as _ex_wm:
        if _ex_wm.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
            raise
    finally:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _load_bcache_mmap(bc_dir: pathlib.Path, *, nbase: int, nwalk: int, sub_mids: tuple[str, ...]):
    """Load directory-backed mmap base-edge cache; returns tuple of arrays + roof_bridges or None."""
    meta_path = bc_dir / "meta.json"
    if not meta_path.is_file():
        return None
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if (
        meta.get("schema") != _BCACHE_SCHEMA
        or int(meta.get("nbase", -1)) != nbase
        or int(meta.get("nwalk", -1)) != nwalk
    ):
        return None
    if len(sub_mids) > 1 and tuple(str(x) for x in (meta.get("sub_mids") or ())) != sub_mids:
        return None
    loaded = {}
    for name in _BCACHE_MMAP_ARRAYS:
        fp = bc_dir / f"{name}.npy"
        if not fp.is_file():
            return None
        loaded[name] = np.load(fp, mmap_mode="r", allow_pickle=False)
    if (
        len(loaded["cost_full"]) != nbase
        or loaded["cost_full"].dtype != np.float64
        or len(loaded["w_dcy"]) != nwalk
        or len(loaded["steep_sill_mask"]) != nwalk
        or loaded["steep_sill_mask"].dtype != np.bool_
        or len(loaded["arc_x_lo"]) != nbase
        or len(loaded["arc_x_hi"]) != nbase
        or len(loaded["mid_x"]) != nbase
        or len(loaded["mid_y"]) != nbase
        or len(loaded["mid_z"]) != nbase
    ):
        return None
    roof_bridges: list[tuple[int, int, np.ndarray, np.ndarray, float]] = []
    if meta.get("has_rb"):
        rb_uv = np.load(bc_dir / "rb_uv.npy", allow_pickle=False)
        rb_pa = np.load(bc_dir / "rb_pa.npy", allow_pickle=False)
        rb_pb = np.load(bc_dir / "rb_pb.npy", allow_pickle=False)
        rb_w = np.load(bc_dir / "rb_w.npy", allow_pickle=False)
        roof_bridges = [
            (int(rb_uv[i, 0]), int(rb_uv[i, 1]), rb_pa[i], rb_pb[i], float(rb_w[i]))
            for i in range(len(rb_uv))
        ]
    return (
        loaded["cost_full"],
        loaded["w_dcy"],
        loaded["steep_sill_mask"],
        loaded["cell_order"],
        loaded["cell_key_sorted"],
        loaded["arc_x_lo"],
        loaded["arc_x_hi"],
        loaded["mid_x"],
        loaded["mid_y"],
        loaded["mid_z"],
        loaded["dedup_idx"],
        roof_bridges,
    )


def _ledge_anchor_col(anchors, col: int) -> np.ndarray:
    """Zero-copy slice for (N, 2, 3) ndarray ledge_anchors; falls back to list comp for mock/non-ndarray lists."""
    if isinstance(anchors, np.ndarray) and anchors.ndim == 3:
        return np.asarray(anchors[:, col], dtype=np.float64)
    return np.asarray([la[col] for la in anchors], dtype=np.float64)


def _get_mesh_base_cache(mesh) -> dict:
    cached = getattr(mesh, "_base_edge_cache", None)
    if cached is not None:
        return cached
    _planner_checkpoint()
    src = mesh.src
    dst = mesh.dst
    centres = mesh.centres
    nbase = len(src)
    nwalk = nbase - mesh.ledges_used

    bc_path = _bcache_path_for(mesh)
    bc_dir = _bcache_mmap_dir_for(bc_path) if bc_path is not None else None
    sub_mids_bc = tuple(getattr(mesh, "sub_mids", (mesh.mid,)))
    loaded_static = False
    loaded_from_mmap = False
    roof_bridges: list[tuple[int, int, np.ndarray, np.ndarray, float]] = []
    if bc_dir is not None and bc_dir.is_dir() and nbase > 0:
        try:
            mm_res = _load_bcache_mmap(bc_dir, nbase=nbase, nwalk=nwalk, sub_mids=sub_mids_bc)
            if mm_res is not None:
                (
                    cost_full,
                    w_dcy,
                    steep_sill_mask,
                    cell_order,
                    cell_key_sorted,
                    arc_x_lo,
                    arc_x_hi,
                    mid_x_f32,
                    mid_y,
                    mid_z_f32,
                    dedup_idx,
                    roof_bridges,
                ) = mm_res
                loaded_static = True
                loaded_from_mmap = True
        except MemoryError:
            raise
        except Exception as _ex_mm:
            if _ex_mm.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
                raise
            loaded_static = False
            loaded_from_mmap = False

    if not loaded_static and bc_path is not None and bc_path.is_file() and nbase > 0:
        try:
            with np.load(bc_path, allow_pickle=False) as zb:
                sub_ok = (len(sub_mids_bc) == 1) or (
                    "sub_mids" in zb.files and tuple(str(x) for x in zb["sub_mids"]) == sub_mids_bc
                )
                if (
                    sub_ok
                    and "schema" in zb.files
                    and str(zb["schema"][0]) == _BCACHE_SCHEMA
                    and int(zb["nbase"][0]) == nbase
                    and int(zb["nwalk"][0]) == nwalk
                ):
                    cost_full = zb["cost_full"].astype(np.float64, copy=False)
                    w_dcy = zb["w_dcy"]
                    steep_sill_mask = zb["steep_sill_mask"].astype(bool, copy=False)
                    cell_order = zb["cell_order"]
                    cell_key_sorted = zb["cell_key_sorted"]
                    arc_x_lo = zb["arc_x_lo"]
                    arc_x_hi = zb["arc_x_hi"]
                    mid_x_f32 = zb["mid_x"]
                    mid_y = zb["mid_y"]
                    mid_z_f32 = zb["mid_z"]
                    dedup_idx = zb["dedup_idx"]
                    if "rb_uv" in zb.files and len(zb["rb_uv"]):
                        rb_uv, rb_pa, rb_pb, rb_w = zb["rb_uv"], zb["rb_pa"], zb["rb_pb"], zb["rb_w"]
                        roof_bridges = [
                            (int(rb_uv[i, 0]), int(rb_uv[i, 1]), rb_pa[i], rb_pb[i], float(rb_w[i]))
                            for i in range(len(rb_uv))
                        ]
                    loaded_static = True
        except MemoryError:
            raise
        except Exception as _ex_bc:
            if _ex_bc.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
                raise
            loaded_static = False

    if not loaded_static:
        if nbase:
            cs = centres[src]
            cd = centres[dst]
            cost_full = np.linalg.norm(cs - cd, axis=1)
            if nwalk > 0:
                w_dcy = (cd[:nwalk, 1] - cs[:nwalk, 1]).astype(np.float32)
                w_dh = np.hypot(cd[:nwalk, 0] - cs[:nwalk, 0], cd[:nwalk, 2] - cs[:nwalk, 2]).astype(np.float32)
                steep_sill_mask = (
                    (np.abs(w_dcy) >= 0.56)
                    | ((np.abs(w_dcy) >= 0.49) & (np.abs(w_dcy) / np.maximum(w_dh, 0.25) >= 0.78))
                    | ((np.abs(w_dcy) >= 0.41) & (np.abs(w_dcy) / np.maximum(w_dh, 0.25) >= 0.88))
                )
                blk_m = getattr(mesh, "block", None)
                if blk_m is not None and hasattr(blk_m, "rx0"):
                    su_w, dv_w = src[:nwalk], dst[:nwalk]
                    ox0_w = np.maximum(blk_m.rx0[su_w], blk_m.rx0[dv_w])
                    ox1_w = np.minimum(blk_m.rx1[su_w], blk_m.rx1[dv_w])
                    oz0_w = np.maximum(blk_m.rz0[su_w], blk_m.rz0[dv_w])
                    oz1_w = np.minimum(blk_m.rz1[su_w], blk_m.rz1[dv_w])
                    # R208: exact portal-interval walk distance prevents elongated strip centers
                    # from inflating transverse crossings while keeping all sill/clearance guards intact.
                    wx_su = blk_m.rx1[su_w] - blk_m.rx0[su_w]
                    wz_su = blk_m.rz1[su_w] - blk_m.rz0[su_w]
                    wx_dv = blk_m.rx1[dv_w] - blk_m.rx0[dv_w]
                    wz_dv = blk_m.rz1[dv_w] - blk_m.rz0[dv_w]
                    elong_su = (np.maximum(wx_su, wz_su) >= 4.0) & (np.maximum(wx_su, wz_su) >= 4.0 * np.maximum(0.1, np.minimum(wx_su, wz_su)))
                    elong_dv = (np.maximum(wx_dv, wz_dv) >= 4.0) & (np.maximum(wx_dv, wz_dv) >= 4.0 * np.maximum(0.1, np.minimum(wx_dv, wz_dv)))
                    touch_w = (ox0_w <= ox1_w + 0.05) & (oz0_w <= oz1_w + 0.05) & (elong_su | elong_dv) & (np.abs(w_dcy) <= 0.35)
                    if np.any(touch_w):
                        cx_su, cx_dv = blk_m.cx[su_w], blk_m.cx[dv_w]
                        cz_su, cz_dv = blk_m.cz[su_w], blk_m.cz[dv_w]
                        dx_pw = (
                            np.maximum(0.0, np.maximum(ox0_w - cx_su, cx_su - ox1_w))
                            + np.maximum(0.0, np.maximum(ox0_w - cx_dv, cx_dv - ox1_w))
                        )
                        dz_pw = (
                            np.maximum(0.0, np.maximum(oz0_w - cz_su, cz_su - oz1_w))
                            + np.maximum(0.0, np.maximum(oz0_w - cz_dv, cz_dv - oz1_w))
                        )
                        d_port_w = np.sqrt(dx_pw * dx_pw + w_dcy.astype(np.float64) ** 2 + dz_pw * dz_pw)
                        cost_full[:nwalk] = np.where(touch_w, np.maximum(0.05, d_port_w), cost_full[:nwalk])
                    corner_only_step = (ox1_w <= ox0_w + 0.01) & (oz1_w <= oz0_w + 0.01) & (np.abs(w_dcy) >= 0.35)
                    narrow_portal_step = (
                        (np.maximum(ox1_w - ox0_w, oz1_w - oz0_w) <= 0.26)
                        & (np.abs(w_dcy) >= 0.45)
                        & (np.abs(w_dcy) / np.maximum(w_dh, 0.25) >= 0.70)
                    )
                    if np.any(corner_only_step) or np.any(narrow_portal_step):
                        steep_sill_mask = steep_sill_mask | corner_only_step | narrow_portal_step
                if np.any(steep_sill_mask):
                    cost_full[:nwalk] = np.where(steep_sill_mask, cost_full[:nwalk] + 52.0, cost_full[:nwalk])
                if blk_m is not None and hasattr(blk_m, "cells") and hasattr(blk_m, "first") and blk_m.bw > 0 and blk_m.bh > 0:
                    non_touch = np.flatnonzero((ox0_w > ox1_w + 0.01) | (oz0_w > oz1_w + 0.01))
                    if len(non_touch):
                        mx_nt = 0.5 * (ox0_w[non_touch] + ox1_w[non_touch])
                        mz_nt = 0.5 * (oz0_w[non_touch] + oz1_w[non_touch])
                        my_nt = 0.5 * (blk_m.cy[su_w[non_touch]] + blk_m.cy[dv_w[non_touch]])
                        cxi = np.floor((mx_nt - blk_m.ox) / blk_m.cs).astype(np.int64)
                        czi = np.floor((mz_nt - blk_m.oz) / blk_m.cs).astype(np.int64)
                        inb_nt = (cxi >= 0) & (cxi < blk_m.bw) & (czi >= 0) & (czi < blk_m.bh)
                        ib_nt = np.flatnonzero(inb_nt)
                        if len(ib_nt):
                            cid_nt = czi[ib_nt] * blk_m.bw + cxi[ib_nt]
                            f0_nt = blk_m.first[cid_nt]
                            cnt_nt = blk_m.first[cid_nt + 1] - f0_nt
                            has_ok_nt = np.zeros(len(ib_nt), dtype=bool)
                            max_d_nt = int(cnt_nt.max()) if len(cnt_nt) else 0
                            act_nt = np.flatnonzero(cnt_nt > 0)
                            poly_nt = blk_m.cells["poly"]
                            flr_nt = blk_m.cells["floor"]
                            my_ib = my_nt[ib_nt]
                            for d_nt in range(max_d_nt):
                                if not len(act_nt):
                                    break
                                if d_nt > 0:
                                    act_nt = act_nt[(cnt_nt[act_nt] > d_nt) & (~has_ok_nt[act_nt])]
                                    if not len(act_nt):
                                        break
                                k_nt = f0_nt[act_nt] + d_nt
                                ok_d = (poly_nt[k_nt] >= 0) & (np.abs(flr_nt[k_nt] - my_ib[act_nt]) <= 1.2)
                                if np.any(ok_d):
                                    has_ok_nt[act_nt[ok_d]] = True
                            bad_nt = ib_nt[~has_ok_nt]
                            if len(bad_nt):
                                cost_full[non_touch[bad_nt]] += 22.0
                _planner_checkpoint()
                import ernav_router as _er_p01
                cost_full[:nwalk] = _er_p01.compute_dungeon_clearance_edge_cost(
                    blk_m, src[:nwalk], dst[:nwalk], cost_full[:nwalk], nwalk=nwalk, clr_cost=DUNGEON_CLR_COST
                )
            else:
                w_dcy = np.empty(0, dtype=np.float32)
                steep_sill_mask = np.empty(0, dtype=bool)
            if mesh.ledges_used:
                _planner_checkpoint()
                anchor = mesh.ledge_anchors
                lk = mesh.ledge_kind
                drop_h = np.maximum(0.0, mesh.ledge_drop)
                rise_h = np.maximum(0.0, -mesh.ledge_drop)
                l_dcy = (cd[nwalk:, 1] - cs[nwalk:, 1]).astype(np.float32)
                l_steep_walk = (lk == "walk") & (np.abs(l_dcy) >= 0.38)
                # R196 + R226r2 (Farum Azula baked-drop safety): calibrated cost tiers for unreviewed automatic
                # dungeon baked drops (>4.5m / >6m / >8m / >12m + horizontal-reach surcharge) so curated drops,
                # stairs, and lifts are always preferred over dangerous 4-15m automatic plunges.
                _l_dh_all = np.hypot(
                    anchor[:, 1, 0] - anchor[:, 0, 0],
                    anchor[:, 1, 2] - anchor[:, 0, 2],
                )
                l_drop_pen = (
                    85.0
                    + np.minimum(140.0, 3.5 * np.maximum(0.0, drop_h - 2.0) ** 2)
                    + np.where(drop_h > 4.5, 110.0 + 35.0 * (drop_h - 4.5), 0.0)
                    + np.where(drop_h > 6.0, 180.0 + 55.0 * (drop_h - 6.0), 0.0)
                    + np.where(drop_h > 8.0, 1400.0 + 220.0 * (drop_h - 8.0), 0.0)
                    + np.where(drop_h > 12.0, 800.0 + 180.0 * (drop_h - 12.0), 0.0)
                    + np.where(drop_h > 2.0, 40.0 * np.maximum(0.0, _l_dh_all - 1.4), 0.0)
                )
                l_jg_pen = (
                    90.0
                    + 180.0 * np.maximum(0.0, _l_dh_all - 1.8)
                    + np.where(drop_h > 2.5, 60.0 * (drop_h - 2.5), 0.0)
                )
                l_pen = np.where(
                    lk == "walk",
                    np.where(l_steep_walk, 52.0, 0.0),
                    np.where(
                        lk == "drop",
                        l_drop_pen,
                        np.where(lk == "jump_up", 80.0 + np.minimum(24.0, 8.0 * rise_h), l_jg_pen),
                    ),
                )
                # R222r5 (Ticket ext-20261208-182817-e7900bbf): physics-calibrated tiered surcharge on non-torrent
                # dungeon baked jump_up & rising jump_gap edges (handles both single & CombinedDungeonMesh per sub-map).
                import ernav_router as _er_ju
                _blk_m_ju = getattr(mesh, "block", None)
                if hasattr(_blk_m_ju, "poly_offsets") and hasattr(mesh, "sub_mids"):
                    _sub_idx_ju = np.searchsorted(_blk_m_ju.poly_offsets[1:], src[nwalk:], side="right")
                    _t_sub_ju = np.array([sm in _er_ju._TORRENT_DUNGEON_MAPS for sm in mesh.sub_mids], dtype=bool)
                    _is_torrent_ledge = _t_sub_ju[_sub_idx_ju]
                else:
                    _is_torrent_ledge = np.full(len(lk), getattr(mesh, "mid", "") in _er_ju._TORRENT_DUNGEON_MAPS, dtype=bool)
                _onfoot_up_ledge = (~_is_torrent_ledge) & ((lk == "jump_up") | (lk == "jump_gap")) & (rise_h > 0.85)
                if np.any(_onfoot_up_ledge):
                    _l_dh_ju = np.hypot(
                        anchor[_onfoot_up_ledge, 1, 0] - anchor[_onfoot_up_ledge, 0, 0],
                        anchor[_onfoot_up_ledge, 1, 2] - anchor[_onfoot_up_ledge, 0, 2],
                    )
                    l_pen = l_pen.astype(np.float64, copy=True)
                    l_pen[_onfoot_up_ledge] += _er_ju.onfoot_upward_jump_penalty(rise_h[_onfoot_up_ledge], _l_dh_ju)
                # R226r3: Massive soft A* surcharge (instead of hard edge deletion) on non-torrent high-reach abyss drops,
                # downward jump_gaps, and tiny-pad (>4m, <32-cell) drops. Guarantees safe walks/stairs/lifts/curated routes
                # ALWAYS win over abyss pillar leaps (Farum Azula 7a4800f6/a4e02ef4/4f29d71d & Top-5 audit) while preserving
                # single-path pure-navmesh dungeon reachability in STRICT=1 census (zero ready->fail regressions).
                _is_spring_bc = (lk == "spring") | (lk == "spring_drop")
                _abyss_drop_m = (~_is_torrent_ledge) & (~_is_spring_bc) & (lk == "drop") & (drop_h > 2.5) & (_l_dh_all > 2.75)
                _abyss_jg_m = (~_is_torrent_ledge) & (~_is_spring_bc) & (lk == "jump_gap") & (drop_h > 2.5) & (_l_dh_all > 3.20)
                _rc_bc = getattr(_blk_m_ju, "region_cells", None)
                _tiny_hi_drop_m = (
                    (lk != "walk") & (~_is_spring_bc) & (drop_h > 4.0)
                    & ((_rc_bc[src[nwalk:]] < 32) | (_rc_bc[dst[nwalk:]] < 32))
                    if (_rc_bc is not None and len(_rc_bc) == _blk_m_ju.n)
                    else np.zeros(len(lk), dtype=bool)
                )
                if np.any(_abyss_drop_m) or np.any(_abyss_jg_m) or np.any(_tiny_hi_drop_m):
                    l_pen = l_pen.astype(np.float64, copy=True)
                    if np.any(_abyss_drop_m):
                        l_pen[_abyss_drop_m] += 3500.0 + 250.0 * (_l_dh_all[_abyss_drop_m] - 2.75)
                    if np.any(_abyss_jg_m):
                        l_pen[_abyss_jg_m] += 3500.0 + 250.0 * (_l_dh_all[_abyss_jg_m] - 3.20)
                    if np.any(_tiny_hi_drop_m):
                        l_pen[_tiny_hi_drop_m] += 2500.0
                cost_full[nwalk:] = (
                    np.linalg.norm(cs[nwalk:] - anchor[:, 0], axis=1)
                    + np.linalg.norm(anchor[:, 0] - anchor[:, 1], axis=1)
                    + np.linalg.norm(anchor[:, 1] - cd[nwalk:], axis=1)
                    + l_pen
                )
                import ernav_router as _er_p01_l
                cost_full[nwalk:] = _er_p01_l.penalize_wall_piercing_walk_ledges(
                    getattr(mesh, "block", None), mesh.offset, anchor, lk, getattr(mesh, "doors", ()), cost_full[nwalk:]
                )
            _planner_checkpoint()
            mid_x = 0.5 * (cs[:, 0] + cd[:, 0])
            mid_y = (0.5 * (cs[:, 1] + cd[:, 1])).astype(np.float32)
            mid_z = 0.5 * (cs[:, 2] + cd[:, 2])
            mid_x_f32 = mid_x.astype(np.float32)
            mid_z_f32 = mid_z.astype(np.float32)
            gx_c = np.floor(mid_x / 12.0).astype(np.int64) + 32768
            gz_c = np.floor(mid_z / 12.0).astype(np.int64) + 32768
            cell_key = (gx_c << 20) | gz_c
            cell_order = np.argsort(cell_key, kind="mergesort").astype(np.int32)
            cell_key_sorted = cell_key[cell_order]
            arc_x_lo = np.minimum(cs[:, 0], cd[:, 0]).astype(np.float32)
            arc_x_hi = np.maximum(cs[:, 0], cd[:, 0]).astype(np.float32)
            _planner_checkpoint()
            # Packed (src, dst) int64 key + float32 cost lexsort (~2.5x faster than 4-tuple lexsort on 11M edges)
            uv_key = (src.astype(np.int64) << 32) | dst.astype(np.int64)
            base_lex = np.lexsort((cost_full.astype(np.float32, copy=False), uv_key))
            uv_ord = uv_key[base_lex]
            uniq_b = np.r_[True, uv_ord[:-1] != uv_ord[1:]]
            dedup_idx = base_lex[uniq_b].astype(np.int32)
        else:
            cost_full = np.empty(0, dtype=np.float64)
            w_dcy = np.empty(0, dtype=np.float32)
            steep_sill_mask = np.empty(0, dtype=bool)
            cell_order = np.empty(0, dtype=np.int32)
            cell_key_sorted = np.empty(0, dtype=np.int64)
            arc_x_lo = np.empty(0, dtype=np.float32)
            arc_x_hi = np.empty(0, dtype=np.float32)
            mid_x_f32 = np.empty(0, dtype=np.float32)
            mid_y = np.empty(0, dtype=np.float32)
            mid_z_f32 = np.empty(0, dtype=np.float32)
            dedup_idx = np.empty(0, dtype=np.int32)

    sep_labels, sep_pairs = _separated_poly_components(mesh)
    if mesh.ledges_used and sep_labels is not None and sep_pairs:
        l_src_all = src[-mesh.ledges_used:]
        l_dst_all = dst[-mesh.ledges_used:]
        sep_ledge_mask = np.array(
            [(int(sep_labels[u]), int(sep_labels[v])) in sep_pairs for u, v in zip(l_src_all, l_dst_all)],
            dtype=bool,
        )
    else:
        sep_ledge_mask = None

    blk_tp = getattr(mesh, "block", None)
    mesh_links = getattr(mesh, "links", ())
    mesh_pairs = getattr(mesh, "pairs", ())
    tight_pairs: list[tuple[int, int]] = []
    if blk_tp is not None and hasattr(blk_tp, "rx0") and hasattr(blk_tp, "cy") and len(mesh_links) == len(mesh_pairs):
        rx0_b, rx1_b = blk_tp.rx0, blk_tp.rx1
        rz0_b, rz1_b = blk_tp.rz0, blk_tp.rz1
        cy_b = blk_tp.cy
        off_x, off_y, off_z = float(mesh.offset[0]), float(mesh.offset[1]), float(mesh.offset[2])

        from scipy.sparse import csr_matrix as _tp_csr
        from scipy.sparse.csgraph import connected_components as _tp_cc
        _tp_comp = None
        _tp_sizes = None
        if nwalk > 0 and blk_tp.n > 0:
            _g_tp = _tp_csr(
                (np.ones(nwalk, dtype=np.int8), (src[:nwalk], dst[:nwalk])),
                shape=(blk_tp.n, blk_tp.n),
            )
            _, _tp_comp = _tp_cc(_g_tp, directed=False)
            _tp_sizes = np.bincount(_tp_comp)

        def _fast_snap_one(pt_loc, *, r_lim: float = 1.8, y_lim: float = 0.55, prefer_major: bool = False) -> int:
            xw, yw, zw = float(pt_loc[0]) + off_x, float(pt_loc[1]) + off_y, float(pt_loc[2]) + off_z
            cand = np.flatnonzero(
                (rx0_b <= xw + r_lim) & (rx1_b >= xw - r_lim)
                & (rz0_b <= zw + r_lim) & (rz1_b >= zw - r_lim)
                & (cy_b >= yw - y_lim) & (cy_b <= yw + y_lim)
            )
            if not len(cand):
                return -1
            dx = np.maximum(0.0, np.maximum(rx0_b[cand] - xw, xw - rx1_b[cand]))
            dz = np.maximum(0.0, np.maximum(rz0_b[cand] - zw, zw - rz1_b[cand]))
            dh = np.hypot(dx, dz)
            ok = dh <= r_lim
            if not np.any(ok):
                return -1
            cand = cand[ok]
            dh_ok = dh[ok]
            if prefer_major and _tp_comp is not None and _tp_sizes is not None:
                c_sz = _tp_sizes[_tp_comp[cand]]
                max_sz = int(c_sz.max())
                if max_sz >= 64:
                    keep = c_sz >= min(64, max_sz)
                    if np.any(keep):
                        cand = cand[keep]
                        dh_ok = dh_ok[keep]
            inside = dh_ok <= 1e-4
            if np.any(inside):
                cand = cand[inside]
                dh_ok = dh_ok[inside]
            sc = dh_ok + 0.35 * np.abs(cy_b[cand] - yw)
            return int(cand[int(np.argmin(sc))])

        def _is_outside_xz(poly_idx: int, pt_loc) -> bool:
            if poly_idx < 0:
                return True
            xw, zw = float(pt_loc[0]) + off_x, float(pt_loc[2]) + off_z
            return xw < rx0_b[poly_idx] - 1e-3 or xw > rx1_b[poly_idx] + 1e-3 or zw < rz0_b[poly_idx] - 1e-3 or zw > rz1_b[poly_idx] + 1e-3

        for edge_tp, (pa_tp, pb_tp) in zip(mesh_links, mesh_pairs):
            pa_e, pb_e = int(pa_tp), int(pb_tp)
            if edge_tp.kind != "door":
                is_lift_e = edge_tp.kind in ("lift", "trace_lift")
                if is_lift_e:
                    # Lift endpoints are call levers beside doorway frames: keep valid major-component
                    # mesh.pairs snaps so re-snapping never pulls into isolated alcoves or doorway jambs.
                    pa_bad = (
                        pa_e < 0 or pa_e == pb_e
                        or abs(float(cy_b[pa_e]) - off_y - float(edge_tp.start[1])) > 1.6
                        or (_tp_comp is not None and int(_tp_sizes[_tp_comp[pa_e]]) < 64)
                    )
                    if pa_bad:
                        qa_t = _fast_snap_one(edge_tp.start, r_lim=3.6, y_lim=1.6, prefer_major=True)
                        if qa_t >= 0 and (pa_e < 0 or _tp_comp is None or int(_tp_sizes[_tp_comp[qa_t]]) >= int(_tp_sizes[_tp_comp[pa_e]])):
                            pa_e = qa_t
                    pb_bad = (
                        pb_e < 0 or pa_e == pb_e
                        or abs(float(cy_b[pb_e]) - off_y - float(edge_tp.end[1])) > 1.6
                        or (_tp_comp is not None and int(_tp_sizes[_tp_comp[pb_e]]) < 64)
                    )
                    if pb_bad:
                        qb_t = _fast_snap_one(edge_tp.end, r_lim=3.6, y_lim=1.6, prefer_major=True)
                        if qb_t >= 0 and (pb_e < 0 or _tp_comp is None or int(_tp_sizes[_tp_comp[qb_t]]) >= int(_tp_sizes[_tp_comp[pb_e]])):
                            pb_e = qb_t
                else:
                    if pa_e < 0 or pa_e == pb_e or abs(float(cy_b[pa_e]) - off_y - float(edge_tp.start[1])) > 0.55 or _is_outside_xz(pa_e, edge_tp.start):
                        qa_t = _fast_snap_one(edge_tp.start, r_lim=1.8, y_lim=0.55)
                        if qa_t >= 0:
                            pa_e = qa_t
                    if pb_e < 0 or pa_e == pb_e or abs(float(cy_b[pb_e]) - off_y - float(edge_tp.end[1])) > 0.55 or _is_outside_xz(pb_e, edge_tp.end):
                        qb_t = _fast_snap_one(edge_tp.end, r_lim=1.8, y_lim=0.55)
                        if qb_t >= 0:
                            pb_e = qb_t
            tight_pairs.append((pa_e, pb_e))
    else:
        tight_pairs = [(int(a), int(b)) for a, b in mesh_pairs]

    if (
        not loaded_static
        and blk_tp is not None
        and hasattr(blk_tp, "cells")
        and hasattr(blk_tp, "first")
        and getattr(blk_tp, "bw", 0) > 0
        and getattr(blk_tp, "bh", 0) > 0
        and len(getattr(mesh, "sub_mids", (mesh.mid,))) == 1
    ):
        nm_fp = _sf.resolve_navmesh_file(_NAVMESH_ROOT / f"{mesh.mid}.json")
        if nm_fp is not None:
            try:
                _planner_checkpoint()
                nm_doc = _jcached(nm_fp)
                nm_verts = np.asarray(nm_doc.get("vertices") or (), dtype=np.float64)
                nm_polys = nm_doc.get("polygons") or ()
                nm_adj = nm_doc.get("adjacency") or ()
                nm_portals = nm_doc.get("portals") or ()
                if len(nm_verts) and len(nm_polys) == len(nm_adj):
                    fc_nm = np.array(
                        [nm_verts[p].mean(axis=0) if len(p) >= 3 else [0.0, 0.0, 0.0] for p in nm_polys],
                        dtype=np.float64,
                    )
                    fpoly_nm = blk_tp.resolve_many(fc_nm + mesh.offset, r=0.55, up=0.9, down=0.9)
                    # Packed int64 sorted adjacency lookup (~30x faster and 18x less RAM than 11M-tuple Python set)
                    adj_keys_s = np.sort((src.astype(np.int64) << 32) | dst.astype(np.int64)) if len(src) else np.empty(0, dtype=np.int64)
                    n_adj_k = len(adj_keys_s)
                    def _has_adj_uv(u_q: int, v_q: int) -> bool:
                        if not n_adj_k:
                            return False
                        qk = (u_q << 32) | v_q
                        pos = int(np.searchsorted(adj_keys_s, qk))
                        return pos < n_adj_k and int(adj_keys_s[pos]) == qk
                    walk_comp = None
                    if nwalk > 0 and blk_tp.n > 0:
                        from scipy.sparse import csr_matrix
                        from scipy.sparse.csgraph import connected_components
                        _, walk_comp = connected_components(
                            csr_matrix((np.ones(nwalk, dtype=np.int8), (src[:nwalk], dst[:nwalk])), shape=(blk_tp.n, blk_tp.n)),
                            directed=False,
                        )
                    seen_rb: set[tuple[int, int]] = set()
                    for fa_n, nbrs_n in enumerate(nm_adj):
                        u_rb = int(fpoly_nm[fa_n])
                        if u_rb < 0:
                            continue
                        prow_n = nm_portals[fa_n] if fa_n < len(nm_portals) else ()
                        for idx_nb, fb_n in enumerate(nbrs_n or ()):
                            if fb_n <= fa_n or fb_n >= len(fpoly_nm):
                                continue
                            v_rb = int(fpoly_nm[fb_n])
                            if v_rb < 0 or u_rb == v_rb or _has_adj_uv(u_rb, v_rb) or (u_rb, v_rb) in seen_rb:
                                continue
                            if sep_labels is not None and (int(sep_labels[u_rb]), int(sep_labels[v_rb])) in sep_pairs:
                                continue
                            gx_rb = max(0.0, float(blk_tp.rx0[u_rb] - blk_tp.rx1[v_rb]), float(blk_tp.rx0[v_rb] - blk_tp.rx1[u_rb]))
                            gz_rb = max(0.0, float(blk_tp.rz0[u_rb] - blk_tp.rz1[v_rb]), float(blk_tp.rz0[v_rb] - blk_tp.rz1[u_rb]))
                            gap_rb = math.hypot(gx_rb, gz_rb)
                            nm_dy = abs(float(fc_nm[fa_n, 1] - fc_nm[fb_n, 1]))
                            if gap_rb > 1.65:
                                continue
                            has_portal = idx_nb < len(prow_n) and bool(prow_n[idx_nb])
                            pm_rb = nm_verts[prow_n[idx_nb]].mean(axis=0) if has_portal else 0.5 * (fc_nm[fa_n] + fc_nm[fb_n])
                            pa_rb = _clamp_in_poly(blk_tp, mesh.offset, u_rb, pm_rb, inset=0.05)
                            pb_rb = _clamp_in_poly(blk_tp, mesh.offset, v_rb, pm_rb, inset=0.05)
                            d_rb = float(math.hypot(pa_rb[0] - pb_rb[0], pa_rb[2] - pb_rb[2]))
                            dy_rb = abs(float(pa_rb[1] - pb_rb[1]))
                            # Case A: single-span roof-shadowed archway bridge ONLY for legacy single-span blocks (never multi-span ernav-block-3!)
                            _is_multispan_b3 = getattr(blk_tp, "_r193_is_multispan", None)
                            if _is_multispan_b3 is None:
                                _has_ceil_tp = (
                                    hasattr(blk_tp, "cells")
                                    and hasattr(blk_tp.cells, "dtype")
                                    and blk_tp.cells.dtype.names
                                    and ("ceil" in blk_tp.cells.dtype.names)
                                )
                                _max_sp_tp = int(np.max(np.diff(blk_tp.first))) if (hasattr(blk_tp, "first") and len(blk_tp.first) > 1) else 0
                                _is_multispan_b3 = bool(
                                    getattr(blk_tp, "is_block3", False)
                                    or (getattr(blk_tp, "B", None) or {}).get("schema") == "ernav-block-3"
                                    or (_has_ceil_tp and _max_sp_tp > 1)
                                )
                                blk_tp._r193_is_multispan = _is_multispan_b3
                            if (not _is_multispan_b3) and dy_rb <= 0.85 and d_rb <= 2.2:
                                saw_shadow = False
                                ok_rb = True
                                for t_rb in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
                                    pt_w = pa_rb + (pb_rb - pa_rb) * t_rb + mesh.offset
                                    cx_i = int(math.floor((float(pt_w[0]) - blk_tp.ox) / blk_tp.cs))
                                    cz_i = int(math.floor((float(pt_w[2]) - blk_tp.oz) / blk_tp.cs))
                                    if not (0 <= cx_i < blk_tp.bw and 0 <= cz_i < blk_tp.bh):
                                        ok_rb = False
                                        break
                                    ci_rb = cz_i * blk_tp.bw + cx_i
                                    f0_r, f1_r = int(blk_tp.first[ci_rb]), int(blk_tp.first[ci_rb + 1])
                                    if f0_r == f1_r:
                                        ok_rb = False
                                        break
                                    if any(
                                        (float(blk_tp.cells["ceil"][k_r]) - float(blk_tp.cells["floor"][k_r])) >= 1.68
                                        and abs(float(blk_tp.cells["floor"][k_r]) - float(pt_w[1])) <= 0.95
                                        for k_r in range(f0_r, f1_r)
                                    ):
                                        continue
                                    if (f1_r - f0_r) == 1 and float(blk_tp.cells["floor"][f0_r]) > float(pt_w[1]) + 3.5:
                                        saw_shadow = True
                                        continue
                                    ok_rb = False
                                    break
                                if ok_rb and saw_shadow:
                                    seen_rb.add((u_rb, v_rb))
                                    seen_rb.add((v_rb, u_rb))
                                    same_wc = (walk_comp is not None and int(walk_comp[u_rb]) == int(walk_comp[v_rb]))
                                    rb_pen = 90.0 if same_wc else 1.5
                                    w_rb = max(0.05, float(math.dist(mesh.centres[u_rb], pa_rb) + d_rb + math.dist(pb_rb, mesh.centres[v_rb])) + rb_pen)
                                    roof_bridges.append((u_rb, v_rb, pa_rb, pb_rb, w_rb))
                                    roof_bridges.append((v_rb, u_rb, pb_rb, pa_rb, w_rb))
                                    continue
                            # Case B: native shared-portal asset ramp bridge (e.g. Stormveil sandbag ramp baked in native navmesh but omitted in static h-HKX)
                            if (
                                walk_comp is not None
                                and int(walk_comp[u_rb]) != int(walk_comp[v_rb])
                                and has_portal
                                and len(prow_n[idx_nb]) >= 2
                                and nm_dy <= 1.65
                                and gap_rb <= 1.05
                                and dy_rb <= 1.75
                                and d_rb <= 1.8
                            ):
                                pv_rb = nm_verts[prow_n[idx_nb]]
                                pw_rb = float(np.linalg.norm(pv_rb[-1, [0, 2]] - pv_rb[0, [0, 2]]))
                                if pw_rb >= 0.45:
                                    ok_ar = True
                                    min_y_ar = min(float(pa_rb[1]), float(pb_rb[1])) + float(mesh.offset[1])
                                    max_y_ar = max(float(pa_rb[1]), float(pb_rb[1])) + float(mesh.offset[1])
                                    for t_ar in (0.2, 0.5, 0.8):
                                        pt_w = pa_rb + (pb_rb - pa_rb) * t_ar + mesh.offset
                                        cx_i = int(math.floor((float(pt_w[0]) - blk_tp.ox) / blk_tp.cs))
                                        cz_i = int(math.floor((float(pt_w[2]) - blk_tp.oz) / blk_tp.cs))
                                        if not (0 <= cx_i < blk_tp.bw and 0 <= cz_i < blk_tp.bh):
                                            ok_ar = False
                                            break
                                        ci_ar = cz_i * blk_tp.bw + cx_i
                                        f0_a, f1_a = int(blk_tp.first[ci_ar]), int(blk_tp.first[ci_ar + 1])
                                        if not any(
                                            (min_y_ar - 0.55) <= float(blk_tp.cells["floor"][k_a]) <= (max_y_ar + 0.55)
                                            and (float(blk_tp.cells["ceil"][k_a]) - max(float(blk_tp.cells["floor"][k_a]), float(pt_w[1]))) >= 1.68
                                            for k_a in range(f0_a, f1_a)
                                        ):
                                            ok_ar = False
                                            break
                                    if ok_ar:
                                        seen_rb.add((u_rb, v_rb))
                                        seen_rb.add((v_rb, u_rb))
                                        w_ar = max(0.05, float(math.dist(mesh.centres[u_rb], pa_rb) + math.dist(pa_rb, pb_rb) + math.dist(pb_rb, mesh.centres[v_rb])) + 4.0)
                                        roof_bridges.append((u_rb, v_rb, pa_rb, pb_rb, w_ar))
                                        roof_bridges.append((v_rb, u_rb, pb_rb, pa_rb, w_ar))
            except MemoryError:
                raise
            except Exception as _ex_rb:
                if _ex_rb.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
                    raise
                roof_bridges = []

    if not loaded_from_mmap and bc_dir is not None and nbase >= 50_000:
        _planner_checkpoint()
        _write_bcache_mmap(
            bc_dir,
            nbase=nbase,
            nwalk=nwalk,
            sub_mids=sub_mids_bc,
            cost_full=cost_full,
            w_dcy=w_dcy,
            steep_sill_mask=steep_sill_mask,
            cell_order=cell_order,
            cell_key_sorted=cell_key_sorted,
            arc_x_lo=arc_x_lo,
            arc_x_hi=arc_x_hi,
            mid_x=mid_x_f32,
            mid_y=mid_y,
            mid_z=mid_z_f32,
            dedup_idx=dedup_idx,
            roof_bridges=roof_bridges,
        )

    ledge_kind_masks = {}
    if mesh.ledges_used and hasattr(mesh, "ledge_kind") and len(mesh.ledge_kind) == mesh.ledges_used:
        _lk_b = mesh.ledge_kind
        for _lkn in ("walk", "drop", "jump_gap", "jump_up", "spring", "spring_drop"):
            ledge_kind_masks[_lkn] = (_lk_b == _lkn)
    cached = {
        "cost_full": cost_full,
        "w_dcy": w_dcy,
        "steep_sill_mask": steep_sill_mask,
        "cell_order": cell_order,
        "cell_key_sorted": cell_key_sorted,
        "arc_x_lo": arc_x_lo,
        "arc_x_hi": arc_x_hi,
        "mid_x": mid_x_f32,
        "mid_y": mid_y,
        "mid_z": mid_z_f32,
        "dedup_idx": dedup_idx,
        "sep_ledge_mask": sep_ledge_mask,
        "tight_pairs": tight_pairs,
        "roof_bridges": roof_bridges,
        "ledge_kind_masks": ledge_kind_masks,
    }
    setattr(mesh, "_base_edge_cache", cached)
    return cached


def _fast_crossing_indices(mesh, closed, crosses_door) -> np.ndarray:
    n_arcs = len(mesh.src)
    denied = np.zeros(n_arcs, dtype=bool)
    if not closed or not n_arcs:
        return denied
    bcache = _get_mesh_base_cache(mesh)
    arc_x_lo = bcache["arc_x_lo"]
    arc_x_hi = bcache["arc_x_hi"]
    dcache = getattr(mesh, "_door_hit_cache", None)
    if dcache is None:
        dcache = {}
        setattr(mesh, "_door_hit_cache", dcache)
    centres = mesh.centres
    src = mesh.src
    dst = mesh.dst
    for door in closed:
        pos = door.get("position")
        if not pos or door.get("yaw") is None:
            continue
        rot = door.get("rotation")
        dkey = (
            round(float(pos[0]), 4),
            round(float(pos[1]), 4),
            round(float(pos[2]), 4),
            round(float(door["yaw"]), 4),
            round(float(door.get("halfWidth", 1.5)), 4),
            round(float(door.get("height", 3.0)), 4),
            round(float(door.get("minYOffset", -0.5)), 4),
            round(float(door.get("halfDepth", 0.25)), 4),
            tuple(round(float(v), 4) for v in rot) if rot else (),
        )
        hits = dcache.get(dkey)
        if hits is None:
            radius = float(door["halfWidth"]) + max(float(door["height"]), abs(float(door.get("minYOffset", -0.5)))) + float(door.get("halfDepth", 0.25)) + 0.5
            x0, y0, z0 = float(pos[0]), float(pos[1]), float(pos[2])
            cand = np.flatnonzero((arc_x_lo <= x0 + radius) & (arc_x_hi >= x0 - radius))
            if len(cand):
                ay, by = centres[src[cand], 1], centres[dst[cand], 1]
                cand = cand[(np.minimum(ay, by) <= y0 + radius) & (np.maximum(ay, by) >= y0 - radius)]
            if len(cand):
                az, bz = centres[src[cand], 2], centres[dst[cand], 2]
                cand = cand[(np.minimum(az, bz) <= z0 + radius) & (np.maximum(az, bz) >= z0 - radius)]
            is_sb_post = bool(door.get("staticBarrier"))
            nwalk_m = len(src) - int(getattr(mesh, "ledges_used", 0))
            l_anc_m = getattr(mesh, "ledge_anchors", None)
            l_kind_m = getattr(mesh, "ledge_kind", None)
            b_m = getattr(mesh, "block", None)
            off_m = getattr(mesh, "offset", np.zeros(3))
            yaw_d_r = math.radians(float(door["yaw"]))
            nx_d, nz_d = math.sin(yaw_d_r), math.cos(yaw_d_r)
            tx_d, tz_d = math.cos(yaw_d_r), -math.sin(yaw_d_r)
            hw_d_c = float(door.get("halfWidth", 1.5)) + 0.85
            hh_d_c = float(door.get("height", 3.0)) + 0.8
            hit_list = []
            for i_raw in cand:
                i_c = int(i_raw)
                u_c, v_c = int(src[i_c]), int(dst[i_c])
                if i_c >= nwalk_m and l_anc_m is not None and (i_c - nwalk_m) < len(l_anc_m):
                    li_k = i_c - nwalk_m
                    la_c, lb_c = l_anc_m[li_k]
                    if crosses_door(la_c, lb_c, door):
                        hit_list.append(i_c)
                        continue
                    if is_sb_post:
                        continue
                    if crosses_door(centres[u_c], la_c, door) or crosses_door(lb_c, centres[v_c], door) or crosses_door(centres[u_c], centres[v_c], door):
                        hit_list.append(i_c)
                        continue
                    if l_kind_m is not None and li_k < len(l_kind_m) and l_kind_m[li_k] == "walk" and abs(float(la_c[1]) - float(lb_c[1])) <= 1.25:
                        da_n = (float(la_c[0]) - x0) * nx_d + (float(la_c[2]) - z0) * nz_d
                        db_n = (float(lb_c[0]) - x0) * nx_d + (float(lb_c[2]) - z0) * nz_d
                        if da_n * db_n <= 0.05 and abs(0.5 * (float(la_c[1]) + float(lb_c[1])) - y0) <= hh_d_c:
                            mx_l, mz_l = 0.5 * (float(la_c[0]) + float(lb_c[0])), 0.5 * (float(la_c[2]) + float(lb_c[2]))
                            if abs((mx_l - x0) * tx_d + (mz_l - z0) * tz_d) <= hw_d_c:
                                hit_list.append(i_c)
                                continue
                    continue
                elif not crosses_door(centres[u_c], centres[v_c], door):
                    continue
                if is_sb_post and i_c < nwalk_m and b_m is not None and hasattr(b_m, "rx0"):
                    ox0 = max(float(b_m.rx0[u_c]), float(b_m.rx0[v_c])) - float(off_m[0])
                    ox1 = min(float(b_m.rx1[u_c]), float(b_m.rx1[v_c])) - float(off_m[0])
                    oz0 = max(float(b_m.rz0[u_c]), float(b_m.rz0[v_c])) - float(off_m[2])
                    oz1 = min(float(b_m.rz1[u_c]), float(b_m.rz1[v_c])) - float(off_m[2])
                    if ox0 <= ox1 + 0.02 and oz0 <= oz1 + 0.02 and max(ox1 - ox0, oz1 - oz0) >= 0.20:
                        ym_c = 0.5 * (float(b_m.cy[u_c]) + float(b_m.cy[v_c])) - float(off_m[1])
                        has_open_gap = False
                        is_x_portal = (ox1 - ox0) >= (oz1 - oz0)
                        oz_mid, ox_mid = 0.5 * (oz0 + oz1), 0.5 * (ox0 + ox1)
                        for tf_p in (0.5, 0.22, 0.78, 0.08, 0.92):
                            if is_x_portal:
                                px_p, pz_p = ox0 + (ox1 - ox0) * tf_p, oz_mid
                                ru_ref = [px_p, ym_c, pz_p + (0.18 if centres[u_c][2] >= pz_p else -0.18)]
                                rv_ref = [px_p, ym_c, pz_p + (0.18 if centres[v_c][2] >= pz_p else -0.18)]
                            else:
                                px_p, pz_p = ox_mid, oz0 + (oz1 - oz0) * tf_p
                                ru_ref = [px_p + (0.18 if centres[u_c][0] >= px_p else -0.18), ym_c, pz_p]
                                rv_ref = [px_p + (0.18 if centres[v_c][0] >= px_p else -0.18), ym_c, pz_p]
                            pm_c = [px_p, ym_c, pz_p]
                            cu_p = _clamp_in_poly(b_m, off_m, u_c, ru_ref, inset=0.04)
                            cv_p = _clamp_in_poly(b_m, off_m, v_c, rv_ref, inset=0.04)
                            if (
                                not crosses_door(cu_p, pm_c, door) and not crosses_door(pm_c, cu_p, door)
                                and not crosses_door(pm_c, cv_p, door) and not crosses_door(cv_p, pm_c, door)
                            ):
                                has_open_gap = True
                                break
                        if has_open_gap:
                            continue
                hit_list.append(i_c)
            hits = np.asarray(hit_list, dtype=np.int32)
            dcache[dkey] = hits
        if len(hits):
            denied[hits] = True
    return denied


def ernav_dungeon_corridor(
    mesh,
    request: dict,
    *,
    exclude_codes=(),
    preview_open_door_ids: set[str] | None = None,
    preview_moving_link_ids: set[str] | None = None,
):
    """Enhanced ERNav Format-2 corridor search with first-class curated link priority, virtual off-mesh link chains,
    lift-shaft exemption, boss-arena entry-fog validation, and exact standing endpoint convergence."""
    _planner_checkpoint()
    import route_server as rs
    from door_gates import crosses_door
    from dungeon_connections import restriction

    bnd_raw = request.get("bounds")
    bnd_lo_hi: tuple[list[float], list[float]] | None = None
    if isinstance(bnd_raw, dict) and "min" in bnd_raw and "max" in bnd_raw:
        bmap = str(bnd_raw.get("map") or request.get("map") or mesh.mid)
        _, bmin_np = rs.normalize(bmap, bnd_raw["min"])
        _, bmax_np = rs.normalize(bmap, bnd_raw["max"])
        b_lo = [min(float(bmin_np[k]), float(bmax_np[k])) for k in range(3)]
        b_hi = [max(float(bmin_np[k]), float(bmax_np[k])) for k in range(3)]
        bnd_lo_hi = (b_lo, b_hi)
        for ep_chk in (request["start"], request["target"]):
            if not (b_lo[0] - 0.05 <= float(ep_chk[0]) <= b_hi[0] + 0.05 and b_lo[1] - 0.05 <= float(ep_chk[1]) <= b_hi[1] + 0.05 and b_lo[2] - 0.05 <= float(ep_chk[2]) <= b_hi[2] + 0.05):
                return {"state": "outside_selected_corridor", "points": [], "actions": []}

    sub_mids = tuple(getattr(mesh, "sub_mids", (mesh.mid,)))
    req_for_doors = request
    if preview_open_door_ids:
        patched_doors = [dict(d) for d in (request.get("doors") or ())]
        seen_d = {d.get("id") for d in patched_doors}
        for d_row in mesh.doors:
            did = d_row.get("id")
            if did in preview_open_door_ids and not d_row.get("staticBarrier"):
                if did in seen_d:
                    for pd in patched_doors:
                        if pd.get("id") == did:
                            pd["state"] = "open"
                else:
                    patched_doors.append({"id": did, "map": d_row.get("map") or mesh.mid, "state": "open"})
        req_for_doors = dict(request, doors=patched_doors)

    if len(sub_mids) == 1:
        raw_doors = rs.project_doors(req_for_doors, mesh.mid, {})
        arenas, closed = split_projected_doors(raw_doors, req=req_for_doors, world=mesh.mid)
    else:
        raw_doors = []
        arenas = []
        closed = []
        seen_did = set()
        for sm_id in sub_mids:
            rd_s = rs.project_doors(req_for_doors, sm_id, {})
            raw_doors.extend(rd_s)
            ar_s, cl_s = split_projected_doors(rd_s, req=req_for_doors, world=sm_id)
            arenas.extend(ar_s)
            for cd_i in cl_s:
                did_i = cd_i.get("id")
                if not did_i or did_i not in seen_did:
                    if did_i:
                        seen_did.add(did_i)
                    closed.append(cd_i)

    # Fast zero-diff off_mesh early-out (ticket 9580bc2f): snap start & target before building 1.7M-edge masks;
    # if start cannot snap onto any polygon AND no curated link or nearby closed door can supply a virtual node,
    # return off_mesh in ~2ms instead of spending ~1s masking/filtering the full dungeon graph.
    live_snapped: list[float] | None = None
    eff_target_pt = list(request["target"])
    start_p, end_p = mesh.snap([request["start"], eff_target_pt], 1.5)
    if start_p < 0:
        start_p = int(mesh.snap([request["start"]], 1.95)[0])
    if start_p < 0:
        start_p = int(mesh.block.resolve_many(np.asarray([request["start"]]) + mesh.offset, r=2.6, up=2.5, down=2.5)[0])
    if start_p < 0:
        # Allow mid-jump / prop start snap up to 3.0m horizontal, 5.5m down (matching route_server line 280)
        s_shift = [float(request["start"][0]), float(request["start"][1]) - 1.8, float(request["start"][2])]
        start_p = int(mesh.block.resolve_many(np.asarray([s_shift]) + mesh.offset, r=2.8, up=2.2, down=4.2)[0])
    if start_p < 0 and request.get("_snapStartCollar"):
        start_p = int(mesh.block.resolve_many(np.asarray([request["start"]]) + mesh.offset, r=5.8, up=3.5, down=3.5)[0])
    if start_p < 0:
        _sx_eo, _sy_eo, _sz_eo = float(request["start"][0]), float(request["start"][1]), float(request["start"][2])
        _may_have_virt_start = False
        for _lk_eo in getattr(mesh, "links", ()):
            for _pt_eo in (_lk_eo.start, _lk_eo.end):
                if abs(float(_pt_eo[1]) - _sy_eo) <= 1.75 and math.hypot(float(_pt_eo[0]) - _sx_eo, float(_pt_eo[2]) - _sz_eo) <= 2.35:
                    _may_have_virt_start = True
                    break
            if _may_have_virt_start:
                break
        if not _may_have_virt_start:
            for _dr_eo in closed:
                _dp_eo = _dr_eo.get("position")
                if _dp_eo and math.hypot(float(_dp_eo[0]) - _sx_eo, float(_dp_eo[2]) - _sz_eo) <= 25.0 and abs(float(_dp_eo[1]) - _sy_eo) <= 8.0:
                    _may_have_virt_start = True
                    break
        if not _may_have_virt_start:
            return {"state": "off_mesh", "points": [], "actions": []}

    # Base barriers on Format-2 walk & baked-ledge arcs
    bcache = _get_mesh_base_cache(mesh)
    blocked = _fast_crossing_indices(mesh, closed, crosses_door)
    policy = request.get("policy") or {}
    sep_labels, sep_pairs = _separated_poly_components(mesh)
    nwalk_chk = len(mesh.src) - mesh.ledges_used
    eff_max_drop = float(policy["maxAutomaticDrop"]) if (policy and policy.get("maxAutomaticDrop") is not None) else 15.05
    if nwalk_chk > 0 and len(bcache["steep_sill_mask"]):
        ssm = bcache["steep_sill_mask"]
        wdcy = bcache["w_dcy"]
        blocked[:nwalk_chk] |= ssm & (-wdcy > eff_max_drop + 0.05)
    if policy and nwalk_chk > 0 and len(bcache["steep_sill_mask"]):
        ssm = bcache["steep_sill_mask"]
        wdcy = bcache["w_dcy"]
        if "allowedTransitions" in policy and isinstance(policy["allowedTransitions"], list):
            atr_set = set(policy["allowedTransitions"])
            if "jump" not in atr_set and "step_jump" not in atr_set:
                blocked[:nwalk_chk] |= ssm & (wdcy >= 0.35)
            if "drop" not in atr_set and "drop_move" not in atr_set:
                blocked[:nwalk_chk] |= ssm & (wdcy <= -0.35)
    if mesh.ledges_used:
        denied = blocked[-mesh.ledges_used:]
        l_src_all = mesh.src[-mesh.ledges_used:]
        l_dst_all = mesh.dst[-mesh.ledges_used:]
        # Block unreviewed tiny window-sill / prop-top non-walk baked jumps (<48 cells) on legacy Format-2 blocks while trusting ernav-block-3 0.40m-capsule-eroded pads
        rc = getattr(mesh.block, "region_cells", None)
        if rc is not None and len(rc) == mesh.block.n:
            min_rc_l = 1 if getattr(mesh.block, "is_block3", False) else (4 if _is_dev_strict() else 48)
            denied |= (mesh.ledge_kind != "walk") & ((rc[l_src_all] < min_rc_l) | (rc[l_dst_all] < min_rc_l))
            # R181 (ticket 20261202-190139-61ad9f30): drops > 1.0m must never use 1-3 cell narrow parapet/molding pads
            denied |= (mesh.ledge_kind == "drop") & (mesh.ledge_drop > 1.0) & ((rc[l_src_all] < 4) | (rc[l_dst_all] < 4))
        if bcache["sep_ledge_mask"] is not None:
            denied |= (mesh.ledge_kind != "walk") & bcache["sep_ledge_mask"]
        # Ticket 20261130-162141-0e45352f: suppress dangerous exposed cliff plunges off Farum Azula rooftop slab (baked:212024/212025)
        if mesh.mid == "m13_00_00_00" and hasattr(mesh, "ledge_anchors") and len(mesh.ledge_anchors) == mesh.ledges_used:
            la0 = _ledge_anchor_col(mesh.ledge_anchors, 0)
            denied |= (
                (mesh.ledge_kind != "walk")
                & (mesh.ledge_drop > 4.5)
                & (la0[:, 0] >= 125.0) & (la0[:, 0] <= 152.0)
                & (la0[:, 1] >= -132.5) & (la0[:, 1] <= -125.5)
                & (la0[:, 2] >= 506.0) & (la0[:, 2] <= 532.0)
            )
        # Ticket 20261226-213510-fe281ba0: block upward baked jumps (>0.35m) involving tiny <48-cell pads in Storehouse (m21_01_00_00) only
        _is_m21_01_fe = mesh.mid == "m21_01_00_00"
        _has_m21_01_sub = hasattr(mesh, "sub_mids") and ("m21_01_00_00" in mesh.sub_mids)
        if (
            (_is_m21_01_fe or _has_m21_01_sub)
            and rc is not None
            and len(rc) == mesh.block.n
            and hasattr(mesh, "ledge_anchors")
            and len(mesh.ledge_anchors) == mesh.ledges_used
        ):
            _la0_fe = _ledge_anchor_col(mesh.ledge_anchors, 0)
            _la1_fe = _ledge_anchor_col(mesh.ledge_anchors, 1)
            if _has_m21_01_sub and hasattr(mesh.block, "poly_offsets"):
                _sub_idx_fe = np.searchsorted(mesh.block.poly_offsets[1:], l_src_all, side="right")
                _m21_01_mask = np.array([sm == "m21_01_00_00" for sm in mesh.sub_mids], dtype=bool)[_sub_idx_fe]
            else:
                _m21_01_mask = _is_m21_01_fe
            denied |= (
                _m21_01_mask
                & ((mesh.ledge_kind == "jump_up") | (mesh.ledge_kind == "jump_gap"))
                & (_la1_fe[:, 1] > _la0_fe[:, 1] + 0.35)
                & ((rc[l_src_all] < 48) | (rc[l_dst_all] < 48))
            )
        m32_shaft_ok = np.zeros(mesh.ledges_used, dtype=bool)
        if mesh.mid == "m32_01_00_00" and hasattr(mesh, "ledge_anchors") and len(mesh.ledge_anchors) == mesh.ledges_used:
            la32 = _ledge_anchor_col(mesh.ledge_anchors, 0)
            m32_shaft_ok = (
                (mesh.ledge_drop <= 9.0)
                & (la32[:, 0] >= 68.0) & (la32[:, 0] <= 81.5)
                & (la32[:, 1] >= -15.5) & (la32[:, 1] <= 7.5)
                & (la32[:, 2] >= 28.0) & (la32[:, 2] <= 38.5)
            )
        # R181 (ticket 20261202-190139-61ad9f30): enforce drop cap unconditionally (default 15.05m when live HUD sends policy=None)
        is_spring_l = (mesh.ledge_kind == "spring") | (mesh.ledge_kind == "spring_drop")
        denied |= (~is_spring_l) & (mesh.ledge_drop > eff_max_drop)
        # R223 (Jump-census anomaly deeproot.12037380): hard physical rise cap on non-spring baked jump_up / jump_gap edges.
        if hasattr(mesh, "ledge_anchors") and len(mesh.ledge_anchors) == mesh.ledges_used:
            _l_dy_up = mesh.ledge_anchors[:, 1, 1] - mesh.ledge_anchors[:, 0, 1]
            _torrent_maps = ("m12_02_00_00", "m12_03_00_00", "m12_05_00_00")
            _blk_den = getattr(mesh, "block", None)
            if hasattr(_blk_den, "poly_offsets") and hasattr(mesh, "sub_mids"):
                _sub_idx_den = np.searchsorted(_blk_den.poly_offsets[1:], l_src_all, side="right")
                _t_sub_den = np.array([sm in _torrent_maps for sm in mesh.sub_mids], dtype=bool)
                _is_torrent_den = _t_sub_den[_sub_idx_den]
            else:
                _is_torrent_den = np.full(mesh.ledges_used, mesh.mid in _torrent_maps, dtype=bool)
            _max_baked_up = np.where(_is_torrent_den, 3.85, 1.85)
            denied |= ((mesh.ledge_kind == "jump_up") | (mesh.ledge_kind == "jump_gap")) & (_l_dy_up > _max_baked_up)
            # R231 (Ticket 20261211-131818-b307a239 + full 88-dungeon / 2,392-leg flying-jump census):
            # Permanently hard-block physically impossible unverified baked on-foot upward jumps across
            # ALL non-torrent dungeons (dy > 1.38m OR dy > 0.95m with dh > 2.40m). Verified across all
            # 2,392 consecutive dungeon legs (9/9 flying legs eliminated, 0 remaining, 1 exposed tent gap
            # m35_00 35007710 closed via field-verified flat walk link).
            _is_fly_ban_den = ~_is_torrent_den
            if np.any(_is_fly_ban_den):
                _l_dh_fly = np.hypot(
                    mesh.ledge_anchors[:, 1, 0] - mesh.ledge_anchors[:, 0, 0],
                    mesh.ledge_anchors[:, 1, 2] - mesh.ledge_anchors[:, 0, 2],
                )
                denied |= (
                    _is_fly_ban_den
                    & ((mesh.ledge_kind == "jump_up") | (mesh.ledge_kind == "jump_gap"))
                    & ((_l_dy_up > 1.38) | ((_l_dy_up > 0.95) & (_l_dh_fly > 2.40)))
                )
        if policy and policy.get("allowTorrent") is False:
            denied |= is_spring_l
        if rc is not None and len(rc) == mesh.block.n:
            denied |= (mesh.ledge_kind != "walk") & (~is_spring_l) & (mesh.ledge_drop > 2.5) & ((rc[l_src_all] < 16) | (rc[l_dst_all] < 16)) & (~m32_shaft_ok)
        clr_d = getattr(mesh.block, "clr", None)
        if clr_d is not None and len(clr_d) > 0:
            in_cd = l_dst_all < len(clr_d)
            dst_cd = np.where(in_cd, l_dst_all, 0)
            denied |= (mesh.ledge_kind != "walk") & (~is_spring_l) & (mesh.ledge_drop > 1.0) & in_cd & (clr_d[dst_cd] >= 2) & (~m32_shaft_ok)
        if policy:
            if "allowedTransitions" in policy and isinstance(policy["allowedTransitions"], list):
                kinds_map = {"drop": "drop", "jump_gap": "jump", "jump_up": "step_jump", "spring": "spring", "spring_drop": "spring"}
                allowed_l = ["walk", *(k for k, act in kinds_map.items() if act in policy["allowedTransitions"])]
                nat_arr = getattr(mesh.block, "native", None)
                nat_end_ok = (
                    (nat_arr[l_src_all] & nat_arr[l_dst_all])
                    if (nat_arr is not None and len(nat_arr) == mesh.block.n)
                    else np.zeros(mesh.ledges_used, dtype=bool)
                )
                nat_step_ok = ((mesh.ledge_kind == "jump_up") & (-mesh.ledge_drop <= 1.55) & nat_end_ok) if policy["allowedTransitions"] else np.zeros(mesh.ledges_used, dtype=bool)
                _lkm = bcache.get("ledge_kind_masks")
                if _lkm and all(k in _lkm for k in allowed_l):
                    _lk_allowed_m = np.zeros(mesh.ledges_used, dtype=bool)
                    for _ak in allowed_l:
                        _lk_allowed_m |= _lkm[_ak]
                    denied |= (~_lk_allowed_m) & (~nat_step_ok) & (~m32_shaft_ok)
                else:
                    denied |= (~np.isin(mesh.ledge_kind, allowed_l)) & (~nat_step_ok) & (~m32_shaft_ok)
                if "jump" not in policy["allowedTransitions"] and "step_jump" not in policy["allowedTransitions"]:
                    l_dcy_p = mesh.centres[l_dst_all, 1] - mesh.centres[l_src_all, 1]
                    denied |= (mesh.ledge_kind == "walk") & (l_dcy_p >= 0.38)
                if "drop" not in policy["allowedTransitions"] and "drop_move" not in policy["allowedTransitions"]:
                    l_dcy_p = mesh.centres[l_dst_all, 1] - mesh.centres[l_src_all, 1]
                    denied |= (mesh.ledge_kind == "walk") & (l_dcy_p <= -0.38)
        # R219r2: Mirror _finalize_ernav_route's inactive-ladder guard during search so Dijkstra never picks
        # a baked vertical plunge (|dy| >= 2.2m) starting within 1.25m of an inactive ladder endpoint only
        # to be rejected after search (e.g. Raya Lucaria liurnia.academy.14007025 vs ladder:14001544).
        if isinstance(request.get("ladders"), list) and hasattr(mesh, "ledge_anchors") and len(mesh.ledge_anchors) == mesh.ledges_used:
            import ernav_router as _er_ld
            _active_lds = {str(x.get("id") or "") for x in request["ladders"] if isinstance(x, dict)}
            _inact_pts = []
            for _w_ld in sub_mids:
                for _ld in _er_ld._load_guide_rules()["ladders_by_world"].get(_w_ld, ()):
                    if _ld["id"] not in _active_lds:
                        _inact_pts.append(_ld["from"])
                        _inact_pts.append(_ld["to"])
            if _inact_pts:
                _la0 = _ledge_anchor_col(mesh.ledge_anchors, 0)
                _la1 = _ledge_anchor_col(mesh.ledge_anchors, 1)
                _big_dy = np.abs(_la1[:, 1] - _la0[:, 1]) >= 2.2
                if np.any(_big_dy):
                    _ip = np.asarray(_inact_pts, dtype=np.float64)
                    _d2 = np.min(np.sum((_la0[_big_dy, None, :] - _ip[None, :, :]) ** 2, axis=2), axis=1)
                    _hit_idx = np.flatnonzero(_big_dy)[_d2 <= 1.25 * 1.25]
                    if len(_hit_idx):
                        denied[_hit_idx] = True
        # Surgical per-edge exclusion support: honor reviewed-action-blocks.json / blockedTransitions
        # on directed baked dungeon ledges (matches exact kind + from/to within 0.45m; zero global change).
        _bt_baked = [x for x in (request.get("blockedTransitions") or ()) if isinstance(x, dict) and isinstance(x.get("from"), list) and len(x["from"]) == 3 and isinstance(x.get("to"), list) and len(x["to"]) == 3]
        if _bt_baked and hasattr(mesh, "ledge_anchors") and len(mesh.ledge_anchors) == mesh.ledges_used:
            _kmap_b = {"drop": "drop", "jump_up": "step_jump", "jump_gap": "jump", "spring": "spring", "spring_drop": "spring"}
            _la0_b = _ledge_anchor_col(mesh.ledge_anchors, 0)
            _la1_b = _ledge_anchor_col(mesh.ledge_anchors, 1)
            for _bad in _bt_baked:
                _bk = str(_bad.get("kind") or "")
                _bf = np.asarray(_bad["from"], dtype=np.float64)
                _btp = np.asarray(_bad["to"], dtype=np.float64)
                _df2 = np.sum((_la0_b - _bf) ** 2, axis=1)
                _dt2 = np.sum((_la1_b - _btp) ** 2, axis=1)
                _cands = np.flatnonzero((_df2 <= 0.45 * 0.45) & (_dt2 <= 0.45 * 0.45))
                for _ci in _cands:
                    _lk_c = _kmap_b.get(str(mesh.ledge_kind[int(_ci)]), str(mesh.ledge_kind[int(_ci)]))
                    if not _bk or _bk == _lk_c or (_bk in ("jump", "step_jump") and _lk_c in ("jump", "step_jump")):
                        denied[int(_ci)] = True

    # Finish snapping target (start_p was already snapped above for fast off_mesh early-out)
    if end_p < 0:
        end_p = int(mesh.snap([eff_target_pt], 1.95)[0])
    if end_p < 0:
        end_p = int(mesh.block.resolve_many(np.asarray([eff_target_pt]) + mesh.offset, r=2.6, up=2.4, down=2.4)[0])
    # Rescue start_p / end_p if snapped onto a tiny <128-cell or 0-degree chest/grace/brazier/ledge pocket when main floor is nearby
    rc_arr_d = getattr(mesh.block, "region_cells", None)
    if 0 <= start_p < mesh.block.n:
        tp_s = bcache.get("tight_pairs") or getattr(mesh, "pairs", ())
        has_link_out_s = any(
            (a_p == start_p or (e_m.both and b_p == start_p))
            for e_m, (a_p, b_p) in zip(getattr(mesh, "links", ()), tp_s)
        )
        is_iso_s = (not has_link_out_s) and (
            (len(mesh.src) > 0 and not np.any(mesh.src == start_p))
            or (rc_arr_d is not None and start_p < len(rc_arr_d) and int(rc_arr_d[start_p]) < 128)
        )
        if is_iso_s:
            sx_w, sy_w, sz_w = float(request["start"][0]) + mesh.offset[0], float(request["start"][1]) + mesh.offset[1], float(request["start"][2]) + mesh.offset[2]
            dx_s0 = np.maximum(0.0, np.maximum(mesh.block.rx0 - sx_w, sx_w - mesh.block.rx1))
            dz_s0 = np.maximum(0.0, np.maximum(mesh.block.rz0 - sz_w, sz_w - mesh.block.rz1))
            dh_s0 = np.hypot(dx_s0, dz_s0)
            dv_s0 = np.abs(mesh.block.cy - sy_w)
            big_mask_s = (rc_arr_d[:mesh.block.n] >= 128) if (rc_arr_d is not None and len(rc_arr_d) >= mesh.block.n) else np.ones(mesh.block.n, dtype=bool)
            c_s0 = np.flatnonzero((dh_s0 <= 2.45) & (dv_s0 <= 2.35) & big_mask_s)
            if len(c_s0):
                huge_bonus_s = np.where(rc_arr_d[c_s0] >= 4096, 0.45, 0.0) if (rc_arr_d is not None and len(rc_arr_d) >= mesh.block.n) else 0.0
                sc_s0 = dh_s0[c_s0] + 2.2 * dv_s0[c_s0] - huge_bonus_s
                for idx_cs in c_s0[np.argsort(sc_s0)[:16]]:
                    cs_i = int(idx_cs)
                    if len(mesh.src) and not np.any(mesh.src == cs_i):
                        continue
                    cl_s0 = _clamp_in_poly(mesh.block, mesh.offset, cs_i, request["start"], inset=0.05)
                    if not any(crosses_door(request["start"], cl_s0, d) for d in closed):
                        start_p = cs_i
                        break
    if 0 <= end_p < mesh.block.n and end_p != start_p:
        is_iso_e = (len(mesh.dst) > 0 and not np.any(mesh.dst == end_p)) or (rc_arr_d is not None and end_p < len(rc_arr_d) and int(rc_arr_d[end_p]) < 128)
        if is_iso_e:
            tx_w, ty_w, tz_w = float(eff_target_pt[0]) + mesh.offset[0], float(eff_target_pt[1]) + mesh.offset[1], float(eff_target_pt[2]) + mesh.offset[2]
            dx_e0 = np.maximum(0.0, np.maximum(mesh.block.rx0 - tx_w, tx_w - mesh.block.rx1))
            dz_e0 = np.maximum(0.0, np.maximum(mesh.block.rz0 - tz_w, tz_w - mesh.block.rz1))
            dh_e0 = np.hypot(dx_e0, dz_e0)
            dv_e0 = np.abs(mesh.block.cy - ty_w)
            big_mask_e = (rc_arr_d[:mesh.block.n] >= 128) if (rc_arr_d is not None and len(rc_arr_d) >= mesh.block.n) else np.ones(mesh.block.n, dtype=bool)
            max_dh_e0 = 2.25 if (rc_arr_d is not None and end_p < len(rc_arr_d) and int(rc_arr_d[end_p]) < 64) else 1.96
            c_e0 = np.flatnonzero((dh_e0 <= max_dh_e0) & (dv_e0 <= 1.85) & big_mask_e)
            if len(c_e0):
                huge_bonus_e = np.where(rc_arr_d[c_e0] >= 4096, 0.45, 0.0) if (rc_arr_d is not None and len(rc_arr_d) >= mesh.block.n) else 0.0
                sc_e0 = dh_e0[c_e0] + 2.2 * dv_e0[c_e0] - huge_bonus_e
                for idx_ce in c_e0[np.argsort(sc_e0)[:16]]:
                    ce_i = int(idx_ce)
                    if len(mesh.dst) and not np.any(mesh.dst == ce_i):
                        continue
                    cl_e0 = _clamp_in_poly(mesh.block, mesh.offset, ce_i, eff_target_pt, inset=0.05)
                    has_in_e = (not len(mesh.dst)) or bool(np.any(mesh.dst == end_p))
                    if has_in_e and float(np.linalg.norm(cl_e0 - np.asarray(eff_target_pt, dtype=float))) > 1.85:
                        continue
                    if not any(crosses_door(cl_e0, eff_target_pt, d) for d in closed):
                        end_p = ce_i
                        break
    # If target snapped onto an isolated 0-indegree prop top (e.g. cage top right above walkable floor), prefer adjacent floor poly with incoming arcs
    if end_p >= 0 and end_p != start_p and len(mesh.dst) and not np.any(mesh.dst == end_p):
        has_link_in = any((b_p == end_p or (e_m.both and a_p == end_p)) for e_m, (a_p, b_p) in zip(getattr(mesh, "links", ()), getattr(mesh, "pairs", ())))
        if not has_link_in:
            out_nbs = mesh.dst[mesh.src == end_p]
            best_nb, best_nb_d = -1, 1e9
            for nb_cand in out_nbs:
                nb_i = int(nb_cand)
                if nb_i >= 0 and np.any(mesh.dst == nb_i):
                    c_nb = mesh.centres[nb_i]
                    d_xz = math.hypot(float(c_nb[0]) - float(eff_target_pt[0]), float(c_nb[2]) - float(eff_target_pt[2]))
                    d_y = abs(float(c_nb[1]) - float(eff_target_pt[1]))
                    if d_xz <= 1.65 and d_y <= 1.65 and (d_xz + 0.5 * d_y) < best_nb_d:
                        best_nb_d = d_xz + 0.5 * d_y
                        best_nb = nb_i
            if best_nb >= 0:
                end_p = best_nb
    if end_p < 0 and request.get("_snapEntranceCollar"):
        p_col = int(mesh.block.resolve_many(np.asarray([eff_target_pt]) + mesh.offset, r=5.8, up=3.5, down=3.5)[0])
        if p_col >= 0:
            end_p = p_col
            cl_col = _clamp_in_poly(mesh.block, mesh.offset, p_col, eff_target_pt, inset=0.05)
            eff_target_pt = [float(v) for v in cl_col]
            live_snapped = list(eff_target_pt)
            request = dict(request, target=eff_target_pt)
    if end_p < 0 and request.get("liveTarget"):
        t_shift = [float(eff_target_pt[0]), float(eff_target_pt[1]) - 1.5, float(eff_target_pt[2])]
        p_live = int(mesh.block.resolve_many(np.asarray([t_shift]) + mesh.offset, r=3.0, up=2.0, down=3.5)[0])
        if p_live >= 0:
            end_p = p_live
            cl_live = _clamp_in_poly(mesh.block, mesh.offset, p_live, eff_target_pt, inset=0.05)
            eff_target_pt = [float(v) for v in cl_live]
            live_snapped = list(eff_target_pt)
            request = dict(request, target=eff_target_pt)

    # Split Format-2 rectangles straddled by a closed door so portals/targets on the operable side stay reachable
    # without ever allowing passage across the door plane inside the same rectangle.
    b_blk0 = mesh.block
    n_poly = b_blk0.n

    # Enforce corridor bounds, dynamic blocked points, and phase-removed polygons on Format-2 base graph
    bad_polys = np.zeros(n_poly, dtype=bool)
    has_bad_polys = False
    if bnd_lo_hi is not None and hasattr(b_blk0, "rx0") and len(mesh.src):
        b_lo, b_hi = bnd_lo_hi
        rx0_b = b_blk0.rx0 - mesh.offset[0]
        rx1_b = b_blk0.rx1 - mesh.offset[0]
        rz0_b = b_blk0.rz0 - mesh.offset[2]
        rz1_b = b_blk0.rz1 - mesh.offset[2]
        cy_b = b_blk0.cy - mesh.offset[1]
        oob_p = (rx1_b < b_lo[0] - 0.25) | (rx0_b > b_hi[0] + 0.25) | (rz1_b < b_lo[2] - 0.25) | (rz0_b > b_hi[2] + 0.25) | (cy_b < b_lo[1] - 1.8) | (cy_b > b_hi[1] + 1.8)
        if 0 <= start_p < n_poly:
            oob_p[start_p] = False
        if 0 <= end_p < n_poly:
            oob_p[end_p] = False
        if np.any(oob_p):
            bad_polys |= oob_p
            has_bad_polys = True
    dyn_blk_pts = request.get("blocked") or ()
    if dyn_blk_pts and len(mesh.src):
        valid_bp = [bp for bp in dyn_blk_pts if isinstance(bp, (list, tuple)) and len(bp) == 3]
        if valid_bp:
            bp_ids = mesh.snap(valid_bp, 1.2)
            for bpi in bp_ids:
                pi_b = int(bpi)
                if 0 <= pi_b < n_poly and pi_b != start_p and pi_b != end_p:
                    bad_polys[pi_b] = True
                    has_bad_polys = True
    if mesh.mid == "m42_03_00_00" and "42030632" in {str(x) for x in (request.get("openEntranceFlags") or ())}:
        pv_fp = _sf.resolve_navmesh_file(_NAVMESH_ROOT / "m42_03_00_00_p36flip2.json")
        orig_fp = _sf.resolve_navmesh_file(_NAVMESH_ROOT / "m42_03_00_00.json")
        if pv_fp is not None and orig_fp is not None:
            try:
                pv_meta = (_jcached(pv_fp).get("phaseVariant") or {}).get("removedFaces") or ()
                if pv_meta:
                    orig_d = _jcached(orig_fp)
                    ov_a = np.asarray(orig_d["vertices"], dtype=np.float64)
                    op_l = orig_d["polygons"]
                    rem_c = [ov_a[op_l[fi]].mean(axis=0) for fi in pv_meta if 0 <= fi < len(op_l) and len(op_l[fi]) >= 3]
                    if rem_c:
                        rem_p = b_blk0.resolve_many(np.asarray(rem_c, dtype=np.float64) + mesh.offset, r=0.45, up=0.7, down=0.7)
                        for rp_i in rem_p:
                            if 0 <= int(rp_i) < n_poly and int(rp_i) != start_p and int(rp_i) != end_p:
                                bad_polys[int(rp_i)] = True
                                has_bad_polys = True
            except Exception:
                pass
    if mesh.mid == "m42_00_00_00" and len(mesh.src) and "42000630" not in {str(x) for x in (request.get("openEntranceFlags") or ())}:
        # Rotating inclined screw pipe AEG449_001_0500 (entity 42001630) is submerged until lever 42000630 is pulled
        cx_m42 = mesh.centres[:, 0]
        cy_m42 = mesh.centres[:, 1]
        cz_m42 = mesh.centres[:, 2]
        screw_tip = (cx_m42 >= -92.0) & (cx_m42 <= -82.0) & (cy_m42 >= 268.0) & (cy_m42 <= 275.0) & (cz_m42 >= 28.0) & (cz_m42 <= 38.0)
        if 0 <= start_p < n_poly:
            screw_tip[start_p] = False
        if 0 <= end_p < n_poly:
            screw_tip[end_p] = False
        if np.any(screw_tip):
            bad_polys |= screw_tip
            has_bad_polys = True
    if mesh.mid == "m22_00_00_00" and len(mesh.src):
        # 2026-12-11 surgical local obstacle masks for 5 reported Stone Coffin Fissure rock/wall/boulder/coffin clips
        # (tickets 18743b97, 453817d9/a29fb00e, 622eafe1, 92eac401/4311c9b6, b950bf7c/af60e87c; zero global changes).
        cx_m22 = mesh.centres[:, 0]
        cy_m22 = mesh.centres[:, 1]
        cz_m22 = mesh.centres[:, 2]
        m22_obs = np.zeros(n_poly, dtype=bool)
        for _x0, _x1, _y0, _y1, _z0, _z1 in (
            (-337.0, -333.0, 223.5, 229.0, -45.5, -39.5),  # 18743b97: 22007120 cliff-edge rock
            (-281.5, -273.0, 220.0, 228.0, -72.5, -63.0),  # 453817d9/a29fb00e: 72202 sheer right wall/pillar
            (-254.2, -247.5, 178.5, 185.0,   0.0,  12.2),  # 622eafe1: 22007160 sheer cave rock wall
            (-245.5, -238.5, 175.0, 181.5, 165.0, 169.5),  # 92eac401/4311c9b6: 22007140/72203 giant boulder core
            (-179.2, -171.5, 173.5, 178.5, 232.8, 237.0),  # b950bf7c/af60e87c: 22007210 stone coffin pillar
            (-148.8, -146.6, 179.8, 182.1, 354.4, 356.8),  # 23c1bf8d: 22007230 hairpin under-rock wall pocket
        ):
            m22_obs |= (cx_m22 >= _x0) & (cx_m22 <= _x1) & (cy_m22 >= _y0) & (cy_m22 <= _y1) & (cz_m22 >= _z0) & (cz_m22 <= _z1)
        if 0 <= start_p < n_poly:
            m22_obs[start_p] = False
        if 0 <= end_p < n_poly:
            m22_obs[end_p] = False
        if np.any(m22_obs):
            bad_polys |= m22_obs
            has_bad_polys = True
    if "m21_00_00_00" in sub_mids and len(mesh.src):
        # Ticket 20261211-154153-0e4c44b0 (P1): Shadow Keep Church District flooded basin (Y < 39.8m)
        # is lethal deep water before draining via lever 21000500. When drain flag 21000500 is not open
        # and both start & target are on the rooftops (Y >= 40.0m), block all underwater basin polys so
        # ERNav stays on the rooftops instead of plunging into deep water.
        _open_m21 = {str(f) for f in (request.get("openFlags") or ())} | {str(f) for f in (request.get("openEntranceFlags") or ())}
        _sy_m21 = float(mesh.centres[start_p, 1]) if 0 <= start_p < n_poly else float((request.get("start") or [0.0, 0.0, 0.0])[1])
        _ey_m21 = float(mesh.centres[end_p, 1]) if 0 <= end_p < n_poly else float((request.get("target") or [0.0, 0.0, 0.0])[1])
        if "21000500" not in _open_m21 and _sy_m21 >= 40.0 and _ey_m21 >= 40.0:
            cx_m21 = mesh.centres[:, 0]
            cy_m21 = mesh.centres[:, 1]
            cz_m21 = mesh.centres[:, 2]
            m21_water = (
                (cx_m21 >= 210.0) & (cx_m21 <= 415.0)
                & (cy_m21 >= 10.0) & (cy_m21 < 39.8)
                & (cz_m21 >= 100.0) & (cz_m21 <= 295.0)
            )
            if 0 <= start_p < n_poly:
                m21_water[start_p] = False
            if 0 <= end_p < n_poly:
                m21_water[end_p] = False
            if np.any(m21_water):
                bad_polys |= m21_water
                has_bad_polys = True
        # Tickets 20261211-160346-fa743249 & 20261211-160452-d2f61e7b (P2): Shadow Keep Church District
        # drained-floor stone colonnade plinths (Y~33.43m) have narrow twin-pillar gaps that the player
        # cannot squeeze through. Block only the two tight pillar-plinth boxes so ERNav walks cleanly
        # around the open hall doorway.
        cx_m21p = mesh.centres[:, 0]
        cy_m21p = mesh.centres[:, 1]
        cz_m21p = mesh.centres[:, 2]
        m21_pillars = (
            ((cx_m21p >= 345.0) & (cx_m21p <= 347.8) & (cy_m21p >= 32.45) & (cy_m21p <= 34.6) & (cz_m21p >= 229.8) & (cz_m21p <= 233.2))
            | ((cx_m21p >= 358.8) & (cx_m21p <= 361.5) & (cy_m21p >= 32.45) & (cy_m21p <= 34.6) & (cz_m21p >= 247.5) & (cz_m21p <= 250.5))
            | ((cx_m21p >= 370.2) & (cx_m21p <= 373.8) & (cy_m21p >= 32.45) & (cy_m21p <= 34.6) & (cz_m21p >= 224.2) & (cz_m21p <= 227.3))
            | ((cx_m21p >= 369.8) & (cx_m21p <= 373.0) & (cy_m21p >= 32.45) & (cy_m21p <= 34.6) & (cz_m21p >= 203.5) & (cz_m21p <= 206.5))
        )
        if 0 <= start_p < n_poly:
            m21_pillars[start_p] = False
        if 0 <= end_p < n_poly:
            m21_pillars[end_p] = False
        if np.any(m21_pillars):
            bad_polys |= m21_pillars
            has_bad_polys = True
        # Ticket 20261227-133852-91ee2da5 (P2): single-ticket fix strictly scoped to
        # native.pickup.21007380 (Prayer Room -> Hero's Rune). Block the exposed wooden
        # crate/railing hop (baked.132442 step_jump / baked.137669 drop at X~279..283, Y~42.8, Z~173..174)
        # so ERNav stays on the safer interior floor without affecting any other goal.
        if str(request.get("goalId") or "") == "native.pickup.21007380":
            m21_crate = (
                (cx_m21p >= 278.9) & (cx_m21p <= 283.1)
                & (cy_m21p >= 42.35) & (cy_m21p <= 44.0)
                & (cz_m21p >= 171.5) & (cz_m21p <= 175.5)
            )
            if 0 <= start_p < n_poly:
                m21_crate[start_p] = False
            if 0 <= end_p < n_poly:
                m21_crate[end_p] = False
            if np.any(m21_crate):
                bad_polys |= m21_crate
                has_bad_polys = True
    if "m21_01_00_00" in sub_mids and len(mesh.src):
        # Ticket 20261211-162529-12c4599b (P1): Specimen Storehouse loft (Y~378m) north of
        # the real wooden rafter (Z <= 323.2m) contains baked static elevator-cage & brick
        # wall-cornice polys over empty air (X in [220, 238], Y in [375.5, 380.5], Z in [323.6, 335.0]).
        # Blocking them keeps ERNav on the real wooden rafters ([230,378,321] -> [221,378,307] -> [207.5,378,306.5]).
        cx_m211 = mesh.centres[:, 0]
        cy_m211 = mesh.centres[:, 1]
        cz_m211 = mesh.centres[:, 2]
        m211_cornice = (
            (cx_m211 >= 220.0) & (cx_m211 <= 238.0)
            & (cy_m211 >= 375.5) & (cy_m211 <= 380.5)
            & (cz_m211 >= 323.6) & (cz_m211 <= 335.0)
        )
        if 0 <= start_p < n_poly:
            m211_cornice[start_p] = False
        if 0 <= end_p < n_poly:
            m211_cornice[end_p] = False
        if np.any(m211_cornice):
            bad_polys |= m211_cornice
            has_bad_polys = True
    if "m28_00_00_00" in sub_mids and len(mesh.src):
        # Ticket 20261211-184328-34992abd (P1): Midra's Manse one-way double door 28001541
        # (AEG464_010_0500 at [-12.85, 3.0, -38.0], flag 28008541) was excluded as a gate_body
        # during ERNav baking but missing from door-links.json. Block the doorway slab whenever
        # door flag 28008541 (or post-door library-shelf flag 28008500 for pre-v0.2.16 HUD) is not open.
        _open_m28 = {str(f) for f in (request.get("openFlags") or ())} | {str(f) for f in (request.get("openEntranceFlags") or ())}
        if "28008541" not in _open_m28 and "28008500" not in _open_m28:
            cx_m28 = mesh.centres[:, 0]
            cy_m28 = mesh.centres[:, 1]
            cz_m28 = mesh.centres[:, 2]
            m28_door = (
                (cx_m28 >= -13.9) & (cx_m28 <= -11.7)
                & (cy_m28 >= 1.0) & (cy_m28 <= 7.0)
                & (cz_m28 >= -43.0) & (cz_m28 <= -33.0)
            )
            if 0 <= start_p < n_poly:
                m28_door[start_p] = False
            if 0 <= end_p < n_poly:
                m28_door[end_p] = False
            if np.any(m28_door):
                bad_polys |= m28_door
                has_bad_polys = True
        # Ticket 20261211-184056-d03a2809 (P2): Midra's Manse solid wooden bookshelf east of
        # [68.89, 2.7, -104.9] on the way to native.pickup.28007040. Block only the bookshelf footprint
        # so ERNav walks around the open south hallway (Z <= -106.4) instead of clipping through it.
        cx_m28b = mesh.centres[:, 0]
        cy_m28b = mesh.centres[:, 1]
        cz_m28b = mesh.centres[:, 2]
        m28_shelf = (
            (cx_m28b >= 69.6) & (cx_m28b <= 74.5)
            & (cy_m28b >= 1.5) & (cy_m28b <= 4.5)
            & (cz_m28b >= -105.6) & (cz_m28b <= -102.5)
        )
        if 0 <= start_p < n_poly:
            m28_shelf[start_p] = False
        if 0 <= end_p < n_poly:
            m28_shelf[end_p] = False
        if np.any(m28_shelf):
            bad_polys |= m28_shelf
            has_bad_polys = True
    if has_bad_polys and len(mesh.src):
        blocked |= bad_polys[mesh.src] | bad_polys[mesh.dst]
    virt_coords: list[np.ndarray] = []  # index v_i -> node id n_poly + v_i
    virt_poly_parent: dict[int, int] = {}

    def _alloc_virt(pt3, parent_poly: int = -1) -> int:
        nid = n_poly + len(virt_coords)
        virt_coords.append(np.asarray(pt3, dtype=np.float64))
        if parent_poly >= 0:
            virt_poly_parent[nid] = parent_poly
        return nid

    straddle_splits: dict[int, list[tuple[np.ndarray, np.ndarray, int]]] = {}
    oneway_straddles: list[tuple[int, int, list[float], list[float]]] = []
    if closed:
        rx0_w = b_blk0.rx0 - mesh.offset[0]
        rx1_w = b_blk0.rx1 - mesh.offset[0]
        rz0_w = b_blk0.rz0 - mesh.offset[2]
        rz1_w = b_blk0.rz1 - mesh.offset[2]
        cy_w = b_blk0.cy - mesh.offset[1]
        for d_row in closed:
            if d_row.get("yaw") is None or not d_row.get("position"):
                continue
            c_d = np.asarray(d_row["position"], dtype=np.float64)
            hw_d = float(d_row.get("halfWidth", 1.5)) + float(d_row.get("halfDepth", 0.25)) + 0.35
            hh_d = float(d_row.get("height", 3.0)) + 1.2
            cand_sp = np.flatnonzero(
                (rx0_w <= c_d[0] + hw_d)
                & (rx1_w >= c_d[0] - hw_d)
                & (rz0_w <= c_d[2] + hw_d)
                & (rz1_w >= c_d[2] - hw_d)
                & (np.abs(cy_w - c_d[1]) <= hh_d)
            )
            if not len(cand_sp):
                continue
            yaw_rad = math.radians(float(d_row["yaw"]))
            n_d = np.array([math.sin(yaw_rad), 0.0, math.cos(yaw_rad)], dtype=np.float64)
            t_d = np.array([math.cos(yaw_rad), 0.0, -math.sin(yaw_rad)], dtype=np.float64)
            hw_raw = float(d_row.get("halfWidth", 1.5))
            is_sb_split = bool(d_row.get("staticBarrier"))
            for sp_i in cand_sp:
                p_idx = int(sp_i)
                corners_xz = (
                    (rx0_w[p_idx], rz0_w[p_idx]),
                    (rx0_w[p_idx], rz1_w[p_idx]),
                    (rx1_w[p_idx], rz0_w[p_idx]),
                    (rx1_w[p_idx], rz1_w[p_idx]),
                )
                tdots = [(cx_k - c_d[0]) * t_d[0] + (cz_k - c_d[2]) * t_d[2] for cx_k, cz_k in corners_xz]
                if max(tdots) < -hw_raw - 0.15 or min(tdots) > hw_raw + 0.15:
                    continue
                if is_sb_split and (min(tdots) < -hw_raw - 0.50 or max(tdots) > hw_raw + 0.50):
                    continue
                dots = [(cx_k - c_d[0]) * n_d[0] + (cz_k - c_d[2]) * n_d[2] for cx_k, cz_k in corners_xz]
                if min(dots) < -0.05 and max(dots) > 0.05:
                    # Verify the door actually blocks passage across this rectangle
                    p_plus = [c_d[0] + n_d[0] * 0.8, float(cy_w[p_idx]), c_d[2] + n_d[2] * 0.8]
                    p_minus = [c_d[0] - n_d[0] * 0.8, float(cy_w[p_idx]), c_d[2] - n_d[2] * 0.8]
                    blk_pm = crosses_door(p_plus, p_minus, d_row)
                    blk_mp = crosses_door(p_minus, p_plus, d_row)
                    if blk_pm or blk_mp:
                        if p_idx not in straddle_splits:
                            p_plus_cl = _clamp_in_poly(b_blk0, mesh.offset, p_idx, p_plus, inset=0.04)
                            p_minus_cl = _clamp_in_poly(b_blk0, mesh.offset, p_idx, p_minus, inset=0.04)
                            twin_id = _alloc_virt(p_minus_cl, parent_poly=p_idx)
                            straddle_splits[p_idx] = [(c_d, n_d, twin_id)]
                            if not blk_pm:
                                oneway_straddles.append((p_idx, twin_id, p_plus_cl, p_minus_cl))
                            elif not blk_mp:
                                oneway_straddles.append((twin_id, p_idx, p_minus_cl, p_plus_cl))

    def _route_split_poly(p_id: int, ref_pt) -> int:
        splits = straddle_splits.get(p_id)
        if not splits:
            return p_id
        c_d, n_d, twin_id = splits[0]
        side = (float(ref_pt[0]) - c_d[0]) * n_d[0] + (float(ref_pt[2]) - c_d[2]) * n_d[2]
        return p_id if side >= 0.0 else twin_id

    if start_p >= 0 and start_p in straddle_splits:
        start_p = _route_split_poly(int(start_p), request["start"])
    if end_p >= 0 and end_p in straddle_splits:
        end_p = _route_split_poly(int(end_p), request["target"])

    nbase = len(mesh.src)
    nwalk = nbase - mesh.ledges_used
    from moving_passages import load as load_moving_passages, permit as permit_moving_passage, state as mp_state
    moving_rows: dict[str, dict] = {}
    for sm_mp in sub_mids:
        try:
            moving_rows.update(load_moving_passages(_NAVMESH_ROOT, req_for_doors, sm_mp))
        except Exception:
            pass
    if moving_rows and mesh.ledges_used > 0:
        for mp_r in moving_rows.values():
            if mp_state(req_for_doors, mp_r) == "clear":
                continue
            did_mp = str(mp_r.get("descentLinkId") or "")
            if preview_moving_link_ids and did_mp in preview_moving_link_ids:
                continue
            df_mp = mp_r.get("descentFrom")
            cy_mp = mp_r.get("belowClearanceY")
            if isinstance(df_mp, list) and len(df_mp) == 3 and isinstance(cy_mp, (int, float)):
                cy_f = float(cy_mp)
                la_mp = mesh.ledge_anchors[:, 0]
                lb_mp = mesh.ledge_anchors[:, 1]
                mp_hit = (
                    (la_mp[:, 1] >= cy_f)
                    & (lb_mp[:, 1] < cy_f)
                    & (((la_mp[:, 0] - float(df_mp[0])) ** 2 + (la_mp[:, 2] - float(df_mp[2])) ** 2) <= 42.25)
                )
                blocked[nwalk:] |= mp_hit
    inc_used = np.empty(0, dtype=np.int64)
    inc_src = np.empty(0, dtype=np.int32)
    inc_dst = np.empty(0, dtype=np.int32)
    inc_cost = np.empty(0, dtype=np.float64)
    if straddle_splits:
        is_split = np.zeros(n_poly, dtype=bool)
        is_split[list(straddle_splits.keys())] = True
        # Re-evaluate walk edges incident to split polygons at their shared portal instead of global rectangle centroid
        w_s = mesh.src[:nwalk]
        w_d = mesh.dst[:nwalk]
        for wi in np.flatnonzero(is_split[w_s] | is_split[w_d]):
            ui, vi = int(w_s[wi]), int(w_d[wi])
            px = 0.5 * (max(b_blk0.rx0[ui], b_blk0.rx0[vi]) + min(b_blk0.rx1[ui], b_blk0.rx1[vi])) - mesh.offset[0]
            pz = 0.5 * (max(b_blk0.rz0[ui], b_blk0.rz0[vi]) + min(b_blk0.rz1[ui], b_blk0.rz1[vi])) - mesh.offset[2]
            py = 0.5 * (b_blk0.cy[ui] + b_blk0.cy[vi]) - mesh.offset[1]
            p_mid = [px, py, pz]
            u_pt = p_mid if ui in straddle_splits else mesh.centres[ui]
            v_pt = p_mid if vi in straddle_splits else mesh.centres[vi]
            blocked[wi] = any(crosses_door(u_pt, p_mid, dr) or crosses_door(p_mid, v_pt, dr) for dr in closed)

        dedup_idx = bcache["dedup_idx"]
        non_inc_mask = (~blocked[dedup_idx]) & (~is_split[mesh.src[dedup_idx]]) & (~is_split[mesh.dst[dedup_idx]])
        used = dedup_idx[non_inc_mask]
        src_base = mesh.src[used]
        dst_base = mesh.dst[used]
        cost_base = bcache["cost_full"][used].copy()
        is_ledge = used >= nwalk

        inc_used = np.flatnonzero((is_split[mesh.src] | is_split[mesh.dst]) & (~blocked)).astype(np.int64)
        if len(inc_used):
            inc_src = mesh.src[inc_used].astype(np.int32, copy=True)
            inc_dst = mesh.dst[inc_used].astype(np.int32, copy=True)
            inc_cost = bcache["cost_full"][inc_used].copy()
            for idx_u in range(len(inc_used)):
                code_u = int(inc_used[idx_u])
                su, du = int(inc_src[idx_u]), int(inc_dst[idx_u])
                if code_u < nwalk:
                    ref_u = ref_v = [
                        0.5 * (max(b_blk0.rx0[su], b_blk0.rx0[du]) + min(b_blk0.rx1[su], b_blk0.rx1[du])) - mesh.offset[0],
                        0.5 * (b_blk0.cy[su] + b_blk0.cy[du]) - mesh.offset[1],
                        0.5 * (max(b_blk0.rz0[su], b_blk0.rz0[du]) + min(b_blk0.rz1[su], b_blk0.rz1[du])) - mesh.offset[2],
                    ]
                else:
                    anc = mesh.ledge_anchors[code_u - nwalk]
                    ref_u, ref_v = anc[0], anc[1]
                if su in straddle_splits:
                    inc_src[idx_u] = _route_split_poly(su, ref_u)
                if du in straddle_splits:
                    inc_dst[idx_u] = _route_split_poly(du, ref_v)
    else:
        dedup_idx = bcache["dedup_idx"]
        used = dedup_idx[~blocked[dedup_idx]]
        src_base = mesh.src[used]
        dst_base = mesh.dst[used]
        cost_base = bcache["cost_full"][used].copy()
        is_ledge = used >= nwalk

    # Precompute fast AABBs on closed doors to skip 99% of crosses_door calls
    closed_boxes = []
    for dr in closed:
        dpos = dr.get("position")
        if dpos:
            drad = float(dr.get("halfWidth", 1.5)) + float(dr.get("height", 3.0)) + float(dr.get("halfDepth", 0.25)) + 0.5
            closed_boxes.append((dr, float(dpos[0]) - drad, float(dpos[0]) + drad, float(dpos[1]) - drad, float(dpos[1]) + drad, float(dpos[2]) - drad, float(dpos[2]) + drad))

    def _seg_hits_doors(pa, pb, ridden_pids_set=None) -> bool:
        if not closed_boxes:
            return False
        x0_s, x1_s = (pa[0], pb[0]) if pa[0] <= pb[0] else (pb[0], pa[0])
        y0_s, y1_s = (pa[1], pb[1]) if pa[1] <= pb[1] else (pb[1], pa[1])
        z0_s, z1_s = (pa[2], pb[2]) if pa[2] <= pb[2] else (pb[2], pa[2])
        for dr, xl, xh, yl, yh, zl, zh in closed_boxes:
            if x1_s < xl or x0_s > xh or z1_s < zl or z0_s > zh or y1_s < yl or y0_s > yh:
                continue
            if ridden_pids_set:
                did_s = str(dr.get("id") or "")
                if did_s.startswith("liftshaft:"):
                    pts_id = did_s.split(":")
                    if len(pts_id) >= 3 and pts_id[2] in ridden_pids_set:
                        continue
                elif any(_SPECIAL_RIDDEN_DOOR_EXEMPTIONS.get(pid_s) == did_s for pid_s in ridden_pids_set):
                    continue
            if crosses_door(pa, pb, dr):
                return True
        return False

    all_centres = np.vstack((mesh.centres, np.asarray(virt_coords, dtype=np.float64))) if virt_coords else mesh.centres

    from traversal_preference import DIFFICULTY_COST, travel_factor, traversal_effort

    # Evaluate dynamic & authored connections (including off-mesh virtual nodes for un-snapped curated links!)
    scoped_goals = _scoped_goals_for_req(request)
    blocked_trans = request.get("blockedTransitions") or ()
    blocked_str_ids = {str(x) for x in blocked_trans if isinstance(x, str)}
    blocked_dicts = [x for x in blocked_trans if isinstance(x, dict)]
    allowed_tr = policy.get("allowedTransitions") if isinstance(policy.get("allowedTransitions"), list) else None
    max_drop = policy.get("maxAutomaticDrop")
    has_max_drop = isinstance(max_drop, (int, float)) and math.isfinite(max_drop)

    def _node_pos(nid: int) -> np.ndarray:
        return mesh.centres[nid] if nid < n_poly else virt_coords[nid - n_poly]

    extras = []
    a_list: list[int] = []
    b_list: list[int] = []
    weight_list: list[float] = []
    virt_starts: list[tuple[int, np.ndarray]] = []
    virt_ends: list[tuple[int, np.ndarray]] = []
    curated_poly_pairs: set[tuple[int, int]] = set()
    curated_zones: list[tuple[np.ndarray, np.ndarray, float]] = []
    same_poly_curated: list[tuple[int, np.ndarray, list[str], str, list[dict | None]]] = []
    for u_ow_st, v_ow_st, pa_ow_st, pb_ow_st in oneway_straddles:
        if not _seg_hits_doors(pa_ow_st, pb_ow_st):
            extras.append((np.asarray([pa_ow_st, pb_ow_st], dtype=np.float64), ["walk"], None, [None]))
            a_list.append(int(u_ow_st))
            b_list.append(int(v_ow_st))
            weight_list.append(max(0.01, float(math.dist(pa_ow_st, pb_ow_st))))

    # Identify traced lifts & stateOnly lifts so raw lift-links never shadow authored lift-traces (mirrors route_server lines 807-814)
    from lift_traces import two_way as lift_two_way
    open_req_flags = set(req_for_doors.get("openEntranceFlags") or ())
    live_lift_states = {
        str(x.get("id")): x.get("state")
        for x in (req_for_doors.get("lifts") or ())
        if isinstance(x, dict) and x.get("id")
    }
    live_lift_docks = {
        str(x.get("id")): x.get("dockState")
        for x in (req_for_doors.get("lifts") or ())
        if isinstance(x, dict) and x.get("id")
    }
    traced_lift_ids = {
        str(e.row.get("liftId"))
        for e in mesh.links
        if e.kind == "trace_lift"
        and (not e.row.get("goalIds") or scoped_goals.intersection(e.row["goalIds"]))
        and (not e.row.get("phase") or e.row["phase"] in open_req_flags)
    }
    state_only_lifts = {
        str(x.get("id"))
        for x in (req_for_doors.get("lifts") or ())
        if isinstance(x, dict) and x.get("stateOnly")
    }
    pref_doc = _jcached(_GUIDES_DIR / "preferred-player-transitions.json")
    sub_mids_set = set(sub_mids)
    pref_goals = [
        p for p in (pref_doc.get("links") or ())
        if p.get("map") in sub_mids_set and p.get("goalId") in scoped_goals
    ]

    curated_terminal_cands: list[tuple[np.ndarray, list[str], str, list[dict | None], int, float, set[str]]] = []
    tight_pairs_list = bcache.get("tight_pairs") or mesh.pairs
    _fv_ids_set = _fv_canonical_ids()
    for edge, (pa_eff, pb_eff) in zip(mesh.links, tight_pairs_list):
        row = edge.row
        one_way_from_b = False
        if edge.kind == "lift":
            lid_row = str(row.get("id") or "")
            if lid_row in traced_lift_ids:
                continue
            # Tickets 20261205-164928-52ae75a8 & 20261205-165054-01c5a46d:
            # Lifts locked only on the upper call lever (EMEVD 90005502 locking callFrom, unlockFromSide=='b')
            # start docked at the lower landing (dockState=='b') and are physically rideable ONE-WAY upward (b -> a),
            # while a -> b from the locked upper landing remains strictly blocked.
            _ufl_e = str(row.get("unlockFlag") or "0").strip()
            _unlock_unmet_e = bool(_ufl_e and _ufl_e != "0" and (_ufl_e not in open_req_flags or ("!" + _ufl_e) in open_req_flags))
            if row.get("unlockFromSide") == "b" and (
                (live_lift_states.get(lid_row) == "locked" and live_lift_docks.get(lid_row) == "b")
                or (live_lift_states.get(lid_row) == "unknown" and _unlock_unmet_e)
            ):
                one_way_from_b = True
            elif lid_row in state_only_lifts:
                continue
        if row.get("goalIds") and not scoped_goals.intersection(row["goalIds"]):
            continue
        if any(str(fl) not in open_req_flags or "!"+str(fl) in open_req_flags for fl in (row.get("requiredOpenFlags") or ())):
            continue
        reason = None if one_way_from_b else restriction(edge, req_for_doors, map_layer=mesh.map_layer)
        # In preview mode, allow reusablePhysicalPassage walk_gap links whose requiredOpenFlag belongs to previewed doors
        if reason == "locked or unknown" and preview_open_door_ids and edge.kind == "traversal":
            if row.get("reusablePhysicalPassage") and row.get("kind") == "walk_gap":
                reason = None
        elif reason == "special state" and edge.kind == "traversal" and row.get("requiredMovingPassage"):
            if not (row.get("transportOnly") or row.get("requiresGesture") or row.get("postCollapseOnly")):
                if preview_moving_link_ids and str(row.get("id") or "") in preview_moving_link_ids:
                    reason = None
                elif moving_rows and permit_moving_passage(row, moving_rows, req_for_doors):
                    reason = None
        # Allow two-way callable lifts when state is unknown (not locked) and prerequisites are satisfied (mirrors route_server.py:813)
        elif reason == "lift state unknown or locked" and edge.kind == "lift":
            lid_chk = str(row.get("id") or "")
            l_st = live_lift_states.get(lid_chk, "unknown")
            if l_st == "unknown" and lid_chk != "lift:34101510":
                prereqs_ok = all(
                    (not row.get(fk)) or str(row.get(fk)) == "0" or str(row.get(fk)) in open_req_flags
                    for fk in ("unlockFlag", "requiredOpenFlag", "requiresFlag")
                ) and all(str(fl) in open_req_flags for fl in (row.get("requiredOpenFlags") or ()))
                is_ungated_cage = bool(
                    row.get("authored")
                    and str(row.get("unlockFlag") or "0") == "0"
                    and not row.get("callFrom")
                    and not row.get("callTo")
                    and str(row.get("positionFlag") or "") not in open_req_flags
                )
                if prereqs_ok and (lift_two_way(lid_chk, open_req_flags) or is_ungated_cage or str(row.get("unlockFlag") or "0") == "0" or str(row.get("unlockFlag") or "") in open_req_flags):
                    reason = None
        if reason is not None:
            continue

        if edge.kind == "door":
            if pa_eff < 0 or pb_eff < 0 or pa_eff == pb_eff:
                continue
            p_a, p_b = mesh.centres[pa_eff], mesh.centres[pb_eff]
            normal = np.asarray(edge.end) - np.asarray(edge.start)
            centre = np.asarray(row["position"])
            if ((p_a - centre) @ normal >= 0 or (p_b - centre) @ normal <= 0 or abs(p_a[1] - p_b[1]) > 1.25 or not crosses_door(p_a, p_b, row)):
                continue

        pa_eff, pb_eff = int(pa_eff), int(pb_eff)
        if one_way_from_b:
            directions = [(True, pb_eff, pa_eff)]
        else:
            directions = [(False, pa_eff, pb_eff)]
            if edge.both:
                directions.append((True, pb_eff, pa_eff))

        for rev, u_raw, v_raw in directions:
            det = _edge_detail(edge, rev, req_for_doors)
            if det is None:
                continue
            pts_e, kinds_e, lid, meta_e = det
            if bnd_lo_hi is not None:
                b_lo, b_hi = bnd_lo_hi
                if any(
                    not (b_lo[0] - 0.15 <= float(pe[0]) <= b_hi[0] + 0.15 and b_lo[1] - 0.15 <= float(pe[1]) <= b_hi[1] + 0.15 and b_lo[2] - 0.15 <= float(pe[2]) <= b_hi[2] + 0.15)
                    for pe in pts_e
                ):
                    continue
            if allowed_tr is not None and any(k not in allowed_tr and k != "walk" for k in kinds_e):
                continue
            is_fv_link = bool(row.get("fieldVerified")) or (lid in _fv_ids_set)
            is_curated = (edge.kind != "capability") and not row.get("autoBridge") and (not lid.startswith(_GENERIC_PREFIXES) or bool(row.get("authoredPassageId")))
            is_verified_traversal = (edge.kind == "traversal") and not row.get("autoBridge")
            if has_max_drop and not is_curated and not row.get("scriptedFall"):
                if any(k in ("drop", "drop_move") and (pts_e[si, 1] - pts_e[si + 1, 1]) > float(max_drop) + 0.05 for si, k in enumerate(kinds_e)):
                    continue
            if blocked_str_ids and (lid in blocked_str_ids or lid.split(":")[0] in blocked_str_ids):
                continue
            if blocked_dicts and any(
                k == bad.get("kind") and math.dist(pts_e[0], bad.get("from", (9e9, 0, 0))) < 0.08 and math.dist(pts_e[-1], bad.get("to", (9e9, 0, 0))) < 0.08
                for k in set(kinds_e)
                for bad in blocked_dicts
            ):
                continue

            # Exempt a ridden lift's own shaft barrier when checking door crossings
            edge_pids = _ridden_lift_pids([m for m in meta_e if m is not None])

            if (
                edge.kind == "trace_lift"
                and u_raw >= 0
                and math.dist(pts_e[0], edge.end if rev else edge.start) > 0.25
                and hasattr(b_blk0, "resolve_many")
            ):
                _u_call = int(b_blk0.resolve_many(np.asarray([pts_e[0]], dtype=np.float64) + mesh.offset, r=1.2, up=1.0, down=1.0)[0])
                if _u_call >= 0:
                    u_raw = _u_call

            u_split = _route_split_poly(u_raw, pts_e[0]) if u_raw >= 0 else -1
            v_split = _route_split_poly(v_raw, pts_e[-1]) if v_raw >= 0 else -1

            # Use virtual nodes when endpoints lie off Format-2 floor or collapse onto same poly
            need_virt_u = u_raw < 0 or (u_split == v_split and edge.kind != "door")
            need_virt_v = v_raw < 0 or (u_split == v_split and edge.kind != "door")
            if (need_virt_u or need_virt_v) and edge.kind in ("capability", "door"):
                continue
            if sep_labels is not None and sep_pairs and edge.kind == "capability" and u_raw >= 0 and v_raw >= 0:
                if (int(sep_labels[u_raw]), int(sep_labels[v_raw])) in sep_pairs:
                    continue

            if edge.kind in ("waygate", "transport"):
                if not need_virt_u and u_raw >= 0:
                    u_chk = _clamp_in_poly(b_blk0, mesh.offset, u_raw, pts_e[0], inset=0.04)
                    if _seg_hits_doors(u_chk, pts_e[0], edge_pids):
                        continue
                if not need_virt_v and v_raw >= 0:
                    v_chk = _clamp_in_poly(b_blk0, mesh.offset, v_raw, pts_e[-1], inset=0.04)
                    if _seg_hits_doors(pts_e[-1], v_chk, edge_pids):
                        continue
            else:
                check_chain = list(pts_e)
                if not need_virt_u and u_raw >= 0:
                    u_chk = _clamp_in_poly(b_blk0, mesh.offset, u_raw, pts_e[0], inset=0.04)
                    check_chain = [u_chk, *check_chain]
                if not need_virt_v and v_raw >= 0:
                    v_chk = _clamp_in_poly(b_blk0, mesh.offset, v_raw, pts_e[-1], inset=0.04)
                    check_chain = [*check_chain, v_chk]
                if any(_seg_hits_doors(p, q, edge_pids) for p, q in zip(check_chain, check_chain[1:])):
                    continue

            if is_curated and edge.kind == "traversal" and u_split == v_split and len(pts_e) >= 2 and all(k == "walk_gap" for k in kinds_e) and float(math.dist(pts_e[0], pts_e[-1])) <= 1.65:
                same_poly_curated.append((u_split, pts_e, kinds_e, lid, meta_e))

            if need_virt_u:
                u_node = _alloc_virt(pts_e[0])
                virt_starts.append((u_node, pts_e[0]))
                if u_raw >= 0:
                    u_anch = _clamp_in_poly(b_blk0, mesh.offset, u_raw, pts_e[0], inset=0.04)
                    if not _seg_hits_doors(u_anch, pts_e[0], edge_pids):
                        d_uv = float(math.dist(_node_pos(u_split), pts_e[0]))
                        w_step = np.asarray([u_anch, pts_e[0]], dtype=np.float64)
                        extras.append((w_step, ["walk"], None, [None]))
                        a_list.append(u_split); b_list.append(u_node); weight_list.append(max(0.01, 0.5 * d_uv if is_curated else d_uv))
            else:
                u_node = u_split

            if need_virt_v:
                v_node = _alloc_virt(pts_e[-1])
                virt_ends.append((v_node, pts_e[-1]))
                if v_raw >= 0:
                    v_anch = _clamp_in_poly(b_blk0, mesh.offset, v_raw, pts_e[-1], inset=0.04)
                    if not _seg_hits_doors(pts_e[-1], v_anch, edge_pids):
                        d_vu = float(math.dist(pts_e[-1], _node_pos(v_split)))
                        w_step2 = np.asarray([pts_e[-1], v_anch], dtype=np.float64)
                        extras.append((w_step2, ["walk"], None, [None]))
                        a_list.append(v_node); b_list.append(v_split); weight_list.append(max(0.01, 0.5 * d_vu if is_curated else d_vu))
            else:
                v_node = v_split

            diff_pen = max(
                float(DIFFICULTY_COST.get(row.get("difficulty"), 0.0)),
                float(row.get("difficultyPenalty") or 0.0),
            )
            if is_verified_traversal:
                if u_split >= 0 and v_split >= 0 and u_split != v_split:
                    curated_poly_pairs.add((u_split, v_split))
                mid_c = 0.5 * (pts_e[0] + pts_e[-1])
                dir_c = pts_e[-1] - pts_e[0]
                curated_zones.append((mid_c, dir_c, diff_pen))

            seg_len = float(np.linalg.norm(np.diff(pts_e, axis=0), axis=1).sum())
            u_ref = np.asarray(request["start"], dtype=np.float64) if u_node == start_p else _node_pos(u_node)
            v_ref = np.asarray(request["target"], dtype=np.float64) if v_node == end_p else _node_pos(v_node)
            approach_len = float(math.dist(u_ref, pts_e[0]) + math.dist(pts_e[-1], v_ref))
            is_pref_goal = bool(
                pref_goals
                and any(math.dist(pts_e[0], pg["from"]) < 2.5 and math.dist(pts_e[-1], pg["to"]) < 2.0 for pg in pref_goals)
            )
            if edge.kind in ("traversal", "capability"):
                eff_row = {
                    "kind": kinds_e[0] if len(kinds_e) == 1 else row.get("kind", "walk_gap"),
                    "from": pts_e[0].tolist(),
                    "to": pts_e[-1].tolist(),
                    "points": pts_e.tolist() if len(pts_e) > 2 else None,
                    "segmentKinds": list(kinds_e) if len(pts_e) > 2 else None,
                    "difficulty": row.get("difficulty"),
                    "difficultyPenalty": row.get("difficultyPenalty", 0.0),
                    "protectedFall": row.get("protectedFall", False),
                }
                eff_e = float(traversal_effort(eff_row))
                if edge.kind == "traversal" and is_fv_link and len(pts_e) > 2:
                    # Waive quadratic unwalked-fall height uncertainty surcharge on user-field-walked multi-point traces
                    quad_drop = 0.0
                    si_q = 0
                    while si_q < len(kinds_e):
                        kq = kinds_e[si_q]
                        if kq not in ("drop", "drop_move"):
                            si_q += 1
                            continue
                        sj_q = si_q + 1
                        while sj_q < len(kinds_e) and kinds_e[sj_q] == kq:
                            sj_q += 1
                        quad_drop += min(80.0, 2.0 * max(0.0, float(pts_e[si_q, 1] - pts_e[sj_q, 1]) - 2.0) ** 2)
                        si_q = sj_q
                    eff_e = max(0.0, eff_e - quad_drop)
                dj_kinds = ("jump", "step_jump") if is_curated else ("jump", "step_jump", "mount_jump")
                eff_e += sum(
                    min(80.0, 2.0 * max(0.0, float(pts_e[si, 1] - pts_e[si + 1, 1]) - 2.0) ** 2)
                    for si, ks in enumerate(kinds_e)
                    if ks in dj_kinds
                )
                tf_e = float(travel_factor(eff_row))
                if edge.kind == "capability":
                    eff_e += 22.0
                elif not is_verified_traversal and not is_curated:
                    eff_e += 8.0
                if is_fv_link:
                    if (
                        math.dist(request["start"], pts_e[0]) <= 1.2
                        or (math.dist(request["start"], pts_e[0]) <= 12.0 and math.dist(request["target"], pts_e[-1]) <= 6.0)
                        or ("jump" not in kinds_e)
                    ):
                        eff_e = max(0.0, eff_e * 0.20 - 6.0)
                    else:
                        eff_e = max(0.0, eff_e - 8.0)
                elif is_pref_goal:
                    eff_e = max(0.0, eff_e - 8.0)
                # R222r3 (QA 14:17 P0-1 general guard): Penalize non-protectedFall dungeon >=5.0m drop links
                # whose takeoff is mid-air (off walkable mesh) AND whose landing sits on a razor-edge cliff lip
                # (<0.35m from another >5.0m drop), so safe walking paths always win without hardcoded coords.
                _cliff_lip_midair_drop = False
                if edge.kind == "traversal" and not row.get("protectedFall") and len(pts_e) >= 2 and hasattr(b_blk0, "first") and getattr(b_blk0, "bw", 0) > 0:
                    _clm_cache = getattr(b_blk0, "_r222r3_cliff_lip_drop", None)
                    if _clm_cache is None:
                        _clm_cache = {}
                        b_blk0._r222r3_cliff_lip_drop = _clm_cache
                    _clm_key = (lid, len(pts_e))
                    _clm_hit = _clm_cache.get(_clm_key)
                    if _clm_hit is None:
                        _clm_hit = False
                        import ernav_router as _er_clm
                        _si_c = 0
                        while _si_c < len(kinds_e):
                            if kinds_e[_si_c] in ("drop", "drop_move") or float(pts_e[_si_c, 1] - pts_e[_si_c + 1, 1]) >= 3.0:
                                _sj_c = _si_c + 1
                                while _sj_c < len(kinds_e) and (kinds_e[_sj_c] in ("drop", "drop_move") or float(pts_e[_sj_c, 1] - pts_e[_sj_c + 1, 1]) >= 2.0):
                                    _sj_c += 1
                                if float(pts_e[_si_c, 1] - pts_e[_sj_c, 1]) >= 5.0:
                                    _p0_c = pts_e[_si_c].tolist()
                                    _p1_c = pts_e[_sj_c].tolist()
                                    _snap0 = int(mesh.snap([_p0_c], 1.5)[0])
                                    _cd1 = _er_clm.voxel_cliff_edge_dist_at_world(
                                        b_blk0,
                                        float(_p1_c[0]) + float(mesh.offset[0]),
                                        float(_p1_c[1]) + float(mesh.offset[1]),
                                        float(_p1_c[2]) + float(mesh.offset[2]),
                                    )
                                    if _snap0 < 0 and _cd1 is not None and float(_cd1) < 0.35:
                                        _clm_hit = True
                                        break
                                _si_c = _sj_c
                            else:
                                _si_c += 1
                        _clm_cache[_clm_key] = _clm_hit
                    _cliff_lip_midair_drop = bool(_clm_hit)
                if _cliff_lip_midair_drop:
                    w_core = seg_len * tf_e + eff_e + 240.0
                else:
                    w_core = seg_len * (0.82 * tf_e if is_fv_link else tf_e) + eff_e
                w_val = max(0.01, 0.85 * approach_len + w_core)
                _chk_wall_link = (any(k == "walk" for k in kinds_e) or str(lid or "").startswith("field.auto."))
                if _chk_wall_link and hasattr(b_blk0, "first") and getattr(b_blk0, "bw", 0) > 0:
                    _wh_cache = getattr(b_blk0, "_r193_link_wall_hits", None)
                    if _wh_cache is None:
                        _wh_cache = {}
                        b_blk0._r193_link_wall_hits = _wh_cache
                    _wh_key = (lid, len(pts_e))
                    wall_hits_e = _wh_cache.get(_wh_key)
                    if wall_hits_e is None:
                        wall_hits_e = 0
                        for p_ea, p_eb, k_ea in zip(pts_e, pts_e[1:], kinds_e):
                            if k_ea != "walk" and not str(lid or "").startswith("field.auto."):
                                continue
                            dh_ea = math.hypot(float(p_eb[0] - p_ea[0]), float(p_eb[2] - p_ea[2]))
                            if dh_ea < 0.25:
                                continue
                            n_chk = max(2, min(10, int(math.ceil(dh_ea / 0.50))))
                            for kc in range(1, n_chk):
                                fc = kc / float(n_chk)
                                px_c = float(p_ea[0] + (p_eb[0] - p_ea[0]) * fc) + float(mesh.offset[0])
                                py_c = float(p_ea[1] + (p_eb[1] - p_ea[1]) * fc) + float(mesh.offset[1])
                                pz_c = float(p_ea[2] + (p_eb[2] - p_ea[2]) * fc) + float(mesh.offset[2])
                                if _is_static_wall_pt(b_blk0, px_c, py_c, pz_c):
                                    wall_hits_e += 1
                                    break
                        _wh_cache[_wh_key] = wall_hits_e
                    if wall_hits_e > 0:
                        w_val += (240.0 if not is_fv_link else 200.0) * wall_hits_e
            elif edge.kind == "ladder":
                w_core = seg_len + 8.0 + diff_pen
                w_val = max(0.01, approach_len + w_core)
            elif edge.kind in ("lift", "trace_lift"):
                w_core = 0.5 * seg_len + 5.0 + diff_pen
                w_val = max(0.01, approach_len + w_core)
            else:
                w_core = seg_len + diff_pen
                w_val = max(0.01, approach_len + w_core)
            extras.append((pts_e, kinds_e, lid, meta_e))
            a_list.append(u_node)
            b_list.append(v_node)
            weight_list.append(w_val)
            if is_curated or is_fv_link:
                curated_terminal_cands.append((pts_e, kinds_e, lid, meta_e, u_node, w_core, edge_pids))

    # Attach forward-only recorded walks from data/navmesh/verified-links/*.json
    for sm_vw in sub_mids:
        for v_lid, v_pts_list in _load_verified_walks(sm_vw):
            pts_vw = np.asarray(v_pts_list, dtype=np.float64)
            if any(_seg_hits_doors(p, q) for p, q in zip(pts_vw, pts_vw[1:])):
                continue
            u_vw_raw = int(b_blk0.poly_at(*(pts_vw[0] + mesh.offset))) if hasattr(b_blk0, "poly_at") else -1
            v_vw_raw = int(b_blk0.poly_at(*(pts_vw[-1] + mesh.offset))) if hasattr(b_blk0, "poly_at") else -1
            if u_vw_raw < 0 or v_vw_raw < 0 or u_vw_raw == v_vw_raw:
                continue
            u_vw = _route_split_poly(u_vw_raw, pts_vw[0])
            v_vw = _route_split_poly(v_vw_raw, pts_vw[-1])
            if u_vw == v_vw:
                continue
            seg_len_vw = float(np.linalg.norm(np.diff(pts_vw, axis=0), axis=1).sum())
            app_vw = float(math.dist(_node_pos(u_vw), pts_vw[0]) + math.dist(pts_vw[-1], _node_pos(v_vw)))
            kinds_vw = ["walk"] * (len(pts_vw) - 1)
            metas_vw = [None] * (len(pts_vw) - 1)
            extras.append((pts_vw, kinds_vw, v_lid, metas_vw))
            a_list.append(u_vw); b_list.append(v_vw); weight_list.append(max(0.01, 0.85 * app_vw + seg_len_vw))

    # Attach native-navmesh roof-shadowed archway bridges (where single-span cellmap stored upper archway roof >3.5m overhead)
    for u_rb_raw, v_rb_raw, pa_rb, pb_rb, w_rb in (bcache.get("roof_bridges") or ()):
        if has_bad_polys and (bad_polys[u_rb_raw] or bad_polys[v_rb_raw]):
            continue
        if _seg_hits_doors(pa_rb, pb_rb):
            continue
        u_rb_s = _route_split_poly(u_rb_raw, pa_rb)
        v_rb_s = _route_split_poly(v_rb_raw, pb_rb)
        if u_rb_s == v_rb_s:
            continue
        n_rb_sub = max(1, int(math.ceil(float(math.hypot(pb_rb[0] - pa_rb[0], pb_rb[2] - pa_rb[2])) / 0.45)))
        pts_rb = np.asarray([pa_rb + (pb_rb - pa_rb) * (k_r / n_rb_sub) for k_r in range(n_rb_sub + 1)], dtype=np.float64)
        extras.append((pts_rb, ["walk"] * n_rb_sub, None, [None] * n_rb_sub))
        a_list.append(u_rb_s); b_list.append(v_rb_s); weight_list.append(w_rb)

    # Stitch consecutive off-mesh virtual link chains along off-mesh ledges/beams (<=2.2m H, <=1.0m V)
    if virt_ends and virt_starts:
        ve_pts = np.asarray([p for _, p in virt_ends], dtype=np.float64)
        vs_pts = np.asarray([p for _, p in virt_starts], dtype=np.float64)
        dh_mat = np.hypot(ve_pts[:, None, 0] - vs_pts[None, :, 0], ve_pts[:, None, 2] - vs_pts[None, :, 2])
        dv_mat = np.abs(ve_pts[:, None, 1] - vs_pts[None, :, 1])
        ei_arr, si_arr = np.nonzero((dh_mat <= 2.2) & (dv_mat <= 1.0))
        for ei_k, si_k in zip(ei_arr, si_arr):
            vn_end, p_end = virt_ends[int(ei_k)]
            vn_st, p_st = virt_starts[int(si_k)]
            if vn_end == vn_st:
                continue
            if not _seg_hits_doors(p_end, p_st):
                w_ch = np.asarray([p_end, p_st], dtype=np.float64)
                extras.append((w_ch, ["walk"], None, [None]))
                a_list.append(vn_end); b_list.append(vn_st); weight_list.append(max(0.005, float(math.dist(p_end, p_st))))

    req_s = np.asarray(request["start"], dtype=np.float64)
    req_t = np.asarray(request["target"], dtype=np.float64)
    if start_p < 0 and virt_coords:
        best_vs, best_vd = -1, 999.0
        for vi, vc in enumerate(virt_coords):
            dh = float(math.hypot(vc[0] - req_s[0], vc[2] - req_s[2]))
            dv = float(abs(vc[1] - req_s[1]))
            d3 = float(np.linalg.norm(vc - req_s))
            if dh <= 2.2 and dv <= 1.6 and d3 < best_vd and not any(crosses_door(req_s, vc, d) for d in closed):
                best_vd, best_vs = d3, n_poly + vi
        if best_vs >= 0:
            start_p = best_vs
    if start_p < 0:
        return {"state": "off_mesh", "points": [], "actions": []}

    def _clear_local_floor_ray(pa_loc: np.ndarray, pb_loc: np.ndarray) -> bool:
        if _seg_hits_doors(pa_loc, pb_loc):
            return False
        dh_r = float(math.hypot(pb_loc[0] - pa_loc[0], pb_loc[2] - pa_loc[2]))
        if dh_r < 0.05:
            return True
        n_r = max(2, int(math.ceil(dh_r / 0.25)))
        off_x, off_y, off_z = float(mesh.offset[0]), float(mesh.offset[1]), float(mesh.offset[2])
        y_prev = float(pa_loc[1]) + off_y
        f0_chk = b_blk0.floor_at(float(pa_loc[0]) + off_x, y_prev, float(pa_loc[2]) + off_z, up=0.55, down=0.55)
        if f0_chk is not None and abs(float(f0_chk) - y_prev) <= 0.45:
            y_prev = float(f0_chk)
        y_prev2 = y_prev
        for kr in range(1, n_r + 1):
            tr = kr / float(n_r)
            wx_r = float(pa_loc[0] + (pb_loc[0] - pa_loc[0]) * tr) + off_x
            wz_r = float(pa_loc[2] + (pb_loc[2] - pa_loc[2]) * tr) + off_z
            fl_r = b_blk0.floor_at(wx_r, y_prev, wz_r, up=0.75, down=0.75)
            if (
                fl_r is None
                or abs(float(fl_r) - y_prev) > 0.32
                or (kr >= 2 and abs(float(fl_r) - y_prev2) > 0.56)
                or _is_static_wall_pt(b_blk0, wx_r, float(fl_r), wz_r)
            ):
                return False
            y_prev2 = y_prev
            y_prev = float(fl_r)
        if abs(y_prev - (float(pb_loc[1]) + off_y)) > 0.45:
            return False
        return True

    rc_arr = getattr(b_blk0, "region_cells", None)
    v_start_node = -1
    orig_sp_real = int(start_p) if 0 <= start_p < n_poly else virt_poly_parent.get(int(start_p), -1)
    if orig_sp_real >= 0 and hasattr(b_blk0, "floor_at") and hasattr(b_blk0, "rx0"):
        orig_sp_node = int(start_p)
        v_start_node = _alloc_virt(req_s)
        virt_poly_parent[v_start_node] = orig_sp_real
        cl_s0 = _clamp_in_poly(b_blk0, mesh.offset, orig_sp_real, req_s, inset=0.05)
        extras.append((np.asarray([req_s, cl_s0], dtype=np.float64), ["walk"], "__vstart__", [None]))
        a_list.append(v_start_node)
        b_list.append(orig_sp_node)
        weight_list.append(max(0.005, float(math.dist(req_s, _node_pos(orig_sp_node)))))
        is_small_sp = rc_arr is not None and orig_sp_real < len(rc_arr) and int(rc_arr[orig_sp_real]) < 96
        sw_q = req_s + mesh.offset
        dx_sq = np.maximum(0.0, np.maximum(b_blk0.rx0 - float(sw_q[0]), float(sw_q[0]) - b_blk0.rx1))
        dz_sq = np.maximum(0.0, np.maximum(b_blk0.rz0 - float(sw_q[2]), float(sw_q[2]) - b_blk0.rz1))
        cand_sp = np.flatnonzero((np.hypot(dx_sq, dz_sq) <= 7.5) & (np.abs(b_blk0.cy - float(sw_q[1])) <= 2.2))
        for pc_raw in cand_sp:
            pc_i = int(pc_raw)
            anch_s = _clamp_in_poly(b_blk0, mesh.offset, pc_i, req_s, inset=0.06)
            ok_sp = _clear_local_floor_ray(req_s, anch_s)
            if not ok_sp and is_small_sp and pc_i != orig_sp_real:
                gx_sp = max(0.0, float(b_blk0.rx0[orig_sp_real] - b_blk0.rx1[pc_i]), float(b_blk0.rx0[pc_i] - b_blk0.rx1[orig_sp_real]))
                gz_sp = max(0.0, float(b_blk0.rz0[orig_sp_real] - b_blk0.rz1[pc_i]), float(b_blk0.rz0[pc_i] - b_blk0.rz1[orig_sp_real]))
                dh_sp = math.hypot(float(req_s[0]) - float(anch_s[0]), float(req_s[2]) - float(anch_s[2]))
                dy_sp = float(req_s[1]) - float(anch_s[1])
                if (
                    math.hypot(gx_sp, gz_sp) <= 0.32
                    and dh_sp <= 1.15
                    and -0.50 <= dy_sp <= 1.35
                    and not _seg_hits_doors(req_s, anch_s)
                    and not _is_static_wall_pt(
                        b_blk0,
                        0.5 * (float(req_s[0]) + float(anch_s[0])) + float(mesh.offset[0]),
                        max(float(req_s[1]), float(anch_s[1])) + float(mesh.offset[1]),
                        0.5 * (float(req_s[2]) + float(anch_s[2])) + float(mesh.offset[2]),
                    )
                ):
                    ok_sp = True
            if not ok_sp:
                continue
            ps_c = _route_split_poly(pc_i, anch_s)
            w_sc = max(0.005, float(math.dist(req_s, anch_s) + math.dist(anch_s, _node_pos(ps_c))))
            extras.append((np.asarray([req_s, anch_s], dtype=np.float64), ["walk"], "__vstart__", [None]))
            a_list.append(v_start_node)
            b_list.append(ps_c)
            weight_list.append(w_sc)
        start_p = v_start_node

    goal_candidates: list[int] = []
    v_end_node = -1
    target_door_blocked = False
    own_dfl_dc = str(request.get("_ownDoorFlag") or "")

    def _seg_hits_vend_doors(pa_v, pb_v) -> bool:
        if not closed_boxes:
            return False
        is_short_own = own_dfl_dc and float(math.dist(pa_v, pb_v)) <= 1.05
        for dr, xl, xh, yl, yh, zl, zh in closed_boxes:
            if is_short_own and str(dr.get("openFlag") or "") == own_dfl_dc:
                continue
            if crosses_door(pa_v, pb_v, dr):
                return True
        return False

    orig_ep_real = int(end_p) if 0 <= end_p < n_poly else virt_poly_parent.get(int(end_p), -1)
    if orig_ep_real >= 0 and hasattr(b_blk0, "floor_at") and hasattr(b_blk0, "rx0"):
        orig_ep_node = int(end_p)
        v_end_node = _alloc_virt(req_t)
        virt_poly_parent[v_end_node] = orig_ep_real
        cl_t0 = _clamp_in_poly(b_blk0, mesh.offset, orig_ep_real, req_t, inset=0.05)
        has_curated_at_target = any(
            float(math.hypot(pts_ct[-1][0] - req_t[0], pts_ct[-1][2] - req_t[2])) <= 0.45
            and float(abs(pts_ct[-1][1] - req_t[1])) <= 0.45
            for pts_ct, _, _, _, _, _, _ in curated_terminal_cands
        )
        any_vend_added = False
        if not _seg_hits_vend_doors(cl_t0, req_t):
            w_t0 = max(0.005, float(math.dist(_node_pos(orig_ep_node), req_t)))
            if has_curated_at_target and abs(float(req_t[1]) - float(cl_t0[1])) > 0.48:
                w_t0 += 35.0
            extras.append((np.asarray([cl_t0, req_t], dtype=np.float64), ["walk"], "__vend__", [None]))
            a_list.append(orig_ep_node)
            b_list.append(v_end_node)
            weight_list.append(w_t0)
            any_vend_added = True
        else:
            target_door_blocked = True
        is_small_ep = rc_arr is not None and orig_ep_real < len(rc_arr) and int(rc_arr[orig_ep_real]) < 96
        is_ent_col = bool(request.get("_snapEntranceCollar"))
        tkind_ep = str(request.get("targetKind") or "")
        max_dy_ep = 1.15 if (tkind_ep in ("item", "interact", "talk") and not has_curated_at_target) else 0.48
        tw_q = req_t + mesh.offset
        dx_tq = np.maximum(0.0, np.maximum(b_blk0.rx0 - float(tw_q[0]), float(tw_q[0]) - b_blk0.rx1))
        dz_tq = np.maximum(0.0, np.maximum(b_blk0.rz0 - float(tw_q[2]), float(tw_q[2]) - b_blk0.rz1))
        cand_ep = np.flatnonzero((np.hypot(dx_tq, dz_tq) <= 7.5) & (np.abs(b_blk0.cy - float(tw_q[1])) <= (3.2 if is_ent_col else 2.2)))
        for pc_raw in cand_ep:
            pc_i = int(pc_raw)
            anch_t = _clamp_in_poly(b_blk0, mesh.offset, pc_i, req_t, inset=0.06)
            ok_ep = _clear_local_floor_ray(anch_t, req_t)
            if not ok_ep and is_ent_col and math.hypot(float(req_t[0]) - float(anch_t[0]), float(req_t[2]) - float(anch_t[2])) <= 5.2 and not _seg_hits_vend_doors(anch_t, req_t):
                ok_ep = True
            if not ok_ep and own_dfl_dc and math.dist(anch_t, req_t) <= 2.45 and not _seg_hits_vend_doors(anch_t, req_t):
                ok_ep = True
            if not ok_ep and is_small_ep and pc_i != orig_ep_real:
                gx_ep = max(0.0, float(b_blk0.rx0[orig_ep_real] - b_blk0.rx1[pc_i]), float(b_blk0.rx0[pc_i] - b_blk0.rx1[orig_ep_real]))
                gz_ep = max(0.0, float(b_blk0.rz0[orig_ep_real] - b_blk0.rz1[pc_i]), float(b_blk0.rz0[pc_i] - b_blk0.rz1[orig_ep_real]))
                dh_ep = math.hypot(float(req_t[0]) - float(anch_t[0]), float(req_t[2]) - float(anch_t[2]))
                dy_ep = float(req_t[1]) - float(anch_t[1])
                if (
                    math.hypot(gx_ep, gz_ep) <= 0.32
                    and dh_ep <= 1.15
                    and -0.50 <= dy_ep <= max_dy_ep
                    and not _seg_hits_vend_doors(anch_t, req_t)
                    and not _is_static_wall_pt(
                        b_blk0,
                        0.5 * (float(req_t[0]) + float(anch_t[0])) + float(mesh.offset[0]),
                        max(float(req_t[1]), float(anch_t[1])) + float(mesh.offset[1]),
                        0.5 * (float(req_t[2]) + float(anch_t[2])) + float(mesh.offset[2]),
                    )
                ):
                    ok_ep = True
            if not ok_ep:
                continue
            pt_c = _route_split_poly(pc_i, anch_t)
            w_tc = max(0.005, float(math.dist(_node_pos(pt_c), anch_t) + math.dist(anch_t, req_t)))
            extras.append((np.asarray([anch_t, req_t], dtype=np.float64), ["walk_gap" if is_ent_col else "walk"], "__vend__", [None]))
            a_list.append(pt_c)
            b_list.append(v_end_node)
            weight_list.append(w_tc)
            any_vend_added = True
        # Direct curated-landing -> v_end_node (and v_start_node -> curated-takeoff) coupling so links on large polygons never pay centroid detours
        for pts_ct, kinds_ct, lid_ct, meta_ct, u_ct, w_core_ct, epids_ct in curated_terminal_cands:
            dh_ct = float(math.hypot(pts_ct[-1][0] - req_t[0], pts_ct[-1][2] - req_t[2]))
            dv_ct = float(abs(pts_ct[-1][1] - req_t[1]))
            if dh_ct <= 2.0 and dv_ct <= 1.2 and not _seg_hits_doors(pts_ct[-1], req_t, epids_ct):
                v_land = _alloc_virt(pts_ct[-1])
                u_pos_ct = _node_pos(u_ct)
                w_app_ct = 0.85 * float(math.dist(u_pos_ct, pts_ct[0]))
                extras.append((pts_ct, kinds_ct, lid_ct, meta_ct))
                a_list.append(u_ct)
                b_list.append(v_land)
                weight_list.append(max(0.01, w_app_ct + w_core_ct))
                if v_start_node >= 0:
                    dh_st_ct = float(math.hypot(pts_ct[0][0] - req_s[0], pts_ct[0][2] - req_s[2]))
                    dv_st_ct = float(abs(pts_ct[0][1] - req_s[1]))
                    if dh_st_ct <= 10.0 and dv_st_ct <= 1.2 and _clear_local_floor_ray(req_s, pts_ct[0]):
                        v_tk = _alloc_virt(pts_ct[0])
                        extras.append((np.asarray([req_s, pts_ct[0]], dtype=np.float64), ["walk"], "__vstart__", [None]))
                        a_list.append(v_start_node)
                        b_list.append(v_tk)
                        weight_list.append(max(0.005, 0.85 * float(math.dist(req_s, pts_ct[0]))))
                        extras.append((pts_ct, kinds_ct, lid_ct, meta_ct))
                        a_list.append(v_tk)
                        b_list.append(v_land)
                        weight_list.append(max(0.01, w_core_ct))
                if b_blk0.floor_at(*(pts_ct[-1] + mesh.offset), up=0.48, down=0.48) is None:
                    goal_candidates.append(v_land)
                    target_door_blocked = False
                else:
                    extras.append((np.asarray([pts_ct[-1], req_t], dtype=np.float64), ["walk"], "__vend__", [None]))
                    a_list.append(v_land)
                    b_list.append(v_end_node)
                    weight_list.append(max(0.005, float(math.dist(pts_ct[-1], req_t))))
                    any_vend_added = True
        if any_vend_added:
            goal_candidates.append(v_end_node)
            target_door_blocked = False
    elif end_p >= 0:
        goal_candidates.append(int(end_p))
    if virt_ends:
        for vn_id, vc in virt_ends:
            dh = float(math.hypot(vc[0] - req_t[0], vc[2] - req_t[2]))
            dv = float(abs(vc[1] - req_t[1]))
            if dh <= 1.9 and dv <= 1.6 and not any(crosses_door(vc, req_t, d) for d in closed):
                goal_candidates.append(vn_id)

    if not goal_candidates and hasattr(b_blk0, "rx0"):
        tw_e = req_t + mesh.offset
        dx_e = np.maximum(0.0, np.maximum(b_blk0.rx0 - tw_e[0], tw_e[0] - b_blk0.rx1))
        dz_e = np.maximum(0.0, np.maximum(b_blk0.rz0 - tw_e[2], tw_e[2] - b_blk0.rz1))
        if not np.any((np.hypot(dx_e, dz_e) <= 2.55) & (np.abs(b_blk0.cy - tw_e[1]) <= 2.35)):
            if target_door_blocked:
                return {"state": "target_across_closed_door", "points": [], "actions": []}
            return {"state": "off_mesh", "points": [], "actions": []}

    total_nodes = n_poly + len(virt_coords)
    if virt_coords:
        all_centres = np.vstack((mesh.centres, np.asarray(virt_coords, dtype=np.float64)))

    if curated_poly_pairs:
        is_cp_u = np.zeros(total_nodes, dtype=bool)
        for u_cp, _ in curated_poly_pairs:
            if 0 <= u_cp < total_nodes:
                is_cp_u[u_cp] = True
        stride_cp = total_nodes + 1
        pair_keys = np.fromiter((int(u) * stride_cp + int(v) for u, v in curated_poly_pairs), dtype=np.int64)
        if len(src_base):
            cand_cp = np.flatnonzero(is_cp_u[src_base])
            if len(cand_cp):
                sub_keys = src_base[cand_cp].astype(np.int64) * stride_cp + dst_base[cand_cp].astype(np.int64)
                hit_cp_idx = cand_cp[np.isin(sub_keys, pair_keys)]
                if len(hit_cp_idx):
                    cost_base[hit_cp_idx] = cost_base[hit_cp_idx] * 3.0 + 12.0
        if len(inc_src):
            for idx_ic in range(len(inc_src)):
                if (int(inc_src[idx_ic]), int(inc_dst[idx_ic])) in curated_poly_pairs:
                    inc_cost[idx_ic] = inc_cost[idx_ic] * 3.0 + 12.0
        for idx_ex, (_, _, en_ex, _) in enumerate(extras):
            if en_ex == "__vstart__" and orig_sp_real >= 0 and b_list[idx_ex] != orig_sp_node:
                if (int(orig_sp_node), int(b_list[idx_ex])) in curated_poly_pairs:
                    weight_list[idx_ex] = weight_list[idx_ex] * 3.0 + 12.0
            elif en_ex == "__vend__" and orig_ep_real >= 0 and a_list[idx_ex] != orig_ep_node:
                if (int(a_list[idx_ex]), int(orig_ep_node)) in curated_poly_pairs:
                    weight_list[idx_ex] = weight_list[idx_ex] * 3.0 + 12.0

    if curated_zones and (len(src_base) or len(inc_src) or a_list):
        orig_to_used = np.full(nbase, -1, dtype=np.int32)
        if len(used):
            orig_to_used[used] = np.arange(len(used), dtype=np.int32)
        cell_order = bcache["cell_order"]
        cell_key_sorted = bcache["cell_key_sorted"]
        has_any_ledge = bool(is_ledge.any())
        inc_mid = 0.5 * (all_centres[inc_src] + all_centres[inc_dst]) if len(inc_src) else None
        inc_dvec = (all_centres[inc_dst] - all_centres[inc_src]) if len(inc_src) else None
        inc_ledge = (inc_used >= nwalk) if len(inc_used) else None
        vs_ve_indices = [
            idx_ex
            for idx_ex, (_, _, en_ex, _) in enumerate(extras)
            if (
                en_ex == "__vstart__"
                and orig_sp_real >= 0
                and b_list[idx_ex] != orig_sp_node
                and (b_list[idx_ex] < n_poly or b_list[idx_ex] in virt_poly_parent)
            )
            or (
                en_ex == "__vend__"
                and orig_ep_real >= 0
                and a_list[idx_ex] != orig_ep_node
                and (a_list[idx_ex] < n_poly or a_list[idx_ex] in virt_poly_parent)
            )
        ]
        b_mid_x = bcache["mid_x"]
        b_mid_y = bcache["mid_y"]
        b_mid_z = bcache["mid_z"]
        vs_ve_data = [
            (
                idx_ex,
                0.5 * (float(extras[idx_ex][0][0][0]) + float(extras[idx_ex][0][-1][0])),
                0.5 * (float(extras[idx_ex][0][0][1]) + float(extras[idx_ex][0][-1][1])),
                0.5 * (float(extras[idx_ex][0][0][2]) + float(extras[idx_ex][0][-1][2])),
                float(extras[idx_ex][0][-1][0]) - float(extras[idx_ex][0][0][0]),
                float(extras[idx_ex][0][-1][1]) - float(extras[idx_ex][0][0][1]),
                float(extras[idx_ex][0][-1][2]) - float(extras[idx_ex][0][0][2]),
            )
            for idx_ex in vs_ve_indices
        ]
        for cz_mid, cz_dir, cz_dpen in curated_zones:
            cx0, cy0, cz0 = float(cz_mid[0]), float(cz_mid[1]), float(cz_mid[2])
            cz_dir_y = float(cz_dir[1])
            len_cz_xz = float(math.hypot(cz_dir[0], cz_dir[2]))
            abs_cz_y = abs(cz_dir_y)
            need_vw_cz = cz_dpen < 20.0 and 0.15 <= len_cz_xz <= 12.5 and 0.35 <= abs_cz_y <= 6.0
            if need_vw_cz:
                ux_cz, uz_cz = float(cz_dir[0]) / len_cz_xz, float(cz_dir[2]) / len_cz_xz
                rad_xz = min(6.5, max(2.2, 0.55 * len_cz_xz + 1.2))
                rad_y = min(3.2, max(1.5, 0.55 * abs_cz_y + 0.8))
                for idx_ex, mx_e, my_e, mz_e, dx_e, dy_ex, dz_e in vs_ve_data:
                    if abs(my_e - cy0) <= rad_y and abs(dy_ex) >= 0.15 and dy_ex * cz_dir_y > 0.0:
                        if math.hypot(mx_e - cx0, mz_e - cz0) <= rad_xz and (dx_e * ux_cz + dz_e * uz_cz) > 0.02:
                            weight_list[idx_ex] += 28.0
            if inc_mid is not None:
                dh_ic = np.hypot(inc_mid[:, 0] - cx0, inc_mid[:, 2] - cz0)
                dv_ic = np.abs(inc_mid[:, 1] - cy0)
                hit_bl_ic = inc_ledge & (dh_ic <= 10.0) & (dv_ic <= 4.0)
                if np.any(hit_bl_ic):
                    inc_cost[hit_bl_ic] += max(45.0, cz_dpen + 20.0)
                if need_vw_cz:
                    fwd_ic = inc_dvec[:, 0] * ux_cz + inc_dvec[:, 2] * uz_cz
                    dy_ic = inc_dvec[:, 1]
                    hit_vw_ic = (~inc_ledge) & (dh_ic <= rad_xz) & (dv_ic <= rad_y) & (fwd_ic > 0.02) & (dy_ic * cz_dir_y > 0.0) & (np.abs(dy_ic) >= 0.15)
                    if np.any(hit_vw_ic):
                        inc_cost[hit_vw_ic] += 28.0
            if not len(src_base):
                continue
            gx0 = int(math.floor((cx0 - 10.5) / 12.0)) + 32768
            gx1 = int(math.floor((cx0 + 10.5) / 12.0)) + 32768
            gz0 = int(math.floor((cz0 - 10.5) / 12.0)) + 32768
            gz1 = int(math.floor((cz0 + 10.5) / 12.0)) + 32768
            slices = []
            for kx in range(gx0, gx1 + 1):
                k_lo = (kx << 20) | gz0
                k_hi = (kx << 20) | gz1
                i0 = int(np.searchsorted(cell_key_sorted, k_lo, side="left"))
                i1 = int(np.searchsorted(cell_key_sorted, k_hi, side="right"))
                if i0 < i1:
                    slices.append(cell_order[i0:i1])
            if not slices:
                continue
            orig_sub = slices[0] if len(slices) == 1 else np.concatenate(slices)
            u_raw = orig_to_used[orig_sub]
            keep_u = u_raw >= 0
            if not np.any(keep_u):
                continue
            orig_u = orig_sub[keep_u]
            u_sub = u_raw[keep_u]
            dx_sub = b_mid_x[orig_u] - cx0
            dz_sub = b_mid_z[orig_u] - cz0
            dv_cz = np.abs(b_mid_y[orig_u] - cy0)
            dh2_cz = dx_sub * dx_sub + dz_sub * dz_sub
            ledge_sub = is_ledge[u_sub]
            if has_any_ledge and ledge_sub.any():
                hit_bl = ledge_sub & (dh2_cz <= 100.0) & (dv_cz <= 4.0)
                if np.any(hit_bl):
                    cost_base[u_sub[hit_bl]] += max(45.0, cz_dpen + 20.0)
            if need_vw_cz:
                vw_cand = (~ledge_sub) & (dh2_cz <= rad_xz * rad_xz) & (dv_cz <= rad_y)
                if np.any(vw_cand):
                    u_vw = u_sub[vw_cand]
                    dvec_sub = all_centres[dst_base[u_vw]] - all_centres[src_base[u_vw]]
                    fwd_b = dvec_sub[:, 0] * ux_cz + dvec_sub[:, 2] * uz_cz
                    dy_b = dvec_sub[:, 1]
                    hit_vw = (fwd_b > 0.02) & (dy_b * cz_dir_y > 0.0) & (np.abs(dy_b) >= 0.15)
                    if np.any(hit_vw):
                        cost_base[u_vw[hit_vw]] += 28.0

    # R237 Layer 1 (zero-diff perf): retry bad_arcs in-place without rebuilding the 1,500-line graph setup or recomputing portals.
    _portal_cache = {}
    _init_start_p = start_p
    while True:
        _planner_checkpoint()
        start_p = _init_start_p
        # Base edges (src_base, dst_base) are ALREADY sorted & deduplicated via bcache["dedup_idx"]!
        b_src, b_dst, b_cost, b_code = src_base, dst_base, np.maximum(cost_base, 0.001), used.astype(np.int64)
        if exclude_codes:
            keep_b = ~np.isin(b_code, list(exclude_codes))
            b_src, b_dst, b_cost, b_code = b_src[keep_b], b_dst[keep_b], b_cost[keep_b], b_code[keep_b]
        has_dyn = bool(a_list) or len(inc_used) > 0
        if has_dyn:
            if a_list and len(inc_used):
                d_src = np.r_[inc_src, np.asarray(a_list, dtype=np.int32)]
                d_dst = np.r_[inc_dst, np.asarray(b_list, dtype=np.int32)]
                d_cost = np.maximum(np.r_[inc_cost, np.asarray(weight_list, dtype=np.float64)], 0.001)
                d_code = np.r_[inc_used, nbase + np.arange(len(extras), dtype=np.int64)]
            elif a_list:
                d_src = np.asarray(a_list, dtype=np.int32)
                d_dst = np.asarray(b_list, dtype=np.int32)
                d_cost = np.maximum(np.asarray(weight_list, dtype=np.float64), 0.001)
                d_code = nbase + np.arange(len(extras), dtype=np.int64)
            else:
                d_src = inc_src
                d_dst = inc_dst
                d_cost = np.maximum(inc_cost, 0.001)
                d_code = inc_used
            if exclude_codes:
                keep_d = ~np.isin(d_code, list(exclude_codes))
                d_src, d_dst, d_cost, d_code = d_src[keep_d], d_dst[keep_d], d_cost[keep_d], d_code[keep_d]
            if len(d_src):
                d_ord = np.lexsort((d_code, d_cost, d_dst, d_src))
                d_src, d_dst, d_cost, d_code = d_src[d_ord], d_dst[d_ord], d_cost[d_ord], d_code[d_ord]
                d_uniq = np.r_[True, (d_src[:-1] != d_src[1:]) | (d_dst[:-1] != d_dst[1:])]
                d_src, d_dst, d_cost, d_code = d_src[d_uniq], d_dst[d_uniq], d_cost[d_uniq], d_code[d_uniq]
                # Resolve any exact (u, v) collisions between base and dynamic edges (keep smaller cost)
                if len(b_src):
                    stride_m = total_nodes + 1
                    b_keys = b_src.astype(np.int64) * stride_m + b_dst.astype(np.int64)
                    d_keys = d_src.astype(np.int64) * stride_m + d_dst.astype(np.int64)
                    pos_in_b = np.searchsorted(b_keys, d_keys)
                    hit_m = (pos_in_b < len(b_keys)) & (b_keys[np.minimum(pos_in_b, len(b_keys) - 1)] == d_keys)
                    if np.any(hit_m):
                        keep_dyn = np.ones(len(d_src), dtype=bool)
                        for di in np.flatnonzero(hit_m):
                            bi = int(pos_in_b[di])
                            if d_cost[di] < b_cost[bi]:
                                b_cost[bi] = d_cost[di]
                                b_code[bi] = d_code[di]
                            keep_dyn[di] = False
                        d_src, d_dst, d_cost, d_code = d_src[keep_dyn], d_dst[keep_dyn], d_cost[keep_dyn], d_code[keep_dyn]
                # Merge two sorted runs via searchsorted in O(|d_src| log |b_src|)
                if len(d_src) and len(b_src):
                    stride_m = total_nodes + 1
                    b_keys = b_src.astype(np.int64) * stride_m + b_dst.astype(np.int64)
                    d_keys = d_src.astype(np.int64) * stride_m + d_dst.astype(np.int64)
                    ins = np.searchsorted(b_keys, d_keys)
                    src = np.insert(b_src, ins, d_src)
                    dst = np.insert(b_dst, ins, d_dst)
                    cost = np.insert(b_cost, ins, d_cost)
                    code = np.insert(b_code, ins, d_code)
                elif len(d_src):
                    src, dst, cost, code = d_src, d_dst, d_cost, d_code
                else:
                    src, dst, cost, code = b_src, b_dst, b_cost, b_code
            else:
                src, dst, cost, code = b_src, b_dst, b_cost, b_code
        else:
            src, dst, cost, code = b_src, b_dst, b_cost, b_code
        if not len(src):
            return {"state": "disconnected", "points": [], "actions": []}

        graph = csr_matrix((cost, (src, dst)), shape=(total_nodes, total_nodes))
        distances, parent = dijkstra(graph, directed=True, indices=int(start_p), return_predecessors=True)
        _planner_checkpoint()

        reachable_goals = [g for g in goal_candidates if np.isfinite(distances[g])]
        # Rescue start_p when snapped onto an isolated multi-polygon brazier/prop/ledge (<64 reachable polys) with nearby main floor
        if not reachable_goals and n_poly > 0 and int(np.isfinite(distances[:n_poly]).sum()) < 64:
            b_blk_rs = mesh.block
            sw_rs = req_s + mesh.offset
            dx_rs = np.maximum(0.0, np.maximum(b_blk_rs.rx0 - float(sw_rs[0]), float(sw_rs[0]) - b_blk_rs.rx1))
            dz_rs = np.maximum(0.0, np.maximum(b_blk_rs.rz0 - float(sw_rs[2]), float(sw_rs[2]) - b_blk_rs.rz1))
            dh_rs = np.hypot(dx_rs, dz_rs)
            dv_rs = np.abs(b_blk_rs.cy - float(sw_rs[1]))
            big_rs = (rc_arr[:n_poly] >= 8) if (rc_arr is not None and len(rc_arr) >= n_poly) else np.ones(n_poly, dtype=bool)
            cand_rs = np.flatnonzero((dh_rs <= 2.95) & (dv_rs <= 2.95) & big_rs & (~np.isfinite(distances[:n_poly])))
            if len(cand_rs):
                fallback_rs = None
                _rs_t0 = time.monotonic()
                for rs_raw in cand_rs[np.argsort(dh_rs[cand_rs] + 2.2 * dv_rs[cand_rs])[:16]]:
                    if time.monotonic() - _rs_t0 > 0.12:
                        break
                    rs_i = int(rs_raw)
                    cl_rs = _clamp_in_poly(b_blk_rs, mesh.offset, rs_i, req_s, inset=0.05)
                    if any(crosses_door(req_s, cl_rs, d) for d in closed):
                        continue
                    d_try, p_try = dijkstra(graph, directed=True, indices=rs_i, return_predecessors=True)
                    rg_try = [g for g in goal_candidates if np.isfinite(d_try[g])]
                    if rg_try:
                        start_p, distances, parent, reachable_goals = rs_i, d_try, p_try, rg_try
                        fallback_rs = None
                        break
                    if fallback_rs is None and int(np.isfinite(d_try[:n_poly]).sum()) >= 64:
                        fallback_rs = (rs_i, d_try, p_try, rg_try)
                if fallback_rs is not None:
                    start_p, distances, parent, reachable_goals = fallback_rs

        if reachable_goals:
            end_p = min(reachable_goals, key=lambda g: float(distances[g]) + 0.5 * float(np.linalg.norm(_node_pos(g) - req_t)))
        else:
            end_p = -1
            b_blk = mesh.block
            tw = req_t + mesh.offset
            reach_mask = np.isfinite(distances[:n_poly])
            if reach_mask.any():
                dx_r = np.maximum(0.0, np.maximum(b_blk.rx0 - tw[0], tw[0] - b_blk.rx1))
                dz_r = np.maximum(0.0, np.maximum(b_blk.rz0 - tw[2], tw[2] - b_blk.rz1))
                cand_p = np.flatnonzero(reach_mask & (np.hypot(dx_r, dz_r) <= 2.55) & (np.abs(b_blk.cy - tw[1]) <= 2.35))
                best_alt, best_err = -1, 999.0
                for cp in cand_p:
                    cp_i = int(cp)
                    cl_p = _clamp_in_poly(b_blk, mesh.offset, cp_i, req_t, inset=0.05)
                    err3 = math.dist(cl_p, req_t)
                    if err3 <= 2.65 and err3 < best_err and not any(crosses_door(cl_p, req_t, d) for d in closed):
                        best_err, best_alt = err3, cp_i
                if best_alt >= 0:
                    end_p = best_alt

        if end_p < 0 or not np.isfinite(distances[end_p]):
            if target_door_blocked and not goal_candidates:
                return {"state": "target_across_closed_door", "points": [], "actions": []}
            if orig_ep_real < 0 and not goal_candidates:
                b_blk_chk = mesh.block
                tw_chk = req_t + mesh.offset
                dx_c = np.maximum(0.0, np.maximum(b_blk_chk.rx0 - tw_chk[0], tw_chk[0] - b_blk_chk.rx1))
                dz_c = np.maximum(0.0, np.maximum(b_blk_chk.rz0 - tw_chk[2], tw_chk[2] - b_blk_chk.rz1))
                if not np.any((np.hypot(dx_c, dz_c) <= 1.95) & (np.abs(b_blk_chk.cy - tw_chk[1]) <= 2.1)):
                    return {"state": "off_mesh", "points": [], "actions": []}
            return {"state": "disconnected", "points": [], "actions": []}

        path = [int(end_p)]
        while path[-1] != start_p:
            path.append(int(parent[path[-1]]))
        path.reverse()

        # R223 (Ticket 53682998): Fast-path graph reachability/distance probe for indoor_transports.py
        # so Dijkstra over multi-chest teleport graphs never wastes seconds on funnel/voxel smoothing for probe legs.
        if request.get("_indoorProbe"):
            for u_pr, v_pr in zip(path, path[1:]):
                b_pr = graph.indptr[u_pr]
                i_pr = b_pr + int(np.searchsorted(graph.indices[b_pr:graph.indptr[u_pr + 1]], v_pr))
                if graph.indices[i_pr] != v_pr:
                    return {"state": "disconnected", "points": [], "actions": []}
                ac_pr = int(code[i_pr])
                if ac_pr >= nbase:
                    segs_pr = extras[ac_pr - nbase][1]
                    if segs_pr and segs_pr[0] in ("waygate", "transport"):
                        return {"state": "disconnected", "points": [], "actions": []}
            return {
                "state": "ready",
                "points": [[float(v) for v in request["start"]], [float(v) for v in req_t]],
                "actions": [],
                "probeDistance": float(distances[end_p]),
            }

        b = mesh.block
        line = [[float(v) for v in request["start"]]]
        kinds: list[str] = []
        action_ids: list[str | None] = []
        action_metas: list[dict | None] = []
        arc_codes: list[int | None] = []
        missing: list[list[float]] = []
        warnings: list[dict] = []
        cur_arc: int | None = None

        def add(point, kind: str, name: str | None = None, meta: dict | None = None):
            pt_f = [float(v) for v in point]
            if math.dist(line[-1], pt_f) < 0.001:
                return
            line.append(pt_f)
            kinds.append(kind)
            action_ids.append(name)
            action_metas.append(meta)
            arc_codes.append(cur_arc)

        import ernav_router as _er_w
        _off_x_w, _off_y_w, _off_z_w = float(mesh.offset[0]), float(mesh.offset[1]), float(mesh.offset[2])
        def walk(point, *, track_stairs: bool = False, allow_end_cliff_push: bool = False):
            a_pt = np.array(line[-1], dtype=np.float64)
            b_pt = np.asarray(point, dtype=np.float64)
            steps = max(1, int(np.ceil(np.linalg.norm((a_pt - b_pt)[[0, 2]]) / 0.5)))
            y_track = float(a_pt[1]) + float(mesh.offset[1])
            if track_stairs:
                f_start = b.floor_at(float(a_pt[0]) + float(mesh.offset[0]), y_track, float(a_pt[2]) + float(mesh.offset[2]), up=0.95, down=0.95)
                if f_start is not None:
                    y_track = float(f_start)
            for i in range(1, steps + 1):
                p = a_pt + (b_pt - a_pt) * i / steps
                w = p + mesh.offset
                if track_stairs:
                    floor, pv_fl = _er_w.voxel_walkable_floor_at(b, float(w[0]), y_track, float(w[2]), up=0.85, down=0.85)
                    if floor is None or abs(float(floor) - y_track) > 0.65:
                        floor, pv_fl = _er_w.voxel_walkable_floor_at(b, float(w[0]), float(w[1]), float(w[2]), up=1.45, down=1.45)
                else:
                    floor, pv_fl = _er_w.voxel_walkable_floor_at(b, float(w[0]), float(w[1]), float(w[2]), up=1.45, down=1.45)
                    if floor is None:
                        floor, pv_fl = _er_w.voxel_walkable_floor_at(b, float(w[0]), y_track, float(w[2]), up=1.55, down=1.55)
                if floor is None:
                    floor_deep, pv_deep = _er_w.voxel_walkable_floor_at(b, float(w[0]), float(w[1]), float(w[2]), up=1.65, down=2.40)
                    if floor_deep is None:
                        floor_deep, pv_deep = _er_w.voxel_walkable_floor_at(b, float(w[0]), y_track, float(w[2]), up=1.65, down=2.40)
                    if floor_deep is not None and not _is_static_wall_pt(b, float(w[0]), float(floor_deep), float(w[2])):
                        p_deep = np.array([float(p[0]), float(floor_deep) - float(mesh.offset[1]), float(p[2])], dtype=np.float64)
                        if not any(crosses_door(line[-1], p_deep, d) for d in closed):
                            floor, pv_fl = floor_deep, pv_deep
                if floor is None:
                    nudged = False
                    best_nudge = None
                    best_nudge_sc = -1e9
                    for ox_n, oz_n in (
                        (0.16, 0.0), (-0.16, 0.0), (0.0, 0.16), (0.0, -0.16),
                        (0.28, 0.0), (-0.28, 0.0), (0.0, 0.28), (0.0, -0.28),
                        (0.22, 0.22), (0.22, -0.22), (-0.22, 0.22), (-0.22, -0.22),
                        (0.44, 0.0), (-0.44, 0.0), (0.0, 0.44), (0.0, -0.44),
                        (0.36, 0.36), (0.36, -0.36), (-0.36, 0.36), (-0.36, -0.36),
                        (0.64, 0.0), (-0.64, 0.0), (0.0, 0.64), (0.0, -0.64),
                        (0.52, 0.52), (0.52, -0.52), (-0.52, 0.52), (-0.52, -0.52),
                        (0.80, 0.0), (-0.80, 0.0), (0.0, 0.80), (0.0, -0.80),
                        (0.68, 0.68), (0.68, -0.68), (-0.68, 0.68), (-0.68, -0.68),
                    ):
                        wx_n, wz_n = float(w[0]) + ox_n, float(w[2]) + oz_n
                        fn, pv_n = _er_w.voxel_walkable_floor_at(b, wx_n, y_track, wz_n, up=1.65, down=1.65)
                        if fn is None and not track_stairs:
                            fn, pv_n = _er_w.voxel_walkable_floor_at(b, wx_n, float(w[1]), wz_n, up=1.65, down=2.40)
                        if fn is None:
                            fn, pv_n = _er_w.voxel_walkable_floor_at(b, wx_n, y_track, wz_n, up=1.65, down=2.40)
                        if fn is not None and pv_n >= 0 and not _is_static_wall_pt(b, wx_n, float(fn), wz_n):
                            p_try = np.array([float(p[0]) + ox_n, fn - mesh.offset[1], float(p[2]) + oz_n], dtype=np.float64)
                            if not any(crosses_door(line[-1], p_try, d) or crosses_door(p_try, b_pt, d) for d in closed):
                                clr_n = _er_w.voxel_clearance_at_world(b, wx_n, float(fn), wz_n, max_rings=2)
                                sc_n = clr_n * 1.80 - 1.10 * math.hypot(ox_n, oz_n)
                                if sc_n > best_nudge_sc:
                                    best_nudge_sc = sc_n
                                    best_nudge = (p_try, float(fn))
                    if best_nudge is not None:
                        p, y_track = best_nudge
                        nudged = True
                    else:
                        # Fallback for eroded doorway thresholds (poly == -1 under baked closed door) when no poly>=0 nudge exists
                        fl_raw = b.floor_at(float(w[0]), y_track, float(w[2]), up=1.65, down=2.40)
                        if fl_raw is not None and not _is_static_wall_pt(b, float(w[0]), float(fl_raw), float(w[2])):
                            p_raw = np.array([float(p[0]), float(fl_raw) - float(mesh.offset[1]), float(p[2])], dtype=np.float64)
                            if not any(crosses_door(line[-1], p_raw, d) or crosses_door(p_raw, b_pt, d) for d in closed):
                                p = p_raw
                                y_track = float(fl_raw)
                                nudged = True
                    if not nudged:
                        # Short bridge between two floor-supported endpoints (e.g. start/end prop rim clamp or narrow cliff-ledge chord)
                        fa_end = b.floor_at(float(a_pt[0]) + float(mesh.offset[0]), float(a_pt[1]) + float(mesh.offset[1]), float(a_pt[2]) + float(mesh.offset[2]), up=1.8, down=1.8)
                        fb_end = b.floor_at(float(b_pt[0]) + float(mesh.offset[0]), float(b_pt[1]) + float(mesh.offset[1]), float(b_pt[2]) + float(mesh.offset[2]), up=1.8, down=1.8)
                        dh_ab = math.hypot(float(b_pt[0] - a_pt[0]), float(b_pt[2] - a_pt[2]))
                        if (
                            ((dh_ab <= 3.2 and (fa_end is not None or fb_end is not None)) or (dh_ab <= 5.5 and fa_end is not None and fb_end is not None))
                            and not _is_static_wall_pt(b, float(w[0]), float(w[1]), float(w[2]))
                        ):
                            nudged = True
                        else:
                            missing.append(p.round(3).tolist())
                else:
                    y_track = float(floor)
                    p[1] = floor - mesh.offset[1]
                    clr_arr_w = getattr(b, "clr", None)
                    if (
                        clr_arr_w is not None and 0 <= pv_fl < len(clr_arr_w) and int(clr_arr_w[pv_fl]) >= 1
                        and (i < steps or math.dist(b_pt, req_t) > 1.8) and np.any(DUNGEON_CLR_COST)
                    ):
                        clr_cur = _er_w.voxel_clearance_at_world(b, float(w[0]), float(floor), float(w[2]), max_rings=2)
                        if clr_cur < 0.45:
                            best_push = None
                            best_push_sc = -1e9
                            for ox_p, oz_p in (
                                (0.32, 0.0), (-0.32, 0.0), (0.0, 0.32), (0.0, -0.32),
                                (0.26, 0.26), (0.26, -0.26), (-0.26, 0.26), (-0.26, -0.26),
                            ):
                                wx_p, wz_p = float(w[0]) + ox_p, float(w[2]) + oz_p
                                fn_p, pv_p = _er_w.voxel_walkable_floor_at(b, wx_p, float(floor), wz_p, up=0.35, down=0.35)
                                if fn_p is not None and pv_p >= 0 and not _is_static_wall_pt(b, wx_p, float(fn_p), wz_p):
                                    clr_p = _er_w.voxel_clearance_at_world(b, wx_p, float(fn_p), wz_p, max_rings=2)
                                    if clr_p > clr_cur + 0.04:
                                        sc_p = (clr_p - clr_cur) * 3.0 - 0.55 * math.hypot(ox_p, oz_p)
                                        if sc_p > best_push_sc:
                                            p_push = np.array([float(p[0]) + ox_p, float(fn_p) - float(mesh.offset[1]), float(p[2]) + oz_p], dtype=np.float64)
                                            if not any(crosses_door(line[-1], p_push, d) or crosses_door(p_push, b_pt, d) for d in closed):
                                                best_push_sc = sc_p
                                                best_push = (p_push, float(fn_p))
                            if best_push is not None:
                                p, y_track = best_push
                    # R223 (QA P0-2): General post-funnel inland push away from >5.0m open cliffs when safe walkway space exists
                    if (
                        np.any(DUNGEON_CLR_COST)
                        and ((i < steps) or (allow_end_cliff_push and math.dist(b_pt, req_t) > 1.8))
                        and math.dist(p, req_s) > 1.2
                        and math.dist(p, req_t) > 1.4
                    ):
                        wx_c = float(p[0]) + _off_x_w
                        wz_c = float(p[2]) + _off_z_w
                        c_cliff = _er_w.voxel_cliff_edge_dist_at_world(b, wx_c, float(y_track), wz_c, max_dist_m=1.15)
                        if c_cliff < 1.05:
                            best_cp = None
                            best_cp_sc = -1e9
                            for rad_c in (0.45, 0.85, 1.25):
                                for ang_ci in range(8):
                                    ang_c = ang_ci * (math.pi / 4.0)
                                    ox_c = rad_c * math.cos(ang_c)
                                    oz_c = rad_c * math.sin(ang_c)
                                    wx_t, wz_t = wx_c + ox_c, wz_c + oz_c
                                    fn_c, pv_c = _er_w.voxel_walkable_floor_at(b, wx_t, float(y_track), wz_t, up=0.45, down=0.45)
                                    if fn_c is None or pv_c < 0 or _is_static_wall_pt(b, wx_t, float(fn_c), wz_t):
                                        continue
                                    wclr_c = _er_w.voxel_clearance_at_world(b, wx_t, float(fn_c), wz_t, max_rings=2)
                                    if wclr_c < 0.35:
                                        continue
                                    k_new = _er_w.voxel_cliff_edge_dist_at_world(b, wx_t, float(fn_c), wz_t, max_dist_m=1.20)
                                    if k_new < c_cliff + 0.15:
                                        continue
                                    p_cp = np.array([float(p[0]) + ox_c, float(fn_c) - _off_y_w, float(p[2]) + oz_c], dtype=np.float64)
                                    if any(crosses_door(line[-1], p_cp, d) or crosses_door(p_cp, b_pt, d) for d in closed):
                                        continue
                                    # Verify midpoint between line[-1] and p_cp doesn't cut across a static wall
                                    mid_cp = 0.5 * (np.asarray(line[-1], dtype=np.float64) + p_cp)
                                    if _is_static_wall_pt(b, float(mid_cp[0]) + _off_x_w, float(mid_cp[1]) + _off_y_w, float(mid_cp[2]) + _off_z_w):
                                        continue
                                    sc_cp = min(k_new, 1.15) * 6.0 + min(wclr_c, 0.75) * 1.5 - 1.10 * rad_c
                                    if sc_cp > best_cp_sc:
                                        best_cp_sc = sc_cp
                                        best_cp = (p_cp, float(fn_c), k_new)
                                if best_cp is not None and best_cp[2] >= 1.10:
                                    break
                            if best_cp is not None:
                                p, y_track = best_cp[0], best_cp[1]
                add(p, "walk")

        def _real_poly(nid: int) -> int:
            return nid if nid < n_poly else virt_poly_parent.get(nid, -1)

        p0_real = _real_poly(path[0])
        if p0_real >= 0:
            _wy_rs = float(req_s[1]) + float(mesh.offset[1])
            _fl_rs, _pv_rs = _er_w.voxel_walkable_floor_at(b, float(req_s[0]) + float(mesh.offset[0]), _wy_rs, float(req_s[2]) + float(mesh.offset[2]), up=0.9, down=0.9)
            _clr_rs = _er_w.voxel_clearance_at_world(b, float(req_s[0]) + float(mesh.offset[0]), float(_fl_rs), float(req_s[2]) + float(mesh.offset[2]), max_rings=2) if (_fl_rs is not None and _pv_rs >= 0) else 0.0
            _start_on_pedestal = (_fl_rs is None)
            if _start_on_pedestal:
                best_s_pt = _clamp_in_poly(b, mesh.offset, p0_real, req_s, inset=0.35)
                best_s_clr = -1.0
                for r_s in (0.60, 1.00, 1.40, 1.80):
                    for ang_i in range(8):
                        ang = ang_i * (math.pi / 4.0)
                        ox_s, oz_s = r_s * math.cos(ang), r_s * math.sin(ang)
                        wx_s = float(req_s[0]) + ox_s + float(mesh.offset[0])
                        wz_s = float(req_s[2]) + oz_s + float(mesh.offset[2])
                        fn_s, pv_s = _er_w.voxel_walkable_floor_at(b, wx_s, _wy_rs, wz_s, up=0.45, down=0.65)
                        if fn_s is not None and pv_s >= 0:
                            c_s = _er_w.voxel_clearance_at_world(b, wx_s, float(fn_s), wz_s, max_rings=3)
                            if c_s > best_s_clr + 0.05:
                                cand_s = np.array([float(req_s[0]) + ox_s, float(fn_s) - float(mesh.offset[1]), float(req_s[2]) + oz_s], dtype=np.float64)
                                if not any(crosses_door(req_s, cand_s, d) for d in closed):
                                    best_s_clr = c_s
                                    best_s_pt = cand_s
                    if best_s_clr >= 0.45:
                        break
                add(best_s_pt, "walk")

        try:
            from ernav.blockroute import funnel as _funnel2d
        except Exception:
            _funnel2d = None

        off_x_m, off_y_m, off_z_m = float(mesh.offset[0]), float(mesh.offset[1]), float(mesh.offset[2])

        def _touching_portal_local(pa_r: int, pb_r: int):
            _pk_c = (pa_r, pb_r)
            if _pk_c in _portal_cache:
                return _portal_cache[_pk_c]
            if pa_r < 0 or pb_r < 0 or pa_r == pb_r:
                _portal_cache[_pk_c] = None; return None
            if abs(float(b.cy[pa_r]) - float(b.cy[pb_r])) > 1.65:
                _portal_cache[_pk_c] = None; return None
            x0_p, x1_p = max(float(b.rx0[pa_r]), float(b.rx0[pb_r])), min(float(b.rx1[pa_r]), float(b.rx1[pb_r]))
            z0_p, z1_p = max(float(b.rz0[pa_r]), float(b.rz0[pb_r])), min(float(b.rz1[pa_r]), float(b.rz1[pb_r]))
            if x0_p > x1_p + 0.01 or z0_p > z1_p + 0.01:
                _portal_cache[_pk_c] = None; return None
            lx0, lx1 = x0_p - off_x_m, x1_p - off_x_m
            lz0, lz1 = z0_p - off_z_m, z1_p - off_z_m
            ym_p = 0.5 * (float(b.cy[pa_r]) + float(b.cy[pb_r])) - off_y_m
            if (lx1 - lx0) >= (lz1 - lz0):
                zm_c = 0.5 * (lz0 + lz1)
                p_a2, p_b2 = np.array([lx0, zm_c], dtype=np.float64), np.array([lx1, zm_c], dtype=np.float64)
            else:
                xm_c = 0.5 * (lx0 + lx1)
                p_a2, p_b2 = np.array([xm_c, lz0], dtype=np.float64), np.array([xm_c, lz1], dtype=np.float64)
            mid_p2 = 0.5 * (p_a2 + p_b2)
            near_closed_door = bool(closed_boxes) and any(
                (xl_cb - 3.0) <= float(mid_p2[0]) <= (xh_cb + 3.0) and (zl_cb - 3.0) <= float(mid_p2[1]) <= (zh_cb + 3.0)
                for _, xl_cb, xh_cb, _, _, zl_cb, zh_cb in closed_boxes
            )
            if near_closed_door:
                plen = float(np.linalg.norm(p_b2 - p_a2))
                if plen > 1e-4:
                    sh_p = min(0.72, 0.42 * plen)
                    uv_p = (p_b2 - p_a2) / plen
                    p_a2 = p_a2 + uv_p * sh_p
                    p_b2 = p_b2 - uv_p * sh_p
            elif np.any(DUNGEON_CLR_COST):
                p_a2, p_b2 = _er_w.trim_portal_by_clearance(b, mesh.offset, p_a2, p_b2, ym_p, min_clearance_m=0.50, min_cliff_m=1.12)
            dv_c = np.array([float(b.cx[pb_r] - b.cx[pa_r]), float(b.cz[pb_r] - b.cz[pa_r])], dtype=np.float64)
            cross_v = dv_c[0] * (p_a2[1] - p_b2[1]) - dv_c[1] * (p_a2[0] - p_b2[0])
            left2, right2 = (p_a2, p_b2) if cross_v > 0.0 else (p_b2, p_a2)
            _res_pl = (left2, right2, ym_p)
            _portal_cache[_pk_c] = _res_pl
            return _res_pl

        def _door_guard(p_a3: np.ndarray, p_b3: np.ndarray) -> bool:
            return not _seg_hits_doors(p_a3, p_b3)

        def _chord_walkable(pa2: np.ndarray, ya: float, pb2: np.ndarray, yb: float) -> bool:
            _clr_on = bool(np.any(DUNGEON_CLR_COST))
            return _er_w.chord_has_wall_clearance(
                b, mesh.offset, pa2, ya, pb2, yb,
                min_clearance_m=(0.48 if _clr_on else 0.0),
                min_cliff_m=(1.15 if _clr_on else 0.0),
                extra_guard=_door_guard,
            )

        def _pick_portal_split(lp_m: np.ndarray, rp_m: np.ndarray, ym_m: float, ref_m: np.ndarray) -> np.ndarray:
            if not np.any(DUNGEON_CLR_COST):
                return 0.5 * (lp_m + rp_m)
            return _er_w.pick_max_clearance_portal_point(
                b, mesh.offset, lp_m, rp_m, ym_m, ref_m, min_cliff_m=1.20, extra_guard=(_door_guard if closed_boxes else None)
            )

        def _emit_funnel_subrun(portals_sub, p_s2: np.ndarray, y_s: float, p_e2: np.ndarray, y_e: float, arcs_sub):
            nonlocal cur_arc
            cur_arc = arcs_sub[0] if arcs_sub else None
            if not portals_sub or _funnel2d is None:
                walk([float(p_e2[0]), float(y_e), float(p_e2[1])])
                return
            def _emit_pt(pt2: np.ndarray, yv: float, arc_c, ts_flag: bool):
                nonlocal cur_arc
                cur_arc = arc_c
                walk([float(pt2[0]), float(yv), float(pt2[1])], track_stairs=ts_flag, allow_end_cliff_push=True)
            _er_w.funnel_string_pull_safe(
                portals_sub, p_s2, y_s, p_e2, y_e,
                is_chord_safe=_chord_walkable,
                pick_split_pt=_pick_portal_split,
                funnel_fn=_funnel2d,
                arcs=arcs_sub,
                emit_point=_emit_pt,
            )

        edge_steps = []
        for u_st, v_st in zip(path, path[1:]):
            begin_st = graph.indptr[u_st]
            idx_st = begin_st + int(np.searchsorted(graph.indices[begin_st:graph.indptr[u_st + 1]], v_st))
            if graph.indices[idx_st] != v_st:
                return {"state": "disconnected", "points": [], "actions": []}
            ac_st = int(code[idx_st])
            ename_st = extras[ac_st - nbase][2] if ac_st >= nbase else None
            edge_steps.append((u_st, v_st, ac_st, _real_poly(u_st), _real_poly(v_st), ename_st))

        ei_pos = 0
        n_edges = len(edge_steps)
        teleport_stop: dict | None = None
        while ei_pos < n_edges:
            u, v, cur_arc, ru, rv, ename = edge_steps[ei_pos]
            # Absorb virtual __vstart__ / __vend__ seamlessly into touching walk runs!
            is_vstart = ename == "__vstart__"
            is_vend = ename == "__vend__"
            pr_uv = None
            if is_vstart:
                if ru == rv:
                    pr_uv = "same"
                else:
                    pr_uv = _touching_portal_local(ru, rv)
                    if pr_uv is None:
                        anch_vs = extras[cur_arc - nbase][0][-1]
                        pr_uv = (np.array([anch_vs[0], anch_vs[2]]), np.array([anch_vs[0], anch_vs[2]]), float(anch_vs[1]))
            elif is_vend:
                if ru == rv:
                    pr_uv = "same"
                else:
                    pr_uv = _touching_portal_local(ru, rv)
                    if pr_uv is None:
                        anch_ve = extras[cur_arc - nbase][0][0]
                        pr_uv = (np.array([anch_ve[0], anch_ve[2]]), np.array([anch_ve[0], anch_ve[2]]), float(anch_ve[1]))
            elif cur_arc < nwalk and ru >= 0 and rv >= 0:
                pr_uv = _touching_portal_local(ru, rv)

            if pr_uv is not None:
                portals_run = []
                arcs_run = []
                if pr_uv != "same":
                    portals_run.append(pr_uv)
                arcs_run.append(cur_arc)
                last_rv = rv
                ej = ei_pos + 1
                while ej < n_edges:
                    u2, v2, ac2, ru2, rv2, en2 = edge_steps[ej]
                    if en2 == "__vend__":
                        if ru2 != rv2:
                            pr2 = _touching_portal_local(ru2, rv2)
                            if pr2 is None:
                                anch_ve2 = extras[ac2 - nbase][0][0]
                                pr2 = (np.array([anch_ve2[0], anch_ve2[2]]), np.array([anch_ve2[0], anch_ve2[2]]), float(anch_ve2[1]))
                            portals_run.append(pr2)
                        arcs_run.append(ac2)
                        last_rv = rv2
                        ej += 1
                        break
                    if ac2 < nwalk and ru2 >= 0 and rv2 >= 0:
                        pr2 = _touching_portal_local(ru2, rv2)
                        if pr2 is not None:
                            portals_run.append(pr2)
                            arcs_run.append(ac2)
                            last_rv = rv2
                            ej += 1
                            continue
                    break

                # Determine terminal goal of this continuous touching walk run
                if ej >= n_edges:
                    if mesh.mid == "m34_12_00_00":
                        stand_34_f = _m34_12_standing_endpoint(req_t)
                        goal_ref = stand_34_f if (stand_34_f is not None and math.dist(stand_34_f, req_t) <= 0.40) else req_t
                        end_pt3 = _clamp_in_poly(b, mesh.offset, last_rv, goal_ref, inset=0.04) if last_rv >= 0 else goal_ref
                    else:
                        end_pt3 = _clamp_in_poly(b, mesh.offset, last_rv, req_t, inset=0.05) if last_rv >= 0 else req_t
                else:
                    _, _, ac_nxt, ru_nxt, rv_nxt, _ = edge_steps[ej]
                    if ac_nxt < nwalk and ru_nxt >= 0 and rv_nxt >= 0:
                        x0_n, x1_n = max(b.rx0[ru_nxt], b.rx0[rv_nxt]), min(b.rx1[ru_nxt], b.rx1[rv_nxt])
                        z0_n, z1_n = max(b.rz0[ru_nxt], b.rz0[rv_nxt]), min(b.rz1[ru_nxt], b.rz1[rv_nxt])
                        port_n = np.array([(x0_n + x1_n) / 2.0, (b.cy[ru_nxt] + b.cy[rv_nxt]) / 2.0, (z0_n + z1_n) / 2.0]) - mesh.offset
                        end_pt3 = _clamp_in_poly(b, mesh.offset, ru_nxt, port_n, inset=0.02)
                    elif ac_nxt < nbase:
                        pa_n = mesh.ledge_anchors[ac_nxt - nwalk][0]
                        end_pt3 = _clamp_in_poly(b, mesh.offset, last_rv, pa_n, inset=0.05) if last_rv >= 0 else pa_n
                    else:
                        pa_n = extras[ac_nxt - nbase][0][0]
                        if last_rv >= 0:
                            sw_n = np.asarray(pa_n, dtype=np.float64) + mesh.offset
                            in_lr = (b.rx0[last_rv] + 0.01 <= float(sw_n[0]) <= b.rx1[last_rv] - 0.01) and (b.rz0[last_rv] + 0.01 <= float(sw_n[2]) <= b.rz1[last_rv] - 0.01)
                            end_pt3 = pa_n if (in_lr and b.floor_at(*sw_n, up=0.9, down=0.9) is not None) else _clamp_in_poly(b, mesh.offset, last_rv, pa_n, inset=0.05)
                        else:
                            end_pt3 = pa_n

                s_cur3 = line[-1]
                _emit_funnel_subrun(
                    portals_run,
                    np.array([float(s_cur3[0]), float(s_cur3[2])], dtype=np.float64),
                    float(s_cur3[1]),
                    np.array([float(end_pt3[0]), float(end_pt3[2])], dtype=np.float64),
                    float(end_pt3[1]),
                    arcs_run,
                )
                ei_pos = ej
                continue

            if cur_arc < nwalk and ru >= 0 and rv >= 0:
                x0, x1 = max(b.rx0[ru], b.rx0[rv]), min(b.rx1[ru], b.rx1[rv])
                z0, z1 = max(b.rz0[ru], b.rz0[rv]), min(b.rz1[ru], b.rz1[rv])
                if x0 > x1 + 0.01 or z0 > z1 + 0.01:
                    warnings.append({"reason": "non_touching_base_adjacency", "polygons": [ru, rv]})
                portal = np.array([(x0 + x1) / 2.0, (b.cy[ru] + b.cy[rv]) / 2.0, (z0 + z1) / 2.0]) - mesh.offset
                walk(_clamp_in_poly(b, mesh.offset, ru, portal, inset=0.02))
                add(_clamp_in_poly(b, mesh.offset, rv, portal, inset=0.02), "walk")
            else:
                if cur_arc < nbase:
                    j = cur_arc - nwalk
                    pts_arc = mesh.ledge_anchors[j]
                    kind_b = {"drop": "drop", "jump_up": "step_jump", "jump_gap": "jump", "spring": "spring", "spring_drop": "spring"}.get(mesh.ledge_kind[j], str(mesh.ledge_kind[j]))
                    segments = [kind_b]
                    name = f"baked:{j}"
                    metas = [None if kind_b == "walk" else {"id": f"ernav.{mesh.mid}.baked.{j}", "kind": kind_b, "source": name, "ruleId": "ernav.format2.corridor", "nonRule": False}]
                else:
                    pts_arc, segments, name, metas = extras[cur_arc - nbase]
                if name in ("__vstart__", "__vend__"):
                    walk(pts_arc[-1])
                    ei_pos += 1
                    continue
                if ru >= 0:
                    start_w = np.asarray(pts_arc[0], dtype=np.float64) + mesh.offset
                    in_u = (b.rx0[ru] + 0.01 <= float(start_w[0]) <= b.rx1[ru] - 0.01) and (b.rz0[ru] + 0.01 <= float(start_w[2]) <= b.rz1[ru] - 0.01)
                    if not in_u or b.floor_at(*start_w, up=0.9, down=0.9) is None:
                        walk(_clamp_in_poly(b, mesh.offset, ru, pts_arc[0], inset=0.05))
                        add(pts_arc[0], "walk", name)
                    else:
                        walk(pts_arc[0])
                        add(pts_arc[0], "walk", name)
                else:
                    add(pts_arc[0], "walk", name)
                if segments and segments[0] in ("waygate", "transport"):
                    m0 = metas[0] if metas and metas[0] is not None else {}
                    if len(line) < 2:
                        add([float(pts_arc[0][0]) + 0.04, float(pts_arc[0][1]), float(pts_arc[0][2])], "walk")
                    teleport_stop = {
                        "kind": segments[0],
                        "id": str(name or m0.get("source") or ""),
                        "entry": [float(v) for v in pts_arc[0]],
                        "arrival": [float(v) for v in pts_arc[-1]],
                        "operation": m0.get("operation") or ("调查前方传送门前往目标区域。" if segments[0] == "waygate" else "调查前方传送装置前往目标区域。"),
                    }
                    break
                for p_seg, k_seg, m_seg in zip(pts_arc[1:], segments, metas):
                    add(p_seg, k_seg, name, m_seg)
                if rv >= 0:
                    end_w = np.asarray(pts_arc[-1], dtype=np.float64) + mesh.offset
                    in_v = (b.rx0[rv] + 0.01 <= float(end_w[0]) <= b.rx1[rv] - 0.01) and (b.rz0[rv] + 0.01 <= float(end_w[2]) <= b.rz1[rv] - 0.01)
                    if not in_v or b.floor_at(*end_w, up=0.9, down=0.9) is None:
                        add(_clamp_in_poly(b, mesh.offset, rv, pts_arc[-1], inset=0.05), "walk")
            ei_pos += 1

        cur_arc = None
        plast_real = _real_poly(path[-1])
        if teleport_stop is not None:
            pass
        elif mesh.mid == "m34_12_00_00":
            stand_34 = _m34_12_standing_endpoint(req_t)
            if stand_34 is not None and math.dist(stand_34, req_t) <= 0.40:
                if plast_real >= 0:
                    clamped_34 = _clamp_in_poly(b, mesh.offset, plast_real, stand_34, inset=0.04)
                    walk(clamped_34)
                if not any(crosses_door(line[-1], stand_34, d) for d in closed):
                    add(stand_34, "walk")
            else:
                if plast_real >= 0:
                    walk(_clamp_in_poly(b, mesh.offset, plast_real, req_t, inset=0.05))
        else:
            if plast_real >= 0:
                clamped_tgt = _clamp_in_poly(b, mesh.offset, plast_real, req_t, inset=0.05)
                walk(clamped_tgt)
            # Exact standing endpoint step when within safe capsule margin and door-clear
            last_pt = np.asarray(line[-1], dtype=np.float64)
            if math.dist(last_pt, req_t) > 0.01:
                dh_t = float(math.hypot(last_pt[0] - req_t[0], last_pt[2] - req_t[2]))
                dv_t = float(abs(last_pt[1] - req_t[1]))
                max_dh_t, max_dv_t = (2.0, 1.2) if plast_real < 0 else (0.90, 0.65)
                if dh_t <= max_dh_t and dv_t <= max_dv_t and not any(crosses_door(last_pt, req_t, d) for d in closed):
                    add(req_t, "walk")

        # Thread un-emitted curated micro-walk_gap seams when the walked polyline passes right over them in the forward direction
        if same_poly_curated and len(line) >= 2:
            emitted_lids = {m["source"] for m in action_metas if m is not None and m.get("source")}
            for _sp_u, sp_pts, sp_kinds, sp_lid, sp_metas in same_poly_curated:
                if sp_lid in emitted_lids:
                    continue
                p_start_sp = sp_pts[0]
                p_end_sp = sp_pts[-1]
                dir_sp = p_end_sp - p_start_sp
                if float((np.asarray(line[-1], dtype=np.float64) - p_end_sp) @ dir_sp) < -0.25:
                    continue
                best_seg, best_d = -1, 999.0
                for idx_l in range(len(line) - 1):
                    if action_metas[idx_l] is not None or action_ids[idx_l] is not None:
                        continue
                    la = np.asarray(line[idx_l], dtype=np.float64)
                    lb = np.asarray(line[idx_l + 1], dtype=np.float64)
                    # Use wider multi-point window for direction when micro-steps are 0.5m
                    la_dir = np.asarray(line[max(0, idx_l - 2)], dtype=np.float64)
                    lb_dir = np.asarray(line[min(len(line) - 1, idx_l + 3)], dtype=np.float64)
                    d_la = float(math.hypot(la[0] - p_start_sp[0], la[2] - p_start_sp[2]))
                    dv_la = float(abs(la[1] - p_start_sp[1]))
                    d_end_lb = float(math.hypot(p_end_sp[0] - lb[0], p_end_sp[2] - lb[2]))
                    dv_end_lb = float(abs(p_end_sp[1] - lb[1]))
                    # R197: prevent cascading splices from creating backwards wall-clipping teleports
                    # (e.g. m12_07 nokron.pickup.12077360 seg 97 5.655m chord through h001800 and AEG232_438 grazes).
                    if (
                        d_la <= 2.65
                        and dv_la <= 0.95
                        and d_end_lb <= 2.65
                        and dv_end_lb <= 0.95
                        and float((lb_dir - la_dir) @ dir_sp) >= 0.0
                        and float((lb - la) @ dir_sp) >= -0.15
                        and d_la < best_d
                    ):
                        mid_sp_chk = 0.5 * (la + p_start_sp) + mesh.offset
                        mid_end_chk = 0.5 * (p_end_sp + lb) + mesh.offset
                        if (
                            b.floor_at(*mid_sp_chk, up=1.1, down=1.1) is not None
                            and b.floor_at(*mid_end_chk, up=1.1, down=1.1) is not None
                            and not _is_static_wall_pt(b, float(mid_sp_chk[0]), float(mid_sp_chk[1]), float(mid_sp_chk[2]))
                            and not _is_static_wall_pt(b, float(mid_end_chk[0]), float(mid_end_chk[1]), float(mid_end_chk[2]))
                            and not any(crosses_door(la, p_start_sp, d) or crosses_door(p_end_sp, lb, d) for d in closed)
                        ):
                            best_d, best_seg = d_la, idx_l
                if best_seg >= 0:
                    tail_pts = line[best_seg + 1:]
                    tail_kinds = kinds[best_seg + 1:]
                    tail_ids = action_ids[best_seg + 1:]
                    tail_metas = action_metas[best_seg + 1:]
                    tail_arcs = arc_codes[best_seg + 1:]
                    del line[best_seg + 1:], kinds[best_seg:], action_ids[best_seg:], action_metas[best_seg:], arc_codes[best_seg:]
                    cur_arc = None
                    add(p_start_sp, "walk", sp_lid)
                    for p_s, k_s, m_s in zip(sp_pts[1:], sp_kinds, sp_metas):
                        add(p_s, k_s, sp_lid, m_s)
                    for tp, tk, ti, tm, ta in zip(tail_pts, ["walk", *tail_kinds], [sp_lid, *tail_ids], [None, *tail_metas], [None, *tail_arcs]):
                        cur_arc = ta
                        add(tp, tk, ti, tm)
                    emitted_lids.add(sp_lid)

        pts_arr = np.asarray(line, dtype=np.float64)
        built_actions = []
        for idx_s, m_s in enumerate(action_metas):
            if m_s is not None and idx_s + 1 < len(line):
                act_d = dict(m_s)
                act_d["from"] = [round(float(v), 4) for v in line[idx_s]]
                act_d["to"] = [round(float(v), 4) for v in line[idx_s + 1]]
                built_actions.append(act_d)

        eff_closed_final = filter_doors_for_ridden_lifts(closed, _ridden_lift_pids(built_actions))
        n_final_segs = max(0, len(pts_arr) - 1)
        crossed = [
            {"door": d["id"], "segment": i}
            for d in eff_closed_final
            for i, (p, q) in enumerate(zip(pts_arr, pts_arr[1:]))
            if not (own_dfl_dc and i == n_final_segs - 1 and float(math.dist(p, q)) <= 1.05 and str(d.get("openFlag") or "") == own_dfl_dc)
            and crosses_door(p, q, d)
        ]
        if crossed or violates_arena_entry_seal(pts_arr.tolist(), arenas, crosses_door):
            if len(exclude_codes) < 10:
                bad_arcs = []
                for item in crossed:
                    seg_i = item["segment"]
                    if 0 <= seg_i < len(arc_codes):
                        ac = arc_codes[seg_i]
                        if ac is not None and ac not in exclude_codes and ac not in bad_arcs:
                            bad_arcs.append(ac)
                if not bad_arcs and arenas:
                    for ac in reversed(arc_codes):
                        if ac is not None and ac not in exclude_codes:
                            bad_arcs.append(ac)
                            break
                if bad_arcs:
                    next_exclude = (*exclude_codes, *bad_arcs)
                    if live_snapped is not None:
                        return ernav_dungeon_corridor(
                            mesh,
                            request,
                            exclude_codes=next_exclude,
                            preview_open_door_ids=preview_open_door_ids,
                            preview_moving_link_ids=preview_moving_link_ids,
                        )
                    exclude_codes = next_exclude
                    continue
            return {
                "state": "closed_door_conflict",
                "points": [],
                "actions": [],
                "closedDoorCrossings": crossed,
                "readyForDrawing": False,
            }
        break

    pts_list = pts_arr.round(4).tolist()
    # Align built_actions from/to to rounded points
    for idx_s, m_s in enumerate(action_metas):
        if m_s is not None and idx_s + 1 < len(pts_list):
            pass
    final_actions = []
    for idx_s, m_s in enumerate(action_metas):
        if m_s is not None and idx_s + 1 < len(pts_list):
            act_d = dict(m_s)
            act_d["from"] = pts_list[idx_s]
            act_d["to"] = pts_list[idx_s + 1]
            final_actions.append(act_d)

    crossed_entry_fog = crosses_any_active_entry_fog(pts_list, raw_doors, crosses_door)
    eff_end_target = teleport_stop["entry"] if teleport_stop is not None else request["target"]
    # Check executed graph edges and polygons, including walk-only supplemental surfaces.
    supplemental = any(ac >= nbase and name not in ("__vstart__", "__vend__")
                       for _, _, ac, _, _, name in edge_steps)
    if not supplemental:
        ranges = [(off + getattr(block, "_rev_n0", block.n), off + block.n)
                  for block, _, off in getattr(b, "sub_entries", [(b, None, 0)])]
        supplemental = any(low <= poly < high for low, high in ranges if low < high
                           for _, _, _, ru, rv, _ in edge_steps for poly in (ru, rv))
    return {
        "state": "offline_corridor_candidate",
        "points": pts_list,
        "segmentKinds": kinds,
        "segmentSource": action_ids,
        "segmentArc": arc_codes,
        "builtActions": final_actions,
        "geometrySource": None if teleport_stop else ("supplemented" if supplemental else "baked"),
        "crossedEntryFog": crossed_entry_fog,
        "liveSnapped": live_snapped,
        "teleportStop": teleport_stop,
        "graphCostMeters": round(float(distances[end_p]), 3),
        "polylineMeters": round(float(np.linalg.norm(np.diff(pts_arr, axis=0), axis=1).sum()), 3),
        "endError": round(math.dist(pts_list[-1], eff_end_target), 4),
        "missingFloorSamples": missing,
        "geometryWarnings": warnings,
        "closedDoors": [r["id"] for r in eff_closed_final],
    }


_OW_REV_TILE_COVERAGE: dict[tuple[str, tuple[int, int]], set[tuple[int, int]]] = {}


def overworld_reviewed_patch_tiles(tile_world: str) -> set[tuple[int, int]]:
    """Pure player-navmesh mode uses zero manual reviewed surface patches."""
    return set()


def load_overworld_reviewed_patches(
    tile_world: str,
    lo_x: int,
    hi_x: int,
    lo_z: int,
    hi_z: int,
    *,
    open_flags: set | None = None,
    missing_tiles: set[str] | None = None,
) -> list[dict]:
    """Load source-reviewed Overworld floor patches (when not ERNAV_DEV_STRICT=1) plus active native EMEVD map-phase variants."""
    global _OW_REV_PATCH_SIG
    import route_server as rs
    prefix = f"{tile_world}_"
    xmin_er, xmax_er = lo_x * 256.0 - 16.0, (hi_x + 1) * 256.0 + 16.0
    zmin_er, zmax_er = lo_z * 256.0 - 16.0, (hi_z + 1) * 256.0 + 16.0
    out = []

    if not _is_dev_strict():
        srs_p = _GUIDES_DIR / "source-reviewed-surfaces.json"
        if srs_p.is_file():
            st_p = srs_p.stat()
            sig_p = (st_p.st_mtime_ns, st_p.st_size)
            if _OW_REV_PATCH_SIG != sig_p:
                _OW_REV_PATCH_CACHE.clear()
                _OW_REV_PATCH_SIG = sig_p
            srs = _jcached(srs_p)
            for row in (srs.get("surfaces") or ()):
                rmp = str(row.get("map") or "")
                if row.get("status") != "source_reviewed" or not rmp.startswith(prefix) or not row.get("file"):
                    continue
                if rmp in ("m60_43_34_00", "m60_44_33_00", "m60_44_34_00"):
                    continue
                sid = str(row.get("id") or row["file"])
                if sid == "claude.mt-castle-sol-m60_51_57":
                    continue
                # Fast tile-bbox pre-filter before decompressing/subdividing distant patches
                # (182/182 m60/m61 patches verified 0 outliers outside +-2 tiles of row["map"]).
                try:
                    _mp = [int(v) for v in rmp[1:].split("_")]
                    if len(_mp) == 4:
                        _lv = (_mp[3] & 15) if _mp[3] >= 16 else _mp[3]
                        if _lv in (0, 1, 2):
                            _sc = 1 << _lv
                            _rtx0 = _mp[1] * _sc
                            _rtx1 = (_mp[1] + 1) * _sc - 1
                            _rtz0 = _mp[2] * _sc
                            _rtz1 = (_mp[2] + 1) * _sc - 1
                            if _rtx1 < lo_x - 2 or _rtx0 > hi_x + 2 or _rtz1 < lo_z - 2 or _rtz0 > hi_z + 2:
                                continue
                except Exception:
                    pass
                ck = (tile_world, sid)
                cached = _OW_REV_PATCH_CACHE.get(ck)
                if cached is None:
                    try:
                        import planner_jobs as _pj
                        _pj.checkpoint()
                    except ImportError:
                        pass
                    fp = _sf.resolve_navmesh_file((_GUIDES_DIR / row["file"]).resolve())
                    if fp is None:
                        continue
                    try:
                        doc = _sf.load_navmesh_doc(fp)
                        pmap = str(doc.get("map") or rmp)
                        _, off_w = rs.normalize(pmap, [0.0, 0.0, 0.0])
                        ox = float(off_w[0]) + 128.0
                        oy = float(off_w[1])
                        oz = float(off_w[2]) + 128.0
                        raw_verts = doc.get("vertices") or ()
                        polys = doc.get("polygons") or ()
                        raw_adj = doc.get("adjacency") or ()
                        if not len(raw_verts) or not len(polys):
                            continue
                        verts_t = [(float(v[0]) + ox, float(v[1]) + oy, float(v[2]) + oz) for v in raw_verts]
                        cx_l, cy_l, cz_l, rect_l = [], [], [], []
                        orig_to_nodes: list[list[int]] = [[] for _ in range(len(polys))]
                        qxz_to_nodes: dict[tuple[int, int], list[int]] = {}
                        node_orig_poly: list[int] = []
                        _sqrt = math.sqrt
                        _ceil = math.ceil
                        for pi, poly in enumerate(polys):
                            plen = len(poly)
                            if plen < 3:
                                continue
                            pv = [verts_t[vi] for vi in poly]
                            max_e2 = 0.0
                            p_prev = pv[-1]
                            for p_cur in pv:
                                dx = p_cur[0] - p_prev[0]
                                dy = p_cur[1] - p_prev[1]
                                dz = p_cur[2] - p_prev[2]
                                e2 = dx * dx + dy * dy + dz * dz
                                if e2 > max_e2:
                                    max_e2 = e2
                                p_prev = p_cur
                            if max_e2 <= 17.64:  # 4.2 * 4.2
                                nid = len(cx_l)
                                sx = sy = sz = 0.0
                                min_x = max_x = pv[0][0]
                                min_z = max_z = pv[0][2]
                                for qx, qy, qz in pv:
                                    sx += qx; sy += qy; sz += qz
                                    if qx < min_x: min_x = qx
                                    elif qx > max_x: max_x = qx
                                    if qz < min_z: min_z = qz
                                    elif qz > max_z: max_z = qz
                                    qk = (int(round(qx * 20.0)), int(round(qz * 20.0)))
                                    lst = qxz_to_nodes.get(qk)
                                    if lst is None:
                                        qxz_to_nodes[qk] = [nid]
                                    else:
                                        lst.append(nid)
                                inv_n = 1.0 / plen
                                cx_l.append(sx * inv_n); cy_l.append(sy * inv_n); cz_l.append(sz * inv_n)
                                rect_l.append([min_x, min_z, max_x, max_z])
                                orig_to_nodes[pi].append(nid)
                                node_orig_poly.append(pi)
                            else:
                                v0x, v0y, v0z = pv[0]
                                for ti in range(1, plen - 1):
                                    v1x, v1y, v1z = pv[ti]
                                    v2x, v2y, v2z = pv[ti + 1]
                                    d01 = (v1x - v0x) ** 2 + (v1y - v0y) ** 2 + (v1z - v0z) ** 2
                                    d12 = (v2x - v1x) ** 2 + (v2y - v1y) ** 2 + (v2z - v1z) ** 2
                                    d20 = (v0x - v2x) ** 2 + (v0y - v2y) ** 2 + (v0z - v2z) ** 2
                                    me_t = _sqrt(d01 if d01 >= d12 and d01 >= d20 else (d12 if d12 >= d20 else d20))
                                    k_div = int(_ceil(me_t / 3.8))
                                    if k_div < 1: k_div = 1
                                    elif k_div > 10: k_div = 10
                                    inv_k = 1.0 / k_div
                                    eab_x, eab_y, eab_z = (v1x - v0x) * inv_k, (v1y - v0y) * inv_k, (v1z - v0z) * inv_k
                                    eac_x, eac_y, eac_z = (v2x - v0x) * inv_k, (v2y - v0y) * inv_k, (v2z - v0z) * inv_k
                                    for iu in range(k_div):
                                        for jv in range(k_div - iu):
                                            p00x = v0x + iu * eab_x + jv * eac_x
                                            p00y = v0y + iu * eab_y + jv * eac_y
                                            p00z = v0z + iu * eab_z + jv * eac_z
                                            p10x, p10y, p10z = p00x + eab_x, p00y + eab_y, p00z + eab_z
                                            p01x, p01y, p01z = p00x + eac_x, p00y + eac_y, p00z + eac_z
                                            tris_sub = [((p00x, p00y, p00z), (p10x, p10y, p10z), (p01x, p01y, p01z))]
                                            if iu + jv + 1 < k_div:
                                                tris_sub.append(((p10x, p10y, p10z), (p10x + eac_x, p10y + eac_y, p10z + eac_z), (p01x, p01y, p01z)))
                                            for ta, tb, tc in tris_sub:
                                                nid = len(cx_l)
                                                cx_l.append((ta[0] + tb[0] + tc[0]) / 3.0)
                                                cy_l.append((ta[1] + tb[1] + tc[1]) / 3.0)
                                                cz_l.append((ta[2] + tb[2] + tc[2]) / 3.0)
                                                rect_l.append([min(ta[0], tb[0], tc[0]), min(ta[2], tb[2], tc[2]), max(ta[0], tb[0], tc[0]), max(ta[2], tb[2], tc[2])])
                                                orig_to_nodes[pi].append(nid)
                                                node_orig_poly.append(pi)
                                                for qx, _, qz in (ta, tb, tc):
                                                    qk = (int(round(qx * 20.0)), int(round(qz * 20.0)))
                                                    lst = qxz_to_nodes.get(qk)
                                                    if lst is None:
                                                        qxz_to_nodes[qk] = [nid]
                                                    else:
                                                        lst.append(nid)
                        if not cx_l:
                            continue
                        edge_set: set[tuple[int, int]] = set()
                        has_explicit_adj = len(raw_adj) == len(polys)
                        adj_poly_pairs: set[tuple[int, int]] = set()
                        if has_explicit_adj:
                            for pi, nbrs in enumerate(raw_adj):
                                for pj in (nbrs or ()):
                                    if 0 <= pj < len(polys) and pi != pj:
                                        adj_poly_pairs.add((pi, pj)); adj_poly_pairs.add((pj, pi))
                                        if len(orig_to_nodes[pi]) == 1 and len(orig_to_nodes[pj]) == 1:
                                            nu, nv = orig_to_nodes[pi][0], orig_to_nodes[pj][0]
                                            if abs(cy_l[nu] - cy_l[nv]) <= 0.65:
                                                edge_set.add((nu, nv)); edge_set.add((nv, nu))
                        for shared in qxz_to_nodes.values():
                            if 2 <= len(shared) <= 20:
                                for ia in range(len(shared)):
                                    for ib in range(ia + 1, len(shared)):
                                        nu, nv = shared[ia], shared[ib]
                                        if nu != nv and abs(cy_l[nu] - cy_l[nv]) <= 0.65:
                                            pu_o, pv_o = node_orig_poly[nu], node_orig_poly[nv]
                                            if not has_explicit_adj or pu_o == pv_o or (pu_o, pv_o) in adj_poly_pairs:
                                                edge_set.add((nu, nv)); edge_set.add((nv, nu))
                        rect_arr = np.asarray(rect_l, dtype=np.float64)
                        au = np.fromiter((u for u, _ in edge_set), dtype=np.int64) if edge_set else np.empty(0, dtype=np.int64)
                        av = np.fromiter((v for _, v in edge_set), dtype=np.int64) if edge_set else np.empty(0, dtype=np.int64)
                        cached = {
                            "id": sid,
                            "file": row["file"],
                            "xmin": float(rect_arr[:, 0].min()),
                            "zmin": float(rect_arr[:, 1].min()),
                            "xmax": float(rect_arr[:, 2].max()),
                            "zmax": float(rect_arr[:, 3].max()),
                            "cx": np.asarray(cx_l, dtype=np.float64),
                            "cy": np.asarray(cy_l, dtype=np.float64),
                            "cz": np.asarray(cz_l, dtype=np.float64),
                            "rect": rect_arr,
                            "adj_u": au,
                            "adj_v": av,
                        }
                        _OW_REV_PATCH_CACHE[ck] = cached
                    except Exception:
                        continue
                if cached["xmax"] < xmin_er or cached["xmin"] > xmax_er or cached["zmax"] < zmin_er or cached["zmin"] > zmax_er:
                    continue
                out.append(cached)

    # Attach active Overworld phase-navmesh variants (e.g. post-Radahn Starscourge Crater _10.json when flag 1252380800 is set)
    if open_flags:
        open_s = {str(x) for x in open_flags}
        ph_doc = _jcached(_GUIDES_DIR / "phase-navmesh.json")
        for var in (ph_doc.get("variants") or ()):
            vmap = str(var.get("map") or "")
            vcache = str(var.get("cache") or "")
            req_fl = str(var.get("requiredOpenFlag") or "")
            if not vmap.startswith(prefix) or not vcache or req_fl not in open_s:
                continue
            try:
                vparts = [int(v) for v in vmap[1:].split("_")]
                tx_v, tz_v = vparts[1], vparts[2]
            except Exception:
                continue
            if not (lo_x <= tx_v <= hi_x and lo_z <= tz_v <= hi_z):
                continue
            pck = (tile_world, f"phase:{vcache}")
            pcached = _OW_PHASE_PATCH_CACHE.get(pck)
            if pcached is None:
                fp_v = _sf.resolve_navmesh_file(_NAVMESH_ROOT / vcache)
                fp_0 = _sf.resolve_navmesh_file(_NAVMESH_ROOT / f"{vmap}.json")
                if fp_v is None:
                    continue
                try:
                    doc_v = _sf.load_navmesh_doc(fp_v)
                    _, off_w = rs.normalize(vmap, [0.0, 0.0, 0.0])
                    off_er = np.array([float(off_w[0]) + 128.0, float(off_w[1]), float(off_w[2]) + 128.0], dtype=np.float64)
                    verts_v = np.asarray(doc_v.get("vertices") or (), dtype=np.float64) + off_er
                    polys_v = doc_v.get("polygons") or ()
                    adj_v = doc_v.get("adjacency") or ()
                    base_grid: dict[tuple[int, int], list[float]] = {}
                    if fp_0 is not None:
                        doc_0 = _sf.load_navmesh_doc(fp_0)
                        verts_0 = np.asarray(doc_0.get("vertices") or (), dtype=np.float64) + off_er
                        for p0 in (doc_0.get("polygons") or ()):
                            if len(p0) >= 3:
                                mc0 = verts_0[p0].mean(axis=0)
                                gx0, gz0 = int(math.floor(float(mc0[0]) / 4.0)), int(math.floor(float(mc0[2]) / 4.0))
                                for dx0 in (-1, 0, 1):
                                    for dz0 in (-1, 0, 1):
                                        base_grid.setdefault((gx0 + dx0, gz0 + dz0), []).append(float(mc0[1]))
                    keep_pi: set[int] = set()
                    shadow_cells: dict[tuple[int, int], float] = {}
                    for pi, poly in enumerate(polys_v):
                        if len(poly) < 3:
                            continue
                        mc = verts_v[poly].mean(axis=0)
                        bk = (int(math.floor(float(mc[0]) / 4.0)), int(math.floor(float(mc[2]) / 4.0)))
                        ys_b = base_grid.get(bk) or ()
                        if not any(abs(yb - float(mc[1])) <= 1.6 for yb in ys_b):
                            keep_pi.add(pi)
                            if ys_b and max(ys_b) > float(mc[1]) + 4.5:
                                prev_sh = shadow_cells.get(bk)
                                shadow_cells[bk] = float(mc[1]) if prev_sh is None else max(prev_sh, float(mc[1]))
                    for pi_c in list(keep_pi):
                        for pj_c in (adj_v[pi_c] if pi_c < len(adj_v) else ()):
                            if 0 <= pj_c < len(polys_v):
                                keep_pi.add(pj_c)
                    cx_l, cy_l, cz_l, rect_l = [], [], [], []
                    orig_to_nodes: dict[int, list[int]] = {}
                    qxz_to_nodes: dict[tuple[int, int], list[int]] = {}
                    node_orig_poly: list[int] = []
                    for pi in sorted(keep_pi):
                        poly = polys_v[pi]
                        if len(poly) < 3:
                            continue
                        pv = verts_v[poly]
                        orig_to_nodes[pi] = []
                        max_e = max(float(np.linalg.norm(pv[(i + 1) % len(pv)] - pv[i])) for i in range(len(pv)))
                        if max_e <= 4.2:
                            nid = len(cx_l)
                            mc = pv.mean(axis=0)
                            cx_l.append(float(mc[0])); cy_l.append(float(mc[1])); cz_l.append(float(mc[2]))
                            rect_l.append([float(pv[:, 0].min()), float(pv[:, 2].min()), float(pv[:, 0].max()), float(pv[:, 2].max())])
                            orig_to_nodes[pi].append(nid)
                            node_orig_poly.append(pi)
                            for qpt in pv:
                                qk = (int(round(float(qpt[0]) * 20.0)), int(round(float(qpt[2]) * 20.0)))
                                qxz_to_nodes.setdefault(qk, []).append(nid)
                        else:
                            v0 = pv[0]
                            for ti in range(1, len(pv) - 1):
                                v1, v2 = pv[ti], pv[ti + 1]
                                me_t = max(float(np.linalg.norm(v1 - v0)), float(np.linalg.norm(v2 - v1)), float(np.linalg.norm(v0 - v2)))
                                k_div = max(1, min(10, int(math.ceil(me_t / 3.8))))
                                e_ab, e_ac = (v1 - v0) / k_div, (v2 - v0) / k_div
                                for iu in range(k_div):
                                    for jv in range(k_div - iu):
                                        p00 = v0 + iu * e_ab + jv * e_ac
                                        p10, p01 = p00 + e_ab, p00 + e_ac
                                        tris_sub = [(p00, p10, p01)]
                                        if iu + jv + 1 < k_div:
                                            tris_sub.append((p10, p10 + e_ac, p01))
                                        for ta, tb, tc in tris_sub:
                                            nid = len(cx_l)
                                            cx_l.append(float((ta[0] + tb[0] + tc[0]) / 3.0))
                                            cy_l.append(float((ta[1] + tb[1] + tc[1]) / 3.0))
                                            cz_l.append(float((ta[2] + tb[2] + tc[2]) / 3.0))
                                            rect_l.append([float(min(ta[0], tb[0], tc[0])), float(min(ta[2], tb[2], tc[2])), float(max(ta[0], tb[0], tc[0])), float(max(ta[2], tb[2], tc[2]))])
                                            orig_to_nodes[pi].append(nid)
                                            node_orig_poly.append(pi)
                                            for qpt in (ta, tb, tc):
                                                qk = (int(round(float(qpt[0]) * 20.0)), int(round(float(qpt[2]) * 20.0)))
                                                qxz_to_nodes.setdefault(qk, []).append(nid)
                    if not cx_l:
                        pcached = {"empty": True}
                        _OW_PHASE_PATCH_CACHE[pck] = pcached
                        continue
                    edge_set: set[tuple[int, int]] = set()
                    adj_poly_pairs: set[tuple[int, int]] = set()
                    for pi, nlist in orig_to_nodes.items():
                        for pj in (adj_v[pi] if pi < len(adj_v) else ()):
                            if pj in orig_to_nodes and pi != pj:
                                adj_poly_pairs.add((pi, pj)); adj_poly_pairs.add((pj, pi))
                                if len(nlist) == 1 and len(orig_to_nodes[pj]) == 1:
                                    nu, nv = nlist[0], orig_to_nodes[pj][0]
                                    if abs(cy_l[nu] - cy_l[nv]) <= 0.85:
                                        edge_set.add((nu, nv)); edge_set.add((nv, nu))
                    for shared in qxz_to_nodes.values():
                        if 2 <= len(shared) <= 24:
                            for ia in range(len(shared)):
                                for ib in range(ia + 1, len(shared)):
                                    nu, nv = shared[ia], shared[ib]
                                    if nu != nv and abs(cy_l[nu] - cy_l[nv]) <= 0.85:
                                        pu_o, pv_o = node_orig_poly[nu], node_orig_poly[nv]
                                        if pu_o == pv_o or (pu_o, pv_o) in adj_poly_pairs:
                                            edge_set.add((nu, nv)); edge_set.add((nv, nu))
                    rect_arr = np.asarray(rect_l, dtype=np.float64)
                    au = np.fromiter((u for u, _ in edge_set), dtype=np.int64) if edge_set else np.empty(0, dtype=np.int64)
                    av = np.fromiter((v for _, v in edge_set), dtype=np.int64) if edge_set else np.empty(0, dtype=np.int64)
                    pcached = {
                        "id": f"phase:{vcache}",
                        "file": vcache,
                        "xmin": float(rect_arr[:, 0].min()),
                        "zmin": float(rect_arr[:, 1].min()),
                        "xmax": float(rect_arr[:, 2].max()),
                        "zmax": float(rect_arr[:, 3].max()),
                        "cx": np.asarray(cx_l, dtype=np.float64),
                        "cy": np.asarray(cy_l, dtype=np.float64),
                        "cz": np.asarray(cz_l, dtype=np.float64),
                        "rect": rect_arr,
                        "adj_u": au,
                        "adj_v": av,
                        "shadow_cells": shadow_cells,
                    }
                    _OW_PHASE_PATCH_CACHE[pck] = pcached
                except Exception:
                    continue
            if pcached and not pcached.get("empty"):
                if not (pcached["xmax"] < xmin_er or pcached["xmin"] > xmax_er or pcached["zmax"] < zmin_er or pcached["zmin"] > zmax_er):
                    out.append(pcached)
    return out


def _get_ow_capability_tile_index(expected_world: str, lo_x: int, hi_x: int, lo_z: int, hi_z: int) -> list[dict]:
    """Return HKX-ready released/revalidated Overworld capability-links overlapping the tile window."""
    global _OW_CAP_TILE_SIG
    import route_server as rs
    from automatic_collision_links import effective as effective_cap_links

    cap_p = _GUIDES_DIR / "capability-links.json"
    if not cap_p.is_file():
        return []
    rev_p = _NAVMESH_ROOT / "collision-revalidation" / "revision.json"
    st_c = cap_p.stat()
    rev_m = rev_p.stat().st_mtime_ns if rev_p.is_file() else 0
    sig = (st_c.st_mtime_ns, st_c.st_size, rev_m)
    if _OW_CAP_TILE_SIG != sig:
        _OW_CAP_TILE_CACHE.clear()
        _OW_CAP_TILE_SIG = sig

    prefix = expected_world[:3]
    missing_tiles = [
        (x, z, f"{prefix}_{x:02d}_{z:02d}_00")
        for x in range(lo_x, hi_x + 1)
        for z in range(lo_z, hi_z + 1)
        if (expected_world, x, z) not in _OW_CAP_TILE_CACHE
    ]
    if missing_tiles:
        base_rows = rs._capability_links(cap_p)
        eff_rows = effective_cap_links(base_rows, [tn for _, _, tn in missing_tiles])
        buckets: dict[tuple[int, int], list[dict]] = {(x, z): [] for x, z, _ in missing_tiles}
        for l in eff_rows:
            if l.get("map") != expected_world or not l.get("autoCapability") or l.get("status") != "released" or l.get("bidirectional"):
                continue
            if l.get("kind") not in ("step_jump", "jump", "drop", "mount_jump"):
                continue
            frm, to = l.get("from"), l.get("to")
            if not (isinstance(frm, list) and isinstance(to, list) and len(frm) == 3 and len(to) == 3):
                continue
            tx = int(math.floor((0.5 * (frm[0] + to[0]) + 128.0) / 256.0))
            tz = int(math.floor((0.5 * (frm[2] + to[2]) + 128.0) / 256.0))
            b_lst = buckets.get((tx, tz))
            if b_lst is not None and rs.capability_collision_ready(l):
                b_lst.append(l)
        for (x, z), rows_xz in buckets.items():
            _OW_CAP_TILE_CACHE[(expected_world, x, z)] = rows_xz

    out = []
    for x in range(lo_x, hi_x + 1):
        for z in range(lo_z, hi_z + 1):
            out.extend(_OW_CAP_TILE_CACHE.get((expected_world, x, z), ()))
    return out


_CURATED_DROP_EXEMPT_KINDS = ("spring", "ladder", "lift", "lift_a", "lift_b", "waygate", "teleport")


def _curated_drop_segment_safe(expected_world: str, link: dict, pw: list, sk: list, open_str: set[str]) -> bool:
    """Hard safety gate for overworld curated links (>15.0m single-seg / >15.05m steep cliff / unsupported cliff).

    Covers ALL non-exempt segment kinds including walk_gap, drop, drop_move, step_jump, jump, and mount_jump:
    1) Any single non-exempt segment drop > 15.0m OR continuous steep cliff descent (dy > 0.25m, slope >= 1.0) > 15.05m
       is rejected unless explicitly exempt:
       - 2-point explicit drop/drop_move with fieldVerified=True (e.g. pilgrimage.north-pillars.4); NEVER exempts
         walk_gap, step_jump, jump, mount_jump, or multi-point steep cliff descents.
       - Explicit protectedFall with EVERY waypoint geometrically inside an unlocked spiritspring-sources.json
         MountJumpFall / LockedMountJumpFall cylinder.
    2) Multi-point overworld walk_gap/field_walk links (len(pw) >= 4) with >15.05m vertical drop are also verified
       against loaded overworld tile floor support via _unsupported_supplemental_walk so unsupported cliff plunges
       (e.g. Redmane cliff backway) cannot bypass the lethal-drop redline.
    """
    if len(pw) < 2:
        return True
    has_sk = len(sk) == len(pw) - 1
    max_seg_drop = 0.0
    max_steep_drop = 0.0
    cur_steep_drop = 0.0
    max_seg_kind = ""
    lethal_landing_indices: list[int] = []
    for si in range(len(pw) - 1):
        ks = sk[si] if has_sk else str(link.get("kind") or "walk_gap")
        if ks in _CURATED_DROP_EXEMPT_KINDS:
            if cur_steep_drop > 15.05:
                lethal_landing_indices.append(si)
            cur_steep_drop = 0.0
            continue
        p0, p1 = pw[si], pw[si + 1]
        dy = float(p0[1]) - float(p1[1])
        # R220r2 (Bucket-4 P0 safety): Unverified walk/walk_gap links must never teleport upward >10.0m in a single segment.
        if ks in ("walk", "walk_gap") and link.get("fieldVerified") is not True and (-dy) > 10.0:
            return False
        if dy > max_seg_drop:
            max_seg_drop = dy
            max_seg_kind = ks
        if dy > 15.0:
            lethal_landing_indices.append(si + 1)
        dh = math.hypot(float(p1[0]) - float(p0[0]), float(p1[2]) - float(p0[2]))
        if dy > 0.25 and dy >= 1.0 * dh:
            cur_steep_drop += dy
            if cur_steep_drop > max_steep_drop:
                max_steep_drop = cur_steep_drop
        else:
            if cur_steep_drop > 15.05:
                lethal_landing_indices.append(si)
            cur_steep_drop = 0.0
    if cur_steep_drop > 15.05:
        lethal_landing_indices.append(len(pw) - 1)

    world_prefix = str(expected_world or "")[:3]
    # Check unsupported cliff-floor spans on multi-point overworld walk/mixed links (len >= 3) spanning >15.05m vertically
    if max_seg_drop <= 15.0 and max_steep_drop <= 15.05:
        if len(pw) >= 3 and world_prefix in ("m60", "m61") and not link.get("protectedFall"):
            ys = [float(p[1]) for p in pw]
            if (max(ys) - min(ys)) > 15.05:
                try:
                    import ernav_router as _er_sw
                    st_ow = _er_sw._load_overworld_static(world_prefix)
                    if st_ow is not None:
                        pts_er = [[float(p[0]) + 128.0, float(p[1]), float(p[2]) + 128.0] for p in pw]
                        tids = {f"t{int(math.floor(p[0] / 256.0))}_{int(math.floor(p[2] / 256.0))}" for p in pts_er}
                        blks = {}
                        for tid in tids:
                            bo = _er_sw._get_ow_block(tid, st_ow)
                            if isinstance(bo, tuple):
                                bo = bo[0]
                            if bo is not None:
                                blks[tid] = bo
                        if blks and _er_sw._unsupported_supplemental_walk(pts_er, blks, 15.05):
                            return False
                except Exception:
                    pass
        return True

    # Field-verified spiritspring cushion drops jump from an adjacent bridge/ledge into an unlocked
    # MountJumpFall / LockedMountJumpFall cylinder: verify EVERY >15m drop/steep landing waypoint (and end) lies inside a cylinder.
    if link.get("fieldVerified") is True and link.get("protectedFall") and world_prefix in ("m60", "m61"):
        open_norm_fv = {str(x) for x in (open_str or ())}
        import ernav_router as _er_ss_fv
        check_idxs = sorted(set(lethal_landing_indices) | {len(pw) - 1})
        if all(
            _er_ss_fv._torrent_spring_drop_allowed(
                world_prefix,
                float(pw[ci][0]) + 128.0,
                float(pw[ci][1]),
                float(pw[ci][2]) + 128.0,
                open_flags=open_norm_fv,
            )[0]
            for ci in check_idxs
        ):
            return True
    # Only a 2-point explicit fieldVerified drop/drop_move may use the legacy fieldVerified exemption;
    # walk_gap, step_jump, jump, mount_jump, and multi-point steep cliff plunges are NEVER exempted.
    if (
        link.get("fieldVerified") is True
        and len(pw) == 2
        and max_seg_kind in ("drop", "drop_move")
    ):
        return True
    if not link.get("protectedFall"):
        return False
    if world_prefix not in ("m60", "m61"):
        return False
    open_norm = {str(x) for x in (open_str or ())}
    import ernav_router as _er_ss
    zones = _er_ss._get_spiritspring_fall_zones(world_prefix)
    for z in zones:
        uflag = int(z.get("unlockFlag") or 0)
        if uflag > 0 and str(uflag) not in open_norm:
            continue
        sx, sy, sz = float(z["sx"]), float(z["sy"]), float(z["sz"])
        rad, hgt = float(z["radius"]), float(z["height"])
        y_lo, y_hi = sy - 4.0, sy + hgt + 0.5
        if all(
            (math.hypot((float(p[0]) + 128.0) - sx, (float(p[2]) + 128.0) - sz) <= rad)
            and (y_lo <= float(p[1]) <= y_hi)
            for p in pw
        ):
            return True
    return False


def collect_overworld_curated_links(req: dict, expected_world: str, lo_x: int, hi_x: int, lo_z: int, hi_z: int, open_flags: set, *, preview_door_flags: set[str] | None = None) -> list[dict]:
    """Return eligible released traversal-links, auto-bridges, verified walks, capability-links, and ladders in expected_world."""
    import route_server as rs
    from traversal_preference import travel_factor, traversal_effort
    doc = _jcached(_GUIDES_DIR / "traversal-links.json")
    scoped_goals = _scoped_goals_for_req(req)
    blocked_trans = req.get("blockedTransitions") or ()
    policy = req.get("policy") or {}
    allowed_tr = set(policy["allowedTransitions"]) if isinstance(policy.get("allowedTransitions"), list) else None
    max_drop = policy.get("maxAutomaticDrop")
    has_max_drop = isinstance(max_drop, (int, float)) and math.isfinite(max_drop)
    open_str = {str(x) for x in open_flags}
    if preview_door_flags:
        open_str = open_str | set(preview_door_flags)

    xmin_er = lo_x * 256.0 - 24.0
    xmax_er = (hi_x + 1) * 256.0 + 24.0
    zmin_er = lo_z * 256.0 - 24.0
    zmax_er = (hi_z + 1) * 256.0 + 24.0
    blocked_strs = {str(x) for x in blocked_trans if isinstance(x, str)}
    blocked_dicts = [x for x in blocked_trans if isinstance(x, dict)]

    strict_ow = _is_dev_strict()
    out = []
    for link in (doc.get("links") or ()):
        if link.get("status") != "released" or link.get("map") != expected_world:
            continue
        if strict_ow:
            # Pure player-navmesh dev-strict mode: keep ONLY native Spirit-Springs and dynamic EMEVD door/fog thresholds
            lkind_raw = str(link.get("kind") or "")
            is_native_spring = (lkind_raw == "spring") or bool(link.get("protectedFall")) or ("spring" in str(link.get("id") or ""))
            is_dyn_threshold = bool(link.get("requiredOpenFlag")) and bool(link.get("reusablePhysicalPassage"))
            if not (is_native_spring or is_dyn_threshold):
                continue
        if (link.get("collisionAudit") or {}).get("source") == "hkx" and link["collisionAudit"].get("state") == "blocked":
            continue
        if link.get("transportOnly") or link.get("requiredMovingPassage"):
            continue
        gids = link.get("goalIds")
        if gids and not scoped_goals.intersection(gids):
            continue
        if any(str(fl) not in open_str or "!"+str(fl) in open_str for fl in (link.get("requiredOpenFlags") or ())):
            continue
        req_fl = link.get("requiredOpenFlag")
        if req_fl and str(req_fl) not in open_str:
            if not (preview_door_flags and link.get("reusablePhysicalPassage") and link.get("kind") == "walk_gap"):
                continue
        lkind = str(link.get("kind") or "walk_gap")
        frm, to = link.get("from"), link.get("to")
        if not (isinstance(frm, list) and isinstance(to, list) and len(frm) == 3 and len(to) == 3):
            continue
        if (lkind in ("spring", "mount_jump") or link.get("requiresTorrent") or link.get("requiresMounted")) and (
            is_torrent_unavailable(req)
            or link.get("torrentForbidden")
            or _is_ow_torrent_forbidden(expected_world, frm)
        ):
            continue
        fx_er, fz_er = float(frm[0]) + 128.0, float(frm[2]) + 128.0
        tx_er, tz_er = float(to[0]) + 128.0, float(to[2]) + 128.0
        if max(fx_er, tx_er) < xmin_er or min(fx_er, tx_er) > xmax_er or max(fz_er, tz_er) < zmin_er or min(fz_er, tz_er) > zmax_er:
            continue

        raw_pts = link.get("points")
        has_pts = bool(raw_pts and len(raw_pts) >= 2)
        pts_w = [list(map(float, p)) for p in raw_pts] if has_pts else [[float(v) for v in frm], [float(v) for v in to]]
        seg_kinds = list(link.get("segmentKinds") or [lkind] * (len(pts_w) - 1))
        if len(seg_kinds) != len(pts_w) - 1:
            continue
        if allowed_tr is not None and any(k not in allowed_tr for k in seg_kinds):
            continue
        lid = str(link.get("id") or "")
        is_curated = not lid.startswith(_GENERIC_PREFIXES) and not link.get("autoBridge")
        if blocked_strs and (lid in blocked_strs or lid.split(":")[0] in blocked_strs):
            continue
        if blocked_dicts and any(
            lkind == bad.get("kind") and math.dist(frm, bad.get("from", (9e9, 0, 0))) < 0.08 and math.dist(to, bad.get("to", (9e9, 0, 0))) < 0.08
            for bad in blocked_dicts
        ):
            continue

        dirs = [(False, pts_w, seg_kinds)]
        if link.get("bidirectional") and not has_pts and lkind not in ("drop", "drop_move", "spring"):
            dirs.append((True, [pts_w[1], pts_w[0]], [lkind]))

        diff_pen = float(link.get("difficultyPenalty") or 0.0)
        req_gid = str(req.get("goalId") or "")
        for rev, pw, sk in dirs:
            if any(ks not in _CURATED_DROP_EXEMPT_KINDS for ks in sk) and not _curated_drop_segment_safe(expected_world, link, pw, sk, open_str):
                continue
            eff_row = {
                "kind": sk[0] if len(sk) == 1 else lkind,
                "from": pw[0],
                "to": pw[-1],
                "points": pw if len(pw) > 2 else None,
                "segmentKinds": sk if len(pw) > 2 else None,
                "difficulty": link.get("difficulty"),
                "difficultyPenalty": diff_pen,
                "protectedFall": link.get("protectedFall", False),
            }
            eff_c = float(traversal_effort(eff_row))
            # R187 (Ticket 20261203-105641-4824c952): Never prefer dangerous unverified overworld drop_move links
            # (e.g. -14.3m roof drops) over safe walking ramps/stairs when fieldVerified & protectedFall are False.
            if (not link.get("fieldVerified")) and (not link.get("protectedFall")) and any(ks in ("drop", "drop_move") for ks in sk):
                max_seg_drop_ow = max(
                    (float(pw[si][1]) - float(pw[si + 1][1]) for si, ks in enumerate(sk) if ks in ("drop", "drop_move")),
                    default=0.0,
                )
                if max_seg_drop_ow > 12.0 and not (gids and req_gid and req_gid in gids):
                    continue
                if max_seg_drop_ow > 5.0:
                    eff_c += 160.0 if max_seg_drop_ow > 8.0 else 80.0
            if link.get("fieldVerified") and link.get("fallOutcome") == "no_damage" and len(pw) > 2:
                quad_drop_ow = 0.0
                si_q = 0
                while si_q < len(sk):
                    kq = sk[si_q]
                    if kq not in ("drop", "drop_move"):
                        si_q += 1
                        continue
                    sj_q = si_q + 1
                    while sj_q < len(sk) and sk[sj_q] == kq:
                        sj_q += 1
                    quad_drop_ow += min(80.0, 2.0 * max(0.0, float(pw[si_q][1] - pw[sj_q][1]) - 2.0) ** 2)
                    si_q = sj_q
                eff_c = max(0.0, eff_c - quad_drop_ow)
            dj_kinds_c = ("jump", "step_jump") if is_curated else ("jump", "step_jump", "mount_jump")
            eff_c += sum(
                min(80.0, 2.0 * max(0.0, float(pw[si][1] - pw[si + 1][1]) - 2.0) ** 2)
                for si, ks in enumerate(sk)
                if ks in dj_kinds_c
            )
            if link.get("fieldVerified") or gids:
                eff_c = max(0.0, eff_c - 8.0)
            tf_c = float(travel_factor(eff_row))
            pts_er = [[p[0] + 128.0, p[1], p[2] + 128.0] for p in pw]
            seg_ids = list(link.get("segmentLinkIds") or ())
            out.append({
                "id": lid,
                "pts_w": pw,
                "pts_er": pts_er,
                "seg_kinds": sk,
                "seg_ids": seg_ids,
                "has_pts": has_pts,
                "is_curated": is_curated,
                "prioritized": bool(is_curated or link.get("fieldVerified") or gids),
                "difficultyPenalty": diff_pen,
                "effort": eff_c,
                "travel_factor": tf_c,
                "interaction": link.get("interaction"),
                "instruction": link.get("instruction"),
                "difficulty": link.get("difficulty"),
                "scriptedFall": bool(link.get("scriptedFall")),
                "nativeEdgeId": link.get("nativeEdgeId"),
            })

    if not strict_ow:
        # Fuse Overworld auto-bridges.json (tiny HKX-verified component seams)
        if not req.get("disableAutoBridges") and (allowed_tr is None or "walk_gap" in allowed_tr):
            ab_doc = _jcached(_GUIDES_DIR / "auto-bridges.json")
            for br_lk in (ab_doc.get("bridges") or ()):
                if br_lk.get("map") != expected_world or not br_lk.get("autoBridge") or br_lk.get("kind") != "walk_gap" or br_lk.get("status") != "released":
                    continue
                if (br_lk.get("collisionAudit") or {}).get("state") not in ("clear", "low_obstacle"):
                    continue
                lid_b = str(br_lk.get("id") or "")
                if blocked_strs and (lid_b in blocked_strs or lid_b.split(":")[0] in blocked_strs):
                    continue
                frm_b, to_b = br_lk.get("from"), br_lk.get("to")
                if not (isinstance(frm_b, list) and isinstance(to_b, list) and len(frm_b) == 3 and len(to_b) == 3):
                    continue
                fx_b, fz_b = float(frm_b[0]) + 128.0, float(frm_b[2]) + 128.0
                tx_b, tz_b = float(to_b[0]) + 128.0, float(to_b[2]) + 128.0
                if max(fx_b, tx_b) < xmin_er or min(fx_b, tx_b) > xmax_er or max(fz_b, tz_b) < zmin_er or min(fz_b, tz_b) > zmax_er:
                    continue
                pf_b = [float(v) for v in frm_b]
                pt_b = [float(v) for v in to_b]
                for pw_a, pw_b in ((pf_b, pt_b), (pt_b, pf_b)):
                    if blocked_dicts and any(
                        bad.get("kind") == "walk_gap" and math.dist(pw_a, bad.get("from", (9e9, 0, 0))) < 0.08 and math.dist(pw_b, bad.get("to", (9e9, 0, 0))) < 0.08
                        for bad in blocked_dicts
                    ):
                        continue
                    out.append({
                        "id": lid_b,
                        "pts_w": [pw_a, pw_b],
                        "pts_er": [[pw_a[0] + 128.0, pw_a[1], pw_a[2] + 128.0], [pw_b[0] + 128.0, pw_b[1], pw_b[2] + 128.0]],
                        "seg_kinds": ["walk_gap"],
                        "seg_ids": [],
                        "has_pts": False,
                        "is_curated": False,
                        "prioritized": False,
                        "difficultyPenalty": 0.0,
                        "effort": 1.0,
                        "travel_factor": 1.0,
                        "interaction": None,
                        "instruction": None,
                        "difficulty": None,
                        "scriptedFall": False,
                    })

        # Fuse Overworld forward-only recorded walks (data/navmesh/verified-links/*.json)
        for v_lid, v_pts in _load_verified_walks(expected_world):
            p0_v, p1_v = v_pts[0], v_pts[-1]
            fx_v, fz_v = p0_v[0] + 128.0, p0_v[2] + 128.0
            tx_v, tz_v = p1_v[0] + 128.0, p1_v[2] + 128.0
            if max(fx_v, tx_v) < xmin_er or min(fx_v, tx_v) > xmax_er or max(fz_v, tz_v) < zmin_er or min(fz_v, tz_v) > zmax_er:
                continue
            out.append({
                "id": v_lid,
                "pts_w": v_pts,
                "pts_er": [[p[0] + 128.0, p[1], p[2] + 128.0] for p in v_pts],
                "seg_kinds": ["walk"] * (len(v_pts) - 1),
                "seg_ids": [],
                "has_pts": True,
                "is_curated": False,
                "prioritized": False,
                "difficultyPenalty": 0.0,
                "effort": 0.0,
                "travel_factor": 1.0,
                "interaction": None,
                "instruction": None,
                "difficulty": None,
                "scriptedFall": False,
            })

        # Fuse HKX-verified Overworld capability-links (conservatively penalized so native/curated roads win)
        if not req.get("disableCapabilityLinks") and (hi_x - lo_x) <= 6 and (hi_z - lo_z) <= 6:
            for cap_lk in _get_ow_capability_tile_index(expected_world, lo_x, hi_x, lo_z, hi_z):
                ckind = str(cap_lk.get("kind") or "step_jump")
                if allowed_tr is not None and ckind not in allowed_tr:
                    continue
                if (ckind == "mount_jump" or cap_lk.get("requiresTorrent")) and (
                    is_torrent_unavailable(req)
                    or cap_lk.get("torrentForbidden")
                    or _is_ow_torrent_forbidden(expected_world, cap_lk.get("from"))
                ):
                    continue
                lid_c = str(cap_lk.get("id") or "")
                if blocked_strs and (lid_c in blocked_strs or lid_c.split(":")[0] in blocked_strs):
                    continue
                pf_c = [float(v) for v in cap_lk["from"]]
                pt_c = [float(v) for v in cap_lk["to"]]
                if blocked_dicts and any(
                    ckind == bad.get("kind") and math.dist(pf_c, bad.get("from", (9e9, 0, 0))) < 0.08 and math.dist(pt_c, bad.get("to", (9e9, 0, 0))) < 0.08
                    for bad in blocked_dicts
                ):
                    continue
                eff_cap = float(traversal_effort({"kind": ckind, "from": pf_c, "to": pt_c})) + 38.0
                tf_cap = float(travel_factor({"kind": ckind, "from": pf_c, "to": pt_c}))
                out.append({
                    "id": lid_c,
                    "pts_w": [pf_c, pt_c],
                    "pts_er": [[pf_c[0] + 128.0, pf_c[1], pf_c[2] + 128.0], [pt_c[0] + 128.0, pt_c[1], pt_c[2] + 128.0]],
                    "seg_kinds": [ckind],
                    "seg_ids": [],
                    "has_pts": False,
                    "is_curated": False,
                    "prioritized": False,
                    "difficultyPenalty": 0.0,
                    "effort": eff_cap,
                    "travel_factor": tf_cap,
                    "interaction": None,
                    "instruction": None,
                    "difficulty": None,
                    "scriptedFall": False,
                })

    # Fuse overworld ladders (aligned with route_server.py line 836 and _finalize_ernav_route line 1705)
    if allowed_tr is None or "ladder" in allowed_tr:
        if "ladders" in req and isinstance(req.get("ladders"), list):
            cand_ladders = req.get("ladders") or ()
        else:
            cand_ladders = _jcached(_GUIDES_DIR / "ladder-links.json").get("links") or ()
        for lad in cand_ladders:
            if not isinstance(lad, dict) or not lad.get("map") or not lad.get("from") or not lad.get("to"):
                continue
            req_fl = lad.get("requiredOpenFlag")
            if req_fl and str(req_fl) != "0" and str(req_fl) not in open_str:
                continue
            lid = str(lad.get("id") or "")
            if blocked_strs and (lid in blocked_strs or lid.split(":")[0] in blocked_strs):
                continue
            try:
                lw, a_np = rs.normalize(lad["map"], lad["from"])
                _, b_np = rs.normalize(lad["map"], lad["to"])
            except Exception:
                continue
            if lw != expected_world:
                continue
            a_w, b_w = a_np.tolist(), b_np.tolist()
            ax_er, az_er = a_w[0] + 128.0, a_w[2] + 128.0
            bx_er, bz_er = b_w[0] + 128.0, b_w[2] + 128.0
            if max(ax_er, bx_er) < xmin_er or min(ax_er, bx_er) > xmax_er or max(az_er, bz_er) < zmin_er or min(az_er, bz_er) > zmax_er:
                continue
            for p_f, p_t in ((a_w, b_w), (b_w, a_w)):
                if blocked_dicts and any(
                    bad.get("kind") == "ladder" and math.dist(p_f, bad.get("from", (9e9, 0, 0))) < 0.08 and math.dist(p_t, bad.get("to", (9e9, 0, 0))) < 0.08
                    for bad in blocked_dicts
                ):
                    continue
                out.append({
                    "id": lid,
                    "pts_w": [p_f, p_t],
                    "pts_er": [[p_f[0] + 128.0, p_f[1], p_f[2] + 128.0], [p_t[0] + 128.0, p_t[1], p_t[2] + 128.0]],
                    "seg_kinds": ["ladder"],
                    "seg_ids": [],
                    "has_pts": False,
                    "is_curated": True,
                    "prioritized": True,
                    "difficultyPenalty": 0.0,
                    "effort": 8.0,
                    "travel_factor": 1.0,
                    "interaction": None,
                    "instruction": None,
                    "difficulty": None,
                    "scriptedFall": False,
                })

    # Fuse Overworld lift-traces.json + lift-links.json (matching route_server.py lines 804-836)
    if allowed_tr is None or "lift_a" in allowed_tr or "lift_b" in allowed_tr:
        from lift_traces import load as _lt_load, two_way as _lt_two_way
        live_lift_states = {str(x.get("id") or ""): x.get("state", "unknown") for x in (req.get("lifts") or ()) if isinstance(x, dict)}
        traced_ow_lifts: set[str] = set()
        req_gid_ow = req.get("goalId")
        for trow in _lt_load(_NAVMESH_ROOT):
            tmap_r = str(trow.get("map") or "")
            if not tmap_r.startswith(("m60_", "m61_")):
                continue
            try:
                tw_r, _ = rs.normalize(tmap_r, [0.0, 0.0, 0.0])
            except Exception:
                continue
            if tw_r != expected_world:
                continue
            if trow.get("goalIds") and req_gid_ow not in trow["goalIds"]:
                continue
            if trow.get("phase") and str(trow["phase"]) not in open_str:
                continue
            lid_tr = str(trow.get("liftId") or "")
            if live_lift_states.get(lid_tr) == "locked":
                continue
            raw_pts_tr = trow.get("points") or ()
            if len(raw_pts_tr) < 2:
                continue
            pts_w_tr = [rs.normalize(tmap_r, pt)[1].tolist() for pt in raw_pts_tr]
            xs_tr = [p[0] + 128.0 for p in pts_w_tr]
            zs_tr = [p[2] + 128.0 for p in pts_w_tr]
            if max(xs_tr) < xmin_er or min(xs_tr) > xmax_er or max(zs_tr) < zmin_er or min(zs_tr) > zmax_er:
                continue
            if lid_tr:
                traced_ow_lifts.add(lid_tr)
            for rev_tr in ([False, True] if trow.get("bidirectional", True) else [False]):
                p_seq = list(reversed(pts_w_tr)) if rev_tr else pts_w_tr
                bd_st = trow.get("boardingState", "a")
                bd_st = ("b" if bd_st == "a" else "a") if rev_tr else bd_st
                def_k = "lift_b" if bd_st == "b" else "lift_a"
                if trow.get("segmentKinds") and len(trow["segmentKinds"]) == len(p_seq) - 1:
                    sk_seq = list(reversed(trow["segmentKinds"])) if rev_tr else list(trow["segmentKinds"])
                else:
                    sk_seq = [def_k] * (len(p_seq) - 1)
                _ow_call = trow.get("callToApproach") if rev_tr else trow.get("callFromApproach")
                _ow_seg_ids = list(reversed(trow["segmentLinkIds"])) if (rev_tr and trow.get("segmentLinkIds")) else list(trow.get("segmentLinkIds") or ())
                if (
                    isinstance(_ow_call, (list, tuple))
                    and len(_ow_call) == 3
                    and live_lift_states.get(lid_tr, "unknown") not in (bd_st, "moving")
                ):
                    _ow_call_w = rs.normalize(tmap_r, _ow_call)[1].tolist()
                    if math.dist(_ow_call_w, p_seq[0]) > 0.25:
                        p_seq = [_ow_call_w, *p_seq]
                        sk_seq = [def_k, *sk_seq]
                        if _ow_seg_ids:
                            _ow_seg_ids = [f"{trow['id']}:call", *_ow_seg_ids]
                tid_full = str(trow["id"]) + (":return" if rev_tr else ":forward")
                if blocked_strs and (tid_full in blocked_strs or str(trow["id"]) in blocked_strs):
                    continue
                out.append({
                    "id": tid_full,
                    "pts_w": p_seq,
                    "pts_er": [[p[0] + 128.0, p[1], p[2] + 128.0] for p in p_seq],
                    "seg_kinds": sk_seq,
                    "seg_ids": _ow_seg_ids,
                    "has_pts": True,
                    "is_curated": True,
                    "prioritized": True,
                    "difficultyPenalty": 0.0,
                    "effort": 4.0,
                    "travel_factor": 1.0,
                    "interaction": None,
                    "instruction": trow.get("instruction"),
                    "difficulty": None,
                    "scriptedFall": False,
                    "transport": str(trow["id"]),
                    "transportState": live_lift_states.get(lid_tr, "unknown"),
                    "boardingState": bd_st,
                    "liftId": lid_tr,
                    "twoWayCall": _lt_two_way(lid_tr, open_str),
                    "operatorControlled": bool(trow.get("operatorControlled", False)),
                })

        ll_doc = _jcached(_GUIDES_DIR / "lift-links.json")
        ll_rows = ll_doc.get("links") if isinstance(ll_doc, dict) else (ll_doc or ())
        ll_by_id = {str(r.get("id")): r for r in ll_rows if isinstance(r, dict) and r.get("id")}
        has_req_lifts = bool(req.get("lifts"))
        cand_ow_lifts = []
        if has_req_lifts:
            for lreq in (req.get("lifts") or ()):
                if not isinstance(lreq, dict) or lreq.get("stateOnly"):
                    continue
                lid_q = str(lreq.get("id") or "")
                if lid_q in traced_ow_lifts or lid_q == "lift:34101510":
                    continue
                lst = lreq.get("state")
                from lift_shafts import is_lift_passable_unknown as _ow_unk_ok
                if lst not in ("a", "b", "moving") and not (lst == "unknown" and (_lt_two_way(lid_q, open_str) or _ow_unk_ok(ll_by_id.get(lid_q), open_str))):
                    continue
                mp_q = str(lreq.get("map") or "")
                if not mp_q.startswith(("m60_", "m61_")) or not lreq.get("from") or not lreq.get("to"):
                    continue
                cand_ow_lifts.append((lid_q, mp_q, mp_q, lreq["from"], lreq["to"], ll_by_id.get(lid_q)))
        else:
            for r_ll in ll_rows:
                if not isinstance(r_ll, dict) or r_ll.get("stateOnly"):
                    continue
                lid_q = str(r_ll.get("id") or "")
                if not lid_q or lid_q in traced_ow_lifts or lid_q == "lift:34101510":
                    continue
                fmap_q = str(r_ll.get("fromMap") or r_ll.get("map") or "")
                tmap_q = str(r_ll.get("toMap") or fmap_q)
                if not fmap_q.startswith(("m60_", "m61_")):
                    continue
                ufl = str(r_ll.get("unlockFlag") or "0").strip()
                if ufl and ufl != "0" and ufl not in open_str:
                    continue
                fpos_q = r_ll.get("fromPosition") or r_ll.get("from")
                tpos_q = r_ll.get("toPosition") or r_ll.get("to")
                if not fpos_q or not tpos_q:
                    continue
                cand_ow_lifts.append((lid_q, fmap_q, tmap_q, fpos_q, tpos_q, r_ll))

        for lid_q, fmap_q, tmap_q, fpos_q, tpos_q, raw_row in cand_ow_lifts:
            if blocked_strs and (lid_q in blocked_strs or lid_q.split(":")[0] in blocked_strs):
                continue
            try:
                lw_a, a_np = rs.normalize(fmap_q, fpos_q)
                lw_b, b_np = rs.normalize(tmap_q, tpos_q)
            except Exception:
                continue
            if lw_a != expected_world or lw_b != expected_world:
                continue
            a_w, b_w = a_np.tolist(), b_np.tolist()
            ax_er, az_er = a_w[0] + 128.0, a_w[2] + 128.0
            bx_er, bz_er = b_w[0] + 128.0, b_w[2] + 128.0
            if max(ax_er, bx_er) < xmin_er or min(ax_er, bx_er) > xmax_er or max(az_er, bz_er) < zmin_er or min(az_er, bz_er) > zmax_er:
                continue
            from lift_shafts import canonical_lift_polyline as _ow_lift_poly
            ride_pts = None
            try:
                ride_pts = _ow_lift_poly(_NAVMESH_ROOT.parents[3], raw_row or {}, fpos_q, tpos_q, normalize=rs.normalize, map_a=fmap_q, map_b=tmap_q)
            except Exception:
                ride_pts = None
            if not ride_pts or len(ride_pts) < 2:
                cx_ow, cz_ow = 0.5 * (a_w[0] + b_w[0]), 0.5 * (a_w[2] + b_w[2])
                ride_pts = [a_w, [cx_ow, a_w[1], cz_ow], [cx_ow, b_w[1], cz_ow], b_w]
            for dir_k, suf_k, pts_dir in (
                ("lift_a", ":a", ride_pts),
                ("lift_b", ":b", list(reversed(ride_pts))),
            ):
                if allowed_tr is not None and dir_k not in allowed_tr:
                    continue
                out.append({
                    "id": f"{lid_q}{suf_k}",
                    "pts_w": pts_dir,
                    "pts_er": [[p[0] + 128.0, p[1], p[2] + 128.0] for p in pts_dir],
                    "seg_kinds": [dir_k] * (len(pts_dir) - 1),
                    "seg_ids": [],
                    "has_pts": bool(ride_pts),
                    "is_curated": True,
                    "prioritized": True,
                    "difficultyPenalty": 0.0,
                    "effort": 6.0,
                    "travel_factor": 1.0,
                    "interaction": None,
                    "instruction": None,
                    "difficulty": None,
                    "scriptedFall": False,
                    "liftId": lid_q,
                })
    return out


def finalize_stage_operations(out: dict, req: dict, start_w: list[float], *, crossed_entry_fog: bool = False) -> dict:
    """Apply cyclic operation hints, fog/prop/narrow_wall hints, lift_traces.gate_boarding, and graphSources."""
    from lift_traces import gate_boarding

    world = out["map"]
    out.setdefault("graphSources", compute_graph_sources(world))
    actions = out.get("actions") or []
    op = out.get("operation")

    if not op:
        for a in actions:
            if a.get("cyclicId") and a.get("operation"):
                op = a["operation"]
                break
    if not op:
        cyc_doc = _jcached(_GUIDES_DIR / "cyclic-transports.json")
        cyc_ops = {
            str(r["id"]): r.get("instruction")
            for r in (cyc_doc.get("rides") or ())
            if r.get("map") == world and r.get("id") and r.get("instruction")
        }
        if cyc_ops:
            for a in actions:
                aid = str(a.get("id") or "")
                base_aid = aid.rsplit(":", 1)[0] if ":" in aid else aid
                src_aid = str(a.get("source") or "")
                for k_c in (aid, base_aid, src_aid):
                    if k_c in cyc_ops:
                        op = cyc_ops[k_c]
                        break
                if op:
                    break
    if not op:
        for a in actions:
            if a.get("requiredMovingPassage") and a.get("instruction"):
                op = a["instruction"]
                break
    if not op and any(a.get("difficulty") == "narrow_wall" for a in actions):
        op = "当前采用较难的窄墙备选通路，请留意脚下并确认落脚位置。"
    if not op and (crossed_entry_fog or any(a.get("interaction") == "traverse_fog" for a in actions)):
        op = "前方是头目雾门：准备好后手动穿过雾门，再按当前目标挑战头目；箭头不会代替开门操作。"
    if not op:
        for a in actions:
            if a.get("interaction") == "break_prop" and a.get("instruction"):
                op = a["instruction"]
                break

    out["operation"] = op
    orig_target = list(out["target"])
    out = gate_boarding(out, start_w)
    stage_tgt = out.pop("stageTarget", None)
    if stage_tgt is not None:
        out["target"] = [float(v) for v in stage_tgt]
        out.setdefault("finalTarget", orig_target)
    # Strip internal helper keys not part of wire contract while keeping OfflineAction fields clean
    for a in out.get("actions") or ():
        a.pop("cyclicId", None)
    return out


def _point_has_ernav_floor(world: str, pt_w: list[float]) -> bool:
    """Return True if pt_w lies within standing snap range of the ERNav mesh for world."""
    try:
        import ernav_router as er
        if world.startswith(("m60_", "m61_")):
            tw_tag = "m61" if world.startswith("m61_") else "m60"
            st = er._load_overworld_static(tw_tag)
            if st is None:
                return False
            wx, wy, wz = float(pt_w[0]) + 128.0, float(pt_w[1]), float(pt_w[2]) + 128.0
            tx, tz = int(math.floor(wx / 256.0)), int(math.floor(wz / 256.0))
            loaded = er._get_ow_block(f"t{tx}_{tz}", st)
            if loaded is None:
                return False
            blk = loaded[0] if isinstance(loaded, tuple) else loaded
            return blk.floor_at(wx, wy, wz, up=1.5, down=1.5) is not None
        mesh = er._get_dungeon_mesh(world)
        if mesh is None or not hasattr(mesh, "snap"):
            return False
        return int(mesh.snap([pt_w], 1.5)[0]) >= 0
    except Exception:
        return False


def _try_ernav_authored_passage_continuation(req: dict, world: str, start_w: list[float], target_w: list[float], core_plan_fn) -> dict | None:
    """ERNav-native equivalent of authored_passages.continuation (disabled in ERNAV_DEV_STRICT=1)."""
    if _is_dev_strict():
        return None
    import route_server as rs
    doc = _jcached(_GUIDES_DIR / "traversal-links.json")
    scoped_goals = _scoped_goals_for_req(req)
    open_flags = {str(x) for x in (req.get("openEntranceFlags") or ())}
    for link in (doc.get("links") or ()):
        proof = link.get("standingRejoin")
        if not proof or not proof.get("evidence") or link.get("status") != "released" or link.get("authoredPassageId") != link.get("id"):
            continue
        if link.get("map") != world and not rs.same_siofra_frame(str(link.get("map") or ""), world):
            continue
        if link.get("goalIds") and not scoped_goals.intersection(link["goalIds"]):
            continue
        if link.get("requiredOpenFlag") and str(link["requiredOpenFlag"]) not in open_flags:
            continue
        if any(str(fl) not in open_flags or "!"+str(fl) in open_flags for fl in (link.get("requiredOpenFlags") or ())):
            continue
        radius = float(proof.get("radius") or 0.0)
        points = link.get("points") or []
        kinds = link.get("segmentKinds") or []
        if not (0.0 < radius <= 0.25) or len(kinds) != len(points) - 1:
            continue
        if str(world).startswith(("m60", "m61")) and any(ks in ("drop", "drop_move", "mount_jump") for ks in kinds):
            if not _curated_drop_segment_safe(world, link, points, kinds, open_flags):
                continue
        for index in (proof.get("indices") or ()):
            if not (0 < index < len(points) - 1) or kinds[index] not in ("walk_gap", "step_jump", "jump", "mount_jump", "drop", "drop_move"):
                continue
            mid = points[index]
            if math.hypot(start_w[0] - mid[0], start_w[2] - mid[2]) > radius or abs(start_w[1] - mid[1]) > 0.15:
                continue
            s_mp, s_loc = _to_world_frame_req(world, [float(v) for v in points[-1]])
            t_mp, t_loc = _to_world_frame_req(world, target_w)
            tail = core_plan_fn(dict(req, map=s_mp, start=s_loc, targetMap=t_mp, target=t_loc))
            if not tail or tail.get("state") != "ready":
                continue
            trace = [[float(v) for v in start_w]] + [[float(v) for v in p] for p in points[index + 1:]]
            actions = [
                {
                    "id": f"{link['id']}:{index + i}",
                    "kind": kinds[index + i],
                    "from": a,
                    "to": b,
                    "source": link["id"],
                    "nonRule": True,
                    "resumedStandingWaypoint": index,
                }
                for i, (a, b) in enumerate(zip(trace, trace[1:]))
            ]
            combined = trace + tail["points"][1:]
            comb_acts = actions + list(tail.get("actions") or ())
            if len(combined) > 2048 or len(comb_acts) > 128:
                continue
            out = dict(tail, points=combined, actions=comb_acts, authoredPassageContinuation=link["id"], operation=link.get("instruction"))
            return out
    return None


def _moving_row_links(moving_rows: dict[str, dict]) -> dict[str, dict]:
    by_id: dict[str, dict] = {}
    for r in moving_rows.values():
        df, dt = r.get("descentFrom"), r.get("descentTo")
        if isinstance(df, list) and isinstance(dt, list) and len(df) == 3 and len(dt) == 3:
            did = str(r.get("descentLinkId") or f"mp:{r['id']}:descent")
            by_id[did] = {
                "id": did,
                "kind": r.get("descentKind") or "drop_move",
                "from": df,
                "to": dt,
                "requiredMovingPassage": r["id"],
                "instruction": (r.get("instructions") or {}).get("descent"),
            }
        tf, tt = r.get("triggerFrom"), r.get("triggerTo")
        if isinstance(tf, list) and isinstance(tt, list) and len(tf) == 3 and len(tt) == 3:
            tid = str(r.get("triggerLinkId") or f"mp:{r['id']}:trigger")
            by_id[tid] = {
                "id": tid,
                "kind": "walk_gap",
                "from": tf,
                "to": tt,
                "requiredMovingPassage": r["id"],
                "instruction": (r.get("instructions") or {}).get("trigger"),
            }
    return by_id


def _try_ernav_moving_continuation(
    req: dict,
    world: str,
    start_w: list[float],
    target_w: list[float],
    moving_rows: dict[str, dict],
    core_plan_fn,
) -> dict | None:
    """ERNav-native equivalent of moving_passages.continuation (reads moving-passages.json directly)."""
    if not moving_rows:
        return None
    from moving_passages import state as mp_state
    links_by_id = _moving_row_links(moving_rows)
    start = np.asarray(start_w, dtype=np.float64)
    for row in moving_rows.values():
        drop = links_by_id.get(row["descentLinkId"])
        if drop is None:
            continue
        a = np.asarray(drop["from"], dtype=np.float64)
        b = np.asarray(drop["to"], dtype=np.float64)
        trigger = links_by_id.get(row.get("triggerLinkId", ""))
        cur_st = mp_state(req, row)
        if (
            trigger is not None
            and cur_st in ("moving", "clear")
            and float(start[1]) > float(a[1]) + 0.6
            and math.hypot(float(start[0]) - float(trigger["to"][0]), float(start[2]) - float(trigger["to"][2])) < 1.2
        ):
            return {
                "state": "moving_platform_requires_retreat",
                "map": world,
                "points": [],
                "operation": row["instructions"]["retreat"],
                "movingPassage": row["id"],
                "ernavAuthoritative": True,
            }
        if not (float(b[1]) + 0.25 < float(start[1]) < float(a[1]) - 0.45):
            continue
        if cur_st != "clear" and float(start[1]) > float(row["belowClearanceY"]):
            continue
        t = float((a[1] - start[1]) / (a[1] - b[1]))
        horizontal = math.hypot(float(b[0] - a[0]), float(b[2] - a[2]))
        if drop.get("kind") == "drop_move" and 1.2 < horizontal <= 3.5:
            lip = min(0.6 / horizontal, 0.5)
            t = lip + (1.0 - lip) * math.sqrt(max(0.0, t))
        elif drop.get("kind") == "drop":
            t = 1.0
        expected = a + (b - a) * t
        if math.hypot(float(start[0] - expected[0]), float(start[2] - expected[2])) > float(row["fallRejoinRadius"]):
            continue
        b_mp, b_loc = _to_world_frame_req(world, b.tolist())
        t_mp, t_loc = _to_world_frame_req(world, target_w)
        tail = core_plan_fn(dict(req, map=b_mp, start=b_loc, targetMap=t_mp, target=t_loc))
        if not tail or tail.get("state") != "ready":
            continue
        action = {
            "id": drop["id"],
            "kind": drop.get("kind", "drop"),
            "from": [float(v) for v in start_w],
            "to": b.tolist(),
            "source": drop["id"],
            "nonRule": True,
            "resumedRegisteredDescent": True,
        }
        if drop.get("requiredMovingPassage"):
            action["requiredMovingPassage"] = drop["requiredMovingPassage"]
        if drop.get("instruction"):
            action["instruction"] = drop["instruction"]
        points = [[float(v) for v in start_w], b.tolist()] + list(tail["points"][1:])
        comb_acts = [action] + list(tail.get("actions") or ())
        if len(points) > 2048 or len(comb_acts) > 128:
            continue
        out = dict(tail, points=points, actions=comb_acts, movingPassageContinuation=row["id"], operation=row["instructions"]["descent"])
        return out
    return None


def _try_ernav_before_closed_passage(
    req: dict,
    world: str,
    start_w: list[float],
    target_w: list[float],
    result: dict | None,
    moving_rows: dict[str, dict],
    core_plan_fn,
) -> dict | None:
    """ERNav-native equivalent of moving_passages.before_closed_passage."""
    if (result and result.get("state") == "ready") or not moving_rows:
        return result
    from moving_passages import state as mp_state
    by_id = _moving_row_links(moving_rows)
    preview_ids = {
        str(r["descentLinkId"])
        for r in moving_rows.values()
        if r.get("descentLinkId") in by_id and mp_state(req, r) != "clear"
    }
    if not preview_ids:
        return result
    preview = _try_ernav_tactical(req, world, start_w, target_w, lambda sr: core_plan_fn(sr, preview_moving_link_ids=preview_ids))
    if preview is None:
        preview = core_plan_fn(req, preview_moving_link_ids=preview_ids)
    if not preview or preview.get("state") != "ready":
        return result
    action = next(
        (
            a for a in (preview.get("actions") or ())
            if a.get("requiredMovingPassage") in moving_rows and mp_state(req, moving_rows[a["requiredMovingPassage"]]) != "clear"
        ),
        None,
    )
    matched_mp_id = action["requiredMovingPassage"] if action is not None else None
    if matched_mp_id is None:
        for a_cand in (preview.get("actions") or ()):
            af_c, at_c = a_cand.get("from"), a_cand.get("to")
            if not (isinstance(af_c, list) and isinstance(at_c, list) and len(af_c) == 3 and len(at_c) == 3):
                continue
            for mp_id_c, mp_r_c in moving_rows.items():
                if mp_state(req, mp_r_c) == "clear":
                    continue
                df_c = mp_r_c.get("descentFrom")
                cy_c = mp_r_c.get("belowClearanceY")
                if isinstance(df_c, list) and len(df_c) == 3 and isinstance(cy_c, (int, float)):
                    if float(af_c[1]) >= float(cy_c) > float(at_c[1]) and math.hypot(float(af_c[0]) - float(df_c[0]), float(af_c[2]) - float(df_c[2])) <= 6.5:
                        matched_mp_id = mp_id_c
                        break
            if matched_mp_id is not None:
                break
    if matched_mp_id is None:
        return result
    row = moving_rows[matched_mp_id]
    entry = [float(v) for v in row["entry"]]
    current = mp_state(req, row)
    open_flags = set(req.get("openEntranceFlags") or ())
    activation = row["activationFlag"] in open_flags
    inactive = ("!" + row["activationFlag"]) in open_flags
    touch = by_id.get(row["triggerLinkId"])
    if touch is None or touch.get("kind") != "walk_gap":
        return result
    near_touch = math.hypot(start_w[0] - float(touch["to"][0]), start_w[2] - float(touch["to"][2])) < 1.2
    if near_touch and start_w[1] > entry[1] + 0.6 and current != "blocked":
        return {
            "state": "moving_platform_requires_retreat",
            "map": world,
            "points": [],
            "operation": row["instructions"]["retreat"],
            "movingPassage": row["id"],
            "ernavAuthoritative": True,
        }
    e_mp, e_loc = _to_world_frame_req(world, entry)
    head_req = dict(req, targetMap=e_mp, target=e_loc, continuation=None)
    head = _try_ernav_tactical(head_req, world, start_w, entry, core_plan_fn)
    if head is None:
        head = core_plan_fn(head_req)
    if not head or head.get("state") != "ready":
        return result
    phase = (
        "unknown" if current == "unknown"
        else "retreat" if (activation or current == "moving")
        else "trigger" if (current == "blocked" and inactive)
        else "unknown"
    )
    endpoint = list(entry)
    if phase == "trigger":
        if math.dist(touch["from"], entry) <= 0.03:
            endpoint = [float(v) for v in touch["to"]]
            head["points"] = list(head["points"]) + [endpoint]
            head["actions"] = list(head.get("actions") or ()) + [
                {
                    "id": touch["id"],
                    "kind": "walk_gap",
                    "from": [float(v) for v in touch["from"]],
                    "to": endpoint,
                    "source": touch["id"],
                    "nonRule": True,
                }
            ]
    head["waitingForMovingPassage"] = row["id"]
    head["movingPassagePhase"] = phase
    head["target"] = endpoint
    head["finalTarget"] = [float(v) for v in target_w]
    head["operation"] = row["instructions"][phase]
    head["ernavAuthoritative"] = True
    return head


def _try_ernav_midlink_rejoin(req: dict, world: str, start_w: list[float], target_w: list[float], sub_plan_fn) -> dict | None:
    """Native ERNav mid-link rejoin when start lies off-mesh along a released >=4-point traversal-link (disabled in ERNAV_DEV_STRICT=1)."""
    if _is_dev_strict():
        return None
    import route_server as rs
    from door_gates import crosses_door
    if req.get("_inMidlinkRejoin") or req.get("liveTarget"):
        return None
    tmap = str(req.get("targetMap") or req.get("map") or "")
    if not tmap:
        return None
    tw, _ = rs.normalize(tmap, req["target"])
    if tw != world and not rs.same_siofra_frame(tw, world):
        return None
    data = _jcached(_GUIDES_DIR / "traversal-links.json")
    gid = str(req.get("goalId") or "")
    open_flags = {str(x) for x in (req.get("openEntranceFlags") or ())}
    blocked_ids = {str(x) for x in (req.get("blockedTransitions") or ()) if isinstance(x, str)}
    policy = req.get("policy") or {}
    allowed_tr = policy.get("allowedTransitions")
    allowed_set = set(allowed_tr) if isinstance(allowed_tr, list) else None
    max_drop = policy.get("maxAutomaticDrop")
    s_arr = np.asarray(start_w, dtype=np.float64)
    best = None
    for link in (data.get("links") or ()):
        if (link.get("map") != world and not rs.same_siofra_frame(str(link.get("map") or ""), world)) or link.get("status") != "released":
            continue
        if str(link.get("id") or "") in blocked_ids:
            continue
        lkind = str(link.get("kind") or "walk_gap")
        if allowed_set is not None and lkind not in allowed_set:
            continue
        if isinstance(max_drop, (int, float)) and math.isfinite(max_drop) and lkind in ("drop", "drop_move"):
            lf, lt = link.get("from"), link.get("to")
            if isinstance(lf, list) and isinstance(lt, list) and len(lf) == 3 and len(lt) == 3 and (lf[1] - lt[1]) > float(max_drop) + 0.05:
                continue
        if (link.get("collisionAudit") or {}).get("source") == "hkx" and link["collisionAudit"].get("state") == "blocked":
            continue
        if link.get("goalIds") and (not gid or gid not in link["goalIds"]):
            continue
        if link.get("requiredOpenFlag") and str(link["requiredOpenFlag"]) not in open_flags:
            continue
        if any(str(fl) not in open_flags or "!"+str(fl) in open_flags for fl in (link.get("requiredOpenFlags") or ())):
            continue
        if (lkind in ("spring", "mount_jump") or link.get("requiresTorrent") or link.get("requiresMounted")) and (
            is_torrent_unavailable(req)
            or link.get("torrentForbidden")
            or _is_ow_torrent_forbidden(world, link.get("from"))
        ):
            continue
        pts = link.get("points")
        if not isinstance(pts, list) or len(pts) < 4:
            continue
        sk_td = list(link.get("segmentKinds") or [lkind] * (len(pts) - 1))
        if str(world).startswith(("m60", "m61")) and (len(sk_td) != len(pts) - 1 or any(ks not in _CURATED_DROP_EXEMPT_KINDS for ks in sk_td)):
            if not _curated_drop_segment_safe(world, link, pts, sk_td, open_flags):
                continue
        for i in range(len(pts) - 1):
            p0 = np.asarray(pts[i], dtype=np.float64)
            p1 = np.asarray(pts[i + 1], dtype=np.float64)
            ab = p1 - p0
            d2 = float(ab @ ab)
            t_seg = 0.0 if d2 < 1e-9 else max(0.0, min(1.0, float((s_arr - p0) @ ab) / d2))
            if i == len(pts) - 2 and t_seg >= 0.98:
                continue
            q = p0 + ab * t_seg
            dh = float(math.hypot(q[0] - s_arr[0], q[2] - s_arr[2]))
            dv = float(abs(q[1] - s_arr[1]))
            d3 = float(np.linalg.norm(q - s_arr))
            if dh <= 4.5 and dv <= 2.5 and d3 <= 5.0:
                prio = (0 if link.get("fieldVerified") else 1, 0 if (gid and gid in (link.get("goalIds") or ())) else 1, d3)
                if best is None or prio < best[0]:
                    best = (prio, link, i, q.tolist())
    if best is None:
        return None
    _, link, seg_i, q_pt = best
    pts = link["points"]
    prefix = [[float(start_w[0]), float(start_w[1]), float(start_w[2])]]
    if math.dist(prefix[-1], q_pt) >= 0.15:
        prefix.append([round(float(v), 3) for v in q_pt])
    for p in pts[seg_i + 1:]:
        pf = [float(p[0]), float(p[1]), float(p[2])]
        if math.dist(prefix[-1], pf) >= 0.05:
            prefix.append(pf)
    _, doors = split_projected_doors(rs.project_doors(req, world, {}), req=req, world=world)
    if any(crosses_door(a0, b0, d) for a0, b0 in zip(prefix, prefix[1:]) for d in doors):
        return None
    link_end = [float(v) for v in link["to"]]
    if math.dist(link_end, target_w) <= 1.5:
        tail_pts = [link_end, [float(v) for v in target_w]]
        if any(crosses_door(tail_pts[0], tail_pts[1], d) for d in doors):
            return None
        tail_acts = []
    else:
        s_mp, s_loc = _to_world_frame_req(world, link_end)
        tail_req = dict(req, map=s_mp, start=s_loc, bounds=None, _inMidlinkRejoin=True)
        tail = sub_plan_fn(tail_req)
        if not isinstance(tail, dict) or tail.get("state") != "ready" or not tail.get("points"):
            return None
        tail_pts = list(tail["points"])
        tail_acts = list(tail.get("actions") or ())
    full_pts = list(prefix)
    for p in tail_pts[1:]:
        pf = [float(p[0]), float(p[1]), float(p[2])]
        if math.dist(full_pts[-1], pf) >= 0.05:
            full_pts.append(pf)
    if len(full_pts) < 2 or math.dist(full_pts[-1], target_w) > 2.0:
        return None
    act = {
        "kind": link.get("kind", "walk_gap"),
        "id": link["id"],
        "source": link["id"],
        "from": prefix[0],
        "to": prefix[-1],
        "nonRule": not str(link["id"]).startswith(_GENERIC_PREFIXES),
    }
    if link.get("instruction"):
        act["instruction"] = link["instruction"]
    if link.get("damageExpected") is True:
        act["damageExpected"] = True
    return {
        "state": "ready",
        "automaticTraversalLinks": 0,
        "map": world,
        "target": [float(v) for v in target_w],
        "points": full_pts,
        "actions": [act, *tail_acts],
        "operation": link.get("instruction") or None,
        "midlinkRejoin": link["id"],
    }


def _try_ernav_cyclic_or_shaft_continuation(req: dict, world: str, start_w: list[float], target_w: list[float], core_plan_fn) -> dict | None:
    """Handle mid-ride cyclic transport or elevator shaft continuation using ERNav for the ground tail leg."""
    gid = str(req.get("goalId") or "")
    # 1. Cyclic transport mid-ride continuation (mirrors cyclic_transports.py)
    cyc_doc = _jcached(_GUIDES_DIR / "cyclic-transports.json")
    s_arr = np.asarray(start_w, dtype=np.float64)
    best_cyc = None
    for ride in (cyc_doc.get("rides") or ()):
        if ride.get("map") != world or gid not in (ride.get("goalIds") or ()) or not ride.get("points"):
            continue
        pts = ride["points"]
        for i in range(1, len(pts) - 2):
            a = np.asarray(pts[i], dtype=np.float64)
            b = np.asarray(pts[i + 1], dtype=np.float64)
            delta = b - a
            ln2 = float(delta @ delta)
            if ln2 < 4.0:
                continue
            t = float((s_arr - a) @ delta) / ln2
            if not (0.01 < t < 0.99):
                continue
            dist = float(np.linalg.norm(s_arr - (a + delta * t)))
            if dist > 2.75:
                continue
            tail = core_plan_fn(dict(req, map=world, start=pts[-1], targetMap=world, target=target_w))
            if tail and tail.get("state") == "ready":
                trace = [[float(v) for v in start_w]] + [[float(v) for v in p] for p in pts[i + 1:]]
                comb = trace + tail["points"][1:]
                acts = [
                    {"id": f"{ride['id']}:resume:{k}", "kind": "lift_b", "from": u, "to": v, "source": ride["id"], "nonRule": True}
                    for k, (u, v) in enumerate(zip(trace, trace[1:]))
                    if math.dist(u, v) > 0.01
                ] + list(tail.get("actions") or ())
                if len(comb) <= 2048 and len(acts) <= 128:
                    cand = dict(tail, points=comb, actions=acts, cyclicContinuation=ride["id"], operation=ride.get("instruction"), platformPhaseVerified=False)
                    if best_cyc is None or dist < best_cyc[0]:
                        best_cyc = (dist, cand)
    if best_cyc is not None:
        return best_cyc[1]

    # 2. Elevator shaft continuation (mirrors lift_traces.shaft_continuation)
    if not _point_has_ernav_floor(world, start_w):
        import route_server as rs
        from lift_traces import load as load_traces, links as trace_links, two_way, _in_lift_footprint
        from lift_shafts import footprint as _lift_fp, _json as _lift_json
        low_snap = _point_has_ernav_floor(world, [start_w[0], start_w[1] - 2.0, start_w[2]])
        live_lifts = {str(l.get("id")): l for l in (req.get("lifts") or ()) if isinstance(l, dict) and l.get("id")}
        fp_map = {}
        try:
            _rows = _lift_json(_NAVMESH_ROOT.parents[3] / "outputs/elden-guide-lab/data/guides/lift-links.json") or []
            _rows = _rows.get("links", _rows) if isinstance(_rows, dict) else _rows
            for _r in _rows:
                if isinstance(_r, dict) and _r.get("id") and _r.get("fromMap") == world:
                    fp_map[_r["id"]] = (_r, _lift_fp(_NAVMESH_ROOT.parents[3], _r))
        except Exception:
            pass
        trace_rows = load_traces(_NAVMESH_ROOT)
        cand_trs = list(trace_links(trace_rows, req, world))
        traced_ids = {
            r["liftId"]
            for r in trace_rows
            if r.get("map") == world
            and (not r.get("goalIds") or gid in r["goalIds"])
            and (not r.get("phase") or r["phase"] in (req.get("openEntranceFlags") or ()))
        }
        from lift_shafts import canonical_lift_polyline as _cont_poly, is_lift_passable_unknown as _cont_unk_ok
        for lf in (req.get("lifts") or ()):
            if not isinstance(lf, dict) or lf.get("stateOnly") or lf.get("id") in traced_ids or lf.get("id") == "lift:34101510":
                continue
            lid_s = str(lf.get("id") or "")
            row_s, _ = fp_map.get(lid_s, (None, None))
            lst = lf.get("state")
            if lst not in ("a", "b", "moving") and not (
                lst == "unknown"
                and (two_way(lid_s, req.get("openEntranceFlags") or ()) or _cont_unk_ok(row_s, req.get("openEntranceFlags") or ()))
            ):
                continue
            if not lf.get("map") or not lf.get("from") or not lf.get("to"):
                continue
            lw, a_np = rs.normalize(lf["map"], lf["from"])
            _, b_np = rs.normalize(lf["map"], lf["to"])
            if lw != world:
                continue
            ride_pts = None
            try:
                ride_pts = _cont_poly(_NAVMESH_ROOT.parents[3], row_s or lf, lf["from"], lf["to"], normalize=rs.normalize, map_a=lf["map"])
            except Exception:
                ride_pts = None
            if ride_pts and len(ride_pts) >= 2:
                cand_trs.append({"kind": "lift_a", "id": f"{lid_s}:a", "liftId": lid_s, "from": ride_pts[0], "to": ride_pts[-1], "points": ride_pts})
                cand_trs.append({"kind": "lift_b", "id": f"{lid_s}:b", "liftId": lid_s, "from": ride_pts[-1], "to": ride_pts[0], "points": ride_pts[::-1]})
            else:
                cand_trs.append({"kind": "lift_a", "id": f"{lid_s}:a", "liftId": lid_s, "from": a_np.tolist(), "to": b_np.tolist()})
                cand_trs.append({"kind": "lift_b", "id": f"{lid_s}:b", "liftId": lid_s, "from": b_np.tolist(), "to": a_np.tolist()})
        choices = []
        for tr in cand_trs:
            if tr.get("kind") not in ("lift_a", "lift_b"):
                continue
            tid = str(tr.get("id") or "")
            base_id = str(tr.get("liftId") or (tid.rsplit(":", 1)[0] if ":" in tid else tid))
            live = live_lifts.get(base_id, {})
            if live.get("state") == "locked":
                continue
            is_moving = live.get("dockState") == "moving" or live.get("state") == "moving"
            if not is_moving and low_snap:
                continue
            pts = tr.get("points") or [tr["from"], tr["to"]]
            _, fp = fp_map.get(base_id, (None, None))
            matched_idx = None
            for idx, (p0, p1) in enumerate(zip(pts, pts[1:])):
                dy = abs(float(p1[1]) - float(p0[1]))
                dh = math.hypot(float(p1[0]) - float(p0[0]), float(p1[2]) - float(p0[2]))
                if dy < 2.5 or dh > (1.5 if len(pts) > 2 else 8.5):
                    continue
                ylo, yhi = min(float(p0[1]), float(p1[1])), max(float(p0[1]), float(p1[1]))
                if is_moving:
                    if not (ylo - 0.8 <= float(start_w[1]) <= yhi + 0.8):
                        continue
                else:
                    if not (ylo + 1.5 <= float(start_w[1]) <= yhi - 1.5):
                        continue
                cx_m, cz_m = 0.5 * (float(p0[0]) + float(p1[0])), 0.5 * (float(p0[2]) + float(p1[2]))
                if _in_lift_footprint(start_w, cx_m, cz_m, fp, fallback_radius=3.5):
                    matched_idx = idx
                    break
            if matched_idx is None:
                continue
            landing = [float(v) for v in pts[-1]]
            s_mp, s_loc = _to_world_frame_req(world, landing)
            t_mp, t_loc = _to_world_frame_req(world, target_w)
            blk_tr = [*list(req.get("blockedTransitions") or ()), base_id, tid]
            if tr.get("transport"):
                blk_tr.append(str(tr["transport"]))
            tail = core_plan_fn(dict(req, map=s_mp, start=s_loc, targetMap=t_mp, target=t_loc, blockedTransitions=blk_tr))
            if not tail or tail.get("state") != "ready":
                continue
            trace = [[float(v) for v in start_w]] + [[float(v) for v in p] for p in pts[matched_idx + 1:]]
            actions = [
                {"id": f"{base_id or 'lift'}:shaft:{k}", "kind": tr["kind"], "from": u, "to": v, "source": base_id or "lift", "nonRule": False}
                for k, (u, v) in enumerate(zip(trace, trace[1:]))
                if math.dist(u, v) > 0.01
            ] + list(tail.get("actions") or ())
            combined = trace + list(tail["points"][1:])
            if len(combined) > 2048 or sum(1 for a in actions if a.get("kind") not in ("walk_gap", "entrance")) > 128:
                continue
            cost = sum(math.dist(u, v) for u, v in zip(combined, combined[1:]))
            cand = dict(
                tail,
                points=combined,
                actions=actions,
                liftShaftContinuation=base_id or "lift",
                operation=tr.get("operation") or tail.get("operation") or "正在乘坐升降机：到达停靠层后沿地面箭头继续前进。",
            )
            choices.append((cost, cand))
        if choices:
            return min(choices, key=lambda x: x[0])[1]

    return None


def _try_ernav_tower_lift(req: dict, world: str, start_w: list[float], target_w: list[float], core_plan_fn) -> dict | None:
    """ERNav-backed m34_10 Divine Tower of Limgrave scripted lift (mirrors tower_lift.py, plus descent for 34107090)."""
    import tower_lift as tl
    if world != tl.MAP:
        return None
    gid_tl = str(req.get("goalId") or "")
    if gid_tl == "stormveil.divine.pickup.34107090" and start_w[1] >= 330.0 and target_w[1] < 100.0:
        head_d = core_plan_fn(dict(req, map=world, start=start_w, targetMap=world, target=tl.HIGH))
        if not head_d or head_d.get("state") != "ready":
            return None
        tail_d = core_plan_fn(dict(req, map=world, start=tl.LOW, targetMap=world, target=target_w))
        if not tail_d or tail_d.get("state") != "ready":
            return None
        shaft_d = [head_d["points"][-1], tl.TOP, tl.BOTTOM, tl.LOW]
        pts_d = head_d["points"] + shaft_d[1:] + tail_d["points"][1:]
        acts_d = list(head_d.get("actions") or ()) + [
            {"id": f"{tl.LIFT}:down:{i}", "kind": "lift_a", "from": a, "to": b, "source": tl.LIFT, "nonRule": False}
            for i, (a, b) in enumerate(zip(shaft_d, shaft_d[1:]))
        ] + list(tail_d.get("actions") or ())
        out_d = dict(tail_d)
        out_d.update(points=pts_d, actions=acts_d, target=[float(v) for v in target_w], operation="乘坐神授塔升降平台下行返回底层桥廊。")
        return out_d
    if gid_tl not in ("stormveil.divine.tower", "stormveil.divine.restore") or target_w[1] < 330.0:
        return None
    if not (650.0 < start_w[0] < 945.0 and 440.0 < start_w[2] < 625.0):
        return None
    aboard = math.hypot(start_w[0] - tl.BOTTOM[0], start_w[2] - tl.BOTTOM[2]) < 6.0 and start_w[1] >= 49.0
    if start_w[1] >= 337.0 and not aboard:
        return None
    state = next((l.get("state", "unknown") for l in (req.get("lifts") or ()) if l.get("id") == tl.LIFT), "unknown")
    if state == "locked":
        return None
    if not aboard:
        head = core_plan_fn(dict(req, map=world, start=start_w, targetMap=world, target=tl.LOW))
        if not head or head.get("state") != "ready":
            return None
    else:
        head = {"state": "ready", "map": world, "points": [[float(v) for v in start_w]], "actions": [], "searchMs": 0.1}
    tail = core_plan_fn(dict(req, map=world, start=tl.HIGH, targetMap=world, target=target_w))
    if not tail or tail.get("state") != "ready":
        return None
    shaft_path = [[float(v) for v in start_w], tl.TOP, tl.HIGH] if aboard else [head["points"][-1], tl.BOTTOM, tl.TOP, tl.HIGH]
    pts = head["points"] + shaft_path[1:] + tail["points"][1:]
    acts = list(head.get("actions") or ()) + [
        {"id": f"{tl.LIFT}:{i}", "kind": "lift_b", "from": a, "to": b, "source": tl.LIFT, "nonRule": False}
        for i, (a, b) in enumerate(zip(shaft_path, shaft_path[1:]))
    ] + list(tail.get("actions") or ())
    out = dict(tail)
    base_op = "乘坐神授塔升降平台上行，悬空箭头表示电梯行程；停稳后沿出口箭头前往赐福，再沿楼梯到塔顶双指。不要跳井。"
    if not aboard and state != "b":
        base_op = "平台不在这层时，先按这层的呼叫机关，等平台停稳再上。" + base_op
    out.update(
        points=pts,
        actions=acts,
        target=[float(v) for v in target_w],
        operation=base_op,
    )
    return out


def _try_ernav_cross_map_transport(req: dict, world: str, start_w: list[float], target_w: list[float], core_plan_fn) -> dict | None:
    """ERNav-backed cross-map-transports.json (e.g. Ruin-Strewn Precipice -> Altus lift)."""
    doc = _jcached(_GUIDES_DIR / "cross-map-transports.json")
    flags = set(req.get("openEntranceFlags") or ())
    gid = str(req.get("goalId") or "")
    for row in (doc.get("transports") or ()):
        if gid not in (row.get("goalIds") or ()) or world not in (row.get("sourceMap"), row.get("destinationMap")):
            continue
        offset = np.asarray(row["offset"], dtype=np.float64)
        bottom = np.asarray(row["bottom"], dtype=np.float64)
        top = np.asarray(row["top"], dtype=np.float64)
        entry = np.asarray(row["entry"], dtype=np.float64)
        exit_pt = np.asarray(row["exit"], dtype=np.float64)
        source = world == row["sourceMap"]
        b, t, e, x = (bottom, top, entry, exit_pt) if source else (bottom + offset, top + offset, entry + offset, exit_pt + offset)
        near = math.hypot(start_w[0] - b[0], start_w[2] - b[2]) <= float(row["shaftRadius"]) and (b[1] - 0.5 <= start_w[1] <= t[1] + 0.5)
        if not source and not near:
            continue
        if row["requiredOpenFlag"] not in flags:
            return {"state": "travel_handoff", "map": world, "points": [], "operation": "先完成当前通路的头目目标，再从房间后方乘升降机。", "ernavAuthoritative": True}
        pos_fl, busy_fl = row["positionFlag"], row["busyFlag"]
        known = (pos_fl in flags or ("!" + pos_fl) in flags) and (busy_fl in flags or ("!" + busy_fl) in flags)
        state = "unknown" if not known else ("moving" if busy_fl in flags else ("a" if pos_fl in flags else "b"))
        aboard = near and (state == "moving" or start_w[1] > b[1] + 1.0)
        if source and not aboard:
            head = core_plan_fn(dict(req, map=world, start=start_w, targetMap=world, target=e.tolist()))
            if not head or head.get("state") != "ready":
                return None
        else:
            head = {"state": "ready", "map": world, "points": [[float(v) for v in start_w]], "actions": [], "searchMs": 0.1}
        trace = [head["points"][-1], b.tolist(), t.tolist(), x.tolist()] if not aboard else [[float(v) for v in start_w], t.tolist(), x.tolist()]
        pts = head["points"] + trace[1:]
        acts = list(head.get("actions") or ()) + [
            {"id": row["id"], "kind": "lift_b", "from": u, "to": v, "source": row["id"], "nonRule": False}
            for u, v in zip(trace, trace[1:])
        ]
        if not source:
            # Map world coordinate x back to tile-local if world == m60_00_00_00
            if world.startswith(("m60_", "m61_")):
                tx, tz = int((x[0] + 128.0) // 256.0), int((x[2] + 128.0) // 256.0)
                s_mp = f"{world[:3]}_{tx:02d}_{tz:02d}_00"
                s_loc = [float(x[0] - tx * 256.0), float(x[1]), float(x[2] - tz * 256.0)]
            else:
                s_mp, s_loc = world, x.tolist()
            tail = core_plan_fn(dict(req, map=s_mp, start=s_loc))
            if not tail or tail.get("state") != "ready":
                return None
            pts += tail["points"][1:]
            acts += list(tail.get("actions") or ())
            head = dict(tail, points=pts, actions=acts)
        _cm_op = row["instruction"] if (not source or aboard or state == "b") else ("平台不在这层时，先按这层的呼叫机关，等平台停稳再上。" + row["instruction"])
        head.update(
            state="ready",
            map=world,
            points=pts,
            actions=acts,
            target=x.tolist() if source else [float(v) for v in target_w],
            operation=_cm_op,
            transportStage="source" if source else "destination",
        )
        return head
    return None


def _to_world_frame_req(world: str, pt_w: list[float]) -> tuple[str, list[float]]:
    if world.startswith(("m60_", "m61_")):
        tx = int(math.floor((pt_w[0] + 128.0) / 256.0))
        tz = int(math.floor((pt_w[2] + 128.0) / 256.0))
        return f"{world[:3]}_{tx:02d}_{tz:02d}_00", [float(pt_w[0] - tx * 256.0), float(pt_w[1]), float(pt_w[2] - tz * 256.0)]
    return world, [float(v) for v in pt_w]


def _try_ernav_tactical(req: dict, world: str, start_w: list[float], target_w: list[float], core_plan_fn) -> dict | None:
    """ERNav-backed tactical-routes.json mandatory approach corridors."""
    doc = _jcached(_GUIDES_DIR / "tactical-routes.json")
    gid = str(req.get("goalId") or "")
    from tactical_routes import tactical_rule_matches
    rule = next((x for x in (doc.get("rules") or ()) if tactical_rule_matches(x,world,gid,start_w,target_w)),None)
    if rule is None:
        return None
    if _pt_in_box(start_w, rule["destinationRegion"]):
        dest_bnd = dict(rule["destinationBounds"], map=world)
        r = core_plan_fn(dict(req, bounds=dest_bnd))
        if r and r.get("state") == "ready":
            r["tacticalApproach"] = rule["id"]
            return r
        return None
    entry_w = [float(v) for v in rule["entry"]]
    recovery = bool(rule.get("allowOffRouteRecovery") and rule.get("approachBounds") and not _pt_in_box(start_w, rule["approachBounds"]))
    e_map, e_loc = _to_world_frame_req(world, entry_w)
    app_bnd = None if recovery else (dict(rule["approachBounds"], map=world) if rule.get("approachBounds") else None)
    head = core_plan_fn(dict(req, targetMap=e_map, target=e_loc, bounds=app_bnd))
    if not head or head.get("state") != "ready":
        return None
    dest_bnd = dict(rule["destinationBounds"], map=world)
    tail = core_plan_fn(dict(req, map=e_map, start=e_loc, bounds=dest_bnd))
    if not tail or tail.get("state") != "ready":
        return None
    pts = head["points"] + tail["points"][1:]
    acts = list(head.get("actions") or ()) + list(tail.get("actions") or ())
    if len(pts) > 2048 or len(acts) > 128:
        return None
    out = dict(tail)
    out.update(
        points=pts,
        actions=acts,
        tacticalApproach=rule["id"],
        mandatoryEntry=entry_w,
    )
    if recovery:
        out["tacticalRecovery"] = True
        out["operation"] = "已偏离避开巨弓的预定通路，先按箭头回到东侧接入点；留意沿途敌人。"
    return out


def _try_ernav_authored_terminal(req: dict, world: str, start_w: list[float], target_w: list[float], core_plan_fn) -> dict | None:
    """ERNav-backed authored-terminal-routes.json (off-mesh beams, tree roots, roof drops)."""
    import route_server as rs
    doc = _jcached(_GUIDES_DIR / "authored-terminal-routes.json")
    gid = str(req.get("goalId") or "")
    terminals = [
        t for t in (doc.get("routes") or ())
        if (t.get("map") == world or rs.same_siofra_frame(t.get("map", ""), world))
        and t.get("status") == "source_reviewed"
        and t.get("source")
        and math.dist(t["anchor"], t["landing"]) <= float(t.get("maxTerminalLength", 0)) <= rs.terminal_limit(t)
    ]
    if not terminals:
        return None

    terminal = next((t for t in terminals if t.get("goalId") == gid and math.dist(target_w, t["landing"]) < rs.TERMINAL_TARGET_TOLERANCE), None)
    if world.startswith(("m60_", "m61_")) and terminal and terminal.get("kind") == "walk_gap":
        import ernav_router as er
        tw_t = "m61" if world.startswith("m61_") else "m60"
        st_ow = er._load_overworld_static(tw_t)
        if st_ow is not None:
            tx_t = int(math.floor((float(target_w[0]) + 128.0) / 256.0))
            tz_t = int(math.floor((float(target_w[2]) + 128.0) / 256.0))
            bo_t = er._get_ow_block(f"t{tx_t}_{tz_t}", st_ow)
            if bo_t is not None:
                b_obj = bo_t[0]
                sch = getattr(b_obj, "schema", None) or ((getattr(b_obj, "B", None) or {}).get("schema") if hasattr(b_obj, "B") else None)
                if sch == "ernav-block-3":
                    terminal = None
    s_np = np.asarray(start_w, dtype=np.float64)
    start_on_mesh = _point_has_ernav_floor(world, start_w)

    # Grok same-component drop skip: if player already stands on the same walkable floor component as a drop landing, do not route back up to anchor
    if terminal and terminal.get("kind") in ("drop", "drop_move") and start_on_mesh and math.dist(start_w, terminal["landing"]) >= 1.5:
        walk_pol = {"mode": "local", "allowedTransitions": ["walk_gap"], "maxAutomaticDrop": 0.6}
        l_mp, l_loc = _to_world_frame_req(world, [float(v) for v in terminal["landing"]])
        a_mp, a_loc = _to_world_frame_req(world, [float(v) for v in terminal["anchor"]])
        same_as_land = core_plan_fn(dict(req, targetMap=l_mp, target=l_loc, policy=walk_pol, bounds=None, continuation=None))
        if same_as_land and same_as_land.get("state") == "ready":
            land_to_anc = core_plan_fn(dict(req, map=l_mp, start=l_loc, targetMap=a_mp, target=a_loc, policy=walk_pol, bounds=None, continuation=None))
            if not land_to_anc or land_to_anc.get("state") != "ready":
                terminal = None

    # Already on the beam or right at the terminal landing
    if terminal and (math.dist(start_w, terminal["landing"]) < 1.5 or rs.on_authored_beam(s_np, terminal)):
        trace = rs.terminal_trace(terminal, s_np)
        acts = rs.terminal_actions(terminal, trace)
        if 0.1 < math.dist(terminal["landing"], target_w) < rs.TERMINAL_TARGET_TOLERANCE:
            trace.append([float(v) for v in target_w])
            acts.append({"id": f"{terminal['id']}:to-target", "kind": "walk_gap", "from": list(terminal["landing"]), "to": [float(v) for v in target_w]})
        return {
            "state": "ready",
            "map": world,
            "target": [float(v) for v in target_w],
            "points": [[float(v) for v in p] for p in trace],
            "actions": acts,
            "operation": None,
            "searchMs": 0.2,
        }

    # Exit terminal (starting on beam / off-mesh root / elevated column landing)
    exit_term = next(
        (
            t for t in terminals
            if (rs.on_authored_beam(s_np, t) and math.dist(start_w, t["anchor"]) > 0.5)
            or (
                not start_on_mesh
                and math.dist(start_w, t["landing"]) < 1.5
                and 0.0 < float(t["landing"][1]) - float(t["anchor"][1]) <= 3.0
            )
        ),
        None,
    )
    if terminal is None and exit_term is None:
        return None

    eff_start_map, eff_start = (
        _to_world_frame_req(world, rs.terminal_exit_anchor(exit_term)) if exit_term else (req["map"], req["start"])
    )
    eff_tgt_map, eff_tgt = (
        _to_world_frame_req(world, terminal["anchor"]) if terminal else (req.get("targetMap") or req["map"], req["target"])
    )

    sub_req = dict(req, map=eff_start_map, start=eff_start, targetMap=eff_tgt_map, target=eff_tgt)
    r = core_plan_fn(sub_req)
    if not r or r.get("state") != "ready":
        return None

    pts = list(r["points"])
    acts = list(r.get("actions") or ())
    if exit_term:
        ex_trace = rs.terminal_exit_trace(exit_term, s_np)
        pts = [[float(v) for v in p] for p in ex_trace] + pts[1:]
        acts = rs.terminal_exit_actions(exit_term, ex_trace) + acts
    if terminal:
        t_trace = list(terminal.get("points") or [terminal["anchor"], terminal["landing"]])
        pts = pts + [[float(v) for v in p] for p in t_trace]
        acts = acts + rs.terminal_actions(terminal, t_trace)
        if 0.1 < math.dist(terminal["landing"], target_w) < rs.TERMINAL_TARGET_TOLERANCE:
            pts.append([float(v) for v in target_w])
            acts.append({"id": f"{terminal['id']}:to-target", "kind": "walk_gap", "from": list(terminal["landing"]), "to": [float(v) for v in target_w]})
        r["target"] = [float(v) for v in target_w]
    r["points"] = pts
    r["actions"] = acts
    return r


def _try_ernav_before_locked_gate(
    req: dict,
    world: str,
    start_w: list[float],
    target_w: list[float],
    result: dict | None,
    core_plan_fn,
) -> dict | None:
    """ERNav-native equivalent of door_operations.before_locked_gate (detour to operable side -> gateOperation)."""
    import route_server as rs
    from door_gates import crosses_door
    from door_contracts import runtime_error

    gid = str(req.get("goalId") or "")
    if not gid:
        return result

    already_ready = bool(result and result.get("state") == "ready")
    res_len = _polyline_len(result["points"]) if already_ready else float("inf")
    straight_lb = math.dist(start_w, target_w)
    is_ow_gate = world.startswith(("m60_", "m61_"))
    has_wg = False
    if already_ready and not is_ow_gate:
        has_wg = any(w.get("map") == world for w in ((_jcached(_GUIDES_DIR / "waygate-routes.json") or {}).get("routes") or ()))
    if already_ready and (
        res_len <= 55.0
        or (is_ow_gate and res_len <= 2.0 * straight_lb)
        or ((not is_ow_gate) and (not has_wg) and (res_len <= 1.95 * straight_lb or (res_len - straight_lb) <= 35.0))
    ):
        return result

    ops_doc = _jcached(_GUIDES_DIR / "door-operations.json")
    catalog = list(ops_doc.get("operations") or ())
    skipped = set(req.get("suppressedDoorOperations") or ())
    by_id = {x["doorId"]: x for x in catalog if x.get("doorId") and x.get("stepId") not in skipped}
    by_flag = {str(x["openFlag"]): x for x in by_id.values() if x.get("openFlag")}
    eop_doc = _jcached(_GUIDES_DIR / "entrance-operations.json")
    for eop in (eop_doc.get("operations") or ()):
        efl = str(eop.get("openFlag") or "")
        if efl and not eop.get("activeFlag") and gid in (eop.get("stepIds") or ()) and efl not in by_flag:
            synth_op = {
                "doorId": str(eop.get("id") or f"door:{efl}"),
                "stepId": str(eop.get("id") or f"navigation.door.{efl}"),
                "openFlag": efl,
                "map": eop["map"],
                "position": eop["position"],
                "instruction": eop.get("instruction", ""),
                "_isEntranceOp": True,
            }
            if synth_op["stepId"] not in skipped:
                by_id.setdefault(synth_op["doorId"], synth_op)
                by_flag[efl] = synth_op
    if not by_id and not by_flag:
        return result

    _, proj_doors = split_projected_doors(rs.project_doors(req, world, {}), req=req, world=world)
    pad_box = 95.0 if (already_ready and is_ow_gate) else 260.0
    lo_x, hi_x = min(start_w[0], target_w[0]) - pad_box, max(start_w[0], target_w[0]) + pad_box
    lo_z, hi_z = min(start_w[2], target_w[2]) - pad_box, max(start_w[2], target_w[2]) + pad_box

    def _match_op(d_row: dict) -> dict | None:
        op_m = by_id.get(d_row.get("id"))
        if op_m is None and d_row.get("openFlag"):
            op_m = by_flag.get(str(d_row["openFlag"]))
        return op_m

    closed_ops = [
        d for d in proj_doors
        if not d.get("staticBarrier")
        and _match_op(d) is not None
        and d.get("position")
        and lo_x <= d["position"][0] <= hi_x
        and lo_z <= d["position"][2] <= hi_z
    ]
    if not closed_ops:
        return result

    preview_ids_ops = {d["id"] for d in closed_ops if d.get("id")}
    preview_flags = {
        str(_match_op(d)["openFlag"])
        for d in proj_doors
        if not d.get("staticBarrier") and _match_op(d) and _match_op(d).get("openFlag")
    }
    preview = core_plan_fn(req, preview_open_door_ids=preview_ids_ops, preview_door_flags=preview_flags)
    if not preview or preview.get("state") != "ready":
        preview_ids_all = {d["id"] for d in proj_doors if not d.get("staticBarrier") and d.get("id")}
        if preview_ids_all != preview_ids_ops:
            preview = core_plan_fn(req, preview_open_door_ids=preview_ids_all, preview_door_flags=preview_flags)
    if not preview or preview.get("state") != "ready":
        return result

    prev_len = _polyline_len(preview["points"])
    if already_ready and (res_len <= 2.0 * prev_len or (res_len - prev_len) <= 35.0):
        return result

    candidates = []
    seen_cid = set()
    for a, b in zip(preview["points"], preview["points"][1:]):
        for d in closed_ops:
            did = d["id"]
            if did not in seen_cid and (crosses_door(a, b, d) or (d.get("bossFog") and crosses_door(b, a, d))):
                seen_cid.add(did)
                candidates.append(d)

    for d in candidates:
        _planner_checkpoint()
        op = _match_op(d)
        if op is None or op.get("stepId") == gid:
            continue
        if not op.get("_isEntranceOp") and runtime_error(_GUIDES_DIR, op):
            continue
        ow, op_pt_arr = rs.normalize(op["map"], op["position"])
        if ow != world and not rs.same_siofra_frame(ow, world):
            continue
        op_pt = op_pt_arr.tolist()
        t_mp, t_loc = _to_world_frame_req(world, op_pt)
        head_req = dict(req, goalId=op["stepId"], targetMap=t_mp, target=t_loc, bounds=None, continuation=None, _ownDoorFlag=op.get("openFlag"))
        head = core_plan_fn(head_req)
        if (not head or head.get("state") != "ready") and str(d.get("model") or "").startswith("AEG099_239") and d.get("position"):
            dc_x, _, dc_z = [float(v) for v in d["position"]]
            op_pt_m = [2.0 * dc_x - op_pt[0], op_pt[1], 2.0 * dc_z - op_pt[2]]
            tm_m, tl_m = _to_world_frame_req(world, op_pt_m)
            head = core_plan_fn(dict(head_req, targetMap=tm_m, target=tl_m))
        if not head or head.get("state") != "ready":
            continue
        head_len = _polyline_len(head["points"])
        if already_ready and head_len >= res_len:
            continue
        head_pids = _ridden_lift_pids(head.get("actions") or ())
        eff_doors = filter_doors_for_ridden_lifts(proj_doors, head_pids)
        n_h_seg = max(0, len(head["points"]) - 1)
        op_dfl_s = str(op.get("openFlag") or "")
        if any(
            not (op_dfl_s and hi_i == n_h_seg - 1 and math.dist(a, b) <= 1.05 and str(door.get("openFlag") or "") == op_dfl_s)
            and crosses_door(a, b, door)
            for hi_i, (a, b) in enumerate(zip(head["points"], head["points"][1:]))
            for door in eff_doors
        ):
            continue
        head["gateOperation"] = {
            "stepId": op["stepId"],
            "doorId": d["id"],
            "ownerGoal": gid,
            "openFlag": op["openFlag"],
            "instruction": op["instruction"],
        }
        head["operation"] = op["instruction"]
        head["target"] = [float(v) for v in op_pt]
        head["finalTarget"] = [float(v) for v in target_w]
        return head

    return result


_WARP_ENTRANCE_IDS = frozenset(("zy.p15.miyr-bell-to-cradle", "grandcloister.coffin-astel", "zy.p16.coffin-to-moat", "leyndell.isolated-tower-waygate"))


def _shift_route_by_offset(route_dict: dict, offset: list[float]) -> tuple[list[list[float]], list[dict], list[float]]:
    ox, oy, oz = float(offset[0]), float(offset[1]), float(offset[2])
    pts_s = [[round(float(p[0]) + ox, 4), round(float(p[1]) + oy, 4), round(float(p[2]) + oz, 4)] for p in (route_dict.get("points") or ())]
    acts_s = []
    for a in (route_dict.get("actions") or ()):
        ad = dict(a)
        if isinstance(ad.get("from"), list) and len(ad["from"]) == 3:
            ad["from"] = [round(float(ad["from"][0]) + ox, 4), round(float(ad["from"][1]) + oy, 4), round(float(ad["from"][2]) + oz, 4)]
        if isinstance(ad.get("to"), list) and len(ad["to"]) == 3:
            ad["to"] = [round(float(ad["to"][0]) + ox, 4), round(float(ad["to"][1]) + oy, 4), round(float(ad["to"][2]) + oz, 4)]
        acts_s.append(ad)
    rt = route_dict.get("target") or pts_s[-1]
    tgt_s = [round(float(rt[0]) + ox, 4), round(float(rt[1]) + oy, 4), round(float(rt[2]) + oz, 4)]
    return pts_s, acts_s, tgt_s


def _cap_stitched_points(points: list[list[float]], actions: list[dict], max_pts: int = 2048) -> list[list[float]]:
    if len(points) <= max_pts:
        return points
    protected = {0, len(points) - 1}
    for act in actions:
        af, at = act.get("from"), act.get("to")
        if af and at:
            for idx, p in enumerate(points):
                if math.dist(p, af) < 0.03 or math.dist(p, at) < 0.03:
                    protected.add(idx)
    if len(protected) >= max_pts:
        return points[:max_pts]
    walk_idx = [i for i in range(1, len(points) - 1) if i not in protected]
    budget = max_pts - len(protected)
    step = len(walk_idx) / float(budget)
    keep_w = {walk_idx[min(len(walk_idx) - 1, int(k * step))] for k in range(budget)}
    return [points[i] for i in sorted(protected | keep_w)]


def _try_ernav_rold_secret_upper_corridor(
    req: dict,
    world: str,
    start_w: list[float],
    tw: str,
    target_w: list[float],
    sub_plan_fn,
) -> dict | None:
    """Handle upper Rold Secret Medallion stone corridor (m60_49_53 y=1308..1310 -> m30_20_00_00, ticket 4b0aea4e)."""
    if world != "m60_00_00_00":
        return None
    if not (12512.0 <= start_w[0] <= 12536.0 and 1305.0 <= start_w[1] <= 1316.0 and 13518.0 <= start_w[2] <= 13582.0):
        return None
    is_m30_20 = tw == "m30_20_00_00"
    is_lower_rold_ent = (tw == "m60_00_00_00" and math.dist(target_w, [12523.92, 1070.52, 13528.64]) <= 8.0)
    if not (is_m30_20 or is_lower_rold_ent):
        return None

    # Stream-switch boundary recorded in trajectory-20261129-073208-6e70161a02a246de8c80f1ce11622fe2-0014.jsonl
    handoff_w = [12523.92, 1308.62, 13575.58]
    handoff_m30_20 = [-20.08, 1308.62, -248.42]
    offset_m30_20 = [12544.0, 0.0, 13824.0]

    d_cor = math.dist(start_w, handoff_w)
    n_seg = max(2, int(math.ceil(d_cor / 2.0)))
    leg1_pts = [
        [
            round(start_w[0] + (handoff_w[0] - start_w[0]) * k / n_seg, 4),
            round(start_w[1] + (handoff_w[1] - start_w[1]) * k / n_seg, 4),
            round(start_w[2] + (handoff_w[2] - start_w[2]) * k / n_seg, 4),
        ]
        for k in range(n_seg + 1)
    ]

    gid = str(req.get("goalId") or "")
    m30_20_target = list(target_w) if is_m30_20 else None
    if m30_20_target is None and gid:
        wmt_doc = _jcached(_GUIDES_DIR / "world-marker-targets.json")
        for wt in (wmt_doc.get("targets") or ()):
            if wt.get("stepId") == gid and wt.get("map") == "m30_20_00_00" and isinstance(wt.get("position"), list):
                m30_20_target = [float(v) for v in wt["position"]]
                break

    if m30_20_target is not None:
        leg2 = sub_plan_fn(
            dict(
                req,
                map="m30_20_00_00",
                start=handoff_m30_20,
                targetMap="m30_20_00_00",
                target=m30_20_target,
                targetKind="item" if req.get("targetKind") == "entrance" else req.get("targetKind"),
                bounds=None,
                continuation=None,
            )
        )
        if leg2 and leg2.get("state") == "ready" and leg2.get("points"):
            pts2_s, acts2_s, tgt2_s = _shift_route_by_offset(leg2, offset_m30_20)
            ent_act = {
                "id": "ernav.entrance.m30_20_00_00.rold_upper",
                "kind": "entrance",
                "from": leg1_pts[-1],
                "to": pts2_s[0],
                "source": "rold-upper-corridor",
                "ruleId": "ernav.cross_world.entrance",
                "nonRule": False,
            }
            comb_acts = [ent_act, *acts2_s]
            comb_pts = _cap_stitched_points(leg1_pts + pts2_s, comb_acts)
            out = {
                "state": "ready",
                "map": world,
                "target": tgt2_s,
                "finalTarget": list(target_w),
                "points": comb_pts,
                "actions": comb_acts,
                "operation": leg2.get("operation"),
            }
            if leg2.get("gateOperation"):
                out["gateOperation"] = leg2["gateOperation"]
            if leg2.get("waitingForLift"):
                out["waitingForLift"] = leg2["waitingForLift"]
            return out

    return {
        "state": "ready",
        "map": world,
        "target": list(leg1_pts[-1]),
        "finalTarget": list(target_w),
        "points": leg1_pts,
        "actions": [],
        "operation": "沿前方石砌走廊往北直行进入「通往圣树的密道」。",
    }


def _plan_ow_with_collar_fallback(req_ow: dict, world: str, mouth_w: list[float], sub_plan_fn) -> dict | None:
    """Plan to mouth_w on Overworld using single-pass in-memory entrance collar snapping."""
    m_mp, m_loc = _to_world_frame_req(world, mouth_w)
    direct = sub_plan_fn(dict(req_ow, targetMap=m_mp, target=m_loc, bounds=None, continuation=None, _snapEntranceCollar=True))
    if direct and direct.get("state") == "ready" and direct.get("points"):
        if not _is_dev_strict() and req_ow.get("_inCollarFallback"):
            pts_c = list(direct["points"])
            mw_r = [round(float(v), 4) for v in mouth_w]
            if math.dist(pts_c[-1], mw_r) > 0.05:
                acts_c = list(direct.get("actions") or ())
                acts_c.append({
                    "id": "ernav.entrance.collar",
                    "kind": "walk_gap",
                    "from": list(pts_c[-1]),
                    "to": mw_r,
                    "source": "dungeon-entrances-collar",
                    "ruleId": "ernav.cross_world.entrance",
                    "nonRule": False,
                })
                pts_c.append(mw_r)
                direct = dict(direct, points=pts_c, actions=acts_c, target=mw_r)
        return direct
    return None


def _try_ernav_cross_world_entrance(
    req: dict,
    world: str,
    start_w: list[float],
    tw: str,
    target_w: list[float],
    sub_plan_fn,
) -> dict | None:
    """Stitch cross-world routes across dungeon-entrances.json (OW<->Dungeon and Dungeon->Dungeon)."""
    import route_server as rs

    ents_raw = _jcached(_GUIDES_DIR / "dungeon-entrances.json")
    entrances = ents_raw if isinstance(ents_raw, list) else (ents_raw.get("entrances") or ())
    if not entrances:
        return None
    gid = str(req.get("goalId") or "")

    # Case 1: Overworld -> Dungeon
    if world.startswith(("m60_", "m61_")) and not tw.startswith(("m60_", "m61_")):
        cands = []
        for ent in entrances:
            int_mp_e = str(ent.get("interiorMap") or "")
            if not int_mp_e or ent.get("entryEnabled", True) is False:
                continue
            try:
                iw_e, _ = rs.normalize(int_mp_e, [0.0, 0.0, 0.0])
            except Exception:
                iw_e = int_mp_e
            if int_mp_e != tw and iw_e != tw:
                continue
            if ent.get("goalIds") and gid not in ent["goalIds"]:
                continue
            if not ent.get("map") or not isinstance(ent.get("position"), list):
                continue
            try:
                ew, mouth_np = rs.normalize(ent["map"], ent["position"])
            except Exception:
                continue
            if ew != world:
                continue
            if ent.get("targetMinY") is not None and target_w[1] < float(ent["targetMinY"]):
                continue
            mouth_w = mouth_np.tolist()
            cands.append((math.dist(start_w, mouth_w), mouth_w, ent))
        # Match the guide's goal-specific mouth before ranking by distance. A nearer
        # generic mouth can lead to a disconnected floor in the same streamed map.
        specific = [c for c in cands if c[2].get("goalIds")]
        if specific:
            cands = specific
        cands.sort(key=lambda x: x[0])
        entrance_only = None
        for approach_distance, mouth_w, ent in cands[:3]:
            _planner_checkpoint()
            if approach_distance <= 1e-5 and ent.get("transformRow") is not None and len(ent.get("interiorPosition") or ()) == 3:
                # The two positions coincide at a registered native mouth: no exterior walking segment exists.
                leg1 = {"state": "ready", "map": world, "points": [list(start_w)], "actions": []}
            else:
                mouth_req = dict(req, targetKind="entrance")
                leg1 = _plan_ow_with_collar_fallback(mouth_req, world, mouth_w, sub_plan_fn)
                end_error = math.dist(leg1["points"][-1], mouth_w) if leg1 and leg1.get("state")=="ready" and leg1.get("points") else math.inf
                if end_error > 0.05 and ent.get("transformRow") is not None and not req.get("_nativeMouthFallback"):
                    # The HUD's ordinary same-world entrance request can still resolve a streamed lip
                    # that the primary corridor rejects. Reuse its measured points; never draw a chord.
                    mouth_req.update(targetMap=ent["map"], target=ent["position"], bounds=None, continuation=None, _nativeMouthFallback=True)
                    recovered = rs.plan(mouth_req)
                    if recovered.get("state") == "ready" and recovered.get("map") == world and recovered.get("points") and not recovered.get("partialRoute") and math.dist(recovered["points"][-1], mouth_w) < end_error:
                        leg1 = recovered
            if not leg1 or leg1.get("state") != "ready" or not leg1.get("points"):
                continue
            if leg1.get("gateOperation") or leg1.get("waitingForLift"):
                leg1["finalTarget"] = list(target_w)
                return leg1
            int_pos = ent.get("interiorPosition")
            eid = str(ent.get("id") or "")
            is_warp_ent = eid in _WARP_ENTRANCE_IDS or bool(ent.get("warpCutscene"))
            if isinstance(int_pos, list) and len(int_pos) == 3 and not is_warp_ent:
                leg2 = sub_plan_fn(
                    dict(
                        req,
                        map=tw,
                        start=[float(v) for v in int_pos],
                        targetMap=tw,
                        target=list(target_w),
                        bounds=None,
                        continuation=None,
                        _snapStartCollar=True,
                    )
                )
                offset = [mouth_w[k] - float(int_pos[k]) for k in range(3)]
                # Match the existing 5 cm collar endpoint tolerance. A snapped lip several metres
                # from the interior leg is an approach waypoint, not a verified walk through space.
                joins_at_mouth = leg2 and leg2.get("points") and (ent.get("transformRow") is None or math.dist(
                    leg1["points"][-1], [float(leg2["points"][0][k]) + offset[k] for k in range(3)]
                ) <= 0.05)
                if leg2 and leg2.get("state") == "ready" and joins_at_mouth:
                    pts2_s, acts2_s, tgt2_s = _shift_route_by_offset(leg2, offset)
                    ent_act = {
                        "id": f"ernav.entrance.{tw}",
                        "kind": "entrance",
                        "from": list(leg1["points"][-1]),
                        "to": list(pts2_s[0]),
                        "source": "dungeon-entrances",
                        "ruleId": "ernav.cross_world.entrance",
                        "nonRule": False,
                    }
                    comb_acts = [*list(leg1.get("actions") or ()), ent_act, *acts2_s]
                    comb_pts = _cap_stitched_points(list(leg1["points"]) + pts2_s, comb_acts)
                    out = {
                        "state": "ready",
                        "map": world,
                        "target": tgt2_s,
                        "points": comb_pts,
                        "actions": comb_acts,
                        "operation": leg2.get("operation") or leg1.get("operation"),
                    }
                    if leg2.get("gateOperation"):
                        out["gateOperation"] = leg2["gateOperation"]
                        out["finalTarget"] = [round(target_w[k] + offset[k], 4) for k in range(3)]
                    if leg2.get("doorOperationTarget"):
                        out["doorOperationTarget"] = leg2["doorOperationTarget"]
                        out["finalTarget"] = [round(target_w[k] + offset[k], 4) for k in range(3)]
                    if leg2.get("waitingForLift"):
                        out["waitingForLift"] = leg2["waitingForLift"]
                    return out
                # P1 c4d9e8d1: When the goal IS the closed entrance door right at interiorPosition
                # (e.g. Belurat main gate mechanism.m20_00_00_00.main-door.20000542, 1.2m from door centre),
                # leg1 already reaches the exterior operable front of that closed door; leg2 fails inside
                # the dungeon (navmesh_disconnected / target_across_closed_door) because the door is still
                # closed. Return leg1 directly without partialRoute=True so OfflineNavigator.ParseReady
                # publishes it cleanly instead of throwing and crash-looping route_server.py.
                if (
                    req.get("targetKind") == "door_operation"
                    and math.dist(target_w, [float(v) for v in int_pos]) <= 2.5
                ):
                    out_door = dict(leg1)
                    out_door["target"] = list(leg1["points"][-1])
                    out_door["finalTarget"] = [round(target_w[k] + offset[k], 4) for k in range(3)]
                    if isinstance(leg2, dict) and isinstance(leg2.get("doorOperationTarget"), dict):
                        out_door["doorOperationTarget"] = leg2["doorOperationTarget"]
                    if (isinstance(leg2, dict) and leg2.get("operation")) or ent.get("instruction"):
                        out_door["operation"] = (leg2.get("operation") if isinstance(leg2, dict) else None) or ent.get("instruction")
                    out_door.pop("partialRoute", None)
                    return out_door
            # Entrance without interiorPosition (portal / chest / lift cutscene spot): guide to entrance spot
            out_spot = dict(leg1)
            out_spot["target"] = list(leg1["points"][-1])
            out_spot["finalTarget"] = list(target_w)
            if ent.get("instruction") and not out_spot.get("operation"):
                out_spot["operation"] = ent["instruction"]
            if isinstance(int_pos, list) and len(int_pos) == 3 and not is_warp_ent:
                out_spot["partialRoute"] = True
                if entrance_only is None:
                    entrance_only = out_spot
                continue
            return out_spot
        if entrance_only is not None:
            return entrance_only

    # Case 2: Dungeon -> Overworld (STRICT: ONLY when exitEnabled is True and interiorPosition + evidence exist!)
    if not world.startswith(("m60_", "m61_")) and tw.startswith(("m60_", "m61_")):
        cands_ex = []
        for ent in entrances:
            int_mp_x = str(ent.get("interiorMap") or "")
            if not int_mp_x or ent.get("exitEnabled") is False:
                continue
            try:
                iw_x, _ = rs.normalize(int_mp_x, [0.0, 0.0, 0.0])
            except Exception:
                iw_x = int_mp_x
            if int_mp_x != world and iw_x != world:
                continue
            int_pos = ent.get("interiorPosition")
            eid = str(ent.get("id") or "")
            is_warp_ex = eid in _WARP_ENTRANCE_IDS or bool(ent.get("warpCutscene"))
            if is_warp_ex:
                ex_gids = set(ent.get("exitGoalIds") or ent.get("goalIds") or ())
                if ex_gids and gid not in ex_gids:
                    continue
                if not (isinstance(int_pos, list) and len(int_pos) == 3 and ent.get("evidence")):
                    continue
            elif not (isinstance(int_pos, list) and len(int_pos) == 3 and ent.get("evidence")):
                continue
            try:
                ew, mouth_np = rs.normalize(ent["map"], ent["position"])
            except Exception:
                continue
            if ew != tw:
                continue
            mouth_w = mouth_np.tolist()
            cands_ex.append((math.dist(start_w, int_pos) + math.dist(mouth_w, target_w), [float(v) for v in int_pos], mouth_w, ent, is_warp_ex))
        cands_ex.sort(key=lambda x: x[0])
        for _, int_pos, mouth_w, ent, is_warp_ex in cands_ex[:2]:
            _planner_checkpoint()
            leg1 = sub_plan_fn(dict(req, map=world, start=list(start_w), targetMap=world, target=int_pos, bounds=None, continuation=None, _snapEntranceCollar=True))
            if not leg1 or leg1.get("state") != "ready" or not leg1.get("points"):
                continue
            if is_warp_ex or leg1.get("gateOperation") or leg1.get("waitingForLift"):
                out_spot = dict(leg1)
                out_spot["target"] = list(leg1["points"][-1])
                out_spot["finalTarget"] = list(target_w)
                if is_warp_ex and ent.get("instruction") and not out_spot.get("operation"):
                    out_spot["operation"] = ent["instruction"]
                return out_spot
            m_mp, m_loc = _to_world_frame_req(tw, mouth_w)
            t_mp, t_loc = _to_world_frame_req(tw, target_w)
            leg2 = sub_plan_fn(dict(req, map=m_mp, start=m_loc, targetMap=t_mp, target=t_loc, bounds=None, continuation=None, _snapStartCollar=True))
            if not leg2 or leg2.get("state") != "ready" or not leg2.get("points"):
                continue
            offset = [int_pos[k] - mouth_w[k] for k in range(3)]
            pts2_s, acts2_s, tgt2_s = _shift_route_by_offset(leg2, offset)
            ent_act = {
                "id": f"ernav.exit.{world}",
                "kind": "entrance",
                "from": list(leg1["points"][-1]),
                "to": list(pts2_s[0]),
                "source": "dungeon-entrances",
                "ruleId": "ernav.cross_world.entrance",
                "nonRule": False,
            }
            comb_acts = [*list(leg1.get("actions") or ()), ent_act, *acts2_s]
            comb_pts = _cap_stitched_points(list(leg1["points"]) + pts2_s, comb_acts)
            out = {
                "state": "ready",
                "map": world,
                "target": tgt2_s,
                "points": comb_pts,
                "actions": comb_acts,
                "operation": leg1.get("operation") or leg2.get("operation"),
            }
            if leg2.get("gateOperation"):
                out["gateOperation"] = leg2["gateOperation"]
                out["finalTarget"] = [round(target_w[k] + offset[k], 4) for k in range(3)]
            if leg2.get("waitingForLift"):
                out["waitingForLift"] = leg2["waitingForLift"]
            return out

    # Case 3: Dungeon <-> Dungeon via dungeon-entrances.json (stitched entry OR exit with interiorPosition, plus warp spot fallback)
    if not world.startswith(("m60_", "m61_")) and not tw.startswith(("m60_", "m61_")):
        dd_cands = []
        dd_spot_cands = []
        for ent in entrances:
            eid = str(ent.get("id") or "")
            int_pos = ent.get("interiorPosition")
            has_int_pos = isinstance(int_pos, list) and len(int_pos) == 3
            if ent.get("map") == world and ent.get("interiorMap") == tw and ent.get("entryEnabled", True) is not False:
                if ent.get("goalIds") and gid not in ent["goalIds"]:
                    continue
                pos_e = ent.get("position")
                if not (isinstance(pos_e, list) and len(pos_e) == 3):
                    continue
                if has_int_pos and eid not in _WARP_ENTRANCE_IDS and not ent.get("warpCutscene"):
                    dd_cands.append((pos_e, int_pos, f"ernav.entrance.{tw}", ent))
                elif eid in _WARP_ENTRANCE_IDS or bool(ent.get("warpCutscene")):
                    dd_spot_cands.append((pos_e, ent))
            elif ent.get("interiorMap") == world and ent.get("map") == tw and ent.get("exitEnabled") is True and has_int_pos:
                ex_gids_dd = ent.get("exitGoalIds")
                if ex_gids_dd and gid not in ex_gids_dd:
                    continue
                pos_dst = ent.get("exteriorExitPosition") or ent.get("position")
                if not (isinstance(pos_dst, list) and len(pos_dst) == 3):
                    continue
                if eid not in _WARP_ENTRANCE_IDS and not ent.get("warpCutscene"):
                    dd_cands.append((int_pos, pos_dst, f"ernav.exit.{world}", ent))
                else:
                    dd_spot_cands.append((int_pos, ent))
        for pos_src, pos_dst, act_id_dd, ent_dd in dd_cands:
            leg1 = sub_plan_fn(dict(req, map=world, start=list(start_w), targetMap=world, target=[float(v) for v in pos_src], bounds=None, continuation=None, _snapEntranceCollar=True))
            if not leg1 or leg1.get("state") != "ready" or not leg1.get("points"):
                continue
            leg2 = sub_plan_fn(dict(req, map=tw, start=[float(v) for v in pos_dst], targetMap=tw, target=list(target_w), bounds=None, continuation=None, _snapStartCollar=True))
            if leg2 and leg2.get("state") == "ready" and leg2.get("points"):
                offset = [0.0, 0.0, 0.0] if (ent_dd.get("sharedFrame") or rs.same_siofra_frame(world, tw)) else [float(pos_src[k]) - float(pos_dst[k]) for k in range(3)]
                pts2_s, acts2_s, tgt2_s = _shift_route_by_offset(leg2, offset)
                ent_act = {
                    "id": act_id_dd,
                    "kind": "entrance",
                    "from": list(leg1["points"][-1]),
                    "to": list(pts2_s[0]),
                    "source": "dungeon-entrances",
                    "ruleId": "ernav.cross_world.entrance",
                    "nonRule": False,
                }
                comb_acts = [*list(leg1.get("actions") or ()), ent_act, *acts2_s]
                comb_pts = _cap_stitched_points(list(leg1["points"]) + pts2_s, comb_acts)
                out_dd = {
                    "state": "ready",
                    "map": world,
                    "target": tgt2_s,
                    "points": comb_pts,
                    "actions": comb_acts,
                    "operation": leg2.get("operation") or leg1.get("operation"),
                }
                if leg2.get("doorOperationTarget"):
                    out_dd["doorOperationTarget"] = leg2["doorOperationTarget"]
                    out_dd["finalTarget"] = [round(target_w[k] + offset[k], 4) for k in range(3)]
                return out_dd
        for pos_src, ent in dd_spot_cands:
            leg1 = sub_plan_fn(dict(req, map=world, start=list(start_w), targetMap=world, target=[float(v) for v in pos_src], bounds=None, continuation=None, _snapEntranceCollar=True))
            if leg1 and leg1.get("state") == "ready" and leg1.get("points"):
                out_spot = dict(leg1)
                out_spot["target"] = list(leg1["points"][-1])
                out_spot["finalTarget"] = list(target_w)
                if ent.get("instruction") and not out_spot.get("operation"):
                    out_spot["operation"] = ent["instruction"]
                return out_spot

    # Case 4: Cross-world GuideAccessStages (visit-plans.json stages, e.g. Deeproot coffin m12_02 -> m12_03) & cross-world pickup-approaches
    if gid:
        vp_doc = _jcached(_GUIDES_DIR / "visit-plans.json")
        req_map_raw = str(req.get("map") or world)
        for st_row in (vp_doc.get("stages") or ()):
            if gid not in (st_row.get("stepIds") or ()):
                continue
            allow_m = st_row.get("allowedMaps") or ()
            allow_p = st_row.get("allowedMapPrefixes") or ()
            if req_map_raw not in allow_m and world not in allow_m and not any(req_map_raw.startswith(px) for px in allow_p):
                continue
            ent_pt = st_row.get("entry") or {}
            if not ent_pt.get("map") or not isinstance(ent_pt.get("position"), list):
                continue
            ew_st, epos_np = rs.normalize(ent_pt["map"], ent_pt["position"])
            if ew_st != world and not rs.same_siofra_frame(ew_st, world):
                continue
            e_mp_s, e_loc_s = _to_world_frame_req(world, epos_np.tolist())
            leg_st = sub_plan_fn(dict(req, targetMap=e_mp_s, target=e_loc_s, bounds=None, continuation=None))
            if leg_st and leg_st.get("state") == "ready" and leg_st.get("points"):
                out_st = dict(leg_st)
                out_st["target"] = epos_np.tolist()
                out_st["finalTarget"] = list(target_w)
                return out_st

        pa_doc = _jcached(_GUIDES_DIR / "pickup-approaches.json")
        for pa_row in (pa_doc.get("records") or ()):
            if pa_row.get("stepId") != gid or not pa_row.get("targetMap") or not isinstance(pa_row.get("position"), list):
                continue
            aw_pa, apos_np = rs.normalize(pa_row["targetMap"], pa_row["position"])
            if aw_pa != world and not rs.same_siofra_frame(aw_pa, world):
                continue
            a_mp_p, a_loc_p = _to_world_frame_req(world, apos_np.tolist())
            leg_pa = sub_plan_fn(dict(req, targetMap=a_mp_p, target=a_loc_p, bounds=None, continuation=None))
            if leg_pa and leg_pa.get("state") == "ready" and leg_pa.get("points"):
                out_pa = dict(leg_pa)
                out_pa["target"] = apos_np.tolist()
                out_pa["finalTarget"] = list(target_w)
                if pa_row.get("instruction") and not out_pa.get("operation"):
                    out_pa["operation"] = pa_row["instruction"]
                return out_pa

    # Case 5: Native cross-map elevators from lift-links.json (InitializeCommonEvent 90005500 where fromMap != toMap)
    ll_doc = _jcached(_GUIDES_DIR / "lift-links.json")
    open_fl_cw = {str(x) for x in (req.get("openEntranceFlags") or ())}
    import ernav_router as _er_cw
    cands_ll = []
    for ll_row in (ll_doc.get("links") or ()):
        if ll_row.get("stateOnly"):
            continue
        fm_l = str(ll_row.get("fromMap") or "")
        tm_l = str(ll_row.get("toMap") or "")
        fp_l = ll_row.get("fromPosition") or ll_row.get("from")
        tp_l = ll_row.get("toPosition") or ll_row.get("to")
        if not fm_l or not tm_l or fm_l == tm_l or not fp_l or not tp_l:
            continue
        ufl_l = str(ll_row.get("unlockFlag") or "0").strip()
        if ufl_l and ufl_l != "0" and ufl_l not in open_fl_cw:
            continue
        try:
            wa_l, pa_np = rs.normalize(fm_l, fp_l)
            wb_l, pb_np = rs.normalize(tm_l, tp_l)
        except Exception:
            continue
        pa_l_w, pb_l_w = pa_np.tolist(), pb_np.tolist()
        if (wa_l == world or _er_cw._same_dungeon_frame(wa_l, world)) and (wb_l == tw or _er_cw._same_dungeon_frame(wb_l, tw)):
            cands_ll.append((math.dist(start_w, pa_l_w) + math.dist(pb_l_w, target_w), pa_l_w, pb_l_w, ll_row))
        elif (wb_l == world or _er_cw._same_dungeon_frame(wb_l, world)) and (wa_l == tw or _er_cw._same_dungeon_frame(wa_l, tw)):
            cands_ll.append((math.dist(start_w, pb_l_w) + math.dist(pa_l_w, target_w), pb_l_w, pa_l_w, ll_row))
    cands_ll.sort(key=lambda x: x[0])
    for _, src_lw, dst_lw, ll_row in cands_ll[:2]:
        _planner_checkpoint()
        if world.startswith(("m60_", "m61_")):
            leg1_l = _plan_ow_with_collar_fallback(req, world, src_lw, sub_plan_fn)
        else:
            s_mp_l, s_loc_l = _to_world_frame_req(world, src_lw)
            leg1_l = sub_plan_fn(dict(req, targetMap=s_mp_l, target=s_loc_l, bounds=None, continuation=None, _snapEntranceCollar=True))
        if not leg1_l or leg1_l.get("state") != "ready" or not leg1_l.get("points"):
            continue
        out_ll = dict(leg1_l)
        out_ll["target"] = list(leg1_l["points"][-1])
        out_ll["finalTarget"] = list(target_w)
        if not out_ll.get("operation"):
            out_ll["operation"] = "按地面箭头前往升降机开关处，呼叫并乘坐升降机前往目标区域。"
        return out_ll

    return None


def _has_nearby_cross_world_entrance(
    req: dict,
    world: str,
    start_w: list[float],
    tw: str,
    target_w: list[float],
    max_mouth_m: float = WALK_FIRST_MAX_M,
) -> bool:
    """Return True when overworld -> dungeon has an enabled walk-through entrance within max_mouth_m."""
    if not (world.startswith(("m60_", "m61_")) and not tw.startswith(("m60_", "m61_"))):
        return False
    import route_server as rs
    ents_raw = _jcached(_GUIDES_DIR / "dungeon-entrances.json")
    entrances = ents_raw if isinstance(ents_raw, list) else (ents_raw.get("entrances") or ())
    if not entrances:
        return False
    gid = str(req.get("goalId") or "")
    for ent in entrances:
        int_mp_e = str(ent.get("interiorMap") or "")
        if not int_mp_e or ent.get("entryEnabled", True) is False:
            continue
        eid = str(ent.get("id") or "")
        if eid in _WARP_ENTRANCE_IDS or bool(ent.get("warpCutscene")):
            continue
        int_pos = ent.get("interiorPosition")
        if not (isinstance(int_pos, list) and len(int_pos) == 3):
            continue
        try:
            iw_e, _ = rs.normalize(int_mp_e, [0.0, 0.0, 0.0])
        except Exception:
            iw_e = int_mp_e
        if int_mp_e != tw and iw_e != tw:
            continue
        if ent.get("goalIds") and gid not in ent["goalIds"]:
            continue
        if not ent.get("map") or not isinstance(ent.get("position"), list):
            continue
        try:
            ew, mouth_np = rs.normalize(ent["map"], ent["position"])
        except Exception:
            continue
        if ew != world:
            continue
        if ent.get("targetMinY") is not None and target_w[1] < float(ent["targetMinY"]):
            continue
        mouth_w = mouth_np.tolist()
        if math.hypot(float(start_w[0]) - float(mouth_w[0]), float(start_w[2]) - float(mouth_w[2])) <= max_mouth_m:
            return True
    return False


def _try_ernav_eager_travel_handoff(req: dict, world: str, start_w: list[float], tw: str, target_w: list[float]) -> dict | None:
    """ERNav-native eager travel-handoffs.json evaluation (exact mirror of route_server.plan_once lines 561-603)."""
    import route_server as rs
    gid = str(req.get("goalId") or "")
    if not gid:
        return None
    hdoc = _jcached(_GUIDES_DIR / "travel-handoffs.json")
    handoffs = hdoc.get("handoffs") or ()
    if not handoffs:
        return None
    open_flags = set(req.get("openEntranceFlags") or ())
    completed = set(req.get("completedHandoffs") or ())
    no_warp = rs._no_map_warp_active(req)

    def _is_warp(h: dict) -> bool:
        return str(h.get("id") or "").startswith(("grace.", "marker.", "agy.handoff."))

    arrived = any(
        _is_warp(h)
        and gid in (h.get("goalIds") or ())
        and not (h.get("requiredOpenFlag") and h["requiredOpenFlag"] not in open_flags)
        and rs.in_box_frame(world, h["arrivalRegion"]["map"])
        and _pt_in_box(start_w, h["arrivalRegion"])
        for h in handoffs
        if h.get("arrivalRegion")
    )
    for handoff in handoffs:
        if gid not in (handoff.get("goalIds") or ()):
            continue
        if no_warp and _is_warp(handoff):
            continue
        if arrived and _is_warp(handoff):
            continue
        if handoff.get("afterDisconnectOnly"):
            continue
        if handoff.get("id") in completed:
            continue
        src_reg = handoff.get("fromRegion")
        if src_reg:
            if world != src_reg.get("map") or not _pt_in_box(start_w, src_reg):
                continue
        if handoff.get("requiredOpenFlag") and handoff["requiredOpenFlag"] not in open_flags:
            continue
        if any(fl not in open_flags for fl in (handoff.get("requiredOpenFlags") or ())):
            continue
        arr_maps = handoff.get("arrivalMaps") or ()
        if world in arr_maps or str(req.get("map") or "") in arr_maps:
            continue
        if handoff.get("id") == "grace.goal.native.pickup.11057100.73450" and world == "m60_00_00_00":
            if 11750.0 <= float(start_w[0]) <= 12350.0 and 920.0 <= float(start_w[1]) <= 1080.0 and 12750.0 <= float(start_w[2]) <= 13350.0:
                continue
        box = handoff.get("arrivalRegion") or {}
        if not rs.in_box_frame(world, box.get("map", "")) or not _pt_in_box(start_w, box):
            one_way = bool(src_reg and (handoff.get("oneWayExit") or {}).get("linkId") and (handoff.get("oneWayExit") or {}).get("evidence"))
            exit_warp = (
                req.get("targetKind") == "exit"
                and world in ((handoff.get("exitWarp") or {}).get("maps") or ())
                and bool((handoff.get("exitWarp") or {}).get("evidence"))
            )
            near_ok = bool((handoff.get("walkRadiusExempt") or {}).get("evidence"))
            if (
                not one_way
                and not exit_warp
                and not near_ok
                and world == tw
                and math.hypot(float(start_w[0]) - float(target_w[0]), float(start_w[2]) - float(target_w[2])) <= rs.HANDOFF_WALK_RADIUS
            ):
                continue
            op = rs.handoff_instruction(handoff, req)
            reply: dict = {"state": "travel_handoff", "map": world, "points": [], "operation": op}
            hg = rs._handoff_grace(handoff, op)
            if hg:
                reply["handoffGrace"] = hg
            reply["handoffId"] = str(handoff.get("id") or "")
            # R178 (tickets 115705/141819/160520/191016/192139): grace warps are optional for the player; a walking
            # route is tried first when in the same coordinate world unless the handoff is a one-way / exit warp.
            # R204 (ticket 20261205-154454-20927242): also allow walking first for overworld -> dungeon goals when
            # an enabled dungeon-entrances.json mouth is within WALK_FIRST_MAX_M (grace warp stays optionalHandoff).
            _no_walk_override = bool(
                handoff.get("oneWayExit") or handoff.get("exitWarp") or req.get("targetKind") == "exit"
            )
            _handoff_id = str(handoff.get("id") or "")
            _cross_walk_ok = (
                not _no_walk_override
                and not near_ok
                and not _handoff_id.startswith("marker.")
                and _has_nearby_cross_world_entrance(req, world, start_w, tw, target_w)
            )
            reply["_walkFirstAllowed"] = (world == tw and not _no_walk_override) or _cross_walk_ok
            return reply
    return None


def plan_with_ernav_stages(
    req: dict,
    core_plan_fn,
    *,
    engine_tag: str,
    ernav_region: str | None,
    authoritative_failures: bool = False,
    fail_state_fn=None,
) -> dict | None:
    """Full ERNav stage orchestrator: wraps core_plan_fn with all production mechanism state machines."""
    import route_server as rs
    from reviewed_action_blocks import apply as apply_reviewed_action_blocks
    from moving_passages import load as load_moving_passages

    t0 = time.monotonic()
    map_id = str(req.get("map") or "").strip()
    tmap = str(req.get("targetMap") or map_id).strip()
    world, start_np = rs.normalize(map_id, req["start"])
    tw, target_np = rs.normalize(tmap, req["target"])
    start_w = start_np.tolist()
    target_w = target_np.tolist()
    ernav_meta: dict = {"engine": engine_tag}
    if ernav_region:
        ernav_meta["region"] = ernav_region

    def _stamp(r: dict | None, *, authoritative: bool = False) -> dict | None:
        if r is None:
            return None
        r.setdefault("ernav", dict(ernav_meta))
        r.setdefault("searchMs", round((time.monotonic() - t0) * 1000.0, 2))
        if r.get("state") == "ready":
            r.setdefault("engine", engine_tag)
            if ernav_region:
                r.setdefault("ernavRegion", ernav_region)
            r.setdefault("graphSources", compute_graph_sources(r.get("map") or world))
            try:
                from link_provenance import annotate as annotate_provenance
                annotate_provenance(r)
                for a in r.get("actions") or ():
                    if str(a.get("id") or "").startswith("ernav."):
                        a["nonRule"] = False
            except Exception:
                pass
        if authoritative or authoritative_failures:
            r["ernavAuthoritative"] = True
        if not req.get("_crossWorldLeg"):
            from nav_i18n import localize_reply
            localize_reply(r, lang=req.get("lang"))
        return r

    def _fail_reply(state_code: str, *, extra: dict | None = None) -> dict | None:
        if not authoritative_failures:
            return None
        out_f: dict = {
            "state": state_code,
            "points": [],
            "map": world,
            "target": [float(v) for v in target_w],
            "automaticTraversalLinks": 0,
        }
        if extra:
            out_f.update(extra)
        if (
            state_code in ("navmesh_disconnected", "different_coordinate_world")
            and req.get("bounds") is None
            and not req.get("_crossWorldLeg")
        ):
            gh = rs._grace_handoff_after_disconnect(req, out_f)
            if gh is not None:
                gh.setdefault("map", world)
                return _stamp(gh, authoritative=True)
        return _stamp(out_f, authoritative=True)

    if (req.get("policy") or {}).get("mode", "local") != "local":
        return _fail_reply("visit_navigation_unreleased")

    def _sub_plan(sub_req: dict) -> dict:
        sr = dict(
            sub_req,
            _skipIndoorTransports=True,
            _platformApproachLeg=True,
            _movingLiftLeg=True,
            _exitLeg=True,
            _linkedLiftLeg=True,
            _crossWorldLeg=True,
        )
        res = plan_with_ernav_stages(sr, core_plan_fn, engine_tag=engine_tag, ernav_region=ernav_region, authoritative_failures=False, fail_state_fn=fail_state_fn)
        if res is not None:
            return res
        fcode = fail_state_fn() if callable(fail_state_fn) else "navmesh_disconnected"
        return {"state": fcode or "navmesh_disconnected", "points": [], "map": world}

    # 0. Native carriage patrols (5 moving treasure carriages on m60 Overworld; skipped when liveTarget=True)
    if not req.get("liveTarget") and not req.get("_carriageSubplan") and not req.get("_skipIndoorTransports"):
        from carriage_patrols import plan_carriage_patrol
        car_res = plan_carriage_patrol(req, _sub_plan)
        if car_res is not None:
            return _stamp(car_res, authoritative=True)

    # 1. Indoor transports (e.g. cave boss return-to-entrance light)
    if not req.get("_skipIndoorTransports"):
        from indoor_transports import route as route_indoor_transport
        it_res = route_indoor_transport(req, _NAVMESH_ROOT, _sub_plan)
        if it_res is not None:
            if it_res.get("state") in ("ready", "travel_handoff") or authoritative_failures:
                return _stamp(it_res, authoritative=True)

    # 2. Platform approaches
    if not req.get("_platformApproachLeg"):
        from platform_approaches import route as route_platform_approach
        pa_res = route_platform_approach(req, _NAVMESH_ROOT, _sub_plan)
        if pa_res is not None and (pa_res.get("state") == "ready" or authoritative_failures):
            return _stamp(pa_res, authoritative=True)

    # 3. Moving lift / manual pillar continuation
    if not req.get("_movingLiftLeg"):
        from lift_traces import moving_route
        mv_res = moving_route(req, _NAVMESH_ROOT, _sub_plan, rs.normalize)
        if mv_res is not None and mv_res.get("state") == "ready":
            return _stamp(mv_res, authoritative=True)

    # 4. Cave walking exit (interior -> mouth -> exterior stitched in interior frame)
    if not req.get("_exitLeg") and req.get("targetKind") == "exit":
        from legacy_exits import route as route_legacy_exit
        ex_res = route_legacy_exit(req, _NAVMESH_ROOT, _sub_plan, rs.normalize)
        if ex_res is not None and (ex_res.get("state") in ("ready", "travel_handoff") or authoritative_failures):
            return _stamp(ex_res, authoritative=True)

    # 5. Source-bound cross-map linked lifts (e.g. Academy Crystal Cave -> Terra Magica tower)
    if not req.get("_linkedLiftLeg"):
        from linked_lifts import route as route_linked_lift
        ll_res = route_linked_lift(req, _NAVMESH_ROOT, _sub_plan, rs.normalize)
        if ll_res is not None:
            if ll_res.get("state") in ("ready", "mechanism_state_unknown") or authoritative_failures:
                return _stamp(ll_res, authoritative=True)

    req_eff = apply_reviewed_action_blocks(_NAVMESH_ROOT, dict(req), world)

    # 5a0. Active-source waygate stage (R213 ticket 20261206-154523-3ce07b27):
    # If the player is already inside an authored waygate's sourceBounds (e.g. respawned at Four Belfries
    # after dying on Farum Azula's isolated island m13_00), route directly on the ground into the waygate
    # instead of returning a text-only travel_handoff! Outside sourceBounds, 5a travel-handoff still runs.
    gid = str(req_eff.get("goalId") or "")
    original_target = list(target_w)
    import ernav_router as _er_wg
    wg_doc = _jcached(_GUIDES_DIR / "waygate-routes.json")
    open_flags = set(req_eff.get("openEntranceFlags") or ())
    matched_gates = []
    for gate in (wg_doc.get("gates") or ()):
        g_mp = str(gate.get("map") or "")
        dest_b = gate.get("destinationBounds") or {}
        dest_mp = str(dest_b.get("map") or gate.get("destinationMap") or g_mp)
        dest_ok = (dest_mp == tw or _er_wg._same_dungeon_frame(dest_mp, tw) or (not dest_b.get("map") and world == tw)) and _pt_in_box(target_w, dest_b)
        if (
            (g_mp == world or _er_wg._same_dungeon_frame(g_mp, world))
            and gid in (gate.get("goalIds") or ())
            and _pt_in_box(start_w, gate.get("sourceBounds"))
            and not (gate.get("excludeSourceBounds") and _pt_in_box(start_w, gate.get("excludeSourceBounds")))
            and dest_ok
        ):
            matched_gates.append(gate)
    if matched_gates:
        matched_gates.sort(key=lambda g_it: math.dist(start_w, [float(v) for v in g_it["entry"]]))
        for gate in matched_gates:
            if gate.get("requiredOpenFlag") and gate["requiredOpenFlag"] not in open_flags:
                return _stamp(
                    {
                        "state": "travel_handoff",
                        "map": world,
                        "points": [],
                        "operation": gate.get("closedInstruction", "传送门尚未开放，先完成本步骤之前的剧情。"),
                    },
                    authoritative=True,
                )
            entry_w = [float(v) for v in gate["entry"]]
            e_mp, e_loc = _to_world_frame_req(world, entry_w)
            wg_res = core_plan_fn(dict(req_eff, targetMap=e_mp, target=e_loc, continuation=None, bounds=None))
            if (wg_res is None or wg_res.get("state") != "ready") and world.startswith(("m60_", "m61_")):
                wg_res = _plan_ow_with_collar_fallback(req_eff, world, entry_w, lambda sr: core_plan_fn(sr))
            if wg_res and wg_res.get("state") == "ready":
                wg_res["target"] = list(wg_res["points"][-1]) if math.dist(wg_res["points"][-1], entry_w) > 1.98 else entry_w
                wg_res["finalTarget"] = original_target
                wg_res["operation"] = gate.get("instruction")
                wg_res["waygate"] = gate["id"]
                if gate.get("arrival") is not None:
                    wg_res["transportDestination"] = gate["arrival"]
                return _stamp(wg_res, authoritative=True)
        f_st_wg = fail_state_fn() if fail_state_fn else "navmesh_disconnected"
        return _fail_reply(f_st_wg)

    # 5a. Eager travel-handoffs.json (evaluated before cross-world rejection, matching route_server.plan_once lines 561-603)
    if not req_eff.get("_skipEagerHandoff"):
        th_res = _try_ernav_eager_travel_handoff(req_eff, world, start_w, tw, target_w)
        if th_res is not None:
            walk_ok = th_res.pop("_walkFirstAllowed", False)
            if walk_ok:
                # R178: walking first; the authored grace warp becomes an optional hint when the player can walk there.
                walk = plan_with_ernav_stages(
                    dict(req_eff, _skipEagerHandoff=True),
                    core_plan_fn,
                    engine_tag=engine_tag,
                    ernav_region=ernav_region,
                    authoritative_failures=False,
                    fail_state_fn=fail_state_fn,
                )
                if (
                    walk is not None
                    and walk.get("state") == "ready"
                    and not walk.get("partialRoute")
                    and len(walk.get("points") or ()) >= 2
                ):
                    pts_w = walk["points"]
                    walk_len = sum(math.dist(pts_w[i], pts_w[i + 1]) for i in range(len(pts_w) - 1))
                    if walk_len <= WALK_FIRST_MAX_M:
                        walk["optionalHandoff"] = {
                            "id": th_res.get("handoffId"),
                            "operation": th_res.get("operation"),
                            "handoffGrace": th_res.get("handoffGrace"),
                            "walkMeters": round(walk_len, 1),
                        }
                        return _stamp(walk, authoritative=True)
            return _stamp(th_res, authoritative=True)

    # 5b. Upper Rold Secret Medallion stone corridor -> m30_20_00_00 (ticket 4b0aea4e)
    if not req.get("_crossWorldLeg"):
        rold_res = _try_ernav_rold_secret_upper_corridor(req_eff, world, start_w, tw, target_w, _sub_plan)
        if rold_res is not None:
            return _stamp(finalize_stage_operations(rold_res, req_eff, start_w), authoritative=True)

    # 5c. Cross-map lift transports (evaluated BEFORE cross-world rejection so cross-world lifts work!)
    cm_pre = _try_ernav_cross_map_transport(req_eff, world, start_w, target_w, core_plan_fn)
    if cm_pre is not None:
        return _stamp(cm_pre, authoritative=True)

    # 6. Cross-world entrance stitching (OW <-> Dungeon, Dungeon -> Dungeon, GuideAccessStages, cross-world approaches)
    if world != tw and not rs.same_siofra_frame(world, tw):
        if not req.get("_crossWorldLeg"):
            cw_res = _try_ernav_cross_world_entrance(req_eff, world, start_w, tw, target_w, _sub_plan)
            if cw_res is not None:
                return _stamp(
                    finalize_stage_operations(cw_res, req_eff, start_w),
                    authoritative=bool(cw_res.get("gateOperation") or cw_res.get("doorOperationTarget") or cw_res.get("waitingForLift") or authoritative_failures),
                )
        return _fail_reply("different_coordinate_world")

    # 8. Own door operation (door-operations.json when goalId == op.stepId)
    own_operation = None
    if gid:
        ops_doc = _jcached(_GUIDES_DIR / "door-operations.json")
        for op in (ops_doc.get("operations") or ()):
            if op.get("stepId") != gid:
                continue
            from door_contracts import runtime_error as door_runtime_error
            cerr = door_runtime_error(_GUIDES_DIR, op)
            if cerr:
                return _stamp(
                    {
                        "state": "door_operation_unavailable",
                        "points": [],
                        "map": world,
                        "target": original_target,
                        "reason": cerr,
                        "operation": "开门类别或可操作侧配置不一致，停止错误引导；不能把到达门边当作可以开门。",
                    },
                    authoritative=True,
                )
            _, proj_doors = split_projected_doors(rs.project_doors(req_eff, world, {}), req=req_eff, world=world)
            op_fl_own = str(op.get("openFlag") or "")
            if not any(d.get("id") == op.get("doorId") or (op_fl_own and str(d.get("openFlag") or "") == op_fl_own) for d in proj_doors):
                continue
            ow_op, pt_op = rs.normalize(op["map"], op["position"])
            if ow_op != world and not rs.same_siofra_frame(ow_op, world):
                continue
            own_operation = op
            target_w = pt_op.tolist()
            t_mp_o, t_loc_o = _to_world_frame_req(world, target_w)
            req_eff = dict(req_eff, targetMap=t_mp_o, target=t_loc_o, _ownDoorFlag=op.get("openFlag"))
            break
        if own_operation is None:
            eops_doc = _jcached(_GUIDES_DIR / "entrance-operations.json")
            for eop in (eops_doc.get("operations") or ()):
                e_fl = str(eop.get("openFlag") or "")
                if gid != eop.get("stepId") and not (e_fl and gid == f"navigation.door.{e_fl}"):
                    continue
                if not eop.get("map") or not isinstance(eop.get("position"), list):
                    continue
                ow_eo, pt_eo = rs.normalize(eop["map"], eop["position"])
                if ow_eo != world and not rs.same_siofra_frame(ow_eo, world):
                    continue
                own_operation = {
                    "doorId": eop.get("id") or f"door:{e_fl}",
                    "openFlag": e_fl,
                    "stepId": gid,
                    "instruction": eop.get("instruction"),
                }
                target_w = pt_eo.tolist()
                t_mp_eo, t_loc_eo = _to_world_frame_req(world, target_w)
                req_eff = dict(req_eff, targetMap=t_mp_eo, target=t_loc_eo, _ownDoorFlag=e_fl)
                break

    moving_rows = load_moving_passages(_NAVMESH_ROOT, req_eff, world)

    def _attach_own_op(r_obj: dict) -> dict:
        if own_operation is not None and not r_obj.get("waitingForMovingPassage") and not r_obj.get("gateOperation"):
            r_obj["doorOperationTarget"] = {
                "doorId": own_operation["doorId"],
                "openFlag": own_operation.get("openFlag"),
                "stepId": own_operation["stepId"],
            }
            r_obj["target"] = [float(v) for v in target_w]
            r_obj["finalTarget"] = original_target
            if not r_obj.get("operation"):
                r_obj["operation"] = own_operation.get("instruction")
        return r_obj

    if own_operation is not None and not _is_dev_strict():
        from recorded_approaches import route as recorded_route
        walked = recorded_route(req_eff, _NAVMESH_ROOT, core_plan_fn)
        if walked is not None and walked.get('state') == 'ready':
            return _stamp(finalize_stage_operations(_attach_own_op(walked), req_eff, start_w), authoritative=True)

    # 9. Cross-map transport / Divine Tower lift / Moving passages / Authored passages / Tactical / Authored terminals
    used_terminal = False
    if own_operation is None:
        cm_res = _try_ernav_cross_map_transport(req_eff, world, start_w, target_w, core_plan_fn)
        if cm_res is not None:
            return _stamp(cm_res, authoritative=True)

        tl_res = _try_ernav_tower_lift(req_eff, world, start_w, target_w, core_plan_fn)
        if tl_res is not None:
            return _stamp(tl_res, authoritative=True)

    mp_cont = _try_ernav_moving_continuation(req_eff, world, start_w, target_w, moving_rows, core_plan_fn)
    if mp_cont is not None:
        if mp_cont.get("state") != "ready":
            return _stamp(mp_cont, authoritative=True)
        return _stamp(finalize_stage_operations(_attach_own_op(mp_cont), req_eff, start_w), authoritative=True)

    ap_cont = _try_ernav_authored_passage_continuation(req_eff, world, start_w, target_w, core_plan_fn)
    if ap_cont is not None:
        return _stamp(finalize_stage_operations(_attach_own_op(ap_cont), req_eff, start_w), authoritative=True)

    tac_res = _try_ernav_tactical(req_eff, world, start_w, target_w, core_plan_fn)
    if tac_res is not None:
        return _stamp(finalize_stage_operations(_attach_own_op(tac_res), req_eff, start_w))

    if own_operation is None and not _is_dev_strict():
        atr_res = _try_ernav_authored_terminal(req_eff, world, start_w, target_w, core_plan_fn)
        if atr_res is not None:
            return _stamp(finalize_stage_operations(atr_res, req_eff, start_w))

    # 10. Core ERNav corridor / overworld search
    res = core_plan_fn(req_eff)
    # 10a. Shared-frame one-way dungeon entrance fallback (e.g. Ashen Capital manhole m11_05 -> m35_00 for 35007030)
    if (
        (res is None or res.get("state") != "ready")
        and str(req_eff.get("map") or "") != str(req_eff.get("targetMap") or "")
        and not world.startswith(("m60_", "m61_"))
        and not req.get("_crossWorldLeg")
    ):
        cw_sf = _try_ernav_cross_world_entrance(
            req_eff,
            str(req_eff.get("map")),
            [float(v) for v in req_eff["start"]],
            str(req_eff.get("targetMap")),
            [float(v) for v in req_eff["target"]],
            _sub_plan,
        )
        if cw_sf is not None and cw_sf.get("state") == "ready":
            res = cw_sf
    # 10b. Fell Twins post-boss dimension return in m34_14_00_00 (34140850 dark pocket Y=-373.5 -> real bridge Y=+26.5 for 73450)
    if (
        (res is None or res.get("state") != "ready")
        and world == "m34_14_00_00"
        and tw == "m34_14_00_00"
        and start_w[1] < -340.0
        and target_w[1] > -40.0
        and "34140850" in open_flags
    ):
        real_bridge_s = [float(start_w[0]), float(start_w[1]) + 400.0, float(start_w[2])]
        ft_tail = core_plan_fn(dict(req_eff, start=real_bridge_s))
        if ft_tail is not None and ft_tail.get("state") == "ready" and ft_tail.get("points"):
            ft_act = {
                "id": "ernav.transport.m34_14.fell-twins-return",
                "kind": "entrance",
                "from": [float(v) for v in start_w],
                "to": list(ft_tail["points"][0]),
                "source": "emevd:34140850",
                "nonRule": False,
            }
            ft_tail["points"] = [[float(v) for v in start_w], *ft_tail["points"]]
            ft_tail["actions"] = [ft_act, *list(ft_tail.get("actions") or ())]
            res = ft_tail
    if (
        res is None
        and own_operation is None
        and world == tw
        and world.startswith(("m60_", "m61_"))
        and req_eff.get("targetKind") == "entrance"
        and not req_eff.get("_inCollarFallback")
    ):
        res = _plan_ow_with_collar_fallback(dict(req_eff, _inCollarFallback=True), world, target_w, lambda sr: core_plan_fn(sr))

    # 11. Mid-ride cyclic / elevator shaft / midlink-rejoin continuation if start was off-mesh
    if res is None:
        res = _try_ernav_cyclic_or_shaft_continuation(req_eff, world, start_w, target_w, core_plan_fn)
    if res is None and not req_eff.get("liveTarget") and not req_eff.get("_inMidlinkRejoin"):
        req_rejoin = dict(
            req_eff,
            blockedTransitions=[x for x in (req_eff.get("blockedTransitions") or ()) if isinstance(x, str)],
        )
        rejoined = _try_ernav_midlink_rejoin(req_rejoin, world, start_w, target_w, _sub_plan)
        if rejoined is not None and rejoined.get("state") == "ready":
            res = rejoined

    # 12. Continuation tail leg if requested
    cont = req_eff.get("continuation")
    if res is not None and res.get("state") == "ready" and cont:
        cw, cp = rs.normalize(cont["map"], cont["position"])
        if cw != world:
            return _fail_reply("continuation_world_mismatch")
        c_mp, c_loc = _to_world_frame_req(world, cp.tolist())
        s_mp, s_loc = _to_world_frame_req(world, target_w)
        tail_c = core_plan_fn(dict(req_eff, map=s_mp, start=s_loc, targetMap=c_mp, target=c_loc, continuation=None))
        if not tail_c or tail_c.get("state") != "ready":
            t_fail = fail_state_fn() if fail_state_fn else "navmesh_disconnected"
            return _fail_reply(f"continuation_{t_fail}")
        comb_pts = res["points"] + tail_c["points"][1:]
        comb_acts = list(res.get("actions") or ()) + list(tail_c.get("actions") or ())
        if len(comb_pts) > 2048 or len(comb_acts) > 128:
            return _fail_reply("route_too_long")
        res["points"] = comb_pts
        res["actions"] = comb_acts
        res["target"] = cp.tolist()

    # 13. Closed moving-passage stage & closed-door detour to operable side (before_closed_passage + before_locked_gate)
    if not cont and not used_terminal and not req_eff.get("_indoorProbe"):
        res = _try_ernav_before_closed_passage(req_eff, world, start_w, target_w, res, moving_rows, core_plan_fn)
        if res is not None and res.get("state") != "ready":
            return _stamp(res, authoritative=True)
        res = _try_ernav_before_locked_gate(req_eff, world, start_w, target_w, res, core_plan_fn)

    if res is None or res.get("state") != "ready":
        if res is not None and res.get("state") != "ready":
            return _stamp(res, authoritative=True)
        f_code = fail_state_fn() if fail_state_fn else "navmesh_disconnected"
        return _fail_reply(f_code)

    if own_operation is not None:
        if res.get("waitingForMovingPassage") or res.get("gateOperation"):
            res["finalTarget"] = original_target
        else:
            _attach_own_op(res)
    elif res.get("_liveSnapped"):
        ls_pt = res.pop("_liveSnapped")
        res["target"] = [float(v) for v in ls_pt]
        res["finalTarget"] = original_target

    crossed_ef = bool(res.pop("_crossedEntryFog", False))
    res = finalize_stage_operations(res, req_eff, start_w, crossed_entry_fog=crossed_ef)
    return _stamp(
        res,
        authoritative=bool(
            res.get("gateOperation")
            or res.get("waitingForLift")
            or res.get("waitingForMovingPassage")
            or res.get("doorOperationTarget")
            or authoritative_failures
        ),
    )
