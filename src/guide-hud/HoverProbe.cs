using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;

sealed record DebugToolsConfig(bool playbackTools = false, bool hoverReorderTools = false);

static class DebugToolsSettings {
 public const string FileName = "debug-tools-settings.json";
 static readonly object gate = new();
 static string cachedPath = "";
 static DateTime cachedMtimeUtc = DateTime.MinValue;
 static DebugToolsConfig cached = new();

 public static DebugToolsConfig Load(string hudRoot) {
  var path = Path.Combine(hudRoot, FileName);
  lock (gate) {
   try {
    if (!File.Exists(path)) {
     cachedPath = path; cachedMtimeUtc = DateTime.MinValue; cached = new DebugToolsConfig();
     return cached;
    }
    var mtime = File.GetLastWriteTimeUtc(path);
    if (path == cachedPath && mtime == cachedMtimeUtc) return cached;
    var parsed = JsonSerializer.Deserialize<DebugToolsConfig>(File.ReadAllText(path));
    cachedPath = path; cachedMtimeUtc = mtime;
    cached = parsed ?? new DebugToolsConfig();
    return cached;
   } catch {
    cachedPath = path; cachedMtimeUtc = DateTime.MinValue; cached = new DebugToolsConfig();
    return cached;
   }
  }
 }
}

sealed record MfgHoverSnapshot(
 bool mapOpen,
 bool matched,
 int mapLayer,
 ulong origRowId,
 ulong rowId,
 int category,
 uint[] disableFlags,
 uint clearedFlag,
 int area,
 int gx,
 int gz,
 int layer,
 float x,
 float y,
 float z,
 int textId,
 string text,
 long updatedAtMs
);

sealed record HoverTargetMatch(
 string stepId,
 string stepTitle,
 string moduleId,
 string moduleTitle,
 bool isCrossModule,
 string map,
 float[] position,
 string kind,
 string flag,
 string matchKind,
 string[] ambiguousStepIds
);

sealed record HoverProbeResult(
 bool ok,
 ulong hoverOrigRowId,
 MfgHoverSnapshot? hover,
 HoverTargetMatch? matched,
 OfflineRoute? route,
 double distanceM,
 double searchMs,
 string playerMap,
 float[] playerPos,
 string reason,
 DateTimeOffset at
);

static class MfgHoverReader {
 public const string HoverFileName = "wg-hover-target.json";

 public static MfgHoverSnapshot? Parse(string json) {
  using var doc = JsonDocument.Parse(json);
  var r = doc.RootElement;
  bool mapOpen = r.TryGetProperty("mapOpen", out var mo) && mo.ValueKind == JsonValueKind.True;
  bool matched = r.TryGetProperty("matched", out var ma) && ma.ValueKind == JsonValueKind.True;
  int mapLayer = r.TryGetProperty("mapLayer", out var ml) && ml.TryGetInt32(out var mlv) ? mlv : -1;
  ulong origRowId = r.TryGetProperty("origRowId", out var orEl) && orEl.TryGetUInt64(out var orv) ? orv : 0;
  ulong rowId = r.TryGetProperty("rowId", out var rwEl) && rwEl.TryGetUInt64(out var rwv) ? rwv : 0;
  int category = r.TryGetProperty("category", out var cEl) && cEl.TryGetInt32(out var cv) ? cv : -1;
  var dFlags = new List<uint>();
  if (r.TryGetProperty("disableFlags", out var dfEl) && dfEl.ValueKind == JsonValueKind.Array)
   foreach (var f in dfEl.EnumerateArray()) if (f.TryGetUInt32(out var fv) && fv != 0) dFlags.Add(fv);
  uint clearedFlag = r.TryGetProperty("clearedFlag", out var cfEl) && cfEl.TryGetUInt32(out var cfv) ? cfv : 0;
  int area = r.TryGetProperty("area", out var aEl) && aEl.TryGetInt32(out var av) ? av : 0;
  int gx = r.TryGetProperty("gx", out var gxEl) && gxEl.TryGetInt32(out var gxv) ? gxv : 0;
  int gz = r.TryGetProperty("gz", out var gzEl) && gzEl.TryGetInt32(out var gzv) ? gzv : 0;
  int layer = r.TryGetProperty("layer", out var lyEl) && lyEl.TryGetInt32(out var lyv) ? lyv : -1;
  float x = r.TryGetProperty("x", out var xEl) && xEl.TryGetSingle(out var xv) ? xv : 0f;
  float y = r.TryGetProperty("y", out var yEl) && yEl.TryGetSingle(out var yv) ? yv : 0f;
  float z = r.TryGetProperty("z", out var zEl) && zEl.TryGetSingle(out var zv) ? zv : 0f;
  int textId = r.TryGetProperty("textId", out var tEl) && tEl.TryGetInt32(out var tv) ? tv : 0;
  string text = r.TryGetProperty("text", out var txEl) && txEl.ValueKind == JsonValueKind.String ? (txEl.GetString() ?? "") : "";
  long updatedAtMs = r.TryGetProperty("updatedAtMs", out var uEl) && uEl.TryGetInt64(out var uv) ? uv : 0;
  return new MfgHoverSnapshot(mapOpen, matched, mapLayer, origRowId, rowId, category, dFlags.ToArray(), clearedFlag, area, gx, gz, layer, x, y, z, textId, text, updatedAtMs);
 }

