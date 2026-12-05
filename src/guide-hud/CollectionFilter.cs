using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace GuideTestHud;

sealed record CollectionCategoryDef(
 string id,
 string title,
 string titleEn,
 string description,
 string descriptionEn,
 bool locked,
 bool defaultEnabled);

sealed record CollectionPresetDef(
 string id,
 string title,
 string titleEn,
 string[] disabledCategories);

sealed record CollectionCatalog(
 int schemaVersion,
 List<CollectionCategoryDef> categories,
 List<CollectionPresetDef> presets,
 Dictionary<string, string> stepCategories);

static class CollectionFilterCatalog {
 public static CollectionCatalog? TryLoad(string root) {
  try {
   var path = Path.Combine(root, "data/guides/collection-categories.json");
   if (!File.Exists(path)) return null;
   return JsonSerializer.Deserialize<CollectionCatalog>(File.ReadAllText(path));
  } catch {
   return null;
  }
 }

 public static string[] LoadDefaultDisabledCategories(string root) {
  var cfgCandidates = new List<string>();
  var envCfg = Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG");
  if (!string.IsNullOrWhiteSpace(envCfg)) cfgCandidates.Add(envCfg);
  cfgCandidates.Add(Path.Combine(root, "..", "user-config.json"));
  foreach (var cfgPath in cfgCandidates) {
   try {
    if (File.Exists(cfgPath)) {
     using var doc = JsonDocument.Parse(File.ReadAllText(cfgPath));
     if (doc.RootElement.TryGetProperty("disabledCategories", out var dc) && dc.ValueKind == JsonValueKind.Array)
      return dc.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString()!).Where(x => !string.IsNullOrWhiteSpace(x)).Distinct().ToArray();
    }
   } catch { }
  }
  foreach (var p in new[] {
   Path.Combine(root, "..", "runtime", "collection-filter.json"),
   Path.Combine(root, "runtime", "collection-filter.json"),
   Path.Combine(root, "hud-bin", "collection-filter.json"),
   Path.Combine(root, "collection-filter.json"),
  }) {
   try {
    if (!File.Exists(p)) continue;
    using var doc = JsonDocument.Parse(File.ReadAllText(p));
    if (doc.RootElement.TryGetProperty("disabledCategories", out var dc) && dc.ValueKind == JsonValueKind.Array)
     return dc.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString()!).Where(x => !string.IsNullOrWhiteSpace(x)).Distinct().ToArray();
   } catch { }
  }
  return Array.Empty<string>();
 }
}

sealed partial class FixedGuide {
 CollectionCatalog? collectionCatalog;
 string? cfRootDir;
 string[]? cfDefaultDisabledOverride;
 readonly HashSet<string> mandatoryCategoryProtectedSteps = new();

 void InitCollectionFilter(string? rootDir, CollectionCatalog? catalogOverride = null, string[]? defaultDisabledOverride = null) {
  cfRootDir = rootDir;
  cfDefaultDisabledOverride = defaultDisabledOverride;
  if (catalogOverride != null) {
   collectionCatalog = catalogOverride;
  } else if (rootDir != null && File.Exists(Path.Combine(rootDir, "data/guides/collection-categories.json"))) {
   collectionCatalog = CollectionFilterCatalog.TryLoad(rootDir);
  } else {
   collectionCatalog = null;
  }
  ApplyDefaultDisabledIfUnset();
  RebuildCategoryProtection();
 }

 void ApplyDefaultDisabledIfUnset() {
  if (collectionCatalog == null || progress.disabledCategories != null) return;
  var def = cfDefaultDisabledOverride ?? (cfRootDir != null ? CollectionFilterCatalog.LoadDefaultDisabledCategories(cfRootDir) : Array.Empty<string>());
  if (def.Length > 0)
   progress = progress with { disabledCategories = def.Where(id => !string.IsNullOrWhiteSpace(id) && !IsCategoryLocked(id)).Distinct(StringComparer.Ordinal).OrderBy(x => x, StringComparer.Ordinal).ToList() };
 }

 public CollectionCatalog? CategoryCatalog => collectionCatalog;

 public IReadOnlyList<string> DisabledCategories => (IReadOnlyList<string>?)progress.disabledCategories ?? Array.Empty<string>();

 public string? StepCategory(GuideStep s) =>
  collectionCatalog != null && collectionCatalog.stepCategories.TryGetValue(s.id, out var cid) ? cid : null;

 public bool IsCategoryLocked(string categoryId) =>
  categoryId == "story_and_quests" || (collectionCatalog?.categories.FirstOrDefault(c => c.id == categoryId)?.locked ?? false);

