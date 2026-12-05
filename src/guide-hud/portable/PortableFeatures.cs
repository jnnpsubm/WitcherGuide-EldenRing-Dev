using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace GuideTestHud;

static class PortableFeatures
{
    static readonly Dictionary<string, bool> enabled = Load();

    static Dictionary<string, bool> Load()
    {
        var path = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG")
            ?? Path.Combine(Hud.Root, "..", "user-config.json");
        if (!File.Exists(path)) return new Dictionary<string, bool>();
        try
        {
            var raw = File.ReadAllText(path).TrimStart('\uFEFF');
            if (string.IsNullOrWhiteSpace(raw)) return new Dictionary<string, bool>();
            using var doc = JsonDocument.Parse(raw);
            if (doc.RootElement.ValueKind != JsonValueKind.Object
                || !doc.RootElement.TryGetProperty("enabled", out var en)
                || en.ValueKind != JsonValueKind.Object)
                return new Dictionary<string, bool>();
            var map = new Dictionary<string, bool>(StringComparer.Ordinal);
            foreach (var prop in en.EnumerateObject())
            {
                if (prop.Value.ValueKind is JsonValueKind.True or JsonValueKind.False)
                    map[prop.Name] = prop.Value.GetBoolean();
            }
            return map;
        }
        catch
        {
            return new Dictionary<string, bool>();
        }
    }

    public static bool On(string id, bool fallback = true) =>
        enabled.TryGetValue(id, out var value) ? value : fallback;
}

sealed partial class Hud
{
    FixedDecision? heldDecision;
    string manualContext = "";
    bool selectManualTarget = true;

    void AddPortableControls(Panel panel)
    {
        if (PortableFeatures.On("guide_auto_advance")) return;
        var button = new Button { Content = UiI18n.T("读取当前可执行目标", "Read Current Available Goal"), Margin = new Thickness(0, 4, 0, 8) };
        button.Click += (_, _) => { selectManualTarget = true; heldDecision = null; };
        panel.Children.Add(button);
    }

    FixedDecision PortableDecision(JsonElement sample)
    {
        if (PortableFeatures.On("guide_auto_advance"))
            return fixedGuide.Evaluate(sample, DateTimeOffset.UtcNow);

        var context = $"{fixedGuide.CurrentSlot}/{fixedGuide.Playthrough}/{fixedGuide.Profile.id}/{fixedGuide.Module.id}/{map}";
        if (manualContext != context)
        {
            heldDecision = null;
            selectManualTarget = true;
            manualContext = context;
        }
        if (selectManualTarget)
        {
            var current = fixedGuide.Evaluate(sample, DateTimeOffset.UtcNow);
            if (current.kind != "waiting")
            {
                heldDecision = current;
                selectManualTarget = false;
            }
            return current;
        }

        if (heldDecision?.step is GuideStep step && step.plan != null
            && Acceptance.Known(step.plan, sample) && !Acceptance.Matches(step.plan, sample))
            return heldDecision;

        heldDecision = null;
        return new FixedDecision("manual_wait", null, 0, fixedGuide.Module.steps.Count, 0,
            new List<GuideStep>(), UiI18n.T("自动推进已关闭。点击「读取当前可执行目标」查看下一项。", "Auto-advance is disabled. Click 'Read Current Available Goal' for the next objective."));
    }
}
