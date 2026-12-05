using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Threading;

namespace EldenSaveHotkeys;

internal static class PortableSaveSelection
{
    private static readonly object Gate = new();
    private static readonly object LogGate = new();
    private static readonly System.Text.RegularExpressions.Regex Steam64Re = new(@"\b76561(?:19|20)\d{10}\b", System.Text.RegularExpressions.RegexOptions.Compiled);
    private static readonly System.Text.RegularExpressions.Regex WinUserRe = new(@"[A-Za-z]:(?:\\+|/)Users(?:\\+|/)(?:[^\\/'""\r\n,;]+?(?=(?:\\+|/))|[^\\/'""\s,;]+)", System.Text.RegularExpressions.RegexOptions.Compiled | System.Text.RegularExpressions.RegexOptions.IgnoreCase);
    private static readonly System.Text.RegularExpressions.Regex SaveRe = new(@"\b[A-Za-z0-9_.-]+\.(?:sl2|co2)\b", System.Text.RegularExpressions.RegexOptions.Compiled | System.Text.RegularExpressions.RegexOptions.IgnoreCase);
    private static string? _resolvedPath;
    private static bool _suppressLogging;

    internal static void LogEvent(string level, string message)
    {
        if (_suppressLogging) return;
        try
        {
            var installRoot = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", ".."));
            var logsDir = Path.Combine(installRoot, "runtime", "logs");
            Directory.CreateDirectory(logsDir);
            var logPath = Path.Combine(logsDir, "save-hotkeys.log");
            var clean = message ?? "";
            var profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrWhiteSpace(profile) && profile.Length >= 4)
            {
                clean = clean.Replace(profile, "<USER_DIR>", StringComparison.OrdinalIgnoreCase);
                clean = clean.Replace(profile.Replace('\\', '/'), "<USER_DIR>", StringComparison.OrdinalIgnoreCase);
            }
            clean = Steam64Re.Replace(clean, "<REDACTED_STEAM_ID>");
            clean = WinUserRe.Replace(clean, "<USER_DIR>");
            clean = SaveRe.Replace(clean, "<REDACTED_SAVE>");
            var line = $"[{DateTimeOffset.Now:yyyy-MM-dd HH:mm:ss zzz}] [{level}] {clean}\r\n";
            lock (LogGate)
            {
                if (File.Exists(logPath) && new FileInfo(logPath).Length >= 1024 * 1024)
                {
                    try { File.Move(logPath, logPath + ".1", overwrite: true); } catch { }
                }
                File.AppendAllText(logPath, line, new System.Text.UTF8Encoding(false));
            }
        }
        catch { }
    }

    // Kept for backwards compatibility with any caller referencing PathForSession.Value
    internal static readonly Lazy<string> PathForSession = new(GetSavePath);

    [DllImport("kernel32.dll")]
    private static extern ushort GetUserDefaultUILanguage();

    private static string? NormalizeLang(string? value)
    {
        if (string.IsNullOrWhiteSpace(value)) return null;
        var norm = value.Trim().ToLowerInvariant();
        if (norm == "zh" || norm.StartsWith("zh-", StringComparison.Ordinal)) return "zh";
        if (norm == "en" || norm.StartsWith("en-", StringComparison.Ordinal)) return "en";
        return null;
    }

    private static bool IsEnglish()
    {
        if (NormalizeLang(Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG")) is { } envLang)
            return envLang == "en";

        try
        {
            var cfgPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG")
                ?? Path.Combine(AppContext.BaseDirectory, "..", "..", "user-config.json");
            if (File.Exists(cfgPath))
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(cfgPath));
                if (doc.RootElement.TryGetProperty("language", out var langEl)
                    && langEl.ValueKind == JsonValueKind.String
                    && NormalizeLang(langEl.GetString()) is { } cfgLang)
                    return cfgLang == "en";
            }
        }
        catch { }

        try
        {
            return (GetUserDefaultUILanguage() & 0x3ff) != 0x04;
        }
        catch
        {
            return System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName != "zh";
        }
    }

    private static string ResolveEldenRingSaveRoot()
    {
        var overrideRoot = Environment.GetEnvironmentVariable("WITCHERGUIDE_SAVE_ROOT");
        if (!string.IsNullOrWhiteSpace(overrideRoot))
            return Path.GetFullPath(overrideRoot);
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "EldenRing");
    }

    internal static List<string> FindCandidateSaves(string? rootOverride = null)
    {
        var root = string.IsNullOrWhiteSpace(rootOverride) ? ResolveEldenRingSaveRoot() : Path.GetFullPath(rootOverride);
        var found = new List<string>();
        if (!Directory.Exists(root))
            return found;
        try
        {
            foreach (var dir in Directory.EnumerateDirectories(root))
            {
                var name = Path.GetFileName(dir);
                if (string.Equals(name, "portable-headless", StringComparison.OrdinalIgnoreCase))
                    continue;
                var candidate = Path.Combine(dir, "ER0000.sl2");
                if (File.Exists(candidate))
                    found.Add(Path.GetFullPath(candidate));
            }
        }
        catch { }
        found.Sort((a, b) => File.GetLastWriteTimeUtc(b).CompareTo(File.GetLastWriteTimeUtc(a)));
        return found;
    }

    /// <summary>
    /// Called once on STA startup before entering the tray message loop:
    /// - 0 saves: silently wait (no intrusive popup on a fresh install / VM before creating a character).
    /// - 1 save: automatically lock in silently without prompting.
    /// - >=2 saves: prompt once interactively; if cancelled, throws OperationCanceledException (handled cleanly without error.txt).
    /// </summary>
    internal static string? TryPrepareAtStartup()
    {
        lock (Gate)
        {
            var envPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_SAVE_PATH");
            if (!string.IsNullOrWhiteSpace(envPath))
            {
                _resolvedPath = Path.GetFullPath(envPath);
                return _resolvedPath;
            }
            var candidates = FindCandidateSaves();
            if (candidates.Count == 0)
            {
                LogEvent("INFO", "startup: 0 saves found; waiting silently until save exists");
                return null; // Wait silently until player creates a save
            }
            if (candidates.Count == 1)
            {
                _resolvedPath = candidates[0];
                LogEvent("INFO", "startup: auto-selected single save silently");
                return _resolvedPath;
            }
            LogEvent("INFO", $"startup: {candidates.Count} saves found; prompting user");
            if (!Environment.UserInteractive)
            {
                _resolvedPath = candidates[0];
                return _resolvedPath;
            }
            _resolvedPath = PromptUserOnSta(ResolveEldenRingSaveRoot(), IsEnglish());
            return _resolvedPath;
        }
    }

    internal static string GetSavePath()
    {
        lock (Gate)
        {
            if (!string.IsNullOrWhiteSpace(_resolvedPath) && File.Exists(_resolvedPath))
                return _resolvedPath;

            var envPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_SAVE_PATH");
            if (!string.IsNullOrWhiteSpace(envPath))
            {
                _resolvedPath = Path.GetFullPath(envPath);
                return _resolvedPath;
            }

            var root = ResolveEldenRingSaveRoot();
            var candidates = FindCandidateSaves(root);
            if (candidates.Count == 1)
            {
                _resolvedPath = candidates[0];
                return _resolvedPath;
            }
            if (candidates.Count == 0)
            {
                if (!Environment.UserInteractive)
                    return Path.Combine(root, "portable-headless", "ER0000.sl2");
                var en = IsEnglish();
                throw new InvalidOperationException(en
                    ? "No ELDEN RING save file (ER0000.sl2) found yet. Please enter the game and create a character first."
                    : "尚未检测到《艾尔登法环》存档文件（ER0000.sl2），请先进入游戏创建角色后再使用快捷存档。");
            }
            if (!Environment.UserInteractive)
            {
                _resolvedPath = candidates[0];
                return _resolvedPath;
            }
            _resolvedPath = PromptUserOnSta(root, IsEnglish());
            return _resolvedPath;
        }
    }

    private static string PromptUserOnSta(string root, bool en)
    {
        string? picked = null;
        Exception? error = null;

        void ShowPicker()
        {
            try
            {
                using var picker = new System.Windows.Forms.OpenFileDialog
                {
                    Title = en ? "Select ELDEN RING Save File for Quick-Save Session" : "检测到多个存档，请选择本次快捷存档使用的 ER0000.sl2",
                    InitialDirectory = Directory.Exists(root) ? root : Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                    Filter = en ? "ELDEN RING Save (ER0000.sl2)|ER0000.sl2" : "艾尔登法环存档 (ER0000.sl2)|ER0000.sl2",
                    CheckFileExists = true,
                    Multiselect = false
                };
                if (picker.ShowDialog() != System.Windows.Forms.DialogResult.OK)
                    throw new OperationCanceledException(en ? "Quick-save canceled." : "已取消选择快捷存档。");
                var chosen = Path.GetFullPath(picker.FileName);
                if (!string.Equals(Path.GetFileName(chosen), "ER0000.sl2", StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException(en ? "Please select ER0000.sl2." : "请选择 ER0000.sl2。");
                picked = chosen;
            }
            catch (Exception ex)
            {
                error = ex;
            }
        }

        if (Thread.CurrentThread.GetApartmentState() == ApartmentState.STA)
        {
            ShowPicker();
        }
        else
        {
            var t = new Thread(ShowPicker);
            t.SetApartmentState(ApartmentState.STA);
            t.Start();
            t.Join();
        }

        if (error != null)
            throw error;
        return picked!;
    }

    internal static int RunSelfTest()
    {
        var tmp = Path.Combine(Path.GetTempPath(), "wg-save-sel-test-" + Guid.NewGuid().ToString("N"));
        var prevRoot = Environment.GetEnvironmentVariable("WITCHERGUIDE_SAVE_ROOT");
        var prevPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_SAVE_PATH");
        try
        {
            _suppressLogging = true;
            Directory.CreateDirectory(tmp);
            Environment.SetEnvironmentVariable("WITCHERGUIDE_SAVE_PATH", null);
            Environment.SetEnvironmentVariable("WITCHERGUIDE_SAVE_ROOT", tmp);
            lock (Gate) { _resolvedPath = null; }

            // 1. Zero saves -> TryPrepareAtStartup returns null silently (no dialog, no exception)
            var zeroPrep = TryPrepareAtStartup();
            if (zeroPrep != null)
                throw new Exception($"Expected null for 0 saves, got {zeroPrep}");

            // 2. Single save -> auto-selected silently without dialog
            var acc1 = Path.Combine(tmp, "test-account-a");
            Directory.CreateDirectory(acc1);
            var sl2 = Path.Combine(acc1, "ER0000.sl2");
            File.WriteAllBytes(sl2, new byte[] { 0x42, 0x4E, 0x44, 0x34 });
            var onePrep = TryPrepareAtStartup();
            if (!string.Equals(onePrep, Path.GetFullPath(sl2), StringComparison.OrdinalIgnoreCase))
                throw new Exception($"Expected single save auto-select {sl2}, got {onePrep}");
            var oneGet = GetSavePath();
            if (!string.Equals(oneGet, Path.GetFullPath(sl2), StringComparison.OrdinalIgnoreCase))
                throw new Exception($"GetSavePath mismatch: {oneGet}");

            // 3. Explicit env override takes precedence
            lock (Gate) { _resolvedPath = null; }
            var explicitSl2 = Path.Combine(tmp, "custom", "ER0000.sl2");
            Environment.SetEnvironmentVariable("WITCHERGUIDE_SAVE_PATH", explicitSl2);
            if (!string.Equals(GetSavePath(), Path.GetFullPath(explicitSl2), StringComparison.OrdinalIgnoreCase))
                throw new Exception("Explicit WITCHERGUIDE_SAVE_PATH override failed");

            Console.WriteLine("PORTABLE_SAVE_SELECTION_TEST_OK");
            return 0;
        }
        finally
        {
            _suppressLogging = false;
            lock (Gate) { _resolvedPath = null; }
            Environment.SetEnvironmentVariable("WITCHERGUIDE_SAVE_ROOT", prevRoot);
            Environment.SetEnvironmentVariable("WITCHERGUIDE_SAVE_PATH", prevPath);
            try { Directory.Delete(tmp, true); } catch { }
        }
    }
}
