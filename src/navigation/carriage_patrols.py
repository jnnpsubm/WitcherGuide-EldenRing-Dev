"""Deterministic MSB-unpacked patrol-to-terminal routing for moving treasure carriages.

Addresses tickets 20261127-113946-8a86e986 & 20261127-114119-2a197da3:
Instead of jumping the navigation target back and forth on transient ChrSet load states,
routes from the player's current position onto the carriage's unpacked MSB patrol road
(joining at spawnWorld when approaching from outside the corridor, or smoothly ahead on
the patrol polyline when already marching along the corridor) and appends the carriage's
complete patrol polyline all the way to its permanent terminal stop (terminalWorld).
"""
import json
import math
import pathlib

_NAV_DIR = pathlib.Path(__file__).resolve().parent
_PATROL_FILE = _NAV_DIR.parent / "data" / "guides" / "carriage-patrol-routes.json"
_CACHE = None
_CACHE_SIG = None


def _normalize_m60(mid, p):
    pts = [float(p[0]), float(p[1]), float(p[2])]
    if mid.startswith(("m60_", "m61_")):
        a, x, z, l = map(int, mid[1:].split("_"))
        l = (l & 15) if l >= 16 else l
        scale = 2 ** l
        pts[0] += (x + 0.5) * scale * 256.0 - 128.0
        pts[2] += (z + 0.5) * scale * 256.0 - 128.0
        return f"m{a}_00_00_00", pts
    return mid, pts


def _world_to_local(mid, w):
    _, origin = _normalize_m60(mid, [0.0, 0.0, 0.0])
    return [round(float(w[0]) - origin[0], 3), round(float(w[1]), 3), round(float(w[2]) - origin[2], 3)]


def load_carriage_patrols(path=None):
    global _CACHE, _CACHE_SIG
    fp = pathlib.Path(path) if path is not None else _PATROL_FILE
    if not fp.is_file():
        return {}
    st = fp.stat()
    sig = (str(fp), st.st_mtime_ns, st.st_size)
    if _CACHE is not None and _CACHE_SIG == sig:
        return _CACHE
    doc = json.loads(fp.read_text(encoding="utf-8"))
    by_step = {}
    for row in doc.get("routes") or ():
        sid = str(row.get("stepId") or "").strip()
        poly = row.get("polylineWorld") or []
        if sid and len(poly) >= 2:
            by_step[sid] = row
    _CACHE = by_step
    _CACHE_SIG = sig
    return by_step


def _cap_points(points, actions, max_pts=2000):
    if len(points) <= max_pts:
        return points
    protected = {0, len(points) - 1}
    for act in actions or ():
        af, at = act.get("from"), act.get("to")
        if not af or not at:
            continue
        for idx, p in enumerate(points):
            if math.dist(p, af) < 0.05 or math.dist(p, at) < 0.05:
                protected.add(idx)
    walk_indices = [i for i in range(1, len(points) - 1) if i not in protected]
    budget = max(0, max_pts - len(protected))
    if budget == 0 or not walk_indices:
        keep_walk = set()
    else:
        step = len(walk_indices) / float(budget)
        keep_walk = {walk_indices[min(len(walk_indices) - 1, int(k * step))] for k in range(budget)}
    keep = sorted(protected | keep_walk)
    return [points[i] for i in keep]


