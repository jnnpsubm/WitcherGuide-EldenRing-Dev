using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.Json;

namespace GuideTestHud;

enum EnRouteTier {
 Easy = 0,           // Same-layer & right beside route (green)
 Detour = 1,         // Short detour / small vertical delta (amber)
 DifferentLayer = 2, // Large vertical delta above/below route (cool gray + ↑/↓ meters)
 Far = 3             // Outside route corridor, within minimap radar radius (Preset B only)
}

sealed record RouteSegment(
 int index,
 string goalId,
 string title,
 string map,
 float[] target,
 float[][] points,
 OfflineAction[] actions,
 double lengthM
);

sealed record ChainLookaheadCandidate(WorldTarget target, string title);

static class RouteChainBuilder {
 public const int MaxSegments = 4;
 public const int DebugMaxSegments = 10;
 public const int MaxTotalPoints = 3600;
 public const int DebugMaxTotalPoints = 12000;
 public const int MaxTotalActions = 120;
 public const int DebugMaxTotalActions = 300;
 public const double MaxTotalDistanceM = 2500.0;
 public const double DebugMaxTotalDistanceM = 8000.0;
 public const int MaxWireJsonBytes = 220_000;
 public static volatile bool OrderDebugMode;
 public static volatile bool PlaybackActive;
 public static volatile bool HoverPreviewActive;
 public static int MaxSegmentsFor(bool orderDebug) => orderDebug ? DebugMaxSegments : MaxSegments;
 public static int MaxTotalPointsFor(bool orderDebug) => orderDebug ? DebugMaxTotalPoints : MaxTotalPoints;
 public static int MaxTotalActionsFor(bool orderDebug) => orderDebug ? DebugMaxTotalActions : MaxTotalActions;
 public static double MaxTotalDistanceMFor(bool orderDebug) => orderDebug ? DebugMaxTotalDistanceM : MaxTotalDistanceM;

 public static double PolylineLengthM(float[][]? points) {
  if (points is not { Length: >= 2 }) return 0.0;
  double sum = 0.0;
  for (int i = 0; i < points.Length - 1; i++) {
   var a = points[i];
   var b = points[i + 1];
   if (a is not { Length: 3 } || b is not { Length: 3 }) continue;
   double dx = b[0] - a[0], dy = b[1] - a[1], dz = b[2] - a[2];
   sum += Math.Sqrt(dx * dx + dy * dy + dz * dz);
  }
  return sum;
 }

 public static RouteSegment FromRoute(OfflineRoute route, string title = "", int index = 0) =>
  new(index, route.goalId, title, route.map, route.target, route.points, route.actions ?? Array.Empty<OfflineAction>(), PolylineLengthM(route.points));

 static bool SameFrame(string a, string b) =>
  string.Equals(a, b, StringComparison.Ordinal) ||
  (a.StartsWith("m60_", StringComparison.Ordinal) && b.StartsWith("m60_", StringComparison.Ordinal)) ||
  (a.StartsWith("m61_", StringComparison.Ordinal) && b.StartsWith("m61_", StringComparison.Ordinal));

 public static bool PointsClose(float[] a, float[] b, double eps = 0.05) {
  double dx = a[0] - b[0], dy = a[1] - b[1], dz = a[2] - b[2];
  return dx * dx + dy * dy + dz * dz <= eps * eps;
 }

