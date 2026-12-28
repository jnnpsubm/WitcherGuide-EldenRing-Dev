using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;

sealed record MfgMarkerRecord(
 ulong rowId,
 string category,
 uint[] disableFlags,
 uint clearedFlag,
 int area,
 int gx,
 int gz,
 float x,
 float y,
 float z,
 int textId
);

static class MapForGoblinsBridge {
 public const string HideFileName = "wg-playback-hide.json";
 public const string MarkersFileName = "wg-mfg-markers.json";

 static readonly Dictionary<string, MfgMarkerRecord[]> cachedByFlag = new(StringComparer.Ordinal);
 static readonly Dictionary<(int area, int gx, int gz), MfgMarkerRecord[]> cachedByTile = new();
 static readonly List<MfgMarkerRecord> cachedAll = new();
 static DateTime cachedMtimeUtc = DateTime.MinValue;
 static string cachedPath = "";
 public static int LoadedCount => cachedAll.Count;
 const int BossCategoryId = 46; // goblin::generated::Category::WorldBosses

 // Loot/equipment/key/magic/quest drop categories that may share a Boss's exact spot under a separate drop flag.
 // Strictly excludes WorldBosses (46), WorldGraces (53), statues/maps/paintings/springs/stakes/pools/interactables (54..62), WorldHostileNPC (41), WorldStrongEnemies (64).
 public static bool IsDropCategory(int catId) =>
  (catId >= 0 && catId <= 40) || (catId >= 42 && catId <= 45) || (catId >= 47 && catId <= 52) || catId == 63 || catId == 65;

 public static int ParseCategoryId(JsonElement el) {
  if (!el.TryGetProperty("category", out var cEl)) return -1;
  if (cEl.ValueKind == JsonValueKind.Number && cEl.TryGetInt32(out var iv)) return iv;
  if (cEl.ValueKind == JsonValueKind.String && int.TryParse(cEl.GetString(), out var sv)) return sv;
  return -1;
 }

 public static string ParseCategoryLabel(JsonElement el) {
  if (!el.TryGetProperty("category", out var cEl)) return "";
  if (cEl.ValueKind == JsonValueKind.Number && cEl.TryGetInt32(out var iv)) return iv.ToString();
  return cEl.ValueKind == JsonValueKind.String ? (cEl.GetString() ?? "") : "";
 }

 public static string? FindMfgDir(string hudRoot) {
  string[] candidates = {
   Path.Combine(hudRoot, "map-for-goblins"),
   Path.Combine(hudRoot, "..", "mods", "MapForGoblins"),
   @"D:\Work\WitcherGuide\games\elden-ring\outputs\elden-mods\staging\MapForGoblins",
  };
  foreach (var c in candidates) {
   try {
    var full = Path.GetFullPath(c);
    if (Directory.Exists(full) && File.Exists(Path.Combine(full, "MapForGoblins.dll"))) return full;
   } catch { }
  }
  return null;
 }

