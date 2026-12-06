using System;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;

// Tickets 20261206-103051-c38a7413 & 20261206-103226-fa5a6286:
// Region-aware guidance for Academy Main Gate (liurnia.academy-gate.*).
// Matches waygate-routes.json academy.south-seal-in excludeSourceBounds:
//   - Outside the elevated Main Gate plaza/bridge: nearest grace is 76205 雷亚卢卡利亚（南门）,
//     and map target points to the South Gate blue seal teleporter [9070.668, 271.565, 11480.9].
//   - Inside the elevated Main Gate plaza/bridge (or inside m14_00_00_00): returns null so
//     normal local bridge/plaza navigation and 76206 学院正门 nearest-grace advice stay untouched.
internal static class AcademyGateApproach {
 internal const string MainGateGraceStep = "liurnia.academy-gate.76206";
 internal const string SouthGateGraceFlag = "76205";
 internal const string SouthGateGraceName = "雷亚卢卡利亚（南门）";
 internal static readonly float[] SouthSealWorldPos = { 9070.668f, 271.565f, 11480.9f };
 internal const double SouthSealU = 2030.668;
 internal const double SouthSealV = 5031.100;

 internal sealed record OutsideGuidance(string StepId, string GraceFlag, string GraceName, double U, double V, double Height);

 static bool IsAcademyGateStep(string? stepId) =>
  !string.IsNullOrWhiteSpace(stepId) &&
  (stepId.StartsWith("liurnia.academy-gate.", StringComparison.Ordinal) || stepId == "shop.academy-gate.row100680");

 internal static string[] Watch(string? stepId) =>
  IsAcademyGateStep(stepId) ? new[] { SouthGateGraceFlag, "76206" } : Array.Empty<string>();

 static bool? Flag(JsonElement sample, string flag) {
  if (sample.ValueKind != JsonValueKind.Object || !sample.TryGetProperty("flags", out var f) || f.ValueKind != JsonValueKind.Object) return null;
  return f.TryGetProperty(flag, out var v) && v.ValueKind is JsonValueKind.True or JsonValueKind.False ? v.GetBoolean() : null;
 }

 internal static bool TryReadPlayerWorldPosition(JsonElement sample, out string worldMap, out float[] worldPos) {
  worldMap = "";
  worldPos = Array.Empty<float>();
  if (sample.ValueKind != JsonValueKind.Object) return false;
  if (!sample.TryGetProperty("map", out var mEl) || mEl.ValueKind != JsonValueKind.String) return false;
  var map = mEl.GetString() ?? "";
  if (map.Length != 12) return false;
  if (!sample.TryGetProperty("position", out var pEl) || pEl.ValueKind != JsonValueKind.Object) return false;
  if (!pEl.TryGetProperty("x", out var xEl) || !pEl.TryGetProperty("y", out var yEl) || !pEl.TryGetProperty("z", out var zEl)) return false;
  if (xEl.ValueKind != JsonValueKind.Number || yEl.ValueKind != JsonValueKind.Number || zEl.ValueKind != JsonValueKind.Number) return false;
  var x = xEl.GetSingle(); var y = yEl.GetSingle(); var z = zEl.GetSingle();
  if (!float.IsFinite(x) || !float.IsFinite(y) || !float.IsFinite(z)) return false;
  if (map is "m60_00_00_00" or "m61_00_00_00") {
   worldMap = map;
   worldPos = new[] { x, y, z };
   return true;
  }
  if (map.StartsWith("m60_", StringComparison.Ordinal) || map.StartsWith("m61_", StringComparison.Ordinal)) {
   try {
    var origin = WorldMapFrame.Origin(map);
    worldMap = map[..3] + "_00_00_00";
    worldPos = new[] { x + origin[0], y, z + origin[2] };
    return true;
   } catch {
    return false;
   }
  }
  worldMap = map;
  worldPos = new[] { x, y, z };
  return true;
 }

 // Exact match with waygate-routes.json academy.south-seal-in excludeSourceBounds:
 // min=[8800, 260, 11483], max=[9140, 335, 11950] in m60_00_00_00 (or already inside m14_00_00_00).
 internal static bool IsInsidePlaza(string worldMap, float[] worldPos) {
  if (worldMap == "m14_00_00_00") return true;
  if (worldMap != "m60_00_00_00" || worldPos.Length != 3) return false;
  return worldPos[0] >= 8800f && worldPos[0] <= 9140f
      && worldPos[1] >= 260f && worldPos[1] <= 335f
      && worldPos[2] >= 11483f && worldPos[2] <= 11950f;
 }

 internal static bool? IsInsidePlaza(JsonElement sample) {
  if (!TryReadPlayerWorldPosition(sample, out var wm, out var wp)) return null;
  return IsInsidePlaza(wm, wp);
 }

 internal static OutsideGuidance? ResolveOutside(string? stepId, JsonElement sample) {
  if (!IsAcademyGateStep(stepId)) return null;
  var inside = IsInsidePlaza(sample);
  if (inside != false) return null;
  // For 76206 itself (the Main Gate grace), always guide to South Gate blue seal when outside.
  // For bridge/merchant/Yura steps, guide via South Gate blue seal when outside and 76206 is not yet lit
  // (or if player is outside without fast-traveling to 76206, waygate-routes.json also handles ground path).
  if (stepId == MainGateGraceStep || Flag(sample, "76206") != true) {
   return new OutsideGuidance(stepId!, SouthGateGraceFlag, SouthGateGraceName, SouthSealU, SouthSealV, SouthSealWorldPos[1]);
  }
  return null;
 }

