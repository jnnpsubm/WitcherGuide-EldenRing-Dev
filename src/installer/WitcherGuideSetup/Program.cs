using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Threading.Tasks;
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
        var silent = HasFlag(args, "--silent");
        if (silent) InstallerCore.EnsureCliConsole();

        try
        {
            var lang = InstallerCore.DetectLanguage(null, args);
            var sourcePath = ResolvePayloadSource(GetArg(args, "--source"));

            if (silent)
            {
                var targetDir = GetArg(args, "--dir") ?? @"C:\Games\WitcherGuide";
                var noShortcuts = HasFlag(args, "--no-shortcuts");
                var gameDir = GetArg(args, "--game-dir") ?? InstallerCore.FindEldenRingGameDir();
                var copied = InstallFromSource(sourcePath, targetDir, selectedOverride: null, gameDir, lang, !noShortcuts, null);
                Console.WriteLine($"SETUP_INSTALL_OK dir={Path.GetFullPath(targetDir)} files={copied} pureGuide=True");
                return 0;
            }

            var app = new Application();
            app.Run(BuildWizardWindow(sourcePath, lang, args));
            return 0;
        }
        catch (Exception ex)
        {
            if (silent)
            {
                Console.Error.WriteLine(ex.Message);
                return 1;
            }
            MessageBox.Show(ex.Message, "WitcherGuide Setup", MessageBoxButton.OK, MessageBoxImage.Error);
            return 1;
        }
    }

    private static bool TryGetEmbeddedPayload(out string exePath, out long offset, out long length)
    {
        exePath = Environment.ProcessPath ?? Process.GetCurrentProcess().MainModule?.FileName ?? "";
        offset = 0;
        length = 0;
        if (string.IsNullOrWhiteSpace(exePath) || !File.Exists(exePath)) return false;
        using var fs = new FileStream(exePath, FileMode.Open, FileAccess.Read, FileShare.Read);
        if (fs.Length < 24) return false;
        fs.Seek(-24, SeekOrigin.End);
        Span<byte> buf = stackalloc byte[24];
        if (fs.Read(buf) != 24) return false;
        var magic = System.Text.Encoding.ASCII.GetString(buf[..8]);
        if (magic != "WGLITE01") return false;
        offset = BitConverter.ToInt64(buf.Slice(8, 8));
        length = BitConverter.ToInt64(buf.Slice(16, 8));
        return offset > 0 && length > 0 && offset + length <= fs.Length - 24;
    }

    private sealed class SubStream : Stream
    {
        private readonly Stream _inner;
        private readonly long _baseOffset;
        private readonly long _length;
        private long _pos;
        public SubStream(Stream inner, long baseOffset, long length) { _inner = inner; _baseOffset = baseOffset; _length = length; _inner.Seek(_baseOffset, SeekOrigin.Begin); }
        public override bool CanRead => true;
        public override bool CanSeek => true;
        public override bool CanWrite => false;
        public override long Length => _length;
        public override long Position { get => _pos; set => Seek(value, SeekOrigin.Begin); }
        public override void Flush() { }
        public override int Read(byte[] buffer, int offset, int count)
        {
            var rem = _length - _pos;
            if (rem <= 0) return 0;
            var toRead = (int)Math.Min(count, rem);
            _inner.Seek(_baseOffset + _pos, SeekOrigin.Begin);
            var n = _inner.Read(buffer, offset, toRead);
            _pos += n;
            return n;
        }
        public override long Seek(long offset, SeekOrigin origin)
        {
            var target = origin switch
            {
                SeekOrigin.Begin => offset,
                SeekOrigin.Current => _pos + offset,
                SeekOrigin.End => _length + offset,
                _ => throw new ArgumentOutOfRangeException(nameof(origin))
            };
            if (target < 0 || target > _length) throw new ArgumentOutOfRangeException(nameof(offset));
            _pos = target;
            return _pos;
        }
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        protected override void Dispose(bool disposing) { if (disposing) _inner.Dispose(); base.Dispose(disposing); }
    }

    private const string EmbeddedSourceSentinel = "::EMBEDDED_WGLITE01::";

    private static ZipArchive OpenPayloadZip(string sourcePath)
    {
        if (sourcePath == EmbeddedSourceSentinel && TryGetEmbeddedPayload(out var exePath, out var off, out var len))
        {
            var fs = new FileStream(exePath, FileMode.Open, FileAccess.Read, FileShare.Read);
            return new ZipArchive(new SubStream(fs, off, len), ZipArchiveMode.Read);
        }
        return ZipFile.OpenRead(sourcePath);
    }

    private static string ResolvePayloadSource(string? explicitSource)
    {
        if (!string.IsNullOrWhiteSpace(explicitSource))
        {
            var full = Path.GetFullPath(explicitSource);
            if (Directory.Exists(full) || File.Exists(full)) return full;
            throw new FileNotFoundException($"Setup payload source not found: {full}");
        }

        if (TryGetEmbeddedPayload(out _, out _, out _))
            return EmbeddedSourceSentinel;

        var exeDir = Path.GetFullPath(AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
        foreach (var candidate in new[]
        {
            Path.Combine(exeDir, "payload"),
            Path.Combine(exeDir, "WitcherGuide-Payload.zip"),
            Path.Combine(exeDir, "WitcherGuide-PureGuide.zip"),
        })
        {
            if (Directory.Exists(candidate) && File.Exists(Path.Combine(candidate, "manifest", "features-and-mods.json")))
                return candidate;
            if (File.Exists(candidate))
                return candidate;
        }
        var packages=Directory.GetFiles(exeDir,"WitcherGuide-EldenRing-PureGuide-*.zip");
        if (packages.Length==1) return packages[0];
        if (packages.Length>1) throw new InvalidDataException("Several portable packages found; choose one with --source.");
        foreach (var candidate in new[] {Path.Combine(exeDir,"..","..","dist"),Path.Combine(exeDir,"..","..","..","dist")})
            if(File.Exists(Path.Combine(candidate,"manifest","features-and-mods.json")))return Path.GetFullPath(candidate);
        throw new FileNotFoundException("Could not find WitcherGuide installer payload (payload/ folder, WitcherGuide-Payload.zip, or dist/).");
    }

    private static FeatureManifest LoadManifestFromSource(string sourcePath)
    {
        if (sourcePath != EmbeddedSourceSentinel && Directory.Exists(sourcePath))
        {
            var p = Path.Combine(sourcePath, "manifest", "features-and-mods.json");
            return InstallerCore.LoadManifest(p);
        }
        using var zip = OpenPayloadZip(sourcePath);
        var entry = zip.GetEntry("manifest/features-and-mods.json")
            ?? throw new FileNotFoundException("manifest/features-and-mods.json not found inside payload archive.");
        using var stream = entry.Open();
        using var reader = new StreamReader(stream);
        return System.Text.Json.JsonSerializer.Deserialize<FeatureManifest>(reader.ReadToEnd())
            ?? throw new InvalidDataException("Invalid manifest in payload zip.");
    }

    private static int InstallFromSource(
        string sourcePath,
        string targetDir,
        Dictionary<string, bool>? selectedOverride,
        string? gameDir,
        string lang,
        bool createShortcuts,
        Action<int, int, string>? onProgress)
    {
        targetDir = Path.GetFullPath(targetDir);
        var manifest = LoadManifestFromSource(sourcePath);
        if (manifest.Categories.Count != 1 || manifest.Categories[0].Id != "guide_core" ||
            manifest.Items.Count == 0 || manifest.Items.Any(item => item.Category != "guide_core"))
            throw new InvalidDataException("This installer requires a current core-only WitcherGuide payload.");

        var local = sourcePath != EmbeddedSourceSentinel && Directory.Exists(sourcePath);
        using var archive = local ? null : OpenPayloadZip(sourcePath);
        var entries = archive?.Entries.Where(e => !string.IsNullOrEmpty(e.Name))
            .ToDictionary(e => e.FullName.Replace('\\', '/'), StringComparer.OrdinalIgnoreCase);
        Stream Open(string name) => local
            ? File.OpenRead(InstallerCore.InsideRoot(sourcePath, name))
            : (entries!.GetValueOrDefault(name) ?? throw new InvalidDataException("Missing payload member: " + name)).Open();
        using var receiptStream = Open("release-meta.json");
        using var reader = new StreamReader(receiptStream);
        var receiptJson = reader.ReadToEnd();
        var hashes = InstallerCore.ReadReceipt(receiptJson);
        foreach (var name in new[] { "WitcherGuide.exe", "WitcherGuide-Settings.exe", "Uninstall-WitcherGuide.exe",
                                     "manifest/features-and-mods.json", "GuideRuntime.ps1", "Launch-WitcherGuide.ps1" })
            if (!hashes.ContainsKey(name))
                throw new InvalidDataException("Incomplete portable payload: " + name);

        var receiptPath = InstallerCore.InsideRoot(targetDir, "release-meta.json");
        var cfgPath = InstallerCore.InsideRoot(targetDir, "user-config.json");
        var profilePath=InstallerCore.InsideRoot(targetDir, "runtime/witcherguide.me3");
        if (File.Exists(profilePath) && File.ReadLines(profilePath).FirstOrDefault()?.StartsWith("# Auto-generated by WitcherGuide",StringComparison.Ordinal)!=true)
            throw new IOException("Existing loader profile has local changes. Choose a separate installation folder.");
        Directory.CreateDirectory(targetDir);
        var lockPath = InstallerCore.InsideRoot(targetDir, ".witcherguide-setup.lock");
        using var installLock = new FileStream(lockPath, FileMode.CreateNew, FileAccess.Write, FileShare.None, 1, FileOptions.DeleteOnClose);
        var old = File.Exists(receiptPath)
            ? InstallerCore.ReadReceipt(File.ReadAllText(receiptPath))
            : new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        var pending = new List<(string Name,string Dest)>();
        foreach (var (name, expected) in hashes)
        {
            if (name.StartsWith("mods/", StringComparison.OrdinalIgnoreCase) &&
                !name.StartsWith("mods/me3-0.13.0/", StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Unexpected bundled mod: " + name);
            if (name.Equals("user-config.json",StringComparison.OrdinalIgnoreCase) ||
                name.Equals("release-meta.json",StringComparison.OrdinalIgnoreCase) ||
                name.StartsWith("runtime/",StringComparison.OrdinalIgnoreCase) && name != "runtime/cache/.keep")
                throw new InvalidDataException("Unexpected runtime state in package: " + name);
            var dest = InstallerCore.InsideRoot(targetDir,name);
            if (InstallerCore.Matches(dest,expected)) continue;
            if (File.Exists(dest) && (!old.TryGetValue(name,out var previous) || !InstallerCore.Matches(dest,previous)))
                throw new IOException("Existing file has local changes. Choose a new installation folder: " + dest);
            pending.Add((name,dest));
        }

        // Verify each member before replacement. Repeat installs can resume after interruption.
        int copiedCount = 0;
        foreach (var (name,dest) in pending)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
            var tmp = dest + ".wg-" + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using(var src=Open(name))
                using(var dst=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                    src.CopyTo(dst);
                if (!InstallerCore.Matches(tmp,hashes[name]))
                    throw new InvalidDataException("Payload hash mismatch: " + name);
                InstallerCore.InsideRoot(targetDir,name);
                if (File.Exists(dest) && (!old.TryGetValue(name,out var previous) || !InstallerCore.Matches(dest,previous)))
                    throw new IOException("File changed during installation: "+dest);
                File.Move(tmp,dest,overwrite:true);
            }
            finally { if(File.Exists(tmp)) File.Delete(tmp); }
            copiedCount++;
            if (copiedCount % 64 == 0 || copiedCount == pending.Count)
                onProgress?.Invoke(copiedCount,pending.Count,name);
        }
        // Remove stale *previously installed* files only when their old bytes are still present.
        foreach (var (name,expected) in old)
            if (!hashes.ContainsKey(name) && !name.Equals("user-config.json",StringComparison.OrdinalIgnoreCase))
            {
                var obsolete=InstallerCore.InsideRoot(targetDir,name);
                if (InstallerCore.Matches(obsolete,expected)) File.Delete(obsolete);
            }
        var receiptTmp=receiptPath+"."+Guid.NewGuid().ToString("N")+".tmp";
        File.WriteAllText(receiptTmp,receiptJson,InstallerCore.Utf8NoBom);
        File.Move(receiptTmp,receiptPath,overwrite:true);
        var existingConfig=File.Exists(cfgPath);
        var selected=existingConfig ? InstallerCore.LoadConfig(cfgPath,manifest) : (InstallerCore.GetPureGuideSelection(manifest),lang);
        var selection=selectedOverride ?? selected.Item1;
        InstallerCore.SaveConfigAndProfile(targetDir,targetDir,manifest,selection,selected.Item2,
                                           profileOnly:existingConfig && selectedOverride==null);
        InstallerCore.EnsureUserFeedbackFolder(targetDir);

        if (createShortcuts)
        {
            var desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            var launcherExe = Path.Combine(targetDir, "WitcherGuide.exe");
            var settingsExe = Path.Combine(targetDir, "WitcherGuide-Settings.exe");
            if (File.Exists(launcherExe))
            {
                InstallerCore.CreateShortcut(
                    Path.Combine(desktop, InstallerCore.T(lang, "女巫的指引.lnk", "WitcherGuide.lnk")),
                    launcherExe, targetDir,
                    InstallerCore.T(lang, "女巫的指引 — 《艾尔登法环》离线攻略向导（不开启反作弊系统）", "WitcherGuide — ELDEN RING Offline Guide (Anti-Cheat Disabled)"));
            }
            if (File.Exists(settingsExe))
            {
                InstallerCore.CreateShortcut(
                    Path.Combine(desktop, InstallerCore.T(lang, "女巫的指引设置.lnk", "WitcherGuide Settings.lnk")),
                    settingsExe, targetDir,
                    InstallerCore.T(lang, "女巫的指引核心功能设置", "WitcherGuide Core Features Settings"));
            }
        }

        return copiedCount;
    }

    private static Window BuildWizardWindow(string sourcePath, string initialLang, string[] args)
    {
        var lang = initialLang;
        var manifest = LoadManifestFromSource(sourcePath);
        var selection = InstallerCore.GetPureGuideSelection(manifest);

        var win = WpfUi.CreateWindow(
            InstallerCore.T(lang, "女巫的指引（WitcherGuide）— 安装向导", "WitcherGuide — Setup Wizard"),
            860, 740, lang, minWidth: 780, minHeight: 620);

        var dock = new DockPanel { Margin = new Thickness(18) };
        win.Content = dock;

        var top = new StackPanel();
        DockPanel.SetDock(top, Dock.Top);
        var titleTb = WpfUi.CreateHeaderTitle(InstallerCore.T(lang, "女巫的指引（WitcherGuide）安装向导", "WitcherGuide Setup Wizard"));
        var authorTb = WpfUi.CreateSubText(InstallerCore.T(lang, "作者：鱼店音乐人（Floundering Musician）", "Author: Floundering Musician"), "#B8C7D9", 11.5);
        var subTb = WpfUi.CreateSubText(
            InstallerCore.T(lang, "纯净向导安装（不含其他 Mod）· 必须使用本向导创建的快捷方式启动（不开启反作弊系统 EAC）",
                "Core Guide Setup (Zero Other Mods) · Must launch via WitcherGuide shortcut (Anti-Cheat / EAC disabled)"),
            "#FFA07A", 12);
        top.Children.Add(titleTb);
        top.Children.Add(authorTb);
        top.Children.Add(subTb);
        dock.Children.Add(top);

        var bottom = new DockPanel { Margin = new Thickness(0, 12, 0, 0) };
        DockPanel.SetDock(bottom, Dock.Bottom);
        var btnInstall = WpfUi.CreateButton(InstallerCore.T(lang, "开始安装", "Install"), primary: true);
        var btnResetDefaults = WpfUi.CreateButton(InstallerCore.T(lang, "恢复默认配置", "Reset Defaults"), accentBg: "#2B3A4A");
        var btnClose = WpfUi.CreateButton(InstallerCore.T(lang, "退出", "Cancel"), margin: new Thickness(0));
        var btnPanel = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
        btnPanel.Children.Add(btnResetDefaults);
        btnPanel.Children.Add(btnInstall);
        btnPanel.Children.Add(btnClose);
        bottom.Children.Add(btnPanel);
        dock.Children.Add(bottom);

        var body = new StackPanel();
        dock.Children.Add(new ScrollViewer { Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });

        // Prominent launch & no-EAC notice card
        var launchNoticeCard = new StackPanel();
        launchNoticeCard.Children.Add(new TextBlock
        {
            Text = InstallerCore.T(lang, "启动方式与反作弊说明（必读）", "Launch Requirement & Anti-Cheat Notice (Important)"),
            FontSize = 14,
            FontWeight = FontWeights.Bold,
            Foreground = Brushes.LightSalmon,
            Margin = new Thickness(0, 0, 0, 4)
        });
        launchNoticeCard.Children.Add(new TextBlock
        {
            Text = InstallerCore.GetLaunchNotice(manifest, lang),
            Foreground = Brushes.White,
            FontSize = 12,
            TextWrapping = TextWrapping.Wrap
        });
        body.Children.Add(WpfUi.CreateCard(launchNoticeCard, borderHex: "#8C4A3A", bgHex: "#2A1F20"));

        // Install directory picker
        var dirGrid = new Grid();
        dirGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        dirGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        var tbDir = new TextBox
        {
            Text = @"C:\Games\WitcherGuide",
            Background = WpfUi.Hex("#121921"),
            Foreground = Brushes.White,
            BorderBrush = WpfUi.Hex("#4B647D"),
            Padding = new Thickness(6, 5, 6, 5),
            Margin = new Thickness(0, 0, 8, 0)
        };
        var btnDir = WpfUi.CreateButton(InstallerCore.T(lang, "浏览...", "Browse..."), margin: new Thickness(0));
        btnDir.Click += (_, _) =>
        {
            var picked = WpfUi.PickFolder(InstallerCore.T(lang, "选择安装目录", "Select Installation Folder"), tbDir.Text);
            if (!string.IsNullOrEmpty(picked)) tbDir.Text = picked;
        };
        Grid.SetColumn(tbDir, 0);
        Grid.SetColumn(btnDir, 1);
        dirGrid.Children.Add(tbDir);
        dirGrid.Children.Add(btnDir);

        var dirCard = new StackPanel();
        dirCard.Children.Add(new TextBlock { Text = InstallerCore.T(lang, "安装路径", "Install Location"), FontWeight = FontWeights.Bold, Margin = new Thickness(0, 0, 0, 6) });
        dirCard.Children.Add(dirGrid);
        body.Children.Add(WpfUi.CreateCard(dirCard));

        // Steam Elden Ring auto detection
        var gameDir = InstallerCore.FindEldenRingGameDir();
        var tbGame = new TextBox
        {
            Text = gameDir ?? "",
            Background = WpfUi.Hex("#121921"),
            Foreground = Brushes.White,
            BorderBrush = WpfUi.Hex("#4B647D"),
            Padding = new Thickness(6, 5, 6, 5),
            Margin = new Thickness(0, 0, 8, 0)
        };
        var gameGrid = new Grid();
        gameGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        gameGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        var btnGame = WpfUi.CreateButton(InstallerCore.T(lang, "浏览...", "Browse..."), margin: new Thickness(0));
        btnGame.Click += (_, _) =>
        {
            var picked = WpfUi.PickFolder(InstallerCore.T(lang, "选择 ELDEN RING\\Game 目录", "Select ELDEN RING\\Game folder"), tbGame.Text);
            if (!string.IsNullOrEmpty(picked)) tbGame.Text = picked;
        };
        Grid.SetColumn(tbGame, 0);
        Grid.SetColumn(btnGame, 1);
        gameGrid.Children.Add(tbGame);
        gameGrid.Children.Add(btnGame);

        var gameCard = new StackPanel();
        gameCard.Children.Add(new TextBlock { Text = InstallerCore.T(lang, "Steam《艾尔登法环》目录（自动探测）", "Steam ELDEN RING Directory (Auto-Detected)"), FontWeight = FontWeights.Bold, Margin = new Thickness(0, 0, 0, 6) });
        gameCard.Children.Add(gameGrid);
        body.Children.Add(WpfUi.CreateCard(gameCard));

        // Core guide feature options only (zero other mods)
        var checks = new Dictionary<string, CheckBox>(StringComparer.Ordinal);
        foreach (var cat in manifest.Categories.Where(c => c.Id == "guide_core"))
        {
            var catPanel = new StackPanel();
            var title = lang == "en" && !string.IsNullOrWhiteSpace(cat.TitleEn) ? cat.TitleEn! : cat.Title;
            catPanel.Children.Add(new TextBlock { Text = title, FontSize = 14, FontWeight = FontWeights.Bold, Foreground = Brushes.LightSkyBlue, Margin = new Thickness(0, 0, 0, 6) });
            foreach (var item in manifest.Items.Where(i => i.Category == "guide_core"))
            {
                var itemName = lang == "en" && !string.IsNullOrWhiteSpace(item.NameEn) ? item.NameEn! : item.Name;
                var cb = new CheckBox
                {
                    Content = itemName + (item.Required ? InstallerCore.T(lang, "（核心必需）", " (Required)") : ""),
                    IsChecked = selection.GetValueOrDefault(item.Id),
                    IsEnabled = !item.Required,
                    Foreground = Brushes.White,
                    Margin = new Thickness(0, 2, 0, 2)
                };
                checks[item.Id] = cb;
                catPanel.Children.Add(cb);
            }
            body.Children.Add(WpfUi.CreateCard(catPanel));
        }

        // Read-only notice card: Author's local mods reference (not bundled)
        var (modsTitle, modsDisclaimer, modLines) = InstallerCore.GetAuthorLocalModsNotice(manifest, lang);
        var modsNoticePanel = new StackPanel();
        modsNoticePanel.Children.Add(new TextBlock
        {
            Text = modsTitle,
            FontSize = 14,
            FontWeight = FontWeights.Bold,
            Foreground = Brushes.Khaki,
            Margin = new Thickness(0, 0, 0, 4)
        });
        modsNoticePanel.Children.Add(new TextBlock
        {
            Text = modsDisclaimer,
            Foreground = Brushes.LightGray,
            FontSize = 12,
            TextWrapping = TextWrapping.Wrap,
            Margin = new Thickness(0, 0, 0, 6)
        });
        if (modLines.Count > 0)
        {
            modsNoticePanel.Children.Add(new TextBlock
            {
                Text = string.Join("\r\n", modLines),
                Foreground = WpfUi.Hex("#B8D4E8"),
                FontSize = 11.5,
                TextWrapping = TextWrapping.Wrap
            });
        }
        body.Children.Add(WpfUi.CreateCard(modsNoticePanel, borderHex: "#5E5338", bgHex: "#222A33"));

        var cbShortcut = new CheckBox
        {
            Content = InstallerCore.T(lang,
                "创建桌面快捷方式（推荐必选：使用本向导需通过此快捷方式启动，不开启反作弊系统）",
                "Create Desktop Shortcuts (Recommended: launch via this shortcut with Anti-Cheat disabled)"),
            IsChecked = true,
            Foreground = Brushes.White,
            Margin = new Thickness(2, 4, 2, 8)
        };
        body.Children.Add(cbShortcut);

        var prog = new ProgressBar { Height = 18, Minimum = 0, Maximum = 100, Value = 0, Margin = new Thickness(0, 4, 0, 4) };
        var lblProg = new TextBlock { Text = InstallerCore.T(lang, "准备安装。", "Ready to install."), Foreground = Brushes.LightGray, FontSize = 12 };
        body.Children.Add(prog);
        body.Children.Add(lblProg);

        btnResetDefaults.Click += (_, _) =>
        {
            var pure = InstallerCore.GetPureGuideSelection(manifest);
            foreach (var item in manifest.Items)
                if (checks.TryGetValue(item.Id, out var cb)) cb.IsChecked = pure[item.Id];
        };
        btnClose.Click += (_, _) => win.Close();

        btnInstall.Click += async (_, _) =>
        {
            btnInstall.IsEnabled = false;
            btnResetDefaults.IsEnabled = false;
            var dst = tbDir.Text.Trim();
            var gd = tbGame.Text.Trim();
            var mkShortcuts = cbShortcut.IsChecked == true;
            var sel = new Dictionary<string, bool>(StringComparer.Ordinal);
            foreach (var item in manifest.Items.Where(i => i.Category == "guide_core"))
                sel[item.Id] = item.Required || (checks.TryGetValue(item.Id, out var cb) && cb.IsChecked == true);

            try
            {
                var count = await Task.Run(() => InstallFromSource(sourcePath, dst, sel, gd, lang, mkShortcuts, (cur, tot, rel) =>
                {
                    win.Dispatcher.Invoke(() =>
                    {
                        prog.Value = (double)cur / tot * 100.0;
                        lblProg.Text = $"{cur}/{tot}  {rel}";
                    });
                }));
                prog.Value = 100;
                lblProg.Text = InstallerCore.T(lang, $"安装完成：共写入 {count} 个文件。", $"Installation complete: {count} files installed.");
                lblProg.Foreground = Brushes.LightGreen;
                var launchNow = MessageBox.Show(win,
                    InstallerCore.T(lang,
                        $"安装完成（{dst}）！\n\n提示：使用本向导时请务必通过桌面快捷方式「女巫的指引」（或安装目录内的 WitcherGuide.exe）启动游戏，我们的启动不开启反作弊系统（EAC）。\n\n是否立即打开女巫的指引？",
                        $"Installation complete ({dst})!\n\nReminder: Always launch the game via the Desktop shortcut 'WitcherGuide' (or WitcherGuide.exe in the install folder); our launcher runs without Easy Anti-Cheat (EAC).\n\nLaunch WitcherGuide now?"),
                    "WitcherGuide Setup", MessageBoxButton.YesNo, MessageBoxImage.Information);
                if (launchNow == MessageBoxResult.Yes)
                {
                    var launcher = Path.Combine(dst, "WitcherGuide.exe");
                    if (File.Exists(launcher))
                        Process.Start(new ProcessStartInfo(launcher) { WorkingDirectory = dst, UseShellExecute = false });
                }
                win.Close();
            }
            catch (Exception ex)
            {
                lblProg.Text = ex.Message;
                lblProg.Foreground = Brushes.LightSalmon;
                MessageBox.Show(win, ex.Message, "WitcherGuide Setup", MessageBoxButton.OK, MessageBoxImage.Error);
                btnInstall.IsEnabled = true;
                btnResetDefaults.IsEnabled = true;
            }
        };

        return win;
    }
}
