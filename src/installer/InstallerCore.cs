using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using Microsoft.Win32;

namespace WitcherGuide.Installer;

internal sealed record SteamBuildDef(
    [property: JsonPropertyName("version")] string Version,
    [property: JsonPropertyName("sha256")] string Sha256
);

internal sealed record CategoryDef(
    [property: JsonPropertyName("id")] string Id,
    [property: JsonPropertyName("title")] string Title,
    [property: JsonPropertyName("titleEn")] string? TitleEn
);

internal sealed record Me3PackageDef(
    [property: JsonPropertyName("id")] string Id,
    [property: JsonPropertyName("path")] string Path,
    [property: JsonPropertyName("loadAfter")] string? LoadAfter
);

internal sealed record ItemDef(
    [property: JsonPropertyName("id")] string Id,
    [property: JsonPropertyName("category")] string Category,
    [property: JsonPropertyName("name")] string Name,
    [property: JsonPropertyName("nameEn")] string? NameEn,
    [property: JsonPropertyName("origin")] string Origin,
    [property: JsonPropertyName("originEn")] string? OriginEn,
    [property: JsonPropertyName("modifications")] string Modifications,
    [property: JsonPropertyName("modificationsEn")] string? ModificationsEn,
    [property: JsonPropertyName("upstreamUrl")] string? UpstreamUrl,
    [property: JsonPropertyName("required")] bool Required,
    [property: JsonPropertyName("defaultEnabled")] bool DefaultEnabled,
    [property: JsonPropertyName("me3Native")] string? Me3Native,
    [property: JsonPropertyName("me3Package")] Me3PackageDef? Me3Package
);

internal sealed record LocalModRefDef(
    [property: JsonPropertyName("name")] string Name,
    [property: JsonPropertyName("nameEn")] string? NameEn,
    [property: JsonPropertyName("note")] string Note,
    [property: JsonPropertyName("noteEn")] string? NoteEn
);

internal sealed record AuthorLocalModsNoticeDef(
    [property: JsonPropertyName("title")] string Title,
    [property: JsonPropertyName("titleEn")] string? TitleEn,
    [property: JsonPropertyName("disclaimer")] string Disclaimer,
    [property: JsonPropertyName("disclaimerEn")] string? DisclaimerEn,
    [property: JsonPropertyName("mods")] List<LocalModRefDef> Mods
);

internal sealed record FeatureManifest(
    [property: JsonPropertyName("schemaVersion")] int SchemaVersion,
    [property: JsonPropertyName("productName")] string ProductName,
    [property: JsonPropertyName("productNameEn")] string? ProductNameEn,
    [property: JsonPropertyName("game")] string Game,
    [property: JsonPropertyName("launchNotice")] string? LaunchNotice,
    [property: JsonPropertyName("launchNoticeEn")] string? LaunchNoticeEn,
    [property: JsonPropertyName("authorLocalModsNotice")] AuthorLocalModsNoticeDef? AuthorLocalModsNotice,
    [property: JsonPropertyName("supportedSteamBuilds")] List<SteamBuildDef> SupportedSteamBuilds,
    [property: JsonPropertyName("categories")] List<CategoryDef> Categories,
    [property: JsonPropertyName("items")] List<ItemDef> Items
);

internal sealed class UserConfigModel
{
    [JsonPropertyName("schemaVersion")]
    public int SchemaVersion { get; set; } = 1;

    [JsonPropertyName("language")]
    public string Language { get; set; } = "auto";

    [JsonPropertyName("enabled")]
    public Dictionary<string, bool> Enabled { get; set; } = new(StringComparer.Ordinal);
}

internal static class InstallerCore
{
    public static readonly UTF8Encoding Utf8NoBom = new(false);

    [DllImport("kernel32.dll")]
    private static extern ushort GetUserDefaultUILanguage();

    [DllImport("kernel32.dll")]
    private static extern bool AttachConsole(int dwProcessId);

    public static void EnsureCliConsole()
    {
        if (!Console.IsOutputRedirected)
            AttachConsole(-1);
    }

    public static string? NormalizeLang(string? value)
    {
        if (string.IsNullOrWhiteSpace(value)) return null;
        var norm = value.Trim().ToLowerInvariant();
        if (norm == "zh" || norm.StartsWith("zh-", StringComparison.Ordinal)) return "zh";
        if (norm == "en" || norm.StartsWith("en-", StringComparison.Ordinal)) return "en";
        return null;
    }