 internal static GuideMapPoint MapPoint(OutsideGuidance g) =>
  new(g.StepId, "76206",
   UiI18n.T("学院南门｜蓝色封印传送门", "South Raya Lucaria Gate | Blue Seal Teleporter"),
   g.U, g.V, 0, g.Height, "m60_35_45_00", "waygate",
   "waygate:academy.south-seal-in", "waygate-entry");

 internal static string GraceAdvice(OutsideGuidance g, JsonElement sample) =>
  NearestGraceAdvice.FormatWithCandidates(null, new[] { (g.GraceFlag, g.GraceName) }, sample, null);

 public static void Tests() {
  // 1) Ticket c38a7413: player outside on lake (m60_35_46_00 [53.94, 237.66, -69.50]) -> outside plaza
  using var outsideLake = JsonDocument.Parse("{\"map\":\"m60_35_46_00\",\"position\":{\"x\":53.944946,\"y\":237.663,\"z\":-69.50249},\"flags\":{\"76205\":true,\"76206\":false}}");
  if (IsInsidePlaza(outsideLake.RootElement) != false) throw new Exception("c38a7413 outer lake misclassified as inside Academy plaza");
  var outG = ResolveOutside(MainGateGraceStep, outsideLake.RootElement);
  if (outG == null || outG.GraceFlag != SouthGateGraceFlag || outG.GraceName != SouthGateGraceName)
   throw new Exception("c38a7413 outside lake did not resolve to South Gate 76205 / blue seal");
  if (!GraceAdvice(outG, outsideLake.RootElement).Contains("雷亚卢卡利亚（南门）"))
   throw new Exception("c38a7413 nearest grace advice missing 雷亚卢卡利亚（南门）");
  // Also test outside at 76205 South Gate grace (m60_08_11_02 [490.43, 267.98, -190.86])
  using var atSouthGate = JsonDocument.Parse("{\"map\":\"m60_08_11_02\",\"position\":{\"x\":490.428,\"y\":267.98,\"z\":-190.858},\"flags\":{\"76205\":true,\"76206\":false}}");
  if (IsInsidePlaza(atSouthGate.RootElement) != false || ResolveOutside(MainGateGraceStep, atSouthGate.RootElement) == null)
   throw new Exception("76205 South Gate grace misclassified as inside Academy plaza");
  // Outside bridge merchant before lighting 76206 -> also points to South Gate seal
  if (ResolveOutside("liurnia.academy-gate.160810", outsideLake.RootElement) == null)
   throw new Exception("Outside 160810 with unlit 76206 did not resolve to South Gate seal");

  // 2) Ticket fa5a6286: player INSIDE Academy Main Gate plaza (m60_35_46_00 [-92.11, 321.74, -33.48]) -> inside plaza, must NOT override!
  using var insidePlaza = JsonDocument.Parse("{\"map\":\"m60_35_46_00\",\"position\":{\"x\":-92.10785,\"y\":321.741,\"z\":-33.484085},\"flags\":{\"76205\":true,\"76206\":true}}");
  if (IsInsidePlaza(insidePlaza.RootElement) != true) throw new Exception("fa5a6286 inside plaza misclassified as outside");
  if (ResolveOutside("liurnia.academy-gate.160810", insidePlaza.RootElement) != null)
   throw new Exception("fa5a6286 inside plaza wrongly overrode normal local merchant navigation");
  if (ResolveOutside(MainGateGraceStep, insidePlaza.RootElement) != null)
   throw new Exception("Inside plaza wrongly overrode 76206 grace direct navigation");

  // 3) Inside down at Academy Bridge Merchant (m60_35_45_00 [96.28, 284.61, 46.73]) -> inside plaza/bridge
  using var atMerchant = JsonDocument.Parse("{\"map\":\"m60_35_45_00\",\"position\":{\"x\":96.277,\"y\":284.613,\"z\":46.73},\"flags\":{\"76205\":true,\"76206\":true}}");
  if (IsInsidePlaza(atMerchant.RootElement) != true || ResolveOutside("liurnia.academy-gate.160810", atMerchant.RootElement) != null)
   throw new Exception("Bridge merchant coordinate misclassified as outside");

  // 4) Inside Raya Lucaria Academy (m14_00_00_00) -> inside
  using var inAcademy = JsonDocument.Parse("{\"map\":\"m14_00_00_00\",\"position\":{\"x\":0,\"y\":0,\"z\":0},\"flags\":{\"76205\":true,\"76206\":true}}");
  if (IsInsidePlaza(inAcademy.RootElement) != true) throw new Exception("m14_00_00_00 misclassified as outside");

  // 5) Watch flags for Academy Gate steps include both 76205 and 76206
  var wBridge = Watch("liurnia.academy-gate.160810");
  if (!wBridge.Contains("76205") || !wBridge.Contains("76206") || Watch("liurnia.academy.14007000").Length != 0)
   throw new Exception("AcademyGateApproach.Watch failed to include 76205/76206 for bridge steps");
 }
}
