using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;

namespace GuideTestHud;

static class MapRoutePainter {
 [ThreadStatic] static Dictionary<uint, SolidColorBrush>? brushCache;
 [ThreadStatic] static Dictionary<(uint rgba, int widthTenths, int flags), Pen>? penCache;

 static SolidColorBrush FrozenBrush(byte a, byte r, byte g, byte b) {
  var cache = brushCache ??= new();
  uint key = ((uint)a << 24) | ((uint)r << 16) | ((uint)g << 8) | b;
  if (cache.TryGetValue(key, out var existing)) return existing;
  if (cache.Count >= 512) cache.Clear();
  var br = new SolidColorBrush(Color.FromArgb(a, r, g, b));
  br.Freeze();
  cache[key] = br;
  return br;
 }

 static Pen FrozenPen(Brush b, double thickness, PenLineCap cap = PenLineCap.Round, PenLineJoin join = PenLineJoin.Round, DashStyle? dash = null) {
  if (b is SolidColorBrush scb) {
   var c = scb.Color;
   uint rgba = ((uint)c.A << 24) | ((uint)c.R << 16) | ((uint)c.G << 8) | c.B;
   int widthTenths = (int)Math.Round(thickness * 10.0);
   int flags = ((int)cap << 8) | ((int)join << 4) | (dash == null ? 0 : dash == DashStyles.Dash ? 1 : 2);
   var key = (rgba, widthTenths, flags);
   var pCache = penCache ??= new();
   if (pCache.TryGetValue(key, out var existing)) return existing;
   if (pCache.Count >= 512) pCache.Clear();
   var cached = new Pen(scb, widthTenths * 0.1) { StartLineCap = cap, EndLineCap = cap, LineJoin = join };
   if (dash != null) cached.DashStyle = dash;
   cached.Freeze();
   pCache[key] = cached;
   return cached;
  }
  var p = new Pen(b, thickness) { StartLineCap = cap, EndLineCap = cap, LineJoin = join };
  if (dash != null) p.DashStyle = dash;
  p.Freeze();
  return p;
 }

 static byte Alpha(double baseAlpha, double opacity) => (byte)Math.Clamp((int)Math.Round(baseAlpha * opacity), 0, 255);

 static Color ActionColor(string? kind) => kind switch {
  "drop" or "drop_move" or "jump" or "step_jump" or "mount_jump" or "walk_gap" => Color.FromRgb(255, 168, 46),
  "lift_a" or "lift_b" or "ladder" => Color.FromRgb(218, 118, 255),
  "spring" => Color.FromRgb(78, 255, 140),
  _ => Color.FromRgb(64, 232, 255)
 };

 static string? ClassifySegmentAction(float[] a, float[] b, OfflineAction[]? actions) {
  if (actions == null || actions.Length == 0) return null;
  double mx = (a[0] + b[0]) * 0.5, my = (a[1] + b[1]) * 0.5, mz = (a[2] + b[2]) * 0.5;
  for (int i = 0; i < actions.Length; i++) {
   var act = actions[i];
   if (act.from is not { Length: 3 } || act.to is not { Length: 3 }) continue;
   double amx = (act.from[0] + act.to[0]) * 0.5, amy = (act.from[1] + act.to[1]) * 0.5, amz = (act.from[2] + act.to[2]) * 0.5;
   double dx = mx - amx, dy = my - amy, dz = mz - amz;
   if (dx * dx + dy * dy + dz * dz <= 9.0) return act.kind;
  }
  return null;
 }

