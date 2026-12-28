using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;

namespace GuideTestHud;

sealed record PythonRuntimeCheck(
 bool ok,
 string? exePath,
 string[] extraArgs,
 string status,
 string messageZh,
 string messageEn,
 string[] missingPackages
);

static class PythonRuntimeLocator {
 public static readonly string[] RequiredPackages = { "numpy", "scipy", "zstandard" };
 const string InstallCmd = "pip install -r app/navigation/requirements.txt";
 const string PythonUrl = "https://www.python.org/downloads/";

 static readonly object gate = new();
 static PythonRuntimeCheck? cached;
 static long cachedAtMs;
 static string cachedRoot = "";
 const long CacheTtlMs = 30_000;

 public static string FormatMessage(PythonRuntimeCheck check, bool english) =>
  english ? check.messageEn : check.messageZh;

 public static PythonRuntimeCheck Check(string hudRoot, bool forceRefresh = false) {
  var now = Environment.TickCount64;
  lock (gate) {
   if (!forceRefresh && cached != null && string.Equals(cachedRoot, hudRoot, StringComparison.OrdinalIgnoreCase)) {
    if (cached.ok || now - cachedAtMs < CacheTtlMs) return cached;
   }
  }
  var res = Resolve(hudRoot, Environment.GetEnvironmentVariable, ProbePackages);
  lock (gate) {
   cached = res;
   cachedRoot = hudRoot;
   cachedAtMs = Environment.TickCount64;
  }
  return res;
 }

 internal static PythonRuntimeCheck Resolve(
  string hudRoot,
  Func<string, string?> getEnv,
  Func<string, string[], (bool ran, string[] missing)> probe,
  IEnumerable<(string exe, string[] args)>? extraCandidates = null
 ) {
  var candidates = new List<(string exe, string[] args)>();
  var envPy = getEnv("WITCHERGUIDE_PYTHON");
  if (!string.IsNullOrWhiteSpace(envPy) && File.Exists(envPy.Trim())) {
   candidates.Add((Path.GetFullPath(envPy.Trim()), Array.Empty<string>()));
  }

  // Optional local/dev python313 (never shipped inside WitcherGuide 2.0 Nexus archives)
  var localPy = Path.Combine(hudRoot, "python313", "python.exe");
  if (File.Exists(localPy)) candidates.Add((localPy, Array.Empty<string>()));

  var devPy = Path.GetFullPath(Path.Combine(hudRoot, "..", "..", "work", "offline-nav-tools", "python313", "python.exe"));
  if (File.Exists(devPy)) candidates.Add((devPy, Array.Empty<string>()));

  if (extraCandidates != null) {
   candidates.AddRange(extraCandidates);
  } else {
   // System Python (primary path for WitcherGuide 2.0 users)
   var winDir = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
   var pyLauncher = Path.Combine(winDir, "py.exe");
   if (File.Exists(pyLauncher)) {
    candidates.Add((pyLauncher, new[] { "-3.13" }));
    candidates.Add((pyLauncher, new[] { "-3" }));
   }
   var localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
   foreach (var rel in new[] {
    Path.Combine("Programs", "Python", "Python313", "python.exe"),
    Path.Combine("Programs", "Python", "Python312", "python.exe"),
    Path.Combine("Programs", "Python", "Python311", "python.exe"),
   }) {
    var p = Path.Combine(localApp, rel);
    if (File.Exists(p)) candidates.Add((p, Array.Empty<string>()));
   }
   foreach (var abs in new[] {
    @"C:\Python313\python.exe",
    @"C:\Program Files\Python313\python.exe",
    @"C:\Python312\python.exe",
    @"C:\Program Files\Python312\python.exe",
   }) {
    if (File.Exists(abs)) candidates.Add((abs, Array.Empty<string>()));
   }
   // Fallback to PATH lookup
   candidates.Add(("python", Array.Empty<string>()));
  }

  (string exe, string[] args, string[] missing)? firstWithMissing = null;
  var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
  foreach (var (exe, args) in candidates) {
   var sig = exe + "|" + string.Join(" ", args);
   if (!seen.Add(sig)) continue;
   var (ran, missing) = probe(exe, args);
   if (!ran) continue;
   if (missing.Length == 0) {
    return new PythonRuntimeCheck(true, exe, args, "ok", "", "", Array.Empty<string>());
   }
   firstWithMissing ??= (exe, args, missing);
  }

  if (firstWithMissing is { } fm) {
   var list = string.Join(", ", fm.missing);
   return new PythonRuntimeCheck(
    false,
    fm.exe,
    fm.args,
    "missing_packages",
    $"已检测到 Python，但缺少离线寻路依赖（{list}）。请安装依赖后重启向导：{InstallCmd}",
    $"Python found, but missing offline routing packages ({list}). Run: {InstallCmd}",
    fm.missing
   );
  }

  return new PythonRuntimeCheck(
   false,
   null,
   Array.Empty<string>(),
   "missing_python",
   $"未检测到 Python 3.13，离线路径规划暂不可用（物品随机与主界面不受影响）。请安装 Python 3.13（勾选 Add to PATH：{PythonUrl}），再运行：{InstallCmd}",
   $"Python 3.13 not found. Offline pathfinding is paused (loot randomizer and HUD still work). Install Python 3.13 (check 'Add to PATH': {PythonUrl}) and run: {InstallCmd}",
   RequiredPackages
  );
 }