 void RebuildCategoryProtection() {
  mandatoryCategoryProtectedSteps.Clear();
  var disabled = new HashSet<string>(progress.disabledCategories ?? new List<string>(), StringComparer.Ordinal);
  if (collectionCatalog != null) {
   foreach (var c in collectionCatalog.categories.Where(c => c.locked))
    disabled.Remove(c.id);
  }
  disabled.Remove("story_and_quests");
  if (disabled.Count == 0 || collectionCatalog == null) return;

  var all = Library.modules.SelectMany(m => m.steps).ToDictionary(s => s.id);
  var q = new Stack<string>();
  foreach (var mod in Library.modules) {
   foreach (var s in mod.steps) {
    if (s.status != "ready") continue;
    var cid = StepCategory(s) ?? "story_and_quests";
    var keep = !disabled.Contains(cid) || mod.id == "navigation.doors" || executionGoals.Contains(s.id);
    if (keep && mandatoryCategoryProtectedSteps.Add(s.id))
     q.Push(s.id);
   }
  }
  while (q.TryPop(out var id)) {
   if (!all.TryGetValue(id, out var step)) continue;
   foreach (var dep in step.requires
    .Concat(visits.PrerequisiteIds(step.id))
    .Concat(step.storyRequires ?? Array.Empty<string>())
    .Concat(step.irreversibleCheckpoint?.affectedSteps ?? Array.Empty<string>())) {
    if (mandatoryCategoryProtectedSteps.Add(dep))
     q.Push(dep);
   }
  }
 }

 public bool IsCategoryFiltered(GuideStep s) {
  if (progress.disabledCategories is not { Count: > 0 } disabled || collectionCatalog == null)
   return false;
  var cid = StepCategory(s);
  if (cid == null || IsCategoryLocked(cid)) return false;
  if (!disabled.Contains(cid)) return false;
  return !mandatoryCategoryProtectedSteps.Contains(s.id);
 }

 public int CurrentModuleCategorySkippedCount => Module.steps.Count(s => PublishedDefinition(s) && !IsDone(s) && IsCategoryFiltered(s));

 public (int earlierCount, int currentAndLaterCount) PreviewEnableCategoryImpact(IEnumerable<string> nextDisabled) {
  var nextSet = new HashSet<string>(nextDisabled.Where(id => !IsCategoryLocked(id)), StringComparer.Ordinal);
  var prevSet = new HashSet<string>(progress.disabledCategories ?? new List<string>(), StringComparer.Ordinal);
  var restored = prevSet.Where(id => !nextSet.Contains(id)).ToHashSet(StringComparer.Ordinal);
  if (restored.Count == 0) return (0, 0);
  var curModIdx = Array.IndexOf(Profile.modules, Module.id);
  int earlier = 0, currentAndLater = 0;
  for (int i = 0; i < Profile.modules.Length; i++) {
   var m = Library.modules.Single(x => x.id == Profile.modules[i]);
   foreach (var s in m.steps) {
    if (!PublishedDefinition(s) || IsDone(s)) continue;
    var cid = StepCategory(s);
    if (cid == null || !restored.Contains(cid)) continue;
    if (i < curModIdx) earlier++;
    else currentAndLater++;
   }
  }
  return (earlier, currentAndLater);
 }

 public bool SetDisabledCategories(IEnumerable<string> disabled, int expectedSlot) {
  if (!initialized || progress.slot != expectedSlot) return false;
  var clean = disabled.Where(id => !string.IsNullOrWhiteSpace(id) && !IsCategoryLocked(id)).Distinct(StringComparer.Ordinal).OrderBy(x => x, StringComparer.Ordinal).ToList();
  progress = progress with { disabledCategories = clean.Count > 0 ? clean : null, preferredStep = null };
  RebuildCategoryProtection();
  Save();
  return true;
 }
}

sealed partial class Hud {
 readonly Button collectionFilterButton = new() { Content = UiI18n.T("收集范围筛选…", "Collection Filter..."), Margin = new Thickness(0, 3, 0, 2) };

 void AddCollectionFilterControl(StackPanel panel) {
  if (fixedGuide.CategoryCatalog == null) return;
  collectionFilterButton.ToolTip = UiI18n.T("勾选或跳过特定类型的收集目标（主线／支线／门机关与前置依赖始终受保护）。", "Select or skip optional collection categories (story, quests, and doors stay protected).");
  collectionFilterButton.Click += (_, _) => OpenCollectionFilterDialog();
  panel.Children.Add(collectionFilterButton);
 }

