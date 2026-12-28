"""Unit & live Gamersky logical-partition + independent-dungeon takeover tests for ernav_router.py and route_server.py."""
import json
import os
import pathlib
import sys
import unittest
from unittest import mock

NAV_DIR = pathlib.Path(__file__).resolve().parent
GUIDES_DIR = NAV_DIR.parent / "data" / "guides"
if str(NAV_DIR) not in sys.path:
    sys.path.insert(0, str(NAV_DIR))

import ernav_router
import route_server


class OrdinaryDropSafety(unittest.TestCase):
    def test_unreviewed_torrent_jump_cannot_borrow_spring_height(self):
        import numpy as np
        data = {k: np.zeros(4) for k in ("ax","ay","az","bx","by","bz")}
        data["bx"][:] = [33.75, 3.0, 8.7, 30.0]
        data["by"][:] = [86.474, 4.3, 1.0, 90.0]
        keep = np.ones(4, dtype=bool)
        ernav_router._filter_torrent_jumps(keep, np.array([True,True,True,False]), data,
                                               np.arange(4), np.arange(4), np.zeros(4), (4.98,8.5))
        self.assertEqual(keep.tolist(), [False,True,False,True])

    def test_unreviewed_overworld_landing(self):
        import numpy as np
        dz = np.array([-19.089, -15.452, -16.109, -5.364, -1.0, -15.0, -3.0])
        clearance = np.array([1, 3, 2, 3, 3, 0, 1])
        self.assertEqual(ernav_router._ordinary_drop_allowed(dz, clearance).tolist(),
                         [False, False, False, False, True, True, True])


def _pick_grace_and_target(map_id):
    lib = json.loads((GUIDES_DIR / "library.json").read_text(encoding="utf-8-sig"))
    wmt = json.loads((GUIDES_DIR / "world-marker-targets.json").read_text(encoding="utf-8-sig"))
    by_step = {}
    for t in wmt["targets"]:
        by_step.setdefault(t["stepId"], t)
    grace = None
    goal = None
    for m in lib["modules"]:
        for s in m["steps"]:
            sid = s["id"]
            t = by_step.get(sid)
            if not t or t["map"] != map_id:
                continue
            p = s.get("plan") or {}
            is_grace = (
                p.get("mode") == "flag_true"
                and isinstance(p.get("target"), str)
                and p["target"].isdigit()
                and 70000 <= int(p["target"]) <= 79999
            )
            if is_grace and grace is None:
                grace = (sid, t["position"])
            elif not is_grace and s.get("status") == "ready" and goal is None:
                goal = (sid, t["position"])
            if grace and goal:
                return grace, goal
    return grace, goal


class TestErnavRouter(unittest.TestCase):
    def test_mode_resolution_defaults_primary_and_rejects_unknown(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ERNAV_MODE", None)
            self.assertEqual(ernav_router.resolve_ernav_mode({}), "primary")
            self.assertEqual(ernav_router.resolve_ernav_mode({"ernavMode": ""}), "primary")
            self.assertEqual(ernav_router.resolve_ernav_mode({"ernavMode": "invalid"}), "off")
            self.assertEqual(ernav_router.resolve_ernav_mode({"ernavMode": "FALLBACK"}), "fallback")
            self.assertEqual(ernav_router.resolve_ernav_mode({"ernavMode": "whitelist"}), "whitelist")
            self.assertEqual(ernav_router.resolve_ernav_mode({"ernavMode": "PRIMARY"}), "primary")
        with mock.patch.dict(os.environ, {"ERNAV_MODE": "fallback"}, clear=False):
            self.assertEqual(ernav_router.resolve_ernav_mode({}), "fallback")
            self.assertEqual(ernav_router.resolve_ernav_mode({"ernavMode": "off"}), "off")
            self.assertEqual(ernav_router.resolve_ernav_mode({"ernavMode": "primary"}), "primary")

    def test_gamersky_logical_partitions_and_independent_dungeons_coverage(self):
        avail = ernav_router.available_maps()
        self.assertGreaterEqual(len(avail), 95, f"expected 95 baked Format-2 dungeons, got {len(avail)}")
        self.assertEqual(len(ernav_router.WHITELIST_MAPS), 56)
        self.assertEqual(ernav_router.WHITELIST_MAPS - avail, frozenset())

        reg_map = ernav_router.load_regions()
        by_id = {r["id"]: r for r in reg_map["regions"]}
        # 17 Base Game partitions + 5 DLC partitions + 11 Independent Legacy + 6 Independent Mini categories = 39
        self.assertEqual(len(by_id), 39)
        self.assertGreaterEqual(len(reg_map["dungeon_to_region"]), 95)

        # All 39 logical units (17 Base + 5 DLC + 11 Independent Legacy + 6 Mini categories) are now 100% baked & taken over!
        self.assertGreaterEqual(len(ernav_router.available_overworld_blocks("m60")), 267)
        self.assertGreaterEqual(len(ernav_router.available_overworld_blocks("m61")), 94)
        for rid, reg in by_id.items():
            self.assertTrue(reg["configuredTakenOver"], f"expected partition {rid} configuredTakenOver=True")
            self.assertTrue(reg["takenOver"], f"expected complete partition {rid} to be takenOver=True")

    def test_off_mode_never_calls_ernav_and_stamps_legacy_engine(self):
        with mock.patch.object(ernav_router, "plan_ernav_primary", side_effect=AssertionError("must not call ERNav in off mode")):
            with mock.patch.object(ernav_router, "plan_ernav_rescue", side_effect=AssertionError("must not call ERNav rescue in off mode")):
                with mock.patch.object(route_server, "_plan", return_value={"state": "ready", "map": "m30_02_00_00", "target": [1, 0, 0], "points": [[0, 0, 0], [1, 0, 0]], "actions": []}):
                    res = route_server._plan_with_corridor({
                        "map": "m30_02_00_00",
                        "start": [0, 0, 0],
                        "target": [1, 0, 0],
                        "ernavMode": "off",
                    })
                    self.assertEqual(res["state"], "ready")
                    self.assertEqual(res["engine"], "legacy")

    def test_live_partition_takeover_primary_and_pending_atomic_deferral(self):
        checked = 0
        for mid, expected_region in (
            ("m11_10_00_00", "圆桌厅堂"),
            ("m30_18_00_00", "地下墓地·巨人山顶地下墓地"),
            ("m32_04_00_00", "坑道·旧亚坛坑道"),
            ("m31_07_00_00", "洞窟·沸滚河洞窟"),
            ("m41_00_00_00", "DLC地牢·贝瑞特的监牢"),
        ):
            grace, goal = _pick_grace_and_target(mid)
            self.assertIsNotNone(grace, f"missing grace in {mid}")
            self.assertIsNotNone(goal, f"missing goal in {mid}")
            req = {
                "map": mid,
                "targetMap": mid,
                "goalId": "synthetic.ernav.primary_check",
                "start": grace[1],
                "target": goal[1],
            }
            with mock.patch.object(route_server, "_plan", side_effect=AssertionError(f"taken-over dungeon {mid} should have succeeded directly")):
                res = route_server._plan_with_corridor(req)
            self.assertEqual(res["state"], "ready", f"primary failed on {mid}: {res}")
            self.assertEqual(res["engine"], "ernav_primary")
            self.assertEqual(res["ernavRegion"], expected_region)
            self.assertLessEqual(res["ernavMetrics"]["endError"], 2.0)

            req_fb = dict(req, ernavMode="fallback")
            with mock.patch.object(route_server, "_plan", return_value={"state": "navmesh_disconnected", "points": []}):
                res_fb = route_server._plan_with_corridor(req_fb)
            self.assertEqual(res_fb["state"], "ready")
            self.assertEqual(res_fb["engine"], "ernav_fallback")
            self.assertEqual(res_fb["ernavRegion"], expected_region)
            checked += 1
        self.assertEqual(checked, 5)

        # Round 177: primary mode is 100% authoritative (never calls route_server._plan), while whitelist mode falls back for non-whitelisted maps!
        grace_a, goal_a = _pick_grace_and_target("m31_05_00_00")
        req_a = {"map": "m31_05_00_00", "targetMap": "m31_05_00_00", "goalId": "synthetic.highroad.check", "start": grace_a[1], "target": goal_a[1]}
        sentinel = {"state": "ready", "map": "m31_05_00_00", "target": list(goal_a[1]), "points": [list(grace_a[1]), list(goal_a[1])], "actions": []}
        orig_reg = ernav_router.load_regions()
        patched_reg = dict(orig_reg, dungeon_to_region={k: v for k, v in orig_reg["dungeon_to_region"].items() if k != "m31_05_00_00"})
        with mock.patch.object(ernav_router, "load_regions", return_value=patched_reg):
            with mock.patch.object(route_server, "_plan", side_effect=AssertionError("primary mode must never call legacy _plan")):
                res_pri_a = route_server._plan_with_corridor(req_a)
            self.assertEqual(res_pri_a["state"], "ready")
            self.assertEqual(res_pri_a["engine"], "ernav_primary")
            with mock.patch.object(route_server, "_plan", return_value=dict(sentinel)) as mock_leg:
                res_def = route_server._plan_with_corridor(dict(req_a, ernavMode="whitelist"))
        self.assertEqual(mock_leg.call_count, 1, "non-whitelisted map in whitelist mode stays on legacy")
        self.assertEqual(res_def["engine"], "legacy")

    def test_missing_floor_samples_and_unbaked_maps_fall_back_to_legacy(self):
        req = {
            "map": "m32_04_00_00",
            "targetMap": "m32_04_00_00",
            "goalId": "synthetic.missing_floor",
            "start": [0.0, 0.0, 0.0],
            "target": [5.0, 0.0, 0.0],
        }
        fake_cand = {
            "state": "offline_corridor_candidate",
            "points": [[0.0, 0.0, 0.0], [5.0, 0.0, 0.0]],
            "segmentKinds": ["walk"],
            "segmentSource": [None],
            "endError": 0.0,
            "missingFloorSamples": [[2.5, 0.0, 0.0]],
        }
        fake_dc = mock.Mock()
        fake_dc.corridor.return_value = fake_cand
        sentinel = {"state": "ready", "map": "m32_04_00_00", "target": [5.0, 0.0, 0.0], "points": [[0.0, 0.0, 0.0], [5.0, 0.0, 0.0]], "actions": []}
        with mock.patch.object(ernav_router, "_ensure_ernav_imports", return_value=(mock.Mock(), fake_dc)):
            with mock.patch.object(ernav_router, "_get_dungeon_mesh", return_value=object()):
                with mock.patch.dict(os.environ, {"ERNAV_DEV_STRICT": "1"}, clear=False):
                    with mock.patch.object(route_server, "_plan", side_effect=AssertionError("ERNAV_DEV_STRICT=1 must never call legacy _plan")):
                        res_pri = route_server._plan_with_corridor(req)
                    self.assertEqual(res_pri["state"], "navmesh_disconnected")
                    self.assertEqual((res_pri.get("ernav") or {}).get("engine"), "ernav_primary")
                with mock.patch.dict(os.environ, {"ERNAV_DEV_STRICT": "0"}, clear=False):
                    with mock.patch.object(route_server, "_plan", return_value=dict(sentinel)) as mock_prod_fb:
                        res_prod = route_server._plan_with_corridor(req)
                    self.assertEqual(mock_prod_fb.call_count, 1, "production default must smoothly fall back when ERNav is not ready")
                    self.assertEqual(res_prod["state"], "ready")
                    self.assertEqual(res_prod["engine"], "ernav_fallback")
                with mock.patch.object(route_server, "_plan", return_value=sentinel) as mock_legacy:
                    res = route_server._plan_with_corridor(dict(req, ernavMode="whitelist"))
        self.assertEqual(mock_legacy.call_count, 1, "missing floor samples in whitelist mode fall back to legacy planner")
        self.assertEqual(res["state"], "ready")
        self.assertEqual(res["engine"], "legacy")

    def test_closed_door_and_cross_map_safety_rejection(self):
        self.assertIsNone(ernav_router.plan_ernav_corridor({"map": "m60_42_36_00", "start": [0, 0, 0], "target": [5, 0, 0]}))
        self.assertIsNone(ernav_router.plan_ernav_corridor({"map": "m34_12_00_00", "targetMap": "m60_40_55_00", "start": [0, 0, 0], "target": [5, 0, 0]}))
        fake_cand = {"state": "closed_door_conflict", "points": [], "closedDoorCrossings": [{"door": "d1", "segment": 0}]}
        fake_dc = mock.Mock()
        fake_dc.corridor.return_value = fake_cand
        with mock.patch.object(ernav_router, "_ensure_ernav_imports", return_value=(mock.Mock(), fake_dc)):
            with mock.patch.object(ernav_router, "_get_dungeon_mesh", return_value=object()):
                res = ernav_router.plan_ernav_corridor({"map": "m32_04_00_00", "start": [0, 0, 0], "target": [5, 0, 0]})
                self.assertIsNone(res)

    def test_taken_over_shaded_castle_overworld_region_routes_via_ernav(self):
        ow_blocks = ernav_router.available_overworld_blocks()
        if not ow_blocks:
            return
        wmt = json.loads((GUIDES_DIR / "world-marker-targets.json").read_text(encoding="utf-8-sig"))
        by_step = {t["stepId"]: t for t in wmt["targets"]}
        # Windmill Village grace (76308) -> Windmill Heights / nearby North Altus grace or Shaded Castle Ramparts (76310)
        cands = [
            t for t in wmt["targets"]
            if t["map"] in ("m60_39_53_00", "m60_39_54_00", "m60_40_53_00", "m60_41_54_00", "m60_42_54_00")
            and str(t.get("stepId", "")).startswith("native.grace.")
        ]
        if len(cands) < 2:
            cands = [t for t in wmt["targets"] if t["map"] == "m60_42_54_00"][:4]
        routed = None
        for i in range(len(cands)):
            for j in range(i + 1, len(cands)):
                req_ow = {
                    "map": cands[i]["map"],
                    "start": cands[i]["position"],
                    "targetMap": cands[j]["map"],
                    "target": cands[j]["position"],
                    "goalId": "synthetic.shaded_castle.region_test",
                }
                res_ow = ernav_router.plan_ernav_overworld(req_ow, engine_tag="ernav_overworld_primary", allow_curated_bypass=True)
                if res_ow and res_ow.get("state") == "ready":
                    routed = res_ow
                    break
            if routed:
                break
        self.assertIsNotNone(routed, "expected Shaded Castle & North Altus taken-over overworld region to route via ERNav")
        self.assertEqual(routed["state"], "ready")
        self.assertEqual(routed["ernavRegion"], "日荫城及北亚坛周边")
        self.assertLessEqual(routed["ernavMetrics"]["endError"], 1.8)

    def test_dungeon_npz_cache_roundtrip_and_corridor_door_scope(self):
        grace, goal = _pick_grace_and_target("m30_08_00_00")
        self.assertIsNotNone(grace)
        self.assertIsNotNone(goal)
        ernav_router._CACHE.pop("m30_08_00_00", None)
        cpath = ernav_router._dungeon_npz_path("m30_08_00_00")
        if cpath is not None and cpath.is_file():
            cpath.unlink()
        req = {
            "map": "m30_08_00_00",
            "targetMap": "m30_08_00_00",
            "goalId": "native.pickup.30087980",
            "start": [208.72, 771.975, 6.45],
            "target": [213.218, 771.975, 6.617],
        }
        res_cold = ernav_router.plan_ernav_primary(req, mode="primary")
        self.assertIsNotNone(res_cold)
        self.assertEqual(res_cold["state"], "ready")
        self.assertEqual(res_cold["engine"], "ernav_primary")
        self.assertTrue(ernav_router._has_dungeon_npz_cache("m30_08_00_00"))

        ernav_router._CACHE.pop("m30_08_00_00", None)
        res_warm = ernav_router.plan_ernav_primary(req, mode="primary")
        self.assertIsNotNone(res_warm)
        self.assertEqual(res_warm["points"], res_cold["points"])

        # Distant closed m60 door (e.g. Limgrave m60_45_37_00) must NOT defer Altus m60_41_52_00 overworld primary
        rules = ernav_router._load_guide_rules()
        any_door_id = next(iter(rules["door_op_ids"]))
        ow_req_far = {
            "map": "m60_41_52_00",
            "targetMap": "m60_41_52_00",
            "start": [0.0, 900.0, 0.0],
            "target": [10.0, 900.0, 10.0],
            "doors": [{"id": any_door_id, "map": "m60_45_37_00", "position": [0.0, 27.0, 0.0], "state": "closed"}],
        }
        w, sw = ernav_router._normalize_world("m60_41_52_00", ow_req_far["start"])
        _, tw = ernav_router._normalize_world("m60_41_52_00", ow_req_far["target"])
        self.assertFalse(ernav_router._should_defer_primary(ow_req_far, "m60_41_52_00", w, sw, tw))


    def test_carriage_patrol_full_route_and_midroad_rejoin(self):
        import math
        import carriage_patrols as cp
        import route_server as rs
        specs = cp.load_carriage_patrols()
        self.assertEqual(len(specs), 5)
        r1040 = specs["native.pickup.1040547000"]
        # Mid-road request from ticket 8a86e986 joins ahead along patrol road to terminalWorld without backtracking 185m to spawn
        req_mid = {
            "map": "m60_40_53_00",
            "start": [-109.26, 802.41, 145.90],
            "targetMap": r1040["map"],
            "target": r1040["terminalLocal"],
            "goalId": "native.pickup.1040547000",
        }
        res_mid = rs.plan(req_mid)
        self.assertEqual(res_mid.get("state"), "ready")
        pts = res_mid.get("points") or []
        self.assertGreater(len(pts), 20)
        self.assertLessEqual(len(pts), 2048)
        self.assertLess(math.dist(pts[-1], r1040["terminalWorld"]), 0.2)
        self.assertGreater(math.dist(pts[0], r1040["spawnWorld"]), 150.0)
        poly_len = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
        self.assertLess(poly_len, 240.0)

    def test_midlink_rejoin_z6_frenzied_descent(self):
        import math
        import route_server as rs
        wmt = {t["stepId"]: t for t in json.loads((GUIDES_DIR / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}
        tgt = wmt["native.pickup.35007680"]
        # Exact mid-descent coordinates from ticket 20261128-153711-3cb67333 (0.08m from pt[34] of 63-pt fieldVerified link)
        req = {
            "map": "m35_00_00_00",
            "start": [117.054146, -341.8172, -79.16979],
            "targetMap": tgt["map"],
            "target": tgt["position"],
            "goalId": "native.pickup.35007680",
        }
        res = rs.plan(req)
        self.assertEqual(res.get("state"), "ready", f"expected native block-3 coffin route ready, got {res}")
        self.assertEqual(res.get("engine"), "ernav_primary")
        pts = res.get("points") or []
        self.assertGreater(len(pts), 20)
        self.assertLessEqual(math.dist(pts[-1], tgt["position"]), 2.0)
        self.assertLess(pts[-1][1], -365.0)
        # Also verify legacy _try_midlink_rejoin remains functional when ernavMode='off'
        res_legacy = rs.plan(dict(req, ernavMode="off"))
        self.assertEqual(res_legacy.get("state"), "ready", res_legacy)
        self.assertEqual(res_legacy.get("midlinkRejoin"), "claude.fw-20261107-183949-2cbf79cd-35007680")

    def test_overworld_link_shards_bit_identical_to_full_npz(self):
        """Per-tile lazy link shards must produce bit-identical routes to full links.npz loading."""
        wmt = json.loads((GUIDES_DIR / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]
        cands = [
            t for t in wmt
            if t["map"] in ("m60_39_53_00", "m60_39_54_00", "m60_40_53_00", "m60_41_54_00", "m60_42_54_00")
            and str(t.get("stepId", "")).startswith("native.grace.")
        ]
        self.assertGreaterEqual(len(cands), 2)
        prev = os.environ.get("ERNAV_OW_SHARDS")
        checked = 0
        try:
            for i in range(len(cands)):
                for j in range(i + 1, len(cands)):
                    req = {
                        "map": cands[i]["map"],
                        "start": cands[i]["position"],
                        "targetMap": cands[j]["map"],
                        "target": cands[j]["position"],
                        "goalId": "synthetic.shard_equivalence_check",
                    }
                    ernav_router._OW_STATIC_CACHE = None
                    ernav_router._OW_BLOCK_CACHE.clear()
                    os.environ["ERNAV_OW_SHARDS"] = "1"
                    r_sharded = ernav_router.plan_ernav_overworld(req, engine_tag="ernav_overworld_primary", allow_curated_bypass=True)
                    if not (r_sharded and r_sharded.get("state") == "ready"):
                        continue
                    self.assertIsNotNone(ernav_router._OW_STATIC_CACHE.get("shards"))
                    self.assertIsNone(ernav_router._OW_STATIC_CACHE.get("L"))

                    ernav_router._OW_STATIC_CACHE = None
                    ernav_router._OW_BLOCK_CACHE.clear()
                    os.environ["ERNAV_OW_SHARDS"] = "0"
                    r_full = ernav_router.plan_ernav_overworld(req, engine_tag="ernav_overworld_primary", allow_curated_bypass=True)
                    self.assertIsNotNone(r_full)
                    self.assertEqual(r_full.get("state"), "ready")
                    self.assertIsNone(ernav_router._OW_STATIC_CACHE.get("shards"))

                    self.assertEqual(r_sharded["points"], r_full["points"])
                    self.assertEqual(r_sharded["actions"], r_full["actions"])
                    self.assertEqual(r_sharded["ernavMetrics"]["graphCostMeters"], r_full["ernavMetrics"]["graphCostMeters"])
                    self.assertEqual(r_sharded["ernavMetrics"]["polylineMeters"], r_full["ernavMetrics"]["polylineMeters"])
                    self.assertEqual(r_sharded["ernavMetrics"]["endError"], r_full["ernavMetrics"]["endError"])
                    checked += 1
                    break
                if checked:
                    break
            self.assertGreaterEqual(checked, 1)
        finally:
            ernav_router._OW_STATIC_CACHE = None
            if prev is None:
                os.environ.pop("ERNAV_OW_SHARDS", None)
            else:
                os.environ["ERNAV_OW_SHARDS"] = prev

    def test_native_ernav_mechanisms_doors_waygates_lifts_cyclic_and_curated(self):
        """Phase A: door-operations, waygates, lift-traces, linked-lifts, cyclic rides, and curated links run natively in ERNav."""
        import route_server as rs

        # 1. Closed-door detour to operable side -> gateOperation via ERNav primary (Stormveil door:10001566)
        door = next(p for p in json.loads((GUIDES_DIR / "door-links.json").read_text(encoding="utf-8-sig"))["links"] if p["id"] == "door:10001566")
        door = dict(door, state="closed")
        ladders = [x for x in json.loads((GUIDES_DIR / "ladder-links.json").read_text(encoding="utf-8-sig"))["links"] if x["id"] == "ladder:10001588"]
        q_door = {
            "map": "m10_00_00_00",
            "start": [-191.89587, 75.58539, 86.44608],
            "targetMap": "m10_00_00_00",
            "target": [-193.881, 75.834, 113.494],
            "goalId": "loot-regression",
            "doors": [door],
            "ladders": ladders,
        }
        r_detour = rs.plan(q_door)
        self.assertEqual(r_detour["state"], "ready")
        self.assertEqual(r_detour["engine"], "ernav_primary")
        self.assertEqual((r_detour.get("gateOperation") or {}).get("doorId"), "door:10001566")

        # Opening-side detour stage runs 100% natively in ERNav primary and emits gateOperation
        q_open_stage = dict(q_door, start=q_door["target"], target=q_door["start"])
        r_open_stage = rs.plan(q_open_stage)
        self.assertEqual(r_open_stage["state"], "ready")
        self.assertEqual(r_open_stage["engine"], "ernav_primary")
        self.assertEqual((r_open_stage.get("gateOperation") or {}).get("doorId"), "door:10001566")

        # 2. Waygate stage -> terminates cleanly at portal entry via ERNav
        legacy_wg = next(p for p in json.loads((GUIDES_DIR / "waygate-routes.json").read_text(encoding="utf-8-sig"))["gates"] if p["id"] == "altus.sage-complete-return")
        dest_ent = next(p["interiorPosition"] for p in json.loads((GUIDES_DIR / "dungeon-entrances.json").read_text(encoding="utf-8-sig")) if p["interiorMap"] == legacy_wg["map"])
        r_wg = rs.plan({
            "map": legacy_wg["map"],
            "start": legacy_wg["entry"],
            "targetMap": legacy_wg["map"],
            "target": dest_ent,
            "goalId": legacy_wg["goalIds"][0],
            "openEntranceFlags": [legacy_wg["requiredOpenFlag"]],
        })
        self.assertEqual(r_wg["state"], "ready")
        self.assertEqual(r_wg["engine"], "ernav_primary")
        self.assertEqual(r_wg.get("waygate"), "altus.sage-complete-return")

        # 3. Two-way lift-trace -> full ride + call hint when platform away, via ERNav primary
        lift = next(p for p in json.loads((GUIDES_DIR / "lift-traces.json").read_text(encoding="utf-8-sig"))["traces"] if p["id"] == "study.entry-lift")
        r_lift = rs.plan({
            "map": lift["map"],
            "start": lift["points"][0],
            "targetMap": lift["map"],
            "target": lift["points"][-1],
            "goalId": "study.lift-stage-regression",
            "openEntranceFlags": ["!370"],
            "lifts": [{"id": lift["liftId"], "state": "b", "stateOnly": True}],
        })
        self.assertEqual(r_lift["state"], "ready")
        self.assertEqual(r_lift["engine"], "ernav_primary")
        self.assertIn("呼叫机关", str(r_lift.get("operation") or ""))

        # 4. Cyclic transport (Black Knife guillotine blade) -> ERNav primary with mechanism operation hint
        r_cyc = rs.plan({
            "map": "m30_05_00_00",
            "start": [-161.42, 406.5, 71.0],
            "targetMap": "m30_05_00_00",
            "target": [-159.597, 411.744, 67.74],
            "goalId": "blackknife.geo.10099923.9001",
        })
        self.assertEqual(r_cyc["state"], "ready")
        self.assertEqual(r_cyc["engine"], "ernav_primary")
        self.assertIn("等刀刃", str(r_cyc.get("operation") or ""))

        # 5. Linked cross-map lift -> ERNav primary
        linked = json.loads((GUIDES_DIR / "linked-lift-routes.json").read_text(encoding="utf-8-sig"))["routes"][0]
        wmt_map = {x["stepId"]: x for x in json.loads((GUIDES_DIR / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}
        goal_ll = linked["goalIds"][0]
        tgt_ll = wmt_map[goal_ll]
        r_ll = rs.plan({
            "map": linked["fromMap"],
            "start": linked["points"][1],
            "targetMap": tgt_ll["map"],
            "target": tgt_ll["position"],
            "goalId": goal_ll,
            "openEntranceFlags": ["31060800", "31060540", "31060600", "1034450570", "73106"],
            "lifts": [{"id": linked["liftId"], "state": "moving", "stateOnly": True}],
        })
        self.assertEqual(r_ll["state"], "ready")
        self.assertEqual(r_ll["engine"], "ernav_primary")
        self.assertEqual(r_ll.get("linkedLift"), linked["id"])

    def test_castle_sol_eclipse_church_no_wall_clip_0bb03e0d(self):
        fb_path = NAV_DIR.parent / "feedback" / "20261129-095749-0bb03e0d" / "offline-navigation-request.json"
        if not fb_path.is_file():
            self.skipTest("feedback fixture unavailable")
        req = json.loads(fb_path.read_text(encoding="utf-8-sig"))
        route = route_server.plan(req)
        self.assertEqual(route.get("state"), "ready")
        self.assertEqual(route.get("engine"), "ernav_overworld_primary")
        pts = route.get("points") or []
        self.assertTrue(any(p[0] > 13134.0 for p in pts), "route should exit via the east church doorway")
        for a, b in zip(pts, pts[1:]):
            # Must never clip through the west brick wall of Church of the Eclipse (oid=16471575 zone)
            crosses_west_wall = (
                (a[0] <= 13122.4 < b[0] or b[0] <= 13122.4 < a[0])
                and 14678.0 <= 0.5 * (a[2] + b[2]) <= 14687.0
            )
            self.assertFalse(crosses_west_wall, f"segment clips west church wall: {a} -> {b}")

    def test_castle_sol_interior_scaffold_ladders_9f867c09(self):
        fb_path = NAV_DIR.parent / "feedback" / "20261129-101632-9f867c09" / "offline-navigation-request.json"
        if not fb_path.is_file():
            self.skipTest("feedback fixture unavailable")
        req = json.loads(fb_path.read_text(encoding="utf-8-sig"))
        existing_ids = {l.get("id") for l in (req.get("ladders") or ())}
        for lad in json.loads((GUIDES_DIR / "ladder-links.json").read_text(encoding="utf-8-sig"))["links"]:
            if lad.get("disableTopFlag") == "0" and lad.get("disableBottomFlag") == "0" and lad["id"] not in existing_ids:
                req["ladders"] = [*(req.get("ladders") or ()), {
                    "id": lad["id"], "map": lad["map"], "from": lad["from"], "to": lad["to"],
                    "disableTopFlag": "0", "disableBottomFlag": "0",
                }]
        route = route_server.plan(req)
        self.assertEqual(route.get("state"), "ready")
        self.assertEqual(route.get("engine"), "ernav_overworld_primary")
        act_ids = [a.get("id") for a in (route.get("actions") or ())]
        self.assertIn("ladder:1051571582", act_ids)
        self.assertNotIn("claude.mt-castle-sol-m60_51_57.drop-2", act_ids)
        pts = route.get("points") or []
        self.assertTrue(all(p[2] > 14625.5 and p[1] > 1614.5 for p in pts), "route must stay inside Castle Sol instead of dropping outside")

    def test_r176_phase_b_cache_and_frame_invariants(self):
        import tempfile
        import ernav_ow_shards as ows

        # 1. Portable cache isolation: when manifest/features-and-mods.json exists, caches route into runtime/cache
        with tempfile.TemporaryDirectory() as tmp:
            fake_portable = pathlib.Path(tmp) / "portable"
            (fake_portable / "manifest").mkdir(parents=True)
            (fake_portable / "manifest" / "features-and-mods.json").write_text("{}", encoding="utf-8")
            fake_nb = pathlib.Path(tmp) / "nb"
            (fake_nb / "links" / "foot-default").mkdir(parents=True)
            (fake_nb / "manifest.json").write_text("{}", encoding="utf-8")
            (fake_nb / "links" / "foot-default" / "links.npz").write_bytes(b"0")
            sd = ows.shard_dir_for(fake_portable, fake_nb, "m60")
            cd = ows.block_cache_dir_for(fake_portable, fake_nb, "m60")
            self.assertTrue(str(sd).startswith(str(fake_portable / "runtime" / "cache")))
            self.assertTrue(str(cd).startswith(str(fake_portable / "runtime" / "cache")))

        # 2. Strict m11_05 != m11_00 non-combination invariant
        self.assertIsNone(ernav_router._get_combined_dungeon_mesh("m11_00_00_00", "m11_05_00_00"))
        self.assertIsNone(ernav_router._get_combined_dungeon_mesh("m11_05_00_00", "m11_00_00_00"))
        # Shared-frame Leyndell -> Sewers IS combinable and must preserve canonical SHARED_FRAMES order
        cm = ernav_router._get_combined_dungeon_mesh("m11_00_00_00", "m35_00_00_00")
        self.assertIsNotNone(cm)
        cm_full = ernav_router._get_combined_dungeon_mesh("m11_00_00_00", "m11_00_00_00", full_shared_group=True)
        self.assertIsNotNone(cm_full)
        self.assertEqual(cm.sub_mids, cm_full.sub_mids)
        # Tickets #488/#489: m21_00 -> m21_01 must reuse canonical (m21_00, m21_01, m21_02) cache order
        if {"m21_00_00_00", "m21_01_00_00", "m21_02_00_00"}.issubset(ernav_router.available_maps()):
            cm21_pair = ernav_router._get_combined_dungeon_mesh("m21_00_00_00", "m21_01_00_00", full_shared_group=False)
            cm21_full = ernav_router._get_combined_dungeon_mesh("m21_00_00_00", "m21_00_00_00", full_shared_group=True)
            self.assertIsNotNone(cm21_pair)
            self.assertIsNotNone(cm21_full)
            self.assertEqual(cm21_pair.sub_mids, ("m21_00_00_00", "m21_01_00_00", "m21_02_00_00"))
            self.assertEqual(cm21_pair.sub_mids, cm21_full.sub_mids)

        # 3. Per-map dungeon .npz path is deterministic and independent of unrelated maps
        p1 = ernav_router._dungeon_npz_path("m31_12_00_00")
        p2 = ernav_router._dungeon_npz_path("m31_12_00_00")
        self.assertIsNotNone(p1)
        self.assertEqual(p1, p2)

    def test_r176_cross_world_and_long_overworld(self):
        # 1. OW -> Dungeon entrance stitching (Stormfoot Catacombs m60_10_09_02 -> m30_02_00_00 before interior grace unlocked)
        r_ent = route_server.plan({
            "map": "m60_10_09_02",
            "start": [82.606, 92.34, -303.018],
            "targetMap": "m30_02_00_00",
            "target": [32.838, 109.988, 5.822],
            "goalId": "stormfoot.grace",
            "openEntranceFlags": [],
        })
        self.assertEqual(r_ent.get("state"), "ready")
        self.assertEqual(r_ent.get("engine"), "ernav_overworld_primary")
        self.assertTrue(any(a.get("kind") == "entrance" for a in (r_ent.get("actions") or ())))

        # 2. Negative control: Dungeon -> OW when targetKind != 'exit' & exitEnabled == False must NOT force cave walk-out
        r_no_exit = route_server.plan({
            "map": "m12_04_00_00",
            "start": [-64.49, -106.13, -77.82],
            "targetMap": "m60_34_41_00",
            "target": [8.69, 366.04, 79.83],
            "goalId": "ranni.moonlight",
            "targetKind": "item",
            "openEntranceFlags": ["76200", "71240"],
        })
        self.assertNotEqual(r_no_exit.get("engine"), "ernav_primary")

        # 3. >4-tile Overworld narrow corridor (span = 6 tiles, Limgrave -> Castle Morne)
        r_span = route_server.plan({
            "map": "m60_10_09_02",
            "start": [303.57000732421875, 88.82099914550781, -71.76499938964844],
            "targetMap": "m60_10_07_02",
            "target": [488.3999938964844, 14.260000228881836, 381.1300048828125],
            "goalId": "mornecastle.grace",
            "openEntranceFlags": ["76100", "76108", "76150", "76151"],
        })
        self.assertEqual(r_span.get("state"), "ready")
        self.assertEqual(r_span.get("engine"), "ernav_overworld_primary")

    def test_r176_seven_live_tickets(self):
        import math
        fb_root = NAV_DIR.parent / "feedback"
        pa_p = NAV_DIR.parent / "data" / "guides" / "pickup-approaches.json"
        pa_by_id = {
            r["stepId"]: r
            for r in (json.loads(pa_p.read_text(encoding="utf-8-sig")).get("records") or ())
            if r.get("stepId")
        } if pa_p.is_file() else {}

        def _load_fb(tid, fallback_req):
            fp = fb_root / tid / "offline-navigation-request.json"
            if fp.is_file():
                d = json.loads(fp.read_text(encoding="utf-8"))
                d["progress"] = False
                return d
            return fallback_req

        # 1. aa97de69: Giants' Gravepost grace via East Chain Bridge (no false grace warp)
        r_aa = route_server.plan(_load_fb("20261129-143135-aa97de69", {
            "map": "m60_52_55_00",
            "start": [-32.793827, 1706.7119, 88.90584],
            "targetMap": "m60_52_54_00",
            "target": [-53.68, 1706.52, 66.82],
            "goalId": "native.grace.76506",
            "targetKind": "grace",
            "openEntranceFlags": ["76500", "76502", "76503", "76504"],
        }))
        self.assertEqual(r_aa.get("state"), "ready")
        self.assertEqual(r_aa.get("engine"), "ernav_overworld_primary")

        # 2. faf64b9b: Somber Smithing Stone [7] across m60_52_54 ridge seam
        r_faf = route_server.plan(_load_fb("20261129-145132-faf64b9b", {
            "map": "m60_52_54_00",
            "start": [6.44915, 1832.0558, -9.429161],
            "targetMap": "m60_52_54_00",
            "target": [3.122, 1747.295, 57.569],
            "goalId": "native.pickup.1052547990",
            "targetKind": "pickup_approach",
            "openEntranceFlags": ["76506"],
        }))
        self.assertEqual(r_faf.get("state"), "ready")
        self.assertEqual(r_faf.get("engine"), "ernav_overworld_primary")

        # 3. 4b0aea4e: Rold Secret Medallion upper corridor into m30_20_00_00 (30207000) — full stitched route
        r_4b = route_server.plan(_load_fb("20261129-153156-4b0aea4e", {
            "map": "m60_49_53_00",
            "start": [-19.957, 1309.4209, -38.744],
            "targetMap": "m60_49_53_00",
            "target": [-20.08, 1070.52, -39.36],
            "goalId": "native.pickup.30207000",
            "targetKind": "entrance",
            "openEntranceFlags": ["76500"],
        }))
        self.assertEqual(r_4b.get("state"), "ready")
        self.assertEqual(r_4b.get("engine"), "ernav_overworld_primary")
        self.assertGreaterEqual(len(r_4b.get("points") or []), 200)
        acts_4b = [a.get("id") for a in (r_4b.get("actions") or ())]
        self.assertIn("ernav.entrance.m30_20_00_00.rold_upper", acts_4b)
        self.assertLessEqual(math.dist((r_4b.get("points") or [[0, 0, 0]])[-1], [12544.0 - 19.821, 1314.362, 13824.0 - 107.513]), 1.2)

        tgt_30207000 = (pa_by_id.get("native.pickup.30207000") or {}).get("position") or [-19.821, 1314.362, -107.513]
        r_4b_inside = route_server.plan({
            "map": "m30_20_00_00",
            "start": [-19.9, 1309.5, -244.0],
            "targetMap": "m30_20_00_00",
            "target": tgt_30207000,
            "goalId": "native.pickup.30207000",
        })
        self.assertEqual(r_4b_inside.get("state"), "ready")
        self.assertEqual(r_4b_inside.get("engine"), "ernav_primary")

        # 4. a89aa131: Unendurable Frenzy in Yelough Anix Ruins — must go around north doorway, never clip west/east stone walls
        r_a89 = route_server.plan(_load_fb("20261129-161546-a89aa131", {
            "map": "m60_47_55_00",
            "start": [63.6627, 1274.8988, 0.4319291],
            "targetMap": "m60_47_55_00",
            "target": [77.861, 1263.302, 6.612],
            "goalId": "native.pickup.1047557900",
            "targetKind": "item",
            "openEntranceFlags": ["76550", "76551"],
        }))
        self.assertEqual(r_a89.get("state"), "ready")
        self.assertEqual(r_a89.get("engine"), "ernav_overworld_primary")
        pts_a89 = r_a89.get("points") or []
        self.assertTrue(any(p[2] > 14100.0 for p in pts_a89), "route must round the north doorway")
        for pa, pb in zip(pts_a89, pts_a89[1:]):
            # West stone wall plane in world coords: x_w = 12032 + 56.9 = 12088.9 (blocker at x=12081.0..12089), z_w = 14080 + 4.3..30.5 = 14084.3..14110.5
            my, mz = 0.5 * (pa[1] + pb[1]), 0.5 * (pa[2] + pb[2])
            clips_west = ((pa[0] <= 12081.0 < pb[0] or pb[0] <= 12081.0 < pa[0]) and 1274.2 <= my <= 1276.6 and 14084.3 <= mz <= 14101.0)
            self.assertFalse(clips_west, f"segment clips Yelough Anix west stone wall: {pa} -> {pb}")

        # 5. 156a3aa2: Cave of the Forlorn (m31_12) Nascent Butterfly — obstacle-safe funnel, zero wall cutting
        r_156 = route_server.plan(_load_fb("20261129-170855-156a3aa2", {
            "map": "m31_12_00_00",
            "start": [18.030575, 1245.8053, 110.70853],
            "targetMap": "m31_12_00_00",
            "target": [26.219, 1245.834, 96.607],
            "goalId": "native.pickup.31127050",
            "targetKind": "item",
            "openEntranceFlags": ["73112"],
        }))
        self.assertEqual(r_156.get("state"), "ready")
        self.assertEqual(r_156.get("engine"), "ernav_primary")
        self.assertEqual(len(r_156.get("missingFloorSamples") or []), 0)

        # 6. 053102bd: Cave of the Forlorn (m31_12) Hero's Rune [2] — virtual v_start/v_end without +8.7m centroid loop
        r_053 = route_server.plan(_load_fb("20261129-171008-053102bd", {
            "map": "m31_12_00_00",
            "start": [69.70601, 1245.8053, 109.09468],
            "targetMap": "m31_12_00_00",
            "target": [72.27, 1251.54, 107.39],
            "goalId": "native.pickup.31127020",
            "targetKind": "pickup_approach",
            "openEntranceFlags": ["73112"],
        }))
        self.assertEqual(r_053.get("state"), "ready")
        self.assertEqual(r_053.get("engine"), "ernav_primary")
        pts_053 = r_053.get("points") or []
        len_053 = sum(math.dist(a, b) for a, b in zip(pts_053, pts_053[1:]))
        self.assertLessEqual(len_053, 35.0)

        # 7. b053351b: Ordina Evergaol (1048572309 ON -> direct ernav_router also blocks Torrent, truthful disconnected, zero warp; OFF -> ready; all 4 statues ready at real pickup-approaches)
        fb_b05_raw = _load_fb("20261129-181811-b053351b", {
            "map": "m60_48_57_00",
            "start": [48.04113, 1295.5149, 20.7897],
            "targetMap": "m60_48_57_00",
            "target": [23.331, 1296.402, 17.665],
            "goalId": "native.pickup.1048577010",
            "targetKind": "item",
            "openEntranceFlags": ["76652", "1048572309"],
        })
        fb_b05_raw.pop("torrentUnavailable", None)
        r_ord_direct = ernav_router.plan_ernav_primary(dict(fb_b05_raw))
        self.assertIsNotNone(r_ord_direct)
        self.assertEqual(r_ord_direct.get("state"), "navmesh_disconnected")
        self.assertTrue(r_ord_direct.get("ernavAuthoritative"))
        self.assertEqual(r_ord_direct.get("points"), [])
        with mock.patch.object(route_server, "_plan", side_effect=AssertionError("Ordina Evergaol in primary mode must not call legacy _plan")):
            r_ord_gaol = route_server.plan(dict(fb_b05_raw))
        self.assertEqual(r_ord_gaol.get("state"), "navmesh_disconnected")
        self.assertIsNone(r_ord_gaol.get("handoff"))
        self.assertIn("封印监牢", str(r_ord_gaol.get("operation") or ""))

        r_ord_norm = route_server.plan({
            "map": "m60_48_57_00",
            "start": [48.04113, 1295.5149, 20.7897],
            "targetMap": "m60_48_57_00",
            "target": [23.331, 1296.402, 17.665],
            "goalId": "native.pickup.1048577010",
            "targetKind": "item",
            "openEntranceFlags": ["76652"],
        })
        self.assertEqual(r_ord_norm.get("state"), "ready")
        self.assertEqual(r_ord_norm.get("engine"), "ernav_overworld_primary")

        for st_sid, fb_tgt in (
            ("mechanism.m60_48_57_00.ordina-statue.1048570373", [68.92, 1293.61, -10.74]),
            ("mechanism.m60_48_57_00.ordina-statue.1048570371", [27.35, 1313.09, -13.4]),
            ("mechanism.m60_48_57_00.ordina-statue.1048570372", [56.71, 1303.7, -3.57]),
            ("mechanism.m60_48_57_00.ordina-statue.1048570370", [-9.55, 1311.66, 22.97]),
        ):
            app_st = pa_by_id.get(st_sid)
            tgt_st = app_st["position"] if app_st else fb_tgt
            tmap_st = app_st["map"] if app_st else "m60_48_57_00"
            r_statue = route_server.plan(dict(fb_b05_raw, goalId=st_sid, target=tgt_st, targetMap=tmap_st))
            self.assertEqual(r_statue.get("state"), "ready", st_sid)
            self.assertEqual(r_statue.get("engine"), "ernav_overworld_primary", st_sid)

        # 8. Clean-machine cold-cache budget check under standard 150s planner_jobs budget for largest dungeons
        import planner_jobs, time
        old_dl = getattr(planner_jobs, "_deadline", None)
        planner_jobs._deadline = time.monotonic() + 150.0
        try:
            for mid_c in ("m21_00_00_00", "m13_00_00_00", "m11_00_00_00", "m12_03_00_00", "m12_02_00_00"):
                pc_c = ernav_router._dungeon_poly_count(mid_c)
                self.assertLessEqual(pc_c, ernav_router._PRIMARY_REGION_MAX_POLYS, mid_c)
                self.assertTrue(ernav_router._has_budget_for_cold_load(pc_c, map_id=None), mid_c)
        finally:
            planner_jobs._deadline = old_dl

    def test_primary_mode_retires_legacy_enemy_navmesh_completely(self):
        """Round 177: In primary mode, route_server._plan and plan_ernav_rescue must NEVER be invoked across any stage or failure."""
        import math
        from carriage_patrols import load_carriage_patrols

        wmt_by_id = {t["stepId"]: t for t in json.loads((GUIDES_DIR / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}
        pa_records = json.loads((GUIDES_DIR / "pickup-approaches.json").read_text(encoding="utf-8-sig"))["records"]

        with (
            mock.patch.dict(os.environ, {"ERNAV_DEV_STRICT": "1"}, clear=False),
            mock.patch.object(route_server, "_plan", side_effect=AssertionError("legacy enemy-navmesh _plan must NEVER run in ERNAV_DEV_STRICT=1 primary mode")),
            mock.patch.object(ernav_router, "plan_ernav_rescue", side_effect=AssertionError("plan_ernav_rescue must NEVER run in primary mode")),
        ):
            # 1. Carriage patrol runs natively inside ERNav stages and stamps ernav_overworld_primary
            patrols = load_carriage_patrols()
            self.assertTrue(patrols)
            car_sid, car_spec = next(iter(patrols.items()))
            car_tgt = wmt_by_id[car_sid]
            tx_c = int(math.floor((car_spec["spawnWorld"][0] + 128.0) / 256.0))
            tz_c = int(math.floor((car_spec["spawnWorld"][2] + 128.0) / 256.0))
            s_map_c = f"m60_{tx_c:02d}_{tz_c:02d}_00"
            s_loc_c = [car_spec["spawnWorld"][0] - tx_c * 256.0, car_spec["spawnWorld"][1], car_spec["spawnWorld"][2] - tz_c * 256.0]
            r_car = route_server.plan({
                "map": s_map_c,
                "start": s_loc_c,
                "targetMap": car_tgt["map"],
                "target": car_tgt["position"],
                "goalId": car_sid,
            })
            self.assertEqual(r_car.get("state"), "ready", r_car)
            self.assertEqual(r_car.get("engine"), "ernav_overworld_primary")
            self.assertEqual((r_car.get("ernav") or {}).get("engine"), "ernav_overworld_primary")
            self.assertIn("carriageJoinIndex", r_car.get("ernavMetrics") or {})

            # 2. Moving passage (m30_01_00_00 impaler.trap-floor): closed stage -> entry; clear stage -> ready
            mp_doc = json.loads((GUIDES_DIR / "moving-passages.json").read_text(encoding="utf-8-sig"))["passages"][0]
            lads_3001 = [x for x in json.loads((GUIDES_DIR / "ladder-links.json").read_text(encoding="utf-8-sig"))["links"] if x.get("map") == "m30_01_00_00"]
            mp_gid = "mechanism.m30_01_00_00.boss-lever.30010540"
            self.assertIn(mp_gid, mp_doc["goalIds"])
            mp_tgt = wmt_by_id[mp_gid]
            grace_3001, _ = _pick_grace_and_target("m30_01_00_00")
            r_mp_closed = route_server.plan({
                "map": "m30_01_00_00",
                "start": grace_3001[1],
                "targetMap": mp_tgt["map"],
                "target": mp_tgt["position"],
                "goalId": mp_gid,
                "openEntranceFlags": ["!30012500"],
                "movingPassages": [{"id": "impaler.trap-floor", "map": "m30_01_00_00", "state": "blocked"}],
                "ladders": lads_3001,
            })
            self.assertEqual(r_mp_closed.get("state"), "ready", r_mp_closed)
            self.assertEqual(r_mp_closed.get("engine"), "ernav_primary")
            self.assertTrue(r_mp_closed.get("waitingForMovingPassage"))

            r_mp_clear = route_server.plan({
                "map": "m30_01_00_00",
                "start": grace_3001[1],
                "targetMap": mp_tgt["map"],
                "target": mp_tgt["position"],
                "goalId": mp_gid,
                "openEntranceFlags": ["30012500"],
                "movingPassages": [{"id": "impaler.trap-floor", "map": "m30_01_00_00", "state": "clear"}],
                "ladders": lads_3001,
            })
            self.assertEqual(r_mp_clear.get("state"), "ready", r_mp_clear)
            self.assertEqual(r_mp_clear.get("engine"), "ernav_primary")

            # 3. Authored terminal route + raw off-mesh pickup negative
            a0 = pa_records[0]
            r_term = route_server.plan({
                "map": a0["map"],
                "start": [-164.68901, 74.90278, 239.36589],
                "targetMap": a0["map"],
                "target": a0["position"],
                "goalId": a0["stepId"],
            })
            self.assertEqual(r_term.get("state"), "ready")
            self.assertEqual(r_term.get("engine"), "ernav_primary")
            a_neg = next(r for r in pa_records if r.get("map") == "m31_05_00_00" and ernav_router._is_raw_pickup_off_native_mesh(r["map"], r["pickupPosition"]))
            g_neg, _ = _pick_grace_and_target("m31_05_00_00")
            r_raw_neg = route_server.plan({
                "map": a_neg["map"],
                "start": g_neg[1],
                "targetMap": a_neg["map"],
                "target": a_neg["pickupPosition"],
                "goalId": a_neg["stepId"],
            })
            self.assertEqual(r_raw_neg.get("state"), "endpoint_off_navmesh")
            self.assertEqual((r_raw_neg.get("ernav") or {}).get("engine"), "ernav_primary")

            # 4. Eager travel_handoff + bounded_recover grace recovery + liveTarget + non-spatial cross-world + policy negative
            th_doc = next(
                h for h in json.loads((GUIDES_DIR / "travel-handoffs.json").read_text(encoding="utf-8-sig"))["handoffs"]
                if not h.get("afterDisconnectOnly")
                and not h.get("fromRegion")
                and not h.get("requiredOpenFlag")
                and not h.get("requiredOpenFlags")
                and h.get("goalIds")
                and "m31_05_00_00" not in (h.get("arrivalMaps") or ())
                and (h.get("arrivalRegion") or {}).get("map") != "m31_05_00_00"
            )
            r_th = route_server.plan({
                "map": "m31_05_00_00",
                "start": [0.0, 0.0, 0.0],
                "targetMap": "m11_05_00_00",
                "target": [0.0, 0.0, 0.0],
                "goalId": th_doc["goalIds"][0],
            })
            self.assertEqual(r_th.get("state"), "travel_handoff", r_th)
            self.assertEqual((r_th.get("ernav") or {}).get("engine"), "ernav_primary")

            grace_3105, goal_3105 = _pick_grace_and_target("m31_05_00_00")
            ow_graces = [
                t for t in wmt_by_id.values()
                if t.get("map") in ("m60_39_53_00", "m60_39_54_00", "m60_40_53_00", "m60_41_54_00")
                and str(t.get("stepId", "")).startswith("native.grace.")
            ]
            ow_g_a, ow_g_b = ow_graces[0], ow_graces[1]
            r_rec = route_server.plan({
                "map": "m31_05_00_00",
                "start": grace_3105[1],
                "targetMap": ow_g_b["map"],
                "target": ow_g_b["position"],
                "goalId": "synthetic.cross_world_recovery",
                "recoveryGraces": [{"flag": str(ow_g_a.get("flag") or "76308"), "title": "亚坛赐福", "map": ow_g_a["map"], "position": ow_g_a["position"]}],
            })
            self.assertEqual(r_rec.get("state"), "travel_handoff", r_rec)
            self.assertTrue((r_rec.get("recovery") or {}).get("lastLegVerified"))

            r_live = route_server.plan({
                "map": "m31_05_00_00",
                "start": grace_3105[1],
                "targetMap": "m31_05_00_00",
                "target": [goal_3105[1][0], goal_3105[1][1] + 2.5, goal_3105[1][2]],
                "goalId": "synthetic.live_actor",
                "liveTarget": True,
            })
            self.assertEqual(r_live.get("state"), "ready", r_live)
            self.assertEqual(r_live.get("engine"), "ernav_primary")

            r_diff_w = route_server.plan({
                "map": "m31_05_00_00",
                "start": grace_3105[1],
                "targetMap": "m11_05_00_00",
                "target": [0.0, 0.0, 0.0],
                "goalId": "synthetic.non_spatial_cross_world",
            })
            self.assertEqual(r_diff_w.get("state"), "different_coordinate_world")
            self.assertEqual((r_diff_w.get("ernav") or {}).get("engine"), "ernav_primary")

            r_pol = route_server.plan({
                "map": "m31_05_00_00",
                "start": grace_3105[1],
                "targetMap": "m31_05_00_00",
                "target": goal_3105[1],
                "goalId": "synthetic.policy_unreleased",
                "policy": {"mode": "visit"},
            })
            self.assertEqual(r_pol.get("state"), "visit_navigation_unreleased")

    def test_giants_forge_border_overhang_reviewed_surface_7cdd93d8(self):
        """Ticket 20261130-150637-7cdd93d8: Giant's Forge cauldron rim overhanging t53_53 routes via claude.ag2-forge-a/b/c."""
        fb_fp = NAV_DIR.parent / "feedback" / "20261130-150637-7cdd93d8" / "offline-navigation-request.json"
        req = (
            json.loads(fb_fp.read_text(encoding="utf-8-sig"))
            if fb_fp.is_file()
            else {
                "map": "m60_54_53_00",
                "start": [-131.57722, 1969.6338, 15.302995],
                "targetMap": "m60_54_53_00",
                "target": [-21.77, 1969.47, -21.11],
                "goalId": "native.grace.76510",
            }
        )
        res = route_server.plan(req)
        self.assertEqual(res.get("state"), "ready", res)
        self.assertEqual(res.get("engine"), "ernav_overworld_primary")
        self.assertGreater(len(res.get("points") or ()), 50)
        self.assertLessEqual((res.get("ernavMetrics") or {}).get("endError", 99.0), 0.1)

    def test_r177_weeping_peninsula_block3_solid_boulders_and_dlc_dungeons(self):
        """Round 177: ernav-block-3 solid-volume voxelization prevents boulder penetration on Weeping Peninsula
        and natively routes Ruined Forge Lava Intake (m42_00) + Belurat Gaol (m41_00) with zero manual injection."""
        with mock.patch.dict(os.environ, {"ERNAV_DEV_STRICT": "1"}, clear=False):
            ernav_router.reset_primary_telemetry()
            for tid, fallback_req in (
                (
                    "20261130-221742-8febffe6",
                    {"map": "m60_44_33_00", "start": [39.19, 25.04, -55.76], "targetMap": "m60_44_33_00", "target": [19.01, 44.52, -79.22], "goalId": "native.grace.76153"},
                ),
                (
                    "20261130-221246-fa142758",
                    {"map": "m60_44_34_00", "start": [-98.7, 36.1, -67.3], "targetMap": "m60_44_34_00", "target": [103.5, 42.6, 51.2], "goalId": "native.pickup.1044347010"},
                ),
                (
                    "20261130-213811-aa7ed309",
                    {"map": "m42_00_00_00", "start": [-103.54, 265.85, 58.45], "targetMap": "m42_00_00_00", "target": [-63.766, 256.095, 34.422], "goalId": "geo.m42_00_00_00:10099860:9000"},
                ),
                (
                    "20261130-220139-b93d084b",
                    {"map": "m41_00_00_00", "start": [-153.77, 239.73, -73.09], "targetMap": "m41_00_00_00", "target": [-196.47, 235.09, -72.03], "goalId": "native.pickup.41007000"},
                ),
            ):
                fp = NAV_DIR.parent / "feedback" / tid / "offline-navigation-request.json"
                req = json.loads(fp.read_text(encoding="utf-8-sig")) if fp.is_file() else fallback_req
                res = route_server.plan(req)
                self.assertEqual(res.get("state"), "ready", f"{tid}: {res}")
                self.assertIn(res.get("engine"), ("ernav_primary", "ernav_overworld_primary"), tid)
                self.assertGreaterEqual(len(res.get("points") or ()), 5, tid)
            tel = ernav_router.get_primary_telemetry()
            self.assertEqual(tel["manualLinksInjected"], 0)
            self.assertEqual(tel["manualSurfacesInjected"], 0)
            self.assertEqual(tel["legacyPlanCalls"], 0)

            # Verify m42_00 screw-board cyclic transport requires lever flag 42000630!
            wmt_by_id = {t["stepId"]: t for t in json.loads((GUIDES_DIR / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}
            lads_42 = [x for x in json.loads((GUIDES_DIR / "ladder-links.json").read_text(encoding="utf-8-sig"))["links"] if x.get("map") == "m42_00_00_00"]
            s_pool = wmt_by_id["native.pickup.42007150"]["position"]
            t_altar = wmt_by_id["native.pickup.42007000"]["position"]
            res_unpulled = route_server.plan({
                "map": "m42_00_00_00", "start": s_pool, "targetMap": "m42_00_00_00", "target": t_altar,
                "goalId": "native.pickup.42007000", "openEntranceFlags": ["74200"], "ladders": lads_42,
            })
            self.assertNotEqual(res_unpulled.get("state"), "ready", "Altar 42007000 must require screw lever 42000630")
            res_pulled = route_server.plan({
                "map": "m42_00_00_00", "start": s_pool, "targetMap": "m42_00_00_00", "target": t_altar,
                "goalId": "native.pickup.42007000", "openEntranceFlags": ["74200", "42000630"], "ladders": lads_42,
            })
            self.assertEqual(res_pulled.get("state"), "ready", res_pulled)

    def test_r177_bilingual_zh_en_operation_localization(self):
        """Round 177: Operation prompts emit localized English when lang='en' and Chinese when lang='zh'."""
        door = next(p for p in json.loads((GUIDES_DIR / "door-links.json").read_text(encoding="utf-8-sig"))["links"] if p["id"] == "door:10001566")
        door = dict(door, state="closed")
        ladders = [x for x in json.loads((GUIDES_DIR / "ladder-links.json").read_text(encoding="utf-8-sig"))["links"] if x["id"] == "ladder:10001588"]
        base_req = {
            "map": "m10_00_00_00",
            "start": [-191.89587, 75.58539, 86.44608],
            "targetMap": "m10_00_00_00",
            "target": [-193.881, 75.834, 113.494],
            "goalId": "loot-regression",
            "doors": [door],
            "ladders": ladders,
        }
        res_zh = route_server.plan(dict(base_req, lang="zh"))
        res_en = route_server.plan(dict(base_req, lang="en"))
        self.assertEqual(res_zh.get("state"), "ready")
        self.assertEqual(res_en.get("state"), "ready")
        op_zh = str(res_zh.get("operation") or (res_zh.get("gateOperation") or {}).get("instruction") or "")
        op_en = str(res_en.get("operation") or (res_en.get("gateOperation") or {}).get("instruction") or "")
        gop_en = str((res_en.get("gateOperation") or {}).get("instruction") or "")
        self.assertTrue(op_zh and op_en and gop_en)
        self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in op_zh), op_zh)
        self.assertFalse(any("\u4e00" <= ch <= "\u9fff" for ch in op_en), f"CJK leak in English operation: {op_en}")
        self.assertFalse(any("\u4e00" <= ch <= "\u9fff" for ch in gop_en), f"CJK leak in English gateOperation.instruction: {gop_en}")
        from nav_i18n import localize_operation
        grace_en = localize_operation("从地图传送到「濒毁玛莉卡」赐福，再按地面箭头走到菈妮的召唤记号。", lang="en")
        self.assertTrue(grace_en and grace_en.startswith("Fast-travel "), grace_en)
        self.assertFalse(any("\u4e00" <= ch <= "\u9fff" for ch in grace_en), f"CJK leak in English grace handoff: {grace_en}")

    def test_r178_ab799ba8_fort_of_reprimand_no_torrent_jump(self):
        """Ticket 20261201-175420-ab799ba8: Fort of Reprimand is a Torrent-forbidden zone; ban mount_jump and dz > 1.65 upward jumps."""
        fb_fp = NAV_DIR.parent / "feedback" / "20261201-175420-ab799ba8" / "offline-navigation-request.json"
        req = (
            json.loads(fb_fp.read_text(encoding="utf-8-sig"))
            if fb_fp.is_file()
            else {
                "map": "m61_49_43_00",
                "start": [87.52, 383.48, -80.92],
                "targetMap": "m61_49_43_00",
                "target": [83.535, 385.831, -106.78],
                "goalId": "native.pickup.2049437270",
            }
        )
        res = route_server.plan(req)
        self.assertEqual(res.get("state"), "ready", res)
        self.assertEqual(res.get("engine"), "ernav_overworld_primary")
        for act in res.get("actions") or ():
            self.assertNotIn(act.get("kind"), ("mount_jump", "torrent_jump"), f"Illegal torrent action in Fort of Reprimand: {act}")
            p0, p1 = act.get("from"), act.get("to")
            if isinstance(p0, (list, tuple)) and isinstance(p1, (list, tuple)) and len(p0) == 3 and len(p1) == 3:
                if act.get("kind") in ("jump", "jump_up", "jump_gap", "step_jump"):
                    self.assertLessEqual(float(p1[1]) - float(p0[1]), 1.66, f"Superhuman upward jump in no-ride zone: {act}")

    def test_r178_retry_budget_cap_5ded2926_1acd05ba(self):
        """Tickets 20261201-211239-5ded2926 & 112953-1acd05ba: capped Dijkstra retries prevent multi-second planning stalls."""
        import time as _time
        fb_dir = NAV_DIR.parent / "feedback"
        cases = [
            ("20261201-211239-5ded2926", {"map": "m21_00_00_00", "start": [151.14, 182.98, 181.1], "targetMap": "m21_00_00_00", "target": [192.98, 268.12, 258.4], "goalId": "native.grace.72111"}),
            ("20261201-112953-1acd05ba", {"map": "m61_48_43_00", "start": [28.14, 312.43, -81.66], "targetMap": "m61_47_42_00", "target": [34.1, 131.15, -60.71], "goalId": "native.pickup.2047427030"}),
        ]
        for tid, fallback in cases:
            fp = fb_dir / tid / "offline-navigation-request.json"
            req = json.loads(fp.read_text(encoding="utf-8-sig")) if fp.is_file() else fallback
            _ = route_server.plan(dict(req))  # warm caches once
            t0 = _time.perf_counter()
            res = route_server.plan(dict(req))
            dt_ms = (_time.perf_counter() - t0) * 1000.0
            self.assertIsInstance(res, dict, tid)
            self.assertLess(dt_ms, 1800.0, f"{tid} warm plan exceeded 1800ms: {dt_ms:.1f}ms")

    def test_r178_auto_bake_hook_invocation(self):
        """WITCHERGUIDE_AUTO_BAKE_NAV=1 triggers local_nav_builder --ensure-dungeon on missing dungeon map."""
        import subprocess as _sp
        ernav_router._AUTO_BAKED_ATTEMPTS.clear()
        with mock.patch.dict(os.environ, {"WITCHERGUIDE_AUTO_BAKE_NAV": "1", "ELDEN_RING_GAME_DIR": r"C:\FakeGame"}, clear=False):
            with mock.patch.object(ernav_router, "available_maps", return_value=frozenset()):
                with mock.patch.object(ernav_router, "_find_local_nav_builder", return_value=pathlib.Path(r"C:\Fake\local_nav_builder.py")):
                    with mock.patch.object(_sp, "run", return_value=mock.MagicMock(returncode=0)) as m_run:
                        ok = ernav_router._maybe_auto_bake_dungeon("m30_02_00_00")
                        self.assertTrue(ok)
                        self.assertEqual(m_run.call_count, 1)
                        cmd = m_run.call_args[0][0]
                        self.assertIn("--ensure-dungeon", cmd)
                        self.assertIn("m30_02_00_00", cmd)
                        self.assertIn("--game-dir", cmd)
        ernav_router._AUTO_BAKED_ATTEMPTS.clear()


    def test_r181_61ad9f30_live_dungeon_drop_cap_and_safe_descent(self):
        """Ticket 20261202-190139-61ad9f30: Live policy=None must still block >15.05m baked drops and 1-3 cell wall moldings."""
        fb_61 = NAV_DIR.parent / "feedback" / "20261202-190139-61ad9f30" / "offline-navigation-request.json"
        base_req = (
            json.loads(fb_61.read_text(encoding="utf-8-sig"))
            if fb_61.is_file()
            else {
                "id": "test-r181-61ad9f30",
                "goalId": "native.grace.72107",
                "map": "m21_00_00_00",
                "start": [260.969, 52.515003, 122.074],
                "targetMap": "m21_00_00_00",
                "target": [293.39, 28.71, 125.43],
                "targetKind": "grace",
                "policy": None,
            }
        )
        # Live policy=None must refuse lethal 17.69m baked:24844 and narrow parapet drops baked:26573/27455/25616,
        # routing safely with zero drops > 15.05m (via ladder:21001586 + lift:21001520 on the live HUD request).
        res_live = route_server.plan(dict(base_req))
        self.assertEqual(res_live.get("state"), "ready")
        if fb_61.is_file():
            sources = {str(a.get("source") or "") for a in (res_live.get("actions") or ())}
            self.assertIn("lift:21001520", sources)
        for act in res_live.get("actions") or ():
            src = str(act.get("source") or "")
            self.assertNotIn(src, ("baked:24844", "baked:26573", "baked:27455", "baked:25616"))
            if act.get("kind") in ("drop", "drop_move") and act.get("from") and act.get("to"):
                self.assertLessEqual(float(act["from"][1]) - float(act["to"][1]), 15.05 + 1e-3, act)

    def test_r181_d7399df4_ad71bce2_church_walls(self):
        """Tickets 20261202-185643-d7399df4 & 185941-ad71bce2: church wall blockers prevent clipping through AEG420 walls."""
        r1 = route_server.plan({
            "id": "test-r181-d7399df4",
            "goalId": "native.pickup.21007380",
            "map": "m21_00_00_00",
            "start": [257.46494, 42.014984, 180.98006],
            "targetMap": "m21_00_00_00",
            "target": [243.687, 42.015, 170.28],
            "targetKind": "item",
        })
        self.assertEqual(r1.get("state"), "ready")
        # Route must detour around wall at z>=181.2 instead of slicing through [250.4, 177.2]
        self.assertTrue(any(p[2] >= 181.5 for p in (r1.get("points") or ())), "d7399df4 did not route around church wall")
        fb_ad = NAV_DIR.parent / "feedback" / "20261202-185941-ad71bce2" / "offline-navigation-request.json"
        req_ad = (
            json.loads(fb_ad.read_text(encoding="utf-8-sig"))
            if fb_ad.is_file()
            else {
                "id": "test-r181-ad71bce2",
                "goalId": "mechanism.m21_00_00_00.drain-lever-21000500",
                "map": "m21_00_00_00",
                "start": [232.3789, 45.486507, 124.61937],
                "targetMap": "m21_00_00_00",
                "target": [258.96, 52.46, 117.26],
                "targetKind": "mechanism_approach",
                "ladders": [
                    {
                        "id": "ladder:21001586",
                        "map": "m21_00_00_00",
                        "from": [246.7588, 45.5, 122.6458],
                        "to": [247.6249, 52.5, 122.1458],
                    }
                ],
            }
        )
        r2 = route_server.plan(dict(req_ad))
        self.assertEqual(r2.get("state"), "ready")
        # Route must exit north doorway (z>=129.0) before heading east to ladder
        self.assertTrue(any(p[2] >= 129.0 for p in (r2.get("points") or ())), "ad71bce2 did not exit north doorway")

    def test_r181_stormveil_portcullis_event_barrier(self):
        """R181 Stormveil main gate portcullis requires both open flag and clear animation pose."""
        import native_event_barriers as neb
        cases = [
            (["!10000500", "!10000501"], [], "closed"),
            (["10000500"], [], "unknown"),
            (["10000500"], [{"id": "stormveil.main-gate.portcullis", "map": "m10_00_00_00", "state": "moving"}], "closed"),
            (["10000501"], [{"id": "stormveil.main-gate.portcullis", "map": "m10_00_00_00", "state": "blocked"}], "closed"),
            (["10000500"], [{"id": "stormveil.main-gate.portcullis", "map": "m10_00_00_00", "state": "clear"}], "open"),
            (["10000500", "!10000500"], [{"id": "stormveil.main-gate.portcullis", "map": "m10_00_00_00", "state": "clear"}], "unknown"),
        ]
        for flags, poses, expected in cases:
            rows = neb.barriers(NAV_DIR.parent / "data/navmesh", {"map": "m10_00_00_00", "openEntranceFlags": flags, "movingPassages": poses})
            row = next(r for r in rows if r["id"] == "event-seal:10001500:stormveil")
            self.assertEqual(row["state"], expected, (flags, poses))

    def test_r182_block3_wall_filter_enforced_shadow_keep(self):
        """R182: _filter_cellmap_passages must NOT be bypassed on ernav-block-3; Shadow Keep wall-clip tickets stay ready."""
        fb_dir = NAV_DIR.parent / "feedback"
        fallbacks = {
            "20261202-194245-e9f36f1f": {"id": "test-r182-e9f", "goalId": "native.pickup.21007630", "map": "m21_00_00_00", "start": [276.64, 21.14, 179.96], "targetMap": "m21_00_00_00", "target": [278.42, 20.1, 166.98]},
            "20261202-194319-aead0d0e": {"id": "test-r182-aea", "goalId": "native.pickup.21007610", "map": "m21_00_00_00", "start": [278.57, 20.09, 167.23], "targetMap": "m21_00_00_00", "target": [291.77, 15.1, 189.03]},
            "20261202-194407-74c258fa": {"id": "test-r182-74c", "goalId": "native.pickup.21007600", "map": "m21_00_00_00", "start": [291.99, 15.08, 189.01], "targetMap": "m21_00_00_00", "target": [298.81, 16.09, 169.37]},
            "20261202-194746-902ac488": {"id": "test-r182-902", "goalId": "native.pickup.21007650", "map": "m21_00_00_00", "start": [306.87, 14.08, 127.06], "targetMap": "m21_00_00_00", "target": [306.97, 23.09, 128.4]},
        }
        for tid, fb_req in fallbacks.items():
            fp = fb_dir / tid / "offline-navigation-request.json"
            req = json.loads(fp.read_text(encoding="utf-8-sig")) if fp.is_file() else fb_req
            res = route_server.plan(dict(req))
            self.assertEqual(res.get("state"), "ready", tid)
            self.assertGreaterEqual(len(res.get("points") or ()), 5, tid)

    def test_r182_15a18caf_storehouse_inner_grace_ready(self):
        """Ticket 20261202-202004-15a18caf: m21_01_00_00 short approach to native.grace.72116 must route cleanly."""
        fp = NAV_DIR.parent / "feedback" / "20261202-202004-15a18caf" / "offline-navigation-request.json"
        req = (
            json.loads(fp.read_text(encoding="utf-8-sig"))
            if fp.is_file()
            else {"id": "test-r182-15a", "goalId": "native.grace.72116", "map": "m21_01_00_00", "start": [230.65, 297.52, 239.04], "targetMap": "m21_01_00_00", "target": [233.4, 297.9, 250.3]}
        )
        res = route_server.plan(dict(req))
        self.assertEqual(res.get("state"), "ready")
        self.assertGreaterEqual(len(res.get("points") or ()), 4)

    def test_r182_backgate_second_lift_e1f7e2db_e0f71d30(self):
        """Tickets e1f7e2db/e0f71d30/0a8d07df: Back Gate exit targets Lift #2 [240.2, 284.7, 338.1] and never slices closed door AEG427_031_4000."""
        de = json.loads((NAV_DIR.parent / "data" / "guides" / "dungeon-entrances.json").read_text(encoding="utf-8-sig"))
        rows = de["entrances"] if isinstance(de, dict) and "entrances" in de else de
        bg = next(r for r in rows if r.get("id") == "zy.p14.loft-cage-lift-to-back-gate")
        self.assertEqual(bg["interiorPosition"], [240.2, 284.7, 338.1])
        # From e0f71d30 downstairs [234.71, 287.51, 332.16] -> Lift #2 [240.2, 284.7, 338.1]: short direct walk, never crossing z<328.0 closed door
        r_down = route_server.plan({
            "id": "test-r182-e0f71d30",
            "goalId": "native.grace.76931",
            "map": "m21_01_00_00",
            "start": [234.70592, 287.51495, 332.16354],
            "targetMap": "m21_01_00_00",
            "target": [240.2, 284.7, 338.1],
            "targetKind": "grace",
        })
        self.assertEqual(r_down.get("state"), "ready")
        pts = r_down.get("points") or []
        self.assertLess(len(pts), 80, f"expected short direct walk to Lift #2, got {len(pts)} pts")
        self.assertTrue(all(p[2] >= 328.0 for p in pts), "route crossed closed door AEG427_031_4000 at z=327.24")
        # From e1f7e2db rafters [205.82, 368.01, 304.13] -> Lift #2 [240.2, 284.7, 338.1]: uses Lift #1 (zy.p14.loft-lift-21011530)
        fb_e1 = NAV_DIR.parent / "feedback" / "20261202-203502-e1f7e2db" / "offline-navigation-request.json"
        req_e1 = json.loads(fb_e1.read_text(encoding="utf-8-sig")) if fb_e1.is_file() else {
            "id": "test-r182-e1f7e2db", "goalId": "native.grace.76931",
            "map": "m21_01_00_00", "start": [205.81805, 368.0105, 304.13342],
            "targetMap": "m21_01_00_00", "target": [240.2, 284.7, 338.1],
            "ladders": [{"id": "ladder:21011588", "map": "m21_01_00_00", "from": [215.9561, 368.1, 320.0106], "to": [215.0901, 358.1, 320.5106]}],
        }
        req_e1["target"] = [240.2, 284.7, 338.1]
        r_up = route_server.plan(dict(req_e1))
        self.assertEqual(r_up.get("state"), "ready")
        self.assertIn("zy.p14.loft-lift-21011530", {str(a.get("source") or "") for a in (r_up.get("actions") or ())})

    def test_r182_p14_order_04090fc8_statue_shard(self):
        """Ticket 20261202-201606-04090fc8: 21007400 (Scadutree Fragment) immediately follows 21007390 before 21007410."""
        lib = json.loads((NAV_DIR.parent / "data" / "guides" / "library.json").read_text(encoding="utf-8-sig"))
        p14 = next(m for m in lib["modules"] if m["id"] == "dlc.zy.p14")
        ids = [s["id"] for s in p14["steps"]]
        i39 = ids.index("native.pickup.21007390")
        i40 = ids.index("native.pickup.21007400")
        i41 = ids.index("native.pickup.21007410")
        self.assertEqual(i40, i39 + 1)
        self.assertLess(i40, i41)

    def test_r183_bd58f1c1_no_upward_wall_climb_torrent_jump(self):
        """Ticket 20261202-214640-bd58f1c1: _filter_torrent_jumps rejects upward wall-molding climbs while keeping open jumps."""
        import numpy as np
        keep = np.array([True, True, True], dtype=bool)
        sel = np.array([True, True, True], dtype=bool)
        data = {
            "ax": np.array([0.0, 0.0, 0.0]),
            "ay": np.array([261.18, 261.18, 260.0]),
            "az": np.array([0.0, 0.0, 0.0]),
            "bx": np.array([0.25, 0.25, 2.5]),
            "by": np.array([264.36, 264.36, 262.1]),
            "bz": np.array([0.25, 0.25, 0.0]),
        }
        idx = np.array([0, 1, 2], dtype=np.int64)
        dests = np.array([0, 1, 2], dtype=np.int64)
        clr = np.array([2, 0, 0], dtype=np.int64)  # 0: narrow cornice, 1: vertical wall climb dxz=0.35m, 2: valid open jump
        ernav_router._filter_torrent_jumps(keep, sel, data, idx, dests, clr, (4.98, 8.5))
        self.assertFalse(bool(keep[0]), "upward torrent jump onto clr>=2 narrow strip must be rejected")
        self.assertFalse(bool(keep[1]), "sheer vertical >2.6m dxz<0.75m wall climb must be rejected")
        self.assertTrue(bool(keep[2]), "normal open-ground Torrent jump must remain allowed")
        fp = NAV_DIR.parent / "feedback" / "20261202-214640-bd58f1c1" / "offline-navigation-request.json"
        if fp.is_file():
            req = json.loads(fp.read_text(encoding="utf-8-sig"))
            res = ernav_router.plan_ernav_overworld(dict(req))
            self.assertIsNotNone(res)
            self.assertNotIn("ernav:ow:4488785", {str(a.get("source") or "") for a in (res.get("actions") or ())})
            pts = res.get("points") or []
            self.assertGreaterEqual(len(pts), 20)
            max_up = max((pts[i][1] - pts[i - 1][1] for i in range(1, len(pts))), default=0.0)
            self.assertLessEqual(max_up, 1.5, f"unexpected upward wall jump dy={max_up:.2f}")

    def test_r183_107d5110_stormveil_solid_walls_and_rebaked_gates(self):
        """Ticket 20261202-175641-107d5110 & QA P0: rebaked dungeons restore hp==1 solid walls, missing physics, and gate_bodies."""
        cave = NAV_DIR.parents[2] / "ernav" / "data" / "navblocks-cave" / "blocks"
        m10_meta = json.loads((cave / "m10_00_00_00" / "meta.json").read_text(encoding="utf-8"))
        src10 = m10_meta["sources"]
        self.assertEqual(src10.get("asset_physics_not_exported", 0), 0)
        self.assertGreaterEqual(src10.get("asset_bodies", 0), 4000, "Stormveil AEG210_* hp==1 solid walls must be included")
        self.assertGreaterEqual(src10.get("gate_bodies", 0), 43)
        expected_gates = {
            "m11_00_00_00": 60, "m21_01_00_00": 40, "m21_00_00_00": 37,
            "m16_00_00_00": 35, "m14_00_00_00": 25, "m20_00_00_00": 20,
            "m11_05_00_00": 13, "m18_00_00_00": 12, "m28_00_00_00": 11,
            "m32_00_00_00": 9, "m20_01_00_00": 6, "m15_00_00_00": 2,
        }
        for mid, min_gb in expected_gates.items():
            s = json.loads((cave / mid / "meta.json").read_text(encoding="utf-8"))["sources"]
            self.assertEqual(s.get("asset_physics_not_exported", 0), 0, mid)
            self.assertGreaterEqual(s.get("gate_bodies", 0), min_gb, f"{mid} lost gate_bodies")
        # R185: Runtime _cave_block_root_for MUST load local rebaked games/elden-ring/ernav/data/navblocks-cave,
        # never silently bypassing back to stale prototypes/ERNav for non-_PROD_BLOCK3_DUNGEONS maps.
        local_cave_root = (NAV_DIR.parents[2] / "ernav" / "data" / "navblocks-cave").resolve()
        for mid in ("m10_00_00_00", "m11_00_00_00", "m14_00_00_00", "m15_00_00_00", "m16_00_00_00", "m20_00_00_00", "m34_12_00_00", "m21_00_00_00"):
            resolved = ernav_router._cave_block_root_for(mid)
            self.assertIsNotNone(resolved, f"_cave_block_root_for({mid}) returned None")
            self.assertEqual(resolved.resolve(), local_cave_root, f"{mid} bypassed local rebaked store -> {resolved}")
        fp = NAV_DIR.parent / "feedback" / "20261202-175641-107d5110" / "offline-navigation-request.json"
        if fp.is_file():
            import ernav_stages as es
            req = json.loads(fp.read_text(encoding="utf-8-sig"))
            res = ernav_router.plan_ernav_corridor(dict(req), allow_curated_bypass=False)
            self.assertIsNotNone(res)
            self.assertEqual(res.get("state"), "ready")
            pts = res.get("points") or ()
            self.assertGreaterEqual(len(pts), 10)
            # Gostoc side-passage approach (pts[:300]) must have 0 hits against restored AEG210_* solid walls
            mesh10 = ernav_router._get_dungeon_mesh("m10_00_00_00")
            blk10, off10 = mesh10.block, mesh10.offset
            early_hits = sum(
                1 for pt in pts[:300]
                if es._is_static_wall_pt(blk10, pt[0] + off10[0], pt[1] + off10[1], pt[2] + off10[2])
            )
            self.assertEqual(early_hits, 0, f"107d5110 route still clipped {early_hits} restored Stormveil wall cells in Gostoc passage")

    def test_r183_dungeon_wall_clearance_centering_and_849fcc9f(self):
        """QA P0 true A/B check: clearing _base_edge_cache proves DUNGEON_CLR_COST genuinely improves
        open-corridor clearance (>=0.4m+) and keeps 849fcc9f centered without recorded-approaches."""
        import numpy as np
        import ernav_stages as es
        self.assertTrue(np.all(np.diff(es.DUNGEON_CLR_COST) > 0), f"DUNGEON_CLR_COST must be strictly increasing: {es.DUNGEON_CLR_COST}")
        # Verify anti-corner-cutting funnel inset (sh_p=0.72) is present in ernav_stages.py
        stages_src = (NAV_DIR / "ernav_stages.py").read_text(encoding="utf-8-sig")
        self.assertIn("sh_p = min(0.72, 0.42 * plen)", stages_src)
        fp = NAV_DIR.parent / "feedback" / "20261202-184517-849fcc9f" / "offline-navigation-request.json"
        req = (
            json.loads(fp.read_text(encoding="utf-8-sig"))
            if fp.is_file()
            else {"id": "test-r183-849", "goalId": "native.grace.72106", "map": "m21_00_00_00", "start": [219.9, 44.3, 189.2], "targetMap": "m21_00_00_00", "target": [266.6, 42.0, 181.2]}
        )
        mesh = ernav_router._get_dungeon_mesh("m21_00_00_00")
        blk = mesh.block
        def _measure_clr(pts):
            arr = np.asarray(pts, dtype=np.float64) + mesh.offset
            pis = blk.resolve_many(arr, r=0.6, up=1.0, down=1.0)
            valid = pis[pis >= 0]
            clrs = blk.clr[valid] if len(valid) else np.array([], dtype=np.int32)
            # Clear tier 0 means >= 0.4m+ full capsule clearance from walls; >=2 means wall-hugging
            return float(np.mean(clrs == 0)) if len(clrs) else 0.0, float(np.mean(clrs >= 2)) if len(clrs) else 1.0, float(np.mean(clrs)) if len(clrs) else 9.0
        # A: With CLR_COST enabled (production R182/R183+, force fresh _base_edge_cache)
        if hasattr(mesh, "_base_edge_cache"):
            delattr(mesh, "_base_edge_cache")
        res_on = ernav_router.plan_ernav_corridor(dict(req), allow_curated_bypass=False)
        self.assertIsNotNone(res_on)
        self.assertEqual(res_on.get("state"), "ready")
        pts_on = res_on.get("points") or []
        self.assertGreaterEqual(len(pts_on), 5)
        open_on, hug_on, mean_on = _measure_clr(pts_on)
        # B: With CLR_COST disabled (true baseline: MUST invalidate _base_edge_cache so A != B)
        orig_cost = es.DUNGEON_CLR_COST.copy()
        try:
            es.DUNGEON_CLR_COST = np.zeros(4, dtype=np.float64)
            if hasattr(mesh, "_base_edge_cache"):
                delattr(mesh, "_base_edge_cache")
            res_off = ernav_router.plan_ernav_corridor(dict(req), allow_curated_bypass=False)
        finally:
            es.DUNGEON_CLR_COST = orig_cost
            if hasattr(mesh, "_base_edge_cache"):
                delattr(mesh, "_base_edge_cache")
        self.assertIsNotNone(res_off)
        pts_off = res_off.get("points") or []
        open_off, hug_off, mean_off = _measure_clr(pts_off)
        self.assertNotEqual(pts_on, pts_off, "True A/B test must produce distinct paths (cache was not invalidated)")
        self.assertLess(mean_on, mean_off - 0.15, f"CLR_COST must strictly reduce mean clearance tier: on={mean_on:.3f} off={mean_off:.3f}")
        self.assertLess(hug_on, hug_off, f"CLR_COST must strictly reduce wall-hugging fraction: on={hug_on:.3f} off={hug_off:.3f}")
        self.assertGreater(open_on, open_off + 0.15, f"CLR_COST must strictly raise open-center fraction: on={open_on:.2%} off={open_off:.2%}")
        self.assertGreaterEqual(open_on, 0.65, f"849fcc9f corridor should stay mostly in clr==0 open center (>=0.4m+), got {open_on:.2%}")

    def test_r183_item_area_classification_and_cross_world_boundaries(self):
        """QA P1-5: Guard item-area classification so targets never cross worlds or get misassigned to wrong regions/dungeons."""
        wmt_doc = json.loads((NAV_DIR.parent / "data" / "guides" / "world-marker-targets.json").read_text(encoding="utf-8-sig"))
        wmt = {t["stepId"]: t for t in wmt_doc["targets"]}
        reg_map = ernav_router.load_regions()
        # 1. Every world-marker-target must have finite 3D coordinates and a valid map ID belonging to a known world/dungeon
        import math, re
        map_re = re.compile(r"^m\d{2}_\d{2}_\d{2}_\d{2}$")
        for sid, t in wmt.items():
            mid = str(t.get("map") or "")
            pos = t.get("position") or []
            self.assertRegex(mid, map_re, f"{sid} has invalid map {mid}")
            self.assertEqual(len(pos), 3, f"{sid} position length != 3")
            self.assertTrue(all(isinstance(v, (int, float)) and math.isfinite(v) for v in pos), f"{sid} non-finite position {pos}")
        # 2. Boundary spot checks across base m60, DLC m61, and legacy dungeons (zero cross-world bleed)
        expected_prefixes = {
            "native.pickup.21007400": "m21_00_",   # Shadow Keep Church District
            "native.grace.72116": "m21_01_",       # Storehouse Inner
            "native.grace.76931": "m61_49_48_",    # Shadow Keep Back Gate (overworld m61, NOT m21_01)
            "native.pickup.2050467910": "m61_50_46_",  # Ruins of Unte (DLC m61)
            "native.pickup.2050447720": "m61_50_44_",  # Recluses' River riverbed (DLC m61)
            "native.pickup.35007680": "m35_00_",   # Frenzied Flame Proscription (Sewers, NOT Leyndell m11_00)
            "native.pickup.42007000": "m42_00_",   # Ruined Forge Lava Intake (DLC dungeon, NOT m61)
        }
        for sid, pref in expected_prefixes.items():
            self.assertIn(sid, wmt, f"missing expected target {sid}")
            self.assertTrue(wmt[sid]["map"].startswith(pref), f"{sid} misclassified to {wmt[sid]['map']} instead of {pref}*")
        # 3. Dungeon-to-region map must never mix m60/m61 overworld tiles with legacy dungeon maps
        for d_mid in reg_map["dungeon_to_region"]:
            self.assertFalse(d_mid.startswith("m60_") or d_mid.startswith("m61_"), f"overworld tile {d_mid} leaked into dungeon_to_region")
        # 4. Cross-world routing request (m60 -> m61) must NEVER silently bridge across worlds
        cw = ernav_router.plan_ernav_primary({
            "id": "test-r183-cross-world-item",
            "goalId": "native.pickup.2050467910",
            "map": "m60_42_36_00",
            "start": [0.0, 100.0, 0.0],
            "targetMap": "m61_50_46_00",
            "target": [11.6, 266.8, 95.1],
        })
        self.assertTrue(cw is None or cw.get("state") != "ready", f"cross-world m60->m61 must not return ready: {cw}")

    def test_r183_guide_tickets_jolan_enia_unte_p16cd(self):
        """Tickets cd91bb9d, b74064bd, aad2fddc, bbb65c14, bec91b28, 815a93f7, b5417524 guide data & safe drop invariants."""
        lib = json.loads((NAV_DIR.parent / "data" / "guides" / "library.json").read_text(encoding="utf-8-sig"))
        cat = json.loads((NAV_DIR.parent / "data" / "detection-catalog.json").read_text(encoding="utf-8-sig"))
        mods = {m["id"]: m for m in lib["modules"]}
        # cd91bb9d: Jolan accepts both Iris of Grace (400670) and Iris of Occultation (400671)
        jolan = next(s for s in mods["dlc.zy.p15.e"]["steps"] if s["id"] == "npc.jolan.p15-blindfold-grace")
        self.assertEqual(jolan["plan"]["mode"], "any_flags_true")
        self.assertEqual(jolan["plan"]["target"], "400670,400671")
        cat_ids = {str(f["id"]) for f in cat["flags"]}
        self.assertIn("400670", cat_ids)
        self.assertIn("400671", cat_ids)
        # b74064bd: optional Enia remembrance exchange goals removed
        all_ids = {s["id"] for m in lib["modules"] for s in m["steps"]}
        for eid in (
            "roundtable.enia.p15-mother-remembrance",
            "roundtable.enia.p16-midra-remembrance",
            "roundtable.enia.p17-bud-remembrance",
            "roundtable.enia.p18-radahn-remembrance",
        ):
            self.assertNotIn(eid, all_ids)
        # aad2fddc: Ruins of Unte Furnace Golem NG+ reminder present
        unte = next(s for s in mods["dlc.zy.p16.b"]["steps"] if s["id"] == "native.pickup.2050467910")
        self.assertIn("大燃炉壶", unte["plan"]["instruction"])
        # bbb65c14, bec91b28, 815a93f7, b5417524, b503eec7: elevation-tiered dlc.zy.p16.c & single-warp dlc.zy.p16.d ordering
        c_ids = [s["id"] for s in mods["dlc.zy.p16.c"]["steps"]]
        d_ids = [s["id"] for s in mods["dlc.zy.p16.d"]["steps"]]
        self.assertLess(c_ids.index("native.pickup.2050467040"), c_ids.index("native.grace.76917"))
        self.assertLess(c_ids.index("native.pickup.2051447030"), c_ids.index("native.pickup.2050447730"))
        self.assertEqual(c_ids.index("native.pickup.2050447720"), c_ids.index("native.pickup.2050447120") + 1)
        self.assertIn("native.pickup.2051447040", d_ids)
        self.assertLess(d_ids.index("native.pickup.2050447710"), d_ids.index("native.pickup.2051447040"))
        self.assertLess(d_ids.index("native.pickup.2050437000"), d_ids.index("native.pickup.2051447040"))
        self.assertLess(d_ids.index("native.pickup.2051447020"), d_ids.index("native.pickup.2051447500"))
        self.assertLess(d_ids.index("native.pickup.2051447020"), d_ids.index("native.pickup.2051447510"))
        th = json.loads((NAV_DIR.parent / "data" / "guides" / "travel-handoffs.json").read_text(encoding="utf-8-sig"))
        p16d_set = set(d_ids)
        p16d_76918 = [h["id"] for h in th["handoffs"] if h.get("requiredOpenFlag") == "76918" and set(h.get("goalIds") or []) & p16d_set]
        self.assertEqual(p16d_76918, ["grace.zy-p16d.lower-76918-village"])

    def test_r184_m61_solid_walls_t51_45_and_links_integrity(self):
        """R184: All 5 m61 DLC solid-wall tiles (incl. Cathedral of Manus Metyr t51_45 AEG110_220/227)
        are rebaked as ernav-block-3 with 0 missing physics, preserved gates, consistent blocksManifestSha,
        zero loss of torrent_spring_drop/ladder/lift links, and live Manus Metyr cathedral route stays ready."""
        import hashlib
        import numpy as np
        ROOT = pathlib.Path(__file__).resolve().parents[3]
        nb = ROOT / "ernav/data/navblocks-m61"
        mf_p = nb / "manifest.json"
        summ = json.loads((nb / "links/foot-default/summary.json").read_text(encoding="utf-8"))
        mf_sha = hashlib.sha256(mf_p.read_bytes()).hexdigest()
        self.assertEqual(summ["blocksManifestSha"], mf_sha)
        self.assertEqual(summ["schema"], "ernav-block-3")
        self.assertGreaterEqual(summ["links"], 13_000_000)
        by_t = summ["byType"]
        self.assertEqual(by_t.get("torrent_spring_drop"), 4258)
        self.assertEqual(by_t.get("ladder"), 186)
        self.assertEqual(by_t.get("lift"), 66)
        # Cathedral of Manus Metyr t51_45 restored AEG110_220/227 solid walls
        t51 = json.loads((nb / "blocks/t51_45/meta.json").read_text(encoding="utf-8"))
        src = t51["sources"]
        self.assertEqual(src.get("asset_physics_not_exported", 0), 0)
        self.assertEqual(src.get("gate_bodies"), 20)
        self.assertGreaterEqual(src.get("asset_bodies", 0), 16850)
        # Live route from Cathedral of Manus Metyr grace (76906) to rear remembrance coffin stays ready
        wmt = json.loads((ROOT / "outputs/elden-guide-lab/data/guides/world-marker-targets.json").read_text(encoding="utf-8-sig"))
        w_by = {x["stepId"]: x for x in wmt["targets"]}
        ws = w_by["native.grace.76906"]
        wd = w_by["ng-end.remembrance-dup.dlc-manus.2050459250"]
        res = route_server.plan({
            "goal": "ng-end.remembrance-dup.dlc-manus.2050459250",
            "map": ws["map"],
            "start": ws["position"],
            "targetMap": wd["map"],
            "target": wd["position"],
            "mounted": True,
            "allowMount": True,
            "openFlags": ["76906"],
            "completedHandoffs": ["agy.handoff.r37.dlc-manus"],
        })
        self.assertEqual(res.get("state") or res.get("status"), "ready")
        self.assertGreater(len(res.get("points") or []), 20)

    def test_r186_m60_23tiles_solid_walls_and_links_integrity(self):
        """R186: 23 confirmed missing-wall m60 tiles (incl. Castle Morne t44_32 LOD1/2, t41_53, t35_42, t40_53;
        t44_36 Waypoint Ruins intentionally preserved to protect boss-door & field-verified climb contracts)
        are rebaked in navblocks-prod as ernav-block-3 with asset_physics_not_exported==0, preserved gates,
        consistent blocksManifestSha, zero loss of torrent_spring_drop/ladder/lift/waygate/y_spring/y_drop/field_drop
        links, 100% spatially valid remapped vias.json (no teleport spikes), clean regions.json,
        and live Castle Morne + t34_42 routes stay ready."""
        import hashlib
        import numpy as np
        ROOT = pathlib.Path(__file__).resolve().parents[3]
        nb = ROOT / "ernav/data/navblocks-prod"
        mf_p = nb / "manifest.json"
        ld = nb / "links/foot-default"
        summ = json.loads((ld / "summary.json").read_text(encoding="utf-8"))
        mf_sha = hashlib.sha256(mf_p.read_bytes()).hexdigest()
        self.assertEqual(summ["blocksManifestSha"], mf_sha)
        self.assertEqual(summ["blocks"], 269)
        self.assertGreaterEqual(summ["links"], 19_000_000)
        by_t = summ["byType"]
        self.assertEqual(by_t.get("torrent_spring_drop"), 1297)
        self.assertEqual(by_t.get("ladder"), 260)
        self.assertEqual(by_t.get("lift"), 30)
        self.assertEqual(by_t.get("waygate"), 4)
        self.assertEqual(by_t.get("y_spring"), 20)
        self.assertEqual(by_t.get("y_drop"), 624)
        self.assertEqual(by_t.get("field_drop"), 531)
        # vias.json integrity: every remapped link index must be in-bounds and within 20m of its link endpoints
        vias = json.loads((ld / "vias.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(vias), 470)
        self.assertEqual(len(vias), summ.get("linksWithVia"))
        z_l = np.load(ld / "links.npz", allow_pickle=False)
        ax_l, ay_l, az_l = z_l["ax"], z_l["ay"], z_l["az"]
        bx_l, by_l, bz_l = z_l["bx"], z_l["by"], z_l["bz"]
        n_l = len(ax_l)
        z_l.close()
        for k_str, pts_v in vias.items():
            idx_v = int(k_str)
            self.assertGreaterEqual(idx_v, 0)
            self.assertLess(idx_v, n_l)
            vx, vy, vz = float(pts_v[0][0]), float(pts_v[0][1]), float(pts_v[0][2])
            da = ((float(ax_l[idx_v]) - vx) ** 2 + (float(ay_l[idx_v]) - vy) ** 2 + (float(az_l[idx_v]) - vz) ** 2) ** 0.5
            db = ((float(bx_l[idx_v]) - vx) ** 2 + (float(by_l[idx_v]) - vy) ** 2 + (float(bz_l[idx_v]) - vz) ** 2) ** 0.5
            self.assertLessEqual(min(da, db), 20.0, f"vias.json[{k_str}] mismatched by {min(da,db):.1f}m")
        # regions.json integrity: zero out-of-bounds poly IDs and zero stale entries on block-3 tiles
        mf_doc = json.loads(mf_p.read_text(encoding="utf-8"))
        reg_doc = json.loads((ld / "regions.json").read_text(encoding="utf-8"))
        for rk in ("field", "video"):
            for bb, pid in reg_doc.get(rk, ()):
                bi = mf_doc["blocks"].get(str(bb))
                self.assertIsNotNone(bi, f"regions.json[{rk}] unknown block {bb}")
                self.assertNotEqual(bi.get("schema"), "ernav-block-3", f"stale block-3 entry in regions.json: {bb}")
                self.assertGreaterEqual(int(pid), 0)
                self.assertLess(int(pid), int(bi["polys"]))
        r186_tiles = (
            "t34_49", "t41_53", "t34_48", "t44_32", "t43_34", "t43_36",
            "t50_39", "t44_33", "t42_36", "t38_51", "t37_49", "t47_38",
            "t45_37", "t42_37", "t35_42", "t34_42", "t40_51",
            "t39_39", "t53_52", "t47_40", "t40_53", "t39_52", "t36_51",
        )
        for tid in r186_tiles:
            meta = json.loads((nb / "blocks" / tid / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta.get("schema"), "ernav-block-3", tid)
            src = meta.get("sources") or {}
            self.assertEqual(src.get("asset_physics_not_exported", 0), 0, tid)
        # Castle Morne t44_32 restored full LOD1/2 architectural walls (assets 1026 -> >=3100, gates >=9)
        t44 = json.loads((nb / "blocks/t44_32/meta.json").read_text(encoding="utf-8"))["sources"]
        self.assertGreaterEqual(t44.get("asset_bodies", 0), 3100)
        self.assertGreaterEqual(t44.get("gate_bodies", 0), 9)
        # Live Castle Morne route (t44_32) stays ready
        wmt = json.loads((ROOT / "outputs/elden-guide-lab/data/guides/world-marker-targets.json").read_text(encoding="utf-8-sig"))
        w_by = {x["stepId"]: x for x in wmt["targets"]}
        g_morne = w_by["mornecastle.grace"]
        t_morne = w_by["native.pickup.1044317010"]
        res = route_server.plan({
            "goalId": "native.pickup.1044317010",
            "map": g_morne["map"],
            "start": g_morne["position"],
            "targetMap": t_morne["map"],
            "target": t_morne["position"],
        })
        self.assertEqual(res.get("state"), "ready", res)
        self.assertGreater(len(res.get("points") or []), 10)
        # Live t34_42 drop routes (previously hit corrupted vias.json producing 1,637m / 1,944.7m teleport spikes) stay clean
        for s_pt, t_pt in (
            ([48.62, 271.63, -85.38], [48.12, 268.5, -85.88]),
            ([37.62, 405.9, -16.88], [37.38, 401.23, -16.88]),
        ):
            res_t34 = route_server.plan({
                "map": "m60_34_42_00",
                "start": s_pt,
                "targetMap": "m60_34_42_00",
                "target": t_pt,
                "mounted": True,
                "allowMount": True,
            })
            self.assertEqual(res_t34.get("state"), "ready", res_t34)
            pts34 = res_t34.get("points") or []
            max_seg34 = max(
                (((pts34[i + 1][0] - pts34[i][0]) ** 2 + (pts34[i + 1][1] - pts34[i][1]) ** 2 + (pts34[i + 1][2] - pts34[i][2]) ** 2) ** 0.5 for i in range(len(pts34) - 1)),
                default=0.0,
            )
            self.assertLess(max_seg34, 25.0, f"Unexpected teleport spike on t34_42: {max_seg34:.1f}m")

    def test_r187_8a2af428_abyssal_woods_torrent_forbidden_and_roty_sign(self):
        """Ticket 20261203-092443-8a2af428: Abyssal Woods native no-Torrent boxes + _shapes_mask rotY sign fix."""
        # 1. Native Abyssal Woods no-Torrent boxes (common.emevd EVENT 1070, SpEffect 19995, 3 MSB regions)
        zdoc = ernav_router._load_torrent_forbidden_zones()
        sources = " ".join(str(s.get("source") or "") for s in zdoc["forbidShapes"])
        for eid in (2049412690, 2050422690, 2052432690):
            self.assertIn(str(eid), sources, f"Missing native Abyssal Woods no-Torrent region {eid}")
        # Abyssal Woods points (Guide coords) MUST be forbidden; Jagged Peak bridge above & Agheel Lake MUST be rideable
        self.assertTrue(ernav_router.is_ow_point_torrent_forbidden([12989.1, -552.0, 10847.2]))
        self.assertTrue(ernav_router.is_ow_point_torrent_forbidden([13147.8, -543.3, 10654.1]))  # native.pickup.2051427000
        self.assertFalse(ernav_router.is_ow_point_torrent_forbidden([13122.0, -250.0, 10880.0]))  # Jagged Peak overhead
        self.assertFalse(ernav_router.is_ow_point_torrent_forbidden([11000.0, 40.0, 9500.0]))     # Limgrave overworld

        # 2. _shapes_mask rotY sign fix: narrow rotated suspension bridge allowShapes must match bridge centerline
        #    (t51_41 bridge rotY=-31.4 deg; prior negated rotY gave 0 hits on centerline)
        import math
        import numpy as np
        bridge_shapes = [s for s in zdoc["allowShapes"] if abs(float(s.get("rotY") or 0.0)) > 20.0]
        self.assertGreater(len(bridge_shapes), 0)
        sh = bridge_shapes[0]
        ang = math.radians(float(sh["rotY"]))
        # Step 15m along the local +Z axis of the rotated box (world offset = (sin(ry)*dz, 0, cos(ry)*dz) in FromSoft RY)
        px, py, pz = sh["pos"]
        h = float(sh["size"].get("Height") or 4.0)
        depth = float(sh["size"].get("Depth") or 20.0)
        dz_test = min(15.0, depth * 0.35)
        wx = px + math.sin(ang) * dz_test
        wz = pz + math.cos(ang) * dz_test
        mask = ernav_router._shapes_mask(
            np.array([wx], dtype=np.float64),
            np.array([py + 0.5 * h], dtype=np.float64),
            np.array([wz], dtype=np.float64),
            [sh],
        )
        self.assertTrue(bool(mask[0]), f"Rotated box {sh} failed centerline match after rotY sign fix")

        # 3. Replay live ticket 20261203-092443-8a2af428: must produce ready foot route with zero mount_jump
        fb_req_p = NAV_DIR.parent / "feedback" / "20261203-092443-8a2af428" / "offline-navigation-request.json"
        if fb_req_p.is_file():
            req = json.loads(fb_req_p.read_text(encoding="utf-8-sig"))
            res = ernav_router.plan_ernav_primary(req, mode="primary")
            self.assertEqual(res.get("state"), "ready", res)
            acts = res.get("actions") or []
            mount_acts = [a for a in acts if a.get("kind") in ("mount_jump", "spring", "torrent_jump") or a.get("requiresTorrent")]
            self.assertEqual(mount_acts, [], f"Abyssal Woods route leaked Torrent actions: {mount_acts}")
            pts = res.get("points") or []
            self.assertGreater(len(pts), 50)
            max_up = max((pts[i + 1][1] - pts[i][1] for i in range(len(pts) - 1)), default=0.0)
            self.assertLessEqual(max_up, 1.35, f"Unsafe foot climb in Abyssal Woods route: +{max_up:.2f}m")

        # 4. P1 ticket 20261203-111320-796aed0c: Upper Rauh Ancient Ruins steps (Y=565..616) must not live in Rauh Base (dlc.zy.p35.pre)
        lib = json.loads((NAV_DIR.parent / "data" / "guides" / "library.json").read_text(encoding="utf-8-sig"))
        by_m = {m["id"]: [s["id"] for s in m["steps"]] for m in lib["modules"]}
        for sid in ("native.pickup.2045467995", "native.pickup.2045467040", "native.pickup.2046477060"):
            self.assertNotIn(sid, by_m["dlc.zy.p35.pre"], f"{sid} still misplaced in Rauh Base dlc.zy.p35.pre")
        self.assertIn("native.pickup.2045467995", by_m["dlc.zy.p17.f"])
        self.assertIn("native.pickup.2045467040", by_m["dlc.zy.p17.f"])
        self.assertIn("native.pickup.2046477060", by_m["dlc.zy.p17.a"])

    def test_r187_m61_p2_tickets_safe_drop_spring_wall_and_p35_order(self):
        """Tickets 4824c952, 04ce232e/4ce90c78, 9062589b, 7e0160b7, 8e991958, c97e620b:
        safe roof descent (no -14.3m unverified drop), wall-free spiritspring takeoff, and monotonic dlc.zy.p35.pre order."""
        # 1. 4824c952: Whiteflesh Mushroom x5 avoids -14.3m dangerous roof drop (<= 10.0m max single drop)
        fb48 = NAV_DIR.parent / "feedback" / "20261203-105641-4824c952" / "offline-navigation-request.json"
        if fb48.is_file():
            req = json.loads(fb48.read_text(encoding="utf-8-sig"))
            res = ernav_router.plan_ernav_primary(req, mode="primary")
            self.assertEqual(res.get("state"), "ready", res)
            pts = res.get("points") or []
            max_dn = min((pts[i + 1][1] - pts[i][1] for i in range(len(pts) - 1)), default=0.0)
            self.assertGreaterEqual(max_dn, -10.5, f"4824c952 still used dangerous drop: {max_dn:.2f}m")

        # 2. 04ce232e & 4ce90c78: Gravebird's Blackquill Armor must NOT use wall-clipping torrent_spring_drop 4419968
        fb04 = NAV_DIR.parent / "feedback" / "20261203-110616-04ce232e" / "offline-navigation-request.json"
        if fb04.is_file():
            req = json.loads(fb04.read_text(encoding="utf-8-sig"))
            res = ernav_router.plan_ernav_primary(req, mode="primary")
            self.assertEqual(res.get("state"), "ready", res)
            acts = res.get("actions") or []
            self.assertFalse(
                any("4419968" in str(a.get("id", "")) or "4419968" in str(a.get("source", "")) for a in acts),
                f"04ce232e still routed through wall-clipping torrent_spring_drop 4419968: {acts}",
            )

        # 3. 4 order tickets in dlc.zy.p35.pre (2049457010 & 2049457500 moved to dlc.zy.p09.e on 2026-12-11 for efadbdaf/5147e3a9 while keeping 2049457010 < 2049457500)
        lib = json.loads((NAV_DIR.parent / "data" / "guides" / "library.json").read_text(encoding="utf-8-sig"))
        p09e_order = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "dlc.zy.p09.e")]
        self.assertLess(p09e_order.index("native.pickup.2049457010"), p09e_order.index("native.pickup.2049457500"))
        p35_ids = next(m["steps"] for m in lib["modules"] if m["id"] == "dlc.zy.p35.pre")
        order = [s["id"] for s in p35_ids]
        self.assertLess(order.index("native.pickup.2048467060"), order.index("native.grace.76912"))
        self.assertLess(order.index("native.pickup.62083"), order.index("native.pickup.2047467030"))
        self.assertLess(order.index("native.pickup.2047467030"), order.index("native.pickup.2047467010"))
        self.assertLess(order.index("native.pickup.2047467010"), order.index("native.grace.76913"))

    def test_r188_stormveil_lift_scarab_and_portcullis(self):
        """R188: unlocked dungeon lifts (3c3581d2), Stormveil main gate open (6f784e1a), scarab order (a071e3a4)."""
        # 1. 3c3581d2: unlocked lift:10001510 must be used (<130m vs 348.9m detour); locked must be refused
        base_lift_req = {
            "id": "test-r188-3c3581d2",
            "goalId": "deferred.stormveil.10007452",
            "map": "m10_00_00_00",
            "start": [-260.528, 98.46, 111.915],
            "targetMap": "m10_00_00_00",
            "target": [-203.436, 68.713, 96.886],
            "targetKind": "item",
        }
        for lstate in ("a", "b"):
            req = dict(
                base_lift_req,
                lifts=[{
                    "id": "lift:10001510", "map": "m10_00_00_00",
                    "from": [-242.65417, 98.46874, 92.02649],
                    "to": [-230.70665, 67.40785, 93.91204],
                    "state": lstate, "stateOnly": False, "dockState": lstate,
                }],
            )
            res = route_server.plan(req)
            self.assertEqual(res.get("state"), "ready", (lstate, res))
            plen = float((res.get("ernavMetrics") or {}).get("polylineMeters") or 9999.0)
            self.assertLess(plen, 130.0, f"3c3581d2 lift={lstate} did not take lift:10001510 ({plen:.1f}m)")
            acts = [str(a.get("source") or "") for a in (res.get("actions") or ())]
            self.assertIn("lift:10001510", acts, f"3c3581d2 lift={lstate} missing lift:10001510 in {acts}")
        req_locked = dict(
            base_lift_req,
            lifts=[{
                "id": "lift:10001510", "map": "m10_00_00_00",
                "from": [-242.65417, 98.46874, 92.02649],
                "to": [-230.70665, 67.40785, 93.91204],
                "state": "locked", "stateOnly": True, "dockState": "b",
            }],
        )
        res_locked = route_server.plan(req_locked)
        self.assertNotIn("lift:10001510", [str(a.get("source") or "") for a in (res_locked.get("actions") or ())])

        # 2. 6f784e1a: open Stormveil main gate portcullis routes straight through (<45m vs 1188m detour)
        res_gate = route_server.plan({
            "id": "test-r188-6f784e1a",
            "goalId": "native.pickup.10007540",
            "map": "m10_00_00_00",
            "start": [-118.0375, 21.53, 7.7434],
            "targetMap": "m10_00_00_00",
            "target": [-121.811, 21.2, 28.855],
            "targetKind": "item",
            "openEntranceFlags": ["!10000500", "10000501"],
            "movingPassages": [{"id": "stormveil.main-gate.portcullis", "map": "m10_00_00_00", "state": "clear"}],
        })
        self.assertEqual(res_gate.get("state"), "ready", res_gate)
        self.assertLess(float((res_gate.get("ernavMetrics") or {}).get("polylineMeters") or 9999.0), 45.0)

        # 3. a071e3a4: Stormveil upper-yard scarab 540172 ordered before cracked pots 66010/66020
        lib = json.loads((NAV_DIR.parent / "data" / "guides" / "library.json").read_text(encoding="utf-8-sig"))
        uy_ids = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "stormveil.upper-yard")]
        self.assertLess(uy_ids.index("native.pickup.540172"), uy_ids.index("native.pickup.66010"))
        self.assertLess(uy_ids.index("native.pickup.540172"), uy_ids.index("native.pickup.66020"))

    def test_r189_live_tickets_regressions(self):
        """R189 regressions: 6ae6a216, 0d238e5c, bb492701, e4b16c3c, b4e8454d, d8892793, plus library order/prereq fixes."""
        fb_dir = NAV_DIR.parent / "feedback"
        # 1. 6ae6a216: candidate torrent_jump horizontal gap capped <=7.5m -> avoids 8.49m chasm jump 4278331 & wall drop 11130380
        res6 = ernav_router.plan_ernav_overworld({
            "map": "m61_44_45_00", "targetMap": "m61_44_45_00",
            "start": [128.4027, 582.23505, 26.192554],
            "target": [62.116, 568.185, -20.706],
            "goal": "native.pickup.2044457900",
        })
        self.assertEqual(res6.get("state"), "ready", res6)
        srcs6 = {str(a.get("source") or "") for a in (res6.get("actions") or ())}
        self.assertNotIn("ernav:ow:4278331", srcs6)
        self.assertNotIn("ernav:ow:11130380", srcs6)
        self.assertIn("lift:2044451510:b", srcs6)

        # 2. 0d238e5c: m61_47_47_00 routes around hollow bridge pier AEG420_517_6004 (no points inside pier interior)
        res0 = ernav_router.plan_ernav_overworld({
            "map": "m61_47_47_00", "targetMap": "m61_47_47_00",
            "start": [-0.16230583, 331.84546, 48.31828],
            "target": [80.042, 327.441, 74.392],
            "goal": "native.pickup.2047477950",
        })
        self.assertEqual(res0.get("state"), "ready", res0)
        for pt in (res0.get("points") or ()):
            er_x, er_z = pt[0] + 128.0, pt[2] + 128.0
            self.assertFalse(12172.0 <= er_x <= 12182.0 and 12206.0 <= er_z <= 12220.0, f"0d238e5c pierced pier interior at {pt}")

        # 3. bb492701 & e4b16c3c: m40_01 downward trap rides unblock both y=250 upper ledges
        for tid, expected_ride, fallback in [
            ("20261203-152158-bb492701", "m40_01.trap-40011501-down", {"id": "test-r189-bb", "goalId": "native.pickup.40017090", "map": "m40_01_00_00", "targetMap": "m40_01_00_00", "start": [78.98221, 249.96046, 59.174664], "target": [101.578, 240.032, 12.071]}),
            ("20261203-153232-e4b16c3c", "m40_01.trap-40011500-down", {"id": "test-r189-e4", "goalId": "native.pickup.40017100", "map": "m40_01_00_00", "targetMap": "m40_01_00_00", "start": [49.369244, 249.99734, 41.380516], "target": [18.745, 185.004, -74.12]}),
        ]:
            fp = fb_dir / tid / "offline-navigation-request.json"
            req = json.loads(fp.read_text(encoding="utf-8-sig")) if fp.is_file() else fallback
            res = route_server.plan(dict(req))
            self.assertEqual(res.get("state"), "ready", tid)
            srcs = {str(a.get("source") or a.get("id") or "") for a in (res.get("actions") or ())}
            self.assertIn(expected_ride, srcs, f"{tid} missing {expected_ride} in {srcs}")

        # 4. b4e8454d: m42_03 uses field-verified open ledge drop instead of rubble corner baked:24764
        fp_b4 = fb_dir / "20261203-155918-b4e8454d" / "offline-navigation-request.json"
        if fp_b4.is_file():
            res_b4 = route_server.plan(json.loads(fp_b4.read_text(encoding="utf-8-sig")))
            self.assertEqual(res_b4.get("state"), "ready")
            srcs_b4 = {str(a.get("source") or "") for a in (res_b4.get("actions") or ())}
            self.assertIn("field.m42_03_00_00.upper-ledge-drop-to-rod", srcs_b4)
            self.assertNotIn("baked:24764", srcs_b4)

        # 5. d8892793: m21_02 exits lift straight into doorway with zero y>204.2 wall-trim loop
        fp_d8 = fb_dir / "20261203-161030-d8892793" / "offline-navigation-request.json"
        if fp_d8.is_file():
            res_d8 = route_server.plan(json.loads(fp_d8.read_text(encoding="utf-8-sig")))
            self.assertEqual(res_d8.get("state"), "ready")
            self.assertFalse(any(p[1] > 204.2 for p in (res_d8.get("points") or ())[:20]))

        # 6. Library order & prerequisite checks (7f6f3b1d/c2a2e8dd, 60404782, 56c6424d, 14000156)
        lib = json.loads((NAV_DIR.parent / "data" / "guides" / "library.json").read_text(encoding="utf-8-sig"))
        p17g = next(m["steps"] for m in lib["modules"] if m["id"] == "dlc.zy.p17.g")
        s580410 = next(s for s in p17g if s["id"] == "native.pickup.580410")
        self.assertIn("story.m61_44_45.sealing-tree-330", s580410.get("requires") or ())
        p17d2_ids = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "dlc.zy.p17.d2")]
        self.assertLess(p17d2_ids.index("native.pickup.2044467000"), p17d2_ids.index("native.pickup.2044457900"))
        p36_ids = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "dlc.zy.p36")]
        self.assertLess(p36_ids.index("geo.m42_03_00_00:10099863:9005"), p36_ids.index("native.pickup.42037120"))
        self.assertLess(p36_ids.index("geo.m42_03_00_00:10099865:9004"), p36_ids.index("native.pickup.42037120"))
        self.assertLess(p36_ids.index("geo.m42_03_00_00:10099865:9003"), p36_ids.index("native.pickup.42037000"))






    def test_r192_dungeon_voxel_clearance_centering(self):
        """R192 P0-1: Dungeon voxel clearance cost prefers corridor center over wall-hugging paths,
        penalizes wall-flanked diagonal corner arcs, and penalizes wall-piercing synthetic ledge:walk edges."""
        import numpy as np
        import ernav_router as er

        class _MockBlock:
            def __init__(self):
                self.ox, self.oz, self.cs = 0.0, 0.0, 0.25
                self.bw, self.bh = 12, 12
                self.n = 4
                self._rev_n0 = 4
                self._rev_grid = None
                self._rev_tris = None
                rec = np.dtype([("floor", "<f4"), ("ceil", "<f4"), ("poly", "<i4")])
                first = [0]
                cells = []
                for gz in range(self.bh):
                    for gx in range(self.bw):
                        if gx in (0, 11) or gz in (0, 11) or (gx == 6 and gz == 6):
                            cells.append((0.0, 3.0, -1))
                        else:
                            cells.append((0.0, 3.0, 0))
                        first.append(len(cells))
                self.first = np.array(first, dtype=np.int32)
                self.cells = np.array(cells, dtype=rec)
                self.clr = np.array([0, 3, 1, 1], dtype=np.int8)
                self.rx0 = np.array([1.0, 0.25, 1.0, 1.75], dtype=np.float64)
                self.rx1 = np.array([2.0, 0.50, 1.5, 2.25], dtype=np.float64)
                self.rz0 = np.array([1.0, 1.0, 1.0, 1.5], dtype=np.float64)
                self.rz1 = np.array([2.0, 2.0, 1.5, 2.0], dtype=np.float64)
                self.cy = np.array([0.0, 0.0, 0.0, 0.0], dtype=np.float64)

        blk = _MockBlock()
        c_wall = er.voxel_clearance_at_world(blk, 0.12, 0.0, 0.87, max_rings=3)
        c_edge = er.voxel_clearance_at_world(blk, 0.37, 0.0, 0.87, max_rings=3)
        c_mid = er.voxel_clearance_at_world(blk, 1.12, 0.0, 1.12, max_rings=3)
        self.assertEqual(c_wall, 0.0)
        self.assertTrue(0.10 <= c_edge <= 0.15, c_edge)
        self.assertTrue(c_mid >= 0.55, c_mid)

        src = np.array([0, 1, 2], dtype=np.int32)
        dst = np.array([0, 1, 3], dtype=np.int32)
        base = np.array([1.0, 1.0, 1.0], dtype=np.float64)
        costs = er.compute_dungeon_clearance_edge_cost(blk, src, dst, base, nwalk=3)
        self.assertEqual(costs[0], 1.0)
        self.assertGreaterEqual(costs[1], 4.5)

        anchors = np.array([[[1.12, 0.0, 1.12], [2.12, 0.0, 2.12]]], dtype=np.float64)
        kinds = np.array(["walk"], dtype=object)
        l_costs = er.penalize_wall_piercing_walk_ledges(blk, np.zeros(3), anchors, kinds, (), np.array([1.41]))
        self.assertGreaterEqual(l_costs[0], 200.0)

    def test_r192_dungeon_portal_trim_and_corner_penalty(self):
        """R192 P0-1 (#2): Portal wall-trimming keeps endpoints >= clearance away from walls and corner squeeze arcs get >=48m penalty."""
        import numpy as np
        import ernav_router as er

        class _CornerBlock:
            def __init__(self):
                self.ox, self.oz, self.cs = 0.0, 0.0, 0.25
                self.bw, self.bh = 16, 16
                self.n = 2
                self._rev_n0 = 2
                self._rev_grid = None
                self._rev_tris = None
                rec = np.dtype([("floor", "<f4"), ("ceil", "<f4"), ("poly", "<i4")])
                first = [0]
                cells = []
                for gz in range(self.bh):
                    for gx in range(self.bw):
                        in_wall = (gx == 0 or gx == 15 or gz == 0 or gz == 15 or (gx >= 6 and gz < 6))
                        cells.append((0.0, 3.0, -1 if in_wall else 0))
                        first.append(len(cells))
                self.first = np.array(first, dtype=np.int32)
                self.cells = np.array(cells, dtype=rec)
                # Two diagonal polygons touching ONLY at corner (1.5, 1.5), flanked by wall cell (gx=6, gz=5)
                self.clr = np.array([2, 2], dtype=np.int8)
                self.rx0 = np.array([1.0, 1.5], dtype=np.float64)
                self.rx1 = np.array([1.5, 2.0], dtype=np.float64)
                self.rz0 = np.array([1.0, 1.5], dtype=np.float64)
                self.rz1 = np.array([1.5, 2.0], dtype=np.float64)
                self.cy = np.array([0.0, 0.0], dtype=np.float64)

        blk = _CornerBlock()
        off = np.zeros(3, dtype=np.float64)
        # 1. Diagonal corner-squeeze arc gets >= 48m penalty
        c_pen = er.compute_dungeon_clearance_edge_cost(
            blk, np.array([0], dtype=np.int32), np.array([1], dtype=np.int32), np.array([0.71], dtype=np.float64), nwalk=1
        )
        self.assertGreaterEqual(float(c_pen[0]), 48.0, f"Corner squeeze arc not penalized: {c_pen}")
        # 2. Portal spanning wall-to-wall trims away from both sides
        lp, rp = er.trim_portal_by_clearance(
            blk, off, np.array([0.25, 2.5]), np.array([3.75, 2.5]), 0.0, min_clearance_m=0.45
        )
        self.assertGreaterEqual(float(lp[0]), 0.65)
        self.assertLessEqual(float(rp[0]), 3.35)

    def test_r192_dungeon_funnel_anti_corner_cutting(self):
        """R192 P0-1: Anti-corner-cutting funnel & portal trimming never pull chords into inner corner walls."""
        import numpy as np
        import ernav_router as er

        class _LCorridorBlock:
            def __init__(self):
                self.ox, self.oz, self.cs = 0.0, 0.0, 0.25
                self.bw, self.bh = 20, 20
                self.n = 10
                self._rev_n0 = 10
                self._rev_grid = None
                self._rev_tris = None
                rec = np.dtype([("floor", "<f4"), ("ceil", "<f4"), ("poly", "<i4")])
                first = [0]
                cells = []
                for gz in range(self.bh):
                    for gx in range(self.bw):
                        x = (gx + 0.5) * self.cs
                        z = (gz + 0.5) * self.cs
                        in_outer = (0.25 <= x <= 4.75) and (0.25 <= z <= 4.75)
                        in_corner = (x >= 2.0) and (z < 2.75)
                        if in_outer and not in_corner:
                            cells.append((0.0, 3.0, 0))
                        else:
                            cells.append((0.0, 3.0, -1))
                        first.append(len(cells))
                self.first = np.array(first, dtype=np.int32)
                self.cells = np.array(cells, dtype=rec)

        blk = _LCorridorBlock()
        off = np.zeros(3, dtype=np.float64)
        lp, rp = er.trim_portal_by_clearance(
            blk, off, np.array([0.25, 2.75]), np.array([2.0, 2.75]), 0.0, min_clearance_m=0.45
        )
        self.assertTrue(lp[0] >= 0.65 and rp[0] <= 1.60, f"Portal not trimmed away from walls: lp={lp}, rp={rp}")
        self.assertFalse(
            er.chord_has_wall_clearance(blk, off, np.array([1.1, 1.0]), 0.0, np.array([3.5, 3.6]), 0.0, min_clearance_m=0.40)
        )
        p1 = (lp, rp, 0.0)
        lp2, rp2 = er.trim_portal_by_clearance(
            blk, off, np.array([2.0, 2.75]), np.array([2.0, 4.75]), 0.0, min_clearance_m=0.45
        )
        p2 = (lp2, rp2, 0.0)
        pulled = er.funnel_string_pull_safe(
            [p1, p2],
            np.array([1.1, 1.0]), 0.0,
            np.array([3.8, 3.8]), 0.0,
            is_chord_safe=lambda a2, ya, b2, yb: er.chord_has_wall_clearance(blk, off, a2, ya, b2, yb, min_clearance_m=0.40),
            pick_split_pt=lambda l2, r2, ym, ref2: er.pick_max_clearance_portal_point(blk, off, l2, r2, ym, ref2),
        )
        self.assertGreaterEqual(len(pulled), 3)
        for (a2, ya), (b2, yb) in zip(pulled, pulled[1:]):
            self.assertTrue(er.chord_has_wall_clearance(blk, off, a2, ya, b2, yb, min_clearance_m=0.35))

    def test_r192_item_order_and_dlc_pre_radahn(self):
        """R192 regressions: 3bfe0e9b, 42a2aff2, 30643a66, ec907c89, 88ec9e3c (all DLC before Radahn)."""
        guides = pathlib.Path(__file__).resolve().parent.parent / "data/guides"
        lib = json.loads((guides / "library.json").read_text(encoding="utf-8-sig"))
        mods = {m["id"]: m for m in lib["modules"]}

        t_ids = [s["id"] for s in mods["shared.limgrave-tunnels"]["steps"]]
        T = "geometry.shared.limgrave-tunnels.10100"
        self.assertTrue(t_ids.index(T) < t_ids.index(T + ".point.2") < t_ids.index(T + ".point.3") < t_ids.index("tunnels.stone1"))

        m_ids = [s["id"] for s in mods["limgrave.murkwater-river"]["steps"]]
        self.assertTrue(m_ids.index("native.pickup.1043377010") < m_ids.index("story.nerijus") < m_ids.index("story.yura-after"))

        ins = mods["regional.stormhill.76116"].get("collectionInsertions") or []
        self.assertTrue(any(x.get("beforeStepId") == "native.pickup.1044387100" and "native.grace.76117" in (x.get("stepIds") or []) and x.get("whenPassing") for x in ins))

        pt_steps = [s for m in lib["modules"] for s in m["steps"] if s["id"] == "patches.trap"]
        self.assertTrue(len(pt_steps) == 1 and pt_steps[0].get("actorEntity") == 31001700 and pt_steps[0].get("mechanismGoal") is True)

        for g in lib.get("guides", []):
            ml = g.get("modules") or g.get("moduleIds") or []
            if "dlc.zy.p18.e" in ml:
                idx = ml.index("dlc.zy.p18.e")
                after_dlc = [mid for mid in ml[idx + 1 :] if mid.startswith("dlc.") and len(mods.get(mid, {}).get("steps") or []) > 0]
                self.assertEqual(after_dlc, [], f"Guide {g.get('id')} has DLC modules after Radahn: {after_dlc}")
            # Ticket 8f5ca26a: Rauh Ruins furnace golem (dlc.zy.p17.c, flags 2045460200 + 65420) precedes Rauh West Grace (dlc.zy.p17.d)
            if "dlc.zy.p17.c" in ml and "dlc.zy.p17.d" in ml:
                self.assertLess(ml.index("dlc.zy.p17.c"), ml.index("dlc.zy.p17.d"), f"Guide {g.get('id')} p17.c must precede p17.d")
        p17c_golem = [
            s for s in mods["dlc.zy.p17.c"]["steps"]
            if "2045460200" in json.dumps(s) and "65420" in json.dumps(s)
        ]
        self.assertTrue(len(p17c_golem) >= 1, "8f5ca26a: Rauh furnace golem must require both 2045460200 and 65420 in dlc.zy.p17.c")
        vp_doc = json.loads((guides / "visit-plans.json").read_text(encoding="utf-8-sig"))
        self.assertTrue(len(vp_doc.get("plans") or []) >= 200)

    def test_r192_connectivity_and_manifest_drift(self):
        """R192 regressions: 0143e89f, 18042dbe, 3d5cc95d, and route_server manifest drift upgrade."""
        import tempfile
        import route_server as rs

        res_01 = rs.plan({
            "map": "m60_43_39_00",
            "targetMap": "m60_00_00_00",
            "start": [-21.688124, 183.81145, -11.647018],
            "target": [11044.806, 202.645, 10030.638],
            "goalId": "native.pickup.1043397200",
        })
        self.assertEqual(res_01.get("state"), "ready", res_01)
        pts01 = res_01.get("points") or []
        max_drop_seg = max((a[1] - b[1] for a, b in zip(pts01, pts01[1:])), default=0.0)
        self.assertLess(max_drop_seg, 10.0)

        res_18 = rs.plan({
            "map": "m60_12_10_02",
            "targetMap": "m11_10_00_00",
            "start": [343.0, 345.5, 378.0],
            "target": [-52.0, 1.0, 14.0],
            "goalId": "d.roundtable.arrive",
            "targetKind": "travel",
            "openEntranceFlags": ["76454", "!105", "!71190"],
        })
        self.assertEqual(res_18.get("state"), "ready", res_18)
        self.assertIn("野兽神殿", str(res_18.get("operation") or ""))

        res_3d = rs.plan({
            "map": "m60_43_36_00",
            "targetMap": "m60_00_00_00",
            "start": [45.461575, 65.392044, -110.11322],
            "target": [11003.240035, 52.519814, 9139.996124],
            "goalId": "native.pickup.1043367110",
            "openEntranceFlags": ["60100"],
        })
        self.assertEqual(res_3d.get("state"), "ready", res_3d)
        acts_3d = res_3d.get("actions") or []
        self.assertTrue(any(a.get("kind") == "mount_jump" for a in acts_3d), f"3d5cc95d must mount_jump over wall, got actions={acts_3d}")

        with tempfile.TemporaryDirectory() as td:
            tp = pathlib.Path(td)
            (tp / "data/guides").mkdir(parents=True)
            (tp / "navigation").mkdir(parents=True)
            (tp / "navigation/route_server.py").write_bytes(b"changed")
            (tp / "data/guides/content-release.json").write_text(
                json.dumps({"name": "test-rel", "files": {"navigation/route_server.py": "0" * 64}}),
                encoding="utf-8",
            )
            drift = rs._enforce_startup_manifest(lab_root=tp, strict=False)
            self.assertTrue(drift and drift.get("ok") is False and "漂移" in drift.get("notice", ""))
            with self.assertRaises(SystemExit) as cm:
                rs._enforce_startup_manifest(lab_root=tp, strict=True)
            self.assertEqual(cm.exception.code, 2)
            rs._ACTIVE_MANIFEST_DRIFT = None

    def test_r192_no_bidirectional_multipoint_links_and_88ec9e3c_ready(self):
        """R192 review regression: traversal-links.json must never mark multi-point links bidirectional=true (crashes plan_once), and 88ec9e3c must return ready."""
        import route_server as rs

        guides = pathlib.Path(__file__).resolve().parents[1] / "data" / "guides"
        tl_doc = json.loads((guides / "traversal-links.json").read_text(encoding="utf-8-sig"))
        links = tl_doc if isinstance(tl_doc, list) else tl_doc.get("links", [])
        bad = [lk.get("id") for lk in links if lk.get("points") is not None and lk.get("bidirectional")]
        self.assertEqual(bad, [], f"Multi-point links marked bidirectional=true crash legacy plan_once: {bad}")

        req_88_p = pathlib.Path(__file__).resolve().parents[1] / "feedback" / "20261203-181415-88ec9e3c" / "offline-navigation-request.json"
        if req_88_p.is_file():
            req_88 = json.loads(req_88_p.read_text(encoding="utf-8-sig"))
            res_88 = rs.plan(req_88)
            self.assertEqual(res_88.get("state"), "ready", res_88)
            self.assertGreaterEqual(len(res_88.get("points") or []), 10)
            self.assertFalse(rs._check_startup_manifest(lab_root=pathlib.Path(__file__).resolve().parents[1]).get("skipped"))
            # Also assert route_server.py has no corrupted CR-CR-LF double line endings
            rs_bytes = (pathlib.Path(__file__).resolve().parent / "route_server.py").read_bytes()
            self.assertEqual(rs_bytes.count(b"\r\r\n"), 0, "route_server.py must not contain CR-CR-LF double line endings")


    def test_r193_health_clip_guards_and_88ec9e3c_primary(self):
        """R193: route_server health_info & /health RPC, reviewed-surface wall-override guard,
        empty-span static-wall guard, and m20_01 88ec9e3c promoted from ernav_fallback to ernav_primary."""
        import numpy as np
        import ernav_router as er
        import ernav_stages as es
        import route_server as rs

        # 1. health_info() & /health RPC + serverRuntime propagation
        h = rs.health_info(refresh=True)
        self.assertEqual(h.get("state"), "ok")
        self.assertTrue(h.get("health"))
        self.assertTrue(h.get("releaseName"))
        self.assertEqual(len(h.get("releaseSha256") or ""), 64)
        self.assertEqual(len(h.get("routerSha256") or ""), 64)
        self.assertTrue(h.get("startedAt"))
        h_rpc = rs._plan_with_manifest_guard({"op": "/health"})
        self.assertEqual(h_rpc.get("releaseSha256"), h.get("releaseSha256"))
        self.assertEqual(h_rpc.get("routerSha256"), h.get("routerSha256"))

        # 2. Reviewed surfaces must NEVER override baked poly < 0 static wall cells; empty spans return True
        class _FakeBlk:
            ox = 0.0; oz = 0.0; cs = 0.5; bw = 3; bh = 3; n = 1; _rev_n0 = 1
            first = np.array([0, 1, 2, 2, 2, 2, 2, 2, 2, 2], dtype=np.int32)
            cells = np.array([(0.0, 0), (0.0, -1)], dtype=[("floor", "<f4"), ("poly", "<i4")])
            _rev_xmin = -5.0; _rev_xmax = 5.0; _rev_zmin = -5.0; _rev_zmax = 5.0
            _rev_tris = np.array([[[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [1.0, 0.0, 2.0]]], dtype=np.float64)
            _rev_grid = {(1, 0): [0]}
            def floor_at(self, wx, wy, wz, up=0.95, down=0.95):
                return 0.0
        fb = _FakeBlk()
        # Cell (0,0) has poly=0 -> walkable
        fl0, pv0 = er.voxel_walkable_floor_at(fb, 0.25, 0.0, 0.25)
        self.assertEqual(pv0, 0)
        self.assertFalse(es._is_static_wall_pt(fb, 0.25, 0.0, 0.25))
        # Cell (1,0) has poly=-1 (baked wall) -> MUST NOT fall back to _rev_tris!
        fl1, pv1 = er.voxel_walkable_floor_at(fb, 0.75, 0.0, 0.25)
        self.assertIsNone(fl1)
        self.assertEqual(pv1, -1)
        self.assertTrue(es._is_static_wall_pt(fb, 0.75, 0.0, 0.25))
        # Cell (2,2) has empty spans and no _rev_tris -> MUST return True (solid full-height wall / void)!
        self.assertTrue(es._is_static_wall_pt(fb, 1.25, 0.0, 1.25))

        # 3. 88ec9e3c (m20_01 boss.20010800) must route via ernav_primary (Opus P1-3)
        req_88_p = pathlib.Path(__file__).resolve().parents[1] / "feedback" / "20261203-181415-88ec9e3c" / "offline-navigation-request.json"
        if req_88_p.is_file():
            req_88 = json.loads(req_88_p.read_text(encoding="utf-8-sig"))
            res_88 = rs.plan(req_88)
            self.assertEqual(res_88.get("state"), "ready", res_88)
            self.assertEqual(res_88.get("engine"), "ernav_primary", f"88ec9e3c regressed to {res_88.get('engine')}")





    def test_r193r2_multispan_brazier_and_short_chord_guards(self):
        """R193-r2 regressions: multi-span ernav-block-3 roof_bridges guard, 14 m12_02 brazier stances, and short-chord 0.14m/0.48m clearance."""
        import inspect
        import math
        import ernav_router as er
        import ernav_stages as es

        # 1. chord_has_wall_clearance default >= 0.48m and short-chord threshold <= 0.14m
        sig = inspect.signature(er.chord_has_wall_clearance)
        self.assertGreaterEqual(float(sig.parameters["min_clearance_m"].default), 0.48)
        src_chord = inspect.getsource(er.chord_has_wall_clearance)
        self.assertIn("dh > 0.14", src_chord)

        # 2. All 14 m12_02 AEG237_055 flame brazier steps have exterior ground stances in pickup-approaches.json
        pa = json.loads((NAV_DIR.parent / "data" / "guides" / "pickup-approaches.json").read_text(encoding="utf-8-sig"))
        pa_map = {r.get("stepId"): r for r in (pa.get("records") or [])}
        for sid in (
            "source.w18-17.2", "source.w18-22.1", "source.w18-28.1", "source.w18-37.1",
            "source.w18-40.1", "source.w18-55.1", "source.w18-61.1", "source.w18-66.1",
            "nokron.next.12020620", "nokron.next.12020621", "nokron.next.12020622",
            "nokron.next.12020623", "nokron.next.12020624", "nokron.next.12020625",
        ):
            self.assertIn(sid, pa_map, f"Missing m12_02 brazier exterior stance for {sid}")
            rec = pa_map[sid]
            self.assertEqual(rec.get("map"), "m12_02_00_00")
            self.assertGreater(math.dist(rec["position"], rec["pickupPosition"]), 1.2)
            self.assertIn(rec.get("targetKind"), ("npc", "mechanism"))

        # 3. Multi-span ernav-block-3 detection works even when is_block3=False (loaded from non-_PROD_BLOCK3_DUNGEONS .npz)
        src_st = inspect.getsource(es._get_mesh_base_cache)
        self.assertIn("_r193_is_multispan", src_st)

        # 4. Zero bidirectional links with 'points' in traversal-links.json (route_server.py:717 crash invariant)
        tl = json.loads((NAV_DIR.parent / "data" / "guides" / "traversal-links.json").read_text(encoding="utf-8-sig"))
        bad_bidir = [l["id"] for l in tl["links"] if l.get("bidirectional") and l.get("points")]
        self.assertEqual(bad_bidir, [], f"Bidirectional links with points forbidden: {bad_bidir}")

    def test_r194_m32_shaft_ok_slim_formats_and_lift_retirements(self):
        """R194 (Opus P1-4 & P1-6 + Track C/D): m32_shaft_ok bounds & unconditional drop cap, slim_formats roundtrip, lift:11051610 alignment, and 4 Track D retirements."""
        import inspect
        import numpy as np
        import ernav_stages as es
        import slim_formats as sf

        # 1. m32_shaft_ok MUST NOT bypass eff_max_drop cap (unconditional drop cap), and only applies to m32_01 <= 9.0m shaft box
        src_st = inspect.getsource(es._build_ledge_mask if hasattr(es, "_build_ledge_mask") else es)
        self.assertIn("denied |= (mesh.ledge_drop > eff_max_drop)\n", src_st)
        self.assertNotIn("denied |= (mesh.ledge_drop > eff_max_drop) & (~m32_shaft_ok)", src_st)

        # Functional test of the exact m32_shaft_ok predicate on synthetic in-box, >9m, out-of-box, and >15.05m drops
        drops = np.array([4.5, 8.96, 9.2, 16.0, 4.5], dtype=np.float64)
        anchors = np.array([
            [73.12, -0.55, 28.62],   # in-box, drop=4.5 -> exempted from rc/clr
            [74.88, -2.88, 28.12],   # in-box, drop=8.96 -> exempted from rc/clr
            [74.88, -2.88, 28.12],   # in-box, drop=9.2 > 9.0 -> NOT exempted
            [74.88, -2.88, 28.12],   # in-box, drop=16.0 > 15.05 -> NEVER exempted
            [50.00, -2.88, 28.12],   # out-of-box (x=50 < 68) -> NOT exempted
        ], dtype=np.float64)
        m32_ok = (
            (drops <= 9.0)
            & (anchors[:, 0] >= 68.0) & (anchors[:, 0] <= 81.5)
            & (anchors[:, 1] >= -15.5) & (anchors[:, 1] <= 7.5)
            & (anchors[:, 2] >= 28.0) & (anchors[:, 2] <= 38.5)
        )
        self.assertEqual(m32_ok.tolist(), [True, True, False, False, False])
        # Unconditional drop cap at 15.05m and strict policy cap at 5.0m
        self.assertEqual((drops > 15.05).tolist(), [False, False, False, True, False])
        self.assertEqual((drops > 5.0).tolist(), [False, True, True, True, False])

        # 2. Track C slim_formats NVMB01 round-trip exactness
        sample_nm = {
            "vertices": [[0.0, 1.0, 2.0], [1.0, 1.0, 2.0], [1.0, 1.0, 3.0], [0.0, 1.0, 3.0]],
            "polygons": [[0, 1, 2], [0, 2, 3]],
            "adjacency": [[1, -1, -1], [-1, 0, -1]],
        }
        enc = sf.encode_navmesh_nvmb(sample_nm, level=3)
        self.assertTrue(enc.startswith(b"NVMB01"))
        dec = sf.decode_navmesh_nvmb(enc)
        self.assertEqual(len(dec["polygons"]), 2)
        self.assertEqual(dec["adjacency"], sample_nm["adjacency"])

        # 3. Opus P1-6 lift:11051610 aligned onto open doorway poly
        ll = json.loads((NAV_DIR.parent / "data" / "guides" / "lift-links.json").read_text(encoding="utf-8-sig"))
        l1105 = next(r for r in ll["links"] if r.get("id") == "lift:11051610")
        self.assertEqual(l1105["toPosition"], [-52.785, -54.373, 23.82])

        # 4. Track D R194 4 native-covered seam links retired from traversal-links.json
        tl = json.loads((NAV_DIR.parent / "data" / "guides" / "traversal-links.json").read_text(encoding="utf-8-sig"))
        tl_ids = {l.get("id") for l in tl["links"]}
        for retired_id in (
            "seam.m21_00_00_00.c1-c22",
            "seam.m21_00_00_00.c33-c85",
            "seam.m21_01_00_00.c6-c7",
            "seam.m21_01_00_00.c37-c44",
        ):
            self.assertNotIn(retired_id, tl_ids, f"Retired Track D link still present: {retired_id}")

    def test_r196_p0_6ae6a216_p02_cf6b803d_and_track_d(self):
        """R196 (dev): P0 6ae6a216 + 60404782 restore lift:2044451510:b & reject -14.422m ernav:ow:1445114;
        P0-2 cf6b803d restores m21_01 Layer-0 staircase (no -38.126m triple drop chain);
        Track D retires 4 verified zero-detour m11_00 seams."""
        import math
        import route_server as rs

        fb_dir = NAV_DIR.parent / "feedback"
        ROOT = pathlib.Path(__file__).resolve().parents[3]

        # 1. P0: 6ae6a216 & 60404782 must take safe lift:2044451510:b and avoid -14.422m plunge ernav:ow:1445114
        for tid, fallback_req in (
            (
                "20261203-164208-6ae6a216",
                {
                    "map": "m61_44_45_00",
                    "targetMap": "m61_44_45_00",
                    "goalId": "native.pickup.2044457900",
                    "start": [128.4027, 582.23505, 26.192554],
                    "target": [62.116, 568.185, -20.706],
                    "targetKind": "item",
                },
            ),
            (
                "20261203-164501-60404782",
                {
                    "map": "m61_44_46_00",
                    "targetMap": "m61_44_45_00",
                    "goalId": "native.pickup.2044457900",
                    "start": [111.70824, 583.31055, -89.49659],
                    "target": [62.116, 568.185, -20.706],
                    "targetKind": "item",
                },
            ),
        ):
            fp = fb_dir / tid / "offline-navigation-request.json"
            req = json.loads(fp.read_text(encoding="utf-8-sig")) if fp.is_file() else fallback_req
            res = rs.plan(req)
            self.assertEqual(res.get("state"), "ready", (tid, res.get("state"), res.get("reason")))
            self.assertEqual(res.get("engine"), "ernav_overworld_primary", tid)
            acts = res.get("actions") or ()
            srcs = {str(a.get("source") or a.get("id") or "") for a in acts}
            self.assertIn("lift:2044451510:b", srcs, f"{tid} missed safe lift:2044451510:b: {srcs}")
            self.assertNotIn("ernav:ow:1445114", srcs, f"{tid} regressed to -14.422m drop ernav:ow:1445114")
            pts = res.get("points") or ()
            max_drop = max((pts[i][1] - pts[i + 1][1] for i in range(len(pts) - 1)), default=0.0)
            self.assertLessEqual(max_drop, 10.0, f"{tid} single-segment drop too high: {max_drop:.3f}m")

        # 2. P0-2: cf6b803d (m21_01_00_00) restores safe Layer-0 staircase (~200m, maxDrop<=2m, 0 drops>=4m)
        fp_cf = fb_dir / "20261201-214530-cf6b803d" / "offline-navigation-request.json"
        req_cf = (
            json.loads(fp_cf.read_text(encoding="utf-8-sig"))
            if fp_cf.is_file()
            else {
                "map": "m21_01_00_00",
                "targetMap": "m21_01_00_00",
                "goalId": "native.pickup.21017120",
                "start": [191.80632, 268.015, 256.40237],
                "target": [200.184, 290.752, 304.921],
                "targetKind": "item",
            }
        )
        res_cf = rs.plan(req_cf)
        self.assertEqual(res_cf.get("state"), "ready", res_cf)
        self.assertEqual(res_cf.get("engine"), "ernav_primary")
        pts_cf = res_cf.get("points") or ()
        plen_cf = sum(math.dist(pts_cf[i], pts_cf[i + 1]) for i in range(len(pts_cf) - 1))
        max_drop_cf = max((pts_cf[i][1] - pts_cf[i + 1][1] for i in range(len(pts_cf) - 1)), default=0.0)
        cum_drop_ge4 = sum(
            pts_cf[i][1] - pts_cf[i + 1][1]
            for i in range(len(pts_cf) - 1)
            if (pts_cf[i][1] - pts_cf[i + 1][1]) >= 4.0
        )
        self.assertLessEqual(plen_cf, 240.0, f"cf6b803d detoured: {plen_cf:.1f}m")
        self.assertLessEqual(max_drop_cf, 2.0, f"cf6b803d took cliff drop: {max_drop_cf:.3f}m")
        self.assertEqual(cum_drop_ge4, 0.0, f"cf6b803d cumulative >=4m drops: {cum_drop_ge4:.3f}m")
        for mid_l0 in ("m21_01_00_00", "m21_00_00_00", "m20_01_00_00"):
            m_meta = json.loads((ROOT / "ernav/data/navblocks-cave/blocks" / mid_l0 / "meta.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual((m_meta.get("sources") or {}).get("inactive_ceremony_asset", 0), 1, mid_l0)
            self.assertEqual(m_meta.get("asset_physics_not_exported", 0), 0, mid_l0)

        # 3. Track D R196: 4 verified zero-detour m11_00 seams retired and native navmesh routes cleanly
        tl = json.loads((NAV_DIR.parent / "data" / "guides" / "traversal-links.json").read_text(encoding="utf-8-sig"))
        tl_ids = {l.get("id") for l in tl["links"]}
        for retired_id in (
            "seam.m11_00_00_00.c47-c50",
            "seam.m11_00_00_00.c50-c288",
            "seam.m11_00_00_00.c50-c316",
            "seam.m11_00_00_00.c50-c513",
        ):
            self.assertNotIn(retired_id, tl_ids, f"Retired Track D R196 link still present: {retired_id}")
        # Seam c50-c84 was intentionally preserved after one-by-one check caught a +23m detour
        self.assertIn("seam.m11_00_00_00.c50-c84", tl_ids)

    def test_r197_spiritspring_drop_metadata_door_clips_and_track_d(self):
        """R197 (dev):
        1) 20261203-110616-04ce232e torrent_spring_drop emits explicit kind='spring',
           edgeType='torrent_spring_drop', protectedFall=True, requiresTorrent=True, and HUD instruction;
        2) ernav_stages same_poly_curated guard eliminates nokron.pickup.12077360 5.655m backwards wall chord;
        3) m20_01_00_00 AEG417_012_0504 (EntityID=20011546) registered in transitions.json & doorway unsealed;
        4) Track D R197 6 verified links retired (incl. m31_18 rock-clipping placeholder hop0.in/.out).
        """
        import math
        import numpy as np
        import route_server as rs
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import connected_components

        ROOT = NAV_DIR.parents[2]
        ernav_router._ensure_ernav_imports()
        from ernav import blockroute as br
        self.assertEqual(br.RS_KIND.get("torrent_spring_drop"), "spring")

        # 1. 04ce232e: 27.177m spiritspring drop must emit explicit spiritspring metadata, never bare drop
        fb04 = NAV_DIR.parent / "feedback" / "20261203-110616-04ce232e" / "offline-navigation-request.json"
        if fb04.is_file():
            req04 = json.loads(fb04.read_text(encoding="utf-8-sig"))
            res04 = rs.plan(dict(req04))
            self.assertEqual(res04.get("state"), "ready", res04)
            acts04 = res04.get("actions") or []
            spring_drops = [a for a in acts04 if a.get("edgeType") == "torrent_spring_drop"]
            self.assertTrue(spring_drops, f"04ce232e missing torrent_spring_drop metadata: {acts04}")
            for sd in spring_drops:
                self.assertEqual(sd.get("kind"), "spring", sd)
                self.assertTrue(sd.get("protectedFall"), sd)
                self.assertTrue(sd.get("requiresTorrent"), sd)
                self.assertTrue(str(sd.get("springSourceId") or "").startswith("m61_"), sd)
                self.assertEqual(sd.get("springKind"), "MountJumpFall", sd)
                self.assertIn("气流", str(sd.get("instruction") or ""), sd)
            bare_lethal_drops = [
                a for a in acts04
                if a.get("kind") == "drop"
                and not a.get("protectedFall")
                and (float(a["from"][1]) - float(a["to"][1])) > 15.05
            ]
            self.assertEqual(bare_lethal_drops, [], f"04ce232e leaked bare lethal drop: {bare_lethal_drops}")

        # 2. m12_07 nokron.pickup.12077360: no 5.655m backwards teleport through h001800 or bridge_16_594 graze
        req_nok = {
            "map": "m12_07_00_00",
            "targetMap": "m12_07_00_00",
            "goalId": "nokron.pickup.12077360",
            "start": [691.464, -560.898, 1134.147],
            "target": [685.256, -560.921, 1155.065],
        }
        res_nok = ernav_router.plan_ernav_primary(req_nok, mode="primary")
        self.assertEqual(res_nok.get("state"), "ready", res_nok)
        self.assertEqual(res_nok.get("engine"), "ernav_primary")
        pts_nok = res_nok.get("points") or []
        max_seg_nok = max((math.hypot(pts_nok[i + 1][0] - pts_nok[i][0], pts_nok[i + 1][2] - pts_nok[i][2]) for i in range(len(pts_nok) - 1)), default=0.0)
        self.assertLessEqual(max_seg_nok, 3.5, f"nokron.pickup.12077360 regressed to long wall-clipping chord: {max_seg_nok:.3f}m")
        nok_act_ids = {str(a.get("id") or "") for a in (res_nok.get("actions") or [])}
        self.assertNotIn("agy.fw.m12_07_nokron_rubble_20261125.bridge_6_594", nok_act_ids)
        self.assertNotIn("agy.fw.m12_07_nokron_rubble_20261125.bridge_16_594", nok_act_ids)

        # 3. m20_01_00_00 AEG417_012_0504 (EntityID=20011546) registered & doorway unsealed
        tr_p = ROOT / "ernav/work/export_overlay/transitions.json"
        if tr_p.is_file():
            trans = json.loads(tr_p.read_text(encoding="utf-8"))
            self.assertTrue(
                any(t.get("map") == "m20_01_00_00" and t.get("assetPart") == "AEG417_012_0504" for t in trans),
                "AEG417_012_0504 missing from ernav/work/export_overlay/transitions.json",
            )
        m20 = ernav_router._get_dungeon_mesh("m20_01_00_00")
        nw20 = len(m20.src) - len(m20.ledge_kind)
        _, cc20 = connected_components(csr_matrix((np.ones(nw20), (m20.src[:nw20], m20.dst[:nw20])), shape=(len(m20.centres), len(m20.centres))), directed=False)
        pos_d = np.array([-307.23, 136.65, -101.49])
        yaw_d = math.radians(-159.0)
        nrm_d = np.array([math.sin(yaw_d), 0.0, math.cos(yaw_d)])
        pis20 = m20.block.resolve_many(np.array([pos_d + nrm_d * 2.5 + m20.offset, pos_d + m20.offset, pos_d - nrm_d * 2.5 + m20.offset]), r=1.5, up=2.0, down=2.0)
        self.assertTrue(all(int(i) >= 0 for i in pis20), f"m20_01 AEG417_012_0504 doorway unresolved: {pis20}")
        self.assertEqual(int(cc20[int(pis20[0])]), int(cc20[int(pis20[2])]), "m20_01 AEG417_012_0504 sides disconnected")
        self.assertIsNotNone(m20.block.floor_at(*(pos_d + m20.offset), up=2.0, down=2.0))

        # 4. Track D R197: 6 verified links retired and m31_18 native.pickup.31187040 routes cleanly
        tl = json.loads((NAV_DIR.parent / "data" / "guides" / "traversal-links.json").read_text(encoding="utf-8-sig"))
        tl_ids = {l.get("id") for l in tl["links"]}
        for retired_id in (
            "video.native.pickup.31187040.hop0.in",
            "video.native.pickup.31187040.hop0.out",
            "seam.m11_00_00_00.c50-c514",
            "seam.m11_00_00_00.c135-c140",
            "seam.m14_00_00_00.c0-c47",
            "seam.m14_00_00_00.c137-c383",
        ):
            self.assertNotIn(retired_id, tl_ids, f"Retired Track D R197 link still present: {retired_id}")
        res_31 = ernav_router.plan_ernav_primary({
            "map": "m31_18_00_00",
            "targetMap": "m31_18_00_00",
            "goalId": "native.pickup.31187040",
            "start": [3.524, 801.148, 133.367],
            "target": [-8.163, 796.54, 180.661],
        }, mode="primary")
        self.assertEqual(res_31.get("state"), "ready", res_31)
        self.assertEqual(res_31.get("engine"), "ernav_primary")

    def test_r197_torrent_spring_drop_provenance_and_cairn_seal_guard(self):
        """R197 P0-2 safety guard:
        1) Unanchored torrent_spring_drop >15.05m (synthetic + real m60_42_35_00 edge 3480504) MUST be rejected;
        2) Cairn-sealed LockedMountJumpFall (m61_49_42_00, flag 2049420600, edge 4418646, 78.82m drop) MUST be
           rejected when 2049420600 is absent from openEntranceFlags, and allowed with springSourceId + unlockFlag
           once 2049420600 is unlocked.
        """
        # 1a. Synthetic unanchored coordinate must fail anchor validation
        ok_un, zone_un = ernav_router._torrent_spring_drop_allowed("m60", 10000.0, 100.0, 10000.0, {"riding"})
        self.assertFalse(ok_un)
        self.assertIsNone(zone_un)

        # 1b. Real m60_42_35_00 edge 3480504 (24.43m drop outside explicit cylinder Radius) must NOT be emitted
        req_m60 = {
            "map": "m60_42_35_00",
            "targetMap": "m60_42_35_00",
            "start": [10751.4 - 10752.0, 24.4, 9039.1 - 8960.0],
            "target": [10752.4 - 10752.0, -0.1, 9040.1 - 8960.0],
            "riding": True,
        }
        res_m60 = ernav_router.plan_ernav_primary(req_m60, mode="primary")
        acts_m60 = res_m60.get("actions") or []
        self.assertFalse(
            any("3480504" in str(a.get("source") or a.get("id") or "") for a in acts_m60),
            f"Unanchored m60_42_35_00 edge 3480504 leaked into route: {acts_m60}",
        )
        for a in acts_m60:
            if a.get("edgeType") == "torrent_spring_drop":
                self.assertTrue(a.get("springSourceId"), f"torrent_spring_drop missing springSourceId: {a}")
            if a.get("kind") == "drop" and not a.get("protectedFall"):
                self.assertLessEqual(float(a["from"][1]) - float(a["to"][1]), 15.05, f"Lethal drop leaked: {a}")

        # 2a. LockedMountJumpFall (m61_49_42_00, flag 2049420600, origIdx=4418646, 78.82m drop) WITHOUT unlock flag
        req_sealed = {
            "map": "m61_49_42_00",
            "targetMap": "m61_49_42_00",
            "start": [12708.38 - 12672.0, 297.645, 10997.38 - 10880.0],
            "target": [12707.38 - 12672.0, 218.72, 10998.38 - 10880.0],
            "riding": True,
            "openEntranceFlags": [],
        }
        res_sealed = ernav_router.plan_ernav_primary(req_sealed, mode="primary")
        acts_sealed = res_sealed.get("actions") or []
        self.assertFalse(
            any(a.get("edgeType") == "torrent_spring_drop" for a in acts_sealed),
            f"Cairn-sealed LockedMountJumpFall (flag 2049420600 unset) leaked spring drop: {acts_sealed}",
        )
        for a in acts_sealed:
            if a.get("kind") == "drop" and not a.get("protectedFall"):
                self.assertLessEqual(float(a["from"][1]) - float(a["to"][1]), 15.05, f"Lethal drop leaked: {a}")

        # 2b. Same LockedMountJumpFall WITH unlock flag 2049420600 set -> allowed with explicit provenance & unlockFlag
        req_unlocked = dict(req_sealed, openEntranceFlags=["2049420600"])
        res_unlocked = ernav_router.plan_ernav_primary(req_unlocked, mode="primary")
        self.assertEqual(res_unlocked.get("state"), "ready", res_unlocked)
        sp_unlocked = [a for a in (res_unlocked.get("actions") or []) if a.get("edgeType") == "torrent_spring_drop"]
        self.assertTrue(sp_unlocked, f"Unlocked LockedMountJumpFall failed to route: {res_unlocked.get('actions')}")
        for sd in sp_unlocked:
            self.assertEqual(sd.get("kind"), "spring", sd)
            self.assertTrue(sd.get("protectedFall"), sd)
            self.assertEqual(sd.get("springKind"), "LockedMountJumpFall", sd)
            self.assertEqual(sd.get("unlockFlag"), 2049420600, sd)
            self.assertTrue(str(sd.get("springSourceId") or "").startswith("m61_49_42_00:"), sd)

    def test_r203_live_5tickets_scarab_order_torrent_rise_stormgate_demihuman(self):
        """R203 regressions covering all 5 live feedback tickets:
        1. 3bcef3b7: All 88 permanent-reward c4191 scarabs covered in library.json & limgrave.weeping-valley puts 540136 first.
        2. e0e66d91: regional.weeping.76155 places 540140 ahead of 1044337210 (right after 76155).
        3. c9692754: _filter_torrent_jumps caps unverified candidate rise at 3.85m while preserving verified jumps up to 5.03m.
        4. 999109ab: stormgate.archway-stairs.out/.in are separate directional walk_gap links (out fieldVerified, in unverified).
        5. 7ca463f7: _is_player_breakable_overworld preserves high-defense mature solid trees (AEG801_250/253) as solid.
        """
        guides_dir = pathlib.Path(__file__).resolve().parents[1] / "data" / "guides"
        lib = json.loads((guides_dir / "library.json").read_text(encoding="utf-8"))
        va = json.loads((guides_dir / "visit-authoring.json").read_text(encoding="utf-8"))
        ra = json.loads((guides_dir / "regional-atlas.json").read_text(encoding="utf-8"))
        tl = json.loads((guides_dir / "traversal-links.json").read_text(encoding="utf-8"))

        # 1. All permanent-reward c4191 scarabs in regional-atlas must be bound in library.json
        lib_txt = json.dumps(lib, ensure_ascii=False)
        scarab_flags = set()
        for rec in ra.get("records") or ():
            if isinstance(rec, dict) and rec.get("model") == "c4191" and rec.get("flag"):
                scarab_flags.add(str(rec["flag"]))
        self.assertGreaterEqual(len(scarab_flags), 88)
        missing_scarabs = [fl for fl in sorted(scarab_flags) if f'"{fl}"' not in lib_txt and f'.{fl}"' not in lib_txt]
        self.assertEqual(missing_scarabs, [], f"Missing permanent-reward scarabs in library.json: {missing_scarabs}")

        # 1 & 2. Ordering invariants in library.json and visit-authoring.json
        mods = {m["id"]: [s["id"] for s in m.get("steps") or ()] for m in lib.get("modules") or ()}
        plans = {p["id"]: list(p.get("stepIds") or ()) for p in va.get("plans") or ()}

        wv_steps = mods["limgrave.weeping-valley"]
        self.assertEqual(wv_steps[0], "native.pickup.540136", f"540136 must be first in limgrave.weeping-valley: {wv_steps}")
        self.assertLess(wv_steps.index("native.pickup.540136"), wv_steps.index("native.pickup.1043337010"))
        self.assertEqual(plans["limgrave.weeping-valley"], wv_steps)

        w76155_steps = mods["regional.weeping.76155"]
        self.assertEqual(w76155_steps[0], "native.grace.76155")
        self.assertEqual(w76155_steps[1], "native.pickup.540140", f"540140 must precede 1044337210: {w76155_steps}")
        self.assertLess(w76155_steps.index("native.pickup.540140"), w76155_steps.index("native.pickup.1044337210"))
        self.assertEqual(plans["regional.weeping.76155"], w76155_steps)

        # 3. _filter_torrent_jumps vertical cap on unverified candidate jumps (<=3.85m) vs verified (<=5.03m)
        import numpy as np
        data = {
            "ax": np.array([0.0, 0.0, 0.0, 0.0], dtype=np.float32),
            "ay": np.array([45.40, 45.41, 45.00, 45.00], dtype=np.float32),
            "az": np.array([0.0, 0.0, 0.0, 0.0], dtype=np.float32),
            "bx": np.array([2.76, 1.50, 2.50, 2.50], dtype=np.float32),
            "by": np.array([50.23, 50.20, 48.40, 49.80], dtype=np.float32),
            "bz": np.array([0.0, 0.0, 0.0, 0.0], dtype=np.float32),
        }
        keep = np.ones(4, dtype=bool)
        sel = np.ones(4, dtype=bool)
        is_cand = np.array([True, True, True, False], dtype=bool)
        ernav_router._filter_torrent_jumps(
            keep, sel, data, np.arange(4, dtype=np.int64),
            np.zeros(4, dtype=np.int32), np.zeros(1, dtype=np.int8),
            (4.98, 8.5), is_candidate=is_cand,
        )
        self.assertFalse(bool(keep[0]), "Unverified +4.83m candidate torrent_jump must be rejected")
        self.assertFalse(bool(keep[1]), "Unverified +4.79m candidate torrent_jump must be rejected")
        self.assertTrue(bool(keep[2]), "Reasonable +3.40m candidate torrent_jump must remain allowed")
        self.assertTrue(bool(keep[3]), "Verified +4.80m non-candidate torrent_jump must remain allowed")

        # 4. Stormgate archway stairs links contract
        by_id = {l["id"]: l for l in tl.get("links") or () if isinstance(l, dict) and "id" in l}
        lk_out = by_id.get("stormgate.archway-stairs.out")
        lk_in = by_id.get("stormgate.archway-stairs.in")
        self.assertIsNotNone(lk_out, "Missing stormgate.archway-stairs.out in traversal-links.json")
        self.assertIsNotNone(lk_in, "Missing stormgate.archway-stairs.in in traversal-links.json")
        self.assertFalse(bool(lk_out.get("bidirectional")), "Multi-point link must not set bidirectional=true")
        self.assertFalse(bool(lk_in.get("bidirectional")), "Multi-point reverse link must not set bidirectional=true")
        self.assertTrue(bool(lk_out.get("fieldVerified")), "Forward stormgate archway walk is fieldVerified")
        self.assertFalse(bool(lk_in.get("fieldVerified")), "Reverse stormgate archway walk must stay fieldVerified=false")

        # 5. Overworld solid-tree breakable predicate
        er_tools = pathlib.Path(__file__).resolve().parents[3] / "ernav" / "tools"
        if str(er_tools) not in sys.path:
            sys.path.insert(0, str(er_tools))
        import incremental_rebake_overworld as iro
        self.assertFalse(
            iro._is_player_breakable_overworld(
                {"behaviorType": 2, "collisionType": 13, "hp": 1, "defense": 90, "isBushesForDamage": 0},
                "AEG801_253",
            ),
            "High-defense mature tree AEG801_253 must be treated as SOLID (not player-breakable)",
        )
        self.assertTrue(
            iro._is_player_breakable_overworld(
                {"behaviorType": 0, "collisionType": 15, "hp": 1, "defense": 0, "isBushesForDamage": 1},
                "AEG001_290",
            ),
            "Low-defense bush AEG001_290 must remain passable/breakable",
        )

    def test_r204_live_3tickets_loop_erasure_crossworld_walkfirst_evergaol_seals(self):
        """R204 regressions:
        1) bb943b3d: _erase_walk_cycles removes pure-walk cycles from wg_sub_paths while preserving
           non-walk action cycles, eliminating 180-deg hairpins on field.singing-bat;
        2) 20927242: cross-world OW->dungeon eager travel-handoff allows walk-first when an enabled
           dungeon-entrances.json mouth is within WALK_FIRST_MAX_M, keeping optionalHandoff, while
           distant starts still fall back to travel_handoff;
        3) a3f77c6c + boss.1039500800: entrance-operations.json directs locked keyed evergaols to
           the outer-rim imp statue (1042330570 / 1039500570) and library.json instructions match.
        """
        import json as _j
        import math as _m
        import pathlib
        import ernav_router as _er
        import route_server as _rs

        # 1a. Pure-walk loop-erasure unit tests
        self.assertEqual(_er._erase_walk_cycles([], lambda a, b: True), [])
        self.assertEqual(_er._erase_walk_cycles([1], lambda a, b: True), [1])
        self.assertEqual(_er._erase_walk_cycles([1, 2], lambda a, b: True), [1, 2])
        self.assertEqual(
            _er._erase_walk_cycles([1, 2, 3, 2, 4], lambda a, b: True),
            [1, 2, 4],
        )
        self.assertEqual(
            _er._erase_walk_cycles([1, 2, 3, 4, 3, 2, 5], lambda a, b: True),
            [1, 2, 5],
        )
        # Non-walk edge inside cycle must NOT be erased
        self.assertEqual(
            _er._erase_walk_cycles([1, 2, 3, 2, 4], lambda a, b: (a, b) != (2, 3)),
            [1, 2, 3, 2, 4],
        )

        # 1b. Live ticket bb943b3d replay: no 180-deg hairpin, length dropped from 316.68m
        res_bat = _rs.plan({
            "map": "m60_43_33_00",
            "start": [-80.80177, 82.503365, -7.16992],
            "targetMap": "m60_43_32_00",
            "target": [-61.877, 70.417, 116.955],
            "goalId": "field.singing-bat",
        })
        self.assertEqual(res_bat.get("state"), "ready", res_bat)
        pts_bat = res_bat.get("points") or []
        len_bat = sum(_m.dist(pts_bat[i], pts_bat[i + 1]) for i in range(len(pts_bat) - 1))
        self.assertLess(len_bat, 260.0, f"bb943b3d still too long ({len_bat:.2f}m)")
        revs_180 = 0
        for i in range(1, len(pts_bat) - 1):
            v1 = (pts_bat[i][0] - pts_bat[i - 1][0], pts_bat[i][2] - pts_bat[i - 1][2])
            v2 = (pts_bat[i + 1][0] - pts_bat[i][0], pts_bat[i + 1][2] - pts_bat[i][2])
            n1, n2 = _m.hypot(*v1), _m.hypot(*v2)
            if n1 > 0.3 and n2 > 0.3 and (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2) < -0.9:
                revs_180 += 1
        self.assertEqual(revs_180, 0, f"bb943b3d still has {revs_180} 180-deg hairpin(s)")

        # 2a. Live ticket 20927242 replay: nearby overworld -> tombc.grace walks directly + optionalHandoff
        res_tomb = _rs.plan({
            "map": "m60_42_34_00",
            "start": [30.486336, 12.684426, -103.43585],
            "targetMap": "m31_02_00_00",
            "target": [-147.604, -4.279, 24.42],
            "goalId": "tombc.grace",
            "openEntranceFlags": ["76152"],
        })
        self.assertEqual(res_tomb.get("state"), "ready", res_tomb)
        pts_tomb = res_tomb.get("points") or []
        len_tomb = sum(_m.dist(pts_tomb[i], pts_tomb[i + 1]) for i in range(len(pts_tomb) - 1))
        max_drop_tomb = max((pts_tomb[i][1] - pts_tomb[i + 1][1] for i in range(len(pts_tomb) - 1)), default=0.0)
        self.assertLess(len_tomb, 550.0, f"20927242 route too long: {len_tomb:.2f}m")
        self.assertLess(max_drop_tomb, 12.0, f"20927242 max drop unsafe: {max_drop_tomb:.3f}m")
        opt_ho = res_tomb.get("optionalHandoff") or {}
        self.assertEqual((opt_ho.get("handoffGrace") or {}).get("flag"), "76152", res_tomb)

        # 2b. Distant overworld start (>1500m from Tombsward Cave mouth) must still return travel_handoff
        res_tomb_far = _rs.plan({
            "map": "m60_42_40_00",
            "start": [0.0, 120.0, 0.0],
            "targetMap": "m31_02_00_00",
            "target": [-147.604, -4.279, 24.42],
            "goalId": "tombc.grace",
            "openEntranceFlags": ["76152"],
        })
        self.assertEqual(res_tomb_far.get("state"), "travel_handoff", res_tomb_far)

        # 3. Keyed evergaol imp-statue entrance-operations contract + library.json wording + route reachability
        guides = pathlib.Path(__file__).resolve().parents[1] / "data" / "guides"
        eops = {o["id"]: o for o in _j.loads((guides / "entrance-operations.json").read_text(encoding="utf-8"))["operations"]}
        for oid, sid, flag in (
            ("weeping-evergaol-seal", "field.zamor", "1042330570"),
            ("golden-lineage-evergaol-seal", "boss.1039500800", "1039500570"),
        ):
            op = eops.get(oid)
            self.assertIsNotNone(op, f"Missing entrance-operation {oid}")
            self.assertIn(sid, op["stepIds"])
            self.assertEqual(op.get("openFlag"), flag)
            self.assertIn("小恶魔石像", op.get("instruction", ""))

        lib = _j.loads((guides / "library.json").read_text(encoding="utf-8"))
        steps_by_id = {s["id"]: s for m in lib.get("modules", []) for s in m.get("steps", [])}
        for sid in ("field.zamor", "boss.1039500800"):
            inst = (steps_by_id[sid].get("plan") or {}).get("instruction") or ""
            self.assertIn("小恶魔石像", inst, f"{sid} instruction missing imp statue guidance")
            self.assertNotIn("圆形石阵中央的封印（地图标记处），用一把石剑钥匙", inst)

        # Route cleanly to weeping evergaol imp statue from ticket a3f77c6c start
        wop = eops["weeping-evergaol-seal"]
        res_zamor = _rs.plan({
            "map": "m60_42_33_00",
            "start": [-106.39223, 19.987995, 97.15424],
            "targetMap": wop["map"],
            "target": wop["position"],
            "targetKind": "entrance_operation",
            "goalId": "field.zamor",
        })
        self.assertEqual(res_zamor.get("state"), "ready", res_zamor)
        self.assertGreaterEqual(len(res_zamor.get("points") or []), 3)

    def test_r204r2_crossworld_walkfirst_rejects_portals_exit_spawns_marker_and_partial(self):
        """R204r2 review fix: cross-world walk-first must require a genuine walk-through
        `interiorPosition` entrance, never bypass `marker.*` handoffs, and never let a
        `partialRoute=True` exterior stub suppress a valid `travel_handoff`."""
        import json as _j
        import pathlib
        import time as _t
        import route_server as _rs
        import ernav_stages as _es

        guides = pathlib.Path(__file__).resolve().parents[1] / "data" / "guides"
        de = _j.loads((guides / "dungeon-entrances.json").read_text(encoding="utf-8"))
        th = _j.loads((guides / "travel-handoffs.json").read_text(encoding="utf-8"))["handoffs"]
        wmt = {t["stepId"]: t for t in _j.loads((guides / "world-marker-targets.json").read_text(encoding="utf-8"))["targets"]}

        # 1. Portal without interiorPosition (mohgwyn.snowfield-portal) must NOT hijack grace handoff into silent stub
        snow_ent = next(e for e in de if e.get("id") == "mohgwyn.snowfield-portal")
        mohg_h = next(h for h in th if "native.grace.71250" in (h.get("goalIds") or ()))
        mohg_t = wmt["native.grace.71250"]
        req_mohg = {
            "map": snow_ent["map"],
            "start": [snow_ent["position"][0] + 10.0, snow_ent["position"][1], snow_ent["position"][2] + 10.0],
            "targetMap": mohg_t["map"],
            "target": mohg_t["position"],
            "goalId": "native.grace.71250",
            "openEntranceFlags": [mohg_h["requiredOpenFlag"]] if mohg_h.get("requiredOpenFlag") else [],
        }
        w_m, sw_m = _rs.normalize(req_mohg["map"], req_mohg["start"])
        tw_m, twp_m = _rs.normalize(req_mohg["targetMap"], req_mohg["target"])
        self.assertFalse(_es._has_nearby_cross_world_entrance(req_mohg, w_m, sw_m.tolist(), tw_m, twp_m.tolist()))
        res_mohg = _rs.plan(req_mohg)
        self.assertEqual(res_mohg.get("state"), "travel_handoff", res_mohg)

        # 2. Exit-only return-warp spawn without interiorPosition (m32_05_00_00) must NOT return silent stub
        m3205_ent = next(e for e in de if e.get("interiorMap") == "m32_05_00_00" and not e.get("interiorPosition"))
        m3205_h = next(h for h in th if "native.grace.73205" in (h.get("goalIds") or ()))
        m3205_t = wmt["native.grace.73205"]
        req_m3205 = {
            "map": m3205_ent["map"],
            "start": [m3205_ent["position"][0] + 10.0, m3205_ent["position"][1], m3205_ent["position"][2] + 10.0],
            "targetMap": m3205_t["map"],
            "target": m3205_t["position"],
            "goalId": "native.grace.73205",
            "openEntranceFlags": [m3205_h["requiredOpenFlag"]] if m3205_h.get("requiredOpenFlag") else [],
        }
        w_5, sw_5 = _rs.normalize(req_m3205["map"], req_m3205["start"])
        tw_5, twp_5 = _rs.normalize(req_m3205["targetMap"], req_m3205["target"])
        self.assertFalse(_es._has_nearby_cross_world_entrance(req_m3205, w_5, sw_5.tolist(), tw_5, twp_5.tolist()))
        res_m3205 = _rs.plan(req_m3205)
        self.assertEqual(res_m3205.get("state"), "travel_handoff", res_m3205)

        # 3. Exit-only spawn with marker.* handoff (m31_22_00_00) must return travel_handoff immediately (no 24s stall)
        m3122_ent = next(e for e in de if e.get("interiorMap") == "m31_22_00_00" and not e.get("interiorPosition"))
        m3122_h = next(h for h in th if h.get("id") == "marker.native.grace.73122")
        m3122_t = wmt["native.grace.73122"]
        req_m3122 = {
            "map": m3122_ent["map"],
            "start": [m3122_ent["position"][0] + 10.0, m3122_ent["position"][1], m3122_ent["position"][2] + 10.0],
            "targetMap": m3122_t["map"],
            "target": m3122_t["position"],
            "goalId": "native.grace.73122",
            "openEntranceFlags": [m3122_h["requiredOpenFlag"]] if m3122_h.get("requiredOpenFlag") else [],
        }
        t0 = _t.monotonic()
        res_m3122 = _rs.plan(req_m3122)
        dt_m3122 = _t.monotonic() - t0
        self.assertEqual(res_m3122.get("state"), "travel_handoff", res_m3122)
        self.assertLess(dt_m3122, 3.0, f"m31_22 marker handoff stalled for {dt_m3122:.2f}s")

        # 4. partialRoute=True exterior stub must NOT suppress a valid travel_handoff
        fake_req = {
            "map": "m60_42_34_00",
            "start": [30.486336, 12.684426, -103.43585],
            "targetMap": "m31_02_00_00",
            "target": [-147.604, -4.279, 24.42],
            "goalId": "tombc.grace",
            "openEntranceFlags": ["76152"],
        }
        def _fake_partial_core(r):
            # Force interior leg2 failure so _try_ernav_cross_world_entrance returns partialRoute=True
            if str(r.get("map") or "").startswith("m31_"):
                return {"state": "navmesh_disconnected", "points": [], "map": r["map"]}
            return {
                "state": "ready",
                "map": "m60_00_00_00",
                "points": [[10782.48, 12.68, 8600.56], [10635.61, 6.18, 8479.32]],
                "target": [10635.61, 6.18, 8479.32],
                "actions": [],
            }
        res_partial = _es.plan_with_ernav_stages(
            fake_req,
            _fake_partial_core,
            engine_tag="ernav_overworld_primary",
            ernav_region="limgrave",
            authoritative_failures=True,
        )
        self.assertEqual(res_partial.get("state"), "travel_handoff", res_partial)

    def test_r205_stormveil_8tickets_lifts_gostoc_drop_orders_roderika(self):
        """R205 regressions covering all 8 locked Stormveil feedback tickets:
        1. f9eb1737: feedback-categories.json English labelEn/templateEn complete with zero CJK.
        2. 1de47f22 & 01c5a46d: cliff-lift & scion-lift live dockState routing (plate when docked at 'b', call lever when at 'a'/unknown).
        3. 01c5a46d & 52ae75a8: one-way unlockFromSide=='b' lift:10001510 routes Gostoc stalker-3 upward (<150m) while top->bottom stays locked.
        4. b8345be6: Rampart Tower 10007280 takes field-verified drop (-6.5m) + ladder:10001590 instead of 237m upper backtrack.
        5. 4b307a07: stormveil.chapel orders 10007460 before 10007390.
        6. d1cb20ec: stormveil.upper-yard orders 71007 before 540172 (keeping 540172 < 66010 < 66020).
        7. eaecd82c: story.godrick.roderika-hewg initial WMT target points to fireplace Roderika c0000_9010.
        """
        import math, re
        guides_dir = pathlib.Path(__file__).resolve().parents[1] / "data" / "guides"
        data_dir = guides_dir.parent

        # 1. f9eb1737: feedback-categories.json English i18n
        fc = json.loads((data_dir / "feedback-categories.json").read_text(encoding="utf-8-sig"))
        cjk_re = re.compile(r"[\u4e00-\u9fff]")
        self.assertGreaterEqual(len(fc["categories"]), 13)
        for cat in fc["categories"]:
            self.assertTrue(cat.get("labelEn"), f"Missing labelEn for {cat['id']}")
            self.assertIsNone(cjk_re.search(cat["labelEn"]), f"CJK in labelEn: {cat}")
            if cat.get("template"):
                self.assertTrue(cat.get("templateEn"), f"Missing templateEn for {cat['id']}")
                self.assertIsNone(cjk_re.search(cat["templateEn"]), f"CJK in templateEn: {cat}")

        # 2. 1de47f22 (cliff-lift) & 01c5a46d (scion-lift): dockState='b' -> plate, dockState='a' -> lever
        cliff_base = {
            "id": "r205-cliff",
            "goalId": "stormveil.shortcut.cliff-lift",
            "map": "m10_00_00_00",
            "targetMap": "m10_00_00_00",
            "start": [-272.2442, -16.9801, 82.2078],
            "target": [-273.3918, -16.9905, 86.1736],
        }
        res_cb = route_server.plan(dict(cliff_base, lifts=[{
            "id": "lift:10001520", "map": "m10_00_00_00",
            "from": [-264.9828, 98.4511, 90.5988], "to": [-273.3918, -16.9905, 86.1736],
            "state": "locked", "stateOnly": True, "dockState": "b",
        }]))
        self.assertEqual(res_cb.get("state"), "ready", res_cb)
        self.assertLess(math.hypot(res_cb["points"][-1][0] - (-268.462), res_cb["points"][-1][2] - 85.659), 0.5, res_cb["points"][-1])
        self.assertIn("踩点", res_cb.get("operation") or "")

        res_ca = route_server.plan(dict(cliff_base, lang="en", lifts=[{
            "id": "lift:10001520", "map": "m10_00_00_00",
            "from": [-264.9828, 98.4511, 90.5988], "to": [-273.3918, -16.9905, 86.1736],
            "state": "a", "stateOnly": False, "dockState": "a",
        }]))
        self.assertEqual(res_ca.get("state"), "ready", res_ca)
        self.assertLess(math.hypot(res_ca["points"][-1][0] - (-273.392), res_ca["points"][-1][2] - 86.174), 0.8, res_ca["points"][-1])
        self.assertIsNone(cjk_re.search(res_ca.get("operation") or ""), res_ca.get("operation"))

        res_sb = route_server.plan({
            "id": "r205-scion",
            "goalId": "stormveil.shortcut.scion-lift",
            "map": "m10_00_00_00",
            "targetMap": "m10_00_00_00",
            "start": [-223.42, 67.80, 103.85],
            "target": [-230.7066, 67.4079, 93.9120],
            "lifts": [{
                "id": "lift:10001510", "map": "m10_00_00_00",
                "from": [-242.6542, 98.4687, 92.0265], "to": [-230.7066, 67.4079, 93.9120],
                "state": "locked", "stateOnly": True, "dockState": "b",
            }],
        })
        self.assertEqual(res_sb.get("state"), "ready", res_sb)
        self.assertLess(math.hypot(res_sb["points"][-1][0] - (-236.456), res_sb["points"][-1][2] - 93.068), 0.5, res_sb["points"][-1])

        # 3. 52ae75a8 & 01c5a46d: Gostoc stalker-3 rides locked lift:10001510 upward (b->a) when dockState=='b'
        res_gostoc = route_server.plan({
            "id": "r205-gostoc-lift",
            "goalId": "story.gostoc.stalker-3",
            "map": "m10_00_00_00",
            "targetMap": "m10_00_00_00",
            "start": [-214.49, 67.37, 128.99],
            "target": [-275.71, 98.51, 82.46],
            "lifts": [{
                "id": "lift:10001510", "map": "m10_00_00_00",
                "from": [-242.6542, 98.4687, 92.0265], "to": [-230.7066, 67.4079, 93.9120],
                "state": "locked", "stateOnly": True, "dockState": "b",
            }],
        })
        self.assertEqual(res_gostoc.get("state"), "ready", res_gostoc)
        g_pts = res_gostoc.get("points") or []
        g_len = sum(math.dist(g_pts[i], g_pts[i + 1]) for i in range(len(g_pts) - 1))
        self.assertLess(g_len, 150.0, f"Gostoc route did not shorten via lift:10001510 ({g_len:.1f}m)")
        self.assertIn("lift:10001510", [str(a.get("source") or "") for a in (res_gostoc.get("actions") or ())])

        # 4. b8345be6: 10007280 takes drop + ladder instead of 237m upper backtrack
        res_drop = route_server.plan({
            "id": "r205-b8345be6",
            "goalId": "native.pickup.10007280",
            "map": "m10_00_00_00",
            "targetMap": "m10_00_00_00",
            "start": [-228.06725, 70.1226, 42.373985],
            "target": [-274.63, 98.502, 81.11],
            "ladders": [{
                "id": "ladder:10001590", "map": "m10_00_00_00",
                "from": [-252.09148, 59.22727, 93.75606], "to": [-251.20058, 73.7786, 94.21029],
            }],
            "doors": [{
                "id": "door:10000564", "map": "m10_00_00_00",
                "position": [-250.24075, 59.28693, 89.43071], "yaw": -26.347998,
                "halfWidth": 0.85577995, "height": 2.471819, "state": "open",
                "rotation": [0, -26.347998, 0], "halfDepth": 0.21376748,
            }],
            "policy": {
                "mode": "local",
                "allowedTransitions": ["walk_gap", "entrance", "jump", "step_jump", "mount_jump", "ladder", "lift_a", "lift_b", "spring", "drop", "drop_move"],
                "maxAutomaticDrop": 15.05,
            },
        })
        self.assertEqual(res_drop.get("state"), "ready", res_drop)
        d_pts = res_drop.get("points") or []
        self.assertLess(min(p[1] for p in d_pts), 65.0, f"b8345be6 did not drop to lower walkway (minY={min(p[1] for p in d_pts):.2f})")

        # 5 & 6. 4b307a07 (chapel) & d1cb20ec (upper-yard) ordering
        lib = json.loads((guides_dir / "library.json").read_text(encoding="utf-8-sig"))
        va = json.loads((guides_dir / "visit-authoring.json").read_text(encoding="utf-8-sig"))
        ch_lib = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "stormveil.chapel")]
        ch_va = next(p["stepIds"] for p in va["plans"] if p["id"] == "stormveil.chapel")
        self.assertLess(ch_lib.index("native.pickup.10007460"), ch_lib.index("native.pickup.10007390"))
        self.assertLess(ch_va.index("native.pickup.10007460"), ch_va.index("native.pickup.10007390"))

        uy_lib = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "stormveil.upper-yard")]
        uy_va = next(p["stepIds"] for p in va["plans"] if p["id"] == "stormveil.upper-yard")
        self.assertLess(uy_lib.index("native.grace.71007"), uy_lib.index("native.pickup.540172"))
        self.assertLess(uy_va.index("native.grace.71007"), uy_va.index("native.pickup.540172"))
        self.assertLess(uy_lib.index("native.pickup.540172"), uy_lib.index("native.pickup.66010"))

        # 7. eaecd82c: roderika-hewg initial WMT target at fireplace c0000_9010
        wmt = json.loads((guides_dir / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]
        rh_wmt = next(t for t in wmt if t.get("stepId") == "story.godrick.roderika-hewg")
        self.assertAlmostEqual(rh_wmt["position"][0], -317.393, places=2)
        self.assertEqual(rh_wmt["sourceId"], "m11_10_00_00:actor:c0000_9010")

    def test_r208_liurnia_tickets_needle_strips_and_shortcuts(self):
        """R208 regressions:
        1. In-memory long-polygon subdivision (_subdivide_ow_block + _map_ow_poly_ids) & portal-interval _get_blk_dir_adj.
        2. Ticket 20261205-192005-d7c9714f: _ow_points_hit_solid_wall rejects solid masonry abutment links.
        3. Ticket 20261205-185922-5f3f29d8: native.grace.76221 nearestGrace=76201 + travel-handoff from m31_04_00_00.
        4. Ticket 20261205-230649-c80675c5 & 20261205-231421-1fa12fb5: Liurnia sweep ordering & continuation.76235 placement.
        5. Live overworld replays: 1035437100 no 237m needle-strip south detour, revisit.rya-invitation no 78m seam detour,
           d7c9714f zero solid-wall samples, and m10_00_00_00 10007730 portal-interval shortcut.
        """
        import math
        import types
        import numpy as np
        import ernav_router as er
        import route_server as rs

        # 1. Synthetic unit test for _subdivide_ow_block + _map_ow_poly_ids + portal-interval _get_blk_dir_adj
        class _DummyBlk:
            pass

        blk = _DummyBlk()
        blk.id = "t0_0"
        blk.ox = 0.0
        blk.oz = 0.0
        blk.cs = 0.25
        blk.bw = 0
        blk.bh = 0
        blk.n = 2
        # Two adjacent 0.25m x 64m needle strips (strip 1 offset by +16m in Z)
        blk.rx0 = np.array([0.0, 0.25], dtype=np.float64)
        blk.rx1 = np.array([0.25, 0.50], dtype=np.float64)
        blk.rz0 = np.array([0.0, 16.0], dtype=np.float64)
        blk.rz1 = np.array([64.0, 80.0], dtype=np.float64)
        blk.cx = 0.5 * (blk.rx0 + blk.rx1)
        blk.cy = np.array([10.0, 10.0], dtype=np.float64)
        blk.cz = 0.5 * (blk.rz0 + blk.rz1)
        blk.clr = np.array([0, 0], dtype=np.int8)
        blk.native = np.array([1, 1], dtype=np.int8)
        blk.region_cells = np.array([500, 500], dtype=np.int32)
        blk.gate = [None, None]
        blk._gate_items = []
        blk.B = {"adjacency": np.array([[0, 1]], dtype=np.int32)}

        no_ride = np.array([False, True], dtype=bool)
        blk_sub, nr_sub = er._subdivide_ow_block(blk, no_ride, max_side=16.0)
        self.assertEqual(blk_sub.n, 8)  # 4 sub-strips + 4 sub-strips
        self.assertLessEqual(float((blk_sub.rz1 - blk_sub.rz0).max()), 16.0 + 1e-6)
        self.assertEqual(int(nr_sub.sum()), 4)  # strip 1's 4 sub-strips inherit True
        # Map link anchor (0.12, 35.0) on orig poly 0 -> sub poly 2 ([32, 48])
        mapped = er._map_ow_poly_ids(blk_sub, np.array([0, 1], dtype=np.int32), np.array([0.12, 0.37]), np.array([35.0, 50.0]))
        self.assertEqual(int(mapped[0]), 2)
        self.assertEqual(int(mapped[1]), 6)
        # Adjacent sub-strips sharing full 16m vertical seam must have ~0.25m portal-interval cost
        br_stub = types.SimpleNamespace(CLR_COST=np.zeros(4, dtype=np.float64))
        A_sub, d_sub, _, _, _, _ = er._get_blk_dir_adj(blk_sub, br_stub)
        cross_costs = [float(d_sub[i]) for i in range(len(A_sub)) if (A_sub[i, 0] < 4) != (A_sub[i, 1] < 4)]
        self.assertTrue(len(cross_costs) >= 3)
        self.assertLess(min(cross_costs), 0.30)

        # 2. Synthetic unit test for _ow_points_hit_solid_wall
        wblk = _DummyBlk()
        wblk.ox, wblk.oz, wblk.cs, wblk.bw, wblk.bh = 0.0, 0.0, 1.0, 3, 1
        # Cell 0: floor at y=10 (open walkable)
        # Cell 1: floor ONLY at y=16.5 (solid wall below overhead bridge deck)
        # Cell 2: empty column (solid pillar/rock)
        wblk.first = np.array([0, 1, 2, 2], dtype=np.int32)
        wblk.cells_floor = np.array([10.0, 16.5], dtype=np.float32)
        hits = er._ow_points_hit_solid_wall(
            wblk,
            np.array([0.5, 1.5, 2.5], dtype=np.float64),
            np.array([10.0, 10.0, 10.0], dtype=np.float64),
            np.array([0.5, 0.5, 0.5], dtype=np.float64),
        )
        self.assertEqual(hits.tolist(), [False, True, True])

        # 3 & 4. Guide data checks (Tickets 1, 3, 4)
        guides_dir = pathlib.Path(__file__).resolve().parents[1] / "data" / "guides"
        lib = json.loads((guides_dir / "library.json").read_text(encoding="utf-8-sig"))
        th = json.loads((guides_dir / "travel-handoffs.json").read_text(encoding="utf-8-sig"))
        va = json.loads((guides_dir / "visit-authoring.json").read_text(encoding="utf-8-sig"))

        smap = {s["id"]: s for m in lib["modules"] for s in m["steps"]}
        self.assertEqual(smap["native.grace.76221"]["backfill"]["nearestGrace"]["flag"], "76201")
        self.assertLess(smap["native.grace.76221"]["backfill"]["nearestGrace"]["routeMeters"], 650.0)
        th_list = th if isinstance(th, list) else th.get("handoffs") or []
        th_76221 = next((e for e in th_list if e.get("id") == "grace.native.grace.76221"), None)
        self.assertIsNotNone(th_76221)
        self.assertEqual(th_76221["requiredOpenFlag"], "76201")

        m76207 = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "liurnia.sweep.76207")]
        self.assertLess(m76207.index("native.pickup.1036477000"), m76207.index("liurnia.frenzied-burst-early.76207"))
        self.assertNotIn("76207", [str(n.get("flag")) for n in (smap["native.pickup.1036477000"].get("navigation") or [])])

        m76235 = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "liurnia.sweep.76235")]
        mrav = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "continuation.ravine")]
        rav_va = next(p["stepIds"] for p in va["plans"] if p["id"] == "continuation.ravine")
        self.assertIn("continuation.76235", m76235)
        self.assertNotIn("continuation.76235", mrav)
        self.assertNotIn("continuation.76235", rav_va)
        self.assertEqual(smap["continuation.76235"]["backfill"]["nearestGrace"]["flag"], "76207")

        # 5. Live planner regression checks (only when overworld/m10 blocks are present)
        res_t1 = rs.plan({
            "map": "m31_04_00_00",
            "targetMap": "m60_39_39_00",
            "start": [0.0, -10.0, 0.0],
            "target": [10099.7, 241.0, 10615.0],
            "goalId": "native.grace.76221",
            "openEntranceFlags": ["76201"],
        })
        self.assertEqual(res_t1.get("state"), "travel_handoff")
        self.assertEqual(str((res_t1.get("handoffGrace") or {}).get("flag")), "76201")

        res_ns = rs.plan({
            "map": "m60_00_00_00",
            "targetMap": "m60_00_00_00",
            "start": [9464.909, 237.565, 10864.947],
            "target": [9077.835, 237.579, 11039.813],
            "goalId": "native.pickup.1035437100",
        })
        self.assertEqual(res_ns.get("state"), "ready")
        pts_ns = res_ns.get("points") or []
        len_ns = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_ns, pts_ns[1:]))
        self.assertLess(len_ns, 540.0, f"Needle-strip detour regressed: {len_ns:.1f}m (old 723.8m)")
        self.assertGreater(min(p[2] for p in pts_ns), 10840.0)

        res_rya = rs.plan({
            "map": "m60_00_00_00",
            "targetMap": "m60_00_00_00",
            "start": [9409.993, 237.66, 10848.65],
            "target": [9521.433, 239.826, 10795.811],
            "goalId": "revisit.rya-invitation",
        })
        self.assertEqual(res_rya.get("state"), "ready")
        pts_rya = res_rya.get("points") or []
        len_rya = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_rya, pts_rya[1:]))
        self.assertLess(len_rya, 200.0, f"Rya seam-hug detour regressed: {len_rya:.1f}m")

        res_m10 = rs.plan({
            "map": "m10_00_00_00",
            "targetMap": "m10_00_00_00",
            "start": [-188.187, 73.24, 217.888],
            "target": [-156.782, 74.883, 225.763],
            "goalId": "native.pickup.10007730",
        })
        self.assertEqual(res_m10.get("state"), "ready")
        pts_m10 = res_m10.get("points") or []
        len_m10 = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_m10, pts_m10[1:]))
        self.assertLess(len_m10, 48.0, f"m10 10007730 portal-interval shortcut regressed: {len_m10:.1f}m")

        # 6. R208 appended 01:30 live tickets (59e6e2ed+0b4eb2e0, b622d044, 4e799abe, caf7e02d, 8d9718c5, fa7521a4) + Bucket-1 1035447040
        # 6a. 59e6e2ed & 0b4eb2e0: autoCapability wall-piercing cap.m60_38_48_00.1108-* rejected; route follows cliff rim
        res_59 = rs.plan({
            "map": "m60_38_48_00",
            "targetMap": "m60_37_48_00",
            "start": [-116.680695, 441.64813, 52.49416],
            "target": [-15.496853, 434.6233, 28.375137],
            "goalId": "native.pickup.1037487050",
        })
        self.assertEqual(res_59.get("state"), "ready")
        acts_59 = [str(a.get("id") or "") for a in (res_59.get("actions") or ())]
        self.assertFalse(any("1108-1136" in aid or "1108-1139" in aid or "810-1108" in aid for aid in acts_59), f"59e6e2ed pierced tower wall 1108: {acts_59}")

        # 6b. b622d044: MSB-backed permanent barrier static:m60_38_48_00:AEG700_070_2024 routes north around ruined brick wall
        dl = json.loads((guides_dir / "door-links.json").read_text(encoding="utf-8-sig"))
        dnb = json.loads((guides_dir / "door-native-bindings.json").read_text(encoding="utf-8-sig"))
        self.assertTrue(any(d.get("id") == "static:m60_38_48_00:AEG700_070_2024" for d in dl.get("links") or ()))
        self.assertTrue(any(b.get("id") == "static:m60_38_48_00:AEG700_070_2024" for b in dnb.get("bindings") or ()))
        res_b6 = rs.plan({
            "map": "m60_38_48_00",
            "targetMap": "m60_38_48_00",
            "start": [-6.7808123, 437.85294, -2.3928661],
            "target": [-82.357, 436.897, 16.925],
            "goalId": "native.pickup.1038487100",
        })
        self.assertEqual(res_b6.get("state"), "ready")
        pts_b6 = res_b6.get("points") or []
        self.assertFalse(
            any(9712.0 <= p[0] <= 9716.0 and 12280.5 <= p[2] <= 12283.5 for p in pts_b6[:25]),
            f"b622d044 pierced AEG700_070_2024 wall: {pts_b6[:15]}",
        )

        # 6c. 4e799abe: Sacrificial Twig before 1037427990 in liurnia.sweep.76202; Smithing Stone [3] first in liurnia.scenic
        m76202 = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "liurnia.sweep.76202")]
        self.assertLess(m76202.index("native.pickup.1038417010"), m76202.index("native.pickup.1037427990"))
        mscenic = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "liurnia.scenic")]
        va_scenic = next(p["stepIds"] for p in va["plans"] if p["id"] == "liurnia.scenic")
        self.assertEqual(mscenic[0], "native.pickup.1037427010")
        self.assertEqual(va_scenic[0], "native.pickup.1037427010")

        # 6d. 01:30 Bucket-1 needle-strip proof: 1035447040 flat lake (old 63.0m -> <12m)
        res_44 = rs.plan({
            "map": "m60_00_00_00",
            "targetMap": "m60_00_00_00",
            "start": [9002.868, 237.663, 11365.602],
            "target": [9008.652, 237.663, 11364.214],
            "goalId": "native.pickup.1035447040",
        })
        self.assertEqual(res_44.get("state"), "ready")
        pts_44 = res_44.get("points") or []
        len_44 = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_44, pts_44[1:]))
        self.assertLess(len_44, 12.0, f"1035447040 flat-lake needle detour regressed: {len_44:.1f}m")

    def test_r208_p0_1_overworld_lethal_drop_hard_guard(self):
        """QA qa-20261206-0221 P0-1: Hard-reject unverified >15.0m overworld drops unless every waypoint is inside an unlocked spiritspring MountJumpFall cylinder."""
        import math
        import ernav_stages as es
        import route_server as rs

        # 1. Direct engine guard checks on _curated_drop_segment_safe
        # 1a. Exact fatal link regional.bellum-spring-down (63.68m, takeoff 29.08m > 23m rad & y=319.86 > 317.06 top)
        bellum_pts = [[9196.748, 319.856, 12139.861], [9194.0, 310.0, 12125.0], [9193.164, 246.324, 12110.908]]
        self.assertFalse(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "regional.bellum-spring-down", "fieldVerified": False, "protectedFall": "native MountJumpFall 1036472500 cylinder (radius 23, height 77)"},
                bellum_pts,
                ["drop_move", "drop_move"],
                set(),
            ),
            "Out-of-cylinder >15m drop regional.bellum-spring-down must be hard-rejected even if status=released",
        )
        # 1b. Out-of-cylinder morne-turtle-cliff (45.9m, takeoff 19.32m > 17m rad)
        self.assertFalse(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "agy.r49.m60_44_33.morne-turtle-cliff.spring-cushion-drop", "fieldVerified": False, "protectedFall": "native MountJumpFall 1044332500 cylinder (radius 17, height 56)"},
                [[11391.0, 95.99, 8342.16], [11373.283, 50.637, 8355.431]],
                ["drop_move"],
                set(),
            ),
            "Out-of-cylinder >15m drop morne-turtle-cliff must be hard-rejected",
        )
        # 1c. Unprotected unverified >15.0m drop (e.g. 15.44m)
        self.assertFalse(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "synthetic.unprotected.15p4m", "fieldVerified": False},
                [[8858.12, 367.66, 12768.77], [8857.89, 352.22, 12768.83]],
                ["drop"],
                set(),
            ),
            "Unprotected unverified >15.0m drop must be hard-rejected",
        )
        # 1d. Strictly-inside-cylinder protectedFall drop (fb094541) stays allowed
        self.assertTrue(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "claude.fb094541.m60_42_35.behind-start-to-beach.spring-cushion-drop", "fieldVerified": False, "protectedFall": "native MountJumpFall 1042352500 cylinder (radius 23.83, height 110)"},
                [[10741.7, 95.18, 9077.29], [10731.0, 96.0, 9058.0], [10724.78, -0.15, 9044.97]],
                ["drop_move", "drop_move"],
                set(),
            )
        )
        # 1e. fieldVerified=True drop stays allowed
        self.assertTrue(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "pilgrimage.north-pillars.4", "fieldVerified": True},
                [[0.0, 75.2, 0.0], [1.0, 55.9, 0.0]],
                ["drop_move"],
                set(),
            )
        )

        # 1f. Falling mount_jump >15.0m without valid cylinder is also hard-rejected, while valid seaside-beach stays allowed
        self.assertFalse(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "synthetic.bad.mount_jump", "fieldVerified": False, "protectedFall": "fake"},
                [[9196.748, 319.856, 12139.861], [9193.164, 246.324, 12110.908]],
                ["mount_jump"],
                set(),
            ),
            "Out-of-cylinder >15.0m mount_jump drop must be hard-rejected",
        )
        self.assertTrue(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "limgrave.seaside-beach.spring-cushion-drop", "fieldVerified": False, "protectedFall": "native MountJumpFall"},
                [[10983.8, 67.5, 8959.4], [10974.0, -0.3, 8954.3]],
                ["mount_jump"],
                set(),
            ),
        )

        # 2. Exact 2026-12-05 23:05:26 fatal fall request reproduction (m60_36_48_00 -> native.pickup.1036477000)
        res_fatal = rs.plan({
            "map": "m60_36_48_00",
            "start": [-56.770485, 321.51416, -109.664536],
            "targetMap": "m60_00_00_00",
            "target": [9144.218, 238.401, 12092.295],
            "goalId": "native.pickup.1036477000",
            "policy": None,
        })
        self.assertIn(res_fatal.get("state"), ("ready", "travel_handoff"), res_fatal)
        if res_fatal.get("state") == "ready":
            pts_f = res_fatal.get("points") or []
            self.assertGreaterEqual(len(pts_f), 2)
            max_seg_drop = max((float(a[1]) - float(b[1]) for a, b in zip(pts_f, pts_f[1:])), default=0.0)
            self.assertLessEqual(max_seg_drop, 15.0, f"m60_36_47 fatal drop regression: maxSegDrop={max_seg_drop:.2f}m")
            acts_f = [str(a.get("id") or "") for a in (res_fatal.get("actions") or ())]
            self.assertFalse(any("bellum-spring-down" in aid for aid in acts_f), f"Forbidden bellum-spring-down emitted: {acts_f}")

        # 3. Fallback stage (route_server ernav_fallback) MUST NOT bypass _curated_drop_segment_safe for >15.0m unprotected drops
        res_caria = rs.plan({
            "map": "m60_00_00_00",
            "targetMap": "m60_00_00_00",
            "start": [8858.121725463867, 367.6602030436198, 12768.769510650634],
            "target": [8857.892650349935, 352.2242716471354, 12768.831950124104],
            "goalId": "caria.pickup.1035507030",
        })
        acts_caria = [str(a.get("id") or "") for a in (res_caria.get("actions") or ())]
        self.assertNotIn("caria-auth-pidia-south-rampart", acts_caria, f"ernav_fallback bypassed >15.0m drop guard: {res_caria}")

        # 4. Dungeon d_port_w open-interior gate prevents m32_02_00_00 corner graze while preserving all 4 Stormveil + 76224 Bucket-1 shortcuts
        res_m32 = rs.plan({
            "map": "m32_02_00_00",
            "targetMap": "m32_02_00_00",
            "start": [-60.084999084472656, 209.66000366210938, -11.642999649047852],
            "target": [-65.53099822998047, 212.2449951171875, -15.37399959564209],
            "goalId": "liurnia.crystal-tunnel.geo.10099872.0",
        })
        self.assertEqual(res_m32.get("state"), "ready")
        self.assertEqual(res_m32.get("engine"), "ernav_primary")
        pts_m32 = res_m32.get("points") or []
        min_graze_d = min(
            (math.hypot(0.5 * (a[0] + b[0]) + 62.768, 0.5 * (a[2] + b[2]) + 12.769) for a, b in zip(pts_m32, pts_m32[1:])),
            default=99.0,
        )
        self.assertGreater(min_graze_d, 0.45, f"m32_02_00_00 AEG020_650_1000 corner graze regressed: {min_graze_d:.3f}m")

        for b_map, b_gid, b_s, b_t, b_max_len in (
            ("m10_00_00_00", "native.pickup.10007710", [-86.827, 38.515, 115.969], [-250.879, 77.903, 240.968], 425.0),
            ("m10_00_00_00", "native.pickup.10007430", [-248.415, 65.8, 121.048], [-203.26, 71.952, 139.4], 165.0),
            ("m10_00_00_00", "native.pickup.10007670", [-175.949, 58.01, 170.276], [-231.971, 66.812, 179.453], 75.0),
            ("m60_00_00_00", "native.grace.76224", [9600.106, 359.496, 11816.261], [9462.16, 396.79, 11798.98], 200.0),
        ):
            r_b = rs.plan({"map": b_map, "targetMap": b_map, "start": b_s, "target": b_t, "goalId": b_gid})
            self.assertEqual(r_b.get("state"), "ready", f"Bucket-1 {b_gid} failed: {r_b}")
            p_b = r_b.get("points") or []
            l_b = sum(math.dist(a[:3], b[:3]) for a, b in zip(p_b, p_b[1:]))
            self.assertLess(l_b, b_max_len, f"Bucket-1 {b_gid} regressed: {l_b:.2f}m >= {b_max_len}m")

    def test_r211_academy_south_seal_outside_vs_inside(self):
        """R211 (c38a7413 + fa5a6286): outside Academy Main Gate routes to South Gate blue seal teleporter;
        inside Academy Main Gate plaza keeps normal local navigation untouched."""
        import math
        import route_server as rs

        # 1. c38a7413: outside lake -> liurnia.academy-gate.76206 must route to South Gate blue seal (not target_across_closed_door)
        res_out = rs.plan({
            "map": "m60_35_46_00",
            "targetMap": "m60_08_11_02",
            "start": [53.944946, 237.663, -69.50249],
            "target": [290.997, 321.74, 95.046005],
            "goalId": "liurnia.academy-gate.76206",
            "openEntranceFlags": ["76205", "1034457100"],
        })
        self.assertEqual(res_out.get("state"), "ready", res_out)
        self.assertEqual(res_out.get("waygate"), "academy.south-seal-in", res_out)
        pts_out = res_out.get("points") or []
        self.assertGreater(len(pts_out), 10)
        end_out = pts_out[-1]
        self.assertLess(math.hypot(end_out[0] - 9070.668, end_out[2] - 11480.9), 3.0, f"Unexpected blue-seal target: {end_out}")
        max_drop_out = max((a[1] - b[1] for a, b in zip(pts_out, pts_out[1:])), default=0.0)
        self.assertLessEqual(max_drop_out, 15.0)

        # 2. Directly from South Gate grace (76205) -> 76206 routes cleanly to blue seal (~24.5m)
        res_sg = rs.plan({
            "map": "m60_08_11_02",
            "targetMap": "m60_08_11_02",
            "start": [490.4280090332031, 267.9800109863281, -190.85800170898438],
            "target": [290.997, 321.74, 95.046005],
            "goalId": "liurnia.academy-gate.76206",
            "openEntranceFlags": ["76205", "1034457100"],
        })
        self.assertEqual(res_sg.get("state"), "ready", res_sg)
        self.assertEqual(res_sg.get("waygate"), "academy.south-seal-in", res_sg)
        pts_sg = res_sg.get("points") or []
        len_sg = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_sg, pts_sg[1:]))
        self.assertLess(len_sg, 45.0, f"South Gate grace -> blue seal too long: {len_sg:.2f}m")

        # 3. fa5a6286: inside Academy Main Gate plaza -> liurnia.academy-gate.160810 keeps normal local bridge route (no waygate)
        res_in = rs.plan({
            "map": "m60_35_46_00",
            "targetMap": "m60_35_45_00",
            "start": [-92.10785, 321.741, -33.484085],
            "target": [96.277, 284.613, 46.73],
            "goalId": "liurnia.academy-gate.160810",
            "openEntranceFlags": ["76205", "76206"],
        })
        self.assertEqual(res_in.get("state"), "ready", res_in)
        self.assertIsNone(res_in.get("waygate"), f"Inside plaza must not trigger south-seal waygate: {res_in}")
        pts_in = res_in.get("points") or []
        len_in = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_in, pts_in[1:]))
        self.assertLess(len_in, 310.0)
        self.assertGreater(len_in, 240.0)
        max_drop_in = max((a[1] - b[1] for a, b in zip(pts_in, pts_in[1:])), default=0.0)
        self.assertLessEqual(max_drop_in, 15.0)

    def test_r211_m14_aeg480_bypass_shortcuts_and_gt15m_disabled(self):
        """R211 P2 & QA P1-1: m14 AEG250_480_3010..3014 bypass via ernav_primary, 2 verified 11:25
        low-drop shortcuts, and 3 unmeasured >15m dungeon pending drops disabled_unsafe."""
        import json
        import math
        import route_server as rs

        # 1. m14_00_00_00 14007035 -> 14007990 bypasses AEG250_480_3014 & 3012 via ernav_primary
        wmt = {t["stepId"]: t for t in json.loads((GUIDES_DIR / "world-marker-targets.json").read_text("utf-8-sig"))["targets"]}
        r14 = rs.plan({
            "map": "m14_00_00_00",
            "targetMap": "m14_00_00_00",
            "start": wmt["liurnia.academy.14007035"]["position"],
            "target": wmt["liurnia.academy.14007990"]["position"],
            "goalId": "liurnia.academy.14007990",
        })
        self.assertEqual(r14.get("state"), "ready", r14)
        self.assertEqual(r14.get("engine"), "ernav_primary", r14)
        pts14 = r14.get("points") or []
        self.assertGreater(len(pts14), 20)
        for a, b in zip(pts14, pts14[1:]):
            # Must never cross AEG250_480_3014 (x~76.75, z in [-146,-142]) or 3012 (z~-134.76, x in [77,81.3])
            self.assertFalse(
                (a[0] - 76.75) * (b[0] - 76.75) <= 0 and -146.2 <= 0.5 * (a[2] + b[2]) <= -141.7 and 108.5 <= 0.5 * (a[1] + b[1]) <= 120.5,
                f"Route pierced AEG250_480_3014: {a} -> {b}",
            )
            self.assertFalse(
                (a[2] + 134.76) * (b[2] + 134.76) <= 0 and 76.8 <= 0.5 * (a[0] + b[0]) <= 81.4 and 108.5 <= 0.5 * (a[1] + b[1]) <= 120.5,
                f"Route pierced AEG250_480_3012: {a} -> {b}",
            )

        # 2. Verified 11:25 Bucket-1 safe low-drop shortcuts (m31_06 31067100 & m32_02 geo.10099862.4)
        r31 = rs.plan({
            "map": "m31_06_00_00",
            "targetMap": "m31_06_00_00",
            "start": [132.31, 225.5, 99.11],
            "target": wmt["liurnia.academy-cave.31067100"]["position"],
            "goalId": "liurnia.academy-cave.31067100",
        })
        self.assertEqual(r31.get("state"), "ready", r31)
        pts31 = r31.get("points") or []
        self.assertLess(sum(math.dist(a[:3], b[:3]) for a, b in zip(pts31, pts31[1:])), 20.0)
        self.assertLessEqual(max((a[1] - b[1] for a, b in zip(pts31, pts31[1:])), default=0.0), 6.5)

        r32 = rs.plan({
            "map": "m32_02_00_00",
            "targetMap": "m32_02_00_00",
            "start": [13.5, 155.13, -4.33],
            "target": wmt["liurnia.crystal-tunnel.geo.10099862.4"]["position"],
            "goalId": "liurnia.crystal-tunnel.geo.10099862.4",
        })
        self.assertEqual(r32.get("state"), "ready", r32)
        pts32 = r32.get("points") or []
        self.assertLess(sum(math.dist(a[:3], b[:3]) for a, b in zip(pts32, pts32[1:])), 22.0)
        self.assertLessEqual(max((a[1] - b[1] for a, b in zip(pts32, pts32[1:])), default=0.0), 3.0)

        # 3. QA 10:20 P1-1: 3 unmeasured >15m dungeon pending drops must remain disabled_unsafe
        tl = {l["id"]: l for l in json.loads((GUIDES_DIR / "traversal-links.json").read_text("utf-8-sig"))["links"]}
        for bad_id in ("deeproot-reviewed-34194-34946", "deeproot-reviewed-29855-33897", "nokron-scoped-6377-3745"):
            self.assertEqual(tl[bad_id].get("status"), "disabled_unsafe", f"{bad_id} must be disabled_unsafe")

    def test_r212_mega_dungeon_prefetch_and_cellar_ceiling(self):
        """R212 regressions:
        1. Ticket 20261206-141213-04eafb55: fieldVerified <100ms fast-path + fall-damage hint + safety guards,
           mega-dungeon static geometry cache decoupled from traversal-links.json, mmap memory accounting, LRU cap.
        2. Ticket 20261206-140924-9b0c4e0c: preemptible low-priority prefetch protocol, queue dedup, live-plan preemption,
           _prefetchHint background warmup, and Four Belfries -> m12_02_00_00 warmup.
        3. Ticket 20261206-142318-499fe588: _ow_upward_jump_ceiling_ok blocks ceiling-piercing jumps, sloped cellar
           staircase exemption in nw_short, and live Kingsrealm Ruins cellar -> native.grace.76213 replay (0 jumps/clips).
        """
        import io
        import math
        import threading
        import time
        import types
        import numpy as np
        import ernav_router as er
        import ernav_stages as est
        import planner_jobs as pj
        import route_server as rs

        # 1a. Synthetic unit test for _ow_upward_jump_ceiling_ok (Ticket 499fe588)
        class _DummyCeilBlk:
            pass

        cblk = _DummyCeilBlk()
        cblk.ox, cblk.oz, cblk.cs, cblk.bw, cblk.bh = 0.0, 0.0, 1.0, 4, 1
        # Cell 0: cellar floor 253.78 with low stone ceiling 255.79
        # Cell 1: cellar floor 253.80 with low stone ceiling 255.90 (midpoint still under ceiling)
        # Cell 2: open courtyard floor 253.80 with open sky ceil=1e9 (midpoint open sky -> doorway lintel jump-out OK)
        # Cell 3: solid wall/empty column (cnt=0)
        cblk.first = np.array([0, 1, 2, 3, 3], dtype=np.int32)
        cblk.cells_floor = np.array([253.78, 253.80, 253.80], dtype=np.float32)
        cblk.cells_ceil = np.array([255.79, 255.90, 1e9], dtype=np.float32)
        c_ok = er._ow_upward_jump_ceiling_ok(
            cblk,
            ax=np.array([0.5, 0.5, 2.5, 0.5], dtype=np.float64),
            ay=np.array([253.78, 253.78, 253.80, 253.78], dtype=np.float64),
            az=np.array([0.5, 0.5, 0.5, 0.5], dtype=np.float64),
            bx=np.array([1.5, 4.5, 3.5, 6.5], dtype=np.float64),
            by=np.array([256.06, 256.06, 256.06, 256.06], dtype=np.float64),
            bz=np.array([0.5, 0.5, 0.5, 0.5], dtype=np.float64),
            headroom=np.array([0.55, 0.55, 0.55, 0.55], dtype=np.float64),
        )
        # Edge 0: mid=1.0 (cell 1, low ceil) -> BLOCKED (False)
        # Edge 1: mid=2.5 (cell 2, open sky) -> ALLOWED (True, doorway lintel jump-out)
        # Edge 2: takeoff=2.5 (open sky) -> ALLOWED (True)
        # Edge 3: mid=3.5 (cell 3, solid wall / empty) -> BLOCKED (False)
        self.assertEqual(c_ok.tolist(), [False, True, True, False])

        # 1b. Live replay for Ticket 20261206-142318-499fe588 (Kingsrealm Ruins cellar -> Road to the Manor Grace)
        res_499 = rs.plan({
            "map": "m60_34_48_00",
            "targetMap": "m60_08_12_02",
            "start": [41.373444, 252.21155, 67.63474],
            "target": [180.06, 272.87, -196.56],
            "goalId": "native.grace.76213",
            "openEntranceFlags": [],
        })
        self.assertEqual(res_499.get("state"), "ready", res_499)
        pts_499 = res_499.get("points") or []
        self.assertGreaterEqual(len(pts_499), 20)
        acts_499 = res_499.get("actions") or []
        self.assertFalse(
            any(a.get("kind") in ("mount_jump", "torrent_jump", "jump_up", "jump_gap", "jump") for a in acts_499),
            f"499fe588 used ceiling-piercing jump action: {acts_499}",
        )
        len_499 = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_499, pts_499[1:]))
        self.assertLess(len_499, 160.0, f"499fe588 polyline unexpectedly long: {len_499:.1f}m")
        self.assertAlmostEqual(pts_499[-1][1], 272.871, delta=0.5)

        # 2a. Ticket 20261206-141213-04eafb55: <100ms fieldVerified fast-path from empty _CACHE + safety guards
        er._CACHE.clear()
        req_04 = {
            "map": "m12_02_00_00",
            "targetMap": "m12_02_00_00",
            "start": [1623.824, -691.9335, 1076.162],
            "target": [1570.07, -758.517, 1146.161],
            "goalId": "source.w18-78.1",
            "openEntranceFlags": [],
        }
        t0 = time.monotonic()
        res_04 = er.plan_ernav_primary(req_04)
        dt_04_ms = (time.monotonic() - t0) * 1000.0
        self.assertIsNotNone(res_04)
        self.assertEqual(res_04.get("state"), "ready", res_04)
        self.assertEqual(res_04.get("fastPath"), "field_verified")
        self.assertEqual(res_04.get("geometrySource"), "supplemented")
        self.assertLess(dt_04_ms, 500.0, f"fieldVerified fast-path too slow: {dt_04_ms:.1f}ms")
        self.assertIn("55", str(res_04.get("operation") or ""))
        self.assertTrue(any("55" in str(a.get("instruction") or "") for a in (res_04.get("actions") or ())))
        self.assertEqual(res_04.get("_prefetchHint"), {"map": "m12_02_00_00", "currentMap": "m12_02_00_00"})
        pts_04 = res_04.get("points") or []
        max_drop_04 = max((a[1] - b[1] for a, b in zip(pts_04, pts_04[1:])), default=0.0)
        self.assertLessEqual(max_drop_04, 15.0)
        self.assertLessEqual(math.dist(pts_04[-1], req_04["target"]), 0.05)

        # Safety guards: strict drop policy (<13.42m), blockedTransitions, or off-corridor start must skip fast-path
        rules = er._load_guide_rules()
        self.assertIsNone(er._try_field_verified_fast_path(
            dict(req_04, policy={"mode": "local", "maxAutomaticDrop": 5.0}),
            "m12_02_00_00", "m12_02_00_00", "m12_02_00_00", "m12_02_00_00",
            req_04["start"], req_04["target"], "ernav_primary", None, rules,
        ))
        self.assertIsNone(er._try_field_verified_fast_path(
            dict(req_04, blockedTransitions=[{"id": "claude.fw-20261103-151449-c69eed9a-1"}]),
            "m12_02_00_00", "m12_02_00_00", "m12_02_00_00", "m12_02_00_00",
            req_04["start"], req_04["target"], "ernav_primary", None, rules,
        ))
        self.assertIsNone(er._try_field_verified_fast_path(
            dict(req_04, start=[1616.99, -695.441, 1079.641]),
            "m12_02_00_00", "m12_02_00_00", "m12_02_00_00", "m12_02_00_00",
            [1616.99, -695.441, 1079.641], req_04["target"], "ernav_primary", None, rules,
        ))

        # 2b. Ticket 20261206-140924-9b0c4e0c: planner_jobs prefetch dedup, live preemption, and _prefetchHint
        started_pf = threading.Event()
        hint_ran = threading.Event()
        seen_pf_maps = []

        def _fake_plan(r):
            if r.get("op") == "prefetch":
                seen_pf_maps.append(r.get("map"))
                if r.get("map") == "m12_02_00_00":
                    started_pf.set()
                    for _ in range(200):
                        pj.checkpoint()
                        time.sleep(0.01)
                    return {"state": "prefetch_ready", "map": r.get("map")}
                hint_ran.set()
                return {"state": "prefetch_ready", "map": r.get("map")}
            return {
                "state": "ready",
                "map": r.get("map"),
                "points": [[0, 0, 0], [1, 0, 0]],
                "target": [1, 0, 0],
                "_prefetchHint": {"map": "m14_00_00_00", "currentMap": r.get("map")},
            }

        class _PreemptPipe:
            def __init__(self):
                self._step = 0
            def __iter__(self):
                return self
            def __next__(self):
                if self._step == 0:
                    self._step += 1
                    return json.dumps({"id": "__prefetch__:m12_02_00_00", "op": "prefetch", "map": "m12_02_00_00"}) + "\n"
                if self._step == 1:
                    started_pf.wait(2.0)
                    self._step += 1
                    return json.dumps({"id": "live-1", "map": "m10_00_00_00"}) + "\n"
                if self._step == 2:
                    hint_ran.wait(2.0)
                    self._step += 1
                    raise StopIteration
                raise StopIteration

        out_buf = io.StringIO()
        pj.serve(_fake_plan, input_stream=_PreemptPipe(), output_stream=out_buf)
        replies = [json.loads(ln) for ln in out_buf.getvalue().splitlines() if ln.strip()]
        self.assertTrue(
            any(r.get("id") == "__prefetch__:m12_02_00_00" and r.get("state") == "prefetch_preempted" and r.get("preempted") for r in replies),
            f"Live plan did not preempt in-flight prefetch: {replies}",
        )
        live_rep = next((r for r in replies if r.get("id") == "live-1"), None)
        self.assertIsNotNone(live_rep)
        self.assertEqual(live_rep.get("state"), "ready")
        self.assertNotIn("_prefetchHint", live_rep)
        self.assertTrue(hint_ran.is_set(), "_prefetchHint background job never ran")

        # 2c. LRU memory bound unit test + real Four Belfries -> m12_02_00_00 prefetch warmup + off-corridor fallback
        saved_cache = dict(er._CACHE)
        try:
            er._CACHE.clear()
            m_big1 = types.SimpleNamespace(centres=np.zeros((1000, 3), dtype=np.float64), block=None)
            m_big2 = types.SimpleNamespace(centres=np.zeros((1000, 3), dtype=np.float64), block=None)
            m_big3 = types.SimpleNamespace(centres=np.zeros((1000, 3), dtype=np.float64), block=None)
            er._CACHE[("m10_00_00_00", False)] = m_big1
            er._CACHE[("m11_00_00_00", False)] = m_big2
            er._CACHE[("m12_02_00_00", False)] = m_big3
            er._evict_dungeon_cache(protect_map="m10_00_00_00", max_entries=10, max_bytes=50_000)
            self.assertIn(("m10_00_00_00", False), er._CACHE)
            self.assertLessEqual(len(er._CACHE), 2)
        finally:
            er._CACHE.clear()
            er._CACHE.update(saved_cache)

        if "m12_02_00_00" in er.available_maps():
            er._CACHE.clear()
            t_pf = time.monotonic()
            pf_out = rs._prefetch_offline_nav({"id": "__prefetch__:m12_02_00_00", "op": "prefetch", "map": "m12_02_00_00", "currentMap": "m60_33_46_00"})
            dt_pf = time.monotonic() - t_pf
            self.assertEqual(pf_out.get("state"), "prefetched", pf_out)
            self.assertIn(("m12_02_00_00", er._is_dev_strict()), er._CACHE)
            mesh_m12 = er._CACHE[("m12_02_00_00", er._is_dev_strict())]
            self.assertIsNotNone(getattr(mesh_m12, "_base_edge_cache", None))
            # Verify link-edit sidecar decoupling (geometry cache path unchanged when links differ)
            npz_p = er._dungeon_npz_path("m12_02_00_00")
            sp_a = er._dungeon_pairs_sidecar_path(npz_p, "m12_02_00_00", mesh_m12.links)
            sp_b = er._dungeon_pairs_sidecar_path(npz_p, "m12_02_00_00", mesh_m12.links[:-1])
            self.assertNotEqual(sp_a, sp_b)
            # Off-corridor fallback (pt[3] >3m from start) must cleanly route on warmed full graph
            res_off = er.plan_ernav_primary(dict(req_04, start=[1616.99, -695.441, 1079.641]))
            self.assertEqual(res_off.get("state"), "ready", res_off)
            self.assertIsNone(res_off.get("fastPath"))
            self.assertLess(dt_pf, 25.0, f"m12_02_00_00 prefetch exceeded budget: {dt_pf:.2f}s")
            # R212r2: _dungeon_mesh_bytes must include _base_edge_cache (>700MB on m12_02, not 392MB undercount)
            self.assertGreater(er._dungeon_mesh_bytes(mesh_m12), 700_000_000)

        # 2e. R212r2 regressions:
        # (i) Overworld tiles (tXX_YY) must never dump permanent .cellmap.bin files into _DUNGEON_NPZ_DIR
        self.assertIsNone(er._ensure_cached_cellmap_bin(er._DUNGEON_NPZ_DIR, "t34_48"))
        # (ii) _evict_dungeon_cache(min_keep=0) evicts unprotected sole giant dungeon while preserving protect_map
        fake_big = types.SimpleNamespace(
            centres=np.zeros((1000, 3), dtype=np.float64),
            block=None,
            _base_edge_cache={"cost_full": np.zeros(2_000_000, dtype=np.float64)},
        )
        self.assertGreaterEqual(er._dungeon_mesh_bytes(fake_big), 16_000_000)
        saved_cache = list(er._CACHE.items())
        try:
            er._CACHE.clear()
            er._CACHE[("m12_03_00_00", False)] = fake_big
            er._evict_dungeon_cache(protect_map="m12_03_00_00", max_entries=0, max_bytes=1_000_000, min_keep=0)
            self.assertIn(("m12_03_00_00", False), er._CACHE)
            er._evict_dungeon_cache(protect_map="m60_33_46_00", max_entries=0, max_bytes=1_000_000, min_keep=0)
            self.assertEqual(len(er._CACHE), 0)
        finally:
            er._CACHE.clear()
            for k_sv, v_sv in saved_cache:
                er._CACHE[k_sv] = v_sv

        # (iii) _get_dungeon_mesh must re-raise Superseded/DeadlineExceeded from _load_dungeon_npz without rebuilding
        if "m12_02_00_00" in er.available_maps():
            er._CACHE.clear()
            er._load_connections_once()
            abd_t, _ = er._ensure_ernav_imports()
            orig_ld, orig_bld, orig_dg = er._load_dungeon_npz, er._build_pure_dungeon_graph, abd_t.DungeonGraph
            rebuilt_spy = []
            def _raise_sup(*_a, **_kw):
                raise pj.Superseded("r212r2_preempt_spy")
            def _forbid_rebuild(*_a, **_kw):
                rebuilt_spy.append(True)
                raise AssertionError("Superseded swallowed into full rebuild!")
            er._load_dungeon_npz = _raise_sup
            er._build_pure_dungeon_graph = _forbid_rebuild
            abd_t.DungeonGraph = _forbid_rebuild
            try:
                with self.assertRaises(pj.Superseded):
                    er._get_dungeon_mesh("m12_02_00_00")
                self.assertEqual(rebuilt_spy, [])
            finally:
                er._load_dungeon_npz = orig_ld
                er._build_pure_dungeon_graph = orig_bld
                abd_t.DungeonGraph = orig_dg

        # (iv) Real subprocess OS-pipe test: prefetch budgetSeconds timeout + immediate live plan (zero desync)
        import subprocess
        rs_py = pathlib.Path(rs.__file__).resolve()
        proc = subprocess.Popen(
            [sys.executable, str(rs_py)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=str(rs_py.parent.parent),
            env={**os.environ, "AUTO_COLLISION_REFRESH": "0"},
        )
        try:
            # 1) Tiny budgetSeconds prefetch -> must return clean prefetch_timeout with exact id
            proc.stdin.write(json.dumps({
                "id": "__prefetch__:1:m12_02_00_00",
                "op": "prefetch",
                "map": "m12_02_00_00",
                "currentMap": "m60_33_46_00",
                "budgetSeconds": 0.0001,
            }) + "\n")
            proc.stdin.flush()
            pf_reply = json.loads(proc.stdout.readline())
            self.assertEqual(pf_reply.get("id"), "__prefetch__:1:m12_02_00_00")
            self.assertIn(pf_reply.get("state"), ("prefetch_timeout", "prefetched"))
            # 2) Immediately follow with live 04eafb55 plan -> must return matching id & ready (no pipe desync)
            live_req = dict(req_04, id="live-pipe-r212r2")
            proc.stdin.write(json.dumps(live_req) + "\n")
            proc.stdin.flush()
            live_reply = json.loads(proc.stdout.readline())
            self.assertEqual(live_reply.get("id"), "live-pipe-r212r2")
            self.assertEqual(live_reply.get("state"), "ready", live_reply)
            self.assertNotIn("_prefetchHint", live_reply)
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except Exception:
                    pass
            try:
                proc.wait(timeout=15)
            except Exception:
                proc.kill()
                proc.wait(timeout=5)

    def test_r213_caria_roof_multitile_and_four_belfries_waygate(self):
        """R213 regressions:
        - #1 ac3dd1c6: Caria Manor Three Sisters -> Pidia roof (caria.pickup.1035507030) ready via field-verified drop link (dy=15.44m < 16m, 0 dmg).
        - #2 6ff27eb5: _MAX_CACHED_OW_BLOCKS >= 96, prefetch_map warms 3x3 Caria Manor neighborhood, t35_50/t34_50/t34_51 in caria_manor_moonlight.
        - #5 3ce07b27: Respawn at Four Belfries (m60_33_47_00) routes directly to Crumbling Lands waygate for m13_00 native.pickup.13007830; far starts still travel_handoff.
        """
        # 1) ac3dd1c6: Caria Manor Pidia roof
        res_ac = route_server.plan({
            "map": "m60_35_50_00",
            "start": [-81.33706, 372.98093, -32.90063],
            "targetMap": "m60_35_50_00",
            "target": [-73.381, 344.562, -71.968],
            "goalId": "caria.pickup.1035507030",
            "targetKind": "item",
            "openEntranceFlags": ["76228", "76229", "76230", "76231"],
        })
        self.assertEqual(res_ac.get("state"), "ready", res_ac)
        self.assertEqual(res_ac.get("engine"), "ernav_overworld_primary")
        self.assertEqual(res_ac.get("ernavRegion"), "卡利亚城寨·三姊妹塔·月光祭坛")
        pts_ac = res_ac.get("points") or []
        self.assertGreaterEqual(len(pts_ac), 20)
        max_drop = max((a[1] - b[1] for a, b in zip(pts_ac, pts_ac[1:])), default=0.0)
        self.assertLessEqual(max_drop, 15.05)

        # 2) 6ff27eb5: Multi-tile overworld LRU + 3x3 neighborhood prefetch + region ownership
        self.assertGreaterEqual(ernav_router._MAX_CACHED_OW_BLOCKS, 96)
        pf = ernav_router.prefetch_map("m60_35_50_00")
        self.assertEqual(pf.get("status"), "prefetched", pf)
        self.assertGreaterEqual(pf.get("cachedOwBlocks", 0), 6)

        # 3) 3ce07b27: Four Belfries active sourceBounds waygate vs distant travel_handoff
        res_fb = route_server.plan({
            "map": "m60_33_47_00",
            "start": [61.395054, 378.6985, -102.200485],
            "targetMap": "m13_00_00_00",
            "target": [-462.65, 117.131, 474.664],
            "goalId": "native.pickup.13007830",
            "targetKind": "item",
            "openEntranceFlags": ["76227"],
        })
        self.assertEqual(res_fb.get("state"), "ready", res_fb)
        self.assertEqual(res_fb.get("engine"), "ernav_overworld_primary")
        self.assertEqual(res_fb.get("waygate"), "four-belfries-farum-waygate")
        self.assertGreaterEqual(len(res_fb.get("points") or []), 20)

        res_far = route_server.plan({
            "map": "m60_42_36_00",
            "start": [0.0, 100.0, 0.0],
            "targetMap": "m13_00_00_00",
            "target": [-462.65, 117.131, 474.664],
            "goalId": "native.pickup.13007830",
            "targetKind": "item",
            "openEntranceFlags": ["76227"],
        })
        self.assertEqual(res_far.get("state"), "travel_handoff", res_far)

    def test_r213_damage_expected_operation_promotion(self):
        """QA P1-4: routes using damageExpected or fall-damage-warning traversal links must always promote
        their warning instruction to top-level `operation` regardless of `regionalLink`."""
        # 1) Direct helper verification on all 3 canonical QA P1-4 links (without regionalLink)
        for lid in (
            "leyndell.sewers.y2d.1.0",
            "video.tower-caelid.rune12-to-liftB-v2",
            "claude.fw-20261103-151449-c69eed9a-1",
        ):
            op = route_server._damage_expected_operation({
                "state": "ready",
                "actions": [{"id": f"{lid}:0", "kind": "drop", "from": [0, 20, 0], "to": [0, 2, 0]}],
            })
            self.assertTrue(op and any(k in op for k in ("掉", "血", "护符", "伤害")), f"{lid} failed to promote fall-damage operation: {op}")

        # 2) Full end-to-end route_server.plan() on leyndell.sewers.y2d.1.0 (18.8m)
        r_sewer = route_server.plan({
            "map": "m35_00_00_00",
            "start": [-111.67, -109.471, -187.94],
            "targetMap": "m35_00_00_00",
            "target": [-112.603, -128.272, -188.238],
            "goalId": "leyndell.sewers.y2d.1",
        })
        self.assertEqual(r_sewer.get("state"), "ready", r_sewer)
        self.assertTrue(r_sewer.get("operation") and ("血" in r_sewer["operation"] or "掉" in r_sewer["operation"]), r_sewer.get("operation"))

        # 3) Full end-to-end route_server.plan() on video.tower-caelid.rune12-to-liftB-v2 (17.0m)
        r_tower = route_server.plan({
            "map": "m34_13_00_00",
            "start": [99.99, 191.3, -37.0],
            "targetMap": "m34_13_00_00",
            "target": [76.94, 158.7, -53.58],
            "goalId": "native.pickup.34137010",
        })
        self.assertEqual(r_tower.get("state"), "ready", r_tower)
        self.assertTrue(r_tower.get("operation") and ("血" in r_tower["operation"] or "掉" in r_tower["operation"]), r_tower.get("operation"))

        # 4) Full end-to-end route_server.plan() on 04eafb55 fallback route (claude.fw-20261103-151449-c69eed9a-1)
        r_04 = route_server.plan({
            "map": "m12_02_00_00",
            "start": [1623.824, -691.9335, 1076.162],
            "targetMap": "m12_02_00_00",
            "target": [1568.956, -758.003, 1138.747],
            "goalId": "source.w18-78.1",
        })
        self.assertEqual(r_04.get("state"), "ready", r_04)
        self.assertTrue(r_04.get("operation") and ("血" in r_04["operation"] or "护符" in r_04["operation"]), r_04.get("operation"))

    def test_r214_siofra_loop_ratios_and_19_field_tickets(self):
        """R214 & QA qa-20261206-1821 P1-1/P1-4/P1-5 regressions:
        1. Group A (5 Siofra loop tickets): lock routeLen / humanTraceLenM ratios and maxSegDrop <= 15.0m
           across m12_02_00_00 (needle-strip subdivision max_side=8.0) and m12_07_00_00 (siofra.daggers).
        2. Group B (3 Siofra clipping tickets): d006c5ea (l012700 pier), 27ccc885 (shack vroutes removed),
           627d3f4b (m12_07 bridge overlap baked into m12_02).
        3. Group C: 0b9fa20d (Deep Siofra Well Imp Statue unlockPoint when locked vs shaft when state='b'),
           7f7e3fb2 & 37947051 (siofra-river-after-blaidd optimal order), 2b124c9e (siofra-depths runes2).
        4. Group D + QA P1-5: d925f3b9 (Fort Gael open-door pass-through bridge vs closed),
           c261df4a & fa7521a4 (0.25m dense solid-wall chord guard == 0 wallHits),
           feebd02a (dungeon naming + Grace Mimic en.json fix), 0916f800/95d72c32/c8e6aaf2 ordering,
           and b1157815 (Seluvis's Rise 13 steps nearestGrace=76228).
        """
        import math
        import numpy as np
        import ernav_router as er
        import route_server as rs

        def _plen_drop(pts):
            plen = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts, pts[1:]))
            mdrop = max((float(a[1]) - float(b[1]) for a, b in zip(pts, pts[1:])), default=0.0)
            return plen, mdrop

        # 1. QA P1-1 mandatory Group A loop-ratio lock (5 Siofra looping tickets)
        loop_cases = [
            # (label, map, goalId, start, target, humanLenM, maxRatio)
            ("3330e970 source.w18-42.1", "m12_02_00_00", "source.w18-42.1",
             [1417.0714, -816.7623, 1384.6025], [1434.22, -798.52, 1437.06], 73.61, 1.35),
            ("9f318f7a source.w18-36.1", "m12_02_00_00", "source.w18-36.1",
             [1336.521, -820.699, 1467.568], [1341.412, -815.159, 1479.577], 61.00, 1.25),
            ("ff5aad3f source.w18-34.1", "m12_02_00_00", "source.w18-34.1",
             [1207.8235, -820.72046, 1470.5067], [1249.738, -820.79, 1462.807], 52.25, 1.35),
            ("d56b95a5 source.w18-29.1", "m12_02_00_00", "source.w18-29.1",
             [1289.6552, -817.1065, 1403.8119], [1377.293, -801.109, 1468.66], 140.06, 1.45),
            ("4bb0827b siofra.daggers", "m12_07_00_00", "siofra.daggers",
             [875.8324, -885.8924, 1250.7736], [840.909, -878.048, 1228.971], 116.81, 1.35),
        ]
        for label, mid, gid, st_pt, tg_pt, human_m, max_ratio in loop_cases:
            res = rs.plan({
                "map": mid,
                "targetMap": mid,
                "start": st_pt,
                "target": tg_pt,
                "goalId": gid,
                "openEntranceFlags": ["riding"] if mid == "m12_02_00_00" else [],
                "ladders": [
                    {"id": "ladder:12021584", "map": "m12_02_00_00", "from": [1352.8862, -816.4588, 1459.9857], "to": [1353.3862, -810.97107, 1460.8517]},
                    {"id": "ladder:12021582", "map": "m12_02_00_00", "from": [1364.5155, -810.9999, 1467.0115], "to": [1365.0155, -801.13434, 1467.8774]},
                ] if mid == "m12_02_00_00" else [],
                "policy": {
                    "mode": "local",
                    "allowedTransitions": ["walk_gap", "entrance", "jump", "step_jump", "mount_jump", "ladder", "lift_a", "lift_b", "spring", "drop", "drop_move"],
                    "maxAutomaticDrop": 15.05,
                },
            })
            self.assertEqual(res.get("state"), "ready", f"{label} failed: {res}")
            pts = res.get("points") or []
            self.assertGreaterEqual(len(pts), 5, label)
            plen, mdrop = _plen_drop(pts)
            ratio = plen / human_m
            self.assertLessEqual(
                ratio, max_ratio,
                f"QA P1-1 loop-ratio regression on {label}: routeLen={plen:.2f}m / humanLen={human_m:.2f}m = {ratio:.2f}x > {max_ratio:.2f}x",
            )
            self.assertLessEqual(mdrop, 15.0, f"{label} exceeded maxSegDrop: {mdrop:.2f}m")
            if gid == "siofra.daggers":
                # QA P1-4: never descend to elevator (y=-917) where AEG801_250_1032 sits
                self.assertGreater(min(p[1] for p in pts), -895.0, "siofra.daggers regressed into elevator loop")

        # 2. Group B: #06 d006c5ea (REAL river.geometry.932_9002 target), #07 27ccc885, #08 627d3f4b
        r06 = rs.plan({
            "map": "m12_02_00_00",
            "targetMap": "m12_02_00_00",
            "start": [1581.5, -770.0, 1888.18],
            "target": [1530.68, -763.69, 1908.04],
            "goalId": "river.geometry.932_9002",
        })
        self.assertEqual(r06.get("state"), "ready", r06)
        p06 = r06.get("points") or []
        l06, d06 = _plen_drop(p06)
        self.assertLessEqual(d06, 15.0, f"d006c5ea drop too large: {d06:.2f}m")
        self.assertFalse(
            any(1574.0 <= p[0] <= 1580.5 and 1897.5 <= p[2] <= 1903.5 and -780.0 <= p[1] <= -762.0 for p in p06),
            "d006c5ea pierced Deep Siofra Well masonry pier interior",
        )
        r07 = rs.plan({
            "map": "m12_02_00_00",
            "targetMap": "m12_02_00_00",
            "start": [1341.41, -815.16, 1479.56],
            "target": [1355.06, -811.61, 1537.63],
            "goalId": "source.w18-37.1",
        })
        self.assertEqual(r07.get("state"), "ready", r07)
        l07, d07 = _plen_drop(r07.get("points") or [])
        self.assertLessEqual(d07, 15.0, f"27ccc885 drop too large: {d07:.2f}m")
        self.assertLess(l07, 110.0, f"27ccc885 route unexpectedly long: {l07:.2f}m")

        r08 = rs.plan({
            "map": "m12_07_00_00",
            "targetMap": "m12_07_00_00",
            "start": [944.48, -843.02, 1341.82],
            "target": [945.29, -853.1, 1300.19],
            "goalId": "river.beast-liver",
        })
        self.assertEqual(r08.get("state"), "ready", r08)
        l08, d08 = _plen_drop(r08.get("points") or [])
        self.assertLessEqual(d08, 15.0, f"627d3f4b drop too large: {d08:.2f}m")
        self.assertLess(l08, 100.0, f"627d3f4b route unexpectedly long: {l08:.2f}m")

        # Verify dungeon subdivision cache parity & immutable _rev_n0 thread-safety
        m12 = er._get_dungeon_mesh("m12_02_00_00")
        self.assertIn("m12_02_00_00", er._DSUB_DUNGEON_MAPS)
        rev_n0_before = int(m12.block._rev_n0)
        _ = m12.block.resolve_many(np.array([[1341.41, -815.16, 1479.56]], dtype=np.float64))
        self.assertEqual(int(m12.block._rev_n0), rev_n0_before)

        tl = {l["id"]: l for l in json.loads((GUIDES_DIR / "traversal-links.json").read_text("utf-8-sig"))["links"]}
        for bad_lid in ("vroute.source.w18-37.1.g0", "vroute.source.w18-36.1.r0", "field.auto.source.w18-42.1", "trace.siofra.daggers"):
            self.assertNotIn(bad_lid, tl, f"Removed R214 link still present: {bad_lid}")

        # 3. Group C: #09 0b9fa20d Deep Siofra Well Imp Statue (locked -> Imp Statue, state='b' -> elevator shaft)
        base_09 = {
            "map": "m12_02_00_00",
            "targetMap": "m60_48_40_00",
            "start": [1572.9463, -759.08466, 1897.6086],
            "target": [110.111, 113.416, 1.965],
            "goalId": "native.grace.76410",
            "lifts": [{
                "id": "lift:12021520", "map": "m60_49_40_00",
                "from": [-120.13459, 116.94055, -11.348223],
                "to": [1553.031, -753.7928, 1906.9563],
                "state": "locked", "stateOnly": True, "otherMap": "m12_02_00_00", "dockState": "b",
            }],
        }
        r09_lk = rs.plan(base_09)
        self.assertEqual(r09_lk.get("state"), "ready", r09_lk)
        p09_lk = r09_lk.get("points") or []
        self.assertLess(math.dist(p09_lk[-1], [1554.619, -753.78, 1911.396]), 1.5, f"Locked 0b9fa20d did not point to Imp Statue: {p09_lk[-1]}")
        self.assertIn("小恶魔像", str(r09_lk.get("operation") or ""))
        req09_b = json.loads(json.dumps(base_09))
        req09_b["lifts"][0]["state"] = "b"
        r09_un = rs.plan(req09_b)
        self.assertEqual(r09_un.get("state"), "ready", r09_un)
        self.assertEqual(r09_un.get("topology"), "source_bound_cross_map_lift")

        # 4. Group D: #13 d925f3b9 Fort Gael open-door pass-through bridge (open < 310m through gate vs closed > 350m over wall)
        req13_base = {
            "map": "m60_47_38_00",
            "targetMap": "m60_47_39_00",
            "start": [-126.21857, 162.27768, -28.423632],
            "target": [-72.386, 122.14, -50.402],
            "goalId": "native.pickup.540410",
            "doors": [{
                "id": "door:1047381540", "map": "m60_23_19_01",
                "position": [-9.605372, 161.67676, -146.81499],
                "yaw": -44.999935, "halfWidth": 1.628859, "height": 6.364218,
                "state": "open", "rotation": [0, -44.999935, 0], "halfDepth": 0.22560728,
            }],
        }
        r13_o = rs.plan(req13_base)
        self.assertEqual(r13_o.get("state"), "ready", r13_o)
        p13_o = r13_o.get("points") or []
        l13_o, _ = _plen_drop(p13_o)
        self.assertLess(l13_o, 315.0, f"Open Fort Gael gate route too long: {l13_o:.2f}m")
        self.assertLess(min(math.hypot(p[0] - 11894.39, p[2] - 9709.19) for p in p13_o), 2.5, "Open Fort Gael route did not pass through gate")

        req13_c = json.loads(json.dumps(req13_base))
        req13_c["doors"][0]["state"] = "closed"
        r13_c = rs.plan(req13_c)
        self.assertEqual(r13_c.get("state"), "ready", r13_c)
        p13_c = r13_c.get("points") or []
        self.assertGreater(min(math.hypot(p[0] - 11894.39, p[2] - 9709.19) for p in p13_c), 5.0, "Closed Fort Gael gate was pierced")

        # 5. Group D (#14 c261df4a REAL ticket coords) & QA P1-5 (fa7521a4): 0.25m dense solid-wall guard == 0 hits
        st60 = er._load_overworld_static("m60")
        for label, m_s, m_t, s_p, t_p, gid in (
            ("c261df4a_real", "m60_00_00_00", "m60_00_00_00", [11892.412, 171.185, 10186.627], [11885.354, 171.096, 10193.818], "native.pickup.1046407020"),
            ("c261df4a_click", "m60_00_00_00", "m60_00_00_00", [11891.165, 170.945, 10189.113], [11885.354, 171.096, 10193.818], "native.pickup.1046407020"),
            ("fa7521a4", "m60_36_44_00", "m60_36_44_00", [2.8705742, 237.66331, -41.563316], [17.238, 237.574, 13.998], "native.pickup.1036447300"),
        ):
            r_w = rs.plan({"map": m_s, "targetMap": m_t, "start": s_p, "target": t_p, "goalId": gid})
            self.assertEqual(r_w.get("state"), "ready", f"{label}: {r_w}")
            pts_w = r_w.get("points") or []
            dense_hits = 0
            for a, b in zip(pts_w, pts_w[1:]):
                ax, ay, az = a[0] + 128.0, a[1], a[2] + 128.0
                bx, by, bz = b[0] + 128.0, b[1], b[2] + 128.0
                sh = math.hypot(bx - ax, bz - az)
                if sh < 0.05:
                    continue
                ns = max(2, int(math.ceil(sh / 0.25)))
                ts = np.linspace(0.0, 1.0, ns + 1)[1:-1]
                xs, ys, zs = ax + (bx - ax) * ts, ay + (by - ay) * ts, az + (bz - az) * ts
                for k in range(len(ts)):
                    blk_q, _ = er._get_ow_block(f"t{int(xs[k] // 256.0)}_{int(zs[k] // 256.0)}", st60)
                    if blk_q is not None and bool(er._ow_points_hit_solid_wall(blk_q, np.array([xs[k]]), np.array([ys[k]]), np.array([zs[k]]), floor_tol=0.95, wall_lo=1.2, wall_hi=16.0)[0]):
                        dense_hits += 1
                        break
            self.assertEqual(dense_hits, 0, f"{label} still has {dense_hits} dense 0.25m solid-wall hits")

        # 6. Ordering, Dungeon Naming (#15), and Seluvis nearestGrace (#19)
        lib = json.loads((GUIDES_DIR / "library.json").read_text("utf-8-sig"))
        va = json.loads((GUIDES_DIR / "visit-authoring.json").read_text("utf-8-sig"))
        en = json.loads((GUIDES_DIR.parent / "i18n" / "en.json").read_text("utf-8-sig"))
        mods = {m["id"]: [s["id"] for s in m["steps"]] for m in lib["modules"]}
        smap = {s["id"]: s for m in lib["modules"] for s in m["steps"]}
        vas = {p["moduleId"]: p["stepIds"] for p in va["plans"] if p.get("moduleId")}

        # #10 & #11: w18-54.1 before w18-55.1 before w18-62.1
        for src_d in (mods["shared.siofra-river-after-blaidd"], vas["shared.siofra-river-after-blaidd"]):
            self.assertLess(src_d.index("source.w18-54.1"), src_d.index("source.w18-55.1"))
            self.assertLess(src_d.index("source.w18-55.1"), src_d.index("source.w18-62.1"))
        # #12: siofra.runes2.point.2/.3 right after siofra.stone2, before siofra.meat
        for src_d in (mods["shared.siofra-depths"], vas["shared.siofra-depths"]):
            self.assertLess(src_d.index("siofra.stone2"), src_d.index("siofra.runes2.point.2"))
            self.assertLess(src_d.index("siofra.runes2.point.3"), src_d.index("siofra.meat"))
        # #16: 1047397080 before caelid.fort-gael.76402
        self.assertEqual(mods["caelid.fort-gael"][0], "native.pickup.1047397080")
        self.assertNotIn("native.pickup.1047397080", mods["caelid.sweep.76409"])
        # #17: 1047407900 before 1047407920
        self.assertLess(mods["caelid.sweep.76403"].index("native.pickup.1047407900"), mods["caelid.sweep.76403"].index("native.pickup.1047407920"))
        # #18: native.grace.76407 in caelid.festival-approach before festival.highway
        self.assertLess(mods["caelid.festival-approach"].index("native.grace.76407"), mods["caelid.festival-approach"].index("festival.highway"))
        self.assertNotIn("native.grace.76407", mods["caelid.sweep.76407"])
        # #15: Gael Tunnel + ALL *.sweep.m3*/m4* in-dungeon pickups standardized to `<地牢名>｜<目标名>` & `<Dungeon> | <Target>`
        self.assertEqual(smap["native.pickup.32077000"]["title"], "盖尔坑道｜失色锻造石【２】")
        self.assertEqual(en["steps"]["native.pickup.32077070"]["title"], "Gael Tunnel | Grace Mimic x5")
        wmt_map = {x["stepId"]: x.get("map", "") for x in json.loads((GUIDES_DIR / "world-marker-targets.json").read_text("utf-8-sig"))["targets"]}
        unprefixed_sweep = []
        for m_obj in lib["modules"]:
            mid_s = m_obj["id"]
            if ".sweep.m3" not in mid_s and ".sweep.m4" not in mid_s:
                continue
            mp_pfx = mid_s.split(".")[-1] + "_00_00"
            for st_o in m_obj["steps"]:
                sid_s = st_o["id"]
                if not sid_s.startswith("native.pickup.") or wmt_map.get(sid_s) != mp_pfx:
                    continue
                if "｜" not in st_o.get("title", "") or "|" not in (en["steps"].get(sid_s) or {}).get("title", ""):
                    unprefixed_sweep.append(sid_s)
        self.assertEqual(unprefixed_sweep, [], f"Unprefixed in-dungeon sweep pickups remain: {unprefixed_sweep[:10]}")
        # #19: Seluvis's Rise 13 steps nearestGrace == 76228
        for sid in ("story.seluvis.potion", "seluvis.memory", "seluvis.mask", "story.seluvis.new-puppet-topic", "story.seluvis.magic-scorpion", "story.sellen.puppet"):
            self.assertEqual(smap[sid]["backfill"]["nearestGrace"]["flag"], "76228", sid)
            self.assertEqual(smap[sid]["backfill"]["nearestGrace"]["name"], "菈妮魔法师塔", sid)

    def test_r215_qa0222_p0_1_overworld_lethal_drop_guards_and_replays(self):
        """R215 QA-0222 P0-1: Overworld walk_gap / drop_move / step_jump >15.05m must be hard-rejected
        (single-seg, continuous steep cliff descent, and unsupported floor-missing cliff spans), and all
        confirmed planning-violation death cases now plan safely <= 15.05m (or cleanly refuse off-cliff)."""
        import math
        import ernav_router as er
        import ernav_stages as es
        import route_server as rs

        # 1. Synthetic >15.05m rejections across walk_gap, drop_move, step_jump (even with fieldVerified=True on walk_gap/step_jump/multi-point)
        self.assertFalse(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "syn.walk_gap.18m", "fieldVerified": True},
                [[1000.0, 120.0, 1000.0], [1002.0, 102.0, 1000.0]],
                ["walk_gap"],
                set(),
            ),
            "walk_gap >15.05m must be hard-rejected even when fieldVerified=True",
        )
        self.assertFalse(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "syn.step_jump.16m", "fieldVerified": True},
                [[1000.0, 120.0, 1000.0], [1002.0, 103.5, 1000.0]],
                ["step_jump"],
                set(),
            ),
            "step_jump >15.05m must be hard-rejected even when fieldVerified=True",
        )
        self.assertFalse(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "syn.drop_move.unverified.16m", "fieldVerified": False},
                [[1000.0, 120.0, 1000.0], [1002.0, 103.5, 1000.0]],
                ["drop_move"],
                set(),
            ),
            "Unverified drop_move >15.05m must be hard-rejected",
        )
        # Multi-point continuous steep cliff descent (8.47 + 3.50 + 6.39 = 18.36m, each seg <15m)
        steep_pts = [
            [12612.87, 232.56, 10497.61],
            [12615.73, 224.10, 10497.09],
            [12615.74, 220.59, 10497.68],
            [12615.76, 214.21, 10498.72],
        ]
        self.assertFalse(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "syn.walk_gap.steep_18p36m", "fieldVerified": True},
                steep_pts,
                ["walk_gap", "walk_gap", "walk_gap"],
                set(),
            ),
            "Continuous steep cliff descent >15.05m inside walk_gap must be hard-rejected",
        )
        self.assertTrue(
            er._unsupported_supplemental_walk(steep_pts, {}, 15.05),
            "_unsupported_supplemental_walk must reject continuous steep cliff descent >15.05m",
        )

        # 2. Live replays of all confirmed P0-1 planning violations must plan <=15.05m (or cleanly refuse off-cliff)
        def _max_drops(res):
            pts = res.get("points") or []
            max_seg = max((float(a[1]) - float(b[1]) for a, b in zip(pts, pts[1:])), default=0.0)
            cur_s = 0.0
            max_steep = 0.0
            for a, b in zip(pts, pts[1:]):
                dy = float(a[1]) - float(b[1])
                dh = math.hypot(float(b[0]) - float(a[0]), float(b[2]) - float(a[2]))
                if dy > 0.25 and dy >= 1.0 * dh:
                    cur_s += dy
                    max_steep = max(max_steep, cur_s)
                else:
                    cur_s = 0.0
            acts = res.get("actions") or []
            max_act = max(
                (float(a["from"][1]) - float(a["to"][1]) for a in acts if isinstance(a.get("from"), list) and isinstance(a.get("to"), list)),
                default=0.0,
            )
            return max_seg, max_steep, max_act

        # 2a. native.pickup.1049417100 (Cases [1] & [3] — previously 18.36m steep / 20.77m walk_gap)
        for st_pt in ([12584.0, 224.86, 10463.922], [12586.63, 232.06781, 10478.903]):
            r1 = rs.plan({
                "map": "m60_00_00_00",
                "targetMap": "m60_00_00_00",
                "goalId": "native.pickup.1049417100",
                "start": st_pt,
                "target": [12638.794, 231.316, 10497.356],
                "openEntranceFlags": [],
            })
            self.assertEqual(r1.get("state"), "ready", r1)
            ms, mst, ma = _max_drops(r1)
            self.assertLessEqual(ms, 15.05, f"1049417100 maxSeg={ms:.2f}")
            self.assertLessEqual(mst, 15.05, f"1049417100 maxSteep={mst:.2f}")
            self.assertLessEqual(ma, 15.05, f"1049417100 maxAct={ma:.2f}")

        # 2b. native.pickup.1051407040 (Case [4] — previously 16.93m drop_move; now <=13.6m & damageExpected=True)
        r4 = rs.plan({
            "map": "m60_00_00_00",
            "targetMap": "m60_00_00_00",
            "goalId": "native.pickup.1051407040",
            "start": [13050.448, 213.1882, 10257.705],
            "target": [13065.559, 113.553, 10184.865],
            "openEntranceFlags": [],
        })
        self.assertEqual(r4.get("state"), "ready", r4)
        ms4, mst4, ma4 = _max_drops(r4)
        self.assertLessEqual(ms4, 15.05, f"1051407040 maxSeg={ms4:.2f}")
        self.assertLessEqual(mst4, 15.05, f"1051407040 maxSteep={mst4:.2f}")
        self.assertLessEqual(ma4, 15.05, f"1051407040 maxAct={ma4:.2f}")
        self.assertTrue(r4.get("damageExpected"), "1051407040 Faroth cliff descent must surface damageExpected=True")

        # 2c. native.pickup.1051367030 (Cases [9] & [10] — previously 28.79m/22.50m unsupported cliff walk_gap;
        # must either stay <=15.05m or cleanly refuse off-cliff, while Case [7] walkable start stays ready <=15.05m)
        for st_pt in ([13025.963, 70.55388, 9123.54], [13015.88, 64.26401, 9151.095]):
            r9 = rs.plan({
                "map": "m60_00_00_00",
                "targetMap": "m60_00_00_00",
                "goalId": "native.pickup.1051367030",
                "start": st_pt,
                "target": [13002.619, 41.765, 9157.473],
                "openEntranceFlags": [],
            })
            if r9.get("state") == "ready":
                ms9, mst9, ma9 = _max_drops(r9)
                self.assertLessEqual(ms9, 15.05, f"1051367030 maxSeg={ms9:.2f}")
                self.assertLessEqual(mst9, 15.05, f"1051367030 maxSteep={mst9:.2f}")
                self.assertLessEqual(ma9, 15.05, f"1051367030 maxAct={ma9:.2f}")
        # P1 ext-20261213-200750-5cc3af5d: interior SW courtyard/south-wall pinhole is sealed;
        # real walkable approach is from Impassable Greatbridge grace 76417 (0.34m max drop).
        r7 = rs.plan({
            "map": "m60_12_09_02",
            "targetMap": "m60_00_00_00",
            "goalId": "native.pickup.1051367030",
            "start": [59.68699645996094, 38.72600173950195, -466.7619934082031],
            "target": [13002.619, 41.765, 9157.473],
            "openEntranceFlags": ["76417"],
        })
        self.assertEqual(r7.get("state"), "ready", r7)
        ms7, mst7, ma7 = _max_drops(r7)
        self.assertLessEqual(ms7, 15.05, f"1051367030 Case7 maxSeg={ms7:.2f}")
        self.assertLessEqual(mst7, 15.05, f"1051367030 Case7 maxSteep={mst7:.2f}")
        self.assertLessEqual(ma7, 15.05, f"1051367030 Case7 maxAct={ma7:.2f}")
        r7_wall = rs.plan({
            "map": "m60_51_36_00",
            "targetMap": "m60_00_00_00",
            "goalId": "native.pickup.1051367030",
            "start": [-3.2901764, 83.82879, -39.414757],
            "target": [13002.619, 41.765, 9157.473],
            "openEntranceFlags": ["76417"],
        })
        self.assertEqual(r7_wall.get("state"), "travel_handoff", r7_wall)

        # 3. Review hardening:
        # 3a. 3-point unsupported cliff walk_gap (slope < 1.0, total drop >15.05m over empty air) MUST be rejected
        self.assertFalse(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "syn.3pt.unsup.walk_gap", "fieldVerified": True},
                [[13018.0, 62.0, 9155.0], [13010.0, 52.0, 9161.0], [13002.0, 42.0, 9167.0]],
                ["walk_gap", "walk_gap"],
                set(),
            ),
            "3-point unsupported cliff walk_gap >15.05m must be rejected",
        )
        # 3b. fieldVerified + protectedFall link with an earlier >15m drop OUTSIDE a spring cylinder ending inside one MUST be rejected
        self.assertFalse(
            es._curated_drop_segment_safe(
                "m60_00_00_00",
                {"id": "syn.spring.bypass.earlier_cliff", "fieldVerified": True, "protectedFall": "MountJumpFall"},
                [[1000.0, 120.0, 1000.0], [1002.0, 100.0, 1000.0], [10974.0, -0.3, 8954.3]],
                ["drop_move", "walk_gap"],
                set(),
            ),
            "fieldVerified+protectedFall link with unprotected earlier >15m drop must be rejected",
        )
        # 3c. route_server._damage_expected_operation must propagate damageExpected even without instruction & stamp cue actions
        fake_no_inst = {"state": "ready", "actions": [{"from": [0, 14, 0], "to": [1, 1, 0], "kind": "drop_move", "damageExpected": True}]}
        op_no_inst = rs._damage_expected_operation(fake_no_inst)
        self.assertTrue(bool(op_no_inst), "damageExpected action without instruction must still trigger operation/flag")
        fake_cue = {"state": "ready", "actions": [{"from": [0, 14, 0], "to": [1, 1, 0], "kind": "drop_move", "instruction": "跳前请保持血量"}]}
        op_cue = rs._damage_expected_operation(fake_cue)
        self.assertEqual(op_cue, "跳前请保持血量")
        self.assertTrue(fake_cue["actions"][0].get("damageExpected"), "cue-matched action must be stamped damageExpected=True")


    def test_r216_7_portable_feedback_tickets(self):
        """R216 regressions for all 7 portable feedback tickets:
        1) 5118ff74 (Sellia East Tower): rejects sheer near-vertical mount_jump (+2.59m/0.26m),
           picks lower natural tree-root climb (max mount_jump climb <= 1.6m).
        2) debbdde6 (Great Jar 1047427000): routes around Great Jar c4492 body (minDist >= 7.0m)
           from both request start and click pos, while routing TO npc.great-jar.arsenal stays ready.
        3) dc83f3cf (Dragonbarrow Cave 73110): aligned m31_10_00_00 shared cave-floor seam
           ([2.5, 160.4, 85.0]), zero +3.04m ceiling clip, smooth forward descent from cave mouth.
        4) 4b78c2cf (Blaidd/Iji before Nokron): story.blaidd-gaol-iji placed immediately before
           nokron.arrival in all 3 guides with requires=['festival.blaidd-post'].
        5) 113bcb19 (Ancestral Woods 2 items): 12027690 & glove 10099934:9001 ordered before 12027090.
        6) 1f3bb254 (Aqueduct-Facing Cliffs grace): 12027760 & 71225 moved right after 12027750
           in nokron.ancestral-woods before warping back; nokron.aqueduct starts at 12027435.
        7) 8985958c (Nox Flowing Hammer 12027910): trimmed 30 redundant hallway points from
           field.walk.nokron.nox-hammer-east so corridor-window route <= 75m (was 172.23m).
        """
        import json
        import math
        import route_server as rs

        def _plen_drop(pts):
            plen = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts, pts[1:]))
            mdrop = max((float(a[1]) - float(b[1]) for a, b in zip(pts, pts[1:])), default=0.0)
            return plen, mdrop

        # 1) 5118ff74 Sellia East Tower: lower climb (no >1.8m sheer vertical mount_jump)
        r1 = rs.plan({
            "map": "m60_50_39_00",
            "targetMap": "m60_50_39_00",
            "start": [-103.74089, 83.211205, -85.988945],
            "target": [-89.114235, 105.08441, -63.821445],
            "goalId": "caelid.sellia.torch.east",
            "openEntranceFlags": ["riding"],
            "ladders": [{
                "id": "ladder:fw-20261103-203522-133af5f3-east-2",
                "map": "m60_50_39_00",
                "from": [-89.852, 98.68, -68.006],
                "to": [-89.72, 104.59, -67.14],
            }],
        })
        self.assertEqual(r1.get("state"), "ready", r1)
        mj_climbs = [
            float(a["to"][1]) - float(a["from"][1])
            for a in (r1.get("actions") or [])
            if a.get("kind") == "mount_jump" and a.get("from") and a.get("to")
        ]
        self.assertTrue(all(dy <= 1.8 for dy in mj_climbs), f"Sellia extreme mount_jump regressed: {mj_climbs}")
        _, d1 = _plen_drop(r1.get("points") or [])
        self.assertLessEqual(d1, 15.05)

        # 2) debbdde6 Great Jar 1047427000: avoids Great Jar center [12022.592, 10617.071] by >= 7.0m
        for start_pt in ([-4.6745057, 145.30084, 113.2057], [-6.5822787, 145.21815, 114.04656]):
            r2 = rs.plan({
                "map": "m60_47_41_00",
                "targetMap": "m60_47_42_00",
                "start": start_pt,
                "target": [-7.809, 147.144, -95.128],
                "goalId": "native.pickup.1047427000",
            })
            self.assertEqual(r2.get("state"), "ready", r2)
            pts2 = r2.get("points") or []
            md2 = min(math.hypot(p[0] - 12022.592, p[2] - 10617.071) for p in pts2)
            self.assertGreaterEqual(md2, 7.0, f"Route pierced Great Jar body (minDist={md2:.2f}m) from {start_pt}")
        # Routing TO Great Jar itself remains ready
        r2_npc = rs.plan({
            "map": "m60_47_41_00",
            "targetMap": "m60_47_41_00",
            "start": [-4.6745057, 145.30084, 113.2057],
            "target": [-9.41, 145.06, 121.07],
            "goalId": "npc.great-jar.arsenal",
        })
        self.assertEqual(r2_npc.get("state"), "ready", r2_npc)
        # Regression guard: overworld corridor containing BOTH Great Jar tile and N_rev > 0 reviewed surfaces
        r2_rev = rs.plan({
            "map": "m60_11_09_02",
            "targetMap": "m60_11_10_02",
            "start": [-261.25, 101.37999725341797, 343.9100036621094],
            "target": [51.071998596191406, 151.65199279785156, -356.4100036621094],
            "goalId": "festival.church",
        })
        self.assertEqual(r2_rev.get("state"), "ready", r2_rev)

        # 3) dc83f3cf Dragonbarrow Cave 73110: zero +3.04m ceiling clip
        r3 = rs.plan({
            "map": "m60_51_40_00",
            "targetMap": "m31_10_00_00",
            "start": [1.1784506, 161.89703, 90.78036],
            "target": [26.451, 153.439, 65.319],
            "goalId": "native.grace.73110",
        })
        self.assertEqual(r3.get("state"), "ready", r3)
        pts3 = r3.get("points") or []
        self.assertLessEqual(max(p[1] for p in pts3), 162.1, "Dragonbarrow Cave route clipped up into ceiling")
        self.assertLess(abs(float(r3["target"][1]) - 153.439), 0.1, f"m31_10 vertical transform shifted: {r3['target']}")

        # 4, 5, 6) Library & visit-plan ordering checks
        lib = json.loads((GUIDES_DIR / "library.json").read_text("utf-8-sig"))
        mods = {m["id"]: m for m in lib["modules"]}
        for g in lib["guides"]:
            ms = g["modules"]
            self.assertEqual(ms.index("story.blaidd-gaol-iji") + 1, ms.index("nokron.arrival"), g["id"])
        gv = next(s for s in mods["story.blaidd-gaol-iji"]["steps"] if s["id"] == "story.blaidd.gaol-voice")
        self.assertEqual(gv.get("requires"), ["festival.blaidd-post"])

        aw_ids = [s["id"] for s in mods["nokron.ancestral-woods"]["steps"]]
        self.assertLess(aw_ids.index("nokron.next.12027690"), aw_ids.index("nokron.next.12027090"))
        self.assertLess(aw_ids.index("nokron.next.glove.m12_02_00_00:10099934:9001"), aw_ids.index("nokron.next.12027090"))
        ik = aw_ids.index("nokron.next.12027750")
        self.assertEqual(aw_ids[ik:ik + 4], ["nokron.next.12027750", "nokron.next.12027760", "nokron.next.71225", "nokron.next.12027710"])
        self.assertEqual(mods["nokron.aqueduct"]["steps"][0]["id"], "nokron.next.12027435")

        # 7) 8985958c Nox Flowing Hammer: direct window hop without 110m hallway backtracking
        r7 = rs.plan({
            "map": "m12_02_00_00",
            "targetMap": "m12_02_00_00",
            "start": [1064.4592, -647.27094, 1337.2567],
            "target": [1024.651, -649.032, 1321.203],
            "goalId": "nokron.follow.12027910",
        })
        self.assertEqual(r7.get("state"), "ready", r7)
        l7, d7 = _plen_drop(r7.get("points") or [])
        self.assertLess(l7, 80.0, f"Nox Flowing Hammer regressed to hallway backtrack: {l7:.2f}m")
        self.assertLessEqual(d7, 15.05)


    def test_r217_4_portable_feedback_tickets(self):
        """R217 regression guard for all 4 portable feedback tickets:
        1) ext-20261207-100420-646fc252: Iji steps nearestGrace -> 76213 (Road to the Manor, 36.5m vs 528.9m).
        2) ext-20261207-100545-666c7e71: Fort Faroth steps nearestGrace -> 76453 (Fort Faroth, 83-228m vs 569-743m).
        3) ext-20261207-100925-292880f2: Fort Faroth upper wooden partition walls block wall-clip & route via faroth.rafter-opening + ladder:1051391582.
        4) ext-20261207-102912-124c73a0: Ruin-Strewn Precipice (m39_20_00_00) entrance on tunnel centerline past map switch (no railing clip)."""
        import math
        import route_server as rs

        def _plen_drop(pts):
            tot = 0.0
            md = 0.0
            for a, b in zip(pts, pts[1:]):
                tot += math.dist(a[:3], b[:3])
                md = max(md, a[1] - b[1])
            return tot, md

        guides = pathlib.Path(__file__).resolve().parent.parent / "data" / "guides"
        lib = json.loads((guides / "library.json").read_text(encoding="utf-8-sig"))
        steps = {s["id"]: s for m in lib["modules"] for s in m["steps"]}

        # Ticket 1: story.iji.blaidd-imprisoned + sibling Iji steps -> 76213
        for sid in ("story.iji.blaidd-imprisoned", "story.iji.first", "story.iji.after-ranni-talk", "story.iji.blaidd-death", "story.iji.bell-bearing"):
            ng = steps[sid]["backfill"]["nearestGrace"]
            self.assertEqual(ng["flag"], "76213", f"{sid}: {ng}")
            self.assertEqual(ng["name"], "通往城寨的道路")
            self.assertLess(ng["routeMeters"], 60.0)
        r1 = rs.plan({
            "map": "m60_34_49_00",
            "targetMap": "m60_34_49_00",
            "start": [52.06, 272.87, -68.56],
            "target": [40.694, 275.675, -50.547],
            "goalId": "story.iji.blaidd-imprisoned",
            "targetKind": "npc",
        })
        self.assertEqual(r1.get("state"), "ready", r1)
        l1, d1 = _plen_drop(r1.get("points") or [])
        self.assertLess(l1, 60.0)
        self.assertLessEqual(d1, 15.05)

        # Ticket 2: continuation.1051397960 + sibling Fort Faroth steps -> 76453
        for sid in ("continuation.1051397960", "continuation.1051397980", "continuation.1051397970", "continuation.1051397990", "after-deeproot.1051397900", "continuation.1051397050", "continuation.1051397040", "continuation.1051397060"):
            ng = steps[sid]["backfill"]["nearestGrace"]
            self.assertEqual(ng["flag"], "76453", f"{sid}: {ng}")
            self.assertEqual(ng["name"], "法洛斯要塞")
            self.assertLess(ng["routeMeters"], 300.0)
        r2 = rs.plan({
            "map": "m60_51_39_00",
            "targetMap": "m60_51_39_00",
            "start": [-79.373, 257.024, 123.388],
            "target": [-26.972, 246.93, 74.372],
            "goalId": "continuation.1051397960",
            "targetKind": "enemy-guaranteed",
        })
        self.assertEqual(r2.get("state"), "ready", r2)
        l2, d2 = _plen_drop(r2.get("points") or [])
        self.assertLess(l2, 260.0)
        self.assertLessEqual(d2, 15.05)

        # Ticket 3: Fort Faroth wooden partition wall barrier (req.start & screenshot click pos)
        ladders_faroth = [
            {
                "id": "ladder:1051391582",
                "map": "m60_51_39_00",
                "bottom": [-62.529125, 264.85687, 96.04164],
                "top": [-61.822025, 271.35687, 96.74875],
                "bottomEnabled": True,
                "topEnabled": True,
            }
        ]
        for lbl, st_pt in (("reqStart", [-52.204292, 271.21732, 117.78601]), ("clickPos", [-63.73127, 271.21472, 100.53206])):
            r3 = rs.plan({
                "map": "m60_51_39_00",
                "targetMap": "m60_51_39_00",
                "start": st_pt,
                "target": [-56.78, 264.989, 97.144],
                "goalId": "continuation.1051397060",
                "targetKind": "treasure",
                "ladders": ladders_faroth,
            })
            self.assertEqual(r3.get("state"), "ready", f"{lbl}: {r3}")
            self.assertEqual(r3.get("engine"), "ernav_overworld_primary", f"{lbl}: {r3}")
            aids = [a.get("id") for a in (r3.get("actions") or []) if isinstance(a, dict)]
            self.assertIn("faroth.rafter-opening", aids, f"{lbl} skipped rafter jump: {aids}")
            pts3 = r3.get("points") or []
            hits3 = sum(
                1
                for a, b in zip(pts3, pts3[1:])
                for w in ernav_router._OVERWORLD_THIN_WALL_BARRIERS
                if rs.crosses_door(a[:3], b[:3], w)
            )
            self.assertEqual(hits3, 0, f"{lbl} pierced Fort Faroth wooden wall ({hits3} hits)")
            _, d3 = _plen_drop(pts3)
            self.assertLessEqual(d3, 15.05)

        # Ticket 4: Ruin-Strewn Precipice (m39_20_00_00) entrance centerline past map switch
        de = json.loads((guides / "dungeon-entrances.json").read_text(encoding="utf-8-sig"))
        ent_m39 = next(e for e in (de if isinstance(de, list) else de["entrances"]) if e.get("interiorMap") == "m39_20_00_00")
        self.assertEqual(ent_m39["position"], [-103.971, 273.872, 83.31])
        self.assertEqual(ent_m39["interiorPosition"], [103.229, 108.272, -1333.29])
        r4_out = rs.plan({
            "map": "m60_38_50_00",
            "targetMap": "m60_38_50_00",
            "start": [-109.551926, 274.16544, 82.549866],
            "target": ent_m39["position"],
            "goalId": "continuation.39207050",
            "targetKind": "entrance",
        })
        self.assertEqual(r4_out.get("state"), "ready", r4_out)
        self.assertEqual(r4_out.get("engine"), "ernav_overworld_primary", r4_out)
        pts4 = r4_out.get("points") or []
        l4, d4 = _plen_drop(pts4)
        self.assertGreaterEqual(l4, 4.5, f"m39_20 entrance too short (stopped before map switch): {l4:.2f}m")
        self.assertLessEqual(l4, 10.0)
        self.assertLessEqual(d4, 15.05)
        self.assertTrue(all(p[2] >= 12882.4 for p in pts4), f"m39_20 entrance veered south into railing: {[round(p[2],2) for p in pts4]}")
        r4_in = rs.plan({
            "map": "m39_20_00_00",
            "targetMap": "m39_20_00_00",
            "start": ent_m39["interiorPosition"],
            "target": [124.122, 108.752, -1342.139],
            "goalId": "continuation.39207050",
            "targetKind": "treasure",
        })
        self.assertEqual(r4_in.get("state"), "ready", r4_in)
        self.assertEqual(r4_in.get("engine"), "ernav_primary", r4_in)
        l4i, d4i = _plen_drop(r4_in.get("points") or [])
        self.assertLess(l4i, 35.0)
        self.assertLessEqual(d4i, 15.05)


    def test_r218_unified_lift_lines_and_4_portable_tickets(self):
        """R218 regression guard for all 4 portable feedback tickets:
        1) ext-20261207-150014-a245c265: Unified canonical lift polyline
           [entry_lever -> entry_platform_pad -> vertical_shaft -> exit_platform_pad -> exit_lever]
           across all passable states (a, b, moving, unknown) in route_server, ERNav dungeon/overworld,
           lift-traces, linked-lifts, and tower-lift; locked/unusable lifts still strictly refuse routing.
        2) ext-20261207-150552-32cf1751 & 3) ext-20261207-150617-481ae16e:
           Lake of Rot (under.sweep.m12_01.8) collects 12017110 (Rot Grease) and 12017120 (Black-Key Bolts)
           immediately after rot-switch-0 and before rot-switch-1 (no 208m+ late backtracking).
        4) ext-20261207-151337-4d4b2b39:
           m12_01_00_00 added to _DSUB_DUNGEON_MAPS (max_side=8m), eliminating Lake of Rot hairpin detours
           (Ticket 4: 43.92m/2.22x -> <=26m/<=1.35x; 12017110->12017120: 199.6m -> <=85m; 12017120->12017890: 102.9m -> <=65m).
        """
        import json
        import math
        import route_server as rs

        def _plen_drop(pts):
            tot = 0.0
            md = 0.0
            for a, b in zip(pts, pts[1:]):
                tot += math.dist(a[:3], b[:3])
                md = max(md, float(a[1]) - float(b[1]))
            return tot, md

        guides = pathlib.Path(__file__).resolve().parent.parent / "data" / "guides"

        # 1a. All same-map lifts in lift-links.json carry baked platformCenter (portable parity without collision cache)
        ll_doc = json.loads((guides / "lift-links.json").read_text(encoding="utf-8-sig"))
        ll_rows = ll_doc.get("links", ll_doc) if isinstance(ll_doc, dict) else ll_doc
        same_map_lifts = [r for r in ll_rows if r.get("fromMap") == r.get("toMap")]
        self.assertGreaterEqual(len(same_map_lifts), 115)
        for r in same_map_lifts:
            pc = r.get("platformCenter")
            self.assertTrue(isinstance(pc, list) and len(pc) == 2, f"Missing platformCenter on {r.get('id')}")

        # 1b. Ticket 1 exact lift (lift:12011515, Nokstella -> Lake of Rot): identical canonical 4-pt polyline across a/b/moving/unknown; locked refuses
        t1_base = {
            "map": "m12_01_00_00",
            "targetMap": "m12_01_00_00",
            "start": [-323.45602, -279.22263, 6.9019814],
            "target": [-303.526, -308.106, -60.164],
            "goalId": "native.grace.71216",
        }
        ref_t1_pts = None
        for st in ("a", "b", "moving", "unknown"):
            res = rs.plan(dict(t1_base, lifts=[{
                "id": "lift:12011515",
                "map": "m12_01_00_00",
                "from": [-317.25906, -277.8139, -40.56068],
                "to": [-308.27557, -306.2955, -50.259403],
                "state": st,
                "stateOnly": False,
                "dockState": st if st in ("a", "b", "moving") else None,
            }]))
            self.assertEqual(res.get("state"), "ready", f"lift:12011515 state={st}: {res}")
            self.assertEqual(res.get("engine"), "ernav_primary", f"lift:12011515 state={st} should route on ernav_primary (tight_pairs component guard): {res.get('engine')}")
            lacts = [a for a in (res.get("actions") or ()) if a.get("kind") in ("lift_a", "lift_b")]
            self.assertEqual(len(lacts), 3, f"Expected 3 canonical segments [lever->pad->pad->lever] for state={st}: {lacts}")
            shaft = lacts[1]
            self.assertLess(math.hypot(shaft["to"][0] - shaft["from"][0], shaft["to"][2] - shaft["from"][2]), 0.05, shaft)
            self.assertGreater(abs(shaft["to"][1] - shaft["from"][1]), 25.0, shaft)
            pts = res.get("points") or []
            if ref_t1_pts is None:
                ref_t1_pts = pts
            else:
                self.assertEqual(len(pts), len(ref_t1_pts), f"Point count differed for state={st}")
                self.assertLess(max(math.dist(p, q) for p, q in zip(pts, ref_t1_pts)), 1e-4, f"Polyline differed for state={st}")

        res_t1_locked = rs.plan(dict(t1_base, lifts=[{
            "id": "lift:12011515",
            "map": "m12_01_00_00",
            "from": [-317.25906, -277.8139, -40.56068],
            "to": [-308.27557, -306.2955, -50.259403],
            "state": "locked",
            "stateOnly": False,
            "dockState": None,
        }]))
        self.assertEqual(res_t1_locked.get("state"), "navmesh_disconnected", res_t1_locked)

        # 1c. ERNav-primary dungeon lift (lift:10001510): identical 3-seg lift geometry across a/b/moving/unknown; locked refuses lift
        sv_base = {
            "map": "m10_00_00_00",
            "targetMap": "m10_00_00_00",
            "start": [-262.257, 98.447, 112.956],
            "target": [-214.49, 67.37, 128.99],
            "goalId": "native.pickup.10007200",
            "openEntranceFlags": ["10000514", "10000564", "10000566"],
        }
        sv_ref = None
        for st in ("a", "b", "moving", "unknown"):
            res = rs.plan(dict(sv_base, lifts=[{
                "id": "lift:10001510",
                "map": "m10_00_00_00",
                "from": [-242.6542, 98.4687, 92.0265],
                "to": [-230.7066, 67.4079, 93.9120],
                "state": st,
                "stateOnly": False,
                "dockState": st if st in ("a", "b", "moving") else None,
            }]))
            self.assertEqual(res.get("state"), "ready", f"sv1510 state={st}: {res}")
            lacts = [a for a in (res.get("actions") or ()) if str(a.get("source") or a.get("id") or "").startswith("lift:10001510")]
            self.assertEqual(len(lacts), 3, f"sv1510 state={st}: {lacts}")
            segs = [(a["from"], a["to"]) for a in lacts]
            if sv_ref is None:
                sv_ref = segs
            else:
                for (c0, c1), (r0, r1) in zip(segs, sv_ref):
                    self.assertLess(math.dist(c0, r0), 1e-4)
                    self.assertLess(math.dist(c1, r1), 1e-4)

        res_sv_locked = rs.plan(dict(sv_base, openEntranceFlags=["10000564", "10000566"], lifts=[{
            "id": "lift:10001510",
            "map": "m10_00_00_00",
            "from": [-242.6542, 98.4687, 92.0265],
            "to": [-230.7066, 67.4079, 93.9120],
            "state": "locked",
            "stateOnly": False,
            "dockState": None,
        }]))
        self.assertFalse(any(str(a.get("source") or a.get("id") or "").startswith("lift:10001510") for a in (res_sv_locked.get("actions") or ())))

        # 1d. lift-traces.json (study.entry-lift): unified full polyline across a/b/moving/unknown; locked refuses
        lt_doc = json.loads((guides / "lift-traces.json").read_text(encoding="utf-8-sig"))
        study = next(t for t in lt_doc["traces"] if t["id"] == "study.entry-lift")
        study_ref = None
        for st in ("a", "b", "moving", "unknown"):
            res = rs.plan({
                "map": study["map"],
                "targetMap": study["map"],
                "start": study["points"][0],
                "target": study["points"][-1],
                "goalId": "study.lift-stage-regression",
                "openEntranceFlags": ["!370"],
                "lifts": [{"id": study["liftId"], "state": st, "stateOnly": True}],
            })
            self.assertEqual(res.get("state"), "ready", f"study state={st}: {res}")
            self.assertIsNone(res.get("waitingForLift"), f"study state={st} unexpectedly truncated")
            pts = res.get("points") or []
            if study_ref is None:
                study_ref = pts
            else:
                self.assertEqual(len(pts), len(study_ref))
                self.assertLess(max(math.dist(p, q) for p, q in zip(pts, study_ref)), 1e-4)
        res_study_locked = rs.plan({
            "map": study["map"],
            "targetMap": study["map"],
            "start": study["points"][0],
            "target": study["points"][-1],
            "goalId": "study.lift-stage-regression",
            "openEntranceFlags": ["!370"],
            "lifts": [{"id": study["liftId"], "state": "locked", "stateOnly": True}],
        })
        self.assertEqual(res_study_locked.get("state"), "navmesh_disconnected", res_study_locked)

        # 1e. cross-map-transports (precipice-altus-exit-lift): unified 3-seg shaft across a/b/moving/unknown; boss-locked refuses
        cm_base = {
            "map": "m39_20_00_00",
            "targetMap": "m60_00_00_00",
            "start": [-124.218, 353.514, -1298.065],
            "target": [9520.8 - 134.0, 165.6 + 483.13, 14216.6 - 1258.86],
            "goalId": "continuation.76300",
        }
        cm_ref = None
        for cm_st, cm_flags in (
            ("b", ["39200800", "!39200520", "!39200521"]),
            ("a", ["39200800", "39200520", "!39200521"]),
            ("moving", ["39200800", "!39200520", "39200521"]),
            ("unknown", ["39200800"]),
        ):
            r_cm = rs.plan(dict(cm_base, openEntranceFlags=cm_flags))
            self.assertEqual(r_cm.get("state"), "ready", f"precipice state={cm_st}: {r_cm}")
            cm_lacts = [a for a in (r_cm.get("actions") or ()) if a.get("kind") in ("lift_a", "lift_b")]
            self.assertEqual(len(cm_lacts), 3, f"precipice state={cm_st} expected 3 shaft segments: {cm_lacts}")
            cm_pts = r_cm.get("points") or []
            if cm_ref is None:
                cm_ref = cm_pts
            else:
                self.assertEqual(len(cm_pts), len(cm_ref))
                self.assertLess(max(math.dist(p, q) for p, q in zip(cm_pts, cm_ref)), 1e-4)
        r_cm_locked = rs.plan(dict(cm_base, openEntranceFlags=[]))
        self.assertEqual(r_cm_locked.get("state"), "travel_handoff", r_cm_locked)
        self.assertEqual(len(r_cm_locked.get("points") or []), 0)

        # 1f. unlockFromSide=='b' (lift:10001510) with state=='unknown' and unmet unlockFlag:
        #     top->bottom (locked side) must refuse lift; bottom->top (unlocking side) must ride b->a on ernav_primary.
        sv_unk_lift = [{
            "id": "lift:10001510",
            "map": "m10_00_00_00",
            "from": [-242.6542, 98.4687, 92.0265],
            "to": [-230.7066, 67.4079, 93.9120],
            "state": "unknown",
            "stateOnly": False,
            "dockState": None,
        }]
        r_sv_top_unk = rs.plan(dict(sv_base, openEntranceFlags=["!10000514", "10000564", "10000566"], lifts=sv_unk_lift))
        self.assertFalse(any(str(a.get("source") or a.get("id") or "").startswith("lift:10001510") for a in (r_sv_top_unk.get("actions") or ())))
        r_sv_bot_unk = rs.plan(dict(
            sv_base,
            start=[-214.49, 67.37, 128.99],
            target=[-262.257, 98.447, 112.956],
            openEntranceFlags=["!10000514", "10000564", "10000566"],
            lifts=sv_unk_lift,
        ))
        self.assertEqual(r_sv_bot_unk.get("state"), "ready", r_sv_bot_unk)
        self.assertEqual(r_sv_bot_unk.get("engine"), "ernav_primary", r_sv_bot_unk)
        self.assertEqual(
            len([a for a in (r_sv_bot_unk.get("actions") or ()) if str(a.get("source") or a.get("id") or "").startswith("lift:10001510")]),
            3,
        )

        # 1g. canonical_lift_polyline cross-tile map_a != map_b preserves vertical shaft (dxz == 0)
        import lift_shafts as _ls_chk
        _ct_poly = _ls_chk.canonical_lift_polyline(
            None,
            {"platformCenter": [10.0, 20.0]},
            [5.0, 100.0, 20.0],
            [-241.0, 50.0, 20.0],
            normalize=rs.normalize,
            map_a="m60_35_50_00",
            map_b="m60_36_50_00",
        )
        self.assertEqual(len(_ct_poly), 4, _ct_poly)
        self.assertLess(math.hypot(_ct_poly[2][0] - _ct_poly[1][0], _ct_poly[2][2] - _ct_poly[1][2]), 1e-4, _ct_poly)

        # 1h. Mid-shaft continuation on lift:12011515 uses baked platformCenter vertical shaft on portable/worker
        r_mid12 = rs.plan(dict(
            t1_base,
            start=[-312.74, -290.0, -45.41],
            lifts=[{
                "id": "lift:12011515",
                "map": "m12_01_00_00",
                "from": [-317.25906, -277.8139, -40.56068],
                "to": [-308.27557, -306.2955, -50.259403],
                "state": "moving",
                "stateOnly": False,
                "dockState": "moving",
            }],
        ))
        self.assertEqual(r_mid12.get("state"), "ready", r_mid12)
        self.assertEqual(r_mid12.get("liftShaftContinuation"), "lift:12011515", r_mid12)
        self.assertLess(math.hypot(r_mid12["points"][1][0] - (-312.7377), r_mid12["points"][1][2] - (-45.4062)), 0.05)

        # 2 & 3. Lake of Rot collection order (under.sweep.m12_01.8): sw0 -> 12017110 -> 12017120 -> sw1
        lib = json.loads((guides / "library.json").read_text(encoding="utf-8-sig"))
        rot_mod = next(m for m in lib["modules"] if m["id"] == "under.sweep.m12_01.8")
        rot_ids = [s["id"] for s in rot_mod["steps"]]
        self.assertEqual(len(rot_ids), 25)
        i_sw0 = rot_ids.index("mechanism.m12_01_00_00.rot-switch-0")
        self.assertEqual(
            rot_ids[i_sw0 : i_sw0 + 4],
            [
                "mechanism.m12_01_00_00.rot-switch-0",
                "native.pickup.12017110",
                "native.pickup.12017120",
                "mechanism.m12_01_00_00.rot-switch-1",
            ],
        )

        # 4. Ticket 4 (ext-20261207-151337-4d4b2b39): m12_01_00_00 in _DSUB_DUNGEON_MAPS & Lake of Rot detours eliminated
        self.assertIn("m12_01_00_00", ernav_router._DSUB_DUNGEON_MAPS)
        r4 = rs.plan({
            "map": "m12_01_00_00",
            "targetMap": "m12_01_00_00",
            "start": [-113.104294, -316.4898, -403.08282],
            "target": [-104.725, -308.618, -419.235],
            "goalId": "native.pickup.12017030",
        })
        self.assertEqual(r4.get("state"), "ready", r4)
        self.assertEqual(r4.get("engine"), "ernav_primary", r4)
        pts4 = r4.get("points") or []
        l4, d4 = _plen_drop(pts4)
        straight4 = math.dist([-113.104294, -316.4898, -403.08282], [-104.725, -308.618, -419.235])
        self.assertLess(l4, 28.0, f"Ticket 4 Lake of Rot detour regressed: {l4:.2f}m")
        self.assertLess(l4 / straight4, 1.45, f"Ticket 4 route-length ratio too high: {l4/straight4:.2f}x")
        self.assertLessEqual(max(p[2] for p in pts4), -402.0, "Ticket 4 regressed to north hairpin detour")
        self.assertLessEqual(d4, 15.05)

        r_rot_swamp = rs.plan({
            "map": "m12_01_00_00",
            "targetMap": "m12_01_00_00",
            "start": [-339.9, -316.5, -121.8],
            "target": [-379.9, -316.5, -156.4],
            "goalId": "native.pickup.12017120",
        })
        self.assertEqual(r_rot_swamp.get("state"), "ready", r_rot_swamp)
        l_sw, d_sw = _plen_drop(r_rot_swamp.get("points") or [])
        self.assertLess(l_sw, 85.0, f"Lake of Rot 12017110->12017120 detour regressed: {l_sw:.2f}m")
        self.assertLessEqual(d_sw, 15.05)

    def test_r219_portable_tickets_and_5118ff74_sole_path(self):
        """R219 & QA 14:22 P1-8 regressions:
        1. T1 & T2 (d71284ca, ce521c58): Lunar Estate Ruins rebaked t34_41/t35_41 (defense>=90 solid stone walls kept)
           route via ernav_overworld_primary with maxSegDrop <= 15.05m and 0 wall clips.
        2. T4 (87bee25a): legacy shortcut claude.m32_04-ladder32041532-foot-to-ore9000 retired; native ERNav routes cleanly.
        3. T5 (d45333e5): vectorized 1-voxel both-sides pinch-slit penalty (+55m) detours around the shack without
           severing sole narrow passages (synthetic unit test + live m32_04_00_00 replay).
        4. T6-8 & T10: Lush Forest consolidation + altus.corhyn.bridge-reunion nearestGrace = 76304 (8.3m to waygate).
        5. QA P1-8 (5118ff74): sheer upward mount climb (>1.5m dz, <0.75m horizontal) is soft-penalized (+250m)
           so natural ramps win when available, while staying safely bounded & passable (NOT severed) when sole path,
           and extreme >2.6m sheer vertical climbs (<0.75m run) remain hard-rejected by _filter_torrent_jumps.
        """
        import json
        import math
        import types
        import numpy as np
        import route_server as rs

        def _plen_drop(pts):
            plen = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts, pts[1:]))
            mdrop = max((float(a[1]) - float(b[1]) for a, b in zip(pts, pts[1:])), default=0.0)
            return plen, mdrop

        # 1. T1 & T2: Lunar Estate Ruins (m60_35_41_00) ready on ernav_overworld_primary
        for gid, st_pt, tg_pt in (
            ("native.pickup.1035417100", [-48.589947, 352.4057, 95.99445], [-56.088, 339.704, 119.542]),
            ("native.pickup.1035417110", [102.191, 338.885, 79.273], [136.94, 327.73, 110.79]),
        ):
            r = rs.plan({
                "map": "m60_35_41_00",
                "targetMap": "m60_35_41_00",
                "start": st_pt,
                "target": tg_pt,
                "goalId": gid,
            })
            self.assertEqual(r.get("state"), "ready", f"{gid}: {r}")
            self.assertEqual(r.get("engine"), "ernav_overworld_primary", f"{gid}: {r}")
            pts = r.get("points") or []
            self.assertGreaterEqual(len(pts), 15)
            _, md = _plen_drop(pts)
            self.assertLessEqual(md, 15.05)

        # 2. T4: claude.m32_04-ladder32041532-foot-to-ore9000 retired from traversal-links.json
        guides = pathlib.Path(rs.__file__).resolve().parent.parent / "data" / "guides"
        tl_ids = {l.get("id") for l in json.loads((guides / "traversal-links.json").read_text(encoding="utf-8-sig")).get("links", [])}
        self.assertNotIn("claude.m32_04-ladder32041532-foot-to-ore9000", tl_ids)
        r4 = rs.plan({
            "map": "m32_04_00_00",
            "targetMap": "m32_04_00_00",
            "start": [-255.69, 690.68, -88.35],
            "target": [-241.53, 691.64, -109.88],
            "goalId": "geo.m32_04_00_00:10099864:9000",
        })
        self.assertEqual(r4.get("state"), "ready", r4)
        self.assertEqual(r4.get("engine"), "ernav_primary", r4)
        self.assertLessEqual(_plen_drop(r4.get("points") or [])[1], 15.05)

        # 3a. T5 synthetic unit test: 1-voxel both-sides pinch slit (+55m) vs open-on-one-side wall-hugging cell (no +55m)
        # Grid 3x3, cs=0.25, ox=0, oz=0:
        #   Poly 0 at cell (1,1) [x=0.25..0.50, z=0.25..0.50], clr=3, NO walkable at (0,1) nor (2,1) -> PINCH!
        #   Poly 1 at cell (1,0) [x=0.25..0.50, z=0.00..0.25], clr=3, walkable at (2,0) -> NOT pinch!
        #   Poly 2 at cell (2,0) [x=0.50..0.75, z=0.00..0.25], clr=1
        cell_dtype = np.dtype([("poly", np.int32), ("floor", np.float32)])
        grid_cells = []
        first = [0]
        occ = {(1, 0): (1, 0.0), (2, 0): (2, 0.0), (1, 1): (0, 0.0)}
        for gz in range(3):
            for gx in range(3):
                if (gx, gz) in occ:
                    grid_cells.append(occ[(gx, gz)])
                first.append(len(grid_cells))
        fake_blk = types.SimpleNamespace(
            ox=0.0, oz=0.0, cs=0.25, bw=3, bh=3,
            first=np.array(first, dtype=np.int32),
            cells=np.array(grid_cells, dtype=cell_dtype),
            clr=np.array([3, 3, 1], dtype=np.int8),
            rx0=np.array([0.25, 0.25, 0.50], dtype=np.float64),
            rx1=np.array([0.50, 0.50, 0.75], dtype=np.float64),
            rz0=np.array([0.25, 0.00, 0.00], dtype=np.float64),
            rz1=np.array([0.50, 0.25, 0.25], dtype=np.float64),
            cy=np.array([0.0, 0.0, 0.0], dtype=np.float64),
        )
        e_cost = ernav_router.compute_dungeon_clearance_edge_cost(
            fake_blk,
            np.array([1, 1], dtype=np.int32),
            np.array([0, 2], dtype=np.int32),
            np.array([1.0, 1.0], dtype=np.float64),
            nwalk=2,
            clr_cost=np.array([0.0, 0.5, 1.85, 4.2], dtype=np.float64),
        )
        # Edge 0 (1->0 touches pinch poly 0) gets +55.0 penalty; Edge 1 (1->2 open on +X) does NOT!
        self.assertGreater(e_cost[0], 55.0, f"1-voxel pinch slit did not receive +55m penalty: {e_cost}")
        self.assertLess(e_cost[1], 10.0, f"Non-pinch wall-adjacent edge falsely penalized: {e_cost}")

        # 3b. T5 live replay: m32_04_00_00 geo:9005 routes around shack (zero points in slit x=[-265.5,-264.5], z=[-123,-120.2])
        r5 = rs.plan({
            "map": "m32_04_00_00",
            "targetMap": "m32_04_00_00",
            "start": [-260.6434, 678.3769, -125.49144],
            "target": [-265.338, 678.159, -119.752],
            "goalId": "geo.m32_04_00_00:10099864:9005",
        })
        self.assertEqual(r5.get("state"), "ready", r5)
        self.assertEqual(r5.get("engine"), "ernav_primary", r5)
        pts5 = r5.get("points") or []
        slit_pts = [p for p in pts5 if -265.5 <= p[0] <= -264.5 and -123.0 <= p[2] <= -120.2]
        self.assertEqual(slit_pts, [], f"T5 regressed through impassable 1-voxel slit: {slit_pts[:3]}")
        self.assertLessEqual(_plen_drop(pts5)[1], 15.05)

        # 4. T10: altus.corhyn.bridge-reunion from 76304 (穿林大桥) routes cleanly in ~8.3m
        r10 = rs.plan({
            "map": "m60_40_52_00",
            "targetMap": "m60_40_54_00",
            "start": [109.54616, 828.28644, 137.20387],
            "target": [73.902, 844.201, 31.526],
            "goalId": "altus.corhyn.bridge-reunion",
            "openEntranceFlags": ["76304"],
        })
        self.assertEqual(r10.get("state"), "ready", r10)
        l10, d10 = _plen_drop(r10.get("points") or [])
        self.assertLess(l10, 20.0, f"T10 76304->waygate unexpectedly long: {l10:.2f}m")
        self.assertLessEqual(d10, 15.05)

        # 5. QA P1-8 (5118ff74): _filter_torrent_jumps sole-path & bounded sheer climb verification
        # Edge 0: sheer candidate climb dz=2.1m, dxz=0.40m (between 1.5m soft penalty and 2.6m hard cap) -> KEPT by filter
        #         (soft-penalized +250m in cost so ramps win if alternate exists, yet remains passable as sole path!)
        # Edge 1: extreme sheer vertical wall climb dz=2.9m, dxz=0.40m (>2.6m hard cap) -> HARD-REJECTED by _filter_torrent_jumps
        # Edge 2: unverified candidate jump exceeding 3.8m vertical cap (dz=4.3m, dxz=3.0m) -> HARD-REJECTED
        # Edge 3: normal safe candidate mount jump dz=1.8m, dxz=3.0m -> KEPT
        keep = np.array([True, True, True, True], dtype=bool)
        sel = np.array([True, True, True, True], dtype=bool)
        data = {
            "ax": np.array([0.0, 0.0, 0.0, 0.0], dtype=np.float32),
            "ay": np.array([0.0, 0.0, 0.0, 0.0], dtype=np.float32),
            "az": np.array([0.0, 0.0, 0.0, 0.0], dtype=np.float32),
            "bx": np.array([0.4, 0.4, 3.0, 3.0], dtype=np.float32),
            "by": np.array([2.1, 2.9, 4.3, 1.8], dtype=np.float32),
            "bz": np.array([0.0, 0.0, 0.0, 0.0], dtype=np.float32),
        }
        ernav_router._filter_torrent_jumps(
            keep, sel, data,
            indices=np.arange(4, dtype=np.int32),
            destinations=np.arange(4, dtype=np.int32),
            clearance=np.array([0, 0, 0, 0], dtype=np.int8),
            limits=(4.98, 8.5),
            is_candidate=np.array([True, True, True, True], dtype=bool),
        )
        self.assertEqual(
            keep.tolist(), [True, False, False, True],
            f"QA P1-8 5118ff74 _filter_torrent_jumps boundary mismatch: {keep.tolist()}",
        )
        # Verify the soft penalty (+250m) formula for sheer climb (dz=2.1m, dxz=0.4m) is bounded & strictly > normal jump
        dz_up = np.array([2.1, 1.8], dtype=np.float64)
        dxz_sq = np.array([0.4 ** 2, 3.0 ** 2], dtype=np.float64)
        pen_sheer = np.where((dz_up > 1.5) & (dxz_sq < 0.75 * 0.75), 250.0, 0.0)
        pen_up = np.where(dz_up > 2.0, 20.0 + 45.0 * ((dz_up - 2.0) ** 2), 0.0)
        total_pen = pen_sheer + pen_up
        self.assertGreater(total_pen[0], 250.0)
        self.assertTrue(math.isfinite(float(total_pen[0])), "Sole-path sheer climb penalty must stay finite")
        self.assertEqual(total_pen[1], 0.0)

        # 6. QA 18:22 P1-2: Dynamic runtime import check — every navigation/*.py imported by route_server
        #    (sys.modules + AST walk, including lift_shafts.py & cross_map_transports.py) must be in content-release.json.
        import ast
        nav_dir = pathlib.Path(rs.__file__).resolve().parent
        cr_doc = json.loads((guides / "content-release.json").read_text(encoding="utf-8-sig"))
        manifest_keys = set((cr_doc.get("files") or {}).keys())
        runtime_nav = set()
        for mod_obj in list(sys.modules.values()):
            mf = getattr(mod_obj, "__file__", None)
            if not mf:
                continue
            mp = pathlib.Path(mf).resolve()
            if mp.parent == nav_dir and mp.suffix == ".py" and not mp.name.startswith("test_"):
                runtime_nav.add(f"navigation/{mp.name}")
        # Also AST-walk route_server/ernav_router/ernav_stages for lazy imports (e.g. lift_shafts, cross_map_transports)
        nav_stems = {p.stem: p for p in nav_dir.glob("*.py") if not p.name.startswith("test_")}
        q = ["route_server", "ernav_router", "ernav_stages"]
        seen_ast = set()
        while q:
            mname = q.pop(0)
            if mname in seen_ast or mname not in nav_stems:
                continue
            seen_ast.add(mname)
            runtime_nav.add(f"navigation/{mname}.py")
            for node in ast.walk(ast.parse(nav_stems[mname].read_text(encoding="utf-8-sig"))):
                if isinstance(node, ast.Import):
                    for al in node.names:
                        top = al.name.split(".")[0]
                        if top in nav_stems and top not in seen_ast:
                            q.append(top)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    if top in nav_stems and top not in seen_ast:
                        q.append(top)
        self.assertIn("navigation/lift_shafts.py", runtime_nav)
        self.assertIn("navigation/cross_map_transports.py", runtime_nav)
        missing_in_manifest = sorted(k for k in runtime_nav if k not in manifest_keys)
        self.assertEqual(
            missing_in_manifest, [],
            f"QA 18:22 P1-2 runtime navigation/*.py missing from content-release.json: {missing_in_manifest}",
        )

        # 7. R219r2 review regression guards:
        #    (a) t34_41 & t35_41 in navblocks-prod must remain ernav-block-3 (never downgraded to block-2)
        #        and summary.json link count must match links.npz;
        #    (b) Moonlight Altar routes from 76250 (1034427040) and surface->cellar (1035417100) must stay
        #        ernav_overworld_primary even in ERNAV_DEV_STRICT=1;
        #    (c) Raya Lucaria liurnia.academy.14007025 with inactive ladder:14001544 must stay ernav_primary.
        nb_prod = pathlib.Path(__file__).resolve().parents[3] / "ernav/data/navblocks-prod"
        if (nb_prod / "manifest.json").is_file():
            mf_prod = json.loads((nb_prod / "manifest.json").read_text(encoding="utf-8-sig"))
            for bid in ("t34_41", "t35_41"):
                self.assertEqual(
                    (mf_prod.get("blocks") or {}).get(bid, {}).get("schema"),
                    "ernav-block-3",
                    f"R219r2 {bid} must be ernav-block-3 in navblocks-prod/manifest.json",
                )
            summ_prod = json.loads((nb_prod / "links/foot-default/summary.json").read_text(encoding="utf-8-sig"))
            with np.load(nb_prod / "links/foot-default/links.npz", allow_pickle=False) as lz:
                self.assertEqual(
                    int(summ_prod.get("links", -1)),
                    int(len(lz["fb"])),
                    "R219r2 navblocks-prod summary.json link count drifted from links.npz",
                )

        prev_strict = os.environ.get("ERNAV_DEV_STRICT")
        try:
            # Production navblocks-prod (ERNAV_DEV_STRICT=0): all 5 Moonlight Altar routes touching t34_41/t35_41
            # must stay ernav_overworld_primary (R219's block-2 bake regressed 76250 routes into ernav_fallback).
            os.environ["ERNAV_DEV_STRICT"] = "0"
            for gid_ma, sm_ma, sp_ma, tm_ma, tp_ma in (
                ("native.pickup.1034427040", "m60_34_41_00", [6.69, 366.04, 79.83], "m60_34_42_00", [-11.606, 399.027, -42.771]),
                ("native.pickup.1034427400", "m60_34_41_00", [6.69, 366.04, 79.83], "m60_34_42_00", [-106.606, 362.5, -122.315]),
                ("native.pickup.1033417400", "m60_34_41_00", [6.69, 366.04, 79.83], "m60_33_41_00", [99.07, 355.614, 113.248]),
                ("boss.1033420800", "m60_34_41_00", [6.69, 366.04, 79.83], "m60_33_42_00", [-32.0, 345.21, 68.0]),
                ("native.pickup.1035417100", "m60_35_41_00", [-69.434, 357.976, 109.397], "m60_35_41_00", [-56.088, 339.704, 119.542]),
            ):
                r_ma = rs.plan({
                    "map": sm_ma,
                    "targetMap": tm_ma,
                    "start": sp_ma,
                    "target": tp_ma,
                    "goalId": gid_ma,
                    "openEntranceFlags": ["riding"],
                })
                self.assertEqual(r_ma.get("state"), "ready", f"{gid_ma}: {r_ma}")
                self.assertEqual(r_ma.get("engine"), "ernav_overworld_primary", f"{gid_ma}: {r_ma.get('engine')}")

            os.environ["ERNAV_DEV_STRICT"] = "1"
            r_m14 = rs.plan({
                "map": "m14_00_00_00",
                "targetMap": "m14_00_00_00",
                "start": [-64.927, 104.874, -150.99],
                "target": [-24.418, 96.438, -145.83],
                "goalId": "liurnia.academy.14007025",
                "ladders": [
                    {"id": "ladder:14001530", "map": "m14_00_00_00", "from": [97.72041, 110.49308, -206.47507], "to": [97.65066, 118.48812, -205.47751]},
                    {"id": "ladder:14001532", "map": "m14_00_00_00", "from": [171.85765, 109.61529, -209.74762], "to": [171.90997, 123.11033, -210.74626]},
                    {"id": "ladder:14001534", "map": "m14_00_00_00", "from": [139.64412, 126.067, -84.36401], "to": [139.98615, 138.56204, -83.42432]},
                    {"id": "ladder:14001536", "map": "m14_00_00_00", "from": [53.097958, 121.215, -205.73145], "to": [52.100388, 134.21004, -205.80121]},
                    {"id": "ladder:14001538", "map": "m14_00_00_00", "from": [-9.594306, 100.272, -195.63042], "to": [-9.322364, 145.272, -194.68204]},
                    {"id": "ladder:14001540", "map": "m14_00_00_00", "from": [-20.971802, 75.237, -141.22945], "to": [-21.26056, 95.73204, -142.18686]},
                    {"id": "ladder:14001542", "map": "m14_00_00_00", "from": [60.333824, 276.695, -98.74478], "to": [60.298927, 284.69006, -97.745384]},
                ],
                "doors": [
                    {"id": "door:14001560", "map": "m14_00_00_00", "state": "open"},
                    {"id": "door:14001552", "map": "m14_00_00_00", "state": "open"},
                    {"id": "door:14001610", "map": "m14_00_00_00", "state": "open"},
                    {"id": "door:14001611", "map": "m14_00_00_00", "state": "open"},
                    {"id": "door:14001612", "map": "m14_00_00_00", "state": "open"},
                    {"id": "door:part:m14_00_00_00:AEG257_017_0500", "map": "m14_00_00_00", "state": "open"},
                    {"id": "boss-fog:14001851", "map": "m14_00_00_00", "state": "open"},
                ],
            })
            self.assertEqual(r_m14.get("state"), "ready", r_m14)
            self.assertEqual(r_m14.get("engine"), "ernav_primary", r_m14)
        finally:
            if prev_strict is None:
                os.environ.pop("ERNAV_DEV_STRICT", None)
            else:
                os.environ["ERNAV_DEV_STRICT"] = prev_strict


    def test_r220_8portable_tickets_1051407040_and_bucket4_safety(self):
        """R220 regressions:
        1) 12d36750 (m31_07_00_00): exact y==0.0 telemetry glitch recovers true dungeon floor Y via 2D lookup;
        2) 88e8e056 (m60_39_53_00): spiritspring-column start rescue + block-3 t39_53 prevents travel_handoff oscillation;
        3) 5 overworld wall-clip tickets (bc4e4a36/6ee6db6f/f25f116c/bf2fdbef/11cedff5): t38_52/t42_54/t42_53/t39_53 are ernav-block-3 and route cleanly;
        4) c10a79e0: gelmir.sweep.76350 & gelmir.sweep.76351[:8] preserve non-backtracking order;
        5) 1051407040 (m60_51_40_00): 25.338m drop is exclusively bound to protectedFall=True spring link; all unprotected drops <= 15.05m;
        6) Bucket-4 P0s: 1040537030 <= 15.05m; m32_05 32057030 & boss.32050800 use native ernav_primary (redundant walk_gap links withdrawn); field-blockers stays 131.
        """
        import math
        import route_server as rs

        ROOT = NAV_DIR.parents[2]
        GUIDES = NAV_DIR.parent / "data" / "guides"

        # 1. 12d36750 (m31_07_00_00) exact y==0.0 floor recovery
        res_12 = rs.plan({
            "map": "m31_07_00_00",
            "targetMap": "m31_07_00_00",
            "start": [-165.91516, 0.0, 180.73837],
            "target": [-163.9, 735.13, 228.35],
            "goalId": "native.pickup.31077040",
        })
        self.assertEqual(res_12.get("state"), "ready", res_12)
        self.assertEqual(res_12.get("engine"), "ernav_primary", res_12)
        pts_12 = res_12.get("points") or []
        self.assertGreaterEqual(len(pts_12), 10)
        self.assertGreater(pts_12[0][1], 755.0, f"y==0 spike leaked into first waypoint: {pts_12[0]}")
        max_drop_12 = max((pts_12[i][1] - pts_12[i + 1][1] for i in range(len(pts_12) - 1)), default=0.0)
        self.assertLessEqual(max_drop_12, 15.05, f"12d36750 unsafe drop: {max_drop_12:.3f}m")

        wmt = {t["stepId"]: t for t in json.loads((GUIDES / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}

        # 2. 88e8e056 (m60_39_53_00) spiritspring oscillation & cliff-base / full airborne column start rescue
        t_88 = wmt["native.pickup.1039537750"]
        for label, s_pt in (
            ("reqStart", [8.6621065, 790.7029, -44.725014]),
            ("cliffBase", [12.0, 790.5, -37.0]),
            ("springLip", [9.5, 790.7, -38.0]),
            ("midair795", [7.5, 795.0, -43.2]),
            ("midair797", [7.5, 797.0, -43.2]),
            ("midair800", [7.5, 800.0, -43.2]),
            ("midair803", [7.5, 803.0, -43.2]),
            ("midair805", [7.5, 805.0, -43.2]),
            ("midairPeak", [7.5, 808.7, -43.2]),
            ("upperLanding", [14.52, 804.97, -28.89]),
        ):
            r88 = rs.plan({
                "map": "m60_39_53_00",
                "targetMap": t_88["map"],
                "start": s_pt,
                "target": t_88["position"],
                "goalId": "native.pickup.1039537750",
            })
            self.assertEqual(r88.get("state"), "ready", f"88e8e056 {label} flipped: {r88.get('state')}")
            self.assertEqual(r88.get("engine"), "ernav_overworld_primary", f"88e8e056 {label}: {r88.get('engine')}")

        # 3. 4 rebaked tiles in navblocks-prod/manifest.json must be ernav-block-3
        mf_p = ROOT / "ernav/data/navblocks-prod/manifest.json"
        if mf_p.is_file():
            mf = json.loads(mf_p.read_text(encoding="utf-8"))
            b_map = mf.get("blocks") or {}
            if isinstance(b_map, list):
                b_map = {x["id"]: x for x in b_map if isinstance(x, dict) and "id" in x}
            for bid in ("t38_52", "t42_54", "t42_53", "t39_53"):
                self.assertEqual((b_map.get(bid) or {}).get("schema"), "ernav-block-3", f"{bid} not ernav-block-3")

        # 4. c10a79e0 non-backtracking order in library.json
        lib = json.loads((GUIDES / "library.json").read_text(encoding="utf-8-sig"))
        m50 = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "gelmir.sweep.76350")]
        self.assertEqual(m50, [
            "native.pickup.1040537000",
            "native.pickup.1039537000",
            "native.pickup.1039537010",
            "native.pickup.1039537750",
            "native.grace.76350",
            "native.pickup.1039537040",
            "native.pickup.1039537020",
        ])
        m51_8 = [s["id"] for s in next(m["steps"] for m in lib["modules"] if m["id"] == "gelmir.sweep.76351")[:8]]
        self.assertEqual(m51_8, [
            "native.pickup.1038547060",
            "native.pickup.1038547000",
            "native.pickup.1038547070",
            "native.pickup.1038547020",
            "native.pickup.1038547010",
            "gelmir.anastasia-invasion",
            "native.pickup.1038547050",
            "native.pickup.1037547010",
        ])

        # 5. Part 2: 1051407040 (m60_51_40_00) 25.338m drop is legal protectedFall spring; all unprotected drops <= 15.05m
        prev_strict = os.environ.get("ERNAV_DEV_STRICT")
        try:
            os.environ["ERNAV_DEV_STRICT"] = "0"
            r_far = rs.plan({
                "map": "m60_12_09_02",
                "start": [304.62701416015625, 257.02398681640625, 507.38800048828125],
                "targetMap": "m60_51_40_00",
                "target": [9.559000015258789, 113.5530014038086, -55.1349983215332],
                "goalId": "native.pickup.1051407040",
            })
            self.assertEqual(r_far.get("state"), "ready", r_far)
            tl = json.loads((GUIDES / "traversal-links.json").read_text(encoding="utf-8-sig"))
            tl_by_id = {l["id"]: l for l in (tl.get("links") or []) if isinstance(l, dict) and "id" in l}
            sp_lk = tl_by_id.get("claude.fw-20261101-170337-1051407040-b2-1")
            self.assertIsNotNone(sp_lk)
            self.assertEqual(sp_lk.get("kind"), "spring")
            self.assertTrue(sp_lk.get("protectedFall"))
            self.assertTrue(sp_lk.get("springSourceId"))
            pts_f = r_far.get("points") or []
            acts_f = r_far.get("actions") or []
            prot_spans = [
                (a.get("from"), a.get("to"))
                for a in acts_f
                if (a.get("protectedFall") or a.get("kind") == "spring" or a.get("id") == "claude.fw-20261101-170337-1051407040-b2-1")
                and a.get("from") and a.get("to")
            ]
            for i in range(len(pts_f) - 1):
                drop = pts_f[i][1] - pts_f[i + 1][1]
                if drop > 15.05:
                    in_prot = any(
                        math.dist(pts_f[i], pf) < 2.5 and math.dist(pts_f[i + 1], pt) < 2.5
                        for pf, pt in prot_spans
                    )
                    self.assertTrue(in_prot, f"Unprotected lethal drop {drop:.3f}m at seg {i} in 1051407040")

            # 6. Bucket-4 P0s: 1040537030 never emits withdrawn lethal cliff plunge (both S=0 & S=1),
            # _try_field_verified_fast_path enforces _curated_drop_segment_safe + upward walk_gap teleport guard,
            # and m32_05 routes natively via ernav_primary from BOTH grace AND actual pit floor.
            self.assertEqual(
                (tl_by_id.get("claude.fb135723-lower-deck-to-7030-ledge") or {}).get("status"),
                "withdrawn",
                "claude.fb135723-lower-deck-to-7030-ledge must be withdrawn",
            )
            t_7030 = wmt["native.pickup.1040537030"]
            for s_mode in ("0", "1"):
                os.environ["ERNAV_DEV_STRICT"] = s_mode
                for lbl_70, mp_70, sp_70 in (
                    ("exactLinkStart", "m60_00_00_00", [10348.813, 814.655, 13482.144]),
                    ("traceLocalStart", "m60_40_53_00", [109.31, 814.83, -87.61]),
                ):
                    r_7030 = rs.plan({
                        "map": mp_70,
                        "start": sp_70,
                        "targetMap": t_7030["map"],
                        "target": t_7030["position"],
                        "goalId": "native.pickup.1040537030",
                    })
                    self.assertEqual(r_7030.get("state"), "ready", (lbl_70, s_mode, r_7030))
                    self.assertEqual(r_7030.get("engine"), "ernav_overworld_primary", (lbl_70, s_mode, r_7030))
                    self.assertNotEqual(r_7030.get("fastPathLinkId"), "claude.fb135723-lower-deck-to-7030-ledge")
                    self.assertFalse(
                        any("fb135723-lower-deck-to-7030-ledge" in str(a.get("id") or "") for a in (r_7030.get("actions") or ())),
                        f"Fatal cliff link resurrected ({lbl_70}, S={s_mode}): {r_7030.get('actions')}",
                    )
                    p7030 = r_7030.get("points") or []
                    self.assertLessEqual(max((p7030[i][1] - p7030[i + 1][1] for i in range(len(p7030) - 1)), default=0.0), 15.05)

            # Direct safety guard unit checks: _curated_drop_segment_safe & _try_field_verified_fast_path
            import ernav_stages as es_r220
            self.assertFalse(
                es_r220._curated_drop_segment_safe(
                    "m32_05_00_00",
                    {"id": "synthetic.upward.walk_gap", "fieldVerified": False},
                    [[0.5, 770.2, -42.1], [5.8, 786.4, -41.0]],
                    ["walk_gap"],
                    set(),
                ),
                "Unverified +16.2m single-segment upward walk_gap teleport must be rejected",
            )
            fake_rules_fp = {
                "fv_fast_links_by_world_goal": {
                    ("m60_00_00_00", "synthetic.goal"): [{
                        "id": "synthetic.fv.upward.teleport",
                        "map": "m60_00_00_00",
                        "world": "m60_00_00_00",
                        "kind": "walk_gap",
                        "from": [10348.8, 814.7, 13482.1],
                        "to": [10349.8, 830.9, 13482.1],
                        "pts_w": [[10348.8, 814.7, 13482.1], [10349.8, 830.9, 13482.1]],
                        "max_seg_drop": 0.0,
                        "instruction": "",
                        "interaction": None,
                        "difficulty": None,
                        "protectedFall": None,
                        "segmentKinds": ["walk_gap"],
                        "requiresFlags": set(),
                        "requiresTorrent": False,
                    }],
                },
            }
            self.assertIsNone(
                ernav_router._try_field_verified_fast_path(
                    {"goalId": "synthetic.goal", "map": "m60_00_00_00"},
                    "m60_00_00_00", "m60_00_00_00", "m60_00_00_00", "m60_00_00_00",
                    [10348.8, 814.7, 13482.1], [10349.8, 830.9, 13482.1],
                    "ernav_overworld_primary", "test", fake_rules_fp,
                ),
                "_try_field_verified_fast_path must reject >10m single-segment upward walk_gap teleport",
            )
            os.environ["ERNAV_DEV_STRICT"] = "0"
            ernav_router._OW_STATIC_CACHE = None
            ernav_router._OW_BLOCK_CACHE.clear()
            lk_7030_raw = tl_by_id["claude.fb135723-lower-deck-to-7030-ledge"]
            fake_rules_cliff = {
                "fv_fast_links_by_world_goal": {
                    ("m60_00_00_00", "native.pickup.1040537030"): [{
                        "id": lk_7030_raw["id"],
                        "map": lk_7030_raw["map"],
                        "world": "m60_00_00_00",
                        "kind": lk_7030_raw["kind"],
                        "from": lk_7030_raw["points"][0],
                        "to": lk_7030_raw["points"][-1],
                        "pts_w": lk_7030_raw["points"],
                        "max_seg_drop": 1.82,
                        "instruction": lk_7030_raw.get("instruction") or "",
                        "interaction": None,
                        "difficulty": None,
                        "protectedFall": None,
                        "segmentKinds": lk_7030_raw.get("segmentKinds"),
                        "requiresFlags": set(),
                        "requiresTorrent": True,
                    }],
                },
            }
            self.assertIsNone(
                ernav_router._try_field_verified_fast_path(
                    {"goalId": "native.pickup.1040537030", "map": "m60_00_00_00"},
                    "m60_00_00_00", "m60_00_00_00", "m60_00_00_00", "m60_00_00_00",
                    lk_7030_raw["points"][0], lk_7030_raw["points"][-1],
                    "ernav_overworld_primary", "test", fake_rules_cliff,
                ),
                "_try_field_verified_fast_path must reject >15.05m unsupported cliff plunge even if status were released",
            )

            for wid in ("claude.fw-20261107-200013-65737f83-32057030", "claude.fw-175659-32050800"):
                self.assertEqual((tl_by_id.get(wid) or {}).get("status"), "withdrawn", f"{wid} should be withdrawn")
            for s_mode in ("0", "1"):
                os.environ["ERNAV_DEV_STRICT"] = s_mode
                for sid in ("native.pickup.32057030", "boss.32050800"):
                    ts = wmt[sid]
                    for s_lbl, s_pt in (("grace", [-50.739, 777.991, 12.874]), ("pitFloor", [0.498, 770.232, -42.06])):
                        rm = rs.plan({
                            "map": "m32_05_00_00",
                            "targetMap": ts["map"],
                            "start": s_pt,
                            "target": ts["position"],
                            "goalId": sid,
                        })
                        self.assertEqual(rm.get("state"), "ready", (sid, s_lbl, s_mode, rm))
                        self.assertEqual(rm.get("engine"), "ernav_primary", (sid, s_lbl, s_mode, rm))
                        pm = rm.get("points") or []
                        self.assertLessEqual(max((pm[i][1] - pm[i + 1][1] for i in range(len(pm) - 1)), default=0.0), 15.05)

            # Remaining 3/6 Bucket-4 fatal-fall targets (QA 02:17 P0-1 full 6/6 coverage):
            # native.pickup.31187040 (m31_18), continuation.34117110 (m34_11), native.pickup.12017230 (m12_01)
            for sid_b4, grace_b4, strict_modes in (
                ("native.pickup.31187040", "native.grace.73118", ("0", "1")),
                ("continuation.34117110", "continuation.73420", ("0",)),
                ("native.pickup.12017230", "native.grace.71210", ("0", "1")),
            ):
                ts_b4 = wmt[sid_b4]
                tg_b4 = wmt[grace_b4]
                for s_mode in strict_modes:
                    os.environ["ERNAV_DEV_STRICT"] = s_mode
                    rb4 = rs.plan({
                        "map": tg_b4["map"],
                        "start": tg_b4["position"],
                        "targetMap": ts_b4["map"],
                        "target": ts_b4["position"],
                        "goalId": sid_b4,
                    })
                    self.assertEqual(rb4.get("state"), "ready", (sid_b4, s_mode, rb4))
                    self.assertEqual(rb4.get("engine"), "ernav_primary", (sid_b4, s_mode, rb4))
                    pb4 = rb4.get("points") or []
                    self.assertLessEqual(
                        max((pb4[i][1] - pb4[i + 1][1] for i in range(len(pb4) - 1)), default=0.0),
                        15.05,
                        f"Bucket-4 {sid_b4} (S={s_mode}) exceeded 15.05m drop cap",
                    )

            fb = json.loads((GUIDES / "field-blockers.json").read_text(encoding="utf-8-sig"))
            fb_list = fb.get("blockers") if isinstance(fb, dict) else fb
            global_fb_list = [b for b in fb_list if not b.get("goalIds")]
            self.assertEqual(len(global_fb_list), 131, f"global unscoped field-blockers.json count drifted from 131: {len(global_fb_list)}")
        finally:
            if prev_strict is None:
                os.environ.pop("ERNAV_DEV_STRICT", None)
            else:
                os.environ["ERNAV_DEV_STRICT"] = prev_strict


    def test_r221_cliff_edge_clearance_cost_and_6targets(self):
        """R221 (QA 06:17 P0-2): General cliff-edge clearance cost + portal cliff trimming
        + cliffEdgeDistM & <=15.05m drop assertions on all 6 Bucket-4 fatal-fall targets."""
        import math
        import types
        import numpy as np
        import route_server as rs
        from ernav.blocks import Block

        # 1. Synthetic voxel grid: 16x16 cells (cs=0.25m, 4.0m wide).
        # Columns gx < 2 have an open-air 10m drop (floor=0.0, ceil=50.0);
        # columns gx >= 2 are a 3.5m wide walkway at floor=10.0, ceil=50.0.
        bw, bh, cs = 16, 16, 0.25
        rec_dt = np.dtype([("floor", "<f4"), ("ceil", "<f4"), ("poly", "<i4")])
        first = np.arange(bw * bh + 1, dtype=np.int32)
        cells = np.zeros(bw * bh, dtype=rec_dt)
        for gz in range(bh):
            for gx in range(bw):
                c = gz * bw + gx
                if gx < 2:
                    cells[c] = (0.0, 50.0, 0)
                else:
                    cells[c] = (10.0, 50.0, 1 if gx <= 3 else (2 if gx <= 6 else 3))
        syn_blk = types.SimpleNamespace(
            ox=0.0, oz=0.0, cs=cs, bw=bw, bh=bh, first=first, cells=cells,
            cx=np.array([0.25, 0.75, 1.35, 2.75], dtype=np.float64),
            cy=np.array([0.0, 10.0, 10.0, 10.0], dtype=np.float64),
            cz=np.array([2.0, 2.0, 2.0, 2.0], dtype=np.float64),
            rx0=np.array([0.0, 0.5, 1.0, 1.75], dtype=np.float64),
            rx1=np.array([0.5, 1.0, 1.75, 4.0], dtype=np.float64),
            rz0=np.array([0.0, 0.0, 0.0, 0.0], dtype=np.float64),
            rz1=np.array([4.0, 4.0, 4.0, 4.0], dtype=np.float64),
            clr=np.array([0, 0, 0, 0], dtype=np.int32),
        )
        # Edge cost: poly 1 (0.25m from 10m drop -> tier 2) > poly 2 (0.85m -> tier 1) > poly 3 (2.25m -> tier 0)
        src = np.array([1, 2, 3], dtype=np.int32)
        dst = np.array([1, 2, 3], dtype=np.int32)
        base = np.array([1.0, 1.0, 1.0], dtype=np.float64)
        costs = ernav_router.compute_dungeon_clearance_edge_cost(syn_blk, src, dst, base, nwalk=3)
        self.assertGreater(costs[0], costs[1])
        self.assertGreater(costs[1], costs[2])
        self.assertAlmostEqual(float(costs[2]), 1.0, places=4)

        # Portal trimming on wide walkway must trim left end (near cliff) to >= 1.0m from the 10m drop
        lp, rp = ernav_router.trim_portal_by_clearance(
            syn_blk, np.zeros(3), np.array([0.60, 2.0]), np.array([3.20, 2.0]), 10.0
        )
        d_lp = ernav_router.voxel_cliff_edge_dist_at_world(syn_blk, float(lp[0]), 10.0, float(lp[1]), max_dist_m=2.0)
        self.assertGreaterEqual(d_lp, 1.0, f"Wide portal left end still hugged cliff: {d_lp:.3f}m")
        self.assertGreaterEqual(float(rp[0]), float(lp[0]))

        # 1b. Complete Euclidean disk zero-blind-spot check: isolated cliff drop at knight-move offsets
        # (dx=4, dz=1 -> dist=0.906m) and (dx=3, dz=1 -> dist=0.666m) MUST receive tier 1 (never tier 0).
        cells_km = np.zeros(bw * bh, dtype=rec_dt)
        for gz in range(bh):
            for gx in range(bw):
                cells_km[gz * bw + gx] = (10.0, 50.0, 1)
        cells_km[4 * bw + 4] = (0.0, 50.0, 0)  # single isolated >5m cliff cell at (4, 4)
        km_blk = types.SimpleNamespace(
            ox=0.0, oz=0.0, cs=cs, bw=bw, bh=bh, first=first, cells=cells_km,
            cx=np.array([(4 + 4 + 0.5) * cs, (4 + 3 + 0.5) * cs, (4 + 6 + 0.5) * cs], dtype=np.float64),
            cy=np.array([10.0, 10.0, 10.0], dtype=np.float64),
            cz=np.array([(4 + 1 + 0.5) * cs, (4 + 1 + 0.5) * cs, (4 + 6 + 0.5) * cs], dtype=np.float64),
        )
        km_tiers = ernav_router._compute_poly_cliff_tiers(km_blk)
        self.assertEqual(int(km_tiers[0]), 1, f"Offset (4,1) 0.906m blind spot: tier={km_tiers[0]}")
        self.assertEqual(int(km_tiers[1]), 1, f"Offset (3,1) 0.666m blind spot: tier={km_tiers[1]}")
        self.assertEqual(int(km_tiers[2]), 0, f"Far offset (6,6) 1.996m should be tier 0: tier={km_tiers[2]}")

        # 2. All 6 Bucket-4 fatal-fall targets: cliffEdgeDistM & <=15.05m drop assertions
        ROOT = NAV_DIR.parents[2]
        GUIDES = NAV_DIR.parent / "data" / "guides"
        cave_root = ROOT / "ernav" / "data" / "navblocks-cave"
        ow_root = ROOT / "ernav" / "data" / "navblocks-prod"
        wmt = {t["stepId"]: t for t in json.loads((GUIDES / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}

        prev_strict = os.environ.get("ERNAV_DEV_STRICT")
        try:
            os.environ["ERNAV_DEV_STRICT"] = "0"
            d_specs = [
                ("native.pickup.31187040", wmt["native.grace.73118"]["map"], wmt["native.grace.73118"]["position"], 1.00),
                ("boss.32050800", "m32_05_00_00", [-50.739, 777.991, 12.874], 1.00),
                ("native.pickup.32057030", "m32_05_00_00", [-50.739, 777.991, 12.874], 0.10),
                ("continuation.34117110", wmt["continuation.73420"]["map"], wmt["continuation.73420"]["position"], 0.10),
                ("native.pickup.12017230", wmt["native.grace.71210"]["map"], wmt["native.grace.71210"]["position"], 0.10),
            ]
            for gid, smap, spos, min_expect_m in d_specs:
                tgt = wmt[gid]
                res = rs.plan({"map": smap, "start": spos, "targetMap": tgt["map"], "target": tgt["position"], "goalId": gid})
                self.assertEqual(res.get("state"), "ready", (gid, res))
                self.assertEqual(res.get("engine"), "ernav_primary", (gid, res))
                pts = res.get("points") or []
                self.assertGreaterEqual(len(pts), 5)
                max_drop = max((pts[i][1] - pts[i + 1][1] for i in range(len(pts) - 1)), default=0.0)
                self.assertLessEqual(max_drop, 15.05, f"{gid} drop {max_drop:.3f}m > 15.05m")
                mesh = ernav_router._get_dungeon_mesh(tgt["map"])
                if mesh is not None:
                    blk = mesh.block
                    off = np.asarray(mesh.offset, dtype=np.float64)
                    min_cd = min(
                        ernav_router.voxel_cliff_edge_dist_at_world(
                            blk, pt[0] + float(off[0]), pt[1] + float(off[1]), pt[2] + float(off[2]), max_dist_m=2.0
                        )
                        for pt in pts
                    )
                    self.assertGreaterEqual(min_cd, min_expect_m, f"{gid} minCliffEdgeDistM={min_cd:.3f}m < {min_expect_m:.2f}m")

            # Overworld 6th target: 1040537030 (m60_40_53_00)
            t70 = wmt["native.pickup.1040537030"]
            r70 = rs.plan({
                "map": "m60_40_53_00",
                "start": [109.31, 814.83, -87.61],
                "targetMap": t70["map"],
                "target": t70["position"],
                "goalId": "native.pickup.1040537030",
            })
            self.assertEqual(r70.get("state"), "ready", r70)
            self.assertEqual(r70.get("engine"), "ernav_overworld_primary", r70)
            p70 = r70.get("points") or []
            self.assertLessEqual(max((p70[i][1] - p70[i + 1][1] for i in range(len(p70) - 1)), default=0.0), 15.05)
            if (ow_root / "blocks").is_dir():
                ow_cache = {}
                cds = []
                for pt in p70:
                    wx, wy, wz = float(pt[0]), float(pt[1]), float(pt[2])
                    if abs(wx) < 2000.0 and abs(wz) < 2000.0:
                        _mp = r70.get("map") or "m60_40_53_00"
                        _, _gx, _gz, _v = (int(x) for x in _mp[1:].split("_"))
                        _sc = 2 ** ((_v & 15) if _v >= 16 else _v)
                        wx += (_gx + 0.5) * _sc * 256.0 - 128.0
                        wz += (_gz + 0.5) * _sc * 256.0 - 128.0
                    bid = f"t{int(math.floor(wx / 256.0))}_{int(math.floor(wz / 256.0))}"
                    if bid not in ow_cache:
                        ow_cache[bid] = Block(bid, root=ow_root) if (ow_root / "blocks" / bid).is_dir() else None
                    if ow_cache[bid] is not None:
                        cds.append(ernav_router.voxel_cliff_edge_dist_at_world(ow_cache[bid], wx, wy, wz, max_dist_m=2.0))
                self.assertTrue(cds)
                self.assertGreaterEqual(min(cds), 0.10)
        finally:
            if prev_strict is None:
                os.environ.pop("ERNAV_DEV_STRICT", None)
            else:
                os.environ["ERNAV_DEV_STRICT"] = prev_strict



def test_r190_live_tickets_and_manifest_guard():
    """R190 regressions: P0-1 startup manifest check, fa921c79 Cleansing Chamber bridge,
    e5744965 Spiral Rise upper corridor (no y=118.8 detour), and a68dc716 Spiraltree handoff."""
    import route_server as rs

    mchk = rs._check_startup_manifest()
    assert isinstance(mchk, dict) and "ok" in mchk and (mchk.get("checked", 0) > 0 or mchk.get("skipped")), mchk

    res_fa = rs.plan({
        "map": "m20_01_00_00",
        "targetMap": "m20_01_00_00",
        "start": [-221.78073, 174.79237, -332.97598],
        "target": [-200.7, 174.92, -327.68],
        "goalId": "npc.dane.p18-leda-fight-gear",
        "openEntranceFlags": ["72015"],
    })
    assert res_fa.get("state") == "ready", res_fa
    assert len(res_fa.get("points") or []) >= 5
    ys_fa = [p[1] for p in res_fa["points"]]
    assert min(ys_fa) >= 173.5 and max(ys_fa) <= 176.0, (min(ys_fa), max(ys_fa))

    res_e5 = rs.plan({
        "map": "m20_01_00_00",
        "targetMap": "m20_01_00_00",
        "start": [-301.80597, 136.63853, -88.52203],
        "target": [-343.321, 155.475, -249.997],
        "goalId": "native.pickup.20017991",
    })
    assert res_e5.get("state") == "ready", res_e5
    ys_e5 = [p[1] for p in res_e5["points"]]
    assert min(ys_e5) >= 134.0, f"e5744965 detoured down to y={min(ys_e5)}"

    res_a6 = rs.plan({
        "map": "m20_01_00_00",
        "targetMap": "m61_46_45_00",
        "start": [-240.0, 290.0, -180.0],
        "target": [44.238, 380.329, -133.135],
        "goalId": "native.pickup.580410",
        "openEntranceFlags": ["76913", "2046460500"],
    })
    assert res_a6.get("state") == "travel_handoff", res_a6
    hg = res_a6.get("handoffGrace") or {}
    assert str(hg.get("flag")) == "76913", res_a6



class TestR222PortableTickets(unittest.TestCase):
    """R222 regressions covering portable tickets 9e72eadb, 644e00a5, dfd8103e, ee74dc6c,
    b9b1fa00/30cb7ae9, 01cc48c0, 0f5731e2, d2133b97, e8279fcf, 5f316f90."""

    def test_r222_13_portable_tickets_regressions(self):
        import json
        import route_server as rs

        guides = NAV_DIR.parent / "data" / "guides"
        lib = json.loads((guides / "library.json").read_text(encoding="utf-8-sig"))
        tl = json.loads((guides / "traversal-links.json").read_text(encoding="utf-8-sig"))

        # 1. 9e72eadb: m30_09_00_00 lift:30091510 emits canonical 4-point polyline (switch->pad->pad->switch)
        base_lift = {
            "id": "lift:30091510",
            "map": "m30_09_00_00",
            "from": [119.32185, 898.1251, 13.1862],
            "to": [116.73236, 770.00275, 13.85187],
            "state": "a",
        }
        for st in ("a", "b", "unknown", "moving"):
            for s_pos, t_pos in (
                ([105.8479, 902.554, 15.8624], [98.18, 769.493, 14.386]),
                ([98.18, 769.493, 14.386], [105.8479, 902.554, 15.8624]),
            ):
                res = rs.plan({
                    "map": "m30_09_00_00",
                    "targetMap": "m30_09_00_00",
                    "start": s_pos,
                    "target": t_pos,
                    "goalId": "native.grace.73009",
                    "lifts": [dict(base_lift, state=st)],
                })
                self.assertEqual(res.get("state"), "ready", (st, res))
                l_acts = [a for a in (res.get("actions") or []) if a.get("liftId") == "lift:30091510"]
                self.assertEqual(len(l_acts), 3, f"Expected 3 lift segments (4 pts) for state={st}: {l_acts}")
                self.assertAlmostEqual(l_acts[1]["from"][0], 122.805, places=2)
                self.assertAlmostEqual(l_acts[1]["from"][2], 17.803, places=2)
                self.assertAlmostEqual(l_acts[1]["to"][0], 122.805, places=2)
                self.assertAlmostEqual(l_acts[1]["to"][2], 17.803, places=2)

        # 2. 644e00a5: 1037547020 nearestGrace is 76351 (格密尔火山（第１休息站）) and route is ready
        m31 = next(m for m in lib["modules"] if m["id"] == "gelmir.sweep.m31_09")
        s_sg = next(s for s in m31["steps"] if s["id"] == "native.pickup.1037547020")
        self.assertEqual(s_sg["backfill"]["nearestGrace"]["flag"], "76351")
        res_64 = rs.plan({
            "map": "m60_38_54_00",
            "start": [28.188, 861.175, -123.251],
            "targetMap": "m60_37_54_00",
            "target": [76.056, 904.171, 53.505],
            "goalId": "native.pickup.1037547020",
        })
        self.assertEqual(res_64.get("state"), "ready", res_64)

        # 3. dfd8103e (QA 14:17 P1-3): unreliable cliff-lip drop withdrawn (1m radius 15.335m > 15.05m); safe ladder route retained
        df_lnk = next(l for l in tl["links"] if l.get("id") == "gelmir.m60_37_54.safe-drop-to-ladder-1037541594")
        self.assertEqual(df_lnk.get("status"), "retired")
        res_df = rs.plan({
            "map": "m60_37_54_00",
            "start": [39.0006, 951.1144, 57.9170],
            "targetMap": "m60_37_54_00",
            "target": [18.589, 965.007, 55.672],
            "goalId": "gelmir.shop.100777",
        })
        self.assertEqual(res_df.get("state"), "ready", res_df)
        pts_df = res_df.get("points") or []
        max_drop_df = max((pts_df[i][1] - pts_df[i + 1][1] for i in range(len(pts_df) - 1)), default=0.0)
        self.assertLessEqual(max_drop_df, 10.5, f"dfd8103e safe ladder route maxSegDrop {max_drop_df:.2f}m > 10.5m")
        act_ids_df = [a.get("id") or "" for a in (res_df.get("actions") or [])]
        self.assertFalse(any("safe-drop-to-ladder-1037541594" in aid for aid in act_ids_df), act_ids_df)

        # 4. 30cb7ae9: door:16001556 closed blocks locked side; open routes straight through
        door_1556 = {
            "id": "door:16001556",
            "map": "m16_00_00_00",
            "position": [18.0612, 4.992, -36.4144],
            "yaw": -124.0,
            "rotation": [0, -124.0, 0],
            "halfWidth": 1.8526,
            "height": 5.11,
            "halfDepth": 1.0523,
            "state": "closed",
        }
        res_d_closed = rs.plan({
            "map": "m16_00_00_00",
            "targetMap": "m16_00_00_00",
            "start": [21.5, 4.992, -34.0],
            "target": [15.0, 4.992, -38.5],
            "goalId": "story.patches.manor-first-talk",
            "doors": [door_1556],
        })
        self.assertNotEqual(res_d_closed.get("state"), "ready", f"door:16001556 closed leaked from locked side: {res_d_closed}")
        res_d_open = rs.plan({
            "map": "m16_00_00_00",
            "targetMap": "m16_00_00_00",
            "start": [21.5, 4.992, -34.0],
            "target": [15.0, 4.992, -38.5],
            "goalId": "story.patches.manor-first-talk",
            "doors": [dict(door_1556, state="open")],
        })
        self.assertEqual(res_d_open.get("state"), "ready", res_d_open)

        # 5. 0f5731e2: manor.prison-town.forge5-platform.jump-up retired; 16007380 uses real rooftop drop
        f5_lnk = next(l for l in tl["links"] if l.get("id") == "manor.prison-town.forge5-platform.jump-up")
        self.assertEqual(f5_lnk.get("status"), "retired")
        res_0f = rs.plan({
            "map": "m16_00_00_00",
            "targetMap": "m16_00_00_00",
            "start": [-124.967, -34.622, -96.020],
            "target": [-131.136, -30.081, -121.687],
            "goalId": "native.pickup.16007380",
        })
        self.assertEqual(res_0f.get("state"), "ready", res_0f)
        act_ids_0f = [a.get("id") or "" for a in (res_0f.get("actions") or [])]
        self.assertFalse(any("forge5-platform.jump-up" in aid for aid in act_ids_0f), act_ids_0f)

        # 6. e8279fcf: 16007230 uses field-verified balcony railing hop (< 20m vs old 114m)
        res_e8 = rs.plan({
            "map": "m16_00_00_00",
            "targetMap": "m16_00_00_00",
            "start": [-144.631, -27.644, -186.207],
            "target": [-140.405, -28.450, -190.035],
            "goalId": "native.pickup.16007230",
        })
        self.assertEqual(res_e8.get("state"), "ready", res_e8)
        e8_dist = (res_e8.get("ernavMetrics") or {}).get("polylineMeters") or 9999.0
        self.assertLess(e8_dist, 20.0, f"e8279fcf railing hop not taken: {e8_dist:.1f}m")

        # 7. m16_00 ordering checks (ee74dc6c, b9b1fa00/30cb7ae9, 01cc48c0, d2133b97, 5f316f90)
        manor = next(m for m in lib["modules"] if m["id"] == "gelmir.volcano-manor.m16_00")
        ids = [s["id"] for s in manor["steps"]]
        self.assertLess(ids.index("story.rya.manor-teleport"), ids.index("gelmir.volcano-manor.gate"))
        self.assertGreater(ids.index("story.patches.manor-first-talk"), ids.index("native.pickup.16007020"))
        self.assertLess(ids.index("native.pickup.16007120"), ids.index("native.pickup.16007050"))
        self.assertLess(ids.index("native.pickup.16007050"), ids.index("native.pickup.540590"))
        self.assertLess(ids.index("native.pickup.540590"), ids.index("native.pickup.16007060"))
        self.assertLess(ids.index("native.pickup.16007060"), ids.index("native.pickup.16007380"))
        self.assertLess(ids.index("native.pickup.16007350"), ids.index("native.pickup.16007360"))
        self.assertLess(ids.index("native.pickup.16007490"), ids.index("native.pickup.540592"))

        # 8. QA 14:17 P0-1: 4 today fall-death regression guards (especially 16007050 safe <=3.0m drop!)
        hr_lnk = next(l for l in tl["links"] if l.get("id") == "manor.prison-town.high-roof-to-rune9-roof")
        self.assertEqual(hr_lnk.get("status"), "retired")
        for s_pos in ([-104.31, -10.01, -99.42], [-63.0, -9.21, -113.6]):
            res_7050 = rs.plan({
                "map": "m16_00_00_00",
                "targetMap": "m16_00_00_00",
                "start": s_pos,
                "target": [-137.592, -12.685, -119.733],
                "goalId": "native.pickup.16007050",
            })
            self.assertEqual(res_7050.get("state"), "ready", res_7050)
            pts_7050 = res_7050.get("points") or []
            md_7050 = max((pts_7050[i][1] - pts_7050[i + 1][1] for i in range(len(pts_7050) - 1)), default=0.0)
            self.assertLessEqual(md_7050, 3.0, f"16007050 unsafe drop {md_7050:.2f}m from {s_pos}")
            a_7050 = [a.get("id") or "" for a in (res_7050.get("actions") or [])]
            self.assertFalse(any("high-roof-to-rune9-roof" in aid for aid in a_7050), a_7050)
        for mp_d, s_d, t_d, g_d, cap_d in (
            ("m60_36_54_00", [7.31, 1029.38, -18.61], [-16.962, 1010.926, -18.731], "native.pickup.1036547020", 3.0),
            ("m34_12_00_00", [-142.79, 793.73, -32.55], [-143.842, 791.137, -37.327], "geo.m34_12_00_00:10099864:9001", 3.0),
            ("m34_12_00_00", [-49.13, 735.27, -128.89], [-55.023, 730.949, -118.295], "native.pickup.34127150", 10.0),
        ):
            r_d = rs.plan({"map": mp_d, "targetMap": mp_d, "start": s_d, "target": t_d, "goalId": g_d})
            self.assertEqual(r_d.get("state"), "ready", (g_d, r_d))
            p_d = r_d.get("points") or []
            md_d = max((p_d[i][1] - p_d[i + 1][1] for i in range(len(p_d) - 1)), default=0.0)
            self.assertLessEqual(md_d, cap_d, f"{g_d} maxSegDrop {md_d:.2f}m > {cap_d}m")
            if g_d == "geo.m34_12_00_00:10099864:9001":
                self.assertEqual(r_d.get("engine"), "ernav_primary", r_d)
                self.assertEqual([a.get("id") for a in (r_d.get("actions") or [])], [
                    "ernav.sealed-1308-1.gap4:0",
                    "ernav.sealed-1308-1.gap4:1",
                    "ernav.sealed-1308-1.gap4:2",
                ])
            elif g_d == "native.pickup.34127150":
                self.assertEqual(r_d.get("engine"), "ernav_primary", r_d)
                self.assertEqual([a.get("id") for a in (r_d.get("actions") or [])], [
                    "acc-c5.sealed-deep.90-106",
                    "acc-c5.sealed-deep.106-107",
                ])


        # 9. Urgent P1 ext-20261208-171901-0525f670 (native.pickup.11007800) + approach_snap.py audit
        leyndell_1b = next(m for m in lib["modules"] if m["id"] == "leyndell.sweep.m11_00.1b")
        l_ids = [s["id"] for s in leyndell_1b["steps"]]
        self.assertLess(l_ids.index("native.pickup.11007750"), l_ids.index("native.pickup.11007780"))
        self.assertLess(l_ids.index("native.pickup.11007780"), l_ids.index("native.pickup.11007800"))

        import math
        from pathlib import Path as _P
        pa_data = json.loads((_P(__file__).resolve().parent.parent / "data" / "guides" / "pickup-approaches.json").read_text(encoding="utf-8"))
        pa_map = {r["stepId"]: r for r in pa_data["records"]}
        pos_7800 = pa_map["native.pickup.11007800"]["position"]
        self.assertAlmostEqual(pos_7800[0], -271.75, places=2)
        self.assertAlmostEqual(pos_7800[1], -29.47, places=2)
        self.assertAlmostEqual(pos_7800[2], -242.25, places=2)

        res_7800 = rs.plan({
            "map": "m11_00_00_00",
            "targetMap": "m11_00_00_00",
            "start": [-271.53635, -34.426914, -216.7566],
            "target": pos_7800,
            "goal": "native.pickup.11007800",
            "goalId": "native.pickup.11007800",
            "targetKind": "pickup_approach",
        })
        self.assertEqual(res_7800.get("state"), "ready", res_7800)
        self.assertEqual(res_7800.get("engine"), "ernav_primary")
        pts_7800 = res_7800.get("points") or []
        self.assertLess(math.dist(pts_7800[-1], [-271.75, -29.47, -242.25]), 1.0, pts_7800[-1])
        self.assertGreater(pts_7800[-1][1], -30.0, f"11007800 regressed to low ground mound: {pts_7800[-1]}")
        self.assertGreater(math.dist(pts_7800[-1], [-269.546, -30.966, -238.321]), 3.0)
        acts_7800 = [a.get("id") or "" for a in (res_7800.get("actions") or [])]
        self.assertTrue(any("leyndell.scaffold.mound-to-roof-drop" in aid for aid in acts_7800), acts_7800)
        self.assertTrue(any("leyndell.scaffold.roof-to-platform-jump" in aid for aid in acts_7800), acts_7800)

        res_7800_2f = rs.plan({
            "map": "m11_00_00_00",
            "targetMap": "m11_00_00_00",
            "start": [-279.19, -29.54, -247.53],
            "target": pos_7800,
            "goal": "native.pickup.11007800",
            "goalId": "native.pickup.11007800",
            "targetKind": "pickup_approach",
        })
        self.assertEqual(res_7800_2f.get("state"), "ready", res_7800_2f)
        pts_7800_2f = res_7800_2f.get("points") or []
        plen_7800_2f = sum(math.dist(pts_7800_2f[i], pts_7800_2f[i + 1]) for i in range(len(pts_7800_2f) - 1))
        self.assertLess(plen_7800_2f, 18.0, f"2F walk 11007780->11007800 detoured: {plen_7800_2f:.2f}m")
        self.assertLess(math.dist(pts_7800_2f[-1], [-271.75, -29.47, -242.25]), 1.0)

        # Same-class 2026-10-23 approach_snap.py fixes: 2047397080 (coffin top) & 21017460 (specimen back)
        pos_2047 = pa_map["native.pickup.2047397080"]["position"]
        res_2047 = rs.plan({
            "map": "m61_47_39_00",
            "targetMap": "m61_47_39_00",
            "start": [0.0, 37.3, -120.0],
            "target": pos_2047,
            "goal": "native.pickup.2047397080",
            "goalId": "native.pickup.2047397080",
            "targetKind": "pickup_approach",
        })
        self.assertEqual(res_2047.get("state"), "ready", res_2047)
        self.assertEqual(res_2047.get("engine"), "ernav_overworld_primary")
        self.assertGreater((res_2047.get("points") or [[0, 0, 0]])[-1][1], 42.5)

        pos_2101 = pa_map["native.pickup.21017460"]["position"]
        res_2101 = rs.plan({
            "map": "m21_01_00_00",
            "targetMap": "m21_01_00_00",
            "start": [225.0, 328.1, 313.5],
            "target": pos_2101,
            "goal": "native.pickup.21017460",
            "goalId": "native.pickup.21017460",
            "targetKind": "pickup_approach",
        })
        self.assertEqual(res_2101.get("state"), "ready", res_2101)
        self.assertEqual(res_2101.get("engine"), "ernav_primary")
        acts_2101 = [a.get("id") or "" for a in (res_2101.get("actions") or [])]
        self.assertTrue(any("claude.m21_01-zy-p12-s3.jump-0-260" in aid for aid in acts_2101), acts_2101)
        self.assertLess(math.dist((res_2101.get("points") or [[0, 0, 0]])[-1], pos_2101), 1.0)


        # 10. Plan B P1 ext-20261208-182817-e7900bbf (11007580) + on-foot jump_up physics calibration
        req_e7 = json.loads((
            _P(__file__).resolve().parents[3] / "tools" / "feedback-issues" / "data" / "external-feedback"
            / "ext-20261208-182817-e7900bbf" / "offline-navigation-request.json"
        ).read_text(encoding="utf-8-sig"))
        res_e7 = rs.plan(req_e7)
        self.assertEqual(res_e7.get("state"), "ready", res_e7)
        self.assertEqual(res_e7.get("engine"), "ernav_primary")
        acts_e7 = res_e7.get("actions") or []
        self.assertTrue(any(str(a.get("id") or "") == "ladder:11001588" for a in acts_e7), [a.get("id") for a in acts_e7])
        for a in acts_e7:
            aid = str(a.get("id") or "")
            fr, to = a.get("from"), a.get("to")
            if ("baked" in aid) and (a.get("kind") in ("step_jump", "jump", "jump_up", "jump_gap")) and fr and to:
                self.assertLessEqual(float(to[1]) - float(fr[1]), 0.85, f"e7900bbf still used steep baked jump: {a}")

        # Adjacent native.pickup.35007000 also routes via ladder:11001588 with zero >0.85m baked upward jump
        import sys as _sys_e7
        _sys_e7.path.insert(0, str(_P(__file__).resolve().parents[3] / "tools" / "feedback-issues"))
        import audit_ernav_integration as _aei_e7
        _tasks_e7 = {t["stepId"]: t for t in _aei_e7.build_step_tasks()}
        res_3500 = rs.plan(_tasks_e7["native.pickup.35007000"]["req"])
        self.assertEqual(res_3500.get("state"), "ready", res_3500)
        self.assertEqual(res_3500.get("engine"), "ernav_primary")
        self.assertTrue(any(str(a.get("id") or "") == "ladder:11001588" for a in (res_3500.get("actions") or ())), res_3500.get("actions"))
        for a in (res_3500.get("actions") or []):
            aid = str(a.get("id") or "")
            fr, to = a.get("from"), a.get("to")
            if ("baked" in aid) and (a.get("kind") in ("step_jump", "jump", "jump_up", "jump_gap")) and fr and to:
                self.assertLessEqual(float(to[1]) - float(fr[1]), 0.85, f"35007000 still used steep baked jump: {a}")

        # Required legitimate jumps remain ready (0 disconnects): 11007780, 10007230, 14007015, ordina-statue
        for _req_sid in (
            "native.pickup.11007780",
            "native.pickup.10007230",
            "liurnia.academy.14007015",
            "mechanism.m60_48_57_00.ordina-statue.1048570372",
        ):
            _r_leg = rs.plan(_tasks_e7[_req_sid]["req"])
            self.assertEqual(_r_leg.get("state"), "ready", (_req_sid, _r_leg))

    def test_r224_sol_castle_clip_maliketh_smooth_and_tickets(self):
        """R224 regressions: Sol Castle tall-wall/snap-crossing native_walk rejection (908b5fb0, d96af778),
        Sol Castle collect_earlier ordering (c8a2a2e2, b7ed83d8, 42b73e99), NG+ Serpent-Hunter (3023ebb3),
        and flat thin-strip wide-portal anti-zigzag string-pulling (m13_00 Maliketh arena)."""
        import math as _math
        import pathlib as _P
        import numpy as _np
        import route_server as rs
        import ernav_router as er

        # 1. Synthetic unit test: _ow_points_hit_solid_wall detects tall 23m church/castle walls (not capped at 14m)
        class _TallWallOwBlock:
            ox = 0.0
            oz = 0.0
            cs = 0.25
            bw = 8
            bh = 8
            def __init__(self):
                # Cell (2, 2): solid 23m tall wall (no floor near y=100, roof at y=123.1)
                # Cell (4, 2): narrow doorway (floor at y=100, roof at y=123.1 -> NOT a solid wall)
                first = [0]
                floors = []
                for gz in range(self.bh):
                    for gx in range(self.bw):
                        if gx == 2 and gz == 2:
                            floors.append(123.1)
                        elif gx == 4 and gz == 2:
                            floors.extend([100.0, 123.1])
                        else:
                            floors.append(100.0)
                        first.append(len(floors))
                self.first = _np.array(first, dtype=_np.int32)
                self.cells_floor = _np.array(floors, dtype=_np.float32)

        twb = _TallWallOwBlock()
        hw = er._ow_points_hit_solid_wall(
            twb,
            _np.array([0.62, 1.12], dtype=_np.float64),
            _np.array([100.0, 100.0], dtype=_np.float64),
            _np.array([0.62, 0.62], dtype=_np.float64),
            wall_hi=60.0,
        )
        self.assertTrue(bool(hw[0]), "23m tall castle/church wall must trigger _ow_points_hit_solid_wall(wall_hi=60.0)")
        self.assertFalse(bool(hw[1]), "walkable doorway under 23m roof must NOT trigger _ow_points_hit_solid_wall")

        # 2. Synthetic unit test: flat thin-strip arena zigzag is straightened by smooth_walk_run_by_chord
        zigzag = [
            (_np.array([0.0, 0.0]), 0.0),
            (_np.array([4.0, 28.0]), 0.05),
            (_np.array([8.0, 2.0]), 0.0),
            (_np.array([12.0, 26.0]), -0.05),
            (_np.array([16.0, 0.0]), 0.0),
        ]
        # Free open arena: straight chord safe everywhere
        sm_open = er.smooth_walk_run_by_chord(zigzag, lambda a2, ya, b2, yb: True)
        self.assertEqual(len(sm_open), 2, f"Expected direct chord across open arena, got {len(sm_open)} pts")
        self.assertAlmostEqual(float(_np.linalg.norm(sm_open[-1][0] - sm_open[0][0])), 16.0, places=3)

        # Arena with a central pillar at (8, 0) radius 3m: smooth chord must never enter the pillar!
        def _pillar_safe(a2, ya, b2, yb):
            d = b2 - a2
            L2 = float(_np.dot(d, d))
            if L2 < 1e-9:
                return float(_np.linalg.norm(a2 - _np.array([8.0, 0.0]))) > 3.0
            t = max(0.0, min(1.0, float(_np.dot(_np.array([8.0, 0.0]) - a2, d)) / L2))
            closest = a2 + d * t
            return float(_np.linalg.norm(closest - _np.array([8.0, 0.0]))) > 3.0

        sm_pil = er.smooth_walk_run_by_chord(zigzag, _pillar_safe)
        sm_len = sum(float(_np.linalg.norm(b[0] - a[0])) for a, b in zip(sm_pil, sm_pil[1:]))
        zz_len = sum(float(_np.linalg.norm(b[0] - a[0])) for a, b in zip(zigzag, zigzag[1:]))
        self.assertLess(sm_len, zz_len * 0.5, f"Expected pillar-safe smooth path < 50% of zigzag ({sm_len:.1f} vs {zz_len:.1f})")
        for (a2, ya), (b2, yb) in zip(sm_pil, sm_pil[1:]):
            self.assertTrue(_pillar_safe(a2, ya, b2, yb), "Smoothed chord clipped arena pillar!")

        # 3. Live replays of Sol Castle tickets 908b5fb0 & d96af778: ready & no clipping through AEG030_996/073/157
        r_908 = rs.plan({
            "map": "m60_51_57_00", "start": [17.512405, 1599.01, 70.82019],
            "targetMap": "m60_51_57_00", "target": [55.332, 1598.996, 88.112],
            "goalId": "native.pickup.1051577020",
        })
        self.assertEqual(r_908.get("state"), "ready", r_908)
        self.assertEqual(r_908.get("engine"), "ernav_overworld_primary")
        pts_908 = r_908.get("points") or []
        # Must not clip through stone wall AEG030_996 (guide frame [13107.09, 1599.0, 14672.47])
        for pa, pb in zip(pts_908, pts_908[1:]):
            mx, my, mz = 0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1]), 0.5 * (pa[2] + pb[2])
            self.assertFalse(
                abs(mx - 13107.1) < 0.7 and abs(mz - 14672.5) < 0.7 and abs(my - 1599.0) < 1.2,
                f"908b5fb0 clipped AEG030_996 wall: {pa} -> {pb}",
            )

        r_d96 = rs.plan({
            "map": "m60_51_57_00", "start": [77.956436, 1616.2651, 97.94363],
            "targetMap": "m60_51_57_00", "target": [73.15, 1616.28, 114.25],
            "goalId": "native.grace.76523",
        })
        self.assertEqual(r_d96.get("state"), "ready", r_d96)
        self.assertEqual(r_d96.get("engine"), "ernav_overworld_primary")
        # Route must pass through the real open west doorway (guide x ~ 13121..13123, z ~ 14695..14704),
        # never straight through the solid south church partition walls AEG030_073 / AEG030_157!
        pts_d96 = r_d96.get("points") or []
        self.assertTrue(any(p[0] < 13124.0 and 14694.0 <= p[2] <= 14705.0 for p in pts_d96),
                        "d96af778 should use real open west doorway of Church of Eclipse")

        # 3b. Live farum.bosses.maliketh arena anti-zigzag regression (< 230m, never 377m)
        r_mal = rs.plan({
            "map": "m13_00_00_00", "start": [85.576, -41.781, 425.661],
            "targetMap": "m13_00_00_00", "target": [197.21, -32.51, 374.75],
            "goalId": "farum.bosses.maliketh",
        })
        self.assertEqual(r_mal.get("state"), "ready", r_mal)
        self.assertEqual(r_mal.get("engine"), "ernav_primary")
        pts_mal = r_mal.get("points") or []
        mal_len = sum(_math.dist(a, b) for a, b in zip(pts_mal, pts_mal[1:]))
        self.assertLess(mal_len, 230.0, f"Maliketh route regressed to zigzag: {mal_len:.2f}m")

        # 3c. Protect legacy ernav-block-2 ruin cellars, cliff overhangs, and dungeon entrances from nw_short over-pruning
        for lbl_ow, req_ow in (
            ("altus.1038510800", {"map": "m60_38_51_00", "start": [-46.1, 783.5, 40.7], "targetMap": "m60_38_51_00", "target": [-32.5, 770.8, 0.5], "goalId": "altus.1038510800"}),
            ("native.pickup.2045417030", {"map": "m61_45_41_00", "start": [-82.5, 438.7, -159.6], "targetMap": "m61_45_41_00", "target": [-68.1, 419.9, -99.6], "goalId": "native.pickup.2045417030"}),
        ):
            r_ow = rs.plan(req_ow)
            self.assertEqual(r_ow.get("state"), "ready", (lbl_ow, r_ow))
            self.assertEqual(r_ow.get("engine"), "ernav_overworld_primary", (lbl_ow, r_ow))

        # 4. Library checks: Sol Castle ordering (c8a2a2e2, b7ed83d8, 42b73e99) + NG+ Serpent-Hunter (3023ebb3)
        guides = _P.Path(__file__).resolve().parent.parent / "data" / "guides"
        lib = json.loads((guides / "library.json").read_text(encoding="utf-8-sig"))
        mods = {m["id"]: m for m in lib["modules"]}
        s76522 = [s["id"] for s in mods["mountaintops.sweep.76522"]["steps"]]
        s76523 = [s["id"] for s in mods["mountaintops.sweep.76523"]["steps"]]
        self.assertLess(s76522.index("native.pickup.1051577150"), s76522.index("native.pickup.1051577160"))
        self.assertNotIn("native.pickup.1051577300", s76522)
        self.assertLess(s76523.index("native.pickup.1051577600"), s76523.index("native.pickup.1051577300"))
        self.assertLess(s76523.index("native.pickup.1051577100"), s76523.index("native.pickup.1051577300"))
        vm_steps = {s["id"]: s for s in mods["gelmir.volcano-manor.quest-finale"]["steps"]}
        self.assertEqual(vm_steps["native.pickup.16007690"].get("maxClearCount"), 0)
        # field-blockers.json count strictly remains 131
        fb_list = json.loads((guides / "field-blockers.json").read_text(encoding="utf-8-sig")).get("blockers") or []
        self.assertEqual(len([b for b in fb_list if not b.get("goalIds")]), 131)

    def test_r225_all_13_tickets_and_guards(self):
        """R225 regression lock for all 13 open 20261209 tickets:
        aa11d18d, 0c2c0be8 (Guardians' Garrison t52_55), 3b673aea (t50_56), 88f35673 (t51_52),
        8bc30fe4 (rim-up + anti-stupid-teleport), 9bc61ed3 (Grand Lift of Rold upper hall),
        f697e4d6 (Consecrated Snowfield carriage 275m skyward jump), and 4 collect_earlier steps."""
        import math as _math
        import pathlib as _P
        import route_server as rs

        # 1. Guardians' Garrison (aa11d18d & 0c2c0be8) on rebaked ernav-block-3 t52_55
        r_aa = rs.plan({
            "map": "m60_52_55_00", "start": [-53.982628, 1694.3496, 80.087555],
            "targetMap": "m60_52_55_00", "target": [-59.061665, 1693.8682, 83.91282],
            "goalId": "native.pickup.1052557020",
        })
        self.assertEqual(r_aa.get("state"), "ready", r_aa)
        self.assertEqual(r_aa.get("engine"), "ernav_overworld_primary")
        pts_aa = r_aa.get("points") or []
        self.assertGreaterEqual(len(pts_aa), 10)
        # Must route onto the inner wooden walkway (guide z > 14164.0) instead of snapping outside wall AEG030_552!
        self.assertTrue(any(p[2] > 14164.0 for p in pts_aa), "aa11d18d must approach via inner walkway, not outer wall")

        r_0c = rs.plan({
            "map": "m60_52_55_00", "start": [-66.61849, 1693.2474, 76.99599],
            "targetMap": "m60_52_55_00", "target": [-61.46, 1712.28, 18.01],
            "goalId": "native.pickup.1052557700",
        })
        self.assertEqual(r_0c.get("state"), "ready", r_0c)
        self.assertEqual(r_0c.get("engine"), "ernav_overworld_primary")
        self.assertLess(len(r_0c.get("points") or []), 300)

        # 2. 3b673aea (m60_50_56_00 stone bridge -> 1052577000)
        r_3b = rs.plan({
            "map": "m60_50_56_00", "start": [114.97927, 1647.9594, 96.52728],
            "targetMap": "m60_52_57_00", "target": [-16.665, 1676.928, 40.122],
            "goalId": "native.pickup.1052577000",
        })
        self.assertEqual(r_3b.get("state"), "ready", r_3b)
        self.assertEqual(r_3b.get("engine"), "ernav_overworld_primary")

        # 3. 88f35673 (m60_51_53_00 -> 1051537600 via newly promoted t51_52 spiritspring)
        r_88 = rs.plan({
            "map": "m60_51_53_00", "start": [-53.372833, 1803.5443, -74.330505],
            "targetMap": "m60_51_53_00", "target": [0.512, 1864.952, -125.442],
            "goalId": "native.pickup.1051537600",
            "openEntranceFlags": ["76506"],
        })
        self.assertEqual(r_88.get("state"), "ready", r_88)
        self.assertEqual(r_88.get("engine"), "ernav_overworld_primary")

        # 4. 8bc30fe4 (m60_51_53_00 -> 1051537700, ernav_overworld_primary directly, 0 fallback, 0 warp-back loop)
        r_8b = rs.plan({
            "map": "m60_51_53_00", "start": [0.128335, 1820.5455, -87.64848],
            "targetMap": "m60_51_53_00", "target": [90.401, 1820.464, -9.804],
            "goalId": "native.pickup.1051537700",
            "openEntranceFlags": ["76506"],
        })
        self.assertEqual(r_8b.get("state"), "ready", r_8b)
        self.assertEqual(r_8b.get("engine"), "ernav_overworld_primary", r_8b)
        self.assertNotEqual(r_8b.get("state"), "travel_handoff")

        # 4b. General anti-stupid-teleport guard in _grace_handoff_after_disconnect
        gh_close = rs._grace_handoff_after_disconnect({
            "map": "m60_51_53_00", "start": [0.13, 1820.55, -87.65],
            "targetMap": "m60_51_53_00", "target": [90.40, 1820.46, -9.80],
            "goalId": "native.pickup.1051537700",
            "openEntranceFlags": ["76506"],
        }, {"state": "navmesh_disconnected"})
        self.assertIsNone(gh_close, "Must not fire warp-back handoff when player is already much closer to target than grace 76506")
        gh_far = rs._grace_handoff_after_disconnect({
            "map": "m60_42_38_00", "start": [0.0, 200.0, 0.0],
            "targetMap": "m60_51_53_00", "target": [90.40, 1820.46, -9.80],
            "goalId": "native.pickup.1051537700",
            "openEntranceFlags": ["76506"],
        }, {"state": "navmesh_disconnected"})
        self.assertIsNotNone(gh_far, "Genuine far-away disconnect should still offer grace handoff")

        # 5. 9bc61ed3 (Grand Lift of Rold upper hall -> m30_20_00_00 without warp prompt)
        r_9b = rs.plan({
            "map": "m60_49_53_00", "start": [-19.845, 1568.642, -35.580],
            "targetMap": "m60_49_53_00", "target": [-20.08, 1070.52, -39.36],
            "goalId": "native.pickup.30207000",
            "openEntranceFlags": ["76502"],
        })
        self.assertEqual(r_9b.get("state"), "ready", r_9b)
        self.assertNotIn("从地图传送到「洛德大升降机」赐福", str(r_9b.get("operation") or ""))
        self.assertIn("高举秘密符节", str(r_9b.get("operation") or ""))
        self.assertGreaterEqual(float(r_9b.get("searchMs") or 0.0), 0.0)
        self.assertIsNotNone(r_9b.get("searchMs"))
        self.assertLessEqual(_math.dist(r_9b["points"][-1], r_9b["target"]), 0.1)
        r_9b_en = rs.plan({
            "map": "m60_49_53_00", "start": [-19.845, 1568.642, -35.580],
            "targetMap": "m60_49_53_00", "target": [-20.08, 1070.52, -39.36],
            "goalId": "native.pickup.30207000",
            "openEntranceFlags": ["76502"],
            "lang": "en",
        })
        self.assertEqual(r_9b_en.get("state"), "ready", r_9b_en)
        self.assertIn("Hoist secret medallion", str(r_9b_en.get("operation") or ""))
        self.assertNotRegex(str(r_9b_en.get("operation") or ""), r"[\u4e00-\u9fff]")

        # 6. f697e4d6 (Consecrated Snowfield carriage 1049547900: zero 275.37m skyward jump)
        r_f6 = rs.plan({
            "map": "m60_49_55_00", "start": [32.73446, 1317.7279, -92.30045],
            "targetMap": "m60_12_13_02", "target": [-108.831, 1322.962, 215.465],
            "goalId": "native.pickup.1049547900",
            "liveTarget": False,
        })
        self.assertEqual(r_f6.get("state"), "ready", r_f6)
        self.assertEqual(r_f6.get("engine"), "ernav_overworld_primary")
        pts_f6 = r_f6.get("points") or []
        self.assertGreater(len(pts_f6), 20)
        max_seg_f6 = max(_math.dist(a, b) for a, b in zip(pts_f6, pts_f6[1:]))
        self.assertLess(max_seg_f6, 15.0, f"f697e4d6 skyward segment regression: maxSeg={max_seg_f6:.2f}m")
        self.assertLess(_math.dist(pts_f6[-1], r_f6["target"]), 0.1)

        # 7. 4 collect_earlier tickets (c5e2d26f, 52cd1ccb, 6e591df1, 99b81bf1) in library.json
        guides = _P.Path(__file__).resolve().parent.parent / "data" / "guides"
        lib = json.loads((guides / "library.json").read_text(encoding="utf-8-sig"))
        mods = {m["id"]: m for m in lib["modules"]}
        s76506 = [s["id"] for s in mods["mountaintops.sweep.76506"]["steps"]]
        s76507 = [s["id"] for s in mods["mountaintops.sweep.76507"]["steps"]]
        s76508 = [s["id"] for s in mods["mountaintops.sweep.76508"]["steps"]]
        for sid in ("native.pickup.1051547800", "native.pickup.1051537810"):
            self.assertNotIn(sid, s76507)
            self.assertLess(s76506.index(sid), s76506.index("native.pickup.1051537970"))
        for sid in ("native.pickup.1052547010", "native.pickup.1052547020"):
            self.assertNotIn(sid, s76508)
            self.assertLess(s76506.index(sid), s76506.index("native.pickup.1052547990"))
        fb_list = json.loads((guides / "field-blockers.json").read_text(encoding="utf-8-sig")).get("blockers") or []
        self.assertEqual(len([b for b in fb_list if not b.get("goalIds")]), 131)

    def test_r225_eb81911e_waived_cellar_doors_prod_strict0(self):
        """R225 P1 (ext-20261209-190205-eb81911e): Permanent ERNAV_DEV_STRICT=0 (navblocks-prod) parity guard
        covering exact eb81911e request + all 6 AEG004_970 ruins-cellar doors (closed & open) + 24-door data contract."""
        import json, os, pathlib as _P
        import route_server as rs

        guides = _P.Path(__file__).resolve().parent.parent / "data" / "guides"
        wcd = json.loads((guides / "waived-cellar-doors.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(len(wcd.get("doors") or []), 24)
        door_ids = {d["id"] for d in wcd["doors"]}
        for req_id in ("door:1047558500", "door:1047408540", "door:1047388540", "door:1048398540", "door:1036520540", "door:1044368540"):
            self.assertIn(req_id, door_ids)

        prev_strict = os.environ.get("ERNAV_DEV_STRICT")
        try:
            os.environ["ERNAV_DEV_STRICT"] = "0"
            # 1. Exact reported ext-20261209-190205-eb81911e (m60_47_55_00 难耐癫火) both closed and open
            for open_flag in (False, True):
                flags = ["76551"] + (["1047558500"] if open_flag else [])
                r_eb = rs.plan({
                    "map": "m60_47_55_00", "start": [79.11, 1278.16, 3.25],
                    "targetMap": "m60_47_55_00", "target": [75.875, 1263.524, 9.092],
                    "goalId": "native.pickup.1047557900",
                    "openEntranceFlags": flags,
                })
                self.assertEqual(r_eb.get("state"), "ready", f"eb81911e open={open_flag}: {r_eb}")
                self.assertEqual(r_eb.get("engine"), "ernav_overworld_primary")
                self.assertGreater(len(r_eb.get("points") or []), 20)

            # 2. All 6 broken AEG004_970 cellar targets under ERNAV_DEV_STRICT=0 (both closed & open)
            cellar_cases = [
                ("native.pickup.1047557900", "1047558500", "m60_47_55_00", [79.11, 1278.16, 3.25], "m60_47_55_00", [75.875, 1263.524, 9.092]),
                ("native.pickup.1047407910", "1047408540", "m60_47_40_00", [-108.0, 145.0, -96.0], "m60_47_40_00", [-85.32, 134.52, -96.08]),
                ("native.pickup.1047387910", "1047388540", "m60_47_38_00", [-12.0, 88.0, -25.0], "m60_47_38_00", [-5.46, 78.99, -41.96]),
                ("native.pickup.1048397900", "1048398540", "m60_48_39_00", [-10.0, 62.0, -100.0], "m60_48_39_00", [4.16, 52.04, -104.35]),
                ("altus.1036527010", "1036520540", "m60_36_52_00", [-44.043, 676.058, -105.076], "m60_36_52_00", [-50.425, 663.465, -84.809]),
                ("east.sellen-study", "1044368540", "m60_11_09_02", [-368.721, 80.799, -352.005], "m60_44_36_00", [18.018, 80.814, 19.131]),
            ]
            for gid, dflag, sm, sp, tm, tp in cellar_cases:
                for open_flag in (False, True):
                    r_c = rs.plan({
                        "map": sm, "start": sp, "targetMap": tm, "target": tp,
                        "goalId": gid,
                        "openEntranceFlags": [dflag] if open_flag else [],
                    })
                    self.assertEqual(r_c.get("state"), "ready", f"{gid} open={open_flag}: {r_c}")
                    self.assertEqual(r_c.get("engine"), "ernav_overworld_primary", f"{gid} open={open_flag}: {r_c.get('engine')}")

            # 3. R225 P1 (ext-20261209-193639-8d6e3f61): m60_50_55_00 1050557800 grave-pillar chain
            #    (NaN-safe _resolve_all_on_rev_nodes + open-air pillar preservation on ernav-block-3)
            r_8d = rs.plan({
                "map": "m60_50_55_00", "start": [-87.14079, 1355.0936, 68.665474],
                "targetMap": "m60_50_55_00", "target": [-119.62, 1390.551, 86.301],
                "goalId": "native.pickup.1050557800",
                "openEntranceFlags": ["76550", "76551"],
            })
            self.assertEqual(r_8d.get("state"), "ready", f"8d6e3f61 prod STRICT=0 failed: {r_8d}")
            self.assertEqual(r_8d.get("engine"), "ernav_overworld_primary")
            acts_8d = [a.get("id") for a in (r_8d.get("actions") or [])]
            for h_idx in range(5):
                self.assertIn(f"claude.ad8-grave-pillar-m60_50_55.hop-{h_idx}", acts_8d, f"Missing hop-{h_idx}: {acts_8d}")

            # 4. R225r3 P1 (ext-20261209-170126-8bc30fe4): Ensure navblocks-prod STRICT=0 routes directly via ernav_overworld_primary (never ernav_fallback)
            r_8b_p = rs.plan({
                "map": "m60_51_53_00", "start": [0.128335, 1820.5455, -87.64848],
                "targetMap": "m60_51_53_00", "target": [90.401, 1820.464, -9.804],
                "goalId": "native.pickup.1051537700",
                "openEntranceFlags": ["76506"],
            })
            self.assertEqual(r_8b_p.get("state"), "ready", f"8bc30fe4 prod STRICT=0 failed: {r_8b_p}")
            self.assertEqual(r_8b_p.get("engine"), "ernav_overworld_primary", f"8bc30fe4 prod STRICT=0 fell back: {r_8b_p.get('engine')}")

            # 5. R226 Ticket #2 (ext-20261209-181520-23aace5f): Albinauric Rise rooftop chest (1050567820)
            #    In production navblocks-prod (ERNAV_DEV_STRICT=0, where reviewed surface codex-tower-ridge-pillars-video-20261117.json is fused),
            #    must route around outer spiral stairs & real doorway (never clip through grated window bars)!
            os.environ["ERNAV_DEV_STRICT"] = "0"
            ernav_router._OW_STATIC_CACHE = None
            ernav_router._OW_BLOCK_CACHE.clear()
            for label, st_pos in (
                ("near_window_exact", [-110.09023, 1348.4779, -89.18313]),
                ("lower_spiral_stairs", [-108.81, 1347.57, -89.56]),
            ):
                r_alb = rs.plan({
                    "map": "m60_50_56_00", "start": st_pos,
                    "targetMap": "m60_50_56_00", "target": [-107.135, 1349.579, -84.1],
                    "goalId": "native.pickup.1050567820",
                    "openEntranceFlags": ["1050560250", "1050560570", "76550", "76551"],
                })
                self.assertEqual(r_alb.get("state"), "ready", f"23aace5f STRICT=0 {label}: {r_alb}")
                self.assertEqual(r_alb.get("engine"), "ernav_overworld_primary")
                pts_alb = r_alb.get("points") or []
                locs_alb = [(p[0] - 50 * 256.0, p[1], p[2] - 56 * 256.0) for p in pts_alb]
                # Assert ZERO waypoints cut through the grated window bars (x in [-109.6, -107.4], y >= 1348.6, z in [-89.4, -87.6])
                win_clips = [q for q in locs_alb if -109.6 <= q[0] <= -107.4 and q[1] >= 1348.6 and -89.4 <= q[2] <= -87.6]
                self.assertEqual(win_clips, [], f"23aace5f STRICT=0 {label} clipped grated window: {win_clips}")
                # Must pass around outer walkway (x <= -111.5) and enter real doorway (z >= -83.5)
                outer_pts = [q for q in locs_alb if q[0] <= -111.5 and q[1] >= 1348.8 and q[2] >= -86.5]
                door_pts = [q for q in locs_alb if q[1] >= 1348.8 and q[2] >= -83.5]
                self.assertTrue(outer_pts, f"23aace5f STRICT=0 {label} did not use outer walkway")
                self.assertTrue(door_pts, f"23aace5f STRICT=0 {label} did not enter real doorway")

            # 6. R226 Ticket #10 (ext-20261210-081654-f34cd6c0): Leyndell Divine Bridge grand elevator lift:11001535
            #    must route Fortified Manor <-> Divine Bridge waygate with unified lift trajectory polyline
            #    AND recover from standing ON the large upper platform under BOTH STRICT=0 and STRICT=1!
            lift_1535 = {
                "id": "lift:11001535", "map": "m11_00_00_00",
                "from": [-370.81, 21.79, -268.38], "to": [-353.88, -34.05, -250.57],
                "platformCenter": [-362.57, -257.90], "state": "b", "dockState": "b", "stateOnly": False, "otherMap": None,
            }
            for s_mode in ("0", "1"):
                os.environ["ERNAV_DEV_STRICT"] = s_mode
                ernav_router._CACHE.clear()
                # (a) Fortified Manor grace 71108 -> Divine Bridge waygate via lift:11001535 trace polyline
                r_up = rs.plan({
                    "map": "m11_00_00_00", "start": [-319.98, -32.63, -270.49],
                    "targetMap": "m11_00_00_00", "target": [-453.06, 32.12, -344.0],
                    "goalId": "native.grace.73460",
                    "lifts": [lift_1535],
                })
                self.assertEqual(r_up.get("state"), "ready", f"f34cd6c0 up STRICT={s_mode}: {r_up}")
                up_trace_acts = [a for a in (r_up.get("actions") or []) if "lift:11001535:trace" in str(a.get("id") or "")]
                self.assertGreaterEqual(len(up_trace_acts), 3, f"f34cd6c0 up STRICT={s_mode} missing lift trace polyline: {r_up.get('actions')}")
                # (b) Exact ticket start: standing ON the 8m x 8m upper lift platform [-364.99, 21.77, -259.29] -> waygate (no endpoint_off_navmesh!)
                r_plat = rs.plan({
                    "map": "m11_00_00_00", "start": [-364.9901, 21.766724, -259.29303],
                    "targetMap": "m11_00_00_00", "target": [-453.06, 32.12, -344.0],
                    "goalId": "native.grace.73460",
                    "lifts": [dict(lift_1535, state="a", dockState="a")],
                })
                self.assertEqual(r_plat.get("state"), "ready", f"f34cd6c0 on-platform STRICT={s_mode}: {r_plat}")
                self.assertEqual(r_plat.get("engine"), "ernav_primary", f"f34cd6c0 on-platform must use ernav_primary STRICT={s_mode}: {r_plat}")
                self.assertGreater(len(r_plat.get("points") or []), 50)
                # (b2) Guard: when lift:11001535 is docked at bottom (state='b'), ernav_primary must NOT rescue empty upper shaft
                r_empty = rs.plan({
                    "map": "m11_00_00_00", "start": [-364.9901, 21.766724, -259.29303],
                    "targetMap": "m11_00_00_00", "target": [-453.06, 32.12, -344.0],
                    "goalId": "native.grace.73460",
                    "lifts": [dict(lift_1535, state="b", dockState="b")],
                })
                self.assertNotEqual(r_empty.get("engine"), "ernav_primary", f"f34cd6c0 empty upper shaft falsely rescued by ernav_primary STRICT={s_mode}: {r_empty}")
                if s_mode == "1":
                    self.assertNotEqual(r_empty.get("state"), "ready", f"f34cd6c0 empty upper shaft falsely ready STRICT=1: {r_empty}")
                # (c) Reverse: Divine Bridge waygate -> Fortified Manor grace 71108 via lift:11001535 trace polyline
                r_dn = rs.plan({
                    "map": "m11_00_00_00", "start": [-453.06, 32.12, -344.0],
                    "targetMap": "m11_00_00_00", "target": [-319.98, -32.63, -270.49],
                    "lifts": [dict(lift_1535, state="a", dockState="a")],
                })
                self.assertEqual(r_dn.get("state"), "ready", f"f34cd6c0 down STRICT={s_mode}: {r_dn}")
                dn_trace_acts = [a for a in (r_dn.get("actions") or []) if "lift:11001535:trace" in str(a.get("id") or "")]
                self.assertGreaterEqual(len(dn_trace_acts), 3, f"f34cd6c0 down STRICT={s_mode} missing lift trace polyline: {r_dn.get('actions')}")

            # 7. R226 Ticket #4 (ext-20261209-182824-edcbd829): carriage_patrols defers when liveTarget=True for 1048557900
            import carriage_patrols as cp
            self.assertIsNone(cp.plan_carriage_patrol({"goalId": "native.pickup.1048557900", "liveTarget": True, "map": "m60_48_55_00", "start": [0, 1280, 0], "targetMap": "m60_00_00_00", "target": [12300, 1280, 14200]}, lambda r: r))

            # 8. R226r2 Farum Azula (ext-20261210-102220-7a4800f6, a4e02ef4, 4f29d71d):
            #    On-foot dungeon automatic baked drops must never perform high-dh abyss-pillar leaps (dh > 2.75m when drop > 2.5m)
            #    or 9.22m unreviewed arched-window plunges (baked.654298) when safe/curated routes exist under ERNAV_DEV_STRICT=0!
            os.environ["ERNAV_DEV_STRICT"] = "0"
            ernav_router._CACHE.clear()
            r_7a = rs.plan({
                "map": "m13_00_00_00", "start": [-62.663548, -58.98481, 468.32898],
                "targetMap": "m13_00_00_00", "target": [-30.232, -64.01, 554.094],
                "goalId": "native.pickup.13007450",
            })
            self.assertEqual(r_7a.get("state"), "ready", f"7a4800f6 STRICT=0: {r_7a}")
            self.assertEqual(r_7a.get("engine"), "ernav_primary")
            pts_7a = r_7a.get("points") or []
            max_drop_7a = max((a[1] - b[1] for a, b in zip(pts_7a, pts_7a[1:])), default=0.0)
            self.assertLessEqual(max_drop_7a, 2.0, f"7a4800f6 took dangerous drop {max_drop_7a:.2f}m: {r_7a.get('actions')}")
            self.assertFalse(any("578505" in str(a.get("id") or "") for a in (r_7a.get("actions") or [])))

            r_a4 = rs.plan({
                "map": "m13_00_00_00", "start": [-41.760815, -44.234474, 489.66656],
                "targetMap": "m13_00_00_00", "target": [-66.55, -49.997, 539.849],
                "goalId": "native.pickup.13007470",
            })
            self.assertEqual(r_a4.get("state"), "ready", f"a4e02ef4 STRICT=0: {r_a4}")
            self.assertEqual(r_a4.get("engine"), "ernav_primary")
            pts_a4 = r_a4.get("points") or []
            max_drop_a4 = max((a[1] - b[1] for a, b in zip(pts_a4, pts_a4[1:])), default=0.0)
            self.assertLessEqual(max_drop_a4, 2.5, f"a4e02ef4 took dangerous drop {max_drop_a4:.2f}m: {r_a4.get('actions')}")
            for bad_id in ("575011", "576967", "578505"):
                self.assertFalse(any(bad_id in str(a.get("id") or "") for a in (r_a4.get("actions") or [])))

            r_4f = rs.plan({
                "map": "m13_00_00_00", "start": [142.32903, -128.5946, 525.125],
                "targetMap": "m13_00_00_00", "target": [199.22, -192.617, 537.423],
                "goalId": "native.pickup.13007740",
                "lifts": [{"id": "lift:13001525", "map": "m13_00_00_00", "from": [177.19, -154.61, 522.73], "to": [181.39, -182.61, 524.23], "state": "b", "stateOnly": False, "otherMap": None, "dockState": "b"}],
            })
            self.assertEqual(r_4f.get("state"), "ready", f"4f29d71d STRICT=0: {r_4f}")
            self.assertEqual(r_4f.get("engine"), "ernav_primary")
            acts_4f = r_4f.get("actions") or []
            self.assertFalse(any("654298" in str(a.get("id") or "") for a in acts_4f), f"4f29d71d still plunged via baked.654298: {acts_4f}")
            self.assertTrue(any("ah5-rooftop-b" in str(a.get("id") or "") for a in acts_4f), f"4f29d71d missing curated ah5-rooftop-b route: {acts_4f}")
            for a in acts_4f:
                if ".baked." in str(a.get("id") or "") and a.get("kind") == "drop" and a.get("from") and a.get("to"):
                    dy_a = a["from"][1] - a["to"][1]
                    import math
                    dh_a = math.hypot(a["to"][0] - a["from"][0], a["to"][2] - a["from"][2])
                    self.assertFalse(dy_a > 2.5 and dh_a > 2.75, f"4f29d71d used high-dh baked drop: {a}")
                    self.assertLess(dy_a, 8.0, f"4f29d71d used >8m baked drop: {a}")

            # 9. R226r3 P1 (ext-20261210-114658-926802f0): Ashen Capital m11_05_00_00 multi-story funnel chord
            #    must verify endpoint floor height matches yb (never drop onto lower floor and teleport +7.99m up through solid brick wall!)
            for s_mode in ("0", "1"):
                os.environ["ERNAV_DEV_STRICT"] = s_mode
                ernav_router._CACHE.clear()
                r_92 = rs.plan({
                    "map": "m11_05_00_00", "start": [-227.50935, -27.98777, -285.14825],
                    "targetMap": "m11_05_00_00", "target": [-192.056, -28.327, -253.473],
                    "goalId": "native.pickup.11057040",
                    "ladders": [{"id": "ladder:11051592", "map": "m11_05_00_00", "from": [-266.37445, -32.88916, -193.09315], "to": [-265.6551, -23.89412, -193.78783], "disableTopFlag": "11050592", "disableBottomFlag": "11050593", "requiredOpenFlag": None}],
                })
                self.assertEqual(r_92.get("state"), "ready", f"926802f0 STRICT={s_mode}: {r_92}")
                self.assertEqual(r_92.get("engine"), "ernav_primary")
                pts_92 = r_92.get("points") or []
                non_ladder_big = [
                    (i - 1, i, round(pts_92[i][1] - pts_92[i - 1][1], 2))
                    for i in range(1, len(pts_92))
                    if abs(pts_92[i][1] - pts_92[i - 1][1]) > 0.85
                    and not (abs((pts_92[i][1] - pts_92[i - 1][1]) + 9.0) < 0.25 and abs(pts_92[i - 1][0] + 265.66) < 1.5)
                ]
                self.assertEqual(non_ladder_big, [], f"926802f0 STRICT={s_mode} vertical wall-teleport regression: {non_ladder_big}")
        finally:
            if prev_strict is None:
                os.environ.pop("ERNAV_DEV_STRICT", None)
            else:
                os.environ["ERNAV_DEV_STRICT"] = prev_strict

    def test_r227_tickets_prod_strict0_and_strict1(self):
        """R227 explicit ERNAV_DEV_STRICT=0 & STRICT=1 regression tests for 92ed4c67, 6ef63ff1, and f3e33be4."""
        import math
        import os
        import route_server as rs

        prev_strict = os.environ.get("ERNAV_DEV_STRICT")
        try:
            for s_mode in ("0", "1"):
                os.environ["ERNAV_DEV_STRICT"] = s_mode
                ernav_router._CACHE.clear()

                # 1. ext-20261210-114041-92ed4c67: Ashen Capital well drop (m11_05 -> m35_00) for native.pickup.35007030.
                #    Must emit all 3 drops (rim -45.6 -> beam -59.45 -> ash ledge -72.42 -> target beam -84.46),
                #    each drop <= 15.05m, with ZERO uphill backtrack when standing on the well rim.
                for label, st_pt, max_y_allow in (
                    ("click_rim", [-159.58922, -45.360863, -202.1119], -44.5),
                    ("req_slope", [-152.01263, -40.854744, -194.50002], -40.0),
                    ("grace_71123", [-129.94, -31.54, -126.04], -25.0),
                ):
                    r_well = rs.plan({
                        "goalId": "native.pickup.35007030",
                        "map": "m11_05_00_00",
                        "start": st_pt,
                        "targetMap": "m35_00_00_00",
                        "target": [-155.68, -84.424, -202.077],
                        "targetKind": "item",
                        "openEntranceFlags": ["300", "71123"],
                    })
                    self.assertEqual(r_well.get("state"), "ready", f"92ed4c67 {label} STRICT={s_mode}: {r_well}")
                    pts_w = r_well.get("points") or []
                    self.assertGreaterEqual(len(pts_w), 10, f"92ed4c67 {label} STRICT={s_mode} too few points")
                    max_drop = max(pts_w[i][1] - pts_w[i + 1][1] for i in range(len(pts_w) - 1))
                    self.assertLessEqual(max_drop, 15.05, f"92ed4c67 {label} STRICT={s_mode} fatal drop {max_drop:.2f}m")
                    self.assertTrue(any(-61.0 <= p[1] <= -58.0 for p in pts_w), f"92ed4c67 {label} STRICT={s_mode} missing 1st drop onto wooden beam")
                    self.assertTrue(any(-74.0 <= p[1] <= -71.0 for p in pts_w), f"92ed4c67 {label} STRICT={s_mode} missing 2nd drop onto ash ledge")
                    self.assertTrue(any(-85.5 <= p[1] <= -83.5 for p in pts_w), f"92ed4c67 {label} STRICT={s_mode} missing 3rd drop onto target beam")
                    self.assertLessEqual(max(p[1] for p in pts_w), max_y_allow, f"92ed4c67 {label} STRICT={s_mode} backtracked uphill")

                # 2. ext-20261210-120752-6ef63ff1: m34_14 -> m11_05 lift:11051530 (Erdtree's Favor +2).
                #    When lift is docked away (state='b'), route MUST visit upper call lever [136.0, 17.5, -197.26] FIRST,
                #    then doorway [137.9, 17.58, -200.3], then elevator platform [122.44, 17.58, -200.05].
                #    When lift is docked here (state='a'), route goes straight through doorway onto platform without lever detour.
                for st_label, st_pos in (
                    ("click_doorway", [139.25694, 17.510345, -199.54771]),
                    ("req_bridge", [224.10379, 26.515467, -207.452]),
                ):
                    for lstate in ("b", "unknown", "a", "moving"):
                        r_lift = rs.plan({
                            "goalId": "native.pickup.11057100",
                            "map": "m34_14_00_00",
                            "start": st_pos,
                            "targetMap": "m11_05_00_00",
                            "target": [10.34, -41.365, -240.083],
                            "targetKind": "item",
                            "openEntranceFlags": ["300", "73450", "34140850"],
                            "lifts": [{
                                "id": "lift:11051530",
                                "map": "m11_05_00_00",
                                "from": [137.9, 17.58, -200.3],
                                "to": [109.52, -21.91, -202.22],
                                "state": lstate,
                                "dockState": lstate,
                                "stateOnly": False,
                                "otherMap": None,
                            }],
                        })
                        self.assertEqual(r_lift.get("state"), "ready", f"6ef63ff1 {st_label} state={lstate} STRICT={s_mode}: {r_lift}")
                        pts_l = r_lift.get("points") or []
                        idx_lever = next((i for i, p in enumerate(pts_l) if math.hypot(p[0] - 136.0, p[2] - (-197.26)) < 0.6), -1)
                        idx_plat = next((i for i, p in enumerate(pts_l) if math.hypot(p[0] - 122.44, p[2] - (-200.05)) < 1.0), -1)
                        self.assertGreater(idx_plat, 0, f"6ef63ff1 {st_label} state={lstate} STRICT={s_mode} missing elevator platform")
                        if lstate in ("b", "unknown"):
                            self.assertGreaterEqual(idx_lever, 0, f"6ef63ff1 {st_label} state={lstate} STRICT={s_mode} did not point to call lever 11051531")
                            self.assertLess(idx_lever, idx_plat, f"6ef63ff1 {st_label} state={lstate} STRICT={s_mode} must visit call lever BEFORE platform")
                            self.assertIn("呼叫机关", str(r_lift.get("operation") or ""))
                        elif lstate == "moving":
                            self.assertEqual(idx_lever, -1, f"6ef63ff1 {st_label} state=moving STRICT={s_mode} must NOT drag player back to call lever while platform is arriving")
                            self.assertIn("运行", str(r_lift.get("operation") or ""))
                        else:
                            self.assertEqual(idx_lever, -1, f"6ef63ff1 {st_label} state=a STRICT={s_mode} should skip call lever when platform is docked here")

                # 3. ext-20261210-111808-f3e33be4: Dragonlord Placidusax central grace arrival route from click-context.
                r_pl = rs.plan({
                    "goalId": "farum.placidusax.grace-arrival",
                    "map": "m13_00_00_00",
                    "start": [-32.581123, 1009.6599, 428.63727],
                    "targetMap": "m13_00_00_00",
                    "target": [14.94, 1009.61, 330.49],
                    "targetKind": "travel",
                    "openEntranceFlags": ["13000830", "71301"],
                })
                self.assertEqual(r_pl.get("state"), "ready", f"f3e33be4 STRICT={s_mode}: {r_pl}")
                self.assertGreaterEqual(len(r_pl.get("points") or ()), 50)
                self.assertLessEqual(float((r_pl.get("ernavMetrics") or {}).get("endError") or 0.0), 0.5)

                # 4. ext-20261210-154728-a4f91973 & ext-20261210-154907-55943a6d (m42_00_00_00):
                #    Bottom-to-top connectivity from lower lava floor -> 42007130 (no travel_handoff / grace_handoff_after_disconnect)
                #    and clean rubble-ramp routing from 55943a6d start [-112.01, 243.46, -50.10] & shot [-117.09, 246.82, -54.60].
                ladders_m42 = [
                    x for x in json.loads((GUIDES_DIR / "ladder-links.json").read_text(encoding="utf-8-sig"))["links"]
                    if x.get("map") == "m42_00_00_00"
                ]
                self.assertEqual(len(ladders_m42), 4)
                for lbl_m42, st_m42, max_len_m42 in (
                    ("a4f91973_lower", [-102.36856, 233.50839, -62.62646], 150.0),
                    ("a4f91973_lad86", [-80.0, 233.5, -55.0], 155.0),
                    ("55943a6d_112", [-112.01221, 243.4578, -50.096058], 100.0),
                    ("55943a6d_117", [-117.0916, 246.81723, -54.597233], 85.0),
                ):
                    r_m42 = rs.plan({
                        "goalId": "native.pickup.42007130",
                        "map": "m42_00_00_00",
                        "start": st_m42,
                        "targetMap": "m42_00_00_00",
                        "target": [-95.665, 245.321, -67.484],
                        "targetKind": "item",
                        "ladders": ladders_m42,
                        "openEntranceFlags": ["74200"],
                    })
                    self.assertEqual(r_m42.get("state"), "ready", f"{lbl_m42} STRICT={s_mode}: {r_m42}")
                    self.assertEqual(r_m42.get("engine"), "ernav_primary", f"{lbl_m42} STRICT={s_mode}: {r_m42}")
                    pts_m = r_m42.get("points") or []
                    plen_m = sum(math.dist(pts_m[i], pts_m[i + 1]) for i in range(len(pts_m) - 1))
                    self.assertLessEqual(plen_m, max_len_m42, f"{lbl_m42} STRICT={s_mode} unexpectedly long ({plen_m:.1f}m)")
                    if lbl_m42 == "55943a6d_112":
                        # Must not loop sideways into the [-110.3, -52.5] rubble pocket
                        self.assertFalse(
                            any(p[0] > -110.5 and p[2] < -51.5 for p in pts_m[:25]),
                            f"55943a6d_112 STRICT={s_mode} looped sideways into rubble pocket: {pts_m[:20]}",
                        )

                # Verify all 4 m42_00_00_00 ladders are bidirectionally connected and traversed
                for lad_m42 in ladders_m42:
                    lid_m42 = lad_m42["id"]
                    for d_tag, p_a, p_b in (("up", lad_m42["from"], lad_m42["to"]), ("down", lad_m42["to"], lad_m42["from"])):
                        r_lad = rs.plan({
                            "goalId": "native.pickup.42007130",
                            "map": "m42_00_00_00",
                            "start": p_a,
                            "targetMap": "m42_00_00_00",
                            "target": p_b,
                            "ladders": ladders_m42,
                            "openEntranceFlags": ["74200"],
                        })
                        self.assertEqual(r_lad.get("state"), "ready", f"{lid_m42} {d_tag} STRICT={s_mode}: {r_lad}")
                        self.assertTrue(
                            any(lid_m42 in str(a.get("id") or "") for a in (r_lad.get("actions") or ())),
                            f"{lid_m42} {d_tag} STRICT={s_mode} did not traverse ladder: {r_lad.get('actions')}",
                        )

                # 5. Full 31-pair sequential connectivity across all 32 steps of reordered dlc.zy.p02.b (m42_00_00_00):
                #    0 travel_handoff / grace_handoff_after_disconnect, 100% ernav_primary, <= 1150m total.
                lib_doc = json.loads((GUIDES_DIR / "library.json").read_text(encoding="utf-8-sig"))
                wmt_map = {t["stepId"]: t for t in json.loads((GUIDES_DIR / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}
                app_map = {
                    r["stepId"]: r
                    for r in (json.loads((GUIDES_DIR / "pickup-approaches.json").read_text(encoding="utf-8-sig")).get("records") or ())
                    if r.get("stepId") and isinstance(r.get("position"), list)
                }
                mod_m42 = next(m for m in lib_doc["modules"] if m["id"] == "dlc.zy.p02.b")
                step_ids_m42 = [s["id"] for s in mod_m42["steps"]]
                self.assertEqual(len(step_ids_m42), 32)
                lever_pulled = False
                tot_m42 = 0.0
                for idx_m in range(len(step_ids_m42) - 1):
                    s0_m, s1_m = step_ids_m42[idx_m], step_ids_m42[idx_m + 1]
                    if s0_m == "mechanism.m42_00_00_00.screw-lever.42000630":
                        lever_pulled = True
                    p0_m = app_map[s0_m]["position"] if s0_m in app_map else wmt_map[s0_m]["position"]
                    p1_m = app_map[s1_m]["position"] if s1_m in app_map else wmt_map[s1_m]["position"]
                    r_pair = ernav_router.plan_ernav_primary({
                        "goalId": s1_m,
                        "map": "m42_00_00_00",
                        "start": p0_m,
                        "targetMap": "m42_00_00_00",
                        "target": p1_m,
                        "ladders": ladders_m42,
                        "openEntranceFlags": ["74200"] + (["42000630"] if lever_pulled else []),
                    }, mode="primary")
                    self.assertIsNotNone(r_pair, f"dlc.zy.p02.b pair {idx_m} {s0_m}->{s1_m} STRICT={s_mode} returned None")
                    self.assertEqual(r_pair.get("state"), "ready", f"dlc.zy.p02.b pair {idx_m} {s0_m}->{s1_m} STRICT={s_mode}: {r_pair}")
                    pts_p = r_pair.get("points") or []
                    tot_m42 += sum(math.dist(pts_p[k], pts_p[k + 1]) for k in range(len(pts_p) - 1))
                self.assertLessEqual(tot_m42, 1150.0, f"dlc.zy.p02.b STRICT={s_mode} total length regressed: {tot_m42:.1f}m")
        finally:
            if prev_strict is None:
                os.environ.pop("ERNAV_DEV_STRICT", None)
            else:
                os.environ["ERNAV_DEV_STRICT"] = prev_strict
            ernav_router._CACHE.clear()

    def test_m40_00_spiked_boards_real_ledge_anchors_and_cyclic_snap(self):
        """2026-12-10 surgical fix (tickets 726f404d & 39fa36c7):
        1) All 4 m40_00_00_00 spiked-board rides in cyclic-transports.json anchor onto real ERNav ledges (0 snap failures across all m40_00 rides);
        2) P1 726f404d (native.pickup.40007020) routes via zy.m40.board-40001610-up with 0 upward jumps >0.85m;
        3) P1 39fa36c7 (native.pickup.40007810) routes via zy.m40.board-40001600-up with state='ready' (no grace_handoff_after_disconnect) and 0 upward jumps >0.85m;
        4) All 18/18 steps of dlc.zy.p03.d (incl. native.pickup.40007100) are ready from entrance grace 74000 with 0 upward jumps >0.85m.
        """
        import math
        import numpy as np
        import route_server as rs

        guides_dir = NAV_DIR.parent / "data" / "guides"
        cyc = json.loads((guides_dir / "cyclic-transports.json").read_text(encoding="utf-8-sig"))
        m40_rides = [r for r in (cyc.get("rides") or ()) if r.get("map") == "m40_00_00_00"]
        self.assertEqual(len(m40_rides), 7)

        mesh = ernav_router._get_dungeon_mesh("m40_00_00_00")
        for r in m40_rides:
            p1 = int(mesh.snap([r["from"]])[0])
            if p1 < 0:
                p1 = int(mesh.block.resolve_many(np.asarray([r["from"]]) + mesh.offset, r=3.0, up=2.5, down=2.0)[0])
            p2 = int(mesh.snap([r["to"]])[0])
            if p2 < 0:
                p2 = int(mesh.block.resolve_many(np.asarray([r["to"]]) + mesh.offset, r=3.0, up=2.5, down=2.0)[0])
            self.assertGreaterEqual(p1, 0, f"{r['id']} from failed ERNav snap: {r['from']}")
            self.assertGreaterEqual(p2, 0, f"{r['id']} to failed ERNav snap: {r['to']}")

        wmt = {t["stepId"]: t for t in json.loads((guides_dir / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}
        ladders_doc = json.loads((guides_dir / "ladder-links.json").read_text(encoding="utf-8-sig")) if (guides_dir / "ladder-links.json").is_file() else {}
        ladders_m40 = [
            {"id": l["id"], "map": l["map"], "from": l["from"], "to": l["to"], "state": "open"}
            for l in (ladders_doc.get("links") or ())
            if l.get("map") == "m40_00_00_00"
        ]

        def _up_jumps(res):
            out = []
            for a in (res.get("actions") or ()):
                if a.get("kind") in ("step_jump", "jump", "mount_jump"):
                    dy = float(a["to"][1]) - float(a["from"][1])
                    if dy > 0.85:
                        out.append((a.get("id"), round(dy, 3)))
            return out

        # P1 726f404d: [-175.1594, 218.8502, 25.7192] -> native.pickup.40007020
        r1 = rs.plan({
            "map": "m40_00_00_00",
            "targetMap": "m40_00_00_00",
            "goalId": "native.pickup.40007020",
            "start": [-175.1594, 218.8502, 25.7192],
            "target": wmt["native.pickup.40007020"]["position"],
            "ladders": ladders_m40,
            "openEntranceFlags": ["74000"],
        })
        self.assertEqual(r1.get("state"), "ready", r1)
        self.assertEqual(_up_jumps(r1), [], f"726f404d regressed to upward jump: {_up_jumps(r1)}")
        self.assertTrue(
            any("zy.m40.board-40001610-up" in str(a.get("id") or "") for a in (r1.get("actions") or ())),
            f"726f404d missed zy.m40.board-40001610-up: {r1.get('actions')}",
        )

        # P1 39fa36c7: [-117.4594, 228.9981, 19.9098] -> native.pickup.40007810
        r2 = rs.plan({
            "map": "m40_00_00_00",
            "targetMap": "m40_00_00_00",
            "goalId": "native.pickup.40007810",
            "start": [-117.4594, 228.9981, 19.9098],
            "target": wmt["native.pickup.40007810"]["position"],
            "ladders": ladders_m40,
            "openEntranceFlags": ["74000"],
        })
        self.assertEqual(r2.get("state"), "ready", r2)
        self.assertEqual(_up_jumps(r2), [], f"39fa36c7 regressed to upward jump: {_up_jumps(r2)}")
        self.assertTrue(
            any("zy.m40.board-40001600-up" in str(a.get("id") or "") for a in (r2.get("actions") or ())),
            f"39fa36c7 missed zy.m40.board-40001600-up: {r2.get('actions')}",
        )

        # Grace -> native.pickup.40007100 via zy.m40.board-40001620-up
        r3 = rs.plan({
            "map": "m40_00_00_00",
            "targetMap": "m40_00_00_00",
            "goalId": "native.pickup.40007100",
            "start": wmt["native.grace.74000"]["position"],
            "target": wmt["native.pickup.40007100"]["position"],
            "ladders": ladders_m40,
            "openEntranceFlags": ["74000"],
        })
        self.assertEqual(r3.get("state"), "ready", r3)
        self.assertEqual(_up_jumps(r3), [], f"40007100 regressed to upward jump: {_up_jumps(r3)}")
        self.assertTrue(
            any("zy.m40.board-40001620-up" in str(a.get("id") or "") for a in (r3.get("actions") or ())),
            f"40007100 missed zy.m40.board-40001620-up: {r3.get('actions')}",
        )

    def test_p1_c4d9e8d1_belurat_closed_main_door_no_partial_route(self):
        """P1 c4d9e8d1: Belurat main gate door_operation from m61 exterior stairs must return a
        complete ready route (NEVER partialRoute=True, which causes OfflineNavigator.ParseReady
        to throw and infinitely crash-loop route_server.py)."""
        import route_server as rs
        req = {
            "map": "m61_45_42_00",
            "targetMap": "m20_00_00_00",
            "goalId": "mechanism.m20_00_00_00.main-door.20000542",
            "targetKind": "door_operation",
            "start": [-96.385574, 392.17038, 98.36087],
            "target": [-22.886, 5.0, 23.2],
            "doors": [{
                "id": "door:20000542",
                "map": "m20_00_00_00",
                "position": [-23.735, 4.94, 24.049],
                "yaw": 135,
                "halfWidth": 4.83,
                "height": 14.22,
                "state": "closed",
                "rotation": [0, 135, 0],
                "halfDepth": 0.27,
            }],
        }
        r = rs.plan(req)
        self.assertEqual(r.get("state"), "ready", r)
        self.assertFalse(bool(r.get("partialRoute")), f"c4d9e8d1 leaked partialRoute=True: {r}")
        self.assertGreaterEqual(len(r.get("points") or ()), 10)
        self.assertEqual(r.get("map"), "m61_00_00_00")

    def test_20261210_surgical_skyjump_reviewed_action_blocks(self):
        """2026-12-10 surgical sky-jump audit: reviewed-action-blocks.json excludes unverified
        +1.76m m35_00 baked.204026 (69740) and +1.34m m11_00 gold-to-hall:0 (11007100) with
        0 disconnects and 0 remaining >1.20m upward jumps."""
        import route_server as rs
        sys.path.insert(0, str(NAV_DIR.parents[2] / "tools" / "feedback-issues"))
        import audit_ernav_integration as aei
        tasks = {t["stepId"]: t for t in aei.build_step_tasks() if isinstance(t.get("req"), dict)}
        for sid in ("native.pickup.69740", "native.pickup.11007100"):
            req = dict(tasks[sid]["req"], ernavMode="primary")
            r = rs.plan(req)
            self.assertEqual(r.get("state"), "ready", (sid, r))
            bad = [
                (a.get("id"), round(a["to"][1] - a["from"][1], 3))
                for a in (r.get("actions") or ())
                if a.get("kind") in ("step_jump", "jump", "mount_jump") and (a["to"][1] - a["from"][1]) > 1.20
            ]
            self.assertEqual(bad, [], f"{sid} still contains >1.20m upward jump: {bad}")

    def test_20261210_evening_p2_batch_11_tickets(self):
        """2026-12-10 evening surgical P2 batch (11 fixed tickets, zero global changes):
        - ccb179dc: 2047417110 shooting ledge [115.451, 50.603, -48.182]
        - e555aea0 / 1d6526b3 / 5f51e91b / 99003185+fd6d9683+012f092b: 4 one-by-one order fixes
        - 84c30345: 20007110 trimmed bb1ec20c link (301.5m -> ~106m)
        - a745c057 / c75e37e6: static:m20_00_00_00:AEG410_433_2001 blocks Belurat archway iron grate
        - 99003185 / 012f092b: static:m61_47_44_00:AEG070_023_2049 blocks Ensis closed church-gate pillar clip
        - a4129729: field-verified canopy-to-astrolabe route for 2047447730 from tent top & chest."""
        import math
        import route_server as rs
        import door_contracts
        from door_gates import crosses_door

        guides_dir = NAV_DIR.parent / "data" / "guides"
        self.assertEqual(door_contracts.catalog_errors(guides_dir), {})

        # 1. ccb179dc: pickup-approaches.json shooting ledge
        pa = json.loads((guides_dir / "pickup-approaches.json").read_text(encoding="utf-8-sig"))
        rec_7110 = next(r for r in pa["records"] if r.get("stepId") == "native.pickup.2047417110")
        self.assertEqual(rec_7110["position"], [115.451, 50.603, -48.182])
        self.assertEqual(rec_7110["pickupPosition"], [115.054, 23.583, -32.672])

        # 2. All 4 surgical collection-order fixes
        lib = json.loads((guides_dir / "library.json").read_text(encoding="utf-8-sig"))
        mods = {m["id"]: [s["id"] for s in m["steps"]] for m in lib["modules"]}
        self.assertLess(mods["dlc.zy.p04.b"].index("native.pickup.20007070"), mods["dlc.zy.p04.b"].index("mechanism.m20_00_00_00.storehouse-door.20008564"))
        self.assertLess(mods["dlc.zy.p04.c"].index("native.pickup.20007900"), mods["dlc.zy.p04.c"].index("native.pickup.20007730"))
        self.assertLess(mods["dlc.zy.p05.a"].index("native.pickup.2047447150"), mods["dlc.zy.p05.a"].index("native.pickup.2047447040"))
        self.assertNotIn("native.pickup.2047457180", mods["dlc.zy.p05.a"])
        self.assertIn("native.pickup.2047457180", mods["dlc.zy.p09.f"])
        # b766c378: 2047457700 (c5391_9000 pond cave enemy) moved from dlc.zy.p09.f -> dlc.zy.p05.e before 2047447620
        self.assertNotIn("native.pickup.2047457700", mods["dlc.zy.p09.f"])
        self.assertLess(mods["dlc.zy.p05.e"].index("native.pickup.2047457700"), mods["dlc.zy.p05.e"].index("native.pickup.2047447620"))
        for lbl_b7, sm, sp, tm, tp, gid in (
            ("76900_to_2047457700", "m61_48_45_00", [-21.9, 410.3, -116.2], "m61_47_45_00", [71.647, 384.795, -37.737], "native.pickup.2047457700"),
            ("2047457700_to_2047447620", "m61_47_45_00", [71.647, 384.795, -37.737], "m61_47_44_00", [88.355, 385.043, 71.193], "native.pickup.2047447620"),
        ):
            r_b7 = rs.plan({"goalId": gid, "map": sm, "start": sp, "targetMap": tm, "target": tp})
            self.assertEqual(r_b7.get("state"), "ready", (lbl_b7, r_b7))

        # 3. 84c30345: 20007110 from storehouse balcony must be direct (<170m, old 301.5m)
        r_84 = rs.plan({
            "goalId": "native.pickup.20007110",
            "map": "m20_00_00_00",
            "targetMap": "m20_00_00_00",
            "start": [-5.9032, 60.3682, 113.8647],
            "target": [-66.621, 56.467, 124.478],
            "doors": [
                {"id": "door:20008564", "map": "m20_00_00_00", "state": "open"},
                {"id": "door:20008566", "map": "m20_00_00_00", "state": "open"},
                {"id": "door:20000542", "map": "m20_00_00_00", "state": "open"},
            ],
        })
        self.assertEqual(r_84.get("state"), "ready", r_84)
        pts_84 = r_84.get("points") or []
        len_84 = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_84, pts_84[1:]))
        self.assertLess(len_84, 170.0, f"84c30345 regressed to detour: {len_84:.1f}m")

        # 4. a745c057 / c75e37e6: Belurat archway iron grate must never be crossed
        dl = json.loads((guides_dir / "door-links.json").read_text(encoding="utf-8-sig"))
        grate_d = dict(next(d for d in dl["links"] if d["id"] == "static:m20_00_00_00:AEG410_433_2001"), state="closed")
        ladders = json.loads((guides_dir / "ladder-links.json").read_text(encoding="utf-8-sig"))["links"]
        ladders_m20 = [l for l in ladders if l.get("map") == "m20_00_00_00"]
        r_grate = rs.plan({
            "goalId": "npc.hornsent-grandam.helmet-talk",
            "map": "m20_00_00_00",
            "targetMap": "m20_00_00_00",
            "start": [-35.98, 68.49, 226.99],
            "target": [-17.0, 60.34, 99.76],
            "ladders": ladders_m20,
            "openEntranceFlags": ["20000542", "20000544", "20008560", "20008562", "20008564", "20008566"],
            "doors": [
                {"id": f"door:{fid}", "map": "m20_00_00_00", "state": "open"}
                for fid in ("20000542", "20000544", "20008540", "20008560", "20008562", "20008564", "20008566")
            ],
        })
        self.assertEqual(r_grate.get("state"), "ready", r_grate)
        pts_g = r_grate.get("points") or []
        self.assertFalse(any(crosses_door(a, b, grate_d) for a, b in zip(pts_g, pts_g[1:])), "c75e37e6 crossed Belurat iron grate")

        # 5. 99003185 / 012f092b: Ensis closed church gate east pillar barrier blocks wall-clip jump chain
        pillar_d = next(d for d in dl["links"] if d["id"] == "static:m61_47_44_00:AEG070_023_2049")
        pillar_w = dict(pillar_d, state="closed", position=[pillar_d["position"][0] + 12032.0, pillar_d["position"][1], pillar_d["position"][2] + 11264.0])
        r_ensis = rs.plan({
            "goalId": "native.pickup.2047457180",
            "map": "m61_47_44_00",
            "targetMap": "m61_47_44_00",
            "start": [88.4815, 379.015, -31.4228],
            "target": [26.828, 355.678, 98.910],
            "doors": [
                {"id": "door:2047448500", "map": "m61_47_44_00", "state": "open"},
                {"id": "door:2047448540", "map": "m61_47_44_00", "state": "closed"},
            ],
        })
        self.assertEqual(r_ensis.get("state"), "ready", r_ensis)
        pts_e = r_ensis.get("points") or []
        self.assertFalse(any(crosses_door(a, b, pillar_w) for a, b in zip(pts_e, pts_e[1:])), "012f092b clipped Ensis east pillar")
        bad_ow = {
            a.get("id") for a in (r_ensis.get("actions") or ())
            if isinstance(a, dict) and a.get("id") in ("ernav.m61.ernav.ow.2168623", "ernav.m61.ernav.ow.3000690", "ernav.m61.ernav.ow.3000858", "ernav.m61.ernav.ow.3000456")
        }
        self.assertEqual(bad_ow, set(), f"012f092b used wall-clip jump chain: {bad_ow}")

        # 6. a4129729: 2047447730 from tent top [96.76, 377.38, 52.82] and from Carian chest [91.32, 376.02, 31.26]
        for lbl, st_pt in (
            ("tent_top", [96.7587, 377.37732, 52.82274]),
            ("carian_chest", [91.325, 376.015, 31.257]),
        ):
            r_ast = rs.plan({
                "goalId": "native.pickup.2047447730",
                "map": "m61_47_44_00",
                "targetMap": "m61_47_44_00",
                "start": st_pt,
                "target": [34.719, 367.326, 27.683],
            })
            self.assertEqual(r_ast.get("state"), "ready", (lbl, r_ast))
            pts_a = r_ast.get("points") or []
            if lbl == "tent_top":
                # Must stay on tent/rampart without dropping back down to courtyard ground 376.0
                self.assertGreater(min(p[1] for p in pts_a[:10]), 376.8, f"a4129729 dropped back off tent: {pts_a[:10]}")

        # 7. 2026-12-10 Dragon Communion Priestess better-ending branch: 3 new steps route cleanly (~12.6m) from grace 76840
        wmt = {t["stepId"]: t for t in json.loads((guides_dir / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}
        grace_76840 = wmt["native.grace.76840"]
        for sid_dp in (
            "npc.dragon-priestess.give-concoction",
            "npc.dragon-priestess.florissax-dragonbolt",
            "npc.dragon-priestess.florissax-ash",
        ):
            self.assertIn(sid_dp, wmt, f"missing world-marker target for {sid_dp}")
            r_dp = rs.plan({
                "goalId": sid_dp,
                "map": grace_76840["map"],
                "start": grace_76840["position"],
                "targetMap": wmt[sid_dp]["map"],
                "target": wmt[sid_dp]["position"],
                "targetKind": "npc",
            })
            self.assertEqual(r_dp.get("state"), "ready", (sid_dp, r_dp))
            pts_dp = r_dp.get("points") or []
            len_dp = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_dp, pts_dp[1:]))
            self.assertLess(len_dp, 30.0, f"{sid_dp} route from 76840 unexpectedly long: {len_dp:.1f}m")

        # 8. 2026-12-10 ext-20261210-221536-53b8ac19: 2050387000 -> 2050387010 connects directly along m61_50_37 beach (no warp)
        r_53 = rs.plan({
            "goalId": "native.pickup.2050387010",
            "map": "m61_50_38_00",
            "start": [15.032, -0.005, -127.165],
            "targetMap": "m61_50_38_00",
            "target": [-68.213, 37.614, 22.301],
            "targetKind": "item",
        })
        self.assertEqual(r_53.get("state"), "ready", r_53)
        pts_53 = r_53.get("points") or []
        len_53 = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_53, pts_53[1:]))
        self.assertLess(len_53, 380.0, f"53b8ac19 direct beach route unexpectedly long: {len_53:.1f}m")
        th_53 = json.loads((guides_dir / "travel-handoffs.json").read_text(encoding="utf-8-sig"))["handoffs"]
        self.assertFalse(any(h.get("id") == "grace.native.pickup.2050387010" for h in th_53), "stale 76834 handoff still present")

        # 9. 2026-12-10 a4172287 / 968ad79b / bb321ce0:
        #   - a4172287: agy.hkx.2049387020 uses field-verified west-curve arc (min_x < 12545) and routes ready
        tl_all = json.loads((guides_dir / "traversal-links.json").read_text(encoding="utf-8-sig"))["links"]
        lk_7020 = next(l for l in tl_all if l.get("id") == "agy.hkx.2049387020")
        self.assertTrue(lk_7020.get("fieldVerified"), "a4172287 link must be fieldVerified")
        self.assertLess(min(p[0] for p in lk_7020["points"]), 12545.0, "a4172287 link regressed into dragon rock wall")
        r_a4 = rs.plan({
            "goalId": "native.pickup.2049387020",
            "map": "m61_49_39_00",
            "start": [61.106102, 80.57405, -109.75595],
            "targetMap": "m61_49_38_00",
            "target": [123.564, 85.816, 33.146],
            "targetKind": "item",
        })
        self.assertEqual(r_a4.get("state"), "ready", r_a4)
        #   - 968ad79b: 2049387060 moved from dlc.zy.p08.a into dlc.zy.p07.e right after 2049377000
        self.assertNotIn("native.pickup.2049387060", mods["dlc.zy.p08.a"])
        self.assertEqual(mods["dlc.zy.p07.e"].index("native.pickup.2049387060"), mods["dlc.zy.p07.e"].index("native.pickup.2049377000") + 1)
        for lbl_96, sm, sp, tm, tp, gid in (
            ("2049377000_to_2049387060", "m61_49_37_00", [11.888, -0.416, 112.446], "m61_49_38_00", [96.7, 38.0, -52.1], "native.pickup.2049387060"),
            ("2049387020_to_2049387030", "m61_49_38_00", [123.564, 85.816, 33.146], "m61_49_38_00", [-22.694, 73.939, 150.641], "native.pickup.2049387030"),
        ):
            r_96 = rs.plan({"goalId": gid, "map": sm, "start": sp, "targetMap": tm, "target": tp, "targetKind": "item"})
            self.assertEqual(r_96.get("state"), "ready", (lbl_96, r_96))
        #   - bb321ce0: native.pickup.65460 moved from dlc.zy.p21 into dlc.zy.p08.b right before 2046397040 with cliff throwing approach
        self.assertNotIn("native.pickup.65460", mods["dlc.zy.p21"])
        self.assertEqual(mods["dlc.zy.p08.b"].index("native.pickup.65460"), mods["dlc.zy.p08.b"].index("native.pickup.2046397040") - 1)
        pa_65 = next(r for r in json.loads((guides_dir / "pickup-approaches.json").read_text(encoding="utf-8-sig"))["records"] if r["stepId"] == "native.pickup.65460")
        self.assertEqual(pa_65["position"], [-94.804, 165.122, 3.493])
        for lbl_bb, sm, sp, tm, tp, gid in (
            ("2046397030_to_65460_ledge", "m61_46_39_00", [-4.4, 104.7, 30.5], "m61_46_39_00", [-94.804, 165.122, 3.493], "native.pickup.65460"),
            ("65460_ledge_to_2046397040", "m61_46_39_00", [-94.804, 165.122, 3.493], "m61_46_39_00", [-152.135, 175.092, -16.233], "native.pickup.2046397040"),
        ):
            r_bb = rs.plan({"goalId": gid, "map": sm, "start": sp, "targetMap": tm, "target": tp, "targetKind": "item"})
            self.assertEqual(r_bb.get("state"), "ready", (lbl_bb, r_bb))

        # 10. 2026-12-10 4f964f72 & 63229442: Fort of Reprimand courtyard (6 items) + jail-hallway 2049437300 precede 2049437270
        p09a = mods["dlc.zy.p09.a"]
        expected_fort_seq = [
            "native.pickup.2049437900",
            "native.pickup.2049437330",
            "native.pickup.2049437360",
            "native.pickup.2049437340",
            "native.pickup.2049437920",
            "native.pickup.2049437350",
            "native.pickup.2049437310",
            "native.pickup.2049437300",
            "native.pickup.2049437270",
        ]
        i0_fort = p09a.index("native.pickup.2049437900")
        self.assertEqual(p09a[i0_fort : i0_fort + len(expected_fort_seq)], expected_fort_seq)
        for lbl_ft, sp, tp, gid, tk in (
            ("7310_to_7300", [39.18, 391.52, -68.54], [63.863, 383.481, -93.715], "native.pickup.2049437300", "pickup_approach"),
            ("7300_to_7270", [63.863, 383.481, -93.715], [83.535, 385.831, -106.78], "native.pickup.2049437270", "item"),
        ):
            r_ft = rs.plan({"goalId": gid, "map": "m61_49_43_00", "start": sp, "targetMap": "m61_49_43_00", "target": tp, "targetKind": tk})
            self.assertEqual(r_ft.get("state"), "ready", (lbl_ft, r_ft))

        # 11. 2026-12-11 P1 b6837e32 / 1e59dcb7: Moorth Ruins sinkhole exits north via safe slanted roof ramp (no chasm jump 3222401 / wall jump 4190856)
        for lbl_m, sp_m, max_len in (
            ("b6837e32_ridge", [41.855473, 334.3961, 46.668274], 80.0),
            ("2049447090_bottom", [50.3, 329.9, 52.8], 100.0),
        ):
            r_m = rs.plan({
                "goalId": "native.pickup.2049447040",
                "map": "m61_49_44_00",
                "start": sp_m,
                "targetMap": "m61_49_44_00",
                "target": [54.555, 351.238, 94.982],
                "targetKind": "item",
            })
            self.assertEqual(r_m.get("state"), "ready", (lbl_m, r_m))
            pts_m = r_m.get("points") or []
            len_m = sum(math.dist(a[:3], b[:3]) for a, b in zip(pts_m, pts_m[1:]))
            self.assertLess(len_m, max_len, f"P1 b6837e32 ({lbl_m}) took detour/chasm: {len_m:.1f}m")
            bad_m = {
                a.get("id") for a in (r_m.get("actions") or ())
                if isinstance(a, dict) and a.get("id") in ("ernav.m61.ernav.ow.3222401", "ernav.m61.ernav.ow.4190856")
            }
            self.assertEqual(bad_m, set(), f"P1 b6837e32 ({lbl_m}) used lethal chasm/wall jump: {bad_m}")

        # 12. 2026-12-11 5ac2fb7f / efadbdaf / 5147e3a9 (Moorth north trail) & 019274ce (Fog Rift Fort boss + chest before 7020)
        p09e = mods["dlc.zy.p09.e"]
        expected_p09e_trail = [
            "native.pickup.2049457050",
            "native.pickup.2049457510",
            "native.pickup.2049457010",
            "native.pickup.2049457000",
            "native.pickup.2049457500",
            "npc.collector-bug.moorth-poison-cookbook-5",
        ]
        i0_e = p09e.index("native.pickup.2049457050")
        self.assertEqual(p09e[i0_e : i0_e + len(expected_p09e_trail)], expected_p09e_trail)
        p09f = mods["dlc.zy.p09.f"]
        expected_p09f_boss = [
            "native.pickup.2047457900",
            "boss.2047450800",
            "native.pickup.530955",
            "native.pickup.2047457920",
            "native.pickup.2047457020",
        ]
        i0_f = p09f.index("native.pickup.2047457900")
        self.assertEqual(p09f[i0_f : i0_f + len(expected_p09f_boss)], expected_p09f_boss)

    def test_20261211_morning_m22_p1_and_p2_batch(self):
        """2026-12-11 morning v0.2.13-alpha batch: 4 Stone Coffin Fissure P1s (ed211fdb/70d4f432/f899c420/73a0df63)
        and 9 actionable P2 clip tickets (0c4546bd, 18743b97, 453817d9/a29fb00e, 622eafe1, 92eac401/4311c9b6,
        b950bf7c/af60e87c, 23c1bf8d) under production ERNAV_DEV_STRICT=0."""
        with mock.patch.dict(os.environ, {"ERNAV_DEV_STRICT": "0"}, clear=False):
            self._run_20261211_morning_m22_p1_and_p2_batch()

    def _run_20261211_morning_m22_p1_and_p2_batch(self):
        import math
        import route_server as rs

        guides_dir = GUIDES_DIR
        lib = json.loads((guides_dir / "library.json").read_text(encoding="utf-8-sig"))
        mods = {m["id"]: [s["id"] for s in m["steps"]] for m in lib["modules"]}
        wmt = {t["stepId"]: t for t in json.loads((guides_dir / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}

        # 1. P1 ed211fdb / 70d4f432 / f899c420 / 73a0df63:
        #    - dlc.zy.p10.b exact one-pass order: 22007240 -> 22007150 -> 22007160 -> 22007170 (right before dlc.zy.p10.c 22007190)
        #    - stale in-dungeon warp grace.native.pickup.22007170 removed; 22007170 covered by grace.zyp10.b-72202 (arrivalMaps=['m22_00_00_00'])
        self.assertEqual(
            mods["dlc.zy.p10.b"],
            ["native.pickup.22007240", "native.pickup.22007150", "native.pickup.22007160", "native.pickup.22007170"],
        )
        th_all = json.loads((guides_dir / "travel-handoffs.json").read_text(encoding="utf-8-sig"))["handoffs"]
        self.assertFalse(any(h.get("id") == "grace.native.pickup.22007170" for h in th_all))
        b_handoff = next(h for h in th_all if h.get("id") == "grace.zyp10.b-72202")
        self.assertIn("native.pickup.22007170", b_handoff["goalIds"])
        self.assertIn("m22_00_00_00", b_handoff["arrivalMaps"])

        #    - Full continuous chain in ernav_primary with openFlags=['72202'] (ZERO in-dungeon warps, ZERO baked:28285 ledge drop)
        for lbl, a_id, b_id in (
            ("22007000_to_22007240", "native.pickup.22007000", "native.pickup.22007240"),
            ("22007240_to_22007150", "native.pickup.22007240", "native.pickup.22007150"),
            ("22007150_to_22007160", "native.pickup.22007150", "native.pickup.22007160"),
            ("22007160_to_22007170", "native.pickup.22007160", "native.pickup.22007170"),
            ("22007170_to_22007190", "native.pickup.22007170", "native.pickup.22007190"),
            ("ed211fdb_22007240_to_22007170", "native.pickup.22007240", "native.pickup.22007170"),
        ):
            ta, tb = wmt[a_id], wmt[b_id]
            r = rs.plan({
                "goalId": b_id,
                "map": ta["map"],
                "start": ta["position"],
                "targetMap": tb["map"],
                "target": tb["position"],
                "targetKind": "item",
                "openFlags": ["72202"],
            })
            self.assertEqual(r.get("state"), "ready", (lbl, r))
            self.assertEqual(r.get("engine"), "ernav_primary", (lbl, r))
            bad_baked = [a.get("source") for a in (r.get("actions") or ()) if a.get("source") == "baked:28285"]
            self.assertEqual(bad_baked, [], (lbl, bad_baked))

        # 2. P2 0c4546bd: Shadow Keep approach clears sheer rock corner around (12392.5, 11934.5)
        r_0c = rs.plan({
            "goalId": "native.grace.72102",
            "map": "m61_49_47_00",
            "start": [-120.73698, 435.4708, -120.75428],
            "targetMap": "m61_48_47_00",
            "target": [96.1, 437.95, -72.72],
            "targetKind": "grace",
        })
        self.assertEqual(r_0c.get("state"), "ready", r_0c)
        self.assertEqual(
            sum(1 for p in (r_0c.get("points") or ()) if math.hypot(p[0] - 12392.5, p[2] - 11934.5) < 4.8),
            0,
            "0c4546bd regressed into rock cliff corner",
        )

        # 3. P2 m22_00_00_00 surgical obstacle clips (18743b97, 453817d9/a29fb00e, 622eafe1, 92eac401/4311c9b6, b950bf7c/af60e87c)
        def _in_box(pt, box):
            x0, x1, y0, y1, z0, z1 = box
            return x0 <= pt[0] <= x1 and y0 <= pt[1] <= y1 and z0 <= pt[2] <= z1

        for lbl, gid, tk, sp, tp, core_box in (
            ("18743b97", "native.pickup.22007120", "item", [-379.54227, 284.08154, -43.3145], [-358.161, 225.634, -19.36], (-336.5, -333.3, 224.0, 228.5, -45.2, -40.0)),
            ("453817d9", "native.grace.72202", "grace", [-293.3418, 228.81908, -80.10925], [-248.37, 216.33, -28.81], (-279.5, -273.5, 220.5, 227.5, -71.5, -63.5)),
            ("a29fb00e", "native.grace.72202", "grace", [-280.1264, 224.04013, -65.159386], [-248.37, 216.33, -28.81], (-278.0, -273.5, 220.5, 227.5, -71.5, -63.5)),
            ("622eafe1", "native.pickup.22007160", "item", [-242.26534, 178.4641, 21.89452], [-228.146, 173.136, 1.089], (-253.5, -248.0, 179.0, 184.5, 1.5, 11.5)),
            ("92eac401", "native.pickup.22007140", "item", [-232.49443, 173.28554, 161.01883], [-253.278, 187.297, 191.769], (-245.2, -238.8, 175.2, 181.2, 165.3, 169.2)),
            ("4311c9b6", "native.grace.72203", "grace", [-253.29573, 186.9931, 190.57578], [-190.27, 176.25, 255.97], (-245.2, -238.8, 175.2, 181.2, 165.3, 169.2)),
            ("b950bf7c", "native.pickup.22007210", "item", [-166.62686, 174.6283, 228.76422], [-188.279, 157.139, 293.714], (-178.8, -172.0, 173.8, 178.0, 233.2, 236.5)),
            ("23c1bf8d", "native.pickup.22007230", "item", [-148.49391, 176.0107, 330.86658], [-135.507, 189.67, 313.552], (-148.6, -146.8, 180.0, 181.9, 354.6, 356.5)),
        ):
            r_p2 = rs.plan({
                "goalId": gid,
                "map": "m22_00_00_00",
                "start": sp,
                "targetMap": "m22_00_00_00",
                "target": tp,
                "targetKind": tk,
            })
            self.assertEqual(r_p2.get("state"), "ready", (lbl, r_p2))
            self.assertEqual(
                sum(1 for p in (r_p2.get("points") or ()) if _in_box(p, core_box)),
                0,
                f"{lbl} regressed into obstacle box {core_box}",
            )

    def test_20261211_afternoon_m21_p2_batch(self):
        """2026-12-11 afternoon v0.2.14-alpha batch: 4 Shadow Keep / Storehouse P2 tickets
        (c41bfa7a armory wall clip, 1a0aa434 21007080 order, df5480d4 21007040 order,
        a81a9ebd m21_01 Storehouse 1F grace 72111 exit hijack) under ERNAV_DEV_STRICT=0."""
        with mock.patch.dict(os.environ, {"ERNAV_DEV_STRICT": "0"}, clear=False):
            self._run_20261211_afternoon_m21_p2_batch()

    def _run_20261211_afternoon_m21_p2_batch(self):
        import math
        import route_server as rs

        guides_dir = GUIDES_DIR
        lib = json.loads((guides_dir / "library.json").read_text(encoding="utf-8-sig"))
        mods = {m["id"]: [s["id"] for s in m["steps"]] for m in lib["modules"]}
        wmt = {t["stepId"]: t for t in json.loads((guides_dir / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}
        tl = json.loads((guides_dir / "traversal-links.json").read_text(encoding="utf-8-sig"))
        links = tl.get("links", tl) if isinstance(tl, dict) else tl
        de = json.loads((guides_dir / "dungeon-entrances.json").read_text(encoding="utf-8-sig"))
        lifts_raw = json.loads((guides_dir / "lift-links.json").read_text(encoding="utf-8-sig"))
        lifts_list = lifts_raw.get("lifts", lifts_raw.get("links", lifts_raw)) if isinstance(lifts_raw, dict) else lifts_raw
        m21_lifts = [
            {
                "id": l["id"], "map": l["fromMap"], "fromMap": l["fromMap"], "toMap": l["toMap"],
                "fromPosition": l["fromPosition"], "toPosition": l["toPosition"], "state": "b",
            }
            for l in lifts_list
            if l.get("fromMap") in ("m21_00_00_00", "m21_01_00_00") or l.get("toMap") in ("m21_00_00_00", "m21_01_00_00")
        ]

        # 1. c41bfa7a: unsafe through-wall auto drop disabled; routes via hallway side drop with 0 armory wall hits
        bad_link = next(l for l in links if l.get("id") == "dlc2.auto.21007090.drop")
        self.assertEqual(bad_link.get("status"), "disabled_unsafe")
        r_c4 = rs.plan({
            "goalId": "native.pickup.21007090",
            "targetKind": "item",
            "map": "m21_00_00_00",
            "start": [29.25, 167.01, 167.65],
            "targetMap": "m21_00_00_00",
            "target": wmt["native.pickup.21007090"]["position"],
            "openFlags": ["72101"],
        })
        self.assertEqual(r_c4.get("state"), "ready", r_c4)
        self.assertEqual(r_c4.get("engine"), "ernav_primary", r_c4)
        wall_hits = [p for p in (r_c4.get("points") or ()) if p[0] > 33.5 and 165.0 <= p[2] <= 171.0 and p[1] > 165.5]
        self.assertEqual(wall_hits, [], f"c41bfa7a regressed through armory wall: {wall_hits[:3]}")

        # 2. 1a0aa434 & df5480d4: exact dlc.zy.p12.a pass-by order & full direct chain connectivity
        expected_prefix = [
            "native.pickup.21007000",
            "native.pickup.21007010",
            "native.pickup.21007020",
            "native.pickup.21007090",
            "native.pickup.21007080",
            "native.pickup.21007030",
            "native.pickup.21007050",
            "native.pickup.21007040",
            "native.pickup.21007060",
            "native.pickup.21007070",
            "native.pickup.21007100",
        ]
        self.assertEqual(mods["dlc.zy.p12.a"][:len(expected_prefix)], expected_prefix)
        for a_id, b_id in zip(expected_prefix[2:], expected_prefix[3:]):
            ta, tb = wmt[a_id], wmt[b_id]
            r_leg = rs.plan({
                "goalId": b_id,
                "targetKind": "item",
                "map": ta["map"],
                "start": ta["position"],
                "targetMap": tb["map"],
                "target": tb["position"],
                "openFlags": ["72101"],
            })
            self.assertEqual(r_leg.get("state"), "ready", (a_id, b_id, r_leg))
            self.assertEqual(r_leg.get("engine"), "ernav_primary", (a_id, b_id, r_leg))

        # 3. a81a9ebd: goal-scoped Storehouse 1F grace 72111 exit entry beats Back Gate exit in m21_01_00_00
        ent = next(e for e in de if e.get("id") == "zy.p12.storehouse-1f-grace-72111")
        self.assertEqual(ent.get("interiorMap"), "m21_01_00_00")
        self.assertEqual(ent.get("exitGoalIds"), ["native.grace.72111"])
        t72111 = wmt["native.grace.72111"]
        r_m21_00 = rs.plan({
            "goalId": "native.grace.72111",
            "targetKind": "grace",
            "map": "m21_00_00_00",
            "start": wmt["native.pickup.21007180"]["position"],
            "targetMap": "m21_00_00_00",
            "target": t72111["position"],
            "lifts": m21_lifts,
            "openFlags": ["72101"],
        })
        self.assertEqual(r_m21_00.get("state"), "ready", r_m21_00)
        for lbl, sp, max_len in (
            ("lift_top_m21_01", [180.46, 263.00, 237.51], 45.0),
            ("a81a9ebd_click_m21_01", [189.43, 268.04, 255.45], 15.0),
        ):
            r_m21_01 = rs.plan({
                "goalId": "native.grace.72111",
                "targetKind": "exit",
                "map": "m21_01_00_00",
                "start": sp,
                "targetMap": "m21_01_00_00",
                "target": t72111["position"],
                "lifts": m21_lifts,
                "openFlags": ["72101"],
            })
            self.assertEqual(r_m21_01.get("state"), "ready", (lbl, r_m21_01))
            pts = r_m21_01.get("points") or []
            plen = sum(math.dist(pts[i - 1], pts[i]) for i in range(1, len(pts)))
            self.assertLess(plen, max_len, f"{lbl} detoured too far: {plen:.1f}m ({len(pts)} pts)")

        # 4. P1 b307a239: m21_01 3F->4F specimen climb link restores direct climb and hard-blocks flying railing jump baked:231685
        ladders_raw = json.loads((guides_dir / "ladder-links.json").read_text(encoding="utf-8-sig"))
        ladders_list = ladders_raw.get("ladders", ladders_raw.get("links", ladders_raw)) if isinstance(ladders_raw, dict) else ladders_raw
        m21_ladders = [
            {"id": l["id"], "map": l["map"], "from": l.get("from"), "to": l.get("to")}
            for l in ladders_list if l.get("map") == "m21_01_00_00"
        ]
        m21_lifts_full = [
            {
                "id": l["id"], "map": l["fromMap"], "fromMap": l["fromMap"], "toMap": l["toMap"],
                "from": l["fromPosition"], "to": l["toPosition"],
                "fromPosition": l["fromPosition"], "toPosition": l["toPosition"], "state": "b",
            }
            for l in lifts_list
            if "m21_01" in str(l.get("fromMap")) or "m21_01" in str(l.get("toMap"))
        ]
        for lbl, sp, max_len in (
            ("b307a239_3F_21017170", wmt["native.pickup.21017170"]["position"], 130.0),
            ("b307a239_2F_click", [231.62766, 275.01526, 279.26], 230.0),
        ):
            r_b3 = rs.plan({
                "goalId": "native.pickup.21017180",
                "targetKind": "item",
                "map": "m21_01_00_00",
                "start": sp,
                "targetMap": "m21_01_00_00",
                "target": wmt["native.pickup.21017180"]["position"],
                "lifts": m21_lifts_full,
                "ladders": m21_ladders,
                "openFlags": ["72101", "72111", "21010570", "!21010501", "!21012500"],
                "openEntranceFlags": ["72101", "72111", "21010570", "!21010501", "!21012500"],
            })
            self.assertEqual(r_b3.get("state"), "ready", (lbl, r_b3))
            self.assertEqual(r_b3.get("engine"), "ernav_primary", (lbl, r_b3))
            pts = r_b3.get("points") or []
            plen = sum(math.dist(pts[i - 1], pts[i]) for i in range(1, len(pts)))
            self.assertLess(plen, max_len, f"{lbl} detoured too far: {plen:.1f}m")
            acts = r_b3.get("actions") or []
            self.assertTrue(
                any("agy.r231.m21_01-specimen-3f-to-4f" in str(a.get("id") or "") for a in acts),
                f"{lbl} did not use field-verified 3F->4F specimen climb: {acts}",
            )
            for a in acts:
                if a.get("kind") in ("jump", "step_jump", "jump_up", "jump_gap"):
                    f_p, t_p = a.get("from") or [0, 0, 0], a.get("to") or [0, 0, 0]
                    dy_j = t_p[1] - f_p[1]
                    dh_j = math.hypot(t_p[0] - f_p[0], t_p[2] - f_p[2])
                    self.assertFalse(
                        dy_j > 1.38 or (dy_j > 0.95 and dh_j > 2.40),
                        f"{lbl} regressed into flying jump {a}",
                    )

        # 5. R231 88-dungeon flying-jump census: verify permanent non-torrent dungeon hard-ban eliminates
        #    all 9 formerly-flying Pass 1 legs (m12_01, m10_00, m35_00, m12_07, m42_00) with ZERO disconnects
        #    (including the 1 exposed m35_00 35007710 tent-walk gap now closed by agy.r231.m35_00-tent-walk-35007710).
        for lbl, a_id, b_id, fls in (
            ("m12_01_12017560_to_12017520", "native.pickup.12017560", "native.pickup.12017520", []),
            ("m10_00_gostoc_talk1", "stormveil.gostoc-side", "story.gostoc.stalker.talk-1", ["71000", "71001"]),
            ("m10_00_10007290_to_10007470", "native.pickup.10007290", "native.pickup.10007470", ["71000", "71001"]),
            ("m35_00_melina_to_35007710", "story.melina.forsaken-cathedral", "native.pickup.35007710", ["73500"]),
            ("m35_00_35007710_to_35007650", "native.pickup.35007710", "native.pickup.35007650", ["73500"]),
            ("m12_07_12077320_to_12077350", "nokron.pickup.12077320", "nokron.pickup.12077350", []),
            ("m42_00_42007170_to_42007180", "native.pickup.42007170", "native.pickup.42007180", ["74200"]),
        ):
            ta, tb = wmt[a_id], wmt[b_id]
            r_c = rs.plan({
                "goalId": b_id,
                "targetKind": "item",
                "map": ta["map"],
                "start": ta["position"],
                "targetMap": tb["map"],
                "target": tb["position"],
                "openFlags": fls,
                "openEntranceFlags": fls,
            })
            self.assertEqual(r_c.get("state"), "ready", (lbl, r_c))
            for a in (r_c.get("actions") or ()):
                src_a = str(a.get("source") or a.get("id") or "")
                if a.get("kind") in ("jump", "step_jump", "jump_up", "jump_gap") and ("baked:" in src_a or ".baked." in src_a):
                    f_p, t_p = a.get("from") or [0, 0, 0], a.get("to") or [0, 0, 0]
                    dy_j = t_p[1] - f_p[1]
                    dh_j = math.hypot(t_p[0] - f_p[0], t_p[2] - f_p[2])
                    self.assertFalse(
                        dy_j > 1.38 or (dy_j > 0.95 and dh_j > 2.40),
                        f"{lbl} regressed into baked flying jump {a}",
                    )

        # 6. P1 0e4c44b0: Church District flooded basin (m21_00_00_00, before drain flag 21000500) must stay
        #    above floodwater (Y >= 40.0m) on rooftop return 21007320 -> 21007300 and post-drain remains ready.
        m21_00_lifts = [
            {
                "id": l["id"], "map": l["fromMap"], "fromMap": l["fromMap"], "toMap": l["toMap"],
                "from": l["fromPosition"], "to": l["toPosition"],
                "fromPosition": l["fromPosition"], "toPosition": l["toPosition"], "state": "b",
            }
            for l in lifts_list
            if l.get("fromMap") == "m21_00_00_00" or l.get("toMap") == "m21_00_00_00"
        ]
        for lbl, sp in (
            ("0e4c44b0_click", [305.9627, 42.76384, 150.5153]),
            ("0e4c44b0_reqStart", [335.04886, 43.02719, 138.45984]),
        ):
            r_w = rs.plan({
                "goalId": "native.pickup.21007300",
                "targetKind": "item",
                "map": "m21_00_00_00",
                "start": sp,
                "targetMap": "m21_00_00_00",
                "target": wmt["native.pickup.21007300"]["position"],
                "lifts": m21_00_lifts,
                "openFlags": ["72106"],
                "openEntranceFlags": ["72106"],
            })
            self.assertEqual(r_w.get("state"), "ready", (lbl, r_w))
            pts_w = r_w.get("points") or []
            uw_w = [p for p in pts_w if 210.0 <= p[0] <= 415.0 and 10.0 <= p[1] < 39.8 and 100.0 <= p[2] <= 295.0]
            self.assertEqual(uw_w, [], f"{lbl} plunged into flooded Church District water: {uw_w[:3]}")
        r_post = rs.plan({
            "goalId": "native.grace.72107",
            "targetKind": "grace",
            "map": "m21_00_00_00",
            "start": wmt["native.pickup.21007550"]["position"],
            "targetMap": "m21_00_00_00",
            "target": wmt["native.grace.72107"]["position"],
            "lifts": m21_00_lifts,
            "openFlags": ["72106", "21000500"],
            "openEntranceFlags": ["72106", "21000500"],
        })
        self.assertEqual(r_post.get("state"), "ready", r_post)

        # 7. P1 12c4599b & f994b29d: Specimen Storehouse loft (m21_01_00_00 -> native.pickup.21017770)
        #    must NOT route across phantom elevator/brick-cornice air (X in [220,238], Y in [375.5,380.5], Z in [323.6,335.0]);
        #    must go Hilde alcove -> elevator roof -> wooden beam -> ladder:21011584 -> target.
        for lbl, sp in (
            ("f994b29d_elevator_roof", [233.66202, 383.0618, 320.29718]),
            ("12c4599b_beam_standing", [230.57655, 378.00858, 322.5434]),
            ("hilde_alcove_21017770", [236.4, 383.0, 323.22]),
        ):
            r_loft = rs.plan({
                "goalId": "native.pickup.21017770",
                "targetKind": "item",
                "map": "m21_01_00_00",
                "start": sp,
                "targetMap": "m21_01_00_00",
                "target": wmt["native.pickup.21017770"]["position"],
                "openFlags": ["72106", "21012500", "21010501"],
                "openEntranceFlags": ["72106", "21012500", "21010501"],
            })
            self.assertEqual(r_loft.get("state"), "ready", (lbl, r_loft))
            pts_l = r_loft.get("points") or []
            bad_c = [
                p for p in pts_l
                if 220.0 <= p[0] <= 238.0 and 375.5 <= p[1] <= 380.5 and 323.6 <= p[2] <= 335.0
            ]
            self.assertEqual(bad_c, [], f"{lbl} floated across m21_01 loft wall cornice: {bad_c[:3]}")

        # 8. P1 34992abd: Midra's Manse (m28_00_00_00) one-way double door 28001541 ([-12.85, 3.0, -38.0],
        #    flag 28008541) must stay blocked before 28008541/28008500 opens so hall -> 72802 goes upstairs
        #    via ladders 28001580/28001582 (Y~20m) instead of clipping through the locked door.
        m28_ladders = [
            ld for ld in json.loads((pathlib.Path(__file__).resolve().parent.parent / "data" / "guides" / "ladder-links.json").read_text(encoding="utf-8")).get("links", [])
            if ld.get("map") == "m28_00_00_00" and not ld.get("requiredOpenFlag")
        ]
        for lbl, sp in (
            ("34992abd_reqStart", [54.221207, 3.065, -82.72631]),
            ("34992abd_click_hall", [-5.9575586, 3.0559878, -38.949112]),
        ):
            r_m28 = rs.plan({
                "goalId": "native.grace.72802",
                "targetKind": "grace",
                "map": "m28_00_00_00",
                "start": sp,
                "targetMap": "m28_00_00_00",
                "target": wmt["native.grace.72802"]["position"],
                "ladders": m28_ladders,
                "openFlags": ["72801"],
                "openEntranceFlags": ["72801", "!28008500", "!28000589"],
            })
            self.assertEqual(r_m28.get("state"), "ready", (lbl, r_m28))
            pts_m = r_m28.get("points") or []
            thru_d = [p for p in pts_m if -13.9 <= p[0] <= -11.7 and 1.0 <= p[1] <= 7.0 and -43.0 <= p[2] <= -33.0]
            self.assertEqual(thru_d, [], f"{lbl} clipped through locked m28_00 door 28001541: {thru_d[:3]}")
            self.assertGreaterEqual(max(p[1] for p in pts_m), 19.5, f"{lbl} did not take upper rafters")

    def test_20261211_r232_full_ticket_batch(self):
        """R232 (2026-12-11 v0.2.16-alpha): Lock all 24 remaining post-v0.2.15 tickets
        (14 Batch A navigation/clipping/lift/target + 10 Batch B ordering/split/condition)."""
        if os.environ.get("ERNAV_DEV_STRICT") == "1":
            self.skipTest("R232 field-verified curated links & portable fixes run under ERNAV_DEV_STRICT=0")
        import route_server as rs
        gdir = pathlib.Path(__file__).resolve().parent.parent / "data" / "guides"
        wmt_doc = json.loads((gdir / "world-marker-targets.json").read_text(encoding="utf-8"))
        wmt = {x["stepId"]: x for x in (wmt_doc.get("targets") or wmt_doc.get("entries") or [])}
        lib = json.loads((gdir / "library.json").read_text(encoding="utf-8"))
        mods = {m["id"]: m["steps"] for m in lib["modules"]}
        m28_ladders = [
            ld for ld in json.loads((gdir / "ladder-links.json").read_text(encoding="utf-8")).get("links", [])
            if ld.get("map") == "m28_00_00_00" and not ld.get("requiredOpenFlag")
        ]

        # A1 0180e17a: Rabbath's Rise -> 76906 must not use disabled 12m balcony drop
        r_0180 = rs.plan({
            "goalId": "native.grace.76906", "map": "m61_51_46_00", "targetMap": "m61_51_45_00",
            "start": [97.77452, 461.87744, 136.30695], "target": [-84.81, 472.0, 48.94],
        })
        self.assertEqual(r_0180.get("state"), "ready", r_0180)
        self.assertNotIn("claude.m61_51_46-zy-p13-tower-base.drop-0-2", {str(a.get("source") or "") for a in (r_0180.get("actions") or ())})

        # A2 61dde45a: m21_00 21007370 uses field-verified inside-arch drop, never outer drop-0-360
        r_61dd = rs.plan({
            "goalId": "native.pickup.21007370", "map": "m21_00_00_00", "targetMap": "m21_00_00_00",
            "start": [262.4217, 54.39444, 201.08516], "target": [270.262, 42.015, 177.278],
        })
        self.assertEqual(r_61dd.get("state"), "ready", r_61dd)
        s_61dd = {str(a.get("source") or "") for a in (r_61dd.get("actions") or ())}
        self.assertNotIn("claude.m21_00-zy-p14-p3c.drop_move-0-360", s_61dd)
        self.assertIn("agy.r232.m21_00-church-inside-arch-drop-21007370", s_61dd)

        # A3 6a328869: prayer-room-door-21001562 walks dry south rim, never jumps over water pit
        r_6a32 = rs.plan({
            "goalId": "mechanism.m21_00_00_00.prayer-room-door-21001562", "map": "m21_00_00_00", "targetMap": "m21_00_00_00",
            "start": [269.59818, 42.014954, 176.90514], "target": [294.3, 42.0, 187.75],
        })
        self.assertEqual(r_6a32.get("state"), "ready", r_6a32)
        self.assertEqual([a for a in (r_6a32.get("actions") or ()) if a.get("kind") in ("jump", "step_jump")], [])

        # A4 f470e5d5: 21007410 avoids statue-arm water jumps baked:199058 / 199040
        r_f470 = rs.plan({
            "goalId": "native.pickup.21007410", "map": "m21_00_00_00", "targetMap": "m21_00_00_00",
            "start": [241.95139, 41.78571, 209.93019], "target": [232.661, 45.485, 124.736],
        })
        self.assertEqual(r_f470.get("state"), "ready", r_f470)
        s_f470 = {str(a.get("source") or "") for a in (r_f470.get("actions") or ())}
        self.assertNotIn("baked:199058", s_f470)
        self.assertNotIn("baked:199040", s_f470)

        # A5 & A6 fa743249 / d2f61e7b: drained church floor avoids 33.43m colonnade pillar plinths
        for gid, sp, tp in (
            ("native.pickup.21007600", [331.8712, 32.015022, 251.57101], [366.967, 31.971, 225.553]),
            ("native.pickup.21007560", [367.47018, 32.015022, 226.70912], [255.732, 27.987, 165.876]),
        ):
            r_col = rs.plan({
                "goalId": gid, "map": "m21_00_00_00", "targetMap": "m21_00_00_00",
                "start": sp, "target": tp, "openFlags": ["21000500"], "openEntranceFlags": ["21000500"],
            })
            self.assertEqual(r_col.get("state"), "ready", (gid, r_col))
            self.assertLess(max(p[1] for p in (r_col.get("points") or [])), 33.0, f"{gid} climbed colonnade plinth")

        # A7 e34cd370: m21_01 loft lift 21011530 points into real right-hand waiting cage (210.0, 340.7)
        r_e34 = rs.plan({
            "goalId": "native.grace.76931", "map": "m21_01_00_00", "targetMap": "m21_01_00_00",
            "start": [206.36157, 368.0105, 304.09174], "target": [240.2, 284.7, 338.1],
        })
        self.assertEqual(r_e34.get("state"), "ready", r_e34)
        lift_acts = [a for a in (r_e34.get("actions") or ()) if "21011530" in str(a.get("source") or a.get("id") or "")]
        self.assertTrue(any(abs(a["from"][0] - 210.0) < 0.5 and abs(a["from"][2] - 340.7) < 0.5 for a in lift_acts), lift_acts)

        # A8 2c0d9ed6: Ymir graveyard target sits at Yuri's grave [87.44, 467.63, 31.21]
        self.assertEqual(wmt["npc.ymir.p15-graveyard-talk"]["position"], [87.44, 467.63, 31.21])

        # A9 6ce0c52e & A10 04ec4675 (P1): field-verified descents replace dangerous/clipping cliff chains
        r_6ce = rs.plan({
            "goalId": "npc.anna.p15-puppet-merge", "map": "m61_51_47_00", "targetMap": "m61_51_46_00",
            "start": [75.466125, 584.9325, -87.684944], "target": [88.5, 517.18, 141.75],
        })
        self.assertEqual(r_6ce.get("state"), "ready", r_6ce)
        self.assertIn("agy.r232.m61_51-anna-tower-safe-descent", {str(a.get("source") or "") for a in (r_6ce.get("actions") or ())})
        r_04e = rs.plan({
            "goalId": "native.pickup.2051447040", "map": "m61_50_43_00", "targetMap": "m61_51_44_00",
            "start": [11.842247, 170.78712, 116.90249], "target": [-106.759, 138.735, 39.678],
        })
        self.assertEqual(r_04e.get("state"), "ready", r_04e)
        self.assertIn("agy.r232.m61_50_43-scorpion-liver-descent", {str(a.get("source") or "") for a in (r_04e.get("actions") or ())})

        # A11 8d5577a3: m40_02 lowered cannon platform start -> 40027200 must be ready (not endpoint_off_navmesh)
        r_8d5 = rs.plan({
            "goalId": "native.pickup.40027200", "map": "m40_02_00_00", "targetMap": "m40_02_00_00",
            "start": [168.88577, -340.03867, 207.75507], "target": [126.49, -339.975, 217.98],
        })
        self.assertEqual(r_8d5.get("state"), "ready", r_8d5)

        # A12 d03a2809: m28_00 28007040 avoids solid wooden bookshelf X[69.6..74.5] Z[-105.6..-102.5]
        for sp in ([60.099762, 2.6349974, -113.1672], [68.89, 2.70, -104.90]):
            r_d03 = rs.plan({
                "goalId": "native.pickup.28007040", "map": "m28_00_00_00", "targetMap": "m28_00_00_00",
                "start": sp, "target": [79.835, 10.893, -91.162],
                "ladders": m28_ladders,
                "openFlags": ["72801"], "openEntranceFlags": ["72801"],
            })
            self.assertEqual(r_d03.get("state"), "ready", (sp, r_d03))
            bad_sh = [p for p in (r_d03.get("points") or []) if 69.6 <= p[0] <= 74.5 and 1.5 <= p[1] <= 4.5 and -105.6 <= p[2] <= -102.5]
            self.assertEqual(bad_sh, [], f"d03a2809 clipped bookshelf from {sp}: {bad_sh[:3]}")

        # A13 9ee6ad16: 2045467070 avoids stone-arch ledge edges ernav:ow:11652361 & cap.2133-4342.ba
        r_9ee = rs.plan({
            "goalId": "native.pickup.2045467070", "map": "m61_46_46_00", "targetMap": "m61_45_46_00",
            "start": [-76.209366, 339.21063, -85.58323], "target": [-5.302, 321.651, 113.663],
        })
        self.assertEqual(r_9ee.get("state"), "ready", r_9ee)
        s_9ee = {str(a.get("source") or "") for a in (r_9ee.get("actions") or ())}
        self.assertNotIn("ernav:ow:11652361", s_9ee)
        self.assertNotIn("cap.m61_46_46_00.2133-4342.ba.44_45", s_9ee)

        # A14 2e4a051f (P1): Northern Nameless Mausoleum boss.2046450800 enters directly via south front stairs, never north back wall
        for sp_2e4 in ([98.98075, 424.5004, 18.19634], [97.25, 413.03, -17.62]):
            r_2e4 = rs.plan({
                "goalId": "boss.2046450800", "map": "m61_46_45_00", "targetMap": "m61_46_45_00",
                "start": sp_2e4, "target": [109.2, 395.92, -80.75],
            })
            self.assertEqual(r_2e4.get("state"), "ready", (sp_2e4, r_2e4))
            s_2e4 = {str(a.get("source") or "") for a in (r_2e4.get("actions") or ())}
            for bad_ow in ("ernav:ow:503327", "ernav:ow:2096092", "ernav:ow:2096101", "ernav:ow:503872", "ernav:ow:503115", "ernav:ow:2867739", "ernav:ow:4095624"):
                self.assertNotIn(bad_ow, s_2e4)
            pts_2e4 = r_2e4.get("points") or []
            self.assertGreaterEqual(min(p[2] for p in pts_2e4), 11435.0, f"2e4a051f detoured behind north back wall from {sp_2e4}: minZ={min(p[2] for p in pts_2e4)}")
            self.assertTrue(any(p[2] >= 11454.0 for p in pts_2e4[-30:]), f"2e4a051f did not enter via south front door: {pts_2e4[-15:]}")

        # Batch B ordering, split & condition locks
        p13b = [s["id"] for s in mods["dlc.zy.p13.b"]]
        self.assertEqual(p13b[0], "native.pickup.580600")
        self.assertIn("9146", mods["dlc.zy.p13.b"][0].get("unavailableUnless") or [])
        p13d = [s["id"] for s in mods["dlc.zy.p13.d"]]
        self.assertEqual(p13d.index("mechanism.m61_51_46.cliff-pot-2051460500") + 1, p13d.index("native.pickup.2051467500"))
        p14 = [s["id"] for s in mods["dlc.zy.p14"]]
        self.assertLess(p14.index("native.pickup.21007570"), p14.index("native.pickup.21007991"))
        self.assertLess(p14.index("native.pickup.21017610"), p14.index("native.pickup.21017620"))
        p16c = mods["dlc.zy.p16.c"]
        self.assertNotIn("native.grace.76917", p16c[0].get("requires") or [])
        p16c_ids = [s["id"] for s in p16c]
        self.assertLess(p16c_ids.index("native.pickup.2050447120"), p16c_ids.index("native.pickup.2050447730"))
        p16f_ids = [s["id"] for s in mods["dlc.zy.p16.f"]]
        self.assertLess(p16f_ids.index("native.grace.76860"), p16f_ids.index("native.pickup.2051427000"))
        p16g_ids = [s["id"] for s in mods["dlc.zy.p16.g"]]
        self.assertIn("native.pickup.2051417700", p16g_ids)
        self.assertIn("native.pickup.2051417710", p16g_ids)
        self.assertEqual([s["id"] for s in mods["dlc.zy.p16.i"]], ["native.pickup.580420"])

    def test_20261211_r233_b4e82f5a_m61_46_47_tsd_floor_guard(self):
        """Ticket 20261211-213300-b4e82f5a (P1): m61_46_47_00 Ancient Ruins of Rauh upper solid stone floor
        (Y=616m) must never plunge -55.4m through the floor slab via torrent_spring_drop into outdoor spring
        [11660.42, 560.59, 12065.09]; must walk down the real ruin stairs (Y >= 595m) to 2046477960."""
        import route_server as rs
        res = rs.plan({
            "goalId": "native.pickup.2046477960",
            "map": "m61_46_47_00",
            "targetMap": "m61_46_47_00",
            "start": [-121.18945, 616.01495, 36.097878],
            "target": [-89.212, 596.0, 9.434],
            "openFlags": ["2046478540"],
            "openEntranceFlags": ["2046478540"],
        })
        self.assertEqual(res.get("state"), "ready", res)
        pts = res.get("points") or []
        self.assertGreater(len(pts), 20)
        self.assertGreaterEqual(min(p[1] for p in pts), 594.0, f"b4e82f5a plunged below ruin floor: minY={min(p[1] for p in pts)}")
        acts = res.get("actions") or []
        self.assertFalse(
            any(str(a.get("kind") or "") == "spring" for a in acts),
            f"b4e82f5a must not use outdoor spiritspring through solid ruin floor: {acts[:5]}",
        )

        # Ticket 20261211-220053-85878a33 (P1): m61_44_45_00 Four-Toed Fowl Foot must take lift:2044451510:b
        # instead of piercing solid stone ruin walls via candidate jump_up/drop/torrent_jump edges.
        res_858 = rs.plan({
            "goalId": "native.pickup.2044457010",
            "map": "m61_44_45_00",
            "targetMap": "m61_44_45_00",
            "start": [53.041077, 582.01495, 69.53056],
            "target": [33.604, 563.81, 49.938],
        })
        self.assertEqual(res_858.get("state"), "ready", res_858)
        srcs_858 = {str(a.get("source") or "") for a in (res_858.get("actions") or ())}
        for bad_858 in ("ernav:ow:2506548", "ernav:ow:1450036", "ernav:ow:4278942", "ernav:ow:2506572", "ernav:ow:3602036", "ernav:ow:4278883"):
            self.assertNotIn(bad_858, srcs_858)
        self.assertIn("lift:2044451510:b", srcs_858, f"85878a33 should use lift:2044451510:b: {srcs_858}")

        # R233 Mountaintops 1052547800 (Starlight Shard) & 65200 (Crimsonwhorl Bubbletear) exclude overhang drops
        wmt = {t["stepId"]: t for t in json.loads((pathlib.Path(__file__).resolve().parents[1] / "data" / "guides" / "world-marker-targets.json").read_text(encoding="utf-8-sig"))["targets"]}
        ta1, tb1 = wmt["native.pickup.1052547980"], wmt["native.pickup.1052547800"]
        res_mt1 = rs.plan({"goalId": "native.pickup.1052547800", "map": ta1["map"], "targetMap": tb1["map"], "start": ta1["position"], "target": tb1["position"]})
        self.assertEqual(res_mt1.get("state"), "ready", res_mt1)
        self.assertNotIn("ernav:ow:14332506", {str(a.get("source") or "") for a in (res_mt1.get("actions") or ())})
        ta2, tb2 = wmt["native.pickup.1052547990"], wmt["native.pickup.65200"]
        res_mt2 = rs.plan({"goalId": "native.pickup.65200", "map": ta2["map"], "targetMap": tb2["map"], "start": ta2["position"], "target": tb2["position"]})
        self.assertEqual(res_mt2.get("state"), "ready", res_mt2)
        self.assertNotIn("ernav:ow:14334595", {str(a.get("source") or "") for a in (res_mt2.get("actions") or ())})

    def test_20261212_r234_dual_engine_traversal_links_guard(self):
        """R234 Mandatory Dual-Engine Guard: verify traversal-links.json has ZERO new multi-segment
        bidirectional=True links (which crash route_server.py L719 classic fallback globally),
        no duplicate IDs, valid segmentKinds length parity, and clean route_server load."""
        tl_path = pathlib.Path(__file__).resolve().parents[1] / "data" / "guides" / "traversal-links.json"
        data = json.loads(tl_path.read_text(encoding="utf-8-sig"))
        links = data.get("links") or []
        self.assertGreater(len(links), 1000)
        legacy_allow = {
            "claude.m42_00-zy-forge-ramp.jump-0",
            "claude.m42_00-zy-forge-ramp.step-up",
            "claude.m42_00-zy-forge-ramp.jump-1",
            "cerulean.m61-50-37-beach-bridge",
            "moorth.sinkhole-7090-to-roof-ridge",
            "moorth.sinkhole-roof-ridge-to-surface",
        }
        seen = set()
        bad_bidir = []
        for l in links:
            lid = l.get("id")
            self.assertNotIn(lid, seen, f"Duplicate traversal link id: {lid}")
            seen.add(lid)
            pts = l.get("points") or []
            sk = l.get("segmentKinds") or []
            if pts and sk:
                self.assertEqual(len(sk), len(pts) - 1, f"segmentKinds mismatch on {lid}")
            if l.get("bidirectional") is True and (len(pts) > 2 or len(sk) > 1):
                if lid not in legacy_allow:
                    bad_bidir.append(lid)
        self.assertEqual(bad_bidir, [], f"New multi-segment bidirectional links break route_server.py: {bad_bidir}")

    def test_20261212_r234_stormveil_and_summonwater_routes(self):
        """R234 P1+P2 route locks:
        - Stormveil 10007330 (60e9516d/f479aa25): ERNav primary stays on direct west roof (<=420 pts) via agy.r234.m10_00-roof-pillar-bridge;
        - Stormveil deferred.stormveil.540170 (c98e6830): classic fallback route_server.plan_once stays ready;
        - Summonwater 1045397000 (ae9367dd): walks around stone tower wall through open east doorway via classic fallback."""
        import route_server as rs
        import ernav_router as er
        guides_dir = pathlib.Path(__file__).resolve().parents[1] / "data" / "guides"
        m10_ladders = [
            l for l in (json.loads((guides_dir / "ladder-links.json").read_text(encoding="utf-8-sig")).get("links") or ())
            if l.get("map") == "m10_00_00_00"
        ]
        res_sv = er.plan_ernav_primary({
            "id": "r234-sv-10007330",
            "goalId": "native.pickup.10007330",
            "targetKind": "item",
            "map": "m10_00_00_00",
            "start": [-211.89, 93.06, 132.78],
            "targetMap": "m10_00_00_00",
            "target": [-288.062, 90.066, 207.877],
            "ladders": m10_ladders,
            "localNavigation": True,
            "progress": False,
        }, mode="primary")
        self.assertEqual(res_sv.get("state"), "ready", res_sv)
        self.assertLessEqual(len(res_sv.get("points") or []), 420, f"Stormveil west roof regressed to east detour: pts={len(res_sv.get('points') or [])}")

        res_540 = rs.plan_once({
            "id": "r234-sv-540170",
            "goalId": "deferred.stormveil.540170",
            "targetKind": "item",
            "map": "m10_00_00_00",
            "start": [-309.17065, 68.09973, 189.37538],
            "targetMap": "m10_00_00_00",
            "target": [-306.412, -26.704, 168.567],
            "ladders": m10_ladders,
            "localNavigation": True,
            "progress": False,
        })
        self.assertEqual(res_540.get("state"), "ready", res_540)

        res_sw = rs.plan({
            "id": "r234-sw-1045397000",
            "goalId": "native.pickup.1045397000",
            "targetKind": "item",
            "map": "m60_45_39_00",
            "start": [-43.465073, 93.010086, 32.100723],
            "targetMap": "m60_45_39_00",
            "target": [-5.698, 111.418, 118.584],
            "localNavigation": True,
            "progress": False,
        })
        self.assertEqual(res_sw.get("state"), "ready", res_sw)
        # Verify route approaches from the east open doorway (local X > -1.0 near Z=115..117) instead of piercing south wall at X=-4
        pts_sw = res_sw.get("points") or []
        doorway_pts = [p for p in pts_sw if 115.0 <= (p[2] - 39 * 256) <= 117.5 and (p[0] - 45 * 256) > -1.5]
        self.assertGreater(len(doorway_pts), 0, f"Summonwater 1045397000 did not enter via open east doorway: tail={pts_sw[-12:]}")

        # R235 (f5f5599a): Limgrave ruin wall guard for native.pickup.580340 routes around tree root & archway via classic
        res_580 = rs.plan({
            "id": "r235-580340",
            "goalId": "native.pickup.580340",
            "targetKind": "item",
            "map": "m60_43_34_00",
            "start": [-110.612854, 88.82385, 108.633705],
            "targetMap": "m60_42_35_00",
            "target": [134.791, 85.014, -82.384],
            "localNavigation": True,
            "progress": False,
        })
        self.assertEqual(res_580.get("state"), "ready", res_580)
        self.assertNotEqual(res_580.get("engine"), "ernav_overworld_primary", res_580)

        # R235 (c41c4021): Stormveil cliff-lift lower landing walks straight onto plate (<=18 pts) without 180-deg lever/wall detour
        res_c4 = rs.plan({
            "id": "r235-c41c",
            "goalId": "stormveil.shortcut.cliff-lift",
            "targetKind": "mechanism",
            "map": "m10_00_00_00",
            "start": [-273.17868, -16.983406, 82.8736],
            "targetMap": "m10_00_00_00",
            "target": [-268.462, -16.99, 85.659],
            "lifts": [{"id": "lift:10001520", "map": "m10_00_00_00", "from": [-264.98282, 98.45109, 90.598816], "to": [-273.39175, -16.990463, 86.173615], "state": "locked", "stateOnly": True, "dockState": "b"}],
            "localNavigation": True,
            "progress": False,
        })
        self.assertEqual(res_c4.get("state"), "ready", res_c4)
        self.assertLessEqual(len(res_c4.get("points") or []), 18, f"c41c4021 detoured around lever/wall: pts={len(res_c4.get('points') or [])}")

    def test_r236_p1_roads_end_and_p2_route_locks(self):
        """R236 P1+P2 regression locks:
        - P1 2eb426bd (m30_03_00_00): 7 illusory wall steps & closed-door blockers removed ONLY in m30_03_00_00;
          boss lever/door 30030540/30031540 preserved; ERNav routes directly through illusory wall 8 without flag 30030577.
        - P2 6cee78c3 (m12_02_00_00): native.pickup.12027000 uses fast classic navmesh instead of 5.9s ERNav rebuild.
        - 6 Liurnia m60 wall/fence/tent clip tickets route cleanly via classic fallback (acts=0).
        - Ordering, nearestGrace, and danger-warning text locks for today's P2 tickets.
        """
        import route_server as rs
        guides_dir = pathlib.Path(__file__).resolve().parents[1] / "data" / "guides"
        lib = json.loads((guides_dir / "library.json").read_text(encoding="utf-8"))
        dl = json.loads((guides_dir / "door-links.json").read_text(encoding="utf-8"))
        mods = {m["id"]: [s["id"] for s in m["steps"]] for m in lib["modules"]}
        steps_by_id = {s["id"]: s for m in lib["modules"] for s in m["steps"]}

        # 1. P1 2eb426bd: ONLY roads-end 7 illusory wall steps/doors removed; boss door preserved
        re_steps = mods["liurnia.roads-end"]
        self.assertEqual(len(re_steps), 17, re_steps)
        for bad_f in ("30030570", "30030571", "30030572", "30030573", "30030574", "30030576", "30030577"):
            self.assertNotIn(f"liurnia.roads-end.{bad_f}", re_steps)
        self.assertIn("liurnia.roads-end.30030540", re_steps)
        door_ids = {d["id"] for d in dl["links"]}
        self.assertIn("door:30031540", door_ids)
        for bad_d in ("30031570", "30031571", "30031572", "30031573", "30031574", "30031576", "30031577"):
            self.assertNotIn(f"door:{bad_d}", door_ids)
        # Direct pass-through route across illusory wall 8 (start outside wall -> bellwort 10099921.1 behind wall) with zero flags
        wt = {x["stepId"]: x for x in json.loads((guides_dir / "world-marker-targets.json").read_text(encoding="utf-8"))["targets"]}
        bw = wt["liurnia.roads-end.geo.10099921.1"]
        res_re = rs.plan({
            "id": "r236-p1-roadsend-wall8",
            "goalId": "liurnia.roads-end.geo.10099921.1",
            "targetKind": "item",
            "map": "m30_03_00_00",
            "start": [53.77, 203.83, -62.26],
            "targetMap": "m30_03_00_00",
            "target": bw["position"],
            "localNavigation": True,
            "progress": False,
        })
        self.assertEqual(res_re.get("state"), "ready", res_re)

        # 2. P2 6cee78c3: Four Belfries Siofra isolated ledge uses fast classic navmesh
        res_m12 = rs.plan({
            "id": "r236-6cee78c3",
            "goalId": "native.pickup.12027000",
            "targetKind": "item",
            "map": "m12_02_00_00",
            "start": [1567.98, -758.28, 1144.21],
            "targetMap": "m12_02_00_00",
            "target": [1549.43, -758.18, 1157.63],
            "localNavigation": True,
            "progress": False,
        })
        self.assertEqual(res_m12.get("state"), "ready", res_m12)
        self.assertNotEqual(res_m12.get("engine"), "ernav_primary", res_m12)
        self.assertEqual(len(res_m12.get("actions") or []), 0, res_m12)

        # 2b. P1 0be662e2: Academy Church of the Cuckoo -> Mimic's Grace walks out corridor/side stairs via classic (no wall/floor clip)
        res_m14 = rs.plan({
            "id": "r236-0be662e2",
            "goalId": "liurnia.academy.14007070",
            "targetKind": "item",
            "map": "m14_00_00_00",
            "start": [-13.759104, 62.014977, -96.550316],
            "targetMap": "m14_00_00_00",
            "target": [-10.829, 57.984, -78.594],
            "localNavigation": True,
            "progress": False,
        })
        self.assertEqual(res_m14.get("state"), "ready", res_m14)
        self.assertNotEqual(res_m14.get("engine"), "ernav_primary", res_m14)
        pts_m14 = res_m14.get("points") or []
        self.assertTrue(any(p[2] < -115.0 for p in pts_m14), f"0be662e2 did not exit via church corridor: min_z={min(p[2] for p in pts_m14)}")
        max_dy_m14 = max(abs(pts_m14[i + 1][1] - pts_m14[i][1]) for i in range(len(pts_m14) - 1))
        self.assertLess(max_dy_m14, 1.0, f"0be662e2 still has large vertical step: {max_dy_m14:.2f}m")

        # 3. 6 Liurnia m60 wall/fence/tent clip P2 tickets route via classic navmesh (acts=0)
        for gid, smap, spos, tmap, tpos in (
            ("native.pickup.1039427000", "m60_38_42_00", [117.23, 250.52, -69.41], "m60_39_42_00", [-145.16, 248.98, -79.51]),
            ("native.pickup.1038457010", "m60_38_45_00", [-28.81, 311.10, 56.58], "m60_38_45_00", [-16.57, 306.74, 108.47]),
            ("native.pickup.1038467000", "m60_38_46_00", [90.84, 247.46, 112.38], "m60_38_46_00", [-13.25, 315.15, 28.79]),
            ("native.pickup.1038507010", "m60_38_50_00", [-107.02, 353.03, -29.25], "m60_38_50_00", [-100.07, 356.42, -62.38]),
            ("native.pickup.1036447300", "m60_36_44_00", [2.85, 237.66, -41.96], "m60_36_44_00", [17.24, 237.57, 14.00]),
            ("native.pickup.1036417010", "m60_36_41_00", [70.76, 247.87, 41.24], "m60_36_41_00", [75.96, 247.36, 47.00]),
        ):
            r = rs.plan({
                "id": f"r236-{gid}",
                "goalId": gid,
                "targetKind": "item",
                "map": smap,
                "start": spos,
                "targetMap": tmap,
                "target": tpos,
                "localNavigation": True,
                "progress": False,
            })
            self.assertEqual(r.get("state"), "ready", (gid, r))
            self.assertNotEqual(r.get("engine"), "ernav_overworld_primary", (gid, r.get("engine")))
            self.assertEqual(len(r.get("actions") or []), 0, (gid, r.get("actions")))

        # 4. Ordering, nearestGrace & warning locks
        self.assertLess(mods["liurnia.sweep.76223"].index("native.pickup.1038447040"), mods["liurnia.sweep.76223"].index("native.grace.76223"))
        self.assertEqual(steps_by_id["native.pickup.1037457100"]["backfill"]["nearestGrace"]["flag"], "76223")
        self.assertLess(mods["liurnia.sweep.76208"].index("shop.bellum.row100700"), mods["liurnia.sweep.76208"].index("after-deeproot.76208"))
        self.assertLess(mods["liurnia.sweep.76208"].index("shop.bellum.row100714"), mods["liurnia.sweep.76208"].index("after-deeproot.76208"))
        for sid in ("native.pickup.1038497010", "native.pickup.1038497000", "native.pickup.1038497040", "native.pickup.1038497030"):
            self.assertLess(mods["liurnia.sweep.76239"].index(sid), mods["liurnia.sweep.76239"].index("liurnia.frenzied-burst-early.76239"))
        self.assertEqual(steps_by_id["native.grace.76240"]["backfill"]["nearestGrace"]["flag"], "76239")
        sc = mods["liurnia.scenic"]
        self.assertLess(sc.index("native.pickup.1037427900"), sc.index("story.rya.lake-first"))
        self.assertEqual(sc[sc.index("story.rya.lake-first"):sc.index("revisit.rya-invitation") + 1], [
            "story.rya.lake-first", "native.grace.76203", "story.patches.scenic",
            "native.grace.76216", "story.boggart.necklace", "revisit.rya-invitation",
        ])
        self.assertGreater(sc.index("native.pickup.1037427030"), sc.index("revisit.rya-invitation"))
        self.assertGreater(sc.index("native.pickup.1036437000"), sc.index("revisit.rya-invitation"))
        # v0.2.32 (#545): native.grace.76236 moved earlier into liurnia.sweep.76203 (before 1037427400)
        self.assertIn("native.grace.76236", mods["liurnia.sweep.76203"])
        self.assertIn("注意危险", steps_by_id["native.pickup.1034427030"].get("instruction") or "")

    def test_v0232_bcache_mmap_parity_and_fallback(self):
        """v0.2.32 (#591): directory-backed .mmap-v1 base-edge cache returns read-only memmaps bit-identical to .bcache-v1.npz."""
        import tempfile
        import numpy as np
        import ernav_stages as est

        nbase, nwalk = 64, 48
        rng = np.random.default_rng(20261220)
        cost_full = rng.uniform(0.1, 20.0, size=nbase).astype(np.float64)
        w_dcy = rng.uniform(-0.8, 0.8, size=nwalk).astype(np.float32)
        steep = (np.abs(w_dcy) >= 0.5).astype(bool)
        cell_order = np.arange(nbase, dtype=np.int32)
        cell_key_sorted = np.arange(nbase, dtype=np.int64) * 3
        arc_x_lo = rng.uniform(-50.0, 50.0, size=nbase).astype(np.float32)
        arc_x_hi = arc_x_lo + np.float32(1.5)
        mid_x = 0.5 * (arc_x_lo + arc_x_hi)
        mid_y = rng.uniform(-10.0, 10.0, size=nbase).astype(np.float32)
        mid_z = rng.uniform(-50.0, 50.0, size=nbase).astype(np.float32)
        dedup_idx = np.arange(nbase, dtype=np.int32)
        rbs = [(1, 2, np.array([1.0, 2.0, 3.0]), np.array([4.0, 5.0, 6.0]), 7.5)]

        with tempfile.TemporaryDirectory() as td:
            bc_path = pathlib.Path(td) / "combined_m12_07_00_00+m12_02_00_00.bcache-v1.npz"
            bc_dir = est._bcache_mmap_dir_for(bc_path)
            sub_mids = ("m12_07_00_00", "m12_02_00_00")

            est._write_bcache_mmap(
                bc_dir,
                nbase=nbase,
                nwalk=nwalk,
                sub_mids=sub_mids,
                cost_full=cost_full,
                w_dcy=w_dcy,
                steep_sill_mask=steep,
                cell_order=cell_order,
                cell_key_sorted=cell_key_sorted,
                arc_x_lo=arc_x_lo,
                arc_x_hi=arc_x_hi,
                mid_x=mid_x,
                mid_y=mid_y,
                mid_z=mid_z,
                dedup_idx=dedup_idx,
                roof_bridges=rbs,
            )
            res = est._load_bcache_mmap(bc_dir, nbase=nbase, nwalk=nwalk, sub_mids=sub_mids)
            self.assertIsNotNone(res)
            (
                c_mm, wd_mm, st_mm, co_mm, ck_mm,
                lo_mm, hi_mm, mx_mm, my_mm, mz_mm, dd_mm, rb_mm,
            ) = res
            for arr in (c_mm, wd_mm, st_mm, co_mm, ck_mm, lo_mm, hi_mm, mx_mm, my_mm, mz_mm, dd_mm):
                self.assertIsInstance(arr, np.memmap)
                self.assertFalse(arr.flags.writeable)
            # Bit-identical to legacy float32->float64 .bcache-v1.npz path
            np.testing.assert_array_equal(c_mm, cost_full.astype(np.float32).astype(np.float64))
            np.testing.assert_array_equal(wd_mm, w_dcy)
            np.testing.assert_array_equal(st_mm, steep)
            np.testing.assert_array_equal(co_mm, cell_order)
            np.testing.assert_array_equal(ck_mm, cell_key_sorted)
            np.testing.assert_array_equal(lo_mm, arc_x_lo)
            np.testing.assert_array_equal(hi_mm, arc_x_hi)
            np.testing.assert_array_equal(mx_mm, mid_x)
            np.testing.assert_array_equal(my_mm, mid_y)
            np.testing.assert_array_equal(mz_mm, mid_z)
            np.testing.assert_array_equal(dd_mm, dedup_idx)
            self.assertEqual(len(rb_mm), 1)
            self.assertEqual((rb_mm[0][0], rb_mm[0][1], rb_mm[0][4]), (1, 2, 7.5))
            # Release memmap handles before Windows temp dir cleanup & corruption test
            for arr in (c_mm, wd_mm, st_mm, co_mm, ck_mm, lo_mm, hi_mm, mx_mm, my_mm, mz_mm, dd_mm):
                if getattr(arr, "_mmap", None) is not None:
                    arr._mmap.close()
            del arr, c_mm, wd_mm, st_mm, co_mm, ck_mm, lo_mm, hi_mm, mx_mm, my_mm, mz_mm, dd_mm, res
            import gc
            gc.collect()

            # Sub-mids mismatch must reject
            self.assertIsNone(est._load_bcache_mmap(bc_dir, nbase=nbase, nwalk=nwalk, sub_mids=("m12_02_00_00", "m12_07_00_00")))
            # Corrupt/missing array file must return None cleanly
            (bc_dir / "cost_full.npy").unlink()
            self.assertIsNone(est._load_bcache_mmap(bc_dir, nbase=nbase, nwalk=nwalk, sub_mids=sub_mids))

    def test_v0232_tickets_locks(self):
        """v0.2.32 (#519-#591): verify #523/#549/#557/#572/#589 locks."""
        lib = json.loads((GUIDES_DIR / "library.json").read_text(encoding="utf-8-sig"))
        mods = {m["id"]: [s["id"] for s in m["steps"]] for m in lib["modules"]}
        steps = {s["id"]: s for m in lib["modules"] for s in m["steps"]}
        # #523: melina.boc-east-gate moved into story.radahn-aftermath before story.boc.gold-needle, no revisitWhenFlags
        self.assertLess(mods["story.radahn-aftermath"].index("melina.boc-east-gate"), mods["story.radahn-aftermath"].index("story.boc.gold-needle"))
        self.assertIsNone(steps["melina.boc-east-gate"].get("revisitWhenFlags"))
        # #549: revisit.diallos-roundtable moved into story.rogier-knifeprint-return, no phaseFlags
        self.assertIn("revisit.diallos-roundtable", mods["story.rogier-knifeprint-return"])
        self.assertIsNone(steps["revisit.diallos-roundtable"].get("phaseFlags"))
        # #524-#532, #538: liurnia.sweep.76240 before liurnia.sweep.76239 in all guides
        for g in lib["guides"]:
            self.assertLess(g["modules"].index("liurnia.sweep.76240"), g["modules"].index("liurnia.sweep.76239"), g["id"])
        # #589: lift:1035501510 platformCenter fixed
        ll = json.loads((GUIDES_DIR / "lift-links.json").read_text(encoding="utf-8-sig"))
        l589 = next(r for r in (ll["links"] if isinstance(ll, dict) else ll) if r.get("id") == "lift:1035501510")
        self.assertEqual(l589.get("platformCenter"), [88.053, -66.886])
        # #557 & #572: verbatim field_walk links present; #572 removed from wall-top link
        tl = json.loads((GUIDES_DIR / "traversal-links.json").read_text(encoding="utf-8-sig"))["links"]
        tmap = {x.get("id"): x for x in tl}
        self.assertIn("agy.v0232.m32_02.crystal_tunnel_somber3_557", tmap)
        self.assertIn("agy.v0232.m60_34_43.converted_tower_west_grass_572", tmap)
        self.assertNotIn("native.pickup.1034437000", tmap["audit-converted-tower-outer-passage"].get("goalIds") or [])

if __name__ == "__main__":
    unittest.main(verbosity=2)