 public static bool TryLoadMarkers(string hudRoot) {
  var mfgDir = FindMfgDir(hudRoot);
  string[] paths = mfgDir != null
   ? new[] { Path.Combine(mfgDir, MarkersFileName), Path.Combine(hudRoot, MarkersFileName) }
   : new[] { Path.Combine(hudRoot, MarkersFileName) };
  string? found = paths.FirstOrDefault(File.Exists);
  if (found == null) { cachedAll.Clear(); cachedByFlag.Clear(); cachedByTile.Clear(); cachedPath = ""; cachedMtimeUtc = DateTime.MinValue; return false; }
  try {
   var mtime = File.GetLastWriteTimeUtc(found);
   if (found == cachedPath && mtime == cachedMtimeUtc && cachedAll.Count > 0) return true;
   using var doc = JsonDocument.Parse(File.ReadAllText(found));
   if (!doc.RootElement.TryGetProperty("markers", out var arr) || arr.ValueKind != JsonValueKind.Array) return false;
   var list = new List<MfgMarkerRecord>(4096);
   var byFlag = new Dictionary<string, List<MfgMarkerRecord>>(StringComparer.Ordinal);
   var byTile = new Dictionary<(int, int, int), List<MfgMarkerRecord>>();
   foreach (var el in arr.EnumerateArray()) {
    ulong rowId = el.TryGetProperty("rowId", out var rEl) && rEl.TryGetUInt64(out var rv) ? rv : 0;
    string cat = ParseCategoryLabel(el);
    var dFlags = new List<uint>();
    if (el.TryGetProperty("disableFlags", out var dfEl) && dfEl.ValueKind == JsonValueKind.Array)
     foreach (var f in dfEl.EnumerateArray()) if (f.TryGetUInt32(out var fv) && fv != 0) dFlags.Add(fv);
    uint cFlag = el.TryGetProperty("clearedFlag", out var cfEl) && cfEl.TryGetUInt32(out var cfv) ? cfv : 0;
    int area = el.TryGetProperty("area", out var aEl) && aEl.TryGetInt32(out var av) ? av : 0;
    int gx = el.TryGetProperty("gx", out var gxEl) && gxEl.TryGetInt32(out var gxv) ? gxv : 0;
    int gz = el.TryGetProperty("gz", out var gzEl) && gzEl.TryGetInt32(out var gzv) ? gzv : 0;
    float x = el.TryGetProperty("x", out var xEl) ? xEl.GetSingle() : 0f;
    float y = el.TryGetProperty("y", out var yEl) ? yEl.GetSingle() : 0f;
    float z = el.TryGetProperty("z", out var zEl) ? zEl.GetSingle() : 0f;
    int textId = el.TryGetProperty("textId", out var tEl) && tEl.TryGetInt32(out var tv) ? tv : 0;
    var rec = new MfgMarkerRecord(rowId, cat, dFlags.ToArray(), cFlag, area, gx, gz, x, y, z, textId);
    list.Add(rec);
    foreach (var df in rec.disableFlags) {
     var key = df.ToString();
     if (!byFlag.TryGetValue(key, out var b)) { b = new(); byFlag[key] = b; }
     b.Add(rec);
    }
    if (rec.clearedFlag != 0) {
     var key = rec.clearedFlag.ToString();
     if (!byFlag.TryGetValue(key, out var b)) { b = new(); byFlag[key] = b; }
     b.Add(rec);
    }
    var tk = (area, gx, gz);
    if (!byTile.TryGetValue(tk, out var tb)) { tb = new(); byTile[tk] = tb; }
    tb.Add(rec);
   }
   cachedAll.Clear(); cachedAll.AddRange(list);
   cachedByFlag.Clear();
   foreach (var kv in byFlag) cachedByFlag[kv.Key] = kv.Value.ToArray();
   cachedByTile.Clear();
   foreach (var kv in byTile) cachedByTile[kv.Key] = kv.Value.ToArray();
   cachedPath = found; cachedMtimeUtc = mtime;
   return cachedAll.Count > 0;
  } catch {
   return false;
  }
 }

 static (int area, int gx, int gz) ParseMapTile(string map) {
  if (map.Length != 12 || map[0] != 'm') return (-1, -1, -1);
  if (!int.TryParse(map.AsSpan(1, 2), out var a) || !int.TryParse(map.AsSpan(4, 2), out var gx) || !int.TryParse(map.AsSpan(7, 2), out var gz)) return (-1, -1, -1);
  return (a, gx, gz);
 }

 public static MfgMarkerRecord? Match(string? flag, string map, float[] pos, out string matchKind) {
  matchKind = "none";
  if (cachedAll.Count == 0 || pos is not { Length: 3 }) return null;
  if (!string.IsNullOrWhiteSpace(flag) && cachedByFlag.TryGetValue(flag.Trim(), out var hits) && hits.Length > 0) {
   matchKind = "flag";
   return hits[0];
  }
  var (a, gx, gz) = ParseMapTile(map);
  if (a < 0) return null;
  MfgMarkerRecord? best = null;
  double bestD2 = 8.0 * 8.0;
  for (int i = 0; i < cachedAll.Count; i++) {
   var m = cachedAll[i];
   if (m.area != a || m.gx != gx || m.gz != gz) continue;
   double dx = m.x - pos[0], dz = m.z - pos[2];
   double d2 = dx * dx + dz * dz;
   if (d2 <= bestD2) { bestD2 = d2; best = m; }
  }
  if (best != null) matchKind = "coord";
  return best;
 }

 public static int ExpandBossDropFlags(
  IReadOnlyDictionary<string, MfgMarkerRecord[]> byFlag,
  IReadOnlyDictionary<(int area, int gx, int gz), MfgMarkerRecord[]> byTile,
  ISet<uint> flags) {
  int added = 0;
  foreach (var flagVal in flags.ToArray()) {
   if (!byFlag.TryGetValue(flagVal.ToString(), out var hits)) continue;
   foreach (var boss in hits) {
    if (!int.TryParse(boss.category, out var bCat) || bCat != BossCategoryId) continue;
    if (!byTile.TryGetValue((boss.area, boss.gx, boss.gz), out var sibs)) continue;
    foreach (var sib in sibs) {
     if (sib.rowId == boss.rowId) continue;
     if (!int.TryParse(sib.category, out var sCat) || !IsDropCategory(sCat)) continue;
     double dx = sib.x - boss.x, dz = sib.z - boss.z;
     if (dx * dx + dz * dz > 0.25) continue; // exact same Boss drop anchor (<= 0.5m)
     foreach (var df in sib.disableFlags) if (df != 0 && flags.Add(df)) added++;
     if (sib.clearedFlag != 0 && flags.Add(sib.clearedFlag)) added++;
    }
   }
  }
  return added;
 }