 void OpenCollectionFilterDialog() {
  if (fixedGuide.CategoryCatalog is not { } cat) return;
  if (fixedGuide.CurrentSlot is not int slot) {
   MessageBox.Show(this, UiI18n.T("请先读取有效角色存档槽后再调整收集范围。", "Load an active character save slot before changing collection filters."), UiI18n.T("收集范围筛选", "Collection Filter"), MessageBoxButton.OK, MessageBoxImage.Information);
   return;
  }
  var disabled = new HashSet<string>(fixedGuide.DisabledCategories, StringComparer.Ordinal);
  var checks = new Dictionary<string, CheckBox>(StringComparer.Ordinal);
  var body = new StackPanel { Margin = new Thickness(14) };
  body.Children.Add(new TextBlock {
   Text = UiI18n.T("自定义本角色需要向导提示的收集分类（不修改游戏存档，仅跳过不关心类别；任何前置／开门／支线依赖自动保留）。", "Choose collection categories for this character (save file untouched; story, door, and prerequisite steps stay protected)."),
   TextWrapping = TextWrapping.Wrap,
   Foreground = Brushes.LightGray,
   Margin = new Thickness(0, 0, 0, 10)
  });

  var presetsPanel = new WrapPanel { Margin = new Thickness(0, 0, 0, 10) };
  foreach (var preset in cat.presets) {
   var btn = new Button { Content = UiI18n.IsEnglish && !string.IsNullOrWhiteSpace(preset.titleEn) ? preset.titleEn : preset.title, Padding = new Thickness(8, 4, 8, 4), Margin = new Thickness(0, 0, 6, 4) };
   btn.Click += (_, _) => {
    var ds = new HashSet<string>(preset.disabledCategories, StringComparer.Ordinal);
    foreach (var kv in checks) {
     if (!fixedGuide.IsCategoryLocked(kv.Key))
      kv.Value.IsChecked = !ds.Contains(kv.Key);
    }
   };
   presetsPanel.Children.Add(btn);
  }
  body.Children.Add(presetsPanel);

  var counts = fixedGuide.Library.modules
   .SelectMany(m => m.steps)
   .Where(s => s.status == "ready")
   .GroupBy(s => fixedGuide.StepCategory(s) ?? "story_and_quests")
   .ToDictionary(g => g.Key, g => g.Count(), StringComparer.Ordinal);

  foreach (var c in cat.categories) {
   var cnt = counts.GetValueOrDefault(c.id);
   var cb = new CheckBox {
    Content = UiI18n.T($"{c.title}（{cnt} 项）", $"{(string.IsNullOrWhiteSpace(c.titleEn) ? c.title : c.titleEn)} ({cnt})"),
    IsChecked = c.locked || !disabled.Contains(c.id),
    IsEnabled = !c.locked,
    Foreground = Brushes.White,
    FontWeight = FontWeights.SemiBold,
    Margin = new Thickness(0, 4, 0, 1)
   };
   checks[c.id] = cb;
   body.Children.Add(cb);
   body.Children.Add(new TextBlock {
    Text = UiI18n.IsEnglish && !string.IsNullOrWhiteSpace(c.descriptionEn) ? c.descriptionEn : c.description,
    TextWrapping = TextWrapping.Wrap,
    FontSize = 11.5,
    Foreground = Brushes.LightSteelBlue,
    Margin = new Thickness(22, 0, 0, 6)
   });
  }

  var btnSave = new Button { Content = UiI18n.T("确认应用筛选", "Apply Filter"), Padding = new Thickness(12, 5, 12, 5), HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 8, 0, 0) };
  var win = new Window {
   Title = UiI18n.T("本角色 · 收集范围自定义筛选", "Character · Collection Filter"),
   Width = 560,
   Height = 620,
   Owner = this,
   Background = new SolidColorBrush(Color.FromRgb(24, 31, 42)),
   Foreground = Brushes.White,
   Content = new ScrollViewer { Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto }
  };
  btnSave.Click += (_, _) => {
   var nextDisabled = checks.Where(kv => kv.Value.IsChecked != true).Select(kv => kv.Key).ToArray();
   var (earlier, later) = fixedGuide.PreviewEnableCategoryImpact(nextDisabled);
   if (earlier > 0 || later > 0) {
    var confirm = MessageBox.Show(win,
     UiI18n.T($"重新勾选分类后，将恢复提示：前序章节 {earlier} 项待补收、当前及后续章节 {later} 项未完成目标（不会重置已完成记录）。\n是否立即生效？", $"Enabling this category will restore {earlier} earlier and {later} current/upcoming items (completed records stay untouched).\nApply now?"),
     UiI18n.T("变更影响预览", "Preview Changes"),
     MessageBoxButton.YesNo,
     MessageBoxImage.Question);
    if (confirm != MessageBoxResult.Yes) return;
   }
   if (fixedGuide.SetDisabledCategories(nextDisabled, slot)) {
    ClearAfterManualChange();
    Log("fixed_guide_collection_filter", new { slot, disabled = nextDisabled });
    win.Close();
   }
  };
  body.Children.Add(btnSave);
  win.ShowDialog();
 }
}
