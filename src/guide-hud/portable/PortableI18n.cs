using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Windows.Media;

namespace GuideTestHud;

static class PortableI18n
{
    public static bool InSelfTest { get; set; }

    public static string Language { get; } = DetectLanguage();

    public static bool IsEnglish => !InSelfTest && Language == "en";

    public static string FontName => IsEnglish ? "Segoe UI" : "Microsoft YaHei UI";

    public static FontFamily Font => new(FontName);

    public static string T(string zh, string en) => IsEnglish ? en : zh;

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

    private static string DetectLanguage()
    {
        if (NormalizeLang(Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG")) is { } envLang)
            return envLang;

        try
        {
            var cfgPath = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG")
                ?? Path.Combine(Hud.Root, "..", "user-config.json");
            if (File.Exists(cfgPath))
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(cfgPath));
                if (doc.RootElement.TryGetProperty("language", out var langEl)
                    && langEl.ValueKind == JsonValueKind.String
                    && NormalizeLang(langEl.GetString()) is { } cfgLang)
                    return cfgLang;
            }
        }
        catch { }

        try
        {
            var langId = GetUserDefaultUILanguage();
            return (langId & 0x3ff) == 0x04 ? "zh" : "en";
        }
        catch
        {
            return System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "zh" ? "zh" : "en";
        }
    }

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
        Dictionary<string, string>? mapPoints = null);

    private static readonly Lazy<EnBundle?> bundle = new(() => LoadBundle(Hud.Root));

    private static EnBundle? LoadBundle(string root)
    {
        try
        {
            var path = Path.Combine(root, "data/i18n/en.json");
            if (!File.Exists(path)) return null;
            return JsonSerializer.Deserialize<EnBundle>(File.ReadAllText(path));
        }
        catch
        {
            return null;
        }
    }

    private static readonly Regex CjkRegex = new(@"[\u4e00-\u9fff]", RegexOptions.Compiled);

    public static void TranslateLibrary(GuideLibrary library)
    {
        if (!IsEnglish) return;
        var b = bundle.Value;
        if (b == null) return;

        for (var i = 0; i < library.guides.Count; i++)
        {
            var g = library.guides[i];
            if (b.guides.TryGetValue(g.id, out var eg))
            {
                library.guides[i] = g with
                {
                    title = eg.title,
                    ending = eg.ending,
                    collection = eg.collection,
                    description = eg.description
                };
            }
        }

        if (library.choices != null)
        {
            for (var i = 0; i < library.choices.Count; i++)
            {
                var c = library.choices[i];
                if (!b.choices.TryGetValue(c.id, out var ec)) continue;
                var opts = c.options.Select(o =>
                    ec.options.TryGetValue(o.id, out var eo)
                        ? o with { title = eo.title, summary = eo.summary }
                        : o).ToList();
                library.choices[i] = c with { title = ec.title, warning = ec.warning, options = opts };
            }
        }

        for (var i = 0; i < library.modules.Count; i++)
        {
            var m = library.modules[i];
            var em = b.modules.GetValueOrDefault(m.id);
            for (var j = 0; j < m.steps.Count; j++)
            {
                var s = m.steps[j];
                if (!b.steps.TryGetValue(s.id, out var es)) continue;
                var plan = s.plan != null ? s.plan with { instruction = es.instruction } : null;
                var visitTitle = es.collectionVisitTitle ?? s.collectionVisitTitle;
                m.steps[j] = s with { title = es.title, plan = plan, collectionVisitTitle = visitTitle };
            }
            if (em != null)
                library.modules[i] = m with { title = em.title, coverageNote = em.coverageNote };
        }
    }

    public static string GraceName(string flag, string fallbackZh)
    {
        if (!IsEnglish) return fallbackZh;
        var b = bundle.Value;
        if (b != null && b.graces.TryGetValue(flag, out var en) && !string.IsNullOrWhiteSpace(en))
            return en;
        return fallbackZh;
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
        ["可选：与此处菈雅交谈并接受接引；进入大厅后点亮赐福。"] = "Optional: speak with Rya to accept Volcano Manor invitation, then light the grace.",
        ["等待上一项寻路请求退出"] = "Waiting for previous path request",
    };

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
        Console.WriteLine($"VERIFY_I18N ready={translated}/{ready.Length} ({ratio * 100:F2}%) guides={en.guides.Count} modules={en.modules.Count} graces={en.graces.Count} handoffs={en.travelHandoffs.Count} doors={en.doorOperations.Count}");
        if (ratio <= 0.99)
            throw new InvalidDataException($"English i18n coverage below 99%: {ratio * 100:F2}%");
        Console.WriteLine("VERIFY_I18N_OK");
        return 0;
    }
}