 public static bool IsGraceStep(PlaybackStep s) =>
  string.Equals(s.kind, "grace", StringComparison.OrdinalIgnoreCase) ||
  s.id.StartsWith("native.grace.", StringComparison.Ordinal);

 public static (uint[] hideFlags, uint[] litGraceFlags, object[] hideCoords) BuildHidePayload(
  bool active,
  IReadOnlyList<PlaybackStep>? hiddenSteps,
  IReadOnlyDictionary<string, MfgMarkerRecord[]>? byFlag = null,
  IReadOnlyDictionary<(int area, int gx, int gz), MfgMarkerRecord[]>? byTile = null) {
  var flags = new HashSet<uint>();
  var litGraces = new HashSet<uint>();
  var coords = new List<object>();
  if (active && hiddenSteps != null) {
   foreach (var s in hiddenSteps) {
    // Graces are NEVER hidden: instead pass their flag in litGraceFlags so MapForGoblins.dll swaps them in place to lit icon 70.
    if (IsGraceStep(s)) {
     if (!string.IsNullOrWhiteSpace(s.flag)) {
      foreach (var part in s.flag.Split(',')) {
       if (uint.TryParse(part.Trim(), out var gv) && gv != 0) litGraces.Add(gv);
      }
     }
     continue;
    }
    if (!string.IsNullOrWhiteSpace(s.flag)) {
     foreach (var part in s.flag.Split(',')) {
      if (uint.TryParse(part.Trim(), out var fv) && fv != 0) flags.Add(fv);
     }
    }
    var (a, gx, gz) = ParseMapTile(s.map);
    if (a >= 0 && s.position is { Length: 3 }) {
     coords.Add(new { stepId = s.id, flag = s.flag ?? "", area = a, gx, gz, x = s.position[0], z = s.position[2] });
    }
   }
   if (byFlag != null && byTile != null && byFlag.Count > 0 && flags.Count > 0) {
    ExpandBossDropFlags(byFlag, byTile, flags);
   }
  }
  return (flags.OrderBy(x => x).ToArray(), litGraces.OrderBy(x => x).ToArray(), coords.ToArray());
 }

 public static int InferMapLayer(string map, int fallbackPage = -1) {
  if (fallbackPage is >= 0 and <= 2) return fallbackPage;
  var (a, _, _) = ParseMapTile(map);
  if (a == 61 || a is 20 or 21 or 22 or 28 or 40 or 41 or 42 or 43) return 2;
  if (a == 12) return 1;
  return 0;
 }

 public static object[] BuildNgExtraCoords(
  IEnumerable<PlaybackStep>? extraSteps,
  IReadOnlyDictionary<string, int>? pageByStepId = null) {
  if (extraSteps == null) return Array.Empty<object>();
  var list = new List<object>();
  var seen = new HashSet<string>(StringComparer.Ordinal);
  foreach (var s in extraSteps) {
   var (a, gx, gz) = ParseMapTile(s.map);
   if (a < 0 || s.position is not { Length: 3 }) continue;
   int fallback = pageByStepId != null && pageByStepId.TryGetValue(s.id, out var pg) ? pg : -1;
   int layer = InferMapLayer(s.map, fallback);
   var key = $"{a}:{gx}:{gz}:{layer}:{Math.Round(s.position[0], 1)}:{Math.Round(s.position[2], 1)}";
   if (!seen.Add(key)) continue;
   list.Add(new { stepId = s.id, area = a, layer, gx, gz, x = s.position[0], z = s.position[2] });
  }
  return list.ToArray();
 }

 // Writes transient playback hide list read by patched MapForGoblins.dll.
 // Never modifies MapForGoblins_hidden_s*.txt.
 public static string BuildHideJson(
  bool active,
  IReadOnlyList<PlaybackStep>? hiddenSteps,
  bool simulateNg = false,
  object[]? ngExtraCoords = null,
  IReadOnlyDictionary<string, MfgMarkerRecord[]>? byFlag = null,
  IReadOnlyDictionary<(int area, int gx, int gz), MfgMarkerRecord[]>? byTile = null) {
  var (hideFlags, litGraceFlags, hideCoords) = BuildHidePayload(active, hiddenSteps, byFlag, byTile);
  var ngArr = simulateNg ? (ngExtraCoords ?? Array.Empty<object>()) : Array.Empty<object>();
  return JsonSerializer.Serialize(new {
   schema = "wg-mfg-playback-hide/v1",
   active,
   simulateNg,
   updatedAtMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds(),
   hideFlags,
   litGraceFlags,
   hideCoords,
   ngExtraCoords = ngArr
  });
 }

