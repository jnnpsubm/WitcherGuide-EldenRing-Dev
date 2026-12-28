using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Windows.Media;
using Microsoft.Win32;

namespace GuideTestHud;

/// <summary>
/// First-class bilingual (zh-CN / en-US) localization engine shared by both the dev HUD
/// and portable/installed HUD.
/// - Automatically detects Elden Ring's Steam language from appmanifest_1245620.acf
///   ("UserConfig" -> "language", falling back to "MountedConfig") so launching the game
///   in English automatically switches the guide to English (Ticket 20261203-100146-57fbef15).
/// - Supports live non-destructive ZH <-> EN switching without mutating GuideLibrary.
/// </summary>
static class UiI18n
{
    public static bool InSelfTest { get; set; }

    private static string _language = "zh";
    private static bool _initialized;
    private static string? _lastDetectedGameLang;

    public static string Language
    {
        get
        {
            if (!_initialized) Initialize(Hud.Root);
            return _language;
        }
    }

    public static bool IsEnglish => !InSelfTest && Language == "en";

    public static string FontName => IsEnglish ? "Segoe UI" : "Microsoft YaHei UI";

    public static FontFamily Font => new(FontName);

    public static string T(string zh, string en) => IsEnglish ? en : zh;

    [DllImport("kernel32.dll")]
    private static extern ushort GetUserDefaultUILanguage();

    internal static string? NormalizeLang(string? value)
    {
        if (string.IsNullOrWhiteSpace(value)) return null;
        var norm = value.Trim().ToLowerInvariant();
        if (norm is "zh" or "schinese" or "tchinese" || norm.StartsWith("zh-", StringComparison.Ordinal)) return "zh";
        if (norm is "en" or "english" || norm.StartsWith("en-", StringComparison.Ordinal)) return "en";
        return null;
    }

    internal static string? MapSteamGameLanguage(string? steamLang)
    {
        if (string.IsNullOrWhiteSpace(steamLang)) return null;
        var norm = steamLang.Trim().ToLowerInvariant();
        if (norm is "schinese" or "tchinese" or "zh" or "zh-cn" or "zh-tw" or "chinese") return "zh";
        // Any non-Chinese game language (english, japanese, french, german, spanish, korean, etc.)
        // maps to our English localization pack.
        if (Regex.IsMatch(norm, @"^[a-z][a-z0-9_-]{1,24}$")) return "en";
        return null;
    }

    /// <summary>
    /// Parse Steam's appmanifest_1245620.acf text, prioritizing "UserConfig" -> "language"
    /// over "MountedConfig" -> "language".
    /// </summary>
    internal static string? ParseAppManifestLanguage(string acfText)
    {
        if (string.IsNullOrWhiteSpace(acfText)) return null;
        static string? ExtractSectionLanguage(string text, string section)
        {
            var m = Regex.Match(text, $"\"{Regex.Escape(section)}\"\\s*\\{{([^{{}}]*)\\}}", RegexOptions.IgnoreCase | RegexOptions.Singleline);
            if (!m.Success) return null;
            var lm = Regex.Match(m.Groups[1].Value, "\"language\"\\s+\"([^\"]+)\"", RegexOptions.IgnoreCase);
            return lm.Success ? lm.Groups[1].Value.Trim() : null;
        }
        var userLang = ExtractSectionLanguage(acfText, "UserConfig");
        if (!string.IsNullOrWhiteSpace(userLang))
            return MapSteamGameLanguage(userLang);
        var mountedLang = ExtractSectionLanguage(acfText, "MountedConfig");
        if (!string.IsNullOrWhiteSpace(mountedLang))
            return MapSteamGameLanguage(mountedLang);
        var anyLang = Regex.Match(acfText, "\"language\"\\s+\"([^\"]+)\"", RegexOptions.IgnoreCase);
        return anyLang.Success ? MapSteamGameLanguage(anyLang.Groups[1].Value.Trim()) : null;
    }

