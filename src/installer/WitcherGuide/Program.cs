using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace WitcherGuide.Installer;

internal static class Program
{
    private static string? GetArg(string[] args, string flag)
    {
        for (var i = 0; i + 1 < args.Length; i++)
        {
            if (string.Equals(args[i], flag, StringComparison.OrdinalIgnoreCase))
                return args[i + 1];
        }
        return null;
    }

    private static bool HasFlag(string[] args, string flag) =>
        args.Any(a => string.Equals(a, flag, StringComparison.OrdinalIgnoreCase));

    [STAThread]
    private static int Main(string[] args)
    {
        var dryRun = HasFlag(args, "--dry-run");
        var cliLaunch = HasFlag(args, "--launch");
        var testDiag = HasFlag(args, "--test-diagnostics");
        if (dryRun || cliLaunch || testDiag)
            InstallerCore.EnsureCliConsole();

        try
        {
            if (testDiag)
                return InstallerCore.RunDiagnosticsSelfTest();

            var root = InstallerCore.ResolveInstallRoot();
            var payloadRoot = InstallerCore.ResolvePayloadRoot(root);
            var manifestPath = Path.Combine(root, "manifest", "features-and-mods.json");
            var configPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG")
                ?? Path.Combine(root, "user-config.json");
            var manifest = InstallerCore.LoadManifest(manifestPath);
            var (selected, savedLang) = InstallerCore.LoadConfig(configPath, manifest);
            var lang = InstallerCore.DetectLanguage(root, args);
            var explicitGameDir = GetArg(args, "--game-dir");
            var skipVersionCheck = HasFlag(args, "--skip-version-check");

            if (dryRun)
                return RunDryRun(root, payloadRoot, manifest, selected, savedLang, lang, explicitGameDir, skipVersionCheck);
            if (cliLaunch)
            {
                LaunchOffline(root, payloadRoot, manifest, selected, savedLang, lang, explicitGameDir, skipVersionCheck);
                Console.WriteLine("LAUNCH_OK");
                return 0;
            }

            var app = new Application();
            app.Run(BuildWindow(root, payloadRoot, manifestPath, configPath, manifest, args));
            return 0;
        }
        catch (Exception ex)
        {
            if (dryRun || cliLaunch || testDiag)
            {
                Console.Error.WriteLine(ex.Message);
                return 1;
            }
            MessageBox.Show(ex.Message, "WitcherGuide", MessageBoxButton.OK, MessageBoxImage.Error);
            return 1;
        }
    }

    private static (string GameDir, string Sha256, string Version, bool HashMatched) ValidateGameDir(
        FeatureManifest manifest, string lang, string? explicitGameDir, bool skipVersionCheck)
    {
        var gameDir = InstallerCore.FindEldenRingGameDir(explicitGameDir)
            ?? throw new InvalidOperationException(InstallerCore.T(lang,
                "未自动找到 Steam《艾尔登法环》安装目录。请点击“浏览”手动选择包含 eldenring.exe 的目录。",
                "Could not auto-locate Steam ELDEN RING directory. Please browse to the folder containing eldenring.exe."));
        var exe = Path.Combine(gameDir, "eldenring.exe");
        var sha = InstallerCore.ComputeExeSha256(exe);
        var match = manifest.SupportedSteamBuilds.FirstOrDefault(b => string.Equals(b.Sha256, sha, StringComparison.OrdinalIgnoreCase));
        if (match == null && !skipVersionCheck)
        {
            var supported = string.Join(", ", manifest.SupportedSteamBuilds.Select(b => b.Version));
            throw new InvalidOperationException(InstallerCore.T(lang,
                $"eldenring.exe SHA256 与已验证版本 ({supported}) 不一致。",
                $"eldenring.exe SHA256 does not match supported build ({supported})."));
        }
        return (gameDir, sha, match?.Version ?? "unknown", match != null);
    }