 // Concatenates the primary active route with contiguous lookahead legs while keeping
 // primary goalId/map/target intact so the existing v45 native renderer draws all segments
 // without requiring any Rust DLL protocol change. Stops cleanly at any cap or map break.
 public static OfflineRoute ConcatenateForWire(OfflineRoute primary, IReadOnlyList<RouteSegment>? extras) {
  if (extras == null || extras.Count == 0 || primary.points is not { Length: >= 2 }) return primary;
  var pts = new List<float[]>(primary.points.Length + 256);
  pts.AddRange(primary.points);
  var acts = new List<OfflineAction>(primary.actions?.Length ?? 0);
  if (primary.actions != null) acts.AddRange(primary.actions);
  double totalDist = PolylineLengthM(primary.points);
  int usedSegs = 1;
  foreach (var seg in extras) {
   if (usedSegs >= MaxSegments) break;
   if (seg.index <= 0 || seg.points is not { Length: >= 2 }) continue;
   if (!string.Equals(seg.map, primary.map, StringComparison.Ordinal) && !SameFrame(seg.map, primary.map)) break;
   if (!string.Equals(seg.map, primary.map, StringComparison.Ordinal)) break;
   bool skipFirst = PointsClose(pts[^1], seg.points[0]);
   int addPts = seg.points.Length - (skipFirst ? 1 : 0);
   if (pts.Count + addPts > MaxTotalPoints) break;
   int addActs = seg.actions?.Length ?? 0;
   if (acts.Count + addActs > MaxTotalActions) break;
   double addDist = seg.lengthM > 0 ? seg.lengthM : PolylineLengthM(seg.points);
   if (totalDist + addDist > MaxTotalDistanceM) break;
   for (int i = skipFirst ? 1 : 0; i < seg.points.Length; i++) pts.Add(seg.points[i]);
   if (seg.actions != null && seg.actions.Length > 0) acts.AddRange(seg.actions);
   totalDist += addDist;
   usedSegs++;
  }
  if (usedSegs == 1) return primary;
  var merged = primary with { points = pts.ToArray(), actions = acts.ToArray() };
  try {
   if (JsonSerializer.SerializeToUtf8Bytes(merged).Length > MaxWireJsonBytes) return primary;
  } catch {
   return primary;
  }
  return merged;
 }
}

sealed record EnRouteItem(
 string id,
 string stepId,
 string title,
 string map,
 float wx,
 float wy,
 float wz,
 double routeDistXZ,
 double routeDeltaY,
 double playerDeltaY,
 EnRouteTier tier,
 string schedule,
 bool stateKnown
);

sealed record MapRouteConfig(
 string preset = "A",             // "A", "B", "C", "D", "off"
 bool worldMapLine = true,
 bool minimapLine = true,
 bool enRouteItems = true,
 double? minimapRangeOverride = null,
 double minimapOffsetDx = 0.0,    // physical px @ 1080p reference
 double minimapOffsetDy = 0.0,
 double minimapScaleMul = 1.0,
 double enRouteMaxHorizM = 18.0,
 double enRouteMaxVertM = 4.0,
 double nearMaxHorizM = 35.0,
 double nearMaxVertM = 8.0,
 double lineWidthMul = 1.0,
 double opacity = 0.92,
 bool orderDebugMode = false
) {
 public static string NormalizePreset(string? p) => (p ?? "A").Trim().ToUpperInvariant() switch {
  "A" => "A",
  "B" => "B",
  "C" => "C",
  "D" => "D",
  "OFF" => "off",
  _ => "A"
 };

 public static MapRouteConfig Load(string root) {
  var path = Path.Combine(root, "map-route-overlay.json");
  try {
   if (File.Exists(path)) {
    var cfg = JsonSerializer.Deserialize<MapRouteConfig>(File.ReadAllText(path));
    if (cfg != null) return cfg with {
     preset = NormalizePreset(cfg.preset),
     minimapScaleMul = Math.Clamp(cfg.minimapScaleMul, 0.25, 4.0),
     enRouteMaxHorizM = Math.Clamp(cfg.enRouteMaxHorizM, 3.0, 120.0),
     enRouteMaxVertM = Math.Clamp(cfg.enRouteMaxVertM, 1.0, 40.0),
     nearMaxHorizM = Math.Clamp(cfg.nearMaxHorizM, 5.0, 180.0),
     nearMaxVertM = Math.Clamp(cfg.nearMaxVertM, 2.0, 60.0),
     lineWidthMul = Math.Clamp(cfg.lineWidthMul, 0.4, 3.0),
     opacity = Math.Clamp(cfg.opacity, 0.15, 1.0)
    };
   }
  } catch { }
  return new MapRouteConfig();
 }

 public static void Save(string root, MapRouteConfig cfg) {
  try {
   var path = Path.Combine(root, "map-route-overlay.json");
   var json = JsonSerializer.Serialize(cfg with { preset = NormalizePreset(cfg.preset) }, new JsonSerializerOptions { WriteIndented = true });
   HudUiPerf.WriteTextAtomicAsync(path, json);
  } catch { }
 }
}