 public static bool TryRead(string hudRoot, out MfgHoverSnapshot? snapshot, out string error) {
  snapshot = null;
  error = "";
  var mfgDir = MapForGoblinsBridge.FindMfgDir(hudRoot);
  var paths = mfgDir != null
   ? new[] { Path.Combine(mfgDir, HoverFileName), Path.Combine(hudRoot, HoverFileName) }
   : new[] { Path.Combine(hudRoot, HoverFileName) };
  string? found = paths.FirstOrDefault(File.Exists);
  if (found == null) {
   error = UiI18n.T("未检测到 MFG 悬停数据（需部署新版 MapForGoblins.dll 并重启游戏）", "No MFG hover file (requires updated MapForGoblins.dll & game restart)");
   return false;
  }
  try {
   snapshot = Parse(File.ReadAllText(found));
   if (snapshot == null) {
    error = UiI18n.T("MFG 悬停数据格式无效", "Invalid MFG hover JSON");
    return false;
   }
   if (!snapshot.mapOpen) {
    error = UiI18n.T("请先打开大地图并把鼠标悬停在 MFG 图标上", "Open the world map and hover an MFG icon first");
    return false;
   }
   if (!snapshot.matched) {
    error = UiI18n.T("当前鼠标未悬停在 MFG 图标上", "Cursor is not hovering an MFG icon");
    return false;
   }
   return true;
  } catch (Exception ex) {
   error = UiI18n.T("读取 MFG 悬停数据失败：", "Failed to read MFG hover file: ") + ex.Message;
   return false;
  }
 }
}

static class HoverTargetMatcher {
 const int GraceCategoryId = 53;

 static string TileMap(int area, int gx, int gz) => $"m{area:D2}_{gx:D2}_{gz:D2}_00";

 static double HorizDistanceM(string targetMap, float[] targetPos, MfgHoverSnapshot hover) {
  var hoverTile = TileMap(hover.area, hover.gx, hover.gz);
  if (!RoutePlaybackController.SameFrame(targetMap, hoverTile)) return double.MaxValue;
  if (targetMap.StartsWith("m60_", StringComparison.Ordinal) || targetMap.StartsWith("m61_", StringComparison.Ordinal)) {
   var (tw, tp) = OfflineNavigator.WorldPosition(targetMap, targetPos);
   var (hw, hp) = OfflineNavigator.WorldPosition(hoverTile, new[] { hover.x, hover.y, hover.z });
   if (tw != hw) return double.MaxValue;
   double dx = tp[0] - hp[0], dz = tp[2] - hp[2];
   return Math.Sqrt(dx * dx + dz * dz);
  }
  if (targetMap != hoverTile) return double.MaxValue;
  double ddx = targetPos[0] - hover.x, ddz = targetPos[2] - hover.z;
  return Math.Sqrt(ddx * ddx + ddz * ddz);
 }

 static IEnumerable<string> StepFlags(GuideStep step, WorldTargetSource[]? sources) {
  var set = new HashSet<string>(StringComparer.Ordinal);
  foreach (var f in FixedGuide.Flags(step.plan)) if (!string.IsNullOrWhiteSpace(f)) set.Add(f.Trim());
  if (sources != null) {
   foreach (var src in sources) {
    if (string.IsNullOrWhiteSpace(src.flag)) continue;
    foreach (var part in src.flag.Split(',')) {
     var trimmed = part.Trim();
     if (trimmed.Length > 0) set.Add(trimmed);
    }
   }
  }
  return set;
 }