    private static int RunDryRun(
        string root, string payloadRoot, FeatureManifest manifest,
        Dictionary<string, bool> selected, string savedLang, string lang,
        string? explicitGameDir, bool skipVersionCheck)
    {
        var profilePath = InstallerCore.SaveConfigAndProfile(root, payloadRoot, manifest, selected, savedLang, profileOnly: File.Exists(Path.Combine(root, "user-config.json")));
        var (gameDir, _, _, hashMatched) = ValidateGameDir(manifest, lang, explicitGameDir, skipVersionCheck);
        var plan = InstallerCore.BuildRuntimePlan(selected);
        var me3Exe = Path.Combine(payloadRoot, @"mods\me3-0.13.0\bin\me3.exe");
        var hudExe = Path.Combine(payloadRoot, @"app\hud-bin\GuideTestHud.exe");
        var hotkeysExe = Path.Combine(payloadRoot, @"app\save-hotkeys\EldenSaveHotkeys.exe");
        var enabledIds = selected.Where(kv => kv.Value).Select(kv => kv.Key).OrderBy(k => k, StringComparer.Ordinal).ToArray();

        var gameExe = Path.Combine(gameDir, "eldenring.exe");
        var me3LaunchArgs = InstallerCore.BuildMe3LaunchArguments(profilePath, gameExe);
        var doc = new
        {
            language = lang,
            offlineOnly = true,
            eacBypassed = true,
            gameDir,
            gameExe,
            payloadRoot,
            steamBuildMatch = hashMatched,
            me3Exe,
            me3Present = File.Exists(me3Exe),
            me3Profile = profilePath,
            me3LaunchArgs,
            hudExe,
            hudEnabled = plan.RunHud,
            guideFeatures = new
            {
                panel = plan.Panel,
                groundParticles = plan.GroundParticles,
                autoAdvance = plan.AutoAdvance,
                mapMarkers = plan.MapMarkers,
                recordTrajectory = plan.RecordTrajectory,
                offlinePlanner = plan.OfflinePlanner,
                ernavMode = plan.ErnavMode,
                runHud = plan.RunHud
            },
            desktopRuntimePresent = File.Exists(Path.Combine(payloadRoot, @"app\dotnet\dotnet.exe")),
            hudPresent = File.Exists(hudExe),
            hotkeysEnabled = selected.GetValueOrDefault("save_hotkeys"),
            hotkeysPresent = File.Exists(hotkeysExe),
            enabledCount = enabledIds.Length,
            enabledIds
        };

        Console.WriteLine(JsonSerializer.Serialize(doc, new JsonSerializerOptions { WriteIndented = true }));
        Console.WriteLine("LAUNCH_DRY_RUN_OK");
        return 0;
    }

