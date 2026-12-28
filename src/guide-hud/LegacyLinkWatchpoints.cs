using System;
using System.Linq;

namespace GuideTestHud;

/// <summary>
/// R234: Read-only HUD watchpoint banner for the 6 pre-existing legacy multi-segment
/// bidirectional traversal links (untouched in traversal-links.json per 2026-12-10/12 rules).
/// Alerts the player gently when approaching or routed over any of these 6 links so they
/// can keep an extra eye on footing/return direction during field-walk testing.
/// </summary>
internal static class LegacyLinkWatchpoints
{
    internal sealed record Watchpoint(
        string LinkId,
        string MapPrefix,
        float[] From,
        float[] To,
        string LabelZh,
        string LabelEn,
        float ProximityMeters,
        string Kind = "legacy_link",
        string? TargetGoalId = null);

    internal static readonly Watchpoint[] Points =
    {
        // Retired after clean field-walk verification (2026-12-17): m42_00_00_00 3-segment forge ramp links.
        // m61_00_00_00 — Cerulean Coast beach bridge (not yet field-walked)
        new("cerulean.m61-50-37-beach-bridge", "m61_", new[] { 12815.324f, 0.049f, 9601.847f }, new[] { 12707.328f, 1.878f, 9611.77f }, "青蓝海岸海滩桥", "Cerulean Coast beach bridge", 65f),
        // m61_00_00_00 — Moorth Ruins sinkhole (upcoming dlc.zy.p13.b)
        new("moorth.sinkhole-7090-to-roof-ridge", "m61_", new[] { 12593.941f, 330.043f, 11316.758f }, new[] { 12585.135f, 334.192f, 11311.019f }, "穆斯废墟天坑（屋脊上段）", "Moorth Ruins sinkhole (roof ridge)", 45f),
        new("moorth.sinkhole-roof-ridge-to-surface", "m61_", new[] { 12585.135f, 334.192f, 11311.019f }, new[] { 12581.565f, 341.234f, 11327.12f }, "穆斯废墟天坑（返回地表）", "Moorth Ruins sinkhole (surface exit)", 45f),
    };

    // R236: Read-only HUD watchpoints for remaining unwalked cross-floor endpoint-snap candidates
    // (5 base-game entries retired 2026-12-18 after clean field-walk verification: m10_00, m16_00, m15_00, m32_02 x2).
    internal static readonly Watchpoint[] CrossFloorPoints =
    {
        new("r236.crossfloor.m42_03.9000", "m42_03_00_00", new[] { 56.81f, 329.58f, -86.14f }, new[] { 70.74f, 320.91f, -90.50f }, "泰乌尔锻造遗迹｜锻造石【４】（1/2）", "Taylew's Ruined Forge | Smithing Stone [4] (1/2)", 20f, "cross_floor", "geo.m42_03_00_00:10099863:9000"),
        new("r236.crossfloor.m42_03.9001", "m42_03_00_00", new[] { 79.10f, 319.96f, -89.09f }, new[] { 90.58f, 325.02f, -75.07f }, "泰乌尔锻造遗迹｜锻造石【４】（2/2）", "Taylew's Ruined Forge | Smithing Stone [4] (2/2)", 20f, "cross_floor", "geo.m42_03_00_00:10099863:9001"),
    };

    static float Dist3(float[] a, float[] b)
    {
        var dx = a[0] - b[0];
        var dy = a[1] - b[1];
        var dz = a[2] - b[2];
        return MathF.Sqrt(dx * dx + dy * dy + dz * dz);
    }

    static float[]? ToWatchSpace(string map, float[]? pos)
    {
        if (string.IsNullOrEmpty(map) || pos is not { Length: 3 } || pos.Any(v => !float.IsFinite(v)))
            return null;
        if (map.StartsWith("m61_", StringComparison.Ordinal))
        {
            if (map == "m61_00_00_00") return pos;
            var origin = WorldMapFrame.Origin(map);
            return new[] { pos[0] + origin[0], pos[1], pos[2] + origin[2] };
        }
        return pos;
    }

    static float PointToSegDist(float[] p, float[] a, float[] b)
    {
        float vx = b[0] - a[0], vy = b[1] - a[1], vz = b[2] - a[2];
        float len2 = vx * vx + vy * vy + vz * vz;
        float t = len2 < 1e-4f ? 0f : Math.Clamp(((p[0] - a[0]) * vx + (p[1] - a[1]) * vy + (p[2] - a[2]) * vz) / len2, 0f, 1f);
        float qx = a[0] + vx * t, qy = a[1] + vy * t, qz = a[2] + vz * t;
        float dx = p[0] - qx, dy = p[1] - qy, dz = p[2] - qz;
        return MathF.Sqrt(dx * dx + dy * dy + dz * dz);
    }

