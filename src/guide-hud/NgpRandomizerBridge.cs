using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace GuideTestHud;

sealed record NgpRandomizerSnapshot(
 string rulesPath,
 bool rulesFound,
 string hostOwner,
 bool masterEnabled,
 bool randomizerEnabled,
 int minNgCycle,
 bool nativeStatusFound,
 string nativeOwner,
 bool nativeActive,
 string nativeTier,
 int nativePatchedLots,
 int nativeEnemySlots,
 int? nativeNgCycle,
 string nativeError,
 string error
);

static class NgpRandomizerBridge {
 public const string DefaultOwner = "ngp-me3-host";
 public const string GuideOwner = "guide-hud";

 public static string ResolveRulesPath(string hudRoot, Func<string, string?>? getEnv = null) {
  getEnv ??= Environment.GetEnvironmentVariable;
  var env = getEnv("ER_NGP_RULES_PATH");
  if (!string.IsNullOrWhiteSpace(env)) return Path.GetFullPath(env.Trim());

  var cfgPath = Path.Combine(hudRoot, "ground-guide", "ngp-randomizer", "config.json");
  if (File.Exists(cfgPath)) {
   try {
    using var doc = JsonDocument.Parse(File.ReadAllText(cfgPath));
    if (doc.RootElement.TryGetProperty("rulesPath", out var rp) && rp.ValueKind == JsonValueKind.String) {
     var s = rp.GetString();
     if (!string.IsNullOrWhiteSpace(s)) return Path.GetFullPath(s.Trim());
    }
   } catch { }
  }

  var candidates = new[] {
   Path.Combine(hudRoot, "ground-guide", "ngp-randomizer", "conversion-rules.json"),
   Path.Combine(hudRoot, "ng-plus-collection", "devloop", "rules", "conversion-rules.json"),
   Path.GetFullPath(Path.Combine(hudRoot, "..", "..", "ng-plus-collection", "devloop", "rules", "conversion-rules.json")),
  };
  foreach (var c in candidates) {
   if (File.Exists(c)) return c;
  }
  return candidates[0];
 }

 static string ReadStringOrDefault(JsonObject obj, string key, string fallback) {
  if (!obj.TryGetPropertyValue(key, out var node) || node == null) return fallback;
  try {
   var s = node.GetValue<string>();
   return string.IsNullOrWhiteSpace(s) ? fallback : s.Trim();
  } catch {
   return fallback;
  }
 }

 static bool ReadBoolOrDefault(JsonObject obj, string key, bool fallback) {
  if (!obj.TryGetPropertyValue(key, out var node) || node == null) return fallback;
  try { return node.GetValue<bool>(); } catch { return fallback; }
 }

 static int ReadIntOrDefault(JsonObject obj, string key, int fallback) {
  if (!obj.TryGetPropertyValue(key, out var node) || node == null) return fallback;
  try { return node.GetValue<int>(); } catch { return fallback; }
 }

 public static NgpRandomizerSnapshot ReadStatus(string hudRoot, string? rulesPathOverride = null, string? nativeStatusPathOverride = null) {
  var rulesPath = rulesPathOverride ?? ResolveRulesPath(hudRoot);
  bool rulesFound = false;
  string hostOwner = DefaultOwner;
  bool masterEnabled = false;
  bool randEnabled = false;
  int minNgCycle = 2;
  string error = "";

  if (File.Exists(rulesPath)) {
   rulesFound = true;
   try {
    var rootNode = JsonNode.Parse(File.ReadAllText(rulesPath))?.AsObject()
     ?? throw new InvalidDataException(UiI18n.T("规则文件不是有效 JSON 对象","Rules file is not a valid JSON object"));
    hostOwner = ReadStringOrDefault(rootNode, "hostOwner", DefaultOwner);
    masterEnabled = ReadBoolOrDefault(rootNode, "enabled", false);
    if (rootNode.TryGetPropertyValue("randomizer", out var rNode) && rNode is JsonObject rObj) {
     randEnabled = ReadBoolOrDefault(rObj, "enabled", false);
     minNgCycle = ReadIntOrDefault(rObj, "minNgCycle", 2);
    }
   } catch (Exception ex) {
    error = ex.Message;
   }
  }

  var statusPath = nativeStatusPathOverride ?? Path.Combine(hudRoot, "ground-guide", "native-status.json");
  bool nativeFound = false;
  string nativeOwner = "";
  bool nativeActive = false;
  string nativeTier = "";
  int nativePatched = 0;
  int nativeEnemy = 0;
  int? nativeNg = null;
  string nativeErr = "";

  if (File.Exists(statusPath)) {
   try {
    using var doc = JsonDocument.Parse(File.ReadAllText(statusPath));
    var r = doc.RootElement;
    if (r.TryGetProperty("randomizerOwner", out var oEl) && oEl.ValueKind == JsonValueKind.String) {
     nativeFound = true;
     nativeOwner = oEl.GetString() ?? "";
    }
    if (r.TryGetProperty("randomizerActive", out var aEl) && aEl.ValueKind is JsonValueKind.True or JsonValueKind.False) {
     nativeFound = true;
     nativeActive = aEl.GetBoolean();
    }
    if (r.TryGetProperty("randomizerTier", out var tEl) && tEl.ValueKind == JsonValueKind.String) nativeTier = tEl.GetString() ?? "";
    if (r.TryGetProperty("randomizerPatchedLots", out var pEl) && pEl.TryGetInt32(out var pv)) nativePatched = pv;
    if (r.TryGetProperty("randomizerEnemySlots", out var eEl) && eEl.TryGetInt32(out var ev)) nativeEnemy = ev;
    if (r.TryGetProperty("randomizerNgCycle", out var ngEl) && ngEl.ValueKind == JsonValueKind.Number && ngEl.TryGetInt32(out var ngv)) nativeNg = ngv;
    if (r.TryGetProperty("randomizerError", out var erEl) && erEl.ValueKind == JsonValueKind.String) nativeErr = erEl.GetString() ?? "";
   } catch { }
  }

  return new NgpRandomizerSnapshot(
   rulesPath, rulesFound, hostOwner, masterEnabled, randEnabled, minNgCycle,
   nativeFound, nativeOwner, nativeActive, nativeTier, nativePatched, nativeEnemy, nativeNg, nativeErr, error
  );
 }