 public static void WritePlaybackHideList(
  string hudRoot,
  bool active,
  IReadOnlyList<PlaybackStep> hiddenSteps,
  bool simulateNg = false,
  object[]? ngExtraCoords = null) {
  if (active && hiddenSteps != null) TryLoadMarkers(hudRoot);
  var json = BuildHideJson(
   active,
   hiddenSteps,
   simulateNg,
   ngExtraCoords,
   cachedAll.Count > 0 ? cachedByFlag : null,
   cachedAll.Count > 0 ? cachedByTile : null);
  var targets = new List<string> { Path.Combine(hudRoot, HideFileName) };
  var mfgDir = FindMfgDir(hudRoot);
  if (mfgDir != null) targets.Add(Path.Combine(mfgDir, HideFileName));
  foreach (var p in targets.Distinct(StringComparer.OrdinalIgnoreCase)) {
   HudUiPerf.WriteTextAtomicAsync(p, json);
  }
 }
}

sealed record PlaybackStep(
 string id,
 string title,
 string map,
 float[] position,
 string kind,
 bool isNgExtra,
 string moduleId,
 string moduleTitle,
 string flag = "",
 string instruction = "",
 bool usesMfgPosition = false,
 double mfgDriftM = 0.0
);

static class NgSimulation {
 public const string NgGuideId = "age-of-stars-completionist";
 public const string NgPlusGuideId = "age-of-stars-ng-plus";

 // Identifies every step present in NG (clearCount == 0) that is skipped or absent in NG+ (clearCount >= 1).
 // Specifically: modules unique to NG (e.g. preparation.lantern) + any step with maxClearCount != null.
 public static HashSet<string> BuildExtraStepIds(GuideLibrary lib) {
  var result = new HashSet<string>(StringComparer.Ordinal);
  var ng = lib.guides.FirstOrDefault(g => g.id == NgGuideId) ?? lib.guides.FirstOrDefault(g => g.id == lib.defaultGuideId);
  var ngp = lib.guides.FirstOrDefault(g => g.id == NgPlusGuideId) ?? lib.guides.FirstOrDefault(g => g.minClearCount is >= 1);
  if (ng == null) return result;
  var ngpMods = ngp != null ? new HashSet<string>(ngp.modules, StringComparer.Ordinal) : new HashSet<string>(StringComparer.Ordinal);
  var modsById = lib.modules.ToDictionary(m => m.id, StringComparer.Ordinal);
  foreach (var mid in ng.modules) {
   if (!modsById.TryGetValue(mid, out var mod)) continue;
   bool modOnlyInNg = ngp != null && !ngpMods.Contains(mid);
   foreach (var s in mod.steps) {
    if (modOnlyInNg || s.maxClearCount is int maxCc && maxCc == 0) {
     result.Add(s.id);
    }
   }
  }
  return result;
 }

 public static List<GuideMapPoint> BuildExtraMapPoints(GuideLibrary lib, GuideMapTargets targets, ISet<string> extraIds) {
  if (extraIds.Count == 0) return new List<GuideMapPoint>();
  var titleById = new Dictionary<string, string>(StringComparer.Ordinal);
  foreach (var m in lib.modules)
   foreach (var s in m.steps)
    titleById.TryAdd(s.id, s.title);
  var seen = new HashSet<string>(StringComparer.Ordinal);
  var pts = new List<GuideMapPoint>(extraIds.Count);
  foreach (var p in targets.points) {
   if (p.kind == "navigation" || p.kind == "traversal" || !extraIds.Contains(p.stepId)) continue;
   if (!seen.Add($"{p.stepId}:{p.page}:{Math.Round(p.u)}:{Math.Round(p.v)}")) continue;
   var label = titleById.TryGetValue(p.stepId, out var t) ? t : p.title;
   pts.Add(p with { kind = "ng_extra", title = UiI18n.T("★一周目独有｜", "★NG Only | ") + label });
  }
  return pts;
 }