 static void DrawPolylineWithChevrons(
  DrawingContext dc,
  IReadOnlyList<Point> pts,
  IReadOnlyList<string?>? segActions,
  int startFadeBeforeIdx,
  string preset,
  double baseWidth,
  double opacity,
  double chevronSpacing,
  double chevronSize) {
  if (pts.Count < 2) return;
  double w = baseWidth;

  if (preset == "C" && segActions != null) {
   // Tactical segmented color by action kind
   var haloPen = FrozenPen(FrozenBrush(Alpha(190, opacity), 8, 16, 24), w + 2.8);
   for (int i = 0; i < pts.Count - 1; i++) {
    if ((pts[i + 1] - pts[i]).LengthSquared < 0.25) continue;
    double segOp = i < startFadeBeforeIdx ? opacity * 0.30 : opacity;
    var c = ActionColor(segActions[i]);
    if (i >= startFadeBeforeIdx) dc.DrawLine(haloPen, pts[i], pts[i + 1]);
    var pen = FrozenPen(FrozenBrush(Alpha(245, segOp), c.R, c.G, c.B), i >= startFadeBeforeIdx ? w : w * 0.85);
    dc.DrawLine(pen, pts[i], pts[i + 1]);
   }
  } else if (preset == "B") {
   // Radar gradient cyan -> gold
   var geo = BuildStreamGeometry(pts, Math.Max(0, startFadeBeforeIdx));
   if (geo != null) {
    var halo = FrozenPen(FrozenBrush(Alpha(200, opacity), 10, 18, 28), w * 1.25 + 3.4);
    dc.DrawGeometry(null, halo, geo);
    var grad = new LinearGradientBrush(
     Color.FromArgb(Alpha(245, opacity), 52, 232, 255),
     Color.FromArgb(Alpha(255, opacity), 255, 212, 74),
     pts[Math.Max(0, startFadeBeforeIdx)], pts[^1]) { MappingMode = BrushMappingMode.Absolute };
    grad.Freeze();
    dc.DrawGeometry(null, FrozenPen(grad, w * 1.25), geo);
   }
   if (startFadeBeforeIdx > 0) {
    var pastGeo = BuildStreamGeometryRange(pts, 0, startFadeBeforeIdx);
    if (pastGeo != null) dc.DrawGeometry(null, FrozenPen(FrozenBrush(Alpha(85, opacity), 90, 190, 215), w * 0.9), pastGeo);
   }
  } else {
   // Preset A (crisp cyan-white dual-layer glow) & Preset D (pure smooth translucent line)
   double op = preset == "D" ? opacity * 0.82 : opacity;
   var fwdStart = Math.Max(0, startFadeBeforeIdx);
   if (fwdStart > 0) {
    var pastGeo = BuildStreamGeometryRange(pts, 0, fwdStart);
    if (pastGeo != null) dc.DrawGeometry(null, FrozenPen(FrozenBrush(Alpha(75, op), 80, 185, 210), w * 0.85), pastGeo);
   }
   var geo = BuildStreamGeometry(pts, fwdStart);
   if (geo != null) {
    var darkOutline = FrozenPen(FrozenBrush(Alpha(preset == "D" ? 150 : 205, op), 6, 16, 24), w + 3.0);
    var cyanBody = FrozenPen(FrozenBrush(Alpha(240, op), 44, 228, 255), w + 0.4);
    dc.DrawGeometry(null, darkOutline, geo);
    dc.DrawGeometry(null, cyanBody, geo);
    if (preset == "A") {
     var whiteCore = FrozenPen(FrozenBrush(Alpha(220, op), 224, 252, 255), Math.Max(1.0, w * 0.42));
     dc.DrawGeometry(null, whiteCore, geo);
    }
   }
  }

  // Directional chevrons along forward path (Presets A, B, C)
  if (preset is "A" or "B" or "C" && chevronSpacing > 0) {
   double accum = chevronSpacing * 0.45;
   var chevOutline = FrozenPen(FrozenBrush(Alpha(210, opacity), 6, 14, 22), 2.4);
   var chevPen = FrozenPen(FrozenBrush(Alpha(245, opacity), 240, 252, 255), 1.35);
   int startIdx = Math.Max(0, startFadeBeforeIdx);
   for (int i = startIdx; i < pts.Count - 1; i++) {
    var a = pts[i];
    var b = pts[i + 1];
    double segLen = (b - a).Length;
    if (segLen < 0.5) continue;
    double ux = (b.X - a.X) / segLen, uy = (b.Y - a.Y) / segLen;
    double px = -uy, py = ux;
    double d = accum;
    while (d <= segLen) {
     double cx = a.X + ux * d, cy = a.Y + uy * d;
     var tip = new Point(cx + ux * chevronSize * 0.5, cy + uy * chevronSize * 0.5);
     var left = new Point(cx - ux * chevronSize * 0.5 + px * chevronSize * 0.55, cy - uy * chevronSize * 0.5 + py * chevronSize * 0.55);
     var right = new Point(cx - ux * chevronSize * 0.5 - px * chevronSize * 0.55, cy - uy * chevronSize * 0.5 - py * chevronSize * 0.55);
     dc.DrawLine(chevOutline, left, tip);
     dc.DrawLine(chevOutline, right, tip);
     dc.DrawLine(chevPen, left, tip);
     dc.DrawLine(chevPen, right, tip);
     d += chevronSpacing;
    }
    accum = d - segLen;
   }
  }
 }

 static StreamGeometry? BuildStreamGeometry(IReadOnlyList<Point> pts, int startIndex) =>
  BuildStreamGeometryRange(pts, startIndex, pts.Count - 1);

 static StreamGeometry? BuildStreamGeometryRange(IReadOnlyList<Point> pts, int startIndex, int endIndex) {
  if (endIndex <= startIndex || startIndex < 0 || endIndex >= pts.Count) return null;
  var geo = new StreamGeometry();
  using (var ctx = geo.Open()) {
   ctx.BeginFigure(pts[startIndex], false, false);
   Point last = pts[startIndex];
   for (int i = startIndex + 1; i <= endIndex; i++) {
    var p = pts[i];
    if (i == endIndex || (p - last).LengthSquared >= 1.0) {
     ctx.LineTo(p, true, true);
     last = p;
    }
   }
  }
  geo.Freeze();
  return geo;
 }