 public static HoverTargetMatch? Match(
  MfgHoverSnapshot hover,
  GuideLibrary lib,
  GuideProfile activeProfile,
  string currentModuleId,
  IReadOnlyDictionary<string, WorldTargetSource[]> targetsByStepId,
  Func<GuideStep, bool?>? liveCompletion,
  Func<GuideStep, bool>? isUnavailableOrSkipped,
  out string failureReason) {
  failureReason = "";
  var hoverFlags = new HashSet<string>(StringComparer.Ordinal);
  foreach (var df in hover.disableFlags) if (df != 0) hoverFlags.Add(df.ToString());
  if (hover.clearedFlag != 0) hoverFlags.Add(hover.clearedFlag.ToString());

  var modsById = lib.modules.ToDictionary(m => m.id, StringComparer.Ordinal);

  (List<(GuideStep step, GuideModule mod, WorldTargetSource src, double dist)> flagHits,
   List<(GuideStep step, GuideModule mod, WorldTargetSource src, double dist)> coordHits)
   Collect(IEnumerable<string> moduleIds) {
   var fHits = new List<(GuideStep, GuideModule, WorldTargetSource, double)>();
   var cHits = new List<(GuideStep, GuideModule, WorldTargetSource, double)>();
   var seen = new HashSet<string>(StringComparer.Ordinal);
   foreach (var mid in moduleIds) {
    if (!modsById.TryGetValue(mid, out var mod)) continue;
    foreach (var s in mod.steps) {
     if (s.status != "ready" || !seen.Add(s.id)) continue;
     if (!targetsByStepId.TryGetValue(s.id, out var srcs) || srcs.Length == 0) continue;
     var pick = srcs[0];
     if (pick.position is not { Length: 3 }) continue;
     var sFlags = StepFlags(s, srcs);
     bool flagMatched = hoverFlags.Count > 0 && sFlags.Any(hoverFlags.Contains);
     double dist = HorizDistanceM(pick.map, pick.position, hover);
     if (flagMatched) {
      fHits.Add((s, mod, pick, double.IsFinite(dist) && dist < 1e9 ? dist : 0.0));
     } else if (dist <= 3.0 && Math.Abs(pick.position[1] - hover.y) <= 8.0) {
      cHits.Add((s, mod, pick, dist));
     }
    }
   }
   return (fHits, cHits);
  }

  var (flagHits, coordHits) = Collect(activeProfile.modules);
  string matchKind = flagHits.Count > 0 ? "flag" : "coord";
  var pool = flagHits.Count > 0 ? flagHits : coordHits;
  if (pool.Count == 0) {
   var otherMods = lib.modules.Select(m => m.id).Where(id => !activeProfile.modules.Contains(id));
   var (of, oc) = Collect(otherMods);
   failureReason = (of.Count > 0 || oc.Count > 0)
    ? UiI18n.T("该图标属于其他周目路线（当前周目不含）", "Marker belongs to another playthrough profile")
    : UiI18n.T($"向导库中无对应收集目标（{ShortLabel(hover)}）", $"Not in guide library ({ShortLabel(hover)})");
   return null;
  }

  var pending = pool.Where(c => liveCompletion?.Invoke(c.step) != true && isUnavailableOrSkipped?.Invoke(c.step) != true).ToList();
  if (pending.Count == 0) {
   failureReason = UiI18n.T($"该目标已完成或已跳过（{pool[0].step.title}）", $"Target already completed or skipped ({pool[0].step.title})");
   return null;
  }

  bool wantGrace = hover.category == GraceCategoryId;
  string hText = (hover.text ?? "").Trim();
  int Score((GuideStep step, GuideModule mod, WorldTargetSource src, double dist) c) {
   int sc = 0;
   if (c.mod.id == currentModuleId) sc += 100;
   bool isGrace = string.Equals(c.src.kind, "grace", StringComparison.OrdinalIgnoreCase) || c.step.id.StartsWith("native.grace.", StringComparison.Ordinal);
   if (wantGrace == isGrace) sc += 40;
   if (hText.Length >= 2 && (c.step.title.Contains(hText, StringComparison.OrdinalIgnoreCase) || hText.Contains(c.step.title, StringComparison.OrdinalIgnoreCase))) sc += 30;
   return sc;
  }

  var ordered = pending
   .OrderByDescending(Score)
   .ThenBy(c => c.dist)
   .ToList();
  var best = ordered[0];
  var ambIds = ordered.Count > 1 ? ordered.Skip(1).Take(6).Select(x => x.step.id).ToArray() : Array.Empty<string>();
  string flagOut = !string.IsNullOrWhiteSpace(best.src.flag) ? best.src.flag : string.Join(',', FixedGuide.Flags(best.step.plan));
  return new HoverTargetMatch(
   best.step.id,
   UiI18n.StepTitle(best.step),
   best.mod.id,
   UiI18n.ModuleTitle(best.mod),
   best.mod.id != currentModuleId,
   best.src.map,
   best.src.position,
   best.src.kind,
   flagOut,
   matchKind,
   ambIds);
 }