    public static string DetectLanguage(string? rootDir = null, string[]? args = null)
    {
        if (args != null)
        {
            for (var i = 0; i + 1 < args.Length; i++)
            {
                if (string.Equals(args[i], "--lang", StringComparison.OrdinalIgnoreCase)
                    && NormalizeLang(args[i + 1]) is { } argLang)
                    return argLang;
            }
        }

        if (NormalizeLang(Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG")) is { } envLang)
            return envLang;

        if (!string.IsNullOrWhiteSpace(rootDir))
        {
            try
            {
                var cfgPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG")
                    ?? Path.Combine(rootDir, "user-config.json");
                if (File.Exists(cfgPath))
                {
                    using var doc = JsonDocument.Parse(File.ReadAllText(cfgPath, Encoding.UTF8));
                    if (doc.RootElement.TryGetProperty("language", out var el)
                        && el.ValueKind == JsonValueKind.String
                        && NormalizeLang(el.GetString()) is { } cfgLang)
                        return cfgLang;
                }
            }
            catch { }
        }

        try
        {
            var langId = GetUserDefaultUILanguage();
            return (langId & 0x3ff) == 0x04 ? "zh" : "en";
        }
        catch
        {
            return CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "zh" ? "zh" : "en";
        }
    }

    public static string T(string lang, string zh, string en) => lang == "en" ? en : zh;
    public static string UiFontName(string lang) => lang == "en" ? "Segoe UI" : "Microsoft YaHei UI";

    public static string EnsureUserFeedbackFolder(string rootDir)
    {
        var dir = InsideRoot(rootDir, "user-feedback");
        Directory.CreateDirectory(dir);
        var readme = Path.Combine(dir, "README-FEEDBACK.txt");
        if (!File.Exists(readme))
        {
            const string text =
                "WitcherGuide External User Feedback Folder (user-feedback)\r\n" +
                "==========================================================\r\n\r\n" +
                "[中文说明]\r\n" +
                "• 在游戏内向导 HUD 点击「问题／建议」提交反馈后，程序会在此目录自动生成一个脱敏单文件反馈包：\r\n" +
                "  <时间戳>-<编号>.wgfb.zip\r\n" +
                "• 反馈包仅包含您的文字描述、截图与路线诊断上下文，并附带逐文件 SHA256 防篡改清单。\r\n" +
                "• 严禁且绝不包含 SteamID、游戏存档原件（ER0000.sl2）或本机用户名绝对路径。\r\n" +
                "• 请直接将该 .wgfb.zip 文件发送给开发者；升级或卸载本向导时，此目录中的反馈包都会完整保留，不会被误删。\r\n\r\n" +
                "[English]\r\n" +
                "• When you submit feedback via the in-game HUD ('Feedback'), WitcherGuide creates a single sanitized\r\n" +
                "  archive here: <timestamp>-<id>.wgfb.zip\r\n" +
                "• Each package contains only your description, screenshots, route diagnostics, and a per-file SHA256 manifest.\r\n" +
                "• It NEVER includes your SteamID, game save files (ER0000.sl2), or local Windows username paths.\r\n" +
                "• Send the .wgfb.zip file to the WitcherGuide team. Upgrades and uninstalls preserve this folder.\r\n";
            File.WriteAllText(readme, text, Utf8NoBom);
        }
        return dir;
    }

    public static void OpenUserFeedbackFolder(string rootDir)
    {
        var dir = EnsureUserFeedbackFolder(rootDir);
        Process.Start(new ProcessStartInfo("explorer.exe", $"\"{dir}\"") { UseShellExecute = true });
    }

    private static readonly Regex LogAnsiRe = new(@"\x1B\[[0-9;]*[A-Za-z]", RegexOptions.Compiled);
    private static readonly Regex LogSteam64Re = new(@"\b76561(?:19|20)\d{10}\b", RegexOptions.Compiled);
    private static readonly Regex LogWinUserRe = new(@"[A-Za-z]:(?:\\+|/)Users(?:\\+|/)(?:[^\\/'""\r\n,;]+?(?=(?:\\+|/))|[^\\/'""\s,;]+)", RegexOptions.Compiled | RegexOptions.IgnoreCase);
    private static readonly Regex LogSaveRe = new(@"\b[A-Za-z0-9_.-]+\.(?:sl2|co2)\b", RegexOptions.Compiled | RegexOptions.IgnoreCase);
    private static readonly object LogGate = new();

    public static string EnsureLogsFolder(string rootDir)
    {
        var dir = Path.Combine(rootDir, "runtime", "logs");
        Directory.CreateDirectory(dir);
        return dir;
    }

    public static void OpenLogsFolder(string rootDir)
    {
        var dir = EnsureLogsFolder(rootDir);
        Process.Start(new ProcessStartInfo("explorer.exe", $"\"{dir}\"") { UseShellExecute = true });
    }

    public static string SanitizeLogText(string? text)
    {
        if (string.IsNullOrEmpty(text)) return "";
        var s = LogAnsiRe.Replace(text, "");
        try
        {
            var profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrWhiteSpace(profile) && profile.Length >= 4)
            {
                s = s.Replace(profile, "<USER_DIR>", StringComparison.OrdinalIgnoreCase);
                s = s.Replace(profile.Replace('\\', '/'), "<USER_DIR>", StringComparison.OrdinalIgnoreCase);
                s = s.Replace(profile.Replace(@"\", @"\\"), "<USER_DIR>", StringComparison.OrdinalIgnoreCase);
            }
        }
        catch { }
        s = LogSteam64Re.Replace(s, "<REDACTED_STEAM_ID>");
        s = LogWinUserRe.Replace(s, "<USER_DIR>");
        s = LogSaveRe.Replace(s, "<REDACTED_SAVE>");
        return s;
    }

    public static string ReadLogFileTailSanitized(string path, int maxBytes = 65536)
    {
        try
        {
            if (!File.Exists(path)) return "";
            using var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            var len = fs.Length;
            if (len <= 0) return "";
            var start = Math.Max(0, len - maxBytes);
            fs.Seek(start, SeekOrigin.Begin);
            var buf = new byte[len - start];
            var total = 0;
            while (total < buf.Length)
            {
                var n = fs.Read(buf, total, buf.Length - total);
                if (n <= 0) break;
                total += n;
            }
            return SanitizeLogText(Encoding.UTF8.GetString(buf, 0, total));
        }
        catch
        {
            return "";
        }
    }

    public static void SanitizeLogFileInPlace(string path)
    {
        try
        {
            if (!File.Exists(path)) return;
            var raw = File.ReadAllText(path, Encoding.UTF8);
            var clean = SanitizeLogText(raw);
            if (!string.Equals(raw, clean, StringComparison.Ordinal))
                File.WriteAllText(path, clean, Utf8NoBom);
        }
        catch { }
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct SECURITY_ATTRIBUTES
    {
        public int nLength;
        public IntPtr lpSecurityDescriptor;
        [MarshalAs(UnmanagedType.Bool)] public bool bInheritHandle;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct STARTUPINFOW
    {
        public int cb;
        public string? lpReserved;
        public string? lpDesktop;
        public string? lpTitle;
        public int dwX;
        public int dwY;
        public int dwXSize;
        public int dwYSize;
        public int dwXCountChars;
        public int dwYCountChars;
        public int dwFillAttribute;
        public int dwFlags;
        public short wShowWindow;
        public short cbReserved2;
        public IntPtr lpReserved2;
        public IntPtr hStdInput;
        public IntPtr hStdOutput;
        public IntPtr hStdError;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PROCESS_INFORMATION
    {
        public IntPtr hProcess;
        public IntPtr hThread;
        public uint dwProcessId;
        public uint dwThreadId;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateFileW(
        string lpFileName, uint dwDesiredAccess, uint dwShareMode,
        ref SECURITY_ATTRIBUTES lpSecurityAttributes, uint dwCreationDisposition,
        uint dwFlagsAndAttributes, IntPtr hTemplateFile);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CreateProcessW(
        string? lpApplicationName, StringBuilder lpCommandLine,
        IntPtr lpProcessAttributes, IntPtr lpThreadAttributes,
        [MarshalAs(UnmanagedType.Bool)] bool bInheritHandles, uint dwCreationFlags,
        IntPtr lpEnvironment, string? lpCurrentDirectory,
        ref STARTUPINFOW lpStartupInfo, out PROCESS_INFORMATION lpProcessInformation);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CloseHandle(IntPtr hObject);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint WaitForSingleObject(IntPtr hHandle, uint dwMilliseconds);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetExitCodeProcess(IntPtr hProcess, out uint lpExitCode);

    public sealed class LaunchedChildProcess : IDisposable
    {
        private IntPtr _hProcess;
        private int _exitCode;
        private bool _hasExited;
        public int Id { get; }

        internal LaunchedChildProcess(IntPtr hProcess, int pid)
        {
            _hProcess = hProcess;
            Id = pid;
        }

        public bool WaitForExit(int milliseconds)
        {
            if (_hasExited) return true;
            if (_hProcess == IntPtr.Zero) return true;
            var res = WaitForSingleObject(_hProcess, milliseconds < 0 ? 0xFFFFFFFFu : (uint)milliseconds);
            if (res == 0)
            {
                if (GetExitCodeProcess(_hProcess, out var code))
                    _exitCode = unchecked((int)code);
                _hasExited = true;
                return true;
            }
            return false;
        }

        public void WaitForExit() => WaitForExit(-1);

        public System.Threading.Tasks.Task WaitForExitAsync() =>
            System.Threading.Tasks.Task.Run(() => WaitForExit());

        public int ExitCode
        {
            get
            {
                if (!_hasExited && _hProcess != IntPtr.Zero && GetExitCodeProcess(_hProcess, out var code) && code != 259u)
                {
                    _exitCode = unchecked((int)code);
                    _hasExited = true;
                }
                return _exitCode;
            }
        }

        public void Dispose()
        {
            var h = System.Threading.Interlocked.Exchange(ref _hProcess, IntPtr.Zero);
            if (h != IntPtr.Zero) CloseHandle(h);
        }
    }

    /// <summary>
    /// Launches a child process with OS-inherited file handles for stdout/stderr rather than
    /// parent-owned anonymous pipes. Prevents ERROR_BROKEN_PIPE panics in child processes (e.g. me3.exe)
    /// when the launcher closes and guarantees full lifetime diagnostic output even after 3 seconds.
    /// </summary>
    public static LaunchedChildProcess StartProcessWithLogFile(
        string exePath,
        string arguments,
        string workingDir,
        string logFilePath,
        bool captureStdout = true,
        bool createNoWindow = true,
        IDictionary<string, string>? envOverrides = null)
    {
        const uint GENERIC_READ = 0x80000000;
        const uint GENERIC_WRITE = 0x40000000;
        const uint FILE_APPEND_DATA = 0x00000004;
        const uint SYNCHRONIZE = 0x00100000;
        const uint FILE_SHARE_READ = 0x00000001;
        const uint FILE_SHARE_WRITE = 0x00000002;
        const uint FILE_SHARE_DELETE = 0x00000004;
        const uint OPEN_EXISTING = 3;
        const uint OPEN_ALWAYS = 4;
        const uint FILE_ATTRIBUTE_NORMAL = 0x80;
        const int STARTF_USESTDHANDLES = 0x00000100;
        const uint CREATE_NO_WINDOW = 0x08000000;
        const uint CREATE_UNICODE_ENVIRONMENT = 0x00000400;
        var INVALID_HANDLE = new IntPtr(-1);

        var logDir = Path.GetDirectoryName(logFilePath);
        if (!string.IsNullOrWhiteSpace(logDir)) Directory.CreateDirectory(logDir);
        try
        {
            if (File.Exists(logFilePath) && new FileInfo(logFilePath).Length > 0)
            {
                try { File.Copy(logFilePath, logFilePath + ".1", overwrite: true); } catch { }
            }
            File.WriteAllText(logFilePath, "", Utf8NoBom);
        }
        catch { }

        var sa = new SECURITY_ATTRIBUTES { nLength = Marshal.SizeOf<SECURITY_ATTRIBUTES>(), bInheritHandle = true };
        var hNulIn = CreateFileW("NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, ref sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
        var hNulOut = captureStdout ? IntPtr.Zero : CreateFileW("NUL", GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, ref sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
        var hLog = CreateFileW(logFilePath, FILE_APPEND_DATA | SYNCHRONIZE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, ref sa, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
        var envBlock = IntPtr.Zero;
        var pi = new PROCESS_INFORMATION();
        var transferredProcessHandle = false;

        try
        {
            if (hLog == INVALID_HANDLE || hLog == IntPtr.Zero)
                throw new IOException($"Unable to open child log file: {logFilePath} (win32={Marshal.GetLastWin32Error()})");
            if (hNulIn == INVALID_HANDLE) hNulIn = IntPtr.Zero;
            if (hNulOut == INVALID_HANDLE) hNulOut = IntPtr.Zero;

            if (envOverrides != null && envOverrides.Count > 0)
            {
                var merged = new SortedDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (System.Collections.DictionaryEntry entry in Environment.GetEnvironmentVariables())
                {
                    if (entry.Key is string k && entry.Value is string v)
                        merged[k] = v;
                }
                foreach (var kv in envOverrides)
                    merged[kv.Key] = kv.Value;
                var sbEnv = new StringBuilder();
                foreach (var kv in merged)
                    sbEnv.Append(kv.Key).Append('=').Append(kv.Value).Append('\0');
                sbEnv.Append('\0');
                envBlock = Marshal.StringToHGlobalUni(sbEnv.ToString());
            }

            var si = new STARTUPINFOW
            {
                cb = Marshal.SizeOf<STARTUPINFOW>(),
                dwFlags = STARTF_USESTDHANDLES,
                hStdInput = hNulIn,
                hStdOutput = captureStdout ? hLog : hNulOut,
                hStdError = hLog,
            };
            var cmdLine = new StringBuilder(string.IsNullOrWhiteSpace(arguments) ? $"\"{exePath}\"" : $"\"{exePath}\" {arguments}");
            var flags = (createNoWindow ? CREATE_NO_WINDOW : 0u) | (envBlock != IntPtr.Zero ? CREATE_UNICODE_ENVIRONMENT : 0u);
            if (!CreateProcessW(exePath, cmdLine, IntPtr.Zero, IntPtr.Zero, true, flags, envBlock, workingDir, ref si, out pi))
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(), $"Failed to start {Path.GetFileName(exePath)}");

            var child = new LaunchedChildProcess(pi.hProcess, (int)pi.dwProcessId);
            transferredProcessHandle = true;
            return child;
        }
        finally
        {
            if (envBlock != IntPtr.Zero) Marshal.FreeHGlobal(envBlock);
            if (pi.hThread != IntPtr.Zero) CloseHandle(pi.hThread);
            if (!transferredProcessHandle && pi.hProcess != IntPtr.Zero) CloseHandle(pi.hProcess);
            if (hLog != IntPtr.Zero && hLog != INVALID_HANDLE) CloseHandle(hLog);
            if (hNulIn != IntPtr.Zero && hNulIn != INVALID_HANDLE) CloseHandle(hNulIn);
            if (hNulOut != IntPtr.Zero && hNulOut != INVALID_HANDLE) CloseHandle(hNulOut);
        }
    }

    public static string QuoteWin32Arg(string value)
    {
        if (string.IsNullOrEmpty(value)) return "\"\"";
        var needsQuotes = false;
        foreach (var ch in value)
        {
            if (char.IsWhiteSpace(ch) || ch == '"')
            {
                needsQuotes = true;
                break;
            }
        }
        if (!needsQuotes) return value;
        var sb = new StringBuilder(value.Length + 8);
        sb.Append('"');
        var backslashes = 0;
        foreach (var ch in value)
        {
            if (ch == '\\')
            {
                backslashes++;
            }
            else if (ch == '"')
            {
                sb.Append('\\', backslashes * 2 + 1);
                sb.Append('"');
                backslashes = 0;
            }
            else
            {
                if (backslashes > 0)
                {
                    sb.Append('\\', backslashes);
                    backslashes = 0;
                }
                sb.Append(ch);
            }
        }
        if (backslashes > 0)
            sb.Append('\\', backslashes * 2);
        sb.Append('"');
        return sb.ToString();
    }

    public static string BuildMe3LaunchArguments(string profilePath, string gameExePath) =>
        $"launch --profile {QuoteWin32Arg(profilePath)} --exe {QuoteWin32Arg(gameExePath)}";

    public static int RunDiagnosticsSelfTest()
    {
        var fakeSteam = string.Concat("7656", "1198", "012345678");
        var s1 = SanitizeLogText($@"C:\Users\John Doe\AppData\Roaming\EldenRing\{fakeSteam}\ER0000.sl2");
        if (s1.Contains("John", StringComparison.OrdinalIgnoreCase) || s1.Contains("Doe", StringComparison.OrdinalIgnoreCase)
            || s1.Contains(fakeSteam, StringComparison.Ordinal) || s1.Contains(".sl2", StringComparison.OrdinalIgnoreCase))
            throw new Exception("SanitizeLogText leaked PII (space username): " + s1);

        var s2 = SanitizeLogText(@"C:\Users\张三 电脑\Desktop\WitcherGuide\runtime\logs\launcher.log");
        if (s2.Contains("张三", StringComparison.Ordinal) || s2.Contains("电脑", StringComparison.Ordinal))
            throw new Exception("SanitizeLogText leaked PII (CJK space username): " + s2);

        var s3 = SanitizeLogText("{\"p\":\"C:\\\\Users\\\\Jane Smith\\\\file.co2\"}");
        if (s3.Contains("Jane", StringComparison.OrdinalIgnoreCase) || s3.Contains("Smith", StringComparison.OrdinalIgnoreCase)
            || s3.Contains(".co2", StringComparison.OrdinalIgnoreCase))
            throw new Exception("SanitizeLogText leaked PII (JSON escaped): " + s3);

        var tmpDir = Path.Combine(Path.GetTempPath(), "wg-diag-test-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tmpDir);
        try
        {
            var logFile = Path.Combine(tmpDir, "child-session.log");
            var cmdExe = Path.Combine(Environment.SystemDirectory, "cmd.exe");
            using var proc = StartProcessWithLogFile(
                cmdExe,
                "/c \"echo OUT_LINE_OK & echo ERR_LINE_OK 1>&2 & exit /b 7\"",
                tmpDir,
                logFile,
                captureStdout: true,
                createNoWindow: true,
                envOverrides: new Dictionary<string, string> { ["WG_TEST_ENV"] = "1" });
            if (!proc.WaitForExit(10000))
                throw new Exception("Child diagnostic test process timed out");
            if (proc.ExitCode != 7)
                throw new Exception($"Expected child exit code 7, got {proc.ExitCode}");
            var text = ReadLogFileTailSanitized(logFile);
            if (!text.Contains("OUT_LINE_OK", StringComparison.Ordinal) || !text.Contains("ERR_LINE_OK", StringComparison.Ordinal))
                throw new Exception("Child stdout/stderr not captured to log file: " + text);
        }
        finally
        {
            try { Directory.Delete(tmpDir, true); } catch { }
        }
        var me3Args = BuildMe3LaunchArguments(@"C:\My Games\WitcherGuide\runtime\witcherguide.me3", @"C:\ELDEN RING\Game\eldenring.exe");
        var expectedMe3Args = "launch --profile \"C:\\My Games\\WitcherGuide\\runtime\\witcherguide.me3\" --exe \"C:\\ELDEN RING\\Game\\eldenring.exe\"";
        if (!string.Equals(me3Args, expectedMe3Args, StringComparison.Ordinal))
            throw new Exception($"BuildMe3LaunchArguments mismatch: got {me3Args}");
        Console.WriteLine("LAUNCHER_DIAGNOSTICS_TEST_OK");
        return 0;
    }

    public static string AppendRotatedLog(string rootDir, string fileName, string content, long maxBytes = 2 * 1024 * 1024, int maxBackups = 3)
    {
        var dir = EnsureLogsFolder(rootDir);
        var path = Path.Combine(dir, fileName);
        var clean = SanitizeLogText(content);
        try
        {
            lock (LogGate)
            {
                if (File.Exists(path) && new FileInfo(path).Length >= maxBytes)
                {
                    for (var i = maxBackups; i >= 1; i--)
                    {
                        var src = i == 1 ? path : $"{path}.{i - 1}";
                        var dst = $"{path}.{i}";
                        if (File.Exists(src))
                        {
                            try { File.Move(src, dst, overwrite: true); } catch { }
                        }
                    }
                }
                File.AppendAllText(path, clean.EndsWith('\n') ? clean : clean + "\r\n", Utf8NoBom);
            }
        }
        catch { }
        return path;
    }

    public static string ResolveInstallRoot()
    {
        var baseDir = Path.GetFullPath(AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
        var cur = baseDir;
        for (var i = 0; i < 4 && !string.IsNullOrEmpty(cur); i++)
        {
            if (File.Exists(Path.Combine(cur, "manifest", "features-and-mods.json")))
                return cur;
            cur = Directory.GetParent(cur)?.FullName ?? "";
        }
        return baseDir;
    }

    public static string ResolvePayloadRoot(string rootDir)
    {
        var direct = Path.Combine(rootDir, "app");
        var distApp = Path.Combine(rootDir, "dist", "app");
        if (Directory.Exists(direct)) return rootDir;
        if (Directory.Exists(distApp)) return Path.Combine(rootDir, "dist");
        return Directory.Exists(Path.Combine(rootDir, "dist")) ? Path.Combine(rootDir, "dist") : rootDir;
    }

    public static FeatureManifest LoadManifest(string manifestPath)
    {
        var json = File.ReadAllText(manifestPath, Encoding.UTF8);
        return JsonSerializer.Deserialize<FeatureManifest>(json)
            ?? throw new InvalidDataException("Invalid manifest/features-and-mods.json");
    }

    public static (Dictionary<string, bool> Enabled, string LanguageSetting) LoadConfig(string configPath, FeatureManifest manifest)
    {
        var saved = new Dictionary<string, bool>(StringComparer.Ordinal);
        var langSetting = "auto";
        if (File.Exists(configPath))
        {
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(configPath, Encoding.UTF8));
                if (doc.RootElement.TryGetProperty("language", out var l) && l.ValueKind == JsonValueKind.String)
                {
                    var norm = l.GetString()?.Trim().ToLowerInvariant();
                    if (norm is "auto" or "zh" or "en") langSetting = norm;
                }
                if (doc.RootElement.TryGetProperty("enabled", out var enObj) && enObj.ValueKind == JsonValueKind.Object)
                {
                    foreach (var p in enObj.EnumerateObject())
                    {
                        if (p.Value.ValueKind == JsonValueKind.True || p.Value.ValueKind == JsonValueKind.False)
                            saved[p.Name] = p.Value.GetBoolean();
                    }
                }
            }
            catch { }
        }

        var result = new Dictionary<string, bool>(StringComparer.Ordinal);
        foreach (var item in manifest.Items)
        {
            if (item.Required) result[item.Id] = true;
            else if (saved.TryGetValue(item.Id, out var val)) result[item.Id] = val;
            else result[item.Id] = item.DefaultEnabled;
        }
        NormalizeDependencies(result);
        return (result, langSetting);
    }

    public static string GetLaunchNotice(FeatureManifest manifest, string lang)
    {
        if (lang == "en" && !string.IsNullOrWhiteSpace(manifest.LaunchNoticeEn))
            return manifest.LaunchNoticeEn!;
        if (!string.IsNullOrWhiteSpace(manifest.LaunchNotice))
            return manifest.LaunchNotice!;
        return T(lang,
            "重要提示：使用本向导必须通过本向导创建的快捷方式（女巫的指引 / WitcherGuide.exe）启动游戏。我们的启动方式不开启反作弊系统（EAC），仅限单机离线游玩，严禁用于官方联机。",
            "Important: You MUST launch the game using the shortcut created by WitcherGuide (WitcherGuide / WitcherGuide.exe). Our launcher runs without Easy Anti-Cheat (EAC), offline single-player only — never use online.");
    }

    public static (string Title, string Disclaimer, List<string> ModLines) GetAuthorLocalModsNotice(FeatureManifest manifest, string lang)
    {
        var n = manifest.AuthorLocalModsNotice;
        if (n != null)
        {
            var title = lang == "en" && !string.IsNullOrWhiteSpace(n.TitleEn) ? n.TitleEn! : n.Title;
            var disc = lang == "en" && !string.IsNullOrWhiteSpace(n.DisclaimerEn) ? n.DisclaimerEn! : n.Disclaimer;
            var lines = n.Mods.Select(m =>
            {
                var nm = lang == "en" && !string.IsNullOrWhiteSpace(m.NameEn) ? m.NameEn! : m.Name;
                var nt = lang == "en" && !string.IsNullOrWhiteSpace(m.NoteEn) ? m.NoteEn! : m.Note;
                return $"• {nm} — {nt}";
            }).ToList();
            return (title, disc, lines);
        }
        return (
            T(lang, "关于其他 Mod 的说明（本安装包不包含任何其他 Mod）", "Note on Other Mods (Not Included in This Package)"),
            T(lang,
                "本安装程序已去除所有其他 Mod，仅包含向导核心组件与离线加载器（ME3）。作者本地测试曾使用过部分其他 Mod（作者本地可能有修改，相关表现属于 Mod 本身的问题，而不是与本向导的兼容问题）。如与其他 Mod 冲突可联系作者，但不保证兼容其他 Mod。",
                "This installer excludes all other mods and includes only WitcherGuide core components and ME3. Any other mods the author used locally may have local modifications and their behavior belongs to those mods themselves, not a compatibility issue with WitcherGuide. You may contact the author about mod conflicts, though compatibility with other mods is not guaranteed."),
            new List<string>()
        );
    }

    public static void NormalizeDependencies(Dictionary<string, bool> selection)
    {
        if (selection.TryGetValue("offline_nav_planner", out var nav) && !nav)
            selection["ernav_experimental"] = false;
    }

    public static Dictionary<string, bool> GetPureGuideSelection(FeatureManifest manifest)
    {
        var sel = new Dictionary<string, bool>(StringComparer.Ordinal);
        foreach (var item in manifest.Items)
        {
            if (item.Required) sel[item.Id] = true;
            else if (item.Category == "guide_core") sel[item.Id] = item.DefaultEnabled;
            else sel[item.Id] = false;
        }
        NormalizeDependencies(sel);
        return sel;
    }

    public static Dictionary<string, bool> GetFullPresetSelection(FeatureManifest manifest)
    {
        return GetPureGuideSelection(manifest);
    }

    public static string SaveConfigAndProfile(
        string rootDir,
        string payloadRoot,
        FeatureManifest manifest,
        Dictionary<string, bool> selectedMap,
        string languageSetting = "auto",
        bool profileOnly = false)
    {
        var cleanMap = new Dictionary<string, bool>(StringComparer.Ordinal);
        foreach (var item in manifest.Items)
        {
            if (item.Category != "guide_core") continue;
            if (item.Required) cleanMap[item.Id] = true;
            else if (selectedMap.TryGetValue(item.Id, out var v)) cleanMap[item.Id] = v;
            else cleanMap[item.Id] = item.DefaultEnabled;
        }
        NormalizeDependencies(cleanMap);

        var runtimeDir = Path.Combine(rootDir, "runtime");
        Directory.CreateDirectory(runtimeDir);
        var me3Path = Path.Combine(runtimeDir, "witcherguide.me3");

        var lines = new List<string>
        {
            "# Auto-generated by WitcherGuide configurator - offline single-player profile only (EAC disabled)",
            "profileVersion = \"v1\"",
            "start_online = false",
            "disable_arxan = true",
            "debug_properties = {}",
            "",
            "[[supports]]",
            "game = \"eldenring\"",
            ""
        };

        foreach (var item in manifest.Items)
        {
            if (item.Category != "guide_core") continue;
            if (!cleanMap.GetValueOrDefault(item.Id)) continue;
            if (!string.IsNullOrWhiteSpace(item.Me3Native))
            {
                var abs = Path.GetFullPath(Path.Combine(payloadRoot, item.Me3Native));
                lines.Add($"# {item.Name}");
                lines.Add("[[natives]]");
                lines.Add("path = " + JsonSerializer.Serialize(abs));
                lines.Add("");
            }
        }

        File.WriteAllText(me3Path, string.Join("\r\n", lines) + "\r\n", Utf8NoBom);

        if (!profileOnly)
        {
            var cfgPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG")
                ?? Path.Combine(rootDir, "user-config.json");
            var cfg = new UserConfigModel
            {
                SchemaVersion = 2,
                Language = string.IsNullOrWhiteSpace(languageSetting) ? "auto" : languageSetting,
                Enabled = new Dictionary<string, bool>(cleanMap, StringComparer.Ordinal)
            };
            var json = JsonSerializer.Serialize(cfg, new JsonSerializerOptions { WriteIndented = true });
            File.WriteAllText(cfgPath, json + "\r\n", Utf8NoBom);
        }

        return me3Path;
    }

    public static string? FindEldenRingGameDir(string? explicitDir = null)
    {
        if (!string.IsNullOrWhiteSpace(explicitDir) && File.Exists(Path.Combine(explicitDir, "eldenring.exe")))
            return Path.GetFullPath(explicitDir);

        var candidates = new List<string>();
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(@"Software\Valve\Steam");
            var steamPath = key?.GetValue("SteamPath") as string;
            if (!string.IsNullOrWhiteSpace(steamPath))
            {
                var norm = steamPath.Replace('/', '\\');
                candidates.Add(Path.Combine(norm, @"steamapps\common\ELDEN RING\Game"));
                var vdf = Path.Combine(norm, @"steamapps\libraryfolders.vdf");
                if (File.Exists(vdf))
                {
                    var text = File.ReadAllText(vdf, Encoding.UTF8);
                    foreach (Match m in Regex.Matches(text, "\"path\"\\s+\"([^\"]+)\""))
                    {
                        var lib = m.Groups[1].Value.Replace(@"\\", @"\");
                        candidates.Add(Path.Combine(lib, @"steamapps\common\ELDEN RING\Game"));
                    }
                }
            }
        }
        catch { }

        foreach (var drv in new[] { "C", "D", "E", "F", "G", "H" })
        {
            candidates.Add($@"{drv}:\Program Files (x86)\Steam\steamapps\common\ELDEN RING\Game");
            candidates.Add($@"{drv}:\SteamLibrary\steamapps\common\ELDEN RING\Game");
            candidates.Add($@"{drv}:\Steam\steamapps\common\ELDEN RING\Game");
        }

        foreach (var c in candidates.Distinct(StringComparer.OrdinalIgnoreCase))
        {
            if (File.Exists(Path.Combine(c, "eldenring.exe")))
                return Path.GetFullPath(c);
        }
        return null;
    }

    public static string ComputeExeSha256(string exePath)
    {
        using var sha = SHA256.Create();
        using var stream = File.OpenRead(exePath);
        return Convert.ToHexString(sha.ComputeHash(stream));
    }

    public static string InsideRoot(string root, string relative)
    {
        if (string.IsNullOrWhiteSpace(relative) || Path.IsPathRooted(relative) || relative.Contains(':'))
            throw new InvalidDataException("Invalid payload member: " + relative);
        var fullRoot = Path.GetFullPath(root);
        var segments = relative.Replace('\\', '/').Split('/');
        if (segments.Any(s => s is "" or "." or ".." || s.EndsWith(' ') || s.EndsWith('.')))
            throw new InvalidDataException("Invalid payload path: " + relative);
        var full = Path.GetFullPath(Path.Combine(fullRoot, Path.Combine(segments)));
        for (var cursor = full; cursor != null; cursor = Path.GetDirectoryName(cursor))
        {
            try
            {
                if ((File.GetAttributes(cursor) & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidDataException("Linked installation path: " + cursor);
            }
            catch (FileNotFoundException) { }
            catch (DirectoryNotFoundException) { }
        }
        return full;
    }

    public static Dictionary<string, string> ReadReceipt(string json)
    {
        using var doc = JsonDocument.Parse(json);
        if (!doc.RootElement.GetProperty("product").GetString()!.Contains("WitcherGuide",StringComparison.OrdinalIgnoreCase) ||
            string.IsNullOrWhiteSpace(doc.RootElement.GetProperty("guideRelease").GetString()))
            throw new InvalidDataException("WitcherGuide receipt required");
        var hashes = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        foreach (var pair in doc.RootElement.GetProperty("sha256").EnumerateObject())
        {
            var name = pair.Name.Replace('\\','/');
            var hash = pair.Value.GetString() ?? "";
            if (hash.Length != 64 || !hash.All(Uri.IsHexDigit) || !hashes.TryAdd(name, hash))
                throw new InvalidDataException("Invalid or duplicate payload member: " + name);
        }
        return hashes;
    }

    public static string FileDigest(string path)
    {
        using var input = File.OpenRead(path);
        return Convert.ToHexString(SHA256.HashData(input));
    }

    public static bool Matches(string path, string hash) =>
        File.Exists(path) && string.Equals(FileDigest(path), hash, StringComparison.OrdinalIgnoreCase);

    public static List<string> ClearCaches(string rootDir, string payloadRoot, bool dryRun = false)
    {
        var script=InsideRoot(rootDir,"Clear-Cache.ps1");
        if (!File.Exists(script)) script=InsideRoot(payloadRoot,"Clear-Cache.ps1");
        if (!File.Exists(script)) return new();
        var psi = new ProcessStartInfo("powershell.exe") { UseShellExecute=false, CreateNoWindow=true,
            RedirectStandardOutput=true, RedirectStandardError=true };
        foreach(var arg in new[] {"-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",script,"-PrintPaths"})
            psi.ArgumentList.Add(arg);
        if(dryRun) psi.ArgumentList.Add("-WhatIf");
        using var proc=Process.Start(psi) ?? throw new IOException("Cache cleaner could not start");
        var errors=proc.StandardError.ReadToEndAsync();
        var paths=proc.StandardOutput.ReadToEnd().Split(new[]{'\r','\n'}, StringSplitOptions.RemoveEmptyEntries);
        proc.WaitForExit();
        if (proc.ExitCode!=0) throw new IOException(errors.GetAwaiter().GetResult());
        return paths.ToList();
    }

    public static void CreateShortcut(string lnkPath, string targetPath, string workingDir, string description, string? arguments = null)
    {
        var shellType = Type.GetTypeFromProgID("WScript.Shell");
        if (shellType == null) return;
        var shell = Activator.CreateInstance(shellType);
        if (shell == null) return;
        try
        {
            var shortcut = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { lnkPath });
            if (shortcut == null) return;
            var scType = shortcut.GetType();
            if (File.Exists(lnkPath))
            {
                var previous=scType.InvokeMember("TargetPath",BindingFlags.GetProperty,null,shortcut,null) as string;
                if (!string.Equals(previous,targetPath,StringComparison.OrdinalIgnoreCase)) return;
            }
            scType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] { targetPath });
            scType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, new object[] { workingDir });
            scType.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { description });
            scType.InvokeMember("IconLocation", BindingFlags.SetProperty, null, shortcut, new object[] { targetPath + ",0" });
            if (!string.IsNullOrEmpty(arguments))
                scType.InvokeMember("Arguments", BindingFlags.SetProperty, null, shortcut, new object[] { arguments });
            scType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
        }
        finally
        {
            if (Marshal.IsComObject(shell))
                Marshal.ReleaseComObject(shell);
        }
    }

    public static void ApplyDotnetEnv(ProcessStartInfo psi, string rootDir, string payloadRoot, string langOverride = "")
    {
        var dotnetHome = Path.Combine(payloadRoot, "app", "dotnet");
        if (Directory.Exists(dotnetHome))
        {
            psi.Environment["DOTNET_ROOT"] = dotnetHome;
            psi.Environment["DOTNET_ROOT_X64"] = dotnetHome;
            psi.Environment["DOTNET_MULTILEVEL_LOOKUP"] = "0";
        }
        var cfgPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG")
            ?? Path.Combine(rootDir, "user-config.json");
        psi.Environment["WITCHERGUIDE_CONFIG"] = cfgPath;
        if (!string.IsNullOrWhiteSpace(langOverride) && NormalizeLang(langOverride) is { } norm)
            psi.Environment["WITCHERGUIDE_LANG"] = norm;
    }

    public sealed record GuideRuntimePlan(
        bool Panel,
        bool GroundParticles,
        bool AutoAdvance,
        bool MapMarkers,
        bool RecordTrajectory,
        bool OfflinePlanner,
        string ErnavMode,
        bool RunHud
    );

    public static GuideRuntimePlan BuildRuntimePlan(Dictionary<string, bool> selection)
    {
        var planner = selection.GetValueOrDefault("offline_nav_planner");
        var erMode = planner && selection.GetValueOrDefault("ernav_experimental") ? "primary" : "off";
        var panel = selection.GetValueOrDefault("guide_hud");
        var ground = selection.GetValueOrDefault("ground_guide_dx12");
        var autoAdv = selection.GetValueOrDefault("guide_auto_advance");
        var mapM = selection.GetValueOrDefault("guide_map_markers");
        var rec = selection.GetValueOrDefault("trajectory_recording");
        return new GuideRuntimePlan(panel, ground, autoAdv, mapM, rec, planner, erMode,
            panel || ground || mapM || rec || autoAdv);
    }

    public static void WriteRuntimeSettings(string appRoot, GuideRuntimePlan plan)
    {
        Directory.CreateDirectory(appRoot);
        var trajPath = Path.Combine(appRoot, "trajectory-settings.json");
        Dictionary<string, object?> trajObj = new(StringComparer.Ordinal);
        if (File.Exists(trajPath))
        {
            try
            {
                trajObj = JsonSerializer.Deserialize<Dictionary<string, object?>>(File.ReadAllText(trajPath, Encoding.UTF8))
                    ?? new Dictionary<string, object?>(StringComparer.Ordinal);
            }
            catch { }
        }
        trajObj["enabled"] = plan.RecordTrajectory;
        File.WriteAllText(trajPath, JsonSerializer.Serialize(trajObj, new JsonSerializerOptions { WriteIndented = true }) + "\r\n", Utf8NoBom);

        var groundPath = Path.Combine(appRoot, "world-markers-settings.json");
        Dictionary<string, object?> groundObj = new(StringComparer.Ordinal)
        {
            ["routeStyle"] = "starry_grace",
            ["arrowCount"] = 256
        };
        if (File.Exists(groundPath))
        {
            try
            {
                groundObj = JsonSerializer.Deserialize<Dictionary<string, object?>>(File.ReadAllText(groundPath, Encoding.UTF8))
                    ?? groundObj;
            }
            catch { }
        }
        groundObj["enabled"] = plan.GroundParticles;
        groundObj["pathDots"] = plan.GroundParticles;
        File.WriteAllText(groundPath, JsonSerializer.Serialize(groundObj, new JsonSerializerOptions { WriteIndented = true }) + "\r\n", Utf8NoBom);
    }

    public static void AssertEacNotRunning(string lang, string? me3ProfilePath = null)
    {
        foreach (var procName in new[] { "start_protected_game", "EasyAntiCheat", "EasyAntiCheat_EOS" })
        {
            if (System.Diagnostics.Process.GetProcessesByName(procName).Length > 0)
            {
                throw new InvalidOperationException(T(
                    lang,
                    $"检测到反作弊进程 {procName} 正在运行：本向导仅限单机离线使用，已阻止启动，请先完全退出在线客户端。",
                    $"Easy Anti-Cheat process ({procName}) is active: WitcherGuide is strictly offline-only. Launch blocked."));
            }
        }
        if (!string.IsNullOrWhiteSpace(me3ProfilePath) && File.Exists(me3ProfilePath))
        {
            var txt = File.ReadAllText(me3ProfilePath, Encoding.UTF8);
            if (!txt.Contains("start_online = false", StringComparison.OrdinalIgnoreCase))
            {
                throw new InvalidDataException(T(
                    lang,
                    $"离线配置安全校验失败：{me3ProfilePath} 缺少 start_online = false，已阻止启动。",
                    $"Offline safety check failed: {me3ProfilePath} missing start_online = false. Launch blocked."));
            }
        }
    }

    public static readonly (string Id, string Zh, string En)[] SkippableCollectionCategories =
    {
        ("upgrade_stones", "强化锻造石 / 墓地铃兰（1,043 项）", "Upgrade Stones & Gloveworts"),
        ("consumables_materials_runes", "消耗品 / 制作材料 / 卢恩拾取（1,802 项）", "Consumables, Crafting Materials & Runes"),
        ("optional_bosses", "可选支线头目与野外首领（含可跳分支）", "Optional Bosses & Field Encounters"),
        ("optional_graces", "非主线必经可选赐福点", "Optional Sites of Grace"),
        ("weapons_armor_talismans", "非主线武器 / 防具 / 护符", "Optional Weapons, Armor & Talismans"),
        ("spells_ashes_tears", "非主线魔法 / 祷告 / 战灰 / 露滴", "Optional Spells, Ashes & Crystal Tears"),
    };

    public static HashSet<string> LoadDisabledCollectionCategories(string rootDir, string payloadRoot)
    {
        var outSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var candidate in new[]
        {
            Path.Combine(rootDir, "runtime", "collection-filter.json"),
            Path.Combine(payloadRoot, "app", "hud-bin", "collection-filter.json"),
            Path.Combine(payloadRoot, "app", "collection-filter.json"),
        })
        {
            if (!File.Exists(candidate)) continue;
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(candidate, Encoding.UTF8));
                if (doc.RootElement.TryGetProperty("disabledCategories", out var arr) && arr.ValueKind == JsonValueKind.Array)
                {
                    foreach (var el in arr.EnumerateArray())
                    {
                        var val = el.GetString();
                        if (!string.IsNullOrWhiteSpace(val)) outSet.Add(val.Trim());
                    }
                    break;
                }
            }
            catch { }
        }
        return outSet;
    }

    public static void SaveDisabledCollectionCategories(string rootDir, string payloadRoot, IEnumerable<string> disabled)
    {
        var list = disabled.Where(x => !string.IsNullOrWhiteSpace(x))
            .Select(x => x.Trim())
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .OrderBy(x => x, StringComparer.OrdinalIgnoreCase)
            .ToArray();
        var json = JsonSerializer.Serialize(new { schemaVersion = 1, disabledCategories = list }, new JsonSerializerOptions { WriteIndented = true }) + "\r\n";
        foreach (var path in new[]
        {
            Path.Combine(rootDir, "runtime", "collection-filter.json"),
            Path.Combine(payloadRoot, "app", "hud-bin", "collection-filter.json"),
        })
        {
            var dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrWhiteSpace(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(path, json, Utf8NoBom);
        }
    }
}