 public static string LocalizedTier(string? rawTier) => UiI18n.TranslateRandomizerTierLabel(rawTier);

 /// Atomically toggles randomization ON/OFF for ANY playthrough (including NG0/NG+1)
 /// without modifying `hostOwner` or unrelated fields.
 public static bool ToggleRandomizerEnabled(string hudRoot, out bool newState, out string error, string? rulesPathOverride = null) {
  newState = false;
  error = "";
  var rulesPath = rulesPathOverride ?? ResolveRulesPath(hudRoot);
  if (!File.Exists(rulesPath)) {
   error = UiI18n.T($"未找到随机规则文件：{rulesPath}",$"Randomizer rules file not found: {rulesPath}");
   return false;
  }
  try {
   var raw = File.ReadAllText(rulesPath);
   var rootObj = JsonNode.Parse(raw)?.AsObject()
    ?? throw new InvalidDataException(UiI18n.T("随机规则格式无效","Invalid randomizer rules format"));
   if (rootObj["randomizer"] is not JsonObject rObj) {
    throw new InvalidDataException(UiI18n.T("随机规则缺少 randomizer 配置段","Randomizer rules missing 'randomizer' section"));
   }
   bool curEnabled = ReadBoolOrDefault(rootObj, "enabled", false) && ReadBoolOrDefault(rObj, "enabled", false);
   newState = !curEnabled;
   rootObj["enabled"] = newState;
   rObj["enabled"] = newState;
   if (newState) {
    rootObj["minNgCycle"] = 0;
    rObj["minNgCycle"] = 0;
    if (rObj["valueLadder"] is JsonArray ladder) {
     bool hasZeroTier = false;
     foreach (var item in ladder) {
      if (item is JsonObject tier && ReadIntOrDefault(tier, "minCycle", 99) == 0) {
       hasZeroTier = true;
       break;
      }
     }
     if (!hasZeroTier) {
      ladder.Insert(0, new JsonObject {
       ["minCycle"] = 0,
       ["label"] = "一至二周目（NG0–NG+1）· 自由随机与初阶奖励",
       ["weightRefineableGear"] = 45,
       ["weightTopMaterial"] = 20,
       ["weightHighRune"] = 20,
       ["weightRareConsumable"] = 15,
       ["topStonePct"] = 20,
       ["runeMinPct"] = 35,
       ["runeMaxPct"] = 65,
       ["materialQty"] = 1,
       ["consumableQtyMin"] = 1,
       ["consumableQtyMax"] = 2,
       ["preciousQtyMult"] = 1,
       ["rareMinTier"] = 1
      });
     }
    }
   }

   var bakPath = rulesPath + ".bak-pre-hud-toggle";
   if (!File.Exists(bakPath)) {
    File.Copy(rulesPath, bakPath, overwrite: false);
   }

   var outJson = rootObj.ToJsonString(new JsonSerializerOptions { WriteIndented = true, Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping });
   var tmpPath = rulesPath + ".hud-toggle.tmp";
   File.WriteAllText(tmpPath, outJson + Environment.NewLine, new System.Text.UTF8Encoding(false));
   File.Move(tmpPath, rulesPath, overwrite: true);
   return true;
  } catch (Exception ex) {
   error = ex.Message;
   return false;
  }
 }