 static void DrawEnRouteMarker(
  DrawingContext dc,
  Point pos,
  EnRouteItem item,
  string preset,
  double opacity,
  bool isWorldMap,
  Func<string, double, Brush, FormattedText> makeText) {
  if (preset == "D" && item.tier > EnRouteTier.Detour) return;
  if (preset is "A" or "C" && item.tier == EnRouteTier.Far) return;

  byte op = Alpha(245, opacity);
  var darkStroke = FrozenPen(FrozenBrush(Alpha(225, opacity), 8, 12, 18), 1.6);

  if (item.tier == EnRouteTier.Easy) {
   // Bright emerald green + soft outer pulse ring = safe same-layer en-route collectible
   double r = isWorldMap ? 5.2 : 4.2;
   dc.DrawEllipse(FrozenBrush(Alpha(75, opacity), 64, 255, 146), null, pos, r + 3.4, r + 3.4);
   dc.DrawEllipse(FrozenBrush(op, 56, 238, 128), darkStroke, pos, r, r);
   dc.DrawEllipse(FrozenBrush(op, 224, 255, 236), null, pos, r * 0.38, r * 0.38);
  } else if (item.tier == EnRouteTier.Detour) {
   // Warm amber diamond = short detour or small step delta
   double r = isWorldMap ? 4.8 : 3.9;
   var diamond = new StreamGeometry();
   using (var ctx = diamond.Open()) {
    ctx.BeginFigure(new Point(pos.X, pos.Y - r), true, true);
    ctx.LineTo(new Point(pos.X + r, pos.Y), true, false);
    ctx.LineTo(new Point(pos.X, pos.Y + r), true, false);
    ctx.LineTo(new Point(pos.X - r, pos.Y), true, false);
   }
   diamond.Freeze();
   dc.DrawGeometry(FrozenBrush(op, 255, 206, 68), darkStroke, diamond);
  } else if (item.tier == EnRouteTier.DifferentLayer) {
   // Muted slate-blue small circle = significantly above/below route (warn not same layer)
   double r = isWorldMap ? 3.8 : 3.2;
   dc.DrawEllipse(FrozenBrush(Alpha(210, opacity), 130, 160, 186), darkStroke, pos, r, r);
  } else {
   // Preset B radar outer dot
   double r = isWorldMap ? 3.4 : 2.8;
   dc.DrawEllipse(FrozenBrush(Alpha(185, opacity), 140, 195, 220), darkStroke, pos, r, r);
  }

  // Compact height delta / short title badge
  if (preset == "D") return;
  bool showDelta = (preset == "B" && item.tier <= EnRouteTier.DifferentLayer)
                || (preset is "A" or "C" && item.tier == EnRouteTier.DifferentLayer)
                || (isWorldMap && item.tier == EnRouteTier.Easy && preset is "A" or "B");
  if (!showDelta) return;

  int dyRounded = (int)Math.Round(item.routeDeltaY);
  string dyTag = Math.Abs(dyRounded) <= 1 ? (UiI18n.IsEnglish ? "0m" : "同层") : (dyRounded > 0 ? $"↑+{dyRounded}m" : $"↓{dyRounded}m");
  string label = (isWorldMap && preset == "B" && item.tier == EnRouteTier.Easy)
   ? $"{Truncate(item.title, 10)} ({dyTag})"
   : dyTag;

  Color fg = item.tier switch {
   EnRouteTier.Easy => Color.FromRgb(120, 255, 174),
   EnRouteTier.Detour => Color.FromRgb(255, 224, 120),
   _ => Color.FromRgb(186, 208, 226)
  };
  var ft = makeText(label, isWorldMap ? 10.5 : 9.5, FrozenBrush(op, fg.R, fg.G, fg.B));
  var box = new Rect(pos.X + 6, pos.Y - ft.Height * 0.5 - 1, ft.Width + 6, ft.Height + 2);
  dc.DrawRoundedRectangle(FrozenBrush(Alpha(185, opacity), 10, 18, 26), null, box, 3, 3);
  dc.DrawText(ft, new Point(box.X + 3, box.Y + 1));
 }

 static string Truncate(string s, int max) => s.Length <= max ? s : s[..max] + "…";

 static readonly Color[] SecondarySegmentColors = {
  Color.FromRgb(255, 132, 32),  // Seg 1: vivid orange
  Color.FromRgb(208, 92, 255),  // Seg 2: vivid violet
  Color.FromRgb(56, 240, 152),  // Seg 3: vivid emerald
  Color.FromRgb(255, 88, 156),  // Seg 4: vivid rose
  Color.FromRgb(90, 178, 255),  // Seg 5: sky blue
  Color.FromRgb(255, 214, 52),  // Seg 6: bright amber
  Color.FromRgb(164, 240, 74),  // Seg 7: lime
  Color.FromRgb(255, 112, 92),  // Seg 8: coral
  Color.FromRgb(140, 130, 255)  // Seg 9: periwinkle
 };
 static readonly string[] StepBadges = { "①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩" };

 static void DrawSecondarySegment(
  DrawingContext dc,
  IReadOnlyList<Point> pts,
  int segIndex,
  double baseWidth,
  double opacity,
  bool isWorldMap,
  string title,
  Func<string, double, Brush, FormattedText> makeText) {
  if (pts.Count < 2) return;
  var geo = BuildStreamGeometry(pts, 0);
  if (geo == null) return;
  var c = SecondarySegmentColors[Math.Clamp(segIndex - 1, 0, SecondarySegmentColors.Length - 1)];
  double op = opacity * Math.Max(0.68, 0.96 - (segIndex - 1) * 0.03);
  double w = Math.Max(2.2, baseWidth * 0.88);
  var outline = FrozenPen(FrozenBrush(Alpha(220, op), 8, 12, 18), w + 3.2, dash: DashStyles.Dash);
  var body = FrozenPen(FrozenBrush(Alpha(250, op), c.R, c.G, c.B), w, dash: DashStyles.Dash);
  dc.DrawGeometry(null, outline, geo);
  dc.DrawGeometry(null, body, geo);

  var endPt = pts[^1];
  double dotR = isWorldMap ? 6.2 : 4.6;
  dc.DrawEllipse(FrozenBrush(Alpha(230, op), c.R, c.G, c.B), FrozenPen(FrozenBrush(230, 10, 14, 20), 1.4), endPt, dotR, dotR);
  string badge = segIndex < StepBadges.Length ? StepBadges[segIndex] : (segIndex + 1).ToString();
  var label = (isWorldMap && !string.IsNullOrWhiteSpace(title)) ? $"{badge} {Truncate(title, 9)}" : badge;
  var ft = makeText(label, isWorldMap ? 10.5 : 9.0, FrozenBrush(Alpha(245, op), c.R, c.G, c.B));
  if (isWorldMap) {
   var box = new Rect(endPt.X + 8, endPt.Y - ft.Height * 0.5 - 1, ft.Width + 6, ft.Height + 2);
   dc.DrawRoundedRectangle(FrozenBrush(Alpha(195, op), 12, 18, 26), FrozenPen(FrozenBrush(Alpha(150, op), c.R, c.G, c.B), 1.0), box, 3, 3);
   dc.DrawText(ft, new Point(box.X + 3, box.Y + 1));
  } else {
   dc.DrawText(ft, new Point(endPt.X - ft.Width * 0.5, endPt.Y - dotR - ft.Height - 1));
  }
 }