 public static List<PlaybackStep> BuildPlaybackQueue(
  GuideLibrary lib,
  GuideProfile activeProfile,
  string activeModuleId,
  string? activeStepId,
  bool simulateNg,
  IReadOnlyDictionary<string, WorldTargetSource[]> targetsByStepId,
  ISet<string> ngExtraIds,
  int maxSteps = 250,
  Func<GuideStep, bool>? shouldSkipLive = null,
  bool preferMfgPositions = false) {
  var profile = simulateNg
   ? (lib.guides.FirstOrDefault(g => g.id == NgGuideId) ?? lib.guides.FirstOrDefault(g => g.id == lib.defaultGuideId) ?? activeProfile)
   : activeProfile;
  var modsById = lib.modules.ToDictionary(m => m.id, StringComparer.Ordinal);
  int startModIdx = Array.IndexOf(profile.modules, activeModuleId);
  if (startModIdx < 0) startModIdx = 0;

  var queue = new List<PlaybackStep>(Math.Min(maxSteps, 64));
  bool started = string.IsNullOrEmpty(activeStepId);
  // First try starting from activeStepId inside activeModuleId.
  if (!started && startModIdx < profile.modules.Length && modsById.TryGetValue(profile.modules[startModIdx], out var firstMod)) {
   if (!firstMod.steps.Any(s => s.id == activeStepId)) started = true;
  }

  for (int mi = startModIdx; mi < profile.modules.Length && queue.Count < maxSteps; mi++) {
   var mid = profile.modules[mi];
   if (!modsById.TryGetValue(mid, out var mod)) continue;
   foreach (var s in mod.steps) {
    if (!started) {
     if (s.id == activeStepId) started = true;
     else continue;
    }
    if (s.status != "ready") continue;
    if (!simulateNg && s.maxClearCount is int maxCc && maxCc == 0 && activeProfile.minClearCount is >= 1) continue;
    if (!simulateNg && shouldSkipLive != null && shouldSkipLive(s)) continue;
    if (!targetsByStepId.TryGetValue(s.id, out var entries) || entries.Length == 0) continue;
    var pick = entries[0];
    if (pick.position is not { Length: 3 }) continue;
    string flag = !string.IsNullOrWhiteSpace(pick.flag) ? pick.flag : (s.plan?.target ?? "");
    string useMap = pick.map;
    float[] usePos = pick.position;
    bool fromMfg = false;
    double driftM = 0.0;
    if (preferMfgPositions && MapForGoblinsBridge.LoadedCount > 0) {
     var mfg = MapForGoblinsBridge.Match(flag, pick.map, pick.position, out var mKind);
     if (mfg != null && mKind == "flag") {
      string mfgTile = $"m{mfg.area:D2}_{mfg.gx:D2}_{mfg.gz:D2}_00";
      if (mfgTile == pick.map || (mfgTile.StartsWith("m60_") && pick.map.StartsWith("m60_"))) {
       driftM = Math.Sqrt(Math.Pow(mfg.x - pick.position[0], 2) + Math.Pow(mfg.z - pick.position[2], 2));
       if (mfgTile == pick.map) {
        usePos = new[] { mfg.x, pick.position[1], mfg.z };
        fromMfg = true;
       }
      }
     }
    }
    queue.Add(new PlaybackStep(
     s.id,
     UiI18n.StepTitle(s),
     useMap,
     usePos,
     pick.kind,
     ngExtraIds.Contains(s.id),
     mid,
     UiI18n.ModuleTitle(mod),
     flag,
     UiI18n.StepInstruction(s),
     fromMfg,
     driftM));
    if (queue.Count >= maxSteps) break;
   }
  }
  return queue;
 }

 // Builds a full NG-extra jump list across the entire NG guide so "下一独有" works from any chapter.
 public static List<PlaybackStep> BuildAllNgExtraSteps(
  GuideLibrary lib,
  IReadOnlyDictionary<string, WorldTargetSource[]> targetsByStepId,
  ISet<string> ngExtraIds) {
  var ng = lib.guides.FirstOrDefault(g => g.id == NgGuideId) ?? lib.guides.FirstOrDefault(g => g.id == lib.defaultGuideId);
  if (ng == null) return new List<PlaybackStep>();
  var modsById = lib.modules.ToDictionary(m => m.id, StringComparer.Ordinal);
  var list = new List<PlaybackStep>(ngExtraIds.Count);
  var seen = new HashSet<string>(StringComparer.Ordinal);
  foreach (var mid in ng.modules) {
   if (!modsById.TryGetValue(mid, out var mod)) continue;
   foreach (var s in mod.steps) {
    if (!ngExtraIds.Contains(s.id) || !seen.Add(s.id)) continue;
    if (!targetsByStepId.TryGetValue(s.id, out var entries) || entries.Length == 0) continue;
    var pick = entries[0];
    if (pick.position is not { Length: 3 }) continue;
    list.Add(new PlaybackStep(s.id, UiI18n.StepTitle(s), pick.map, pick.position, pick.kind, true, mid, UiI18n.ModuleTitle(mod)));
   }
  }
  return list;
 }
}

sealed class RoutePlaybackController {
 public bool Active { get; private set; }
 public bool SimulateNg { get; private set; }
 public bool Loading { get; private set; }
 public IReadOnlyList<PlaybackStep> Queue { get; private set; } = Array.Empty<PlaybackStep>();
 public int Index { get; private set; }
 public int NgJumpCursor { get; set; } = -1;
 public OfflineRoute? CurrentRoute { get; private set; }
 public PlaybackStep? FromStep => Active && Index >= 0 && Index < Queue.Count ? Queue[Index] : null;
 public PlaybackStep? ToStep => Active && Index >= 0 && Index + 1 < Queue.Count ? Queue[Index + 1] : null;
 public IReadOnlyList<PlaybackStep> HiddenSimulatedSteps => Active && Index > 0 ? Queue.Take(Index).ToArray() : Array.Empty<PlaybackStep>();
 public IReadOnlyList<PlaybackStep> LitGraceSimulatedSteps => Active && Index > 0 ? Queue.Take(Index).Where(MapForGoblinsBridge.IsGraceStep).ToArray() : Array.Empty<PlaybackStep>();
 public string StatusText { get; private set; } = "";
 public long Version { get; private set; }