sealed record JourneyMinimapSettings(
 bool installed,
 bool enabled,
 double offsetX,
 double offsetY,
 double size,
 double scale,
 double range,
 bool rotate,
 string shape,
 bool hideAtRoundtable,
 bool hideInCaves,
 string dllPath,
 string tomlPath
);

static class JourneyHudDetector {
 static readonly object cacheLock = new();
 static DateTime lastProbeUtc = DateTime.MinValue;
 static int cachedPid;
 static string cachedDllPath = "";
 static string cachedTomlPath = "";
 static DateTime cachedTomlMtime = DateTime.MinValue;
 static JourneyMinimapSettings cachedSettings = NotInstalled();

 static JourneyMinimapSettings NotInstalled() => new(false, false, 1345, 646, 125, 1.0, 100, false, "Round", true, false, "", "");

 public static JourneyMinimapSettings Detect(Process? gameProcess) {
  if (gameProcess == null) return NotInstalled();
  lock (cacheLock) {
   var now = DateTime.UtcNow;
   int pid;
   try {
    if (gameProcess.HasExited) { cachedPid = 0; cachedDllPath = ""; cachedSettings = NotInstalled(); return cachedSettings; }
    pid = gameProcess.Id;
   } catch {
    return NotInstalled();
   }

   bool needModuleScan = pid != cachedPid || (now - lastProbeUtc).TotalSeconds >= 3.0;
   if (needModuleScan) {
    lastProbeUtc = now;
    cachedPid = pid;
    var foundDll = FindLoadedModulePath(pid, "JourneyHUD.dll");
    if (!string.Equals(foundDll, cachedDllPath, StringComparison.OrdinalIgnoreCase)) {
     cachedDllPath = foundDll ?? "";
     cachedTomlPath = string.IsNullOrEmpty(cachedDllPath) ? "" : Path.Combine(Path.GetDirectoryName(cachedDllPath) ?? "", "JourneyHUD.toml");
     cachedTomlMtime = DateTime.MinValue;
    }
   }

   if (string.IsNullOrEmpty(cachedDllPath)) {
    cachedSettings = NotInstalled();
    return cachedSettings;
   }

   try {
    if (!string.IsNullOrEmpty(cachedTomlPath) && File.Exists(cachedTomlPath)) {
     var mtime = File.GetLastWriteTimeUtc(cachedTomlPath);
     if (mtime != cachedTomlMtime || !cachedSettings.installed) {
      cachedTomlMtime = mtime;
      cachedSettings = ParseToml(File.ReadAllText(cachedTomlPath), cachedDllPath, cachedTomlPath);
     }
    } else if (!cachedSettings.installed) {
     cachedSettings = new JourneyMinimapSettings(true, true, 1345, 646, 125, 1.0, 100, false, "Round", true, false, cachedDllPath, cachedTomlPath);
    }
   } catch {
    if (!cachedSettings.installed) {
     cachedSettings = new JourneyMinimapSettings(true, true, 1345, 646, 125, 1.0, 100, false, "Round", true, false, cachedDllPath, cachedTomlPath);
    }
   }
   return cachedSettings;
  }
 }