 // Draws the live active route + optional lookahead segments + en-route collectibles on Elden Ring's World Map.
 public static void DrawWorldMapOverlay(
  DrawingContext dc,
  MapView view,
  double w, double h, double margin, double topBound, double bottomBound,
  WorldToMapProjector projector,
  OfflineRoute? route,
  string playerMap,
  float[]? playerPos,
  IReadOnlyList<EnRouteItem> enRouteItems,
  MapRouteConfig cfg,
  Func<string, double, Brush, FormattedText> makeText,
  IReadOnlyList<RouteSegment>? segments = null) {
  var preset = MapRouteConfig.NormalizePreset(cfg.preset);
  if (preset == "off" || !cfg.worldMapLine) return;

  double baseW = Math.Clamp(2.6 + Math.Log2(Math.Max(1.0, view.zoom)) * 0.7, 2.2, 5.0) * cfg.lineWidthMul;

  // Draw lookahead secondary segments first so the active primary segment always sits on top.
  if (segments is { Count: > 1 }) {
   for (int sIdx = segments.Count - 1; sIdx >= 1; sIdx--) {
    var seg = segments[sIdx];
    if (seg.points is not { Length: >= 2 }) continue;
    var spList = new List<Point>(seg.points.Length);
    int segPage = -1;
    bool segVis = false;
    for (int i = 0; i < seg.points.Length; i++) {
     var pt = seg.points[i];
     if (!projector.TryProject(seg.map, pt[0], pt[2], out var u, out var v, out var pg)) continue;
     if (segPage < 0) segPage = pg;
     if (pg != view.page) break;
     var sp = GuideMapOverlay.Project(new GuideMapPoint("", "", "", u, v, pg, pt[1], seg.map, "route", "", ""), view, w, h);
     spList.Add(sp);
     if (sp.X >= margin - 40 && sp.X <= w - margin + 40 && sp.Y >= topBound - 40 && sp.Y <= bottomBound + 40) segVis = true;
    }
    if (segPage == view.page && spList.Count >= 2 && segVis) {
     DrawSecondarySegment(dc, spList, seg.index, baseW, cfg.opacity, isWorldMap: true, seg.title, makeText);
    }
   }
  }

  if (route?.points is { Length: >= 2 } rpts) {
   var screenPts = new List<Point>(rpts.Length);
   var segActions = preset == "C" ? new List<string?>(rpts.Length) : null;
   int routePage = -1;
   bool anyVisible = false;
   for (int i = 0; i < rpts.Length; i++) {
    var pt = rpts[i];
    if (!projector.TryProject(route.map, pt[0], pt[2], out var u, out var v, out var pg)) continue;
    if (routePage < 0) routePage = pg;
    if (pg != view.page) break;
    var sp = GuideMapOverlay.Project(new GuideMapPoint("", "", "", u, v, pg, pt[1], route.map, "route", "", ""), view, w, h);
    screenPts.Add(sp);
    if (sp.X >= margin - 40 && sp.X <= w - margin + 40 && sp.Y >= topBound - 40 && sp.Y <= bottomBound + 40) anyVisible = true;
    if (segActions != null && i > 0) segActions.Add(ClassifySegmentAction(rpts[i - 1], pt, route.actions));
   }

   if (routePage == view.page && screenPts.Count >= 2 && anyVisible) {
    int playerSeg = 0;
    if (playerPos is { Length: 3 } && WorldToMapProjector.TryToRouteFrame(playerMap, playerPos, route.map, out var pwx, out _, out var pwz)) {
     var (dXZ, _, segIdx) = EnRouteEvaluator.ClosestPointOnPolylineXZ(pwx, pwz, rpts);
     if (dXZ <= 30.0) playerSeg = Math.Clamp(segIdx, 0, screenPts.Count - 2);
    }

    DrawPolylineWithChevrons(dc, screenPts, segActions, playerSeg, preset, baseW, cfg.opacity, 54.0, 5.5);

    // Tactical action node dots on World Map (Preset C)
    if (preset == "C" && route.actions is { Length: > 0 }) {
     foreach (var act in route.actions) {
      if (act.from is not { Length: 3 }) continue;
      if (!projector.TryProject(route.map, act.from[0], act.from[2], out var au, out var av, out var apg) || apg != view.page) continue;
      var ap = GuideMapOverlay.Project(new GuideMapPoint("", "", "", au, av, apg, act.from[1], route.map, "act", "", ""), view, w, h);
      var c = ActionColor(act.kind);
      dc.DrawEllipse(FrozenBrush(Alpha(240, cfg.opacity), c.R, c.G, c.B), FrozenPen(FrozenBrush(230, 10, 14, 20), 1.4), ap, 4.2, 4.2);
     }
    }

    // Target endpoint pulse ring
    var endPt = screenPts[^1];
    dc.DrawEllipse(FrozenBrush(Alpha(90, cfg.opacity), 255, 215, 80), FrozenPen(FrozenBrush(Alpha(235, cfg.opacity), 255, 224, 110), 1.8), endPt, 6.5, 6.5);
   }
  }

  // En-route collectibles on World Map
  if (cfg.enRouteItems && enRouteItems.Count > 0) {
   int drawn = 0;
   foreach (var item in enRouteItems.OrderBy(x => x.tier).ThenBy(x => x.routeDistXZ)) {
    if (drawn >= 48) break;
    if (item.tier == EnRouteTier.Far && preset != "B") continue;
    if (!projector.TryProject(item.map, item.wx, item.wz, out var iu, out var iv, out var ipg) || ipg != view.page) continue;
    if (iu < view.minU || iu > view.maxU || iv < view.minV || iv > view.maxV) continue;
    var sp = GuideMapOverlay.Project(new GuideMapPoint("", "", "", iu, iv, ipg, item.wy, item.map, "item", "", ""), view, w, h);
    if (sp.X < margin || sp.X > w - margin || sp.Y < topBound || sp.Y > bottomBound) continue;
    DrawEnRouteMarker(dc, sp, item, preset, cfg.opacity, isWorldMap: true, makeText);
    drawn++;
   }
  }
 }