 static string ShortLabel(MfgHoverSnapshot h) =>
  !string.IsNullOrWhiteSpace(h.text) ? h.text : $"row={h.origRowId}";
}

sealed class HoverProbeController {
 public const string PendingReordersRelPath = "user-feedback/pending-reorders.jsonl";
 public bool Probing { get; private set; }
 public bool StartedWithOverlayMapOpen { get; private set; }
 public float[]? ProbeStartPlayerPos { get; private set; }
 public HoverProbeResult? LastResult { get; private set; }
 public bool HasPreview { get; private set; }
 public string StatusText { get; private set; } = "";
 public bool IsSuccessTone { get; private set; }
 public bool IsErrorTone { get; private set; }
 public string? ActiveOverrideEntryId { get; private set; }
 public string? ActiveOverrideStepId { get; private set; }
 public string? ActiveOverrideLabel { get; private set; }
 public long Version { get; private set; }

 public void BeginProbe(string label, bool isCrossModule, bool overlayMapOpen, float[] playerPos) {
  Probing = true;
  HasPreview = false;
  StartedWithOverlayMapOpen = overlayMapOpen;
  ProbeStartPlayerPos = (float[])playerPos.Clone();
  LastResult = null;
  IsSuccessTone = false;
  IsErrorTone = false;
  var crossTag = isCrossModule ? UiI18n.T(" [跨模块]", " [Cross-Mod]") : "";
  StatusText = UiI18n.T($"连通测试中 (最多60s，再按Ctrl+J取消)… {label}{crossTag}", $"Probing (max 60s, Ctrl+J cancels)... {label}{crossTag}");
  RouteChainBuilder.HoverPreviewActive = false;
  Version++;
 }

 public void SetFailed(string reason, HoverTargetMatch? matched = null, MfgHoverSnapshot? hover = null, string playerMap = "", float[]? playerPos = null) {
  Probing = false;
  HasPreview = false;
  IsSuccessTone = false;
  IsErrorTone = true;
  LastResult = new HoverProbeResult(false, hover?.origRowId ?? 0, hover, matched, null, 0, 0, playerMap, playerPos ?? Array.Empty<float>(), reason, DateTimeOffset.UtcNow);
  StatusText = "✗ " + reason;
  RouteChainBuilder.HoverPreviewActive = false;
  Version++;
 }

 public void SetCancelled(string reason) {
  if (!Probing && !HasPreview) return;
  Probing = false;
  HasPreview = false;
  IsSuccessTone = false;
  IsErrorTone = false;
  StatusText = reason;
  RouteChainBuilder.HoverPreviewActive = false;
  Version++;
 }

 public void SetReady(MfgHoverSnapshot hover, HoverTargetMatch matched, OfflineRoute route, string playerMap, float[] playerPos, double searchMs) {
  Probing = false;
  double dist = RouteChainBuilder.PolylineLengthM(route.points);
  LastResult = new HoverProbeResult(true, hover.origRowId, hover, matched, route, dist, searchMs, playerMap, (float[])playerPos.Clone(), "", DateTimeOffset.UtcNow);
  HasPreview = true;
  IsSuccessTone = true;
  IsErrorTone = false;
  string crossTag = matched.isCrossModule ? UiI18n.T($" [跨模块:{matched.moduleTitle}]", $" [Cross-Mod:{matched.moduleTitle}]") : "";
  string ambTag = matched.ambiguousStepIds.Length > 0 ? UiI18n.T($" (+{matched.ambiguousStepIds.Length}同点)", $" (+{matched.ambiguousStepIds.Length} co-located)") : "";
  string dmgTag = route.HasDamageExpected ? UiI18n.T(" ⚠掉血", " ⚠Dmg") : "";
  string actTag = route.actions is { Length: > 0 } ? UiI18n.T($" · {route.actions.Length}处动作", $" · {route.actions.Length} acts") : "";
  StatusText = UiI18n.T(
   $"✓ 可连通 {dist:F0}m ({searchMs / 1000.0:F1}s){crossTag}{ambTag}{dmgTag}{actTag}｜{matched.stepTitle} · 按 Ctrl+K 临时插队",
   $"✓ Connected {dist:F0}m ({searchMs / 1000.0:F1}s){crossTag}{ambTag}{dmgTag}{actTag} | {matched.stepTitle} · Ctrl+K to prepend");
  RouteChainBuilder.HoverPreviewActive = true;
  Version++;
 }