 internal static JourneyMinimapSettings ParseToml(string text, string dllPath, string tomlPath) {
  bool enabled = true, rotate = false, hideAtRoundtable = true, hideInCaves = false;
  double offsetX = 1345, offsetY = 646, size = 125, scale = 1.0, range = 100;
  string shape = "Round";
  string section = "";
  foreach (var raw in text.Split('\n')) {
   var line = StripTomlComment(raw).Trim();
   if (line.Length == 0) continue;
   if (line.StartsWith('[') && line.EndsWith(']')) {
    section = line[1..^1].Trim();
    continue;
   }
   var eq = line.IndexOf('=');
   if (eq <= 0) continue;
   var key = line[..eq].Trim();
   var val = line[(eq + 1)..].Trim().Trim('"');
   if (section.Equals("Minimap", StringComparison.OrdinalIgnoreCase)) {
    if (key.Equals("Enabled", StringComparison.OrdinalIgnoreCase) && bool.TryParse(val, out var bEn)) enabled = bEn;
    else if (key.Equals("OffsetX", StringComparison.OrdinalIgnoreCase) && double.TryParse(val, NumberStyles.Float, CultureInfo.InvariantCulture, out var ox)) offsetX = ox;
    else if (key.Equals("OffsetY", StringComparison.OrdinalIgnoreCase) && double.TryParse(val, NumberStyles.Float, CultureInfo.InvariantCulture, out var oy)) offsetY = oy;
    else if (key.Equals("Size", StringComparison.OrdinalIgnoreCase) && double.TryParse(val, NumberStyles.Float, CultureInfo.InvariantCulture, out var sz)) size = Math.Clamp(sz, 30, 400);
    else if (key.Equals("Scale", StringComparison.OrdinalIgnoreCase) && double.TryParse(val, NumberStyles.Float, CultureInfo.InvariantCulture, out var sc)) scale = Math.Clamp(sc, 0.1, 10.0);
    else if (key.Equals("Range", StringComparison.OrdinalIgnoreCase) && double.TryParse(val, NumberStyles.Float, CultureInfo.InvariantCulture, out var rg)) range = Math.Clamp(rg, 15, 500);
    else if (key.Equals("Rotate", StringComparison.OrdinalIgnoreCase) && bool.TryParse(val, out var rot)) rotate = rot;
    else if (key.Equals("Shape", StringComparison.OrdinalIgnoreCase) && !string.IsNullOrWhiteSpace(val)) shape = val;
   } else if (section.Equals("Minimap.Hide", StringComparison.OrdinalIgnoreCase)) {
    if (key.Equals("AtRoundtable", StringComparison.OrdinalIgnoreCase) && bool.TryParse(val, out var rt)) hideAtRoundtable = rt;
    else if (key.Equals("InCaves", StringComparison.OrdinalIgnoreCase) && bool.TryParse(val, out var cv)) hideInCaves = cv;
   }
  }
  return new JourneyMinimapSettings(true, enabled, offsetX, offsetY, size, scale, range, rotate, shape, hideAtRoundtable, hideInCaves, dllPath, tomlPath);
 }

 static string StripTomlComment(string line) {
  bool inQuotes = false;
  for (int i = 0; i < line.Length; i++) {
   if (line[i] == '"') inQuotes = !inQuotes;
   else if (line[i] == '#' && !inQuotes) return line[..i];
  }
  return line;
 }

 // Verified pixel-exact against 3840x2160 JourneyHUD capture:
 // uiScale = clientHeight / 1080.0
 // radius  = Size * Scale * uiScale
 // centerX = clientWidth - (OffsetX + Size * Scale) * uiScale
 // centerY = (OffsetY + Size * Scale) * uiScale
 internal static (double centerX, double centerY, double radius) ComputeScreenGeometry(
  JourneyMinimapSettings s, double clientWidthPx, double clientHeightPx, MapRouteConfig cfg) {
  var uiScale = clientHeightPx / 1080.0;
  var effR1080 = s.size * s.scale * cfg.minimapScaleMul;
  var radius = effR1080 * uiScale;
  var centerX = clientWidthPx - (s.offsetX + s.size * s.scale) * uiScale + cfg.minimapOffsetDx * uiScale;
  var centerY = (s.offsetY + s.size * s.scale) * uiScale + cfg.minimapOffsetDy * uiScale;
  return (centerX, centerY, radius);
 }

 static string? FindLoadedModulePath(int pid, string moduleName) {
  var hSnap = CreateToolhelp32Snapshot(0x00000008 | 0x00000010, (uint)pid);
  if (hSnap == IntPtr.Zero || hSnap == new IntPtr(-1)) return null;
  try {
   var me = new MODULEENTRY32W { dwSize = (uint)Marshal.SizeOf<MODULEENTRY32W>() };
   if (!Module32FirstW(hSnap, ref me)) return null;
   do {
    if (string.Equals(me.szModule, moduleName, StringComparison.OrdinalIgnoreCase)) {
     return me.szExePath;
    }
   } while (Module32NextW(hSnap, ref me));
   return null;
  } finally {
   CloseHandle(hSnap);
  }
 }