 public void SetSimulateNg(bool enabled) {
  if (SimulateNg == enabled) return;
  SimulateNg = enabled;
  Version++;
 }

 public void Start(IReadOnlyList<PlaybackStep> queue, int startIndex = 0) {
  Queue = queue;
  Index = Math.Clamp(startIndex, 0, Math.Max(0, queue.Count - 2));
  Active = queue.Count >= 2;
  CurrentRoute = null;
  Loading = Active;
  StatusText = Active ? UiI18n.T("正在计算当前段路线…", "Planning leg...") : UiI18n.T("没有足够的可播放目标", "Not enough targets to play");
  Version++;
 }

 public bool Step(int delta) {
  if (!Active || Queue.Count < 2) return false;
  int next = Math.Clamp(Index + delta, 0, Queue.Count - 2);
  if (next == Index && CurrentRoute != null) return false;
  Index = next;
  CurrentRoute = null;
  Loading = true;
  StatusText = UiI18n.T($"正在规划第 {Index + 1}/{Queue.Count - 1} 段…", $"Planning leg {Index + 1}/{Queue.Count - 1}...");
  Version++;
  return true;
 }

 public void ApplyLegResult(int legIndex, OfflineRoute? route, string note = "") {
  if (!Active || legIndex != Index) return;
  Loading = false;
  CurrentRoute = route;
  var from = FromStep;
  var to = ToStep;
  string ngTag = (from?.isNgExtra == true || to?.isNgExtra == true) ? UiI18n.T("[一周目独有] ", "[NG Only] ") : "";
  string mfgTag = (from?.usesMfgPosition == true || to?.usesMfgPosition == true) ? UiI18n.T("[MFG坐标] ", "[MFG Pos] ") : "";
  if (route?.points is { Length: >= 2 }) {
   double len = RouteChainBuilder.PolylineLengthM(route.points);
   StatusText = $"{ngTag}{mfgTag}{Index + 1}/{Math.Max(1, Queue.Count - 1)} · {len:F0}m｜{ShortTitle(from?.title)} → {ShortTitle(to?.title)}";
  } else {
   string reason = string.IsNullOrEmpty(note) ? UiI18n.T("未连通/跨图", "Disconnected / cross-map") : note;
   StatusText = $"{ngTag}{mfgTag}{Index + 1}/{Math.Max(1, Queue.Count - 1)} · {reason}｜{ShortTitle(from?.title)} → {ShortTitle(to?.title)}";
  }
  Version++;
 }

 public void Stop() {
  if (!Active && !Loading && CurrentRoute == null) return;
  Active = false;
  Loading = false;
  CurrentRoute = null;
  Queue = Array.Empty<PlaybackStep>();
  Index = 0;
  StatusText = "";
  Version++;
 }

 static string ShortTitle(string? s) {
  if (string.IsNullOrEmpty(s)) return "";
  int bar = s.LastIndexOf('｜');
  var trimmed = bar >= 0 && bar + 1 < s.Length ? s[(bar + 1)..] : s;
  return trimmed.Length <= 14 ? trimmed : trimmed[..14] + "…";
 }

 public static bool SameFrame(string a, string b) =>
  string.Equals(a, b, StringComparison.Ordinal) ||
  (a.StartsWith("m60_", StringComparison.Ordinal) && b.StartsWith("m60_", StringComparison.Ordinal)) ||
  (a.StartsWith("m61_", StringComparison.Ordinal) && b.StartsWith("m61_", StringComparison.Ordinal));
}