    private static void LaunchOffline(
        string root, string payloadRoot, FeatureManifest manifest,
        Dictionary<string, bool> selected, string savedLang, string lang,
        string? explicitGameDir, bool skipVersionCheck,
        Action<string>? onLateFailure = null)
    {
        var logsDir = InstallerCore.EnsureLogsFolder(root);
        var logPath = Path.Combine(logsDir, "launcher.log");
        void Log(string msg) => InstallerCore.AppendRotatedLog(root, "launcher.log", $"[{DateTimeOffset.Now:yyyy-MM-dd HH:mm:ss zzz}] {msg}");

        Log($"=== LAUNCH START === os={Environment.OSVersion} lang={lang} installRoot={root} payloadRoot={payloadRoot}");
        var sys32 = Environment.SystemDirectory;
        Log($"preflight: vcruntime140={File.Exists(Path.Combine(sys32, "vcruntime140.dll"))} vcruntime140_1={File.Exists(Path.Combine(sys32, "vcruntime140_1.dll"))} msvcp140={File.Exists(Path.Combine(sys32, "msvcp140.dll"))} dotnetPrivate={File.Exists(Path.Combine(payloadRoot, @"app\dotnet\dotnet.exe"))}");

        var profilePath = InstallerCore.SaveConfigAndProfile(root, payloadRoot, manifest, selected, savedLang, profileOnly: File.Exists(Path.Combine(root, "user-config.json")));
        var (gameDir, gameSha, gameVer, hashMatched) = ValidateGameDir(manifest, lang, explicitGameDir, skipVersionCheck);
        Log($"game: dir={gameDir} version={gameVer} shaMatched={hashMatched} sha={gameSha[..Math.Min(16, gameSha.Length)]}");
        try
        {
            var profLines = File.ReadAllLines(profilePath)
                .Where(l => !string.IsNullOrWhiteSpace(l) && !l.TrimStart().StartsWith('#'))
                .ToArray();
            Log($"me3Profile: path={profilePath} summary=[{string.Join(" | ", profLines)}]");
        }
        catch (Exception ex) { Log($"me3Profile read error: {ex.Message}"); }

        var running = Process.GetProcessesByName("eldenring");
        if (running.Length > 0)
        {
            Log($"blocked: eldenring already running pids={string.Join(",", running.Select(p => p.Id))}");
            throw new InvalidOperationException(InstallerCore.T(lang, "检测到 eldenring.exe 正在运行，请先退出游戏后再启动。", "eldenring.exe is already running. Please exit the game first."));
        }
        InstallerCore.AssertEacNotRunning(lang, profilePath);

        var me3Exe = Path.Combine(payloadRoot, @"mods\me3-0.13.0\bin\me3.exe");
        if (!File.Exists(me3Exe))
        {
            Log($"error: me3.exe missing at {me3Exe}");
            throw new FileNotFoundException(InstallerCore.T(lang, $"未找到 me3.exe: {me3Exe}", $"me3.exe not found: {me3Exe}"));
        }

        var plan = InstallerCore.BuildRuntimePlan(selected);
        var hudExe = Path.Combine(payloadRoot, @"app\hud-bin\GuideTestHud.exe");
        var hotkeysExe = Path.Combine(payloadRoot, @"app\save-hotkeys\EldenSaveHotkeys.exe");

        if (plan.RunHud && File.Exists(hudExe) && Process.GetProcessesByName("GuideTestHud").Length == 0)
        {
            InstallerCore.WriteRuntimeSettings(Path.Combine(payloadRoot, "app"), plan);
            var hudEnv = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var dotnetHome = Path.Combine(payloadRoot, "app", "dotnet");
            if (Directory.Exists(dotnetHome))
            {
                hudEnv["DOTNET_ROOT"] = dotnetHome;
                hudEnv["DOTNET_ROOT_X64"] = dotnetHome;
                hudEnv["DOTNET_MULTILEVEL_LOOKUP"] = "0";
            }
            hudEnv["WITCHERGUIDE_CONFIG"] = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG")
                ?? Path.Combine(root, "user-config.json");
            if (savedLang != "auto" && InstallerCore.NormalizeLang(savedLang) is { } normLang)
                hudEnv["WITCHERGUIDE_LANG"] = normLang;
            hudEnv["WITCHERGUIDE_AUTO_BAKE_NAV"] = "1";
            hudEnv["ELDEN_RING_GAME_DIR"] = gameDir;

            var hudStderrLog = Path.Combine(logsDir, "hud-stderr.log");
            using var hudProc = InstallerCore.StartProcessWithLogFile(
                hudExe, "", Path.GetDirectoryName(hudExe)!, hudStderrLog,
                captureStdout: false, createNoWindow: false, envOverrides: hudEnv);
            Log($"started GuideTestHud.exe pid={hudProc.Id} stderrLog={hudStderrLog}");
            if (hudProc.WaitForExit(1500) && hudProc.ExitCode != 0)
            {
                hudProc.WaitForExit();
                InstallerCore.SanitizeLogFileInPlace(hudStderrLog);
                var errText = InstallerCore.ReadLogFileTailSanitized(hudStderrLog, 16384).Trim();
                Log($"ERROR GuideTestHud.exe exited early code={hudProc.ExitCode} stderr={errText}");
                var firstErr = ExtractFirstErrorSummary(errText, "");
                throw new InvalidOperationException(InstallerCore.T(lang,
                    $"向导 HUD 启动异常退出（退出码 {hudProc.ExitCode}）：\n{firstErr}\n\n详细日志已写入：\n{logPath}",
                    $"Guide HUD exited unexpectedly on startup (exit code {hudProc.ExitCode}):\n{firstErr}\n\nDetails written to:\n{logPath}"));
            }
        }

        if (selected.GetValueOrDefault("save_hotkeys") && File.Exists(hotkeysExe) && Process.GetProcessesByName("EldenSaveHotkeys").Length == 0)
        {
            var psi = new ProcessStartInfo(hotkeysExe) { WorkingDirectory = Path.GetDirectoryName(hotkeysExe)!, UseShellExecute = false };
            InstallerCore.ApplyDotnetEnv(psi, root, payloadRoot, savedLang == "auto" ? "" : savedLang);
            var hkProc = Process.Start(psi);
            if (hkProc != null)
            {
                Log($"started EldenSaveHotkeys.exe pid={hkProc.Id}");
                if (hkProc.WaitForExit(500) && hkProc.ExitCode != 0)
                    Log($"WARN EldenSaveHotkeys.exe exited early code={hkProc.ExitCode}");
            }
        }

        var me3ErrLogPath = Path.Combine(root, "runtime", "launcher-error.log");
        LaunchMe3WithDiagnostics(root, me3Exe, profilePath, gameDir, logsDir, logPath, me3ErrLogPath, lang, onLateFailure);
        Log("=== LAUNCH HANDOFF COMPLETE ===");
    }

