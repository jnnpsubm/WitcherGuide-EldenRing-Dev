using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace WitcherGuide.Installer;

internal static class Program
{
    private static bool HasFlag(string[] args, string flag) =>
        args.Any(a => string.Equals(a, flag, StringComparison.OrdinalIgnoreCase));

    [STAThread]
    private static int Main(string[] args)
    {
        var pureGuide = HasFlag(args, "--pure-guide");
        var headlessVerify = HasFlag(args, "--headless-verify");
        var profileOnly = HasFlag(args, "--profile-only");
        var clearCache = HasFlag(args, "--clear-cache");
        var isCli = pureGuide || headlessVerify || profileOnly || clearCache;
        if (isCli) InstallerCore.EnsureCliConsole();

        try
        {
            var root = InstallerCore.ResolveInstallRoot();
            var payloadRoot = InstallerCore.ResolvePayloadRoot(root);
            var manifestPath = Path.Combine(root, "manifest", "features-and-mods.json");
            var configPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG")
                ?? Path.Combine(root, "user-config.json");
            var manifest = InstallerCore.LoadManifest(manifestPath);
            var (selected, savedLang) = InstallerCore.LoadConfig(configPath, manifest);
            var lang = InstallerCore.DetectLanguage(root, args);

            if (clearCache)
            {
                var cleared = InstallerCore.ClearCaches(root, payloadRoot);
                Console.WriteLine($"CLEAR_CACHE_OK count={cleared.Count}");
                return 0;
            }
            if (pureGuide)
            {
                var pure = InstallerCore.GetPureGuideSelection(manifest);
                var profilePath = InstallerCore.SaveConfigAndProfile(root, payloadRoot, manifest, pure, savedLang);
                Console.WriteLine($"PURE_GUIDE_OK profile={profilePath}");
                return 0;
            }
            if (profileOnly)
            {
                InstallerCore.SaveConfigAndProfile(root, payloadRoot, manifest, selected, savedLang, profileOnly: true);
                return 0;
            }
            if (headlessVerify)
            {
                var profilePath = InstallerCore.SaveConfigAndProfile(root, payloadRoot, manifest, selected, savedLang);
                var (readBack, _) = InstallerCore.LoadConfig(configPath, manifest);
                foreach (var kv in selected)
                {
                    if (readBack[kv.Key] != kv.Value)
                        throw new InvalidDataException($"Config readback mismatch ({kv.Key})");
                }
                Console.WriteLine($"HEADLESS_VERIFY_OK lang={lang} items={manifest.Items.Count} profile={profilePath}");
                return 0;
            }

            var app = new Application();
            app.Run(BuildWindow(root, payloadRoot, configPath, manifest, selected, savedLang, lang));
            return 0;
        }
        catch (Exception ex)
        {
            if (isCli)
            {
                Console.Error.WriteLine(ex.Message);
                return 1;
            }
            MessageBox.Show(ex.Message, "WitcherGuide Settings", MessageBoxButton.OK, MessageBoxImage.Error);
            return 1;
        }
    }

    private static Window BuildWindow(
        string root, string payloadRoot, string configPath,
        FeatureManifest manifest, Dictionary<string, bool> selected, string savedLang, string lang)
    {
        var win = WpfUi.CreateWindow(
            InstallerCore.T(lang, "女巫的指引（WitcherGuide）— 向导功能设置", "WitcherGuide — Guide Features Settings"),
            880, 740, lang, minWidth: 780, minHeight: 600);

        var dock = new DockPanel { Margin = new Thickness(16) };
        win.Content = dock;

        var header = new StackPanel();
        DockPanel.SetDock(header, Dock.Top);
        header.Children.Add(WpfUi.CreateHeaderTitle(InstallerCore.T(lang, "女巫的指引（WitcherGuide）— 向导核心功能设置", "WitcherGuide — Core Guide Features Configuration")));
        header.Children.Add(WpfUi.CreateSubText(InstallerCore.T(lang, "作者：鱼店音乐人（Floundering Musician）", "Author: Floundering Musician"), "#B8C7D9", 11.5));
        header.Children.Add(WpfUi.CreateSubText(InstallerCore.GetLaunchNotice(manifest, lang), "#FFA07A", 12));

        var presetBar = new WrapPanel { Margin = new Thickness(0, 4, 0, 10) };
        var btnDefaults = WpfUi.CreateButton(InstallerCore.T(lang, "恢复默认推荐配置", "Restore Recommended Defaults"), accentBg: "#2E6F40");
        var btnClearCache = WpfUi.CreateButton(InstallerCore.T(lang, "清理缓存", "Clear Cache"));
        var btnFeedbackDir = WpfUi.CreateButton(InstallerCore.T(lang, "打开用户反馈目录 (user-feedback)", "Open Feedback Folder (user-feedback)"), accentBg: "#2B4C6F");
        var btnLogsDir = WpfUi.CreateButton(InstallerCore.T(lang, "打开日志目录", "Logs Folder"), accentBg: "#2B4C6F");
        btnFeedbackDir.Click += (_, _) => InstallerCore.OpenUserFeedbackFolder(root);
        btnLogsDir.Click += (_, _) => InstallerCore.OpenLogsFolder(root);
        presetBar.Children.Add(btnDefaults);
        presetBar.Children.Add(btnClearCache);
        presetBar.Children.Add(btnFeedbackDir);
        presetBar.Children.Add(btnLogsDir);
        header.Children.Add(presetBar);
        dock.Children.Add(header);

        var bottom = new DockPanel { Margin = new Thickness(0, 10, 0, 0) };
        DockPanel.SetDock(bottom, Dock.Bottom);
        var langStack = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
        langStack.Children.Add(new TextBlock { Text = InstallerCore.T(lang, "语言：", "Language: "), VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 6, 0) });
        var cmbLang = new ComboBox { Width = 160 };
        cmbLang.Items.Add(new ComboBoxItem { Content = InstallerCore.T(lang, "跟随系统 (Auto)", "Auto (OS UI)"), Tag = "auto" });
        cmbLang.Items.Add(new ComboBoxItem { Content = "简体中文 (zh)", Tag = "zh" });
        cmbLang.Items.Add(new ComboBoxItem { Content = "English (en)", Tag = "en" });
        cmbLang.SelectedIndex = savedLang == "zh" ? 1 : savedLang == "en" ? 2 : 0;
        langStack.Children.Add(cmbLang);
        DockPanel.SetDock(langStack, Dock.Left);
        bottom.Children.Add(langStack);