 // Draws the live active route + optional lookahead segments + en-route collectibles clipped inside JourneyHUD's minimap circle/square.
 public static void DrawMinimapOverlay(
  DrawingContext dc,
  Point center,
  double radius,
  bool isRound,
  double rangeMeters,
  bool rotate,
  double headingRad,
  OfflineRoute? route,
  string playerMap,
  float[]? playerPos,
  IReadOnlyList<EnRouteItem> enRouteItems,
  MapRouteConfig cfg,
  Func<string, double, Brush, FormattedText> makeText,
  IReadOnlyList<RouteSegment>? segments = null) {
  var preset = MapRouteConfig.NormalizePreset(cfg.preset);
  if (preset == "off" || !cfg.minimapLine || playerPos is not { Length: 3 } || radius < 20 || rangeMeters < 10) return;

  var frameMap = route?.points is { Length: >= 2 }
   ? route.map
   : (playerMap.StartsWith("m60_", StringComparison.Ordinal) ? "m60_00_00_00"
      : playerMap.StartsWith("m61_", StringComparison.Ordinal) ? "m61_00_00_00" : playerMap);

  if (!WorldToMapProjector.TryToRouteFrame(playerMap, playerPos, frameMap, out var pwx, out _, out var pwz)) return;

  double cosR = rotate ? Math.Cos(headingRad) : 1.0;
  double sinR = rotate ? Math.Sin(headingRad) : 0.0;
  double pxPerMeter = radius / rangeMeters;

  Point ToMini(double wx, double wz) {
   double dx = wx - pwx;
   double dz = wz - pwz; // +Z is North -> up (-Y on screen)
   double rx = rotate ? (dx * cosR - dz * sinR) : dx;
   double rz = rotate ? (dx * sinR + dz * cosR) : dz;
   return new Point(center.X + rx * pxPerMeter, center.Y - rz * pxPerMeter);
  }

  Geometry clip = isRound
   ? new EllipseGeometry(center, Math.Max(10, radius - 2.5), Math.Max(10, radius - 2.5))
   : new RectangleGeometry(new Rect(center.X - radius + 2.5, center.Y - radius + 2.5, Math.Max(20, (radius - 2.5) * 2), Math.Max(20, (radius - 2.5) * 2)));
  clip.Freeze();
  dc.PushClip(clip);

  try {
   double lineW = Math.Clamp(radius * 0.022, 2.0, 3.6) * cfg.lineWidthMul;

   // 0. Draw lookahead secondary segments first so the active primary segment sits on top
   if (segments is { Count: > 1 }) {
    for (int sIdx = segments.Count - 1; sIdx >= 1; sIdx--) {
     var seg = segments[sIdx];
     if (seg.points is not { Length: >= 2 } || seg.map != frameMap) continue;
     var smPts = new List<Point>(seg.points.Length);
     for (int i = 0; i < seg.points.Length; i++) smPts.Add(ToMini(seg.points[i][0], seg.points[i][2]));
     DrawSecondarySegment(dc, smPts, seg.index, lineW, cfg.opacity, isWorldMap: false, seg.title, makeText);
    }
   }

   // 1. Active route polyline
   if (route?.points is { Length: >= 2 } rpts) {
    var miniPts = new List<Point>(rpts.Length);
    var segActions = preset == "C" ? new List<string?>(rpts.Length) : null;
    for (int i = 0; i < rpts.Length; i++) {
     var pt = rpts[i];
     miniPts.Add(ToMini(pt[0], pt[2]));
     if (segActions != null && i > 0) segActions.Add(ClassifySegmentAction(rpts[i - 1], pt, route.actions));
    }
    var (dXZ, _, segIdx) = EnRouteEvaluator.ClosestPointOnPolylineXZ(pwx, pwz, rpts);
    int fadeBefore = dXZ <= 25.0 ? Math.Clamp(segIdx, 0, miniPts.Count - 2) : 0;

    // Also draw a subtle dashed connector if player drifted > 4m from the polyline
    if (dXZ >= 4.0 && dXZ <= rangeMeters * 0.9) {
     var attachPt = miniPts[Math.Clamp(segIdx, 0, miniPts.Count - 1)];
     var dashPen = FrozenPen(FrozenBrush(Alpha(170, cfg.opacity), 140, 240, 255), 1.4, dash: DashStyles.Dash);
     dc.DrawLine(dashPen, center, attachPt);
    }

    DrawPolylineWithChevrons(dc, miniPts, segActions, fadeBefore, preset, lineW, cfg.opacity, 32.0, 4.6);

    // Tactical action node dots on Minimap (Preset C)
    if (preset == "C" && route.actions is { Length: > 0 }) {
     foreach (var act in route.actions) {
      if (act.from is not { Length: 3 }) continue;
      var ap = ToMini(act.from[0], act.from[2]);
      if ((ap - center).Length > radius + 8) continue;
      var c = ActionColor(act.kind);
      dc.DrawEllipse(FrozenBrush(Alpha(245, cfg.opacity), c.R, c.G, c.B), FrozenPen(FrozenBrush(230, 8, 12, 18), 1.2), ap, 3.6, 3.6);
     }
    }

    // Target dot if inside minimap
    var endPt = miniPts[^1];
    if ((endPt - center).Length <= radius + 4) {
     dc.DrawEllipse(FrozenBrush(Alpha(240, cfg.opacity), 255, 215, 75), FrozenPen(FrozenBrush(230, 12, 16, 22), 1.5), endPt, 4.8, 4.8);
    }
   }

   // 2. En-route collectibles inside minimap
   if (cfg.enRouteItems && enRouteItems.Count > 0) {
    int drawn = 0;
    foreach (var item in enRouteItems.OrderBy(x => x.tier).ThenBy(x => x.routeDistXZ)) {
     if (drawn >= 32) break;
     if (item.map != frameMap) continue;
     if (item.tier == EnRouteTier.Far && preset != "B") continue;
     var mp = ToMini(item.wx, item.wz);
     if ((mp - center).Length > radius - 4) continue;
     DrawEnRouteMarker(dc, mp, item, preset, cfg.opacity, isWorldMap: false, makeText);
     drawn++;
    }
   }
  } finally {
   dc.Pop();
  }
 }
}