static class RoutePlaybackTests {
 public static void Tests() {
  var p1 = new PlaybackStep("a", "起点", "m60_49_54_00", new[] { 0f, 0f, 0f }, "grace", false, "m1", "M1");
  var p2 = new PlaybackStep("b", "目标一", "m60_49_54_00", new[] { 50f, 0f, 0f }, "item", true, "m1", "M1");
  var p3 = new PlaybackStep("c", "目标二", "m30_19_00_00", new[] { 10f, 0f, 0f }, "item", false, "m2", "M2");

  var ctrl = new RoutePlaybackController();
  ctrl.Start(new[] { p1, p2, p3 });
  if (!ctrl.Active || ctrl.Index != 0 || ctrl.FromStep?.id != "a" || ctrl.ToStep?.id != "b")
   throw new Exception("Playback controller failed to start at leg 0");
  var r = new OfflineRoute("b", "m60_00_00_00", new[] { 50f, 0f, 0f }, new[] { new[] { 0f, 0f, 0f }, new[] { 50f, 0f, 0f } }, 1, 1.0, Array.Empty<OfflineAction>());
  ctrl.ApplyLegResult(0, r);
  if (ctrl.Loading || !ctrl.StatusText.Contains("50m") || !ctrl.StatusText.Contains("一周目独有"))
   throw new Exception("Playback status missing distance or NG tag: " + ctrl.StatusText);
  if (!ctrl.Step(1) || ctrl.Index != 1 || ctrl.FromStep?.id != "b" || ctrl.ToStep?.id != "c")
   throw new Exception("Playback failed to advance to leg 1");
  ctrl.ApplyLegResult(0, r); // stale leg 0 reply must be ignored
  if (ctrl.CurrentRoute != null) throw new Exception("Stale playback leg reply overwrote active leg");
  ctrl.ApplyLegResult(1, null, "跨图");
  if (!ctrl.StatusText.Contains("跨图")) throw new Exception("Cross-map playback status missing");
  if (!RoutePlaybackController.SameFrame("m60_49_54_00", "m60_48_54_00") || RoutePlaybackController.SameFrame("m60_49_54_00", "m30_19_00_00"))
   throw new Exception("RoutePlayback SameFrame mismatch");
  ctrl.Stop();
  if (ctrl.Active || ctrl.CurrentRoute != null) throw new Exception("Playback stop failed to clear state");

  // Verify live skip predicate removes completed/owned items only when simulateNg == false
  var mTest = new GuideModule("m1", "M1", new[] { "m60_49_54_00" }, true, "", new List<GuideStep> {
   new("s1", "A", null, "ready", true, true, true, Array.Empty<string>(), Array.Empty<string>()),
   new("s_done", "地图碎片", null, "ready", true, true, true, Array.Empty<string>(), Array.Empty<string>()),
   new("s2", "B", null, "ready", true, true, true, Array.Empty<string>(), Array.Empty<string>())
  });
  var pTest = new GuideProfile(NgSimulation.NgGuideId, "NG", "", "", "", new[] { "m1" });
  var libTest = new GuideLibrary(1, NgSimulation.NgGuideId, new List<GuideProfile> { pTest }, new List<GuideModule> { mTest });
  var tgtTest = new Dictionary<string, WorldTargetSource[]> {
   ["s1"] = new[] { new WorldTargetSource("s1", "", "m60_49_54_00", new[] { 0f, 0f, 0f }, "grace", "s1") },
   ["s_done"] = new[] { new WorldTargetSource("s_done", "", "m60_48_56_00", new[] { 1f, 0f, 0f }, "item", "s_done") },
   ["s2"] = new[] { new WorldTargetSource("s2", "", "m60_49_54_00", new[] { 2f, 0f, 0f }, "item", "s2") },
  };
  var qLive = NgSimulation.BuildPlaybackQueue(libTest, pTest, "m1", "s1", false, tgtTest, new HashSet<string>(), 10, s => s.id == "s_done");
  if (!qLive.Select(x => x.id).SequenceEqual(new[] { "s1", "s2" })) throw new Exception("Live playback failed to skip completed item");
  var qNg = NgSimulation.BuildPlaybackQueue(libTest, pTest, "m1", "s1", true, tgtTest, new HashSet<string>(), 10, s => s.id == "s_done");
  if (!qNg.Select(x => x.id).SequenceEqual(new[] { "s1", "s_done", "s2" })) throw new Exception("NG simulation must keep items even if completed on live save");

  // Verify MFG integer category parsing and Boss same-spot drop flag expansion (excludes graces & distant loot)
  using (var mDoc = JsonDocument.Parse("{\"category\":46}")) {
   if (MapForGoblinsBridge.ParseCategoryLabel(mDoc.RootElement) != "46" || MapForGoblinsBridge.ParseCategoryId(mDoc.RootElement) != 46)
    throw new Exception("MFG integer category parse failed");
  }
  var bRec = new MfgMarkerRecord(6500059, "46", new uint[] { 30190800 }, 30190800, 30, 19, 0, 70.931f, 1374.703f, -161.324f, 903400204);
  var dRec1 = new MfgMarkerRecord(5000007, "35", new uint[] { 520190 }, 0, 30, 19, 0, 70.931f, 1374.703f, -161.324f, 500010909);
  var dRec2 = new MfgMarkerRecord(2700090, "1", new uint[] { 520190 }, 0, 30, 19, 0, 70.931f, 1374.703f, -161.324f, 202000100);
  var gRec = new MfgMarkerRecord(100010, "53", new uint[] { 71101 }, 0, 30, 19, 0, 70.931f, 1374.703f, -161.324f, 1);
  var farRec = new MfgMarkerRecord(9999999, "18", new uint[] { 888888 }, 0, 30, 19, 0, 72.0f, 1374.703f, -161.324f, 2);
  var hFlags = new HashSet<uint> { 30190800 };
  var hByFlag = new Dictionary<string, MfgMarkerRecord[]> { ["30190800"] = new[] { bRec } };
  var hByTile = new Dictionary<(int, int, int), MfgMarkerRecord[]> { [(30, 19, 0)] = new[] { bRec, dRec1, dRec2, gRec, farRec } };
  MapForGoblinsBridge.ExpandBossDropFlags(hByFlag, hByTile, hFlags);
  if (!hFlags.Contains(520190) || hFlags.Contains(71101) || hFlags.Contains(888888))
   throw new Exception("ExpandBossDropFlags failed: " + string.Join(",", hFlags));

  // Verify playback hide payload keeps grace targets visible and exposes them via LitGraceSimulatedSteps
  var gp = new PlaybackStep("native.grace.73019", "化圣雪原地下墓地赐福", "m30_19_00_00", new[] { -38.8f, 1365f, -94.5f }, "grace", false, "m1", "M1", "73019");
  var bp = new PlaybackStep("boss.30190800", "击败腐败守墓斗士", "m30_19_00_00", new[] { 68.3f, 1374f, -160.6f }, "boss", false, "m1", "M1", "30190800");
  var ip = new PlaybackStep("native.pickup.30197010", "死亡苔药", "m30_19_00_00", new[] { -14.4f, 1385f, -157.4f }, "item", false, "m1", "M1", "30197010");
  var (phFlags, phLitGraces, phCoords) = MapForGoblinsBridge.BuildHidePayload(true, new[] { gp, bp, ip }, hByFlag, hByTile);
  if (phFlags.Contains(73019u) || !phLitGraces.Contains(73019u) || !phFlags.Contains(30190800u) || !phFlags.Contains(520190u) || !phFlags.Contains(30197010u) || phCoords.Length != 2)
   throw new Exception("BuildHidePayload must route graces to litGraceFlags and keep items/boss+drops: " + string.Join(",", phFlags));
  var gCtrl = new RoutePlaybackController();
  gCtrl.Start(new[] { gp, bp, ip });
  gCtrl.Step(1);
  if (!gCtrl.LitGraceSimulatedSteps.Select(x => x.id).SequenceEqual(new[] { "native.grace.73019" }))
   throw new Exception("LitGraceSimulatedSteps missed passed grace");
  gCtrl.Stop();
  if (gCtrl.LitGraceSimulatedSteps.Count != 0)
   throw new Exception("LitGraceSimulatedSteps did not clear on stop");

  // Verify simulateNg JSON includes ngExtraCoords only when enabled, and preserves live mode when false
  var ngStep = new PlaybackStep("native.pickup.16007690", "大蛇狩猎矛", "m16_00_00_00", new[] { 10f, 0f, 20f }, "item", true, "m1", "M1", "16007690");
  var ngCoords = MapForGoblinsBridge.BuildNgExtraCoords(new[] { ngStep }, new Dictionary<string, int> { ["native.pickup.16007690"] = 0 });
  if (ngCoords.Length != 1) throw new Exception("BuildNgExtraCoords failed");
  using (var docOn = JsonDocument.Parse(MapForGoblinsBridge.BuildHideJson(false, Array.Empty<PlaybackStep>(), true, ngCoords))) {
   if (!docOn.RootElement.GetProperty("simulateNg").GetBoolean() || docOn.RootElement.GetProperty("ngExtraCoords").GetArrayLength() != 1)
    throw new Exception("BuildHideJson simulateNg=true missing ngExtraCoords");
  }
  using (var docOff = JsonDocument.Parse(MapForGoblinsBridge.BuildHideJson(false, Array.Empty<PlaybackStep>(), false, ngCoords))) {
   if (docOff.RootElement.GetProperty("simulateNg").GetBoolean() || docOff.RootElement.GetProperty("ngExtraCoords").GetArrayLength() != 0)
    throw new Exception("BuildHideJson simulateNg=false leaked ngExtraCoords");
  }
  if (MapForGoblinsBridge.InferMapLayer("m12_01_00_00") != 1 || MapForGoblinsBridge.InferMapLayer("m61_47_39_00") != 2 || MapForGoblinsBridge.InferMapLayer("m60_52_54_00") != 0)
   throw new Exception("InferMapLayer mismatch");

  // Verify NG vs NG+ diff on shipped library.json if available
  try {
   var libPath = System.IO.Path.Combine(Hud.Root, "data/guides/library.json");
   if (System.IO.File.Exists(libPath)) {
    var lib = System.Text.Json.JsonSerializer.Deserialize<GuideLibrary>(System.IO.File.ReadAllText(libPath));
    if (lib != null && lib.guides.Any(g => g.id == NgSimulation.NgGuideId) && lib.guides.Any(g => g.id == NgSimulation.NgPlusGuideId)) {
     var extras = NgSimulation.BuildExtraStepIds(lib);
     if (extras.Count < 20) throw new Exception($"Expected >=20 NG-only extra steps, got {extras.Count}");
    }
   }
  } catch (Exception ex) when (ex is not InvalidOperationException && ex.Message.StartsWith("Expected")) { throw; }
 }
}