        var btnPanel = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
        var btnSave = WpfUi.CreateButton(InstallerCore.T(lang, "保存配置并生成开关文件", "Save & Apply"), primary: true);
        var btnCancel = WpfUi.CreateButton(InstallerCore.T(lang, "取消", "Cancel"), margin: new Thickness(0));
        btnPanel.Children.Add(btnSave);
        btnPanel.Children.Add(btnCancel);
        bottom.Children.Add(btnPanel);
        dock.Children.Add(bottom);

        var listStack = new StackPanel();
        var scroll = new ScrollViewer { Content = listStack, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        dock.Children.Add(scroll);

        var checks = new Dictionary<string, CheckBox>(StringComparer.Ordinal);
        foreach (var cat in manifest.Categories.Where(c => c.Id == "guide_core"))
        {
            var catTitle = lang == "en" && !string.IsNullOrWhiteSpace(cat.TitleEn) ? cat.TitleEn! : cat.Title;
            listStack.Children.Add(new TextBlock
            {
                Text = catTitle,
                FontSize = 15,
                FontWeight = FontWeights.Bold,
                Foreground = Brushes.LightSkyBlue,
                Margin = new Thickness(0, 10, 0, 6)
            });

            foreach (var item in manifest.Items.Where(i => i.Category == "guide_core"))
            {
                var itemName = lang == "en" && !string.IsNullOrWhiteSpace(item.NameEn) ? item.NameEn! : item.Name;
                var origin = lang == "en" && !string.IsNullOrWhiteSpace(item.OriginEn) ? item.OriginEn! : item.Origin;
                var mods = lang == "en" && !string.IsNullOrWhiteSpace(item.ModificationsEn) ? item.ModificationsEn! : item.Modifications;

                var cardStack = new StackPanel();
                var cb = new CheckBox
                {
                    Content = itemName + (item.Required ? InstallerCore.T(lang, "（核心必需）", " (Required)") : ""),
                    IsChecked = selected.GetValueOrDefault(item.Id),
                    IsEnabled = !item.Required,
                    Foreground = Brushes.White,
                    FontSize = 14,
                    FontWeight = FontWeights.SemiBold
                };
                checks[item.Id] = cb;
                cardStack.Children.Add(cb);

                var metaPrefix = InstallerCore.T(lang, "功能说明：", "Details: ");
                var originPrefix = InstallerCore.T(lang, "组件归属：", "Component: ");
                cardStack.Children.Add(new TextBlock
                {
                    Text = $"{originPrefix}{origin}",
                    Foreground = Brushes.LightGray,
                    FontSize = 11.5,
                    TextWrapping = TextWrapping.Wrap,
                    Margin = new Thickness(24, 3, 0, 0)
                });
                cardStack.Children.Add(new TextBlock
                {
                    Text = $"{metaPrefix}{mods}",
                    Foreground = WpfUi.Hex("#B8D4E8"),
                    FontSize = 11.5,
                    TextWrapping = TextWrapping.Wrap,
                    Margin = new Thickness(24, 2, 0, 0)
                });

                listStack.Children.Add(WpfUi.CreateCard(cardStack, margin: new Thickness(0, 0, 0, 7)));
            }
        }

        listStack.Children.Add(new TextBlock
        {
            Text = InstallerCore.T(lang, "收集过滤（跳过部分收集）— 默认全收集，可按需跳过", "Collection Filter — All Enabled by Default"),
            FontSize = 15,
            FontWeight = FontWeights.Bold,
            Foreground = Brushes.LightGreen,
            Margin = new Thickness(0, 12, 0, 6)
        });
        listStack.Children.Add(new TextBlock
        {
            Text = InstallerCore.T(lang, "主线剧情/关键NPC、圣杯瓶种子/露滴与铃珠/制作笔记自动受保护不可跳过。", "Main questlines, Sacred Growth seeds/tears & Bell Bearings/Cookbooks are always protected."),
            Foreground = Brushes.LightGray,
            FontSize = 11.5,
            Margin = new Thickness(0, 0, 0, 6)
        });
        var disabledCats = InstallerCore.LoadDisabledCollectionCategories(root, payloadRoot);
        var catChecks = new Dictionary<string, CheckBox>(StringComparer.OrdinalIgnoreCase);
        var catFilterPanel = new StackPanel();
        foreach (var (cid, czh, cen) in InstallerCore.SkippableCollectionCategories)
        {
            var cb = new CheckBox
            {
                Content = InstallerCore.T(lang, $"跳过：{czh}", $"Skip: {cen}"),
                IsChecked = disabledCats.Contains(cid),
                Foreground = Brushes.White,
                FontSize = 12.5,
                Margin = new Thickness(4, 2, 0, 2)
            };
            catChecks[cid] = cb;
            catFilterPanel.Children.Add(cb);
        }
        listStack.Children.Add(WpfUi.CreateCard(catFilterPanel, margin: new Thickness(0, 0, 0, 10)));

        // Read-only notice card: Author's local mods reference (not included)
        var (modsTitle, modsDisclaimer, modLines) = InstallerCore.GetAuthorLocalModsNotice(manifest, lang);
        listStack.Children.Add(new TextBlock
        {
            Text = modsTitle,
            FontSize = 15,
            FontWeight = FontWeights.Bold,
            Foreground = Brushes.Khaki,
            Margin = new Thickness(0, 8, 0, 6)
        });
        var noticeStack = new StackPanel();
        noticeStack.Children.Add(new TextBlock
        {
            Text = modsDisclaimer,
            Foreground = Brushes.LightGray,
            FontSize = 11.5,
            TextWrapping = TextWrapping.Wrap,
            Margin = new Thickness(0, 0, 0, 6)
        });
        if (modLines.Count > 0)
        {
            noticeStack.Children.Add(new TextBlock
            {
                Text = string.Join("\r\n", modLines),
                Foreground = WpfUi.Hex("#B8D4E8"),
                FontSize = 11.5,
                TextWrapping = TextWrapping.Wrap
            });
        }
        listStack.Children.Add(WpfUi.CreateCard(noticeStack, borderHex: "#5E5338", bgHex: "#222A33", margin: new Thickness(0, 0, 0, 10)));

        void SyncDeps()
        {
            if (checks.TryGetValue("offline_nav_planner", out var nav) && checks.TryGetValue("ernav_experimental", out var er))
            {
                if (nav.IsChecked != true) { er.IsChecked = false; er.IsEnabled = false; }
                else er.IsEnabled = true;
            }
        }
        if (checks.TryGetValue("offline_nav_planner", out var navCb))
        {
            navCb.Checked += (_, _) => SyncDeps();
            navCb.Unchecked += (_, _) => SyncDeps();
        }
        SyncDeps();

        void ApplyPreset(Dictionary<string, bool> preset)
        {
            foreach (var item in manifest.Items)
            {
                if (checks.TryGetValue(item.Id, out var cb))
                    cb.IsChecked = preset.GetValueOrDefault(item.Id);
            }
            SyncDeps();
        }

        btnDefaults.Click += (_, _) => ApplyPreset(InstallerCore.GetPureGuideSelection(manifest));
        btnClearCache.Click += (_, _) =>
        {
            var cleared = InstallerCore.ClearCaches(root, payloadRoot);
            MessageBox.Show(win, InstallerCore.T(lang, $"已清理 {cleared.Count} 项缓存。", $"Cleared {cleared.Count} cache item(s)."),
                "WitcherGuide", MessageBoxButton.OK, MessageBoxImage.Information);
        };
        btnCancel.Click += (_, _) => win.Close();
        btnSave.Click += (_, _) =>
        {
            var outSel = new Dictionary<string, bool>(StringComparer.Ordinal);
            foreach (var item in manifest.Items.Where(i => i.Category == "guide_core"))
                outSel[item.Id] = item.Required || (checks.TryGetValue(item.Id, out var cb) && cb.IsChecked == true);
            var outLang = (cmbLang.SelectedItem as ComboBoxItem)?.Tag as string ?? "auto";
            InstallerCore.SaveConfigAndProfile(root, payloadRoot, manifest, outSel, outLang);
            InstallerCore.SaveDisabledCollectionCategories(
                root, payloadRoot,
                catChecks.Where(kv => kv.Value.IsChecked == true).Select(kv => kv.Key));
            MessageBox.Show(win, InstallerCore.T(lang, "配置已保存并写入运行配置。", "Settings saved and runtime profile updated."),
                "WitcherGuide", MessageBoxButton.OK, MessageBoxImage.Information);
            win.Close();
        };

        return win;
    }
}