sealed class MinimapRouteOverlay : Window {
 readonly MiniCanvas canvas = new();
 readonly DispatcherTimer timer;
 bool stopping;
 bool externalHidden;
 Func<bool> isWorldMapOpen;
 MapRouteConfig config;
 DateTime lastConfigCheckUtc = DateTime.MinValue;
 DateTime lastConfigMtime = DateTime.MinValue;

 OfflineRoute? activeRoute;
 IReadOnlyList<RouteSegment> activeSegments = Array.Empty<RouteSegment>();
 string playerMap = "";
 float[]? playerPos;
 double headingRad;
 IReadOnlyList<EnRouteItem> enRouteItems = Array.Empty<EnRouteItem>();
 DateTime lastStateUtc = DateTime.MinValue;
 JourneyMinimapSettings lastJourney = new(false, false, 1345, 646, 125, 1.0, 100, false, "Round", true, false, "", "");
 string lastDrawSig = "";
 Process? cachedGame;
 int cachedGamePid;
 IntPtr cachedGameHwnd;
 long lastGameProbeMs = -10_000;
 long lastJourneyCheckMs = -10_000;
 int lastJourneyPid;
 long lastDpiCheckMs = -10_000;
 double cachedDpiX = 1.0, cachedDpiY = 1.0, cachedPixelsPerDip = 1.0;

 public bool JourneyHudInstalled => lastJourney.installed;
 public JourneyMinimapSettings CurrentJourneySettings => lastJourney;
 public MapRouteConfig CurrentConfig => config;

 public MinimapRouteOverlay(Func<bool> isWorldMapOpenProbe) {
  isWorldMapOpen = isWorldMapOpenProbe;
  config = MapRouteConfig.Load(Hud.Root);
  RouteChainBuilder.OrderDebugMode = config.orderDebugMode;
  Title = UiI18n.T("赐福引路 · 小地图路线", "GraceTrail · Minimap Route");
  WindowStyle = WindowStyle.None;
  ResizeMode = ResizeMode.NoResize;
  AllowsTransparency = true;
  Background = Brushes.Transparent;
  Topmost = true;
  ShowInTaskbar = false;
  ShowActivated = false;
  Focusable = false;
  IsHitTestVisible = false;
  Content = canvas;
  SourceInitialized += (_, _) => {
   var h = new WindowInteropHelper(this).Handle;
   SetWindowLongPtr(h, -20, (IntPtr)(GetWindowLongPtr(h, -20).ToInt64() | 0x08000000 | 0x20 | 0x80));
  };
  timer = new DispatcherTimer(DispatcherPriority.Background) { Interval = TimeSpan.FromMilliseconds(100) };
  timer.Tick += (_, _) => Tick();
  timer.Start();
  Closed += (_, _) => { stopping = true; timer.Stop(); DisposeCachedGame(); };
 }

 void DisposeCachedGame() {
  try { cachedGame?.Dispose(); } catch { }
  cachedGame = null;
  cachedGamePid = 0;
  cachedGameHwnd = IntPtr.Zero;
 }