    internal static Watchpoint? Match(string? playerMap, float[]? playerPos, OfflineRoute? route)
    {
        // 1. Check active route goal match for R236 cross-floor watchpoints
        if (route != null && !string.IsNullOrEmpty(route.goalId))
        {
            foreach (var wp in CrossFloorPoints)
            {
                if (string.Equals(route.goalId, wp.TargetGoalId, StringComparison.Ordinal) &&
                    (string.IsNullOrEmpty(route.map) || route.map.StartsWith(wp.MapPrefix, StringComparison.Ordinal)))
                    return wp;
            }
        }

        // 2. Check active route actions / points first (if route actively traverses one of the 6 legacy links)
        if (route != null && !string.IsNullOrEmpty(route.map))
        {
            foreach (var wp in Points)
            {
                if (!route.map.StartsWith(wp.MapPrefix, StringComparison.Ordinal)) continue;
                if (route.actions != null && route.actions.Any(a =>
                    (a.from is { Length: 3 } && (Dist3(a.from, wp.From) < 6f || Dist3(a.from, wp.To) < 6f)) ||
                    (a.to is { Length: 3 } && (Dist3(a.to, wp.From) < 6f || Dist3(a.to, wp.To) < 6f))))
                    return wp;
            }
        }

        // 3. Check player proximity in map/world coordinates (both legacy & cross-floor endpoints)
        if (string.IsNullOrEmpty(playerMap)) return null;
        var p = ToWatchSpace(playerMap, playerPos);
        if (p == null) return null;
        Watchpoint? best = null;
        float bestDist = float.MaxValue;
        foreach (var wp in Points)
        {
            if (!playerMap.StartsWith(wp.MapPrefix, StringComparison.Ordinal)) continue;
            var d = PointToSegDist(p, wp.From, wp.To);
            if (d <= wp.ProximityMeters && d < bestDist)
            {
                best = wp;
                bestDist = d;
            }
        }
        foreach (var wp in CrossFloorPoints)
        {
            if (!playerMap.StartsWith(wp.MapPrefix, StringComparison.Ordinal)) continue;
            var d = MathF.Min(Dist3(p, wp.From), Dist3(p, wp.To));
            if (d <= wp.ProximityMeters && d < bestDist)
            {
                best = wp;
                bestDist = d;
            }
        }
        return best;
    }

    internal static string? BannerText(string? playerMap, float[]? playerPos, OfflineRoute? route, bool en)
    {
        var wp = Match(playerMap, playerPos, route);
        if (wp == null) return null;
        if (wp.Kind == "cross_floor")
        {
            return en
                ? $"⚠ Watchpoint (cross-floor check): {wp.LabelEn} — watch for floor/wall clipping near endpoints and report if seen."
                : $"⚠ 留意路段（跨层吸附核验）：{wp.LabelZh} — 实走请留意起终点是否穿墙/穿地板，如遇异常可直接提单。";
        }
        return en
            ? $"⚠ Legacy watchpoint: {wp.LabelEn} ({wp.LinkId}) — please observe footing & return direction."
            : $"⚠ 留意路段（历史双向多段）：{wp.LabelZh} — 实走请额外留意落点与反向路线。";
    }

    internal static void Tests()
    {
        if (Points.Length != 3) throw new Exception("Expected exactly 3 remaining legacy watchpoint entries");
        if (CrossFloorPoints.Length != 2) throw new Exception("Expected exactly 2 remaining R236 cross-floor watchpoint entries");
        // Retired watchpoints (verified clean in field walk) must NOT trigger
        if (BannerText("m42_00_00_00", new[] { -105f, 240f, -44f }, null, false) != null)
            throw new Exception("Retired m42_00 watchpoint still triggered");
        if (BannerText("m16_00_00_00", new[] { 12f, 4f, -88f }, null, false) != null)
            throw new Exception("Retired m16_00 watchpoint still triggered");
        // Proximity hit in m61_00_00_00 Moorth sinkhole
        var moorthText = BannerText("m61_00_00_00", new[] { 12590f, 332f, 11314f }, null, true);
        if (moorthText == null || !moorthText.Contains("Moorth Ruins sinkhole"))
            throw new Exception("m61_00 watchpoint did not trigger near Moorth sinkhole");
        // Remaining R236 cross-floor proximity hit in m42_03_00_00 (ZH + EN)
        var forgeZh = BannerText("m42_03_00_00", new[] { 57f, 329f, -86f }, null, false);
        if (forgeZh == null || !forgeZh.Contains("跨层吸附核验") || !forgeZh.Contains("泰乌尔锻造遗迹"))
            throw new Exception("m42_03 cross-floor watchpoint did not trigger");
        var forgeEn = BannerText("m42_03_00_00", new[] { 57f, 329f, -86f }, null, true);
        if (forgeEn == null || !forgeEn.Contains("cross-floor check") || System.Text.RegularExpressions.Regex.IsMatch(forgeEn, @"[\u4e00-\u9fff]"))
            throw new Exception("m42_03 English cross-floor watchpoint leaked CJK or failed: " + forgeEn);
        // Distant map / safe position must NOT trigger
        if (BannerText("m10_00_00_00", new[] { -215f, 93f, 131f }, null, false) != null)
            throw new Exception("Unrelated map triggered legacy watchpoint");
        if (BannerText("m61_00_00_00", new[] { 10000f, 100f, 10000f }, null, false) != null)
            throw new Exception("Distant m61 coordinate triggered legacy watchpoint");
    }
}