 [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
 struct MODULEENTRY32W {
  public uint dwSize;
  public uint th32ModuleID;
  public uint th32ProcessID;
  public uint GlblcntUsage;
  public uint ProccntUsage;
  public IntPtr modBaseAddr;
  public uint modBaseSize;
  public IntPtr hModule;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string szModule;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string szExePath;
 }

 [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr CreateToolhelp32Snapshot(uint dwFlags, uint th32ProcessID);
 [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool Module32FirstW(IntPtr hSnapshot, ref MODULEENTRY32W lpme);
 [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool Module32NextW(IntPtr hSnapshot, ref MODULEENTRY32W lpme);
 [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr hObject);
}

sealed class WorldToMapProjector {
 sealed record DungeonAffine(double offsetU, double offsetV, int page);
 readonly Dictionary<string, DungeonAffine> dungeonAffines = new(StringComparer.Ordinal);

 public WorldToMapProjector(GuideMapTargets mapTargets, string root) {
  try {
   var wmtPath = Path.Combine(root, "data/guides/world-marker-targets.json");
   if (!File.Exists(wmtPath)) return;
   var wmt = JsonSerializer.Deserialize<WorldTargetLibrary>(File.ReadAllText(wmtPath));
   if (wmt?.targets == null) return;
   var wby = new Dictionary<(string stepId, string map), float[]>();
   foreach (var t in wmt.targets) {
    if (t.position is { Length: 3 } && !wby.ContainsKey((t.stepId, t.map))) {
     wby[(t.stepId, t.map)] = t.position;
    }
   }
   var buckets = new Dictionary<(string map, int page), List<(double ou, double ov)>>();
   foreach (var p in mapTargets.points) {
    if (p.kind == "navigation" || p.map == "m11_10_00_00" || p.map.Length != 12) continue;
    if (p.map.StartsWith("m60_", StringComparison.Ordinal) || p.map.StartsWith("m61_", StringComparison.Ordinal)) continue;
    if (!wby.TryGetValue((p.stepId, p.map), out var pos)) continue;
    var key = (p.map, p.page);
    if (!buckets.TryGetValue(key, out var list)) { list = new(); buckets[key] = list; }
    list.Add((p.u - pos[0], p.v + pos[2]));
   }
   foreach (var grp in buckets.GroupBy(kv => kv.Key.map)) {
    var best = grp.OrderByDescending(kv => kv.Value.Count).First();
    var pts = best.Value;
    if (pts.Count == 0) continue;
    var ous = pts.Select(x => x.ou).OrderBy(x => x).ToArray();
    var ovs = pts.Select(x => x.ov).OrderBy(x => x).ToArray();
    var medU = ous[ous.Length / 2];
    var medV = ovs[ovs.Length / 2];
    var errs = pts.Select(x => Math.Max(Math.Abs(x.ou - medU), Math.Abs(x.ov - medV))).OrderBy(x => x).ToArray();
    if (errs[errs.Length / 2] <= 2.5) {
     dungeonAffines[best.Key.map] = new DungeonAffine(medU, medV, best.Key.page);
    }
   }
  } catch { }
 }

 public int DungeonCount => dungeonAffines.Count;

 // Converts a point in `map` coordinates (either m60_00_00_00/m61_00_00_00 world frame,
 // an overworld tile m60_XX_YY_ZZ, or a dungeon map mXX_YY_00_00) into World Map (u, v, page).
 public bool TryProject(string map, double x, double z, out double u, out double v, out int page) {
  u = 0; v = 0; page = 0;
  if (string.IsNullOrEmpty(map) || !double.IsFinite(x) || !double.IsFinite(z)) return false;
  if (map == "m60_00_00_00") { u = x - 7040.0; v = 16512.0 - z; page = 0; return true; }
  if (map == "m61_00_00_00") { u = x - 7040.0; v = 16512.0 - z; page = 10; return true; }
  if ((map.StartsWith("m60_", StringComparison.Ordinal) || map.StartsWith("m61_", StringComparison.Ordinal)) && map.Length == 12) {
   if (!WorldMapFrame.TryOriginXZ(map, out var ox, out var oz)) return false;
   u = (x + ox) - 7040.0;
   v = 16512.0 - (z + oz);
   page = map.StartsWith("m61_", StringComparison.Ordinal) ? 10 : 0;
   return true;
  }
  if (dungeonAffines.TryGetValue(map, out var aff)) {
   u = x + aff.offsetU;
   v = aff.offsetV - z;
   page = aff.page;
   return true;
  }
  return false;
 }

 // Converts a player or item position in `sourceMap` into the route's coordinate frame (`routeMap`).
 public static bool TryToRouteFrame(string sourceMap, float[] pos, string routeMap, out float wx, out float wy, out float wz) {
  wx = 0; wy = 0; wz = 0;
  if (pos is not { Length: 3 } || !float.IsFinite(pos[0]) || !float.IsFinite(pos[1]) || !float.IsFinite(pos[2])) return false;
  wy = pos[1];
  if (sourceMap == routeMap) { wx = pos[0]; wz = pos[2]; return true; }
  if ((routeMap == "m60_00_00_00" && sourceMap.StartsWith("m60_", StringComparison.Ordinal)) ||
      (routeMap == "m61_00_00_00" && sourceMap.StartsWith("m61_", StringComparison.Ordinal))) {
   if (sourceMap == routeMap) { wx = pos[0]; wz = pos[2]; return true; }
   if (!WorldMapFrame.TryOriginXZ(sourceMap, out var ox, out var oz)) return false;
   wx = pos[0] + ox; wz = pos[2] + oz;
   return true;
  }
  return false;
 }
}

static class EnRouteEvaluator {
 public static (double distXZ, double nearestY, int segIndex) ClosestPointOnPolylineXZ(float px, float pz, float[][] points) {
  double bestD2 = double.MaxValue;
  double bestY = 0;
  int bestIdx = 0;
  if (points.Length == 0) return (double.MaxValue, 0, 0);
  if (points.Length == 1) {
   var p0 = points[0];
   double dx0 = px - p0[0], dz0 = pz - p0[2];
   return (Math.Sqrt(dx0 * dx0 + dz0 * dz0), p0[1], 0);
  }
  for (int i = 0; i < points.Length - 1; i++) {
   var a = points[i];
   var b = points[i + 1];
   double ax = a[0], az = a[2], bx = b[0], bz = b[2];
   double abx = bx - ax, abz = bz - az;
   double len2 = abx * abx + abz * abz;
   double t = len2 > 1e-6 ? Math.Clamp(((px - ax) * abx + (pz - az) * abz) / len2, 0.0, 1.0) : 0.0;
   double cx = ax + t * abx, cz = az + t * abz;
   double dx = px - cx, dz = pz - cz;
   double d2 = dx * dx + dz * dz;
   if (d2 < bestD2) {
    bestD2 = d2;
    bestY = a[1] + t * (b[1] - a[1]);
    bestIdx = i;
   }
  }
  return (Math.Sqrt(bestD2), bestY, bestIdx);
 }

 public static EnRouteTier Classify(double routeDistXZ, double routeDeltaY, MapRouteConfig cfg) {
  var absDy = Math.Abs(routeDeltaY);
  if (routeDistXZ <= cfg.enRouteMaxHorizM && absDy <= cfg.enRouteMaxVertM) return EnRouteTier.Easy;
  if (routeDistXZ <= cfg.nearMaxHorizM && absDy <= cfg.nearMaxVertM) return EnRouteTier.Detour;
  if (routeDistXZ <= cfg.nearMaxHorizM && absDy > cfg.nearMaxVertM) return EnRouteTier.DifferentLayer;
  return EnRouteTier.Far;
 }

 public static List<EnRouteItem> Evaluate(
  IReadOnlyList<NearbyCollectibles.MapItemSnapshot> candidates,
  OfflineRoute? route,
  string playerMap,
  float[]? playerPos,
  MapRouteConfig cfg) {
  var result = new List<EnRouteItem>();
  if (candidates.Count == 0 || playerPos is not { Length: 3 }) return result;
  var hasRoute = route?.points is { Length: >= 2 };
  var frameMap = hasRoute ? route!.map : (playerMap.StartsWith("m60_", StringComparison.Ordinal) ? "m60_00_00_00" : playerMap.StartsWith("m61_", StringComparison.Ordinal) ? "m61_00_00_00" : playerMap);
  var py = playerPos[1];
  foreach (var c in candidates) {
   if (!c.stateKnown) continue;
   if (!WorldToMapProjector.TryToRouteFrame(c.map, c.position, frameMap, out var wx, out var wy, out var wz)) continue;
   double rDistXZ = double.MaxValue;
   double rDeltaY = wy - py;
   EnRouteTier tier = EnRouteTier.Far;
   if (hasRoute) {
    var (dXZ, nearY, _) = ClosestPointOnPolylineXZ(wx, wz, route!.points);
    rDistXZ = dXZ;
    rDeltaY = wy - nearY;
    tier = Classify(rDistXZ, rDeltaY, cfg);
   } else {
    var pDeltaY = Math.Abs(wy - py);
    tier = pDeltaY <= cfg.enRouteMaxVertM ? EnRouteTier.Easy : pDeltaY <= cfg.nearMaxVertM ? EnRouteTier.Detour : EnRouteTier.DifferentLayer;
   }
   result.Add(new EnRouteItem(c.id, c.stepId, c.title, frameMap, wx, wy, wz, rDistXZ, rDeltaY, wy - py, tier, c.schedule, c.stateKnown));
  }
  return result;
 }
}

static class MapRouteOverlayTests {
 public static void Tests() {
  // 1. JourneyHUD.toml parsing + 4K pixel-exact minimap geometry
  const string sampleToml = """
[Minimap]
Enabled = true
OffsetX = 1345          # Distance from the right edge
OffsetY = 646           # Distance from the top edge
Size = 125              # radius in pixels
Scale = 1.0
Range = 100
Rotate = false
Shape = "Round"
[Minimap.Hide]
AtRoundtable = true
InCaves = false
""";
  var parsed = JourneyHudDetector.ParseToml(sampleToml, "JourneyHUD.dll", "JourneyHUD.toml");
  if (!parsed.installed || !parsed.enabled || parsed.offsetX != 1345 || parsed.offsetY != 646 || parsed.size != 125 || parsed.range != 100 || parsed.rotate || parsed.shape != "Round" || !parsed.hideAtRoundtable)
   throw new Exception("JourneyHUD.toml parse mismatch");
  var (cx, cy, r) = JourneyHudDetector.ComputeScreenGeometry(parsed, 3840, 2160, new MapRouteConfig());
  if (Math.Abs(cx - 900.0) > 0.01 || Math.Abs(cy - 1542.0) > 0.01 || Math.Abs(r - 250.0) > 0.01)
   throw new Exception($"4K minimap geometry mismatch: ({cx},{cy},r={r})");

  // 2. Overworld m60 & m61 world->UV projection (exact 1:1)
  var dummyTargets = new GuideMapTargets(1, "test", new List<GuideMapPoint>(), new List<string>());
  var proj = new WorldToMapProjector(dummyTargets, Path.Combine(Path.GetTempPath(), "nonexistent-wg-root"));
  if (!proj.TryProject("m60_00_00_00", 10711.3, 9295.3, out var u0, out var v0, out var pg0) ||
      Math.Abs(u0 - 3671.3) > 0.01 || Math.Abs(v0 - 7216.7) > 0.01 || pg0 != 0)
   throw new Exception($"m60 UV projection mismatch: ({u0},{v0},p={pg0})");
  if (!proj.TryProject("m61_00_00_00", 11642.7, 10503.5, out var u10, out var v10, out var pg10) ||
      Math.Abs(u10 - 4602.7) > 0.01 || Math.Abs(v10 - 6008.5) > 0.01 || pg10 != 10)
   throw new Exception($"m61 UV projection mismatch: ({u10},{v10},p={pg10})");

  // 3. En-route horizontal + vertical tier classification
  var cfg = new MapRouteConfig();
  var routePts = new[] { new[] { 100f, 50f, 100f }, new[] { 200f, 50f, 100f } };
  var (dEasy, yEasy, _) = EnRouteEvaluator.ClosestPointOnPolylineXZ(150f, 110f, routePts);
  if (Math.Abs(dEasy - 10.0) > 0.01 || Math.Abs(yEasy - 50.0) > 0.01) throw new Exception("ClosestPointOnPolylineXZ failed");
  if (EnRouteEvaluator.Classify(10.0, 2.5, cfg) != EnRouteTier.Easy) throw new Exception("Easy tier failed");
  if (EnRouteEvaluator.Classify(25.0, 6.0, cfg) != EnRouteTier.Detour) throw new Exception("Detour tier failed");
  if (EnRouteEvaluator.Classify(8.0, -14.0, cfg) != EnRouteTier.DifferentLayer) throw new Exception("DifferentLayer tier failed");
  if (EnRouteEvaluator.Classify(60.0, 1.0, cfg) != EnRouteTier.Far) throw new Exception("Far tier failed");

  // 4. Preset normalization
  if (MapRouteConfig.NormalizePreset("b") != "B" || MapRouteConfig.NormalizePreset("OFF") != "off" || MapRouteConfig.NormalizePreset("invalid") != "A")
   throw new Exception("MapRouteConfig preset normalization failed");

  // 5. Chained multi-segment wire concatenation & cap enforcement
  var p0 = new OfflineRoute("g0", "m60_00_00_00", new[] { 100f, 0f, 0f }, new[] { new[] { 0f, 0f, 0f }, new[] { 100f, 0f, 0f } }, 1, 1.0, new[] { new OfflineAction(new[] { 0f, 0f, 0f }, new[] { 10f, 0f, 0f }, "drop") });
  var s1 = new RouteSegment(1, "g1", "一", "m60_00_00_00", new[] { 200f, 0f, 0f }, new[] { new[] { 100f, 0f, 0f }, new[] { 200f, 0f, 0f } }, Array.Empty<OfflineAction>(), 100.0);
  var s2 = new RouteSegment(2, "g2", "二", "m60_00_00_00", new[] { 400f, 0f, 0f }, new[] { new[] { 200f, 0f, 0f }, new[] { 400f, 0f, 0f } }, Array.Empty<OfflineAction>(), 200.0);
  var s3OverDist = new RouteSegment(3, "g3", "三", "m60_00_00_00", new[] { 2700f, 0f, 0f }, new[] { new[] { 400f, 0f, 0f }, new[] { 2700f, 0f, 0f } }, Array.Empty<OfflineAction>(), 2300.0);
  var wire = RouteChainBuilder.ConcatenateForWire(p0, new[] { s1, s2, s3OverDist });
  if (wire.goalId != "g0" || wire.target[0] != 100f || wire.points.Length != 4 || wire.actions.Length != 1)
   throw new Exception($"Chained wire concat failed: pts={wire.points.Length} goal={wire.goalId}");
  var sCross = new RouteSegment(1, "gx", "跨图", "m10_00_00_00", new[] { 1f, 0f, 0f }, new[] { new[] { 0f, 0f, 0f }, new[] { 1f, 0f, 0f } }, Array.Empty<OfflineAction>(), 1.0);
  if (RouteChainBuilder.ConcatenateForWire(p0, new[] { sCross }).points.Length != 2)
   throw new Exception("Cross-map segment leaked into wire route");

  // 6. Order debug mode caps & alt-tab world map visibility
  if (RouteChainBuilder.MaxSegmentsFor(false) != 4 || RouteChainBuilder.MaxSegmentsFor(true) != 10 || RouteChainBuilder.MaxTotalDistanceMFor(true) < 8000.0)
   throw new Exception("Order debug mode lookahead caps mismatch");
  var dummyView = new MapView(0.0, 0.0, 1.0, 0.0, 0.0, 0, -100, -100, 100, 100);
  if (GuideMapOverlay.CanDraw(dummyView, TimeSpan.FromSeconds(1), foreground: false, minimized: false, allowBackground: false))
   throw new Exception("Normal mode must hide world map overlay when backgrounded");
  if (!GuideMapOverlay.CanDraw(dummyView, TimeSpan.FromSeconds(1), foreground: false, minimized: false, allowBackground: true))
   throw new Exception("Order debug mode must keep world map overlay visible when backgrounded");
  if (GuideMapOverlay.CanDraw(dummyView, TimeSpan.FromSeconds(1), foreground: false, minimized: true, allowBackground: true))
   throw new Exception("Order debug mode must still hide world map overlay when minimized");
 }
}