 public void ClearPreview() {
  if (!HasPreview && !RouteChainBuilder.HoverPreviewActive) return;
  HasPreview = false;
  RouteChainBuilder.HoverPreviewActive = false;
  Version++;
 }

 public bool CanAcceptCurrentHover(MfgHoverSnapshot? liveHover, out string reason) {
  reason = "";
  if (Probing) {
   reason = UiI18n.T("正在测试连通性，请等待结果或先取消", "Probe in progress; wait or cancel first");
   return false;
  }
  var last = LastResult;
  if (last == null || !last.ok || last.matched == null || last.route == null) {
   reason = UiI18n.T("请先悬停 MFG 图标并按 Ctrl+J 测试连通", "Press Ctrl+J on an MFG icon first");
   return false;
  }
  if (DateTimeOffset.UtcNow - last.at > TimeSpan.FromMinutes(5)) {
   reason = UiI18n.T("上次连通测试已超过 5 分钟，请重按 Ctrl+J", "Last probe expired (>5m); press Ctrl+J again");
   return false;
  }
  if (liveHover != null && liveHover.mapOpen && liveHover.matched && liveHover.origRowId != last.hoverOrigRowId) {
   reason = UiI18n.T("悬停目标已切换，请先对当前图标按 Ctrl+J 测试", "Hovered icon changed; press Ctrl+J on the new icon first");
   return false;
  }
  return true;
 }

 public static string ReadGuideRelease(string hudRoot) {
  try {
   var p = Path.Combine(hudRoot, "release-meta.json");
   if (File.Exists(p)) {
    using var doc = JsonDocument.Parse(File.ReadAllText(p));
    if (doc.RootElement.TryGetProperty("guideRelease", out var gr) && gr.ValueKind == JsonValueKind.String)
     return gr.GetString() ?? "";
   }
  } catch { }
  return "";
 }

 public string RecordReorderAndActivate(
  string hudRoot,
  string guideId,
  int? slot,
  string currentModuleId,
  string currentModuleTitle,
  string? currentStepId,
  string? currentStepTitle,
  string? prevStepId,
  string[] openFlagsSnapshot,
  string? filePathOverride = null) {
  var last = LastResult ?? throw new InvalidOperationException("No ready probe result");
  var m = last.matched ?? throw new InvalidOperationException("No matched step");
  var h = last.hover;
  var r = last.route;
  var entryId = "hr-" + DateTimeOffset.UtcNow.ToString("yyyyMMdd-HHmmssfff") + "-" + Guid.NewGuid().ToString("N")[..8];
  var targetPath = filePathOverride ?? Path.Combine(hudRoot, PendingReordersRelPath);
  var dir = Path.GetDirectoryName(targetPath);
  if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
  var rec = new {
   entryId,
   kind = "reorder",
   at = DateTimeOffset.UtcNow,
   guideRelease = ReadGuideRelease(hudRoot),
   guideId,
   slot,
   sessionOnly = true,
   currentModuleId,
   currentModuleTitle,
   currentStepId,
   currentStepTitle,
   prevStepId,
   insertStepId = m.stepId,
   insertStepTitle = m.stepTitle,
   insertModuleId = m.moduleId,
   insertModuleTitle = m.moduleTitle,
   isCrossModule = m.isCrossModule,
   matchKind = m.matchKind,
   ambiguousStepIds = m.ambiguousStepIds,
   mfgRowId = h?.origRowId ?? 0,
   mfgCategory = h?.category ?? -1,
   mfgText = h?.text ?? "",
   mfgDisableFlags = h?.disableFlags ?? Array.Empty<uint>(),
   mfgClearedFlag = h?.clearedFlag ?? 0,
   playerMap = last.playerMap,
   playerPos = last.playerPos,
   targetMap = m.map,
   targetPos = m.position,
   openEntranceFlags = openFlagsSnapshot,
   routeDistanceM = Math.Round(last.distanceM, 2),
   routePointsCount = r?.points?.Length ?? 0,
   routeSearchMs = Math.Round(last.searchMs, 1),
   routeDamageExpected = r?.HasDamageExpected ?? false,
   routeActions = (r?.actions ?? Array.Empty<OfflineAction>()).Select(a => new { a.kind, a.interaction, a.instruction, a.damageExpected }).ToArray()
  };
  File.AppendAllText(targetPath, JsonSerializer.Serialize(rec) + Environment.NewLine, new System.Text.UTF8Encoding(false));
  ActiveOverrideEntryId = entryId;
  ActiveOverrideStepId = m.stepId;
  ActiveOverrideLabel = m.isCrossModule ? $"{m.stepTitle} [{m.moduleTitle}]" : m.stepTitle;
  ClearPreview();
  IsSuccessTone = true;
  IsErrorTone = false;
  StatusText = UiI18n.T(
   $"✓ 已临时插队（已后台记录）：{ActiveOverrideLabel} · 关图即可跟随导航线",
   $"✓ Prepended (logged): {ActiveOverrideLabel} · Close map to follow trail");
  Version++;
  return entryId;
 }