 Process? ResolveLiveGame(long nowMs, out IntPtr hwnd) {
  if (cachedGame != null && nowMs - lastGameProbeMs < 2500) {
   try {
    if (!cachedGame.HasExited) {
     if (cachedGameHwnd == IntPtr.Zero) cachedGameHwnd = cachedGame.MainWindowHandle;
     hwnd = cachedGameHwnd;
     return cachedGame;
    }
   } catch { }
   DisposeCachedGame();
  }
  lastGameProbeMs = nowMs;
  DisposeCachedGame();
  var found = KnownBuilds.FirstLiveGame();
  if (found != null) {
   cachedGame = found;
   try {
    cachedGamePid = found.Id;
    cachedGameHwnd = found.MainWindowHandle;
   } catch {
    DisposeCachedGame();
    hwnd = IntPtr.Zero;
    return null;
   }
  }
  hwnd = cachedGameHwnd;
  return cachedGame;
 }

 public void SetConfig(MapRouteConfig cfg, bool persist = true) {
  config = cfg with { preset = MapRouteConfig.NormalizePreset(cfg.preset) };
  RouteChainBuilder.OrderDebugMode = config.orderDebugMode;
  if (persist) MapRouteConfig.Save(Hud.Root, config);
  lastDrawSig = "";
 }

 public void SetExternalHidden(bool hidden) {
  if (externalHidden != hidden) {
   externalHidden = hidden;
   lastDrawSig = "";
  }
 }

 public void UpdateState(OfflineRoute? route, string map, float[]? pos, IReadOnlyList<EnRouteItem> items, double forwardYawRad = 0, IReadOnlyList<RouteSegment>? segments = null) {
  activeRoute = route;
  activeSegments = segments ?? Array.Empty<RouteSegment>();
  playerMap = map ?? "";
  playerPos = pos;
  enRouteItems = items;
  headingRad = forwardYawRad;
  lastStateUtc = DateTime.UtcNow;
 }

 public void ClearState() {
  activeRoute = null;
  activeSegments = Array.Empty<RouteSegment>();
  playerPos = null;
  enRouteItems = Array.Empty<EnRouteItem>();
  lastStateUtc = DateTime.MinValue;
  lastDrawSig = "";
  canvas.Clear();
  if (IsVisible) Hide();
 }

 void PollConfigHotReload() {
  var now = DateTime.UtcNow;
  if ((now - lastConfigCheckUtc).TotalMilliseconds < 500) return;
  lastConfigCheckUtc = now;
  var path = Path.Combine(Hud.Root, "map-route-overlay.json");
  try {
   if (File.Exists(path)) {
    var mtime = File.GetLastWriteTimeUtc(path);
    if (mtime != lastConfigMtime) {
     lastConfigMtime = mtime;
     config = MapRouteConfig.Load(Hud.Root);
     RouteChainBuilder.OrderDebugMode = config.orderDebugMode;
     lastDrawSig = "";
    }
   }
  } catch { }
 }

 void HideClean() {
  lastDrawSig = "";
  canvas.Clear();
  if (IsVisible) Hide();
 }

 void Tick() {
  if (stopping) return;
  try {
   PollConfigHotReload();
   if (config.preset == "off" || !config.minimapLine || externalHidden || isWorldMapOpen()) {
    HideClean();
    return;
   }

   long nowMs = Environment.TickCount64;
   var game = ResolveLiveGame(nowMs, out var hwnd);
   if (game == null) {
    lastJourney = new(false, false, 1345, 646, 125, 1.0, 100, false, "Round", true, false, "", "");
    lastJourneyPid = 0;
    HideClean();
    return;
   }

   // Strict auto-detection: skip completely when JourneyHUD.dll is not loaded in eldenring.exe
   if (cachedGamePid != lastJourneyPid || nowMs - lastJourneyCheckMs >= 2000) {
    lastJourneyPid = cachedGamePid;
    lastJourneyCheckMs = nowMs;
    lastJourney = JourneyHudDetector.Detect(game);
   }
   var jh = lastJourney;
   if (!jh.installed || !jh.enabled) {
    HideClean();
    return;
   }

   if (hwnd == IntPtr.Zero || GetForegroundWindow() != hwnd || IsIconic(hwnd)) {
    HideClean();
    return;
   }

   if (DateTime.UtcNow - lastStateUtc > TimeSpan.FromSeconds(3) || playerPos is not { Length: 3 }) {
    HideClean();
    return;
   }

   if (jh.hideAtRoundtable && playerMap == "m11_10_00_00") {
    HideClean();
    return;
   }
   if (jh.hideInCaves && (playerMap.StartsWith("m30_", StringComparison.Ordinal) || playerMap.StartsWith("m31_", StringComparison.Ordinal) || playerMap.StartsWith("m32_", StringComparison.Ordinal))) {
    HideClean();
    return;
   }

   bool hasSomethingToDraw = activeRoute?.points is { Length: >= 2 } || (config.enRouteItems && enRouteItems.Count > 0);
   if (!hasSomethingToDraw) {
    HideClean();
    return;
   }

   if (!GetClientRect(hwnd, out var rect) || rect.right < 200 || rect.bottom < 200) {
    HideClean();
    return;
   }
   var origin = new NativePoint();
   if (!ClientToScreen(hwnd, ref origin)) {
    HideClean();
    return;
   }

   var (cxPx, cyPx, rPx) = JourneyHudDetector.ComputeScreenGeometry(jh, rect.right, rect.bottom, config);
   double padPx = rPx + 8.0 * (rect.bottom / 1080.0);
   if (nowMs - lastDpiCheckMs >= 2000) {
    lastDpiCheckMs = nowMs;
    var dpi = VisualTreeHelper.GetDpi(this);
    cachedDpiX = dpi.DpiScaleX > 0 ? dpi.DpiScaleX : 1.0;
    cachedDpiY = dpi.DpiScaleY > 0 ? dpi.DpiScaleY : 1.0;
    cachedPixelsPerDip = dpi.PixelsPerDip > 0 ? dpi.PixelsPerDip : 1.0;
   }
   double winLeft = (origin.x + cxPx - padPx) / cachedDpiX;
   double winTop = (origin.y + cyPx - padPx) / cachedDpiY;
   double winW = (2.0 * padPx) / cachedDpiX;
   double winH = (2.0 * padPx) / cachedDpiY;
   double rDip = rPx / cachedDpiX;
   double range = config.minimapRangeOverride is double ov and >= 15 and <= 500 ? ov : jh.range;

   // Suppress redundant repaints when stationary (0.5m pos, ~5.7deg yaw)
   int pxQ = (int)MathF.Round(playerPos[0] * 2f);
   int pzQ = (int)MathF.Round(playerPos[2] * 2f);
   int yawQ = jh.rotate ? (int)Math.Round(headingRad * 10.0) : 0;
   int segPts = 0;
   for (int si = 0; si < activeSegments.Count; si++) segPts += activeSegments[si].points?.Length ?? 0;
   var sig = $"{winLeft:F1},{winTop:F1},{winW:F1}|{playerMap}|{pxQ},{pzQ},{yawQ}|{activeRoute?.goalId}:{activeRoute?.points?.Length ?? 0}|{activeSegments.Count}:{segPts}|{enRouteItems.Count}|{config.preset}|{range:F1}|{config.enRouteItems}|{config.lineWidthMul:F2}|{config.opacity:F2}|{jh.shape}";
   if (sig == lastDrawSig && IsVisible) return;
   lastDrawSig = sig;

   if (Math.Abs(Left - winLeft) > 0.5) Left = winLeft;
   if (Math.Abs(Top - winTop) > 0.5) Top = winTop;
   if (Math.Abs(Width - winW) > 0.5) Width = winW;
   if (Math.Abs(Height - winH) > 0.5) Height = winH;

   canvas.Set(
    new Point(winW * 0.5, winH * 0.5),
    rDip,
    !string.Equals(jh.shape, "Square", StringComparison.OrdinalIgnoreCase),
    range,
    jh.rotate,
    headingRad,
    activeRoute,
    playerMap,
    playerPos,
    enRouteItems,
    config,
    cachedPixelsPerDip,
    activeSegments);

   if (!IsVisible) Show();
  } catch {
   HideClean();
  }
 }