 public static void Tests() {
  var tmp = Path.Combine(Path.GetTempPath(), "wg-ngp-rand-bridge-" + Guid.NewGuid().ToString("N"));
  Directory.CreateDirectory(tmp);
  try {
   // 1. Path resolver priority: env > ground-guide/ngp-randomizer/config.json > portable file
   var portableDir = Path.Combine(tmp, "ground-guide", "ngp-randomizer");
   Directory.CreateDirectory(portableDir);
   var portableRules = Path.Combine(portableDir, "conversion-rules.json");
   File.WriteAllText(portableRules, "{}");
   if (!string.Equals(ResolveRulesPath(tmp, _ => null), portableRules, StringComparison.OrdinalIgnoreCase))
    throw new Exception("Portable fallback path mismatch");

   var cfgRules = Path.Combine(tmp, "shared-rules.json");
   File.WriteAllText(cfgRules, "{}");
   File.WriteAllText(Path.Combine(portableDir, "config.json"), JsonSerializer.Serialize(new { rulesPath = cfgRules }));
   if (!string.Equals(ResolveRulesPath(tmp, _ => null), cfgRules, StringComparison.OrdinalIgnoreCase))
    throw new Exception("config.json rulesPath should override portable fallback");

   var envRules = Path.Combine(tmp, "env-rules.json");
   File.WriteAllText(envRules, "{}");
   if (!string.Equals(ResolveRulesPath(tmp, k => k == "ER_NGP_RULES_PATH" ? envRules : null), envRules, StringComparison.OrdinalIgnoreCase))
    throw new Exception("ER_NGP_RULES_PATH should have highest priority");

   // 2. Toggle turns both switches OFF/ON, opens NG0 on ON, preserves hostOwner & unrelated fields
   var testRules = Path.Combine(tmp, "conversion-rules.json");
   File.WriteAllText(testRules, """
    {
      "schema": "ngp-conversion-rules/v4",
      "hostOwner": "guide-hud",
      "enabled": true,
      "minNgCycle": 1,
      "customKeepField": "keep-me",
      "randomizer": {
        "enabled": true,
        "minNgCycle": 2,
        "seedSalt": 12345,
        "valueLadder": [
          { "minCycle": 2, "label": "NG+2" }
        ]
      }
    }
    """);
   var snap0 = ReadStatus(tmp, testRules, Path.Combine(tmp, "missing-status.json"));
   if (!snap0.rulesFound || snap0.hostOwner != "guide-hud" || !snap0.randomizerEnabled || snap0.minNgCycle != 2)
    throw new Exception("Initial snapshot parsed incorrectly");

   if (!ToggleRandomizerEnabled(tmp, out var st1, out var e1, testRules) || st1)
    throw new Exception("First toggle should turn OFF: " + e1);
   if (!File.Exists(testRules + ".bak-pre-hud-toggle"))
    throw new Exception("Expected one-time backup .bak-pre-hud-toggle");
   var afterOff = JsonNode.Parse(File.ReadAllText(testRules))!.AsObject();
   if (afterOff["hostOwner"]!.GetValue<string>() != "guide-hud")
    throw new Exception("Toggle must NEVER modify hostOwner");
   if (afterOff["customKeepField"]!.GetValue<string>() != "keep-me")
    throw new Exception("Toggle must preserve unrelated fields");
   if (afterOff["enabled"]!.GetValue<bool>() || afterOff["randomizer"]!["enabled"]!.GetValue<bool>())
    throw new Exception("OFF toggle must disable both enabled and randomizer.enabled");

   if (!ToggleRandomizerEnabled(tmp, out var st2, out var e2, testRules) || !st2)
    throw new Exception("Second toggle should turn ON: " + e2);
   var afterOn = JsonNode.Parse(File.ReadAllText(testRules))!.AsObject();
   if (afterOn["hostOwner"]!.GetValue<string>() != "guide-hud" || !afterOn["enabled"]!.GetValue<bool>() || !afterOn["randomizer"]!["enabled"]!.GetValue<bool>())
    throw new Exception("ON toggle failed or modified hostOwner");
   if (afterOn["minNgCycle"]!.GetValue<int>() != 0 || afterOn["randomizer"]!["minNgCycle"]!.GetValue<int>() != 0)
    throw new Exception("ON toggle must enable randomization for every playthrough (minNgCycle=0)");
   var ladderAfter = afterOn["randomizer"]!["valueLadder"]!.AsArray();
   if (ladderAfter[0]!["minCycle"]!.GetValue<int>() != 0 || ladderAfter.Count != 2)
    throw new Exception("ON toggle should prepend a minCycle=0 ladder tier without dropping existing tiers");

   // 3. Corrupt JSON fails closed without touching original file
   var badRules = Path.Combine(tmp, "bad.json");
   File.WriteAllText(badRules, "{invalid");
   if (ToggleRandomizerEnabled(tmp, out _, out _, badRules))
    throw new Exception("Corrupt JSON must fail closed");
  } finally {
   try { Directory.Delete(tmp, true); } catch { }
  }
 }
}