def plan_carriage_patrol(req, plan_leg_fn, *, catalog_path=None):
    """Plan approach + unpacked carriage patrol polyline to terminalWorld.

    plan_leg_fn(sub_req) should return a standard route_server result dict.
    Returns None if req is not a carriage patrol goal or if planning should defer.
    """
    if not isinstance(req, dict) or req.get("liveTarget") or req.get("_carriageSubplan"):
        return None
    gid = str(req.get("goalId") or "").strip()
    if not gid:
        return None
    specs = load_carriage_patrols(catalog_path)
    spec = specs.get(gid)
    if spec is None:
        return None

    map_id = str(req.get("map") or "").strip()
    tmap = str(req.get("targetMap") or map_id).strip()
    start = req.get("start")
    target = req.get("target")
    if (
        not map_id
        or not isinstance(start, (list, tuple)) or len(start) != 3
        or not isinstance(target, (list, tuple)) or len(target) != 3
    ):
        return None
    try:
        world, start_w = _normalize_m60(map_id, start)
        tw, target_w = _normalize_m60(tmap, target)
    except Exception:
        return None
    if world != spec["world"] or tw != spec["world"]:
        return None

    poly = spec["polylineWorld"]
    term_w = spec["terminalWorld"]
    spawn_w = spec.get("spawnWorld") or poly[0]
    if math.dist(target_w, term_w) > 6.0 and math.dist(target_w, spawn_w) > 6.0:
        return None

    op_hint = (
        "地面导航已按解包巡逻点完整绘制「前往马车路线 → 马车行进路径直至终点停车处」；"
        "沿箭头前进途中遇到马车即可直接拦截开箱，若马车已走远则继续沿线追至终点开启后方宝箱。"
    )

    if math.dist(start_w, term_w) <= 3.0:
        end_term = target_w if math.dist(term_w, target_w) <= 6.0 else term_w
        pts = [[round(float(v), 3) for v in start_w], [round(float(v), 3) for v in end_term]]
        is_off = str(req.get("ernavMode") or "").strip().lower() == "off"
        return {
            "state": "ready",
            "map": world,
            "target": [round(float(v), 3) for v in end_term],
            "points": pts,
            "actions": [],
            "searchMs": 0.5,
            "engine": "legacy" if is_off else "ernav_overworld_primary",
            "operation": "已抵达巡逻马车终点停车处；若马车尚未到达，可沿原导航线迎面拦截或在此稍候开启后方宝箱。",
        }

    # Locate closest point on the unpacked carriage patrol polyline
    idx_near = min(
        range(len(poly)),
        key=lambda i: math.hypot(poly[i][0] - start_w[0], poly[i][2] - start_w[2]) + 2.0 * abs(poly[i][1] - start_w[1]),
    )
    d_near_h = math.hypot(poly[idx_near][0] - start_w[0], poly[idx_near][2] - start_w[2])
    d_near_y = abs(poly[idx_near][1] - start_w[1])

    candidates = []
    if d_near_h <= 45.0 and d_near_y <= 6.5:
        # Player is already on or alongside the carriage patrol road surface: join smoothly ahead without backtracking to spawn!
        join_idx = min(len(poly) - 1, idx_near + 2)
        candidates.append(join_idx)
        if join_idx != 0:
            candidates.append(0)
    else:
        # Approaching from outside the corridor: route to carriage spawn P[0] first so the full patrol road is drawn!
        candidates.append(0)
        if idx_near > 0:
            candidates.append(idx_near)

    spec_map = spec["map"]
    last_non_ready = None
    for join_idx in candidates:
        join_w = poly[join_idx]
        join_local = _world_to_local(spec_map, join_w)
        sub_req = dict(req)
        sub_req["_carriageSubplan"] = True
        sub_req["goalId"] = gid + ".patrol_entry"
        sub_req["targetMap"] = spec_map
        sub_req["target"] = join_local
        sub_req["bounds"] = None
        sub_req["continuation"] = None
        res = plan_leg_fn(sub_req)
        if not isinstance(res, dict):
            continue
        if res.get("state") != "ready":
            last_non_ready = res
            continue
        head_pts = list(res.get("points") or [])
        if not head_pts:
            continue
        tail_pts = poly[join_idx + 1 :]
        combined = [[round(float(v), 3) for v in p] for p in head_pts]
        for tp in tail_pts:
            p_clean = [round(float(v), 3) for v in tp]
            if math.dist(combined[-1], p_clean) >= 0.15:
                combined.append(p_clean)
        # R225 (Ticket ext-20261209-175005-f697e4d6): If logical target sits at spawnWorld (>6m from terminalWorld),
        # never append a cross-country skyward segment from terminalWorld back to target_w; terminate cleanly at terminalWorld.
        end_clean = [round(float(v), 3) for v in (target_w if math.dist(combined[-1], target_w) <= 6.0 else term_w)]
        if math.dist(combined[-1], end_clean) >= 0.02:
            combined.append(end_clean)
        actions = list(res.get("actions") or [])
        combined = _cap_points(combined, actions, max_pts=2000)
        out = dict(res)
        out["target"] = end_clean
        out["points"] = combined
        out["operation"] = op_hint
        total_len = round(sum(math.dist(u, v) for u, v in zip(combined, combined[1:])), 3)
        if isinstance(out.get("ernavMetrics"), dict):
            em = dict(out["ernavMetrics"])
            em["polylineMeters"] = total_len
            em["endError"] = round(math.dist(combined[-1], end_clean), 4)
            em["carriageJoinIndex"] = join_idx
            out["ernavMetrics"] = em
        return out

    return last_non_ready