    private static string StripAnsi(string text) =>
        System.Text.RegularExpressions.Regex.Replace(text ?? "", @"\x1B\[[0-9;]*[A-Za-z]", "");

    private static void WriteLauncherErrorLog(string root, string errLogPath, string stage, int exitCode, string me3Exe, string profilePath, string gameDir, string stdout, string stderr)
    {
        var sb = new StringBuilder();
        sb.AppendLine($"=== WitcherGuide Launcher Error @ {DateTimeOffset.Now:yyyy-MM-dd HH:mm:ss zzz} ===");
        sb.AppendLine($"stage: {stage}");
        sb.AppendLine($"exitCode: {exitCode}");
        sb.AppendLine($"me3Exe: {me3Exe}");
        sb.AppendLine($"profilePath: {profilePath}");
        sb.AppendLine($"gameDir: {gameDir}");
        sb.AppendLine("--- STDERR ---");
        sb.AppendLine(string.IsNullOrWhiteSpace(stderr) ? "(empty)" : StripAnsi(stderr).Trim());
        sb.AppendLine("--- STDOUT ---");
        sb.AppendLine(string.IsNullOrWhiteSpace(stdout) ? "(empty)" : StripAnsi(stdout).Trim());
        sb.AppendLine();
        var sanitized = InstallerCore.SanitizeLogText(sb.ToString());
        InstallerCore.AppendRotatedLog(root, "launcher.log", sanitized);
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(errLogPath)!);
            File.WriteAllText(errLogPath, sanitized, InstallerCore.Utf8NoBom);
        }
        catch { }
    }

    private static string ExtractFirstErrorSummary(string stderr, string stdout)
    {
        var combined = StripAnsi(stderr + "\n" + stdout);
        foreach (var raw in combined.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
        {
            var line = raw.Trim();
            if (line.Contains("ERROR", StringComparison.OrdinalIgnoreCase) || line.Contains("error=", StringComparison.OrdinalIgnoreCase))
                return line;
        }
        foreach (var raw in combined.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
        {
            var line = raw.Trim();
            if (!string.IsNullOrWhiteSpace(line))
                return line;
        }
        return "unknown error";
    }

    private static void LaunchMe3WithDiagnostics(
        string root, string me3Exe, string profilePath, string gameDir,
        string logsDir, string unifiedLogPath, string errLogPath, string lang,
        Action<string>? onLateFailure = null)
    {
        // 1. Fast pre-flight schema check using me3.exe profile show --file
        using (var checkProc = new Process())
        {
            checkProc.StartInfo = new ProcessStartInfo(me3Exe, $"profile show --file {InstallerCore.QuoteWin32Arg(profilePath)}")
            {
                WorkingDirectory = gameDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            checkProc.Start();
            var checkOutTask = checkProc.StandardOutput.ReadToEndAsync();
            var checkErrTask = checkProc.StandardError.ReadToEndAsync();
            if (checkProc.WaitForExit(5000))
            {
                var cOut = checkOutTask.GetAwaiter().GetResult();
                var cErr = checkErrTask.GetAwaiter().GetResult();
                if (checkProc.ExitCode != 0)
                {
                    WriteLauncherErrorLog(root, errLogPath, "me3_profile_validate", checkProc.ExitCode, me3Exe, profilePath, gameDir, cOut, cErr);
                    var summary = ExtractFirstErrorSummary(cErr, cOut);
                    throw new InvalidOperationException(InstallerCore.T(lang,
                        $"ME3 配置文件校验失败（退出码 {checkProc.ExitCode}）：\n{summary}\n\n详细日志已写入：\n{unifiedLogPath}",
                        $"ME3 profile validation failed (exit code {checkProc.ExitCode}):\n{summary}\n\nDetails written to:\n{unifiedLogPath}"));
                }
                InstallerCore.AppendRotatedLog(root, "launcher.log", $"[{DateTimeOffset.Now:yyyy-MM-dd HH:mm:ss zzz}] me3 profile show OK");
            }
        }

        // 2. Launch me3.exe with OS-inherited log file handle (runtime\logs\me3-session.log)
        //    so closing the launcher NEVER breaks me3's stdout/stderr pipes and post-3s output is preserved.
        var me3SessionLog = Path.Combine(logsDir, "me3-session.log");
        var gameExePath = Path.Combine(gameDir, "eldenring.exe");
        var me3LaunchArgs = InstallerCore.BuildMe3LaunchArguments(profilePath, gameExePath);
        var proc = InstallerCore.StartProcessWithLogFile(
            me3Exe, me3LaunchArgs, gameDir, me3SessionLog,
            captureStdout: true, createNoWindow: true);
        InstallerCore.AppendRotatedLog(root, "launcher.log", $"[{DateTimeOffset.Now:yyyy-MM-dd HH:mm:ss zzz}] started me3.exe pid={proc.Id} args={me3LaunchArgs} sessionLog={me3SessionLog}");

        var exitedEarly = proc.WaitForExit(3000);
        if (exitedEarly)
        {
            proc.WaitForExit();
            var exitCode = proc.ExitCode;
            InstallerCore.SanitizeLogFileInPlace(me3SessionLog);
            var combined = InstallerCore.ReadLogFileTailSanitized(me3SessionLog, 32768).Trim();
            proc.Dispose();
            if (exitCode != 0)
            {
                WriteLauncherErrorLog(root, errLogPath, "me3_launch_early_exit", exitCode, me3Exe, profilePath, gameDir, "", combined);
                var summary = ExtractFirstErrorSummary(combined, "");
                throw new InvalidOperationException(InstallerCore.T(lang,
                    $"ME3 启动游戏失败（退出码 {exitCode}）：\n{summary}\n\n详细日志已写入：\n{unifiedLogPath}",
                    $"ME3 failed to launch ELDEN RING (exit code {exitCode}):\n{summary}\n\nDetails written to:\n{unifiedLogPath}"));
            }
            InstallerCore.AppendRotatedLog(root, "launcher.log", $"[{DateTimeOffset.Now:yyyy-MM-dd HH:mm:ss zzz}] me3.exe exited 0 within 3s\nOUTPUT:\n{combined}");
        }
        else
        {
            var initial = InstallerCore.ReadLogFileTailSanitized(me3SessionLog, 16384).Trim();
            InstallerCore.AppendRotatedLog(root, "launcher.log", $"[{DateTimeOffset.Now:yyyy-MM-dd HH:mm:ss zzz}] me3.exe running after 3s (pid={proc.Id})\nINITIAL OUTPUT:\n{initial}");
            if (onLateFailure != null)
            {
                _ = System.Threading.Tasks.Task.Run(async () =>
                {
                    try
                    {
                        await proc.WaitForExitAsync().ConfigureAwait(false);
                        var code = proc.ExitCode;
                        InstallerCore.SanitizeLogFileInPlace(me3SessionLog);
                        var fullTail = InstallerCore.ReadLogFileTailSanitized(me3SessionLog, 32768).Trim();
                        if (code != 0)
                        {
                            WriteLauncherErrorLog(root, errLogPath, "me3_launch_late_exit", code, me3Exe, profilePath, gameDir, "", fullTail);
                            var summary = ExtractFirstErrorSummary(fullTail, "");
                            onLateFailure(InstallerCore.T(lang,
                                $"ME3 在启动后异常退出（退出码 {code}）：\n{summary}\n\n详细日志已写入：\n{unifiedLogPath}",
                                $"ME3 exited unexpectedly after launch (exit code {code}):\n{summary}\n\nDetails written to:\n{unifiedLogPath}"));
                        }
                        else
                        {
                            InstallerCore.AppendRotatedLog(root, "launcher.log", $"[{DateTimeOffset.Now:yyyy-MM-dd HH:mm:ss zzz}] me3.exe exited cleanly (code=0)");
                        }
                    }
                    catch { }
                    finally
                    {
                        try { proc.Dispose(); } catch { }
                    }
                });
            }
            else
            {
                proc.Dispose();
            }
        }
    }

    private static Window BuildWindow(string root, string payloadRoot, string manifestPath, string configPath, FeatureManifest manifest, string[] args)
    {
        var (selected, savedLang) = InstallerCore.LoadConfig(configPath, manifest);
        var lang = InstallerCore.DetectLanguage(root, args);
        var gameDir = InstallerCore.FindEldenRingGameDir();

        var win = WpfUi.CreateWindow(
            InstallerCore.T(lang, "女巫的指引（WitcherGuide）— 离线向导启动器", "WitcherGuide — Offline Guide Launcher"),
            940, 600, lang, minWidth: 880, minHeight: 500);

        var dock = new DockPanel { Margin = new Thickness(18) };
        win.Content = dock;

        var topPanel = new StackPanel();
        DockPanel.SetDock(topPanel, Dock.Top);
        topPanel.Children.Add(WpfUi.CreateHeaderTitle(InstallerCore.T(lang, "女巫的指引（WitcherGuide）", "WitcherGuide for ELDEN RING")));
        topPanel.Children.Add(WpfUi.CreateSubText(InstallerCore.T(lang, "作者：鱼店音乐人（Floundering Musician）", "Author: Floundering Musician"), "#B8C7D9", 11.5));
        topPanel.Children.Add(WpfUi.CreateSubText(InstallerCore.GetLaunchNotice(manifest, lang), "#FFA07A", 12));
        dock.Children.Add(topPanel);

        var bottomBar = new WrapPanel { Margin = new Thickness(0, 12, 0, 0), HorizontalAlignment = HorizontalAlignment.Right };
        DockPanel.SetDock(bottomBar, Dock.Bottom);
        dock.Children.Add(bottomBar);

        var body = new StackPanel();
        dock.Children.Add(new ScrollViewer { Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });

        // Game path card
        var gameGrid = new Grid();
        gameGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        gameGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        var tbGameDir = new TextBox
        {
            Text = gameDir ?? "",
            IsReadOnly = false,
            Background = WpfUi.Hex("#121921"),
            Foreground = Brushes.White,
            BorderBrush = WpfUi.Hex("#4B647D"),
            Padding = new Thickness(6, 5, 6, 5),
            Margin = new Thickness(0, 0, 8, 0)
        };
        var btnBrowse = WpfUi.CreateButton(InstallerCore.T(lang, "浏览...", "Browse..."), margin: new Thickness(0));
        Grid.SetColumn(tbGameDir, 0);
        Grid.SetColumn(btnBrowse, 1);
        gameGrid.Children.Add(tbGameDir);
        gameGrid.Children.Add(btnBrowse);

        var lblBuild = new TextBlock { FontSize = 12, Margin = new Thickness(0, 6, 0, 0) };
        void RefreshBuildStatus()
        {
            var dir = tbGameDir.Text.Trim();
            var exe = Path.Combine(dir, "eldenring.exe");
            if (string.IsNullOrEmpty(dir) || !File.Exists(exe))
            {
                lblBuild.Text = InstallerCore.T(lang, "未检测到 eldenring.exe，请手动选择游戏目录。", "eldenring.exe not found; please select ELDEN RING\\Game folder.");
                lblBuild.Foreground = Brushes.LightSalmon;
                return;
            }
            try
            {
                var sha = InstallerCore.ComputeExeSha256(exe);
                var match = manifest.SupportedSteamBuilds.FirstOrDefault(b => string.Equals(b.Sha256, sha, StringComparison.OrdinalIgnoreCase));
                lblBuild.Text = match != null
                    ? InstallerCore.T(lang, $"版本校验通过：{match.Version} (SHA256 匹配)", $"Build verified: {match.Version} (SHA256 OK)")
                    : InstallerCore.T(lang, $"SHA256 与 2.7.2.0 不一致 ({sha[..12]}...)", $"SHA256 mismatch ({sha[..12]}...)");
                lblBuild.Foreground = match != null ? Brushes.LightGreen : Brushes.Gold;
            }
            catch (Exception ex)
            {
                lblBuild.Text = ex.Message;
                lblBuild.Foreground = Brushes.LightSalmon;
            }
        }
        btnBrowse.Click += (_, _) =>
        {
            var picked = WpfUi.PickFolder(InstallerCore.T(lang, "选择 ELDEN RING\\Game 目录", "Select ELDEN RING\\Game folder"), tbGameDir.Text);
            if (!string.IsNullOrEmpty(picked)) { tbGameDir.Text = picked; RefreshBuildStatus(); }
        };
        RefreshBuildStatus();

        var gameStack = new StackPanel();
        gameStack.Children.Add(new TextBlock { Text = InstallerCore.T(lang, "游戏目录 (ELDEN RING\\Game)", "Game Directory (ELDEN RING\\Game)"), FontWeight = FontWeights.Bold, Margin = new Thickness(0, 0, 0, 6) });
        gameStack.Children.Add(gameGrid);
        gameStack.Children.Add(lblBuild);
        body.Children.Add(WpfUi.CreateCard(gameStack));

        // Status & language card
        var lblMode = new TextBlock { FontSize = 13, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 8) };
        void RefreshSelectionSummary()
        {
            (selected, savedLang) = InstallerCore.LoadConfig(configPath, manifest);
            var coreEnabled = manifest.Items.Count(i => i.Category == "guide_core" && selected.GetValueOrDefault(i.Id));
            var modeStr = InstallerCore.T(lang,
                $"纯净向导模式（已启用核心功能 {coreEnabled} 项 · 不含其他 Mod · 启动时不开启反作弊系统）",
                $"Pure Guide Mode ({coreEnabled} core features enabled · Zero other mods · Anti-Cheat disabled)");
            lblMode.Text = InstallerCore.T(lang, $"当前配置：{modeStr}", $"Active Profile: {modeStr}");
            lblMode.Foreground = Brushes.LightGreen;
        }
        RefreshSelectionSummary();

        var langPanel = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
        langPanel.Children.Add(new TextBlock { Text = InstallerCore.T(lang, "界面语言：", "Language: "), VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 0) });
        var cmbLang = new ComboBox { Width = 180 };
        cmbLang.Items.Add(new ComboBoxItem { Content = InstallerCore.T(lang, "跟随系统 (Auto)", "Auto (OS UI)"), Tag = "auto" });
        cmbLang.Items.Add(new ComboBoxItem { Content = "简体中文 (zh)", Tag = "zh" });
        cmbLang.Items.Add(new ComboBoxItem { Content = "English (en)", Tag = "en" });
        cmbLang.SelectedIndex = savedLang == "zh" ? 1 : savedLang == "en" ? 2 : 0;
        cmbLang.SelectionChanged += (_, _) =>
        {
            if (cmbLang.SelectedItem is ComboBoxItem ci && ci.Tag is string tag)
            {
                savedLang = tag;
                InstallerCore.SaveConfigAndProfile(root, payloadRoot, manifest, selected, savedLang);
            }
        };
        langPanel.Children.Add(cmbLang);

        var statusStack = new StackPanel();
        statusStack.Children.Add(lblMode);
        statusStack.Children.Add(langPanel);
        body.Children.Add(WpfUi.CreateCard(statusStack));

        // Brief compatibility note card
        var (_, modsDisc, _) = InstallerCore.GetAuthorLocalModsNotice(manifest, lang);
        var compatCard = new StackPanel();
        compatCard.Children.Add(new TextBlock
        {
            Text = InstallerCore.T(lang, "关于其他 Mod 兼容说明（不含其他 Mod）", "Other Mods & Compatibility Notice (Zero Other Mods Included)"),
            FontWeight = FontWeights.Bold,
            Foreground = Brushes.Khaki,
            Margin = new Thickness(0, 0, 0, 4)
        });
        compatCard.Children.Add(new TextBlock
        {
            Text = modsDisc,
            Foreground = Brushes.LightGray,
            FontSize = 11.5,
            TextWrapping = TextWrapping.Wrap
        });
        body.Children.Add(WpfUi.CreateCard(compatCard, borderHex: "#5E5338", bgHex: "#222A33"));

        // Tools card
        var txtStatus = new TextBlock { FontSize = 12, Foreground = Brushes.LightGray, TextWrapping = TextWrapping.Wrap };
        var barPad = new Thickness(11, 7, 11, 7);
        var barMargin = new Thickness(0, 0, 6, 4);
        var barLastMargin = new Thickness(0, 0, 0, 4);
        var btnLaunch = WpfUi.CreateButton(InstallerCore.T(lang, "启动离线游戏与向导", "Launch Offline Game & Guide"), primary: true, margin: barLastMargin, padding: barPad);
        var btnSettings = WpfUi.CreateButton(InstallerCore.T(lang, "向导功能设置", "Guide Settings"), margin: barMargin, padding: barPad);
        var btnFeedbackDir = WpfUi.CreateButton(InstallerCore.T(lang, "用户反馈目录", "Feedback Folder"), accentBg: "#2B4C6F", margin: barMargin, padding: barPad);
        var btnLogsDir = WpfUi.CreateButton(InstallerCore.T(lang, "打开日志目录", "Logs Folder"), accentBg: "#2B4C6F", margin: barMargin, padding: barPad);
        var btnClearCache = WpfUi.CreateButton(InstallerCore.T(lang, "清理缓存", "Clear Cache"), margin: barMargin, padding: barPad);
        var btnDryRun = WpfUi.CreateButton(InstallerCore.T(lang, "启动预检", "Pre-Launch Check"), margin: barMargin, padding: barPad);
        var btnUninstall = WpfUi.CreateButton(InstallerCore.T(lang, "卸载", "Uninstall"), accentBg: "#5A2A2A", margin: barMargin, padding: barPad);
        btnFeedbackDir.Click += (_, _) => InstallerCore.OpenUserFeedbackFolder(root);
        btnLogsDir.Click += (_, _) => InstallerCore.OpenLogsFolder(root);

        btnLaunch.Click += (_, _) =>
        {
            try
            {
                (selected, savedLang) = InstallerCore.LoadConfig(configPath, manifest);
                LaunchOffline(root, payloadRoot, manifest, selected, savedLang, lang, tbGameDir.Text.Trim(), false, lateMsg =>
                {
                    try
                    {
                        win.Dispatcher.BeginInvoke(() =>
                        {
                            txtStatus.Text = lateMsg;
                            txtStatus.Foreground = Brushes.LightSalmon;
                            MessageBox.Show(win, lateMsg, "WitcherGuide", MessageBoxButton.OK, MessageBoxImage.Warning);
                        });
                    }
                    catch { }
                });
                txtStatus.Text = InstallerCore.T(lang, "已启动离线向导与游戏进程（EAC 已禁用）。", "Launched offline game & guide processes (EAC disabled).");
                txtStatus.Foreground = Brushes.LightGreen;
            }
            catch (Exception ex)
            {
                txtStatus.Text = ex.Message;
                txtStatus.Foreground = Brushes.LightSalmon;
                MessageBox.Show(win, ex.Message, "WitcherGuide", MessageBoxButton.OK, MessageBoxImage.Warning);
            }
        };

        btnSettings.Click += (_, _) =>
        {
            var settingsExe = Path.Combine(root, "WitcherGuide-Settings.exe");
            if (!File.Exists(settingsExe))
            {
                MessageBox.Show(win, InstallerCore.T(lang, "未找到 WitcherGuide-Settings.exe", "WitcherGuide-Settings.exe not found"), "WitcherGuide", MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
            var p = Process.Start(new ProcessStartInfo(settingsExe) { WorkingDirectory = root, UseShellExecute = false });
            p?.WaitForExit();
            RefreshSelectionSummary();
        };

        btnClearCache.Click += (_, _) =>
        {
            var removed = InstallerCore.ClearCaches(root, payloadRoot);
            txtStatus.Text = removed.Count == 0
                ? InstallerCore.T(lang, "当前无需清理，缓存目录为空。", "Caches are already clean.")
                : InstallerCore.T(lang, $"已清理 {removed.Count} 项缓存。", $"Cleared {removed.Count} cache item(s).");
            txtStatus.Foreground = Brushes.LightGreen;
        };

        btnDryRun.Click += (_, _) =>
        {
            try
            {
                (selected, savedLang) = InstallerCore.LoadConfig(configPath, manifest);
                var (gd, sha, ver, ok) = ValidateGameDir(manifest, lang, tbGameDir.Text.Trim(), false);
                InstallerCore.SaveConfigAndProfile(root, payloadRoot, manifest, selected, savedLang);
                txtStatus.Text = InstallerCore.T(lang, $"预检通过：版本 {ver}，游戏目录 {gd}", $"Pre-check OK: Build {ver}, GameDir {gd}");
                txtStatus.Foreground = Brushes.LightGreen;
            }
            catch (Exception ex)
            {
                txtStatus.Text = ex.Message;
                txtStatus.Foreground = Brushes.LightSalmon;
            }
        };

        btnUninstall.Click += (_, _) =>
        {
            var uninst = Path.Combine(root, "Uninstall-WitcherGuide.exe");
            if (File.Exists(uninst))
            {
                Process.Start(new ProcessStartInfo(uninst) { WorkingDirectory = root, UseShellExecute = false });
                win.Close();
            }
        };

        body.Children.Add(txtStatus);

        bottomBar.Children.Add(btnDryRun);
        bottomBar.Children.Add(btnClearCache);
        bottomBar.Children.Add(btnFeedbackDir);
        bottomBar.Children.Add(btnLogsDir);
        bottomBar.Children.Add(btnSettings);
        bottomBar.Children.Add(btnUninstall);
        bottomBar.Children.Add(btnLaunch);
        return win;
    }
}