 public void RecordUndo(string hudRoot, string? filePathOverride = null) {
  if (ActiveOverrideEntryId != null) {
   try {
    var targetPath = filePathOverride ?? Path.Combine(hudRoot, PendingReordersRelPath);
    var dir = Path.GetDirectoryName(targetPath);
    if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
    var rec = new {
     entryId = "hu-" + DateTimeOffset.UtcNow.ToString("yyyyMMdd-HHmmssfff") + "-" + Guid.NewGuid().ToString("N")[..8],
     kind = "undo",
     revertsEntryId = ActiveOverrideEntryId,
     stepId = ActiveOverrideStepId,
     at = DateTimeOffset.UtcNow
    };
    File.AppendAllText(targetPath, JsonSerializer.Serialize(rec) + Environment.NewLine, new System.Text.UTF8Encoding(false));
   } catch { }
  }
  ActiveOverrideEntryId = null;
  ActiveOverrideStepId = null;
  ActiveOverrideLabel = null;
  ClearPreview();
  IsSuccessTone = false;
  IsErrorTone = false;
  StatusText = UiI18n.T("已撤销临时插队，恢复原目标", "Temporary prepend undone; original goal restored");
  Version++;
 }

 public void ClearOverrideCompleted() {
  if (ActiveOverrideEntryId == null && ActiveOverrideStepId == null) return;
  var label = ActiveOverrideLabel ?? ActiveOverrideStepId ?? "";
  ActiveOverrideEntryId = null;
  ActiveOverrideStepId = null;
  ActiveOverrideLabel = null;
  IsSuccessTone = true;
  IsErrorTone = false;
  StatusText = UiI18n.T($"✓ 临时插队已完成，自动回到原目标：{label}", $"✓ Prepended target done; restored main goal: {label}");
  Version++;
 }
}