 static (bool ran, string[] missing) ProbePackages(string exe, string[] extraArgs) {
  try {
   var psi = new ProcessStartInfo(exe) {
    UseShellExecute = false,
    CreateNoWindow = true,
    RedirectStandardOutput = true,
    RedirectStandardError = true
   };
   foreach (var a in extraArgs) psi.ArgumentList.Add(a);
   psi.ArgumentList.Add("-c");
   psi.ArgumentList.Add("import importlib.util,sys;miss=[m for m in ('numpy','scipy','zstandard') if importlib.util.find_spec(m) is None];print(','.join(miss))");
   using var p = Process.Start(psi);
   if (p == null) return (false, RequiredPackages);
   var stdout = p.StandardOutput.ReadToEnd();
   if (!p.WaitForExit(5000)) {
    try { p.Kill(entireProcessTree: true); } catch { }
    return (false, RequiredPackages);
   }
   if (p.ExitCode != 0) return (false, RequiredPackages);
   var trimmed = stdout.Trim();
   if (string.IsNullOrEmpty(trimmed)) return (true, Array.Empty<string>());
   return (true, trimmed.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries));
  } catch {
   return (false, RequiredPackages);
  }
 }

 public static void Tests() {
  var tmp = Path.Combine(Path.GetTempPath(), "wg-pyloc-test-" + Guid.NewGuid().ToString("N"));
  Directory.CreateDirectory(tmp);
  try {
   // 1. Missing Python gives clear ZH/EN guidance with pip install command and no crash
   var missing = Resolve(tmp, _ => null, (_, _) => (false, RequiredPackages), new[] { ("missing_py.exe", Array.Empty<string>()) });
   if (missing.ok || missing.status != "missing_python" || !missing.messageZh.Contains("Python 3.13") || !missing.messageEn.Contains("requirements.txt"))
    throw new Exception("Missing Python check message invalid");

   // 2. Python found with missing packages reports exact missing list
   var missPkgs = Resolve(tmp, _ => null, (_, _) => (true, new[] { "scipy", "zstandard" }), new[] { ("python.exe", Array.Empty<string>()) });
   if (missPkgs.ok || missPkgs.status != "missing_packages" || !missPkgs.messageZh.Contains("scipy, zstandard") || !missPkgs.messageEn.Contains("scipy, zstandard"))
    throw new Exception("Missing packages check invalid");

   // 3. Env override takes priority when valid
   var fakePy = Path.Combine(tmp, "fake-python.exe");
   File.WriteAllText(fakePy, "");
   var okRes = Resolve(tmp, k => k == "WITCHERGUIDE_PYTHON" ? fakePy : null, (exe, _) => (string.Equals(exe, fakePy, StringComparison.OrdinalIgnoreCase), Array.Empty<string>()), Array.Empty<(string, string[])>());
   if (!okRes.ok || !string.Equals(okRes.exePath, fakePy, StringComparison.OrdinalIgnoreCase) || okRes.status != "ok")
    throw new Exception("WITCHERGUIDE_PYTHON override failed");
  } finally {
   try { Directory.Delete(tmp, true); } catch { }
  }
 }
}