 sealed class MiniCanvas : FrameworkElement {
  bool active;
  Point center;
  double radius, range, headingRad;
  bool isRound, rotate;
  OfflineRoute? route;
  IReadOnlyList<RouteSegment> segments = Array.Empty<RouteSegment>();
  string playerMap = "";
  float[]? playerPos;
  IReadOnlyList<EnRouteItem> enRoute = Array.Empty<EnRouteItem>();
  MapRouteConfig cfg = new();
  double pixelsPerDip = 1.0;
  string cachedLangKey = "";
  CultureInfo cachedCulture = CultureInfo.GetCultureInfo("zh-CN");
  string cachedFontName = "";
  Typeface? cachedTypeface;

  public void Set(Point c, double r, bool round, double rng, bool rot, double yaw, OfflineRoute? rt, string pm, float[]? pp, IReadOnlyList<EnRouteItem> er, MapRouteConfig cf, double ppd, IReadOnlyList<RouteSegment>? segs = null) {
   active = true; center = c; radius = r; isRound = round; range = rng; rotate = rot; headingRad = yaw;
   route = rt; segments = segs ?? Array.Empty<RouteSegment>(); playerMap = pm; playerPos = pp; enRoute = er; cfg = cf; pixelsPerDip = ppd > 0 ? ppd : 1.0;
   InvalidateVisual();
  }

  public void Clear() {
   if (!active) return;
   active = false;
   InvalidateVisual();
  }

  FormattedText MakeText(string s, double size, Brush color) {
   var langKey = UiI18n.IsEnglish ? "en-US" : "zh-CN";
   if (langKey != cachedLangKey) { cachedLangKey = langKey; cachedCulture = CultureInfo.GetCultureInfo(langKey); }
   var fontName = UiI18n.FontName;
   if (cachedTypeface == null || fontName != cachedFontName) { cachedFontName = fontName; cachedTypeface = new Typeface(fontName); }
   return new(s, cachedCulture, FlowDirection.LeftToRight, cachedTypeface, size, color, pixelsPerDip);
  }

  protected override void OnRender(DrawingContext dc) {
   base.OnRender(dc);
   if (!active) return;
   MapRoutePainter.DrawMinimapOverlay(dc, center, radius, isRound, range, rotate, headingRad, route, playerMap, playerPos, enRoute, cfg, MakeText, segments);
  }
 }

 [StructLayout(LayoutKind.Sequential)] struct NativeRect { public int left, top, right, bottom; }
 [StructLayout(LayoutKind.Sequential)] struct NativePoint { public int x, y; }
 [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
 [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr h, out NativeRect r);
 [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr h, ref NativePoint p);
 [DllImport("user32.dll")] static extern IntPtr GetWindowLongPtr(IntPtr h, int n);
 [DllImport("user32.dll")] static extern IntPtr SetWindowLongPtr(IntPtr h, int n, IntPtr v);
}