    private static IEnumerable<string> CandidateAppManifestPaths(string? explicitGameExeOrDir = null)
    {
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var outPaths = new List<string>();
        void AddSteamApps(string? steamAppsDir)
        {
            if (string.IsNullOrWhiteSpace(steamAppsDir)) return;
            try
            {
                var p = Path.GetFullPath(Path.Combine(steamAppsDir, "appmanifest_1245620.acf"));
                if (seen.Add(p)) outPaths.Add(p);
            }
            catch { }
        }
        void AddFromGamePath(string? path)
        {
            if (string.IsNullOrWhiteSpace(path)) return;
            try
            {
                var dir = File.Exists(path) ? Path.GetDirectoryName(path) : path;
                for (var cur = dir; !string.IsNullOrWhiteSpace(cur); cur = Path.GetDirectoryName(cur))
                {
                    if (string.Equals(Path.GetFileName(cur), "steamapps", StringComparison.OrdinalIgnoreCase))
                    {
                        AddSteamApps(cur);
                        break;
                    }
                }
            }
            catch { }
        }

        AddFromGamePath(explicitGameExeOrDir);
        AddFromGamePath(Environment.GetEnvironmentVariable("ELDEN_RING_GAME_DIR"));

        // Running eldenring.exe process path (highest accuracy when game is running)
        try
        {
            using var game = KnownBuilds.FirstLiveGame();
            var exePath = game?.MainModule?.FileName;
            AddFromGamePath(exePath);
        }
        catch { }

        // Steam registry + libraryfolders.vdf
        var steamRoots = new List<string>();
        try
        {
            if (Registry.GetValue(@"HKEY_CURRENT_USER\Software\Valve\Steam", "SteamPath", null) is string s1 && !string.IsNullOrWhiteSpace(s1))
                steamRoots.Add(s1.Replace('/', '\\'));
            if (Registry.GetValue(@"HKEY_LOCAL_MACHINE\SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath", null) is string s2 && !string.IsNullOrWhiteSpace(s2))
                steamRoots.Add(s2.Replace('/', '\\'));
            if (Registry.GetValue(@"HKEY_LOCAL_MACHINE\SOFTWARE\Valve\Steam", "InstallPath", null) is string s3 && !string.IsNullOrWhiteSpace(s3))
                steamRoots.Add(s3.Replace('/', '\\'));
        }
        catch { }
        steamRoots.Add(@"C:\Program Files (x86)\Steam");
        steamRoots.Add(@"C:\Program Files\Steam");

        foreach (var sr in steamRoots.Distinct(StringComparer.OrdinalIgnoreCase))
        {
            var sa = Path.Combine(sr, "steamapps");
            AddSteamApps(sa);
            var vdf = Path.Combine(sa, "libraryfolders.vdf");
            if (File.Exists(vdf))
            {
                try
                {
                    var text = File.ReadAllText(vdf);
                    foreach (Match m in Regex.Matches(text, "\"path\"\\s+\"([^\"]+)\"", RegexOptions.IgnoreCase))
                    {
                        var lib = m.Groups[1].Value.Replace(@"\\", @"\");
                        AddSteamApps(Path.Combine(lib, "steamapps"));
                    }
                }
                catch { }
            }
        }
        return outPaths;
    }

    public static string? DetectSteamGameLanguage(string? explicitGameExeOrDir = null)
    {
        foreach (var acf in CandidateAppManifestPaths(explicitGameExeOrDir))
        {
            try
            {
                if (!File.Exists(acf)) continue;
                var parsed = ParseAppManifestLanguage(File.ReadAllText(acf));
                if (parsed != null) return parsed;
            }
            catch { }
        }
        return null;
    }

    private sealed record SavedLangState(string? lang, bool manual, string? lastGameLang);

    private static SavedLangState? ReadSavedState(string root)
    {
        try
        {
            var p = Path.Combine(root, "ui-language.json");
            if (!File.Exists(p)) return null;
            using var d = JsonDocument.Parse(File.ReadAllText(p));
            var r = d.RootElement;
            var lang = r.TryGetProperty("lang", out var lEl) && lEl.ValueKind == JsonValueKind.String ? NormalizeLang(lEl.GetString()) : null;
            var manual = r.TryGetProperty("manual", out var mEl) && mEl.ValueKind == JsonValueKind.True;
            var lastGame = r.TryGetProperty("lastGameLang", out var gEl) && gEl.ValueKind == JsonValueKind.String ? NormalizeLang(gEl.GetString()) : null;
            return new SavedLangState(lang, manual, lastGame);
        }
        catch { return null; }
    }

    private static void WriteSavedState(string root, string lang, bool manual, string? lastGameLang)
    {
        try
        {
            var p = Path.Combine(root, "ui-language.json");
            var payload = new { lang, manual, lastGameLang, updatedAt = DateTimeOffset.UtcNow };
            File.WriteAllText(p, JsonSerializer.Serialize(payload));
        }
        catch { }
    }

    private static string? ReadPortableUserConfigLang(string root)
    {
        try
        {
            var cfgPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG")
                ?? Path.Combine(root, "..", "user-config.json");
            if (!File.Exists(cfgPath)) return null;
            using var doc = JsonDocument.Parse(File.ReadAllText(cfgPath));
            if (doc.RootElement.TryGetProperty("language", out var langEl) && langEl.ValueKind == JsonValueKind.String)
                return NormalizeLang(langEl.GetString());
        }
        catch { }
        return null;
    }

    private static string DetectOsLanguage()
    {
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

    public static void Initialize(string? root = null, string? explicitGameExeOrDir = null)
    {
        var r = root ?? Hud.Root;
        _initialized = true;

        var envLang = NormalizeLang(Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG"));
        var cfgLang = ReadPortableUserConfigLang(r);
        var saved = ReadSavedState(r);
        var gameLang = DetectSteamGameLanguage(explicitGameExeOrDir);
        _lastDetectedGameLang = gameLang;

        if (envLang != null)
        {
            _language = envLang;
            return;
        }
        if (cfgLang != null)
        {
            _language = cfgLang;
            return;
        }
        if (gameLang != null)
        {
            // Follow Elden Ring's active Steam language automatically whenever:
            // - no manual override exists, OR
            // - the game language changed since the last recorded game language.
            var gameChanged = saved?.lastGameLang == null || !string.Equals(saved.lastGameLang, gameLang, StringComparison.Ordinal);
            if (saved == null || !saved.manual || gameChanged)
            {
                _language = gameLang;
                WriteSavedState(r, gameLang, manual: false, lastGameLang: gameLang);
                return;
            }
            if (saved.lang != null)
            {
                _language = saved.lang;
                return;
            }
        }
        if (saved?.lang != null)
        {
            _language = saved.lang;
            return;
        }
        _language = DetectOsLanguage();
    }

    /// <summary>
    /// Re-check the running game's Steam language (e.g. when attaching to eldenring.exe).
    /// Returns true if the active HUD language changed and UI should refresh.
    /// </summary>
    public static bool SyncWithRunningGame(string? root = null, string? explicitGameExeOrDir = null)
    {
        if (InSelfTest) return false;
        var r = root ?? Hud.Root;
        if (NormalizeLang(Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG")) != null) return false;
        if (ReadPortableUserConfigLang(r) != null) return false;
        var gameLang = DetectSteamGameLanguage(explicitGameExeOrDir);
        if (gameLang == null) return false;

        var saved = ReadSavedState(r);
        var prevGameLang = saved?.lastGameLang ?? _lastDetectedGameLang;
        _lastDetectedGameLang = gameLang;

        // If user manually overrode language for THIS same game language, respect it.
        if (saved is { manual: true } && string.Equals(prevGameLang, gameLang, StringComparison.Ordinal))
            return false;

        var changed = !string.Equals(_language, gameLang, StringComparison.Ordinal);
        _language = gameLang;
        if (changed || saved == null || !string.Equals(saved.lastGameLang, gameLang, StringComparison.Ordinal))
            WriteSavedState(r, gameLang, manual: false, lastGameLang: gameLang);
        return changed;
    }

    public static void SetManualLanguage(bool english, string? root = null, string? explicitGameExeOrDir = null)
    {
        var r = root ?? Hud.Root;
        var lang = english ? "en" : "zh";
        _initialized = true;
        _language = lang;
        var gameLang = _lastDetectedGameLang ?? DetectSteamGameLanguage(explicitGameExeOrDir);
        _lastDetectedGameLang = gameLang;
        WriteSavedState(r, lang, manual: true, lastGameLang: gameLang);
    }

    internal static void ResetForTests()
    {
        _initialized = false;
        _language = "zh";
        _lastDetectedGameLang = null;
    }

    // ---- en.json bundle & non-destructive lookup helpers ----

    sealed record EnGuide(string title, string ending, string collection, string description);
    sealed record EnChoiceOption(string title, string summary);
    sealed record EnChoice(string title, string warning, Dictionary<string, EnChoiceOption> options);
    sealed record EnModule(string title, string coverageNote);
    sealed record EnStep(string title, string instruction, string? collectionVisitTitle = null);
    sealed record EnErnavRegion(string title, string group, string scopeNote);
    sealed record EnErnavRegions(Dictionary<string, string> mapTitles, Dictionary<string, EnErnavRegion> regions, Dictionary<string, string>? regionTitlesByZh = null);
    sealed record EnTextEntry(string instruction);
    sealed record EnBossDetail(string title, string area, string[] strategy, string limitations);
    sealed record EnSafetyPolicy(string title, string warning);
    sealed record EnBundle(
        int schemaVersion,
        string language,
        Dictionary<string, EnGuide> guides,
        Dictionary<string, EnChoice> choices,
        Dictionary<string, EnModule> modules,
        Dictionary<string, EnStep> steps,
        EnErnavRegions ernavRegions,
        Dictionary<string, string> graces,
        Dictionary<string, EnTextEntry> travelHandoffs,
        Dictionary<string, EnTextEntry> doorOperations,
        Dictionary<string, EnBossDetail>? bossDetails = null,
        Dictionary<string, EnSafetyPolicy>? safetyPolicies = null,
        Dictionary<string, string>? mapPoints = null,
        Dictionary<string, string>? equipment = null);

    private static readonly Lazy<EnBundle?> bundle = new(() => LoadBundle(Hud.Root));

    private static EnBundle? LoadBundle(string root)
    {
        foreach (var path in new[]
        {
            Path.Combine(root, "data/i18n/en.json"),
            Path.Combine(root, "../../../../releases/witcherguide-elden-ring/manifest/i18n/en.json"),
        })
        {
            try
            {
                var full = Path.GetFullPath(path);
                if (!File.Exists(full)) continue;
                return JsonSerializer.Deserialize<EnBundle>(File.ReadAllText(full));
            }
            catch { }
        }
        return null;
    }

    internal static readonly Regex CjkRegex = new(@"[\u4e00-\u9fff]", RegexOptions.Compiled);

    public static string GuideTitle(GuideProfile g) =>
        IsEnglish && bundle.Value?.guides.TryGetValue(g.id, out var eg) == true && !string.IsNullOrWhiteSpace(eg.title) ? eg.title : g.title;

    public static string GuideDescription(GuideProfile g) =>
        IsEnglish && bundle.Value?.guides.TryGetValue(g.id, out var eg) == true && !string.IsNullOrWhiteSpace(eg.description) ? eg.description : g.description;

    public static string ModuleTitle(GuideModule m) =>
        IsEnglish && bundle.Value?.modules.TryGetValue(m.id, out var em) == true && !string.IsNullOrWhiteSpace(em.title) ? em.title : m.title;

    public static string ModuleCoverageNote(GuideModule m) =>
        IsEnglish && bundle.Value?.modules.TryGetValue(m.id, out var em) == true && !string.IsNullOrWhiteSpace(em.coverageNote) ? em.coverageNote : m.coverageNote;

    public static string StepTitle(GuideStep s) =>
        IsEnglish && bundle.Value?.steps.TryGetValue(s.id, out var es) == true && !string.IsNullOrWhiteSpace(es.title) ? es.title : s.title;

    public static string StepTitleById(string stepId, string fallbackZh) =>
        IsEnglish && bundle.Value?.steps.TryGetValue(stepId, out var es) == true && !string.IsNullOrWhiteSpace(es.title) ? es.title : fallbackZh;

    public static string StepInstruction(GuideStep s)
    {
        if (IsEnglish && bundle.Value?.steps.TryGetValue(s.id, out var es) == true && !string.IsNullOrWhiteSpace(es.instruction))
            return es.instruction;
        return CompactGuideText.Instruction(s);
    }

    public static string StepFullInstruction(GuideStep s)
    {
        if (IsEnglish && bundle.Value?.steps.TryGetValue(s.id, out var es) == true && !string.IsNullOrWhiteSpace(es.instruction))
            return es.instruction;
        return s.plan?.instruction ?? s.title;
    }

    public static string StepVisitTitle(GuideStep s)
    {
        if (IsEnglish && bundle.Value?.steps.TryGetValue(s.id, out var es) == true && !string.IsNullOrWhiteSpace(es.collectionVisitTitle))
            return es.collectionVisitTitle!;
        return s.collectionVisitTitle ?? StepTitle(s);
    }

    public static string ChoiceTitle(GuideChoice c) =>
        IsEnglish && bundle.Value?.choices.TryGetValue(c.id, out var ec) == true && !string.IsNullOrWhiteSpace(ec.title) ? ec.title : c.title;

    public static string ChoiceWarning(GuideChoice c) =>
        IsEnglish && bundle.Value?.choices.TryGetValue(c.id, out var ec) == true && !string.IsNullOrWhiteSpace(ec.warning) ? ec.warning : c.warning;

    public static (string title, string summary) ChoiceOptionText(GuideChoice c, ChoiceOption o)
    {
        if (IsEnglish && bundle.Value?.choices.TryGetValue(c.id, out var ec) == true && ec.options.TryGetValue(o.id, out var eo))
            return (string.IsNullOrWhiteSpace(eo.title) ? o.title : eo.title, string.IsNullOrWhiteSpace(eo.summary) ? o.summary : eo.summary);
        return (o.title, o.summary);
    }

    public static string GraceName(string flag, string fallbackZh)
    {
        if (!IsEnglish) return fallbackZh;
        var b = bundle.Value;
        if (b != null && b.graces.TryGetValue(flag, out var en) && !string.IsNullOrWhiteSpace(en))
            return en;
        return fallbackZh;
    }

    public static string EquipmentName(string? zhName)
    {
        if (string.IsNullOrWhiteSpace(zhName) || !IsEnglish) return zhName ?? "";
        var b = bundle.Value;
        if (b?.equipment != null && b.equipment.TryGetValue(zhName.Trim(), out var en) && !string.IsNullOrWhiteSpace(en))
            return en;
        return zhName;
    }

    public static string RegionTitle(string? zhTitle)
    {
        if (string.IsNullOrWhiteSpace(zhTitle) || !IsEnglish) return zhTitle ?? "";
        var b = bundle.Value;
        if (b?.ernavRegions.regionTitlesByZh != null
            && b.ernavRegions.regionTitlesByZh.TryGetValue(zhTitle, out var en))
            return en;
        return CjkRegex.IsMatch(zhTitle) ? "ERNav Region" : zhTitle;
    }

    public static string MapPointTitle(GuideMapPoint p)
    {
        if (!IsEnglish) return p.title;
        var b = bundle.Value;
        if (b == null) return p.title;
        if (b.graces.TryGetValue(p.flag, out var graceEn) && p.kind is "navigation" or "grace")
            return p.title.StartsWith("最近赐福：", StringComparison.Ordinal) ? "Nearest Grace: " + graceEn : graceEn;
        if (b.mapPoints != null && b.mapPoints.TryGetValue(p.stepId, out var ptEn) && !string.IsNullOrWhiteSpace(ptEn))
            return ptEn;
        if (b.steps.TryGetValue(p.stepId, out var stEn))
            return stEn.title;
        return p.title;
    }

    private static readonly Dictionary<string, string> DamageNamesEn = new(StringComparer.Ordinal)
    {
        ["物理"] = "Physical",
        ["斩击"] = "Slash",
        ["打击"] = "Strike",
        ["突刺"] = "Pierce",
        ["魔力"] = "Magic",
        ["火"] = "Fire",
        ["雷"] = "Lightning",
        ["圣"] = "Holy",
    };

    private static readonly Dictionary<string, string> StatusNamesEn = new(StringComparer.Ordinal)
    {
        ["中毒"] = "Poison",
        ["猩红腐败"] = "Scarlet Rot",
        ["出血"] = "Blood Loss",
        ["冻伤"] = "Frostbite",
        ["催眠"] = "Sleep",
        ["发狂"] = "Madness",
        ["骤死"] = "Death Blight",
        ["免疫"] = "Immune",
        ["可积累"] = "Susceptible",
        ["耐受"] = "Resistant",
    };

    public static string TranslateDamageName(string zh) => IsEnglish && DamageNamesEn.TryGetValue(zh, out var en) ? en : zh;
    public static string TranslateStatusToken(string zh) => IsEnglish && StatusNamesEn.TryGetValue(zh, out var en) ? en : zh;

    public static BossDetail TranslateBossDetail(BossDetail boss)
    {
        if (!IsEnglish) return boss;
        var b = bundle.Value;
        var eb = b?.bossDetails?.GetValueOrDefault(boss.stepId);
        var variants = boss.variants.Select(v => v with
        {
            damage = v.damage.Select(d => d with { name = TranslateDamageName(d.name) }).ToArray(),
            statuses = v.statuses.Select(s => s with
            {
                name = TranslateStatusToken(s.name),
                state = TranslateStatusToken(s.state)
            }).ToArray()
        }).ToArray();
        return boss with
        {
            title = eb?.title ?? boss.title,
            area = eb?.area ?? boss.area,
            strategy = eb?.strategy ?? boss.strategy,
            limitations = eb?.limitations ?? boss.limitations,
            variants = variants
        };
    }

    public static (string title, string warning) TranslateSafetyPolicy(string? id, string zhTitle, string zhWarning)
    {
        if (!IsEnglish) return (zhTitle, zhWarning);
        var b = bundle.Value;
        if (b?.safetyPolicies != null)
        {
            if (id != null && b.safetyPolicies.TryGetValue(id, out var byId))
                return (byId.title, byId.warning);
            if (b.safetyPolicies.TryGetValue(zhTitle, out var byTitle))
                return (byTitle.title, byTitle.warning);
        }
        return (zhTitle, zhWarning);
    }

    public static string? TranslateTravelHint(string? zhHint, string? graceFlag, string? graceName)
    {
        if (string.IsNullOrWhiteSpace(zhHint) || !IsEnglish) return zhHint;
        if (!CjkRegex.IsMatch(zhHint)) return zhHint;
        if (!string.IsNullOrWhiteSpace(graceFlag))
        {
            var enGrace = GraceName(graceFlag, graceName ?? "");
            if (!string.IsNullOrWhiteSpace(enGrace) && !CjkRegex.IsMatch(enGrace))
                return $"Fast travel via the map to the '{enGrace}' Site of Grace, then follow ground guidance.";
        }
        return "Fast travel to the recommended Site of Grace on the map, then follow ground guidance.";
    }

    public static string? TranslateOperationHint(string? zhOp)
    {
        if (string.IsNullOrWhiteSpace(zhOp) || !IsEnglish) return zhOp;
        if (!CjkRegex.IsMatch(zhOp)) return zhOp;
        var b = bundle.Value;
        if (b != null)
        {
            foreach (var kv in b.doorOperations)
            {
                if (zhOp.Contains(kv.Key, StringComparison.Ordinal))
                    return kv.Value.instruction;
            }
        }
        if (zhOp.Contains("门", StringComparison.Ordinal) || zhOp.Contains("拉杆", StringComparison.Ordinal))
            return "Open the door or pull the lever along the route, then continue toward your objective.";
        if (zhOp.Contains("梯", StringComparison.Ordinal))
            return "Use the ladder along the route.";
        if (zhOp.Contains("电梯", StringComparison.Ordinal) || zhOp.Contains("升降机", StringComparison.Ordinal))
            return "Take the lift along the route.";
        if (zhOp.Contains("气流", StringComparison.Ordinal))
            return "Mount Torrent and use the Spiritspring jump.";
        if (zhOp.Contains("托雷特", StringComparison.Ordinal) || zhOp.Contains("骑马", StringComparison.Ordinal))
            return "Mount Torrent and jump at the marker toward the indicated platform.";
        return "Follow the ground guidance along the route.";
    }

    private static readonly Regex DistanceMetersRegex = new(@"距目的地\s*([0-9]+(?:\.[0-9]+)?)\s*米", RegexOptions.Compiled);
    private static readonly Regex SecondsRegex = new(@"([0-9]+(?:\.[0-9]+)?)\s*秒", RegexOptions.Compiled);

    private static readonly Dictionary<string, string> ExactRouteHintsEn = new(StringComparer.Ordinal)
    {
        ["按连续橙线前进；本段待实走验收。"] = "Follow the orange route markers (pending field verification).",
        ["正在计算本地通路；跨区域首次加载可能较慢，目标保持不变。"] = "Computing offline route; initial regional load may take a moment.",
        ["已到视频确认的末段所在高度；沿可见石沿或落脚面完成拾取，不返回已走过的入口。此末段缺少精确导航网格，暂不绘制猜测路线。"] = "At destination elevation; collect along visible ledges (terminal mesh pending).",
        ["绕后通路暂未连通；保留高处平台入口，不改走正门弩炮火线。"] = "Flank path not yet connected; hold upper platform entrance.",
        ["本地寻路失败，已记录诊断；重复失败会暂停重试，移动位置或目标变化后重新计算。"] = "Local pathfinding failed; retries automatically when position or goal changes.",
        ["本次寻路达到时间上限，已保留缓存与诊断并停止重复计算；换目标或移动到另一处后重新接入。"] = "Pathfinding timed out; recalculates when moving or switching target.",
        ["当前位置或目标不在已提取的可行走网格上；通路数据待补齐，不将位置吸附到另一楼层。"] = "Start or target lies outside the extracted walkable mesh.",
        ["徒步回返通路尚未连通，保留回返目标；不要求传送或休息，不绘制跨墙捷径。"] = "Walk-back route disconnected; holding return objective without teleporting.",
        ["本地通路缺少已定义的连接，当前路线暂停。跳跃、下跳等必须登记起点、落点和方向；不会按距离猜测穿墙路线。"] = "No verified local traversal link yet; route paused.",
        ["当前目标的跨区通路尚未登记；升降机、传送或入口连接需核对，暂不显示路线。"] = "Cross-region transition link pending verification.",
        ["气流候选路线：骑马跳跃并朝落点调整，先观察落脚平台；此类跳跃尚未逐点实测。"] = "Spiritspring jump route candidate; ride Torrent and aim for the landing ledge.",
        ["沿已确认通路徒步回到本次访问入口；抵达附近后接续收集，无需休息或传送。"] = "Follow confirmed path back to visit entrance; no rest or warp needed.",
        ["按攻略入口和较少暴露的本地通路前进；敌人可能巡逻或重生，不能把箭头当作安全保证。"] = "Follow local route from guide entrance; watch for patrolling enemies.",
        ["沿当前换层通路继续；电梯段乘坐平台，梯子段爬梯。"] = "Continue along vertical transition (ride lift or climb ladder).",
        ["本地路线尚未连通，保留目标等待补齐，不切换到另一套实时寻路。"] = "Local route incomplete; holding objective.",
        ["正在修复前方通路，保留已确认的前段；暂不切换方向。"] = "Repairing blocked segment ahead; holding confirmed prefix.",
        ["先回断崖赐福一侧，再沿楼梯与木台上行；不从低处直连上层物品。"] = "Return toward the Cliffside grace, then climb the stairs and wooden platforms.",
        ["先到侧道遗迹石旁的上层残墙入口；后段攀爬仍待实测。不要下到鹰所在低地。"] = "Head to the upper broken wall near the side ruin stone; avoid dropping below.",
        ["按攻略路线沿连续橙线前进；本段待实走验收，动作请结合当前攻略提示。"] = "Follow orange guide markers and refer to the step instruction.",
        ["橙色为待实测候选。上行标记只表示断墙两端，中间落脚点需确认；不是一次高跳。"] = "Orange markers indicate candidate ledges; confirm footing before jumping.",
        ["跳跃中保留原路线，落稳后继续导航。"] = "Holding route during jump; guidance resumes on landing.",
        ["正在核对下落后的通路，确认前不显示跨越悬空段的箭头。"] = "Verifying landing exit path...",
        ["先从台阶外侧下到木制平台，再沿下层木道前往火油脂；不要沿上层绕行。"] = "Drop outside the steps onto the wooden platform and follow the lower catwalk.",
        ["战斗中隐藏导航，脱战后自动恢复。"] = "Navigation hidden in combat; resumes when clear.",
        ["已到特殊通路入口：按当前步骤使用传送门、触碰角骸或骑马借气流登高；抵达对应区域后自动指引物品。"] = "At special access point (waygate / horned remains / spiritspring).",
        ["电梯接驳：在机关旁呼叫电梯，平台到站停稳后乘坐；跨区后自动继续导航。"] = "Lift transition: call or ride the lift to continue.",
        ["已到出入口衔接点：完成进出门操作后，箭头将接续当前目标。"] = "At dungeon entrance/exit: pass through to resume navigation.",
        ["已到目标附近：按当前步骤拾取、交谈或激活赐福。"] = "Near objective: collect item, talk, or activate grace.",
        ["小箭头仅为已核对的通路前段，尚未确认通到目标，继续搜索中。"] = "Showing verified route prefix while searching remaining segments.",
        ["前方局部通路受阻，已保留完整路线并重算；请留意门、机关和临时障碍。"] = "Route obstructed ahead; recalculating around doors or obstacles.",
        ["沿箭头前往目标：本地地图网格规划，近处地形实时校验。"] = "Follow ground arrows to target (offline mesh + live check).",
        ["沿连续箭头前往当前第一个目标。"] = "Follow ground arrows toward your current objective.",
        ["正在根据已加载地形规划完整通路；连通目标后显示箭头，前方变化会自动重算。"] = "Planning full path from loaded terrain...",
        ["尚未找到可核对的通路；不要按目标方向直接跳崖。"] = "No verified walking path yet; avoid blind cliff drops.",
        ["本段访问路线待核对：保留收集目标与入口说明，暂不绘制猜测通路。"] = "Visit path pending verification; follow step instructions.",
        ["当前箭头终点是上层残墙入口检查点，不是锻造石拾取点。后续上墙路线尚在核对；抵达这里不会完成物品目标。"] = "Current arrow ends at the upper broken wall checkpoint, not the Smithing Stone pickup. The climb route is pending verification; arriving here will not complete the step.",
        ["实时检测：目标敌人已击杀，掉落物光球在另一位置，已自动重指导航至地面掉落物。"] = "Live tracking: Target enemy defeated; loot orb detected elsewhere. Route redirected to the dropped item.",
        ["实时检测：目标敌人已击杀，当前附近未见掉落物光球；若尚未拾取，请就近坐赐福刷新重生。"] = "Live tracking: Target enemy defeated; no loot orb visible nearby. Rest at a Site of Grace to respawn if uncollected.",
        ["实时检测：已锁定目标敌人当前存活位置，击败后拾取掉落物。"] = "Live tracking: Locked onto the live enemy position. Defeat it to collect the drop.",
        ["正在读取门或机关实际状态，暂不指向未确认通路"] = "Reading live door/mechanism state; holding route until confirmed.",
        ["可选：与此处菈雅交谈并接受接引；进入大厅后点亮赐福。"] = "Optional: speak with Rya to accept Volcano Manor invitation, then light the grace.",
        ["等待上一项寻路请求退出"] = "Waiting for previous path request",
    };

    private static readonly Dictionary<string, string> RandomizerTierLabelsEn = new(StringComparer.Ordinal)
    {
        ["一至二周目（NG0–NG+1）· 自由随机与初阶奖励"] = "NG0–NG+1 · Free Randomizer & Entry Rewards",
        ["三周目（NG+2）· 初启惊喜与精炼起步"] = "NG+2 · Early Surprise & Refinement Start",
        ["四周目（NG+3）· 精炼提速与高阶成型"] = "NG+3 · Faster Refinement & Mid-High Scaling",
        ["五周目（NG+4）· 强力冲刺与古龙岩爆发"] = "NG+4 · Power Surge & Ancient Dragon Stones",
        ["六周目（NG+5）· 终局顶配与满精炼冲刺"] = "NG+5 · Endgame Loadout & Max Refinement Push",
        ["七至八周目+（NG+6+）· 全顶阶狂欢"] = "NG+6+ · Full Max-Tier Loot Pool",
    };

    public static string TranslateRandomizerTierLabel(string? zhLabel)
    {
        if (string.IsNullOrWhiteSpace(zhLabel) || !IsEnglish) return zhLabel ?? "";
        if (RandomizerTierLabelsEn.TryGetValue(zhLabel.Trim(), out var en)) return en;
        return CjkRegex.IsMatch(zhLabel) ? "Scaled Loot Tier" : zhLabel;
    }

    public static string TranslateRouteHint(string? zhHint)
    {
        if (string.IsNullOrWhiteSpace(zhHint) || !IsEnglish) return zhHint ?? "";
        var text = DistanceMetersRegex.Replace(zhHint, m => $"Distance to destination: {m.Groups[1].Value} m");
        text = SecondsRegex.Replace(text, "$1 s");
        if (ExactRouteHintsEn.TryGetValue(zhHint, out var exact))
            return exact;
        foreach (var kv in ExactRouteHintsEn)
        {
            if (text.Contains(kv.Key, StringComparison.Ordinal))
                text = text.Replace(kv.Key, kv.Value, StringComparison.Ordinal);
        }
        if (text.StartsWith("三维目标点尚待核对：", StringComparison.Ordinal))
            return "3D target coordinates pending verification; follow step description.";
        if (text.StartsWith("先完成开门／机关目标，确认开启后自动返回：", StringComparison.Ordinal))
            return "Complete the door/mechanism objective first; returns automatically to: " + text["先完成开门／机关目标，确认开启后自动返回：".Length..];
        if (text.StartsWith("先完成门或机关操作，确认后继续：", StringComparison.Ordinal))
            return "Complete the door/mechanism action first, then continue to: " + text["先完成门或机关操作，确认后继续：".Length..];
        if (text.StartsWith("此操作需要先完成：", StringComparison.Ordinal))
            return "Complete prerequisite first: " + text["此操作需要先完成：".Length..];
        if (text.StartsWith("实时检测：", StringComparison.Ordinal))
            return "Live tracking active.";
        if (!CjkRegex.IsMatch(text))
            return text;
        if (DistanceMetersRegex.IsMatch(zhHint))
        {
            var m = DistanceMetersRegex.Match(zhHint);
            return $"Distance to destination: {m.Groups[1].Value} m";
        }
        return TranslateOperationHint(text) ?? "Follow ground guidance.";
    }

    public static string TranslateDecisionMessage(string? zhMsg, string kind)
    {
        if (string.IsNullOrWhiteSpace(zhMsg) || !IsEnglish) return zhMsg ?? "";
        if (!CjkRegex.IsMatch(zhMsg)) return zhMsg;
        return kind switch
        {
            "waiting" => "Waiting for valid character snapshot...",
            "remote_world" => "In an invasion / summon world. Navigation and flag tracking are paused and will auto-resume when you return home.",
            "guide_complete" => "All chapters complete for this playthrough. Ready for New Game+!",
            "visit_return" => "Visit complete. Return to the visit entrance to resume.",
            "choice_pending" => "Select a story / ending branch below to continue.",
            "prerequisites_pending" => "Waiting for prerequisite steps to be completed.",
            "story_unavailable" => "This step is currently unavailable due to story progression.",
            "irreversible_pending" => "Review irreversible progression checks before continuing.",
            "visit_review_required" => "Upcoming visit sequence pending review.",
            "content_pending" => "Upcoming route segment pending verification.",
            _ => "Planned objectives in this section are complete.",
        };
    }

    public static int VerifyI18n(string dataRoot)
    {
        var libPath = Path.Combine(dataRoot, "data/guides/library.json");
        var enPath = Path.Combine(dataRoot, "data/i18n/en.json");
        if (!File.Exists(enPath))
            throw new FileNotFoundException("Missing en.json i18n pack", enPath);

        var lib = JsonSerializer.Deserialize<GuideLibrary>(File.ReadAllText(libPath))
            ?? throw new InvalidDataException("Empty library.json");
        var en = JsonSerializer.Deserialize<EnBundle>(File.ReadAllText(enPath))
            ?? throw new InvalidDataException("Empty en.json");

        if (en.schemaVersion != 1 || en.guides.Count == 0 || en.modules.Count == 0 || en.graces.Count == 0)
            throw new InvalidDataException("Incomplete en.json sections");

        var ready = lib.modules.SelectMany(m => m.steps).Where(s => s.status == "ready").ToArray();
        var translated = 0;
        foreach (var step in ready)
        {
            if (!en.steps.TryGetValue(step.id, out var es)) continue;
            if (!string.IsNullOrWhiteSpace(es.title)
                && !string.IsNullOrWhiteSpace(es.instruction)
                && !CjkRegex.IsMatch(es.title)
                && !CjkRegex.IsMatch(es.instruction))
                translated++;
        }

        var ratio = ready.Length > 0 ? (double)translated / ready.Length : 1.0;
        Console.WriteLine($"VERIFY_I18N ready={translated}/{ready.Length} ({ratio * 100:F2}%) guides={en.guides.Count} modules={en.modules.Count} graces={en.graces.Count} equipment={en.equipment?.Count ?? 0} handoffs={en.travelHandoffs.Count} doors={en.doorOperations.Count}");
        if (ratio <= 0.99)
            throw new InvalidDataException($"English i18n coverage below 99%: {ratio * 100:F2}%");
        Console.WriteLine("VERIFY_I18N_OK");
        return 0;
    }

    public static void Tests()
    {
        // 1. ACF parser: UserConfig language must override MountedConfig language
        const string sampleAcfEn = """
            "AppState"
            {
                "appid"     "1245620"
                "UserConfig"
                {
                    "language"      "english"
                }
                "MountedConfig"
                {
                    "language"      "schinese"
                }
            }
            """;
        if (ParseAppManifestLanguage(sampleAcfEn) != "en")
            throw new Exception("ACF UserConfig=english should resolve to en even when MountedConfig=schinese");

        const string sampleAcfZh = """
            "AppState"
            {
                "UserConfig"
                {
                    "language"      "schinese"
                }
            }
            """;
        if (ParseAppManifestLanguage(sampleAcfZh) != "zh")
            throw new Exception("ACF UserConfig=schinese should resolve to zh");

        const string sampleAcfFallback = """
            "AppState"
            {
                "UserConfig" { }
                "MountedConfig"
                {
                    "language"      "japanese"
                }
            }
            """;
        if (ParseAppManifestLanguage(sampleAcfFallback) != "en")
            throw new Exception("ACF fallback non-Chinese MountedConfig should resolve to en");

        // 2. Auto-follow game language change vs manual override within same game language
        var prevEnv = Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG");
        var prevCfg = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG");
        var prevSelf = InSelfTest;
        var tmp = Path.Combine(Path.GetTempPath(), "wg-i18n-test-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tmp);
        var fakeSteamApps = Path.Combine(tmp, "steamapps");
        var fakeGameDir = Path.Combine(fakeSteamApps, "common", "ELDEN RING", "Game");
        Directory.CreateDirectory(fakeGameDir);
        var acfPath = Path.Combine(fakeSteamApps, "appmanifest_1245620.acf");
        try
        {
            InSelfTest = false;
            Environment.SetEnvironmentVariable("WITCHERGUIDE_LANG", null);
            Environment.SetEnvironmentVariable("WITCHERGUIDE_CONFIG", Path.Combine(tmp, "no-user-config.json"));

            // Game starts in English -> HUD auto-switches to English
            File.WriteAllText(acfPath, sampleAcfEn);
            ResetForTests();
            Initialize(tmp, fakeGameDir);
            if (!IsEnglish) throw new Exception("HUD failed to auto-switch to English when game ACF is english");

            // User manually toggles to Chinese while game is still English -> stays Chinese on Sync
            SetManualLanguage(false, tmp, fakeGameDir);
            if (IsEnglish) throw new Exception("Manual toggle to ZH did not take effect");
            if (SyncWithRunningGame(tmp, fakeGameDir)) throw new Exception("Sync should respect manual ZH while game language unchanged");

            // Game changes to Chinese, then back to English -> HUD auto-follows back to English!
            File.WriteAllText(acfPath, sampleAcfZh);
            ResetForTests();
            Initialize(tmp, fakeGameDir);
            if (IsEnglish) throw new Exception("HUD failed to auto-follow game switch to Chinese");

            File.WriteAllText(acfPath, sampleAcfEn);
            if (!SyncWithRunningGame(tmp, fakeGameDir) || !IsEnglish)
                throw new Exception("HUD failed to auto-switch to English when game changed zh -> en");

            var enRemote = TranslateDecisionMessage("当前处于入侵/协助世界，已暂停导航与旗标判定，返回本世界后自动恢复。", "remote_world");
            if (!enRemote.Contains("invasion", StringComparison.OrdinalIgnoreCase) || enRemote.Contains("complete", StringComparison.OrdinalIgnoreCase))
                throw new Exception("TranslateDecisionMessage failed for remote_world: " + enRemote);

            // 3. Verify real en.json translations (if present) have zero CJK on Abyssal Woods step & Moonveil
            var b = LoadBundle(Hud.Root);
            if (b != null)
            {
                if (b.steps.TryGetValue("native.pickup.2051427000", out var s205) && CjkRegex.IsMatch(s205.title + s205.instruction))
                    throw new Exception("CJK remained in English step native.pickup.2051427000");
                if (b.equipment != null && b.equipment.TryGetValue("名刀月隐", out var eqEn) && eqEn != "Moonveil")
                    throw new Exception("Expected 名刀月隐 -> Moonveil, got " + eqEn);
                var hintEn = TranslateRouteHint("正在计算本地通路；跨区域首次加载可能较慢，目标保持不变。");
                if (CjkRegex.IsMatch(hintEn)) throw new Exception("CJK remained in TranslateRouteHint: " + hintEn);
            }
        }
        finally
        {
            InSelfTest = prevSelf;
            Environment.SetEnvironmentVariable("WITCHERGUIDE_LANG", prevEnv);
            Environment.SetEnvironmentVariable("WITCHERGUIDE_CONFIG", prevCfg);
            ResetForTests();
            try { Directory.Delete(tmp, true); } catch { }
        }
        File.WriteAllText(Path.Combine(Hud.Root, "ui-i18n-tests.json"), "{\"passed\":5,\"failed\":0}");
    }
}