static class HoverProbeTests {
 public static void Tests() {
  var m1 = new GuideModule("mod.cur", "当前区域", new[] { "m60_49_54_00" }, true, "", new List<GuideStep> {
   new("s_cur_1", "步骤一", new("拾取步骤一","flag_true","1001","test",""), "ready", true, true, true, new[]{"test"}, Array.Empty<string>()),
   new("s_cur_2", "步骤二", new("拾取步骤二","flag_true","1002","test",""), "ready", true, true, true, new[]{"test"}, Array.Empty<string>())
  }, orderedCollection: true);
  var m2 = new GuideModule("mod.other", "其他区域", new[] { "m60_49_54_00" }, true, "", new List<GuideStep> {
   new("s_other_1", "失色锻造石", new("拾取失色锻造石","flag_true","2001","test",""), "ready", true, true, true, new[]{"test"}, Array.Empty<string>()),
   new("s_other_done", "已完成物品", new("拾取已完成物品","flag_true","2002","test",""), "ready", true, true, true, new[]{"test"}, Array.Empty<string>())
  });
  var prof = new GuideProfile("ng", "NG", "", "", "", new[] { "mod.cur", "mod.other" });
  var lib = new GuideLibrary(1, "ng", new List<GuideProfile> { prof }, new List<GuideModule> { m1, m2 });
  var tgts = new Dictionary<string, WorldTargetSource[]> {
   ["s_cur_1"] = new[] { new WorldTargetSource("s_cur_1", "1001", "m60_49_54_00", new[] { 10f, 0f, 10f }, "item", "s_cur_1") },
   ["s_cur_2"] = new[] { new WorldTargetSource("s_cur_2", "1002", "m60_49_54_00", new[] { 20f, 0f, 10f }, "item", "s_cur_2") },
   ["s_other_1"] = new[] { new WorldTargetSource("s_other_1", "2001", "m60_49_54_00", new[] { 30f, 0f, 10f }, "item", "s_other_1") },
   ["s_other_done"] = new[] { new WorldTargetSource("s_other_done", "2002", "m60_49_54_00", new[] { 40f, 0f, 10f }, "item", "s_other_done") },
  };
  Func<GuideStep, bool?> liveDone = s => s.id == "s_other_done" ? true : false;

  // 1. Cross-module flag match allowed and flagged
  var hoverCross = new MfgHoverSnapshot(true, true, 0, 5001, 5001, 18, new uint[] { 2001 }, 0, 60, 49, 54, 0, 30f, 0f, 10f, 1, "失色锻造石", 100);
  var hit = HoverTargetMatcher.Match(hoverCross, lib, prof, "mod.cur", tgts, liveDone, null, out var err);
  if (hit == null || hit.stepId != "s_other_1" || !hit.isCrossModule || hit.matchKind != "flag")
   throw new Exception($"Expected cross-module flag match for s_other_1, got {hit?.stepId} / {err}");

  // 2. Out-of-library target rejected
  var hoverUnknown = new MfgHoverSnapshot(true, true, 0, 9999, 9999, 18, new uint[] { 999999 }, 0, 60, 49, 54, 0, 200f, 0f, 200f, 1, "蘑菇", 100);
  if (HoverTargetMatcher.Match(hoverUnknown, lib, prof, "mod.cur", tgts, liveDone, null, out err) != null || !err.Contains("无对应"))
   throw new Exception($"Out-of-library target must be rejected: {err}");

  // 3. Completed target rejected
  var hoverDone = new MfgHoverSnapshot(true, true, 0, 5002, 5002, 18, new uint[] { 2002 }, 0, 60, 49, 54, 0, 40f, 0f, 10f, 1, "已完成物品", 100);
  if (HoverTargetMatcher.Match(hoverDone, lib, prof, "mod.cur", tgts, liveDone, null, out err) != null || !err.Contains("已完成"))
   throw new Exception($"Completed target must be rejected: {err}");

  // 4. Coord fallback matches within 3m
  var hoverCoord = new MfgHoverSnapshot(true, true, 0, 5003, 5003, 18, Array.Empty<uint>(), 0, 60, 49, 54, 0, 11.5f, 1f, 10.5f, 1, "步骤一", 100);
  var cHit = HoverTargetMatcher.Match(hoverCoord, lib, prof, "mod.cur", tgts, liveDone, null, out err);
  if (cHit == null || cHit.stepId != "s_cur_1" || cHit.isCrossModule || cHit.matchKind != "coord")
   throw new Exception($"Expected coord fallback match for s_cur_1, got {cHit?.stepId} / {err}");

  // 5. Controller guards: Ctrl+K blocked before Ctrl+J, blocked after hover switches, allowed when same row ready, records JSONL + undo
  var ctrl = new HoverProbeController();
  if (ctrl.CanAcceptCurrentHover(hoverCross, out _)) throw new Exception("Ctrl+K must be rejected before Ctrl+J");
  var route = new OfflineRoute("s_other_1", "m60_00_00_00", new[] { 30f, 0f, 10f }, new[] { new[] { 10f, 0f, 10f }, new[] { 30f, 0f, 10f } }, 1, 120.0, Array.Empty<OfflineAction>());
  ctrl.SetReady(hoverCross, hit, route, "m60_49_54_00", new[] { 10f, 0f, 10f }, 120.0);
  if (!ctrl.HasPreview || !RouteChainBuilder.HoverPreviewActive) throw new Exception("HoverPreviewActive must be set when probe is ready");
  if (ctrl.CanAcceptCurrentHover(hoverCoord, out _)) throw new Exception("Ctrl+K must be rejected when hovered icon changed");
  if (!ctrl.CanAcceptCurrentHover(hoverCross, out err)) throw new Exception("Ctrl+K should accept same ready hover target: " + err);
  var tmpFile = Path.Combine(Path.GetTempPath(), "wg-hover-probe-test-" + Guid.NewGuid().ToString("N") + ".jsonl");
  try {
   var eid = ctrl.RecordReorderAndActivate(Path.GetTempPath(), "ng", 1, "mod.cur", "当前区域", "s_cur_1", "步骤一", null, Array.Empty<string>(), tmpFile);
   if (ctrl.HasPreview || RouteChainBuilder.HoverPreviewActive) throw new Exception("Accepting reorder must clear hover preview");
   ctrl.RecordUndo(Path.GetTempPath(), tmpFile);
   var lines = File.ReadAllLines(tmpFile);
   if (lines.Length != 2) throw new Exception($"Expected 2 JSONL lines (reorder+undo), got {lines.Length}");
   using var d0 = JsonDocument.Parse(lines[0]);
   using var d1 = JsonDocument.Parse(lines[1]);
   if (d0.RootElement.GetProperty("kind").GetString() != "reorder" || !d0.RootElement.GetProperty("isCrossModule").GetBoolean() || d0.RootElement.GetProperty("entryId").GetString() != eid)
    throw new Exception("Reorder JSONL payload malformed");
   if (d1.RootElement.GetProperty("kind").GetString() != "undo" || d1.RootElement.GetProperty("revertsEntryId").GetString() != eid)
    throw new Exception("Undo JSONL payload malformed");
  } finally {
   RouteChainBuilder.HoverPreviewActive = false;
   try { File.Delete(tmpFile); } catch { }
  }

  // 6. FixedGuide session override works in orderedCollection + cross-module, adds WatchIds, does not touch disk, auto-clears on completion
  var fg = new FixedGuide(lib);
  fg.SetSessionOverride("s_other_1");
  if (!fg.WatchIds().Contains("2001")) throw new Exception("Session override step flag missing from WatchIds()");
  var t0 = DateTimeOffset.UtcNow;
  JsonElement MakeSnap(DateTimeOffset at, bool f2001) => JsonDocument.Parse(JsonSerializer.Serialize(new {
   at, map = "m60_49_54_00", hp = 100, saveSlot = 0, flags = new Dictionary<string, bool> { ["1001"] = false, ["1002"] = false, ["2001"] = f2001, ["2002"] = true }
  })).RootElement;
  fg.Initialize(0, "m60_49_54_00", null);
  fg.SetSessionOverride("s_other_1");
  FixedDecision dec = new("waiting", null, 0, 2, 0, new(), "");
  for (int i = 0; i < 4; i++) dec = fg.Evaluate(MakeSnap(t0.AddMilliseconds(i * 200), false), t0.AddMilliseconds(i * 200 + 10));
  if (dec.kind != "active" || dec.step?.id != "s_other_1") throw new Exception($"Session override failed in ordered module: {dec.kind} / {dec.step?.id}");
  for (int i = 4; i < 8; i++) dec = fg.Evaluate(MakeSnap(t0.AddMilliseconds(i * 200), true), t0.AddMilliseconds(i * 200 + 10));
  if (fg.SessionOverrideStepId != null) throw new Exception("Session override failed to auto-clear upon completion");
  if (dec.step?.id == "s_other_1") throw new Exception("Completed override step stayed active");

  // 7. Parse hover JSON edge cases
  var parsed = MfgHoverReader.Parse("{\"schema\":\"wg-hover-target/v1\",\"mapOpen\":false,\"matched\":true,\"origRowId\":123,\"disableFlags\":[777]}");
  if (parsed == null || parsed.mapOpen || parsed.origRowId != 123 || parsed.disableFlags.Length != 1 || parsed.disableFlags[0] != 777)
   throw new Exception("MfgHoverReader.Parse failed");

  // 8. DebugToolsSettings default-off & fail-closed positive/negative tests
  var dbgDir = Path.Combine(Path.GetTempPath(), "wg-dbg-cfg-" + Guid.NewGuid().ToString("N"));
  Directory.CreateDirectory(dbgDir);
  try {
   var dMissing = DebugToolsSettings.Load(dbgDir);
   if (dMissing.playbackTools || dMissing.hoverReorderTools) throw new Exception("Missing debug-tools-settings.json must default to false/false");
   var cfgPath = Path.Combine(dbgDir, DebugToolsSettings.FileName);
   File.WriteAllText(cfgPath, "{invalid-json");
   var dBad = DebugToolsSettings.Load(dbgDir);
   if (dBad.playbackTools || dBad.hoverReorderTools) throw new Exception("Corrupt debug-tools-settings.json must fail closed");
   File.WriteAllText(cfgPath, "{\"playbackTools\":true,\"hoverReorderTools\":false}");
   File.SetLastWriteTimeUtc(cfgPath, DateTime.UtcNow.AddSeconds(1));
   var dHalf = DebugToolsSettings.Load(dbgDir);
   if (!dHalf.playbackTools || dHalf.hoverReorderTools) throw new Exception("Expected playbackTools=true, hoverReorderTools=false");
   File.WriteAllText(cfgPath, "{\"playbackTools\":true,\"hoverReorderTools\":true}");
   File.SetLastWriteTimeUtc(cfgPath, DateTime.UtcNow.AddSeconds(2));
   var dAll = DebugToolsSettings.Load(dbgDir);
   if (!dAll.playbackTools || !dAll.hoverReorderTools) throw new Exception("Expected both debug flags true");
  } finally {
   try { Directory.Delete(dbgDir, true); } catch { }
  }
 }
}
