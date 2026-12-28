using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace GuideTestHud;

sealed record StoryEdge(string id, string kind);

sealed record StoryGoalEntry(
 string title,
 string module,
 string role,
 string[] tags,
 StoryEdge[] before,
 StoryEdge[] after,
 string? category = null,
 string? unavailableReason = null,
 string? warning = null,
 string[]? deferIfAny = null);

sealed record StoryIndexStats(
 int total,
 int ready,
 int tagged,
 int multiple,
 int tagCount);

sealed record StoryIndexDoc(
 int schema,
 string guide,
 StoryIndexStats stats,
 Dictionary<string, string> labels,
 string[] order,
 Dictionary<string, StoryGoalEntry> goals);

static class StoryIndexCatalog {
 public static StoryIndexDoc? TryLoad(string root) {
  try {
   var path = Path.Combine(root, "data/guides/story-index.json");
   if (!File.Exists(path)) return null;
   return JsonSerializer.Deserialize<StoryIndexDoc>(File.ReadAllText(path, Encoding.UTF8));
  } catch {
   return null;
  }
 }

 public static string RoleLabel(string role) => role switch {
  "event" => UiI18n.T("剧情事件", "Story Event"),
  "key" => UiI18n.T("剧情必需物品", "Key Story Item"),
  "support" => UiI18n.T("剧情必要通路", "Story Passage / Support"),
  "reward" => UiI18n.T("剧情奖励／遗物", "Story Reward / Relic"),
  "collection" => UiI18n.T("普通收集／探索", "Exploration / Collection"),
  "mechanism" => UiI18n.T("非剧情机关", "Non-Story Mechanism"),
  "draft" => UiI18n.T("草稿", "Draft"),
  _ => role
 };

 public static string EdgeKindLabel(string kind) => kind switch {
  "requires" => UiI18n.T("原库前置", "Requires"),
  "storyRequires" => UiI18n.T("剧情保护前置", "Story Guard"),
  "visit" => UiI18n.T("访问顺序前置", "Visit Order"),
  "story" => UiI18n.T("剧情脉络关联", "Story Link"),
  "checkpoint" => UiI18n.T("不可逆影响点", "Irreversible Checkpoint"),
  _ => kind
 };

 public static string TagDisplay(StoryIndexDoc doc, string tagId) {
  if (!UiI18n.IsEnglish && doc.labels.TryGetValue(tagId, out var zh) && !string.IsNullOrWhiteSpace(zh))
   return zh;
  return string.Join(" ", tagId.Split('-', StringSplitOptions.RemoveEmptyEntries).Select(w =>
   w.Length > 1 ? char.ToUpperInvariant(w[0]) + w[1..] : w.ToUpperInvariant()));
 }

 public static List<string> QueryGoals(
  StoryIndexDoc doc,
  IReadOnlyCollection<string> selectedTags,
  bool onlyTagged,
  bool includeRewards,
  string searchText) {
  var q = (searchText ?? "").Trim();
  var outList = new List<string>();
  var seen = new HashSet<string>(StringComparer.Ordinal);
  foreach (var id in doc.order) {
   if (!seen.Add(id)) continue;
   if (!doc.goals.TryGetValue(id, out var g)) continue;
   if (g.role == "draft") continue;
   if (selectedTags.Count > 0) {
    if (g.tags == null || !g.tags.Any(selectedTags.Contains)) continue;
    if (!includeRewards && g.role == "reward") continue;
   } else if (onlyTagged) {
    if (g.tags == null || g.tags.Length == 0) continue;
    if (!includeRewards && g.role == "reward") continue;
   }
   if (q.Length > 0) {
    var hitId = id.Contains(q, StringComparison.OrdinalIgnoreCase);
    var hitTitle = (g.title ?? "").Contains(q, StringComparison.OrdinalIgnoreCase);
    var hitModule = (g.module ?? "").Contains(q, StringComparison.OrdinalIgnoreCase);
    var hitTag = g.tags != null && g.tags.Any(t =>
     t.Contains(q, StringComparison.OrdinalIgnoreCase) ||
     (doc.labels.TryGetValue(t, out var lbl) && lbl.Contains(q, StringComparison.OrdinalIgnoreCase)));
    if (!hitId && !hitTitle && !hitModule && !hitTag) continue;
   }
   outList.Add(id);
  }
  return outList;
 }

 public static string FormatDetail(StoryIndexDoc doc, string id, Func<string, string>? statusLookup = null) {
  if (!doc.goals.TryGetValue(id, out var g))
   return UiI18n.T("未找到目标：", "Goal not found: ") + id;
  var sb = new StringBuilder();
  sb.AppendLine(UiI18n.T("目标 ID：", "Goal ID: ") + id);
  sb.AppendLine(UiI18n.T("标题：", "Title: ") + (UiI18n.IsEnglish ? UiI18n.StepTitleById(id, g.title) : g.title));
  sb.AppendLine(UiI18n.T("角色分类：", "Role: ") + RoleLabel(g.role));
  sb.AppendLine(UiI18n.T("所属模块：", "Module: ") + g.module);
  if (statusLookup != null)
   sb.AppendLine(UiI18n.T("当前状态（只读）：", "Live Status (Read-Only): ") + statusLookup(id));
  var tagText = g.tags is { Length: > 0 }
   ? string.Join(" / ", g.tags.Select(t => TagDisplay(doc, t)))
   : UiI18n.T("无剧情标签（普通收集或非剧情机关）", "No story tags (general collection / non-story)");
  sb.AppendLine(UiI18n.T("所属剧情线：", "Story Lines: ") + tagText);
  if (!string.IsNullOrWhiteSpace(g.warning))
   sb.AppendLine(UiI18n.T("不可逆提示：", "Irreversible Note: ") + (UiI18n.IsEnglish ? "Irreversible story checkpoint (verify before proceeding)." : g.warning));
  if (!string.IsNullOrWhiteSpace(g.unavailableReason))
   sb.AppendLine(UiI18n.T("失效说明：", "Unavailable Note: ") + (UiI18n.IsEnglish ? "Step becomes unavailable once later quest stage flags are set." : g.unavailableReason));
  sb.AppendLine();
  sb.AppendLine(UiI18n.T($"前置依赖 ({g.before.Length})：", $"Prerequisites ({g.before.Length}):"));
  if (g.before.Length == 0) {
   sb.AppendLine("  " + UiI18n.T("（无）", "(none)"));
  } else {
   foreach (var e in g.before) {
    var t = doc.goals.TryGetValue(e.id, out var bg) ? (UiI18n.IsEnglish ? UiI18n.StepTitleById(e.id, bg.title) : bg.title) : e.id;
    sb.AppendLine($"  • [{EdgeKindLabel(e.kind)}] {e.id} — {t}");
   }
  }
  sb.AppendLine();
  sb.AppendLine(UiI18n.T($"后续影响 ({g.after.Length})：", $"Follow-ups ({g.after.Length}):"));
  if (g.after.Length == 0) {
   sb.AppendLine("  " + UiI18n.T("（无）", "(none)"));
  } else {
   foreach (var e in g.after) {
    var t = doc.goals.TryGetValue(e.id, out var ag) ? (UiI18n.IsEnglish ? UiI18n.StepTitleById(e.id, ag.title) : ag.title) : e.id;
    sb.AppendLine($"  • [{EdgeKindLabel(e.kind)}] {e.id} — {t}");
   }
  }
  return sb.ToString().TrimEnd();
 }
}

sealed class StoryIndexBrowserWindow : Window {
 readonly StoryIndexDoc doc;
 readonly Func<string, string>? statusLookup;
 readonly string? activeGoalId;
 readonly TextBox tagSearch = new() { Margin = new Thickness(0, 0, 0, 6), Padding = new Thickness(6, 4, 6, 4) };
 readonly StackPanel tagListPanel = new();
 readonly Dictionary<string, CheckBox> tagChecks = new(StringComparer.Ordinal);
 readonly CheckBox onlyStoryCheck = new() { IsChecked = true, Foreground = Brushes.White, Margin = new Thickness(0, 4, 0, 2) };
 readonly CheckBox includeRewardsCheck = new() { IsChecked = true, Foreground = Brushes.White, Margin = new Thickness(0, 2, 0, 6) };
 readonly TextBox goalSearch = new() { Margin = new Thickness(0, 0, 0, 6), Padding = new Thickness(6, 4, 6, 4) };
 readonly TextBlock countText = new() { Foreground = Brushes.LightSteelBlue, FontSize = 12, Margin = new Thickness(0, 0, 0, 4) };
 readonly ListBox goalList = new() { Background = new SolidColorBrush(Color.FromRgb(18, 24, 34)), Foreground = Brushes.White, BorderBrush = new SolidColorBrush(Color.FromRgb(55, 70, 92)) };
 readonly TextBox detailBox = new() { IsReadOnly = true, TextWrapping = TextWrapping.Wrap, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Background = new SolidColorBrush(Color.FromRgb(15, 20, 29)), Foreground = Brushes.WhiteSmoke, BorderBrush = new SolidColorBrush(Color.FromRgb(55, 70, 92)), Padding = new Thickness(8), FontFamily = new FontFamily("Consolas, Microsoft YaHei UI") };
 List<string> currentIds = new();

 sealed record GoalRowItem(string Id, string Display) { public override string ToString() => Display; }

 public StoryIndexBrowserWindow(StoryIndexDoc doc, Func<string, string>? statusLookup = null, string? activeGoalId = null) {
  this.doc = doc;
  this.statusLookup = statusLookup;
  this.activeGoalId = activeGoalId;
  Title = UiI18n.T("剧情线与前后置查看（只读）", "Story Lines & Dependencies Browser (Read-Only)");
  Width = 960;
  Height = 640;
  MinWidth = 760;
  MinHeight = 500;
  Background = new SolidColorBrush(Color.FromRgb(24, 31, 42));
  Foreground = Brushes.White;

  onlyStoryCheck.Content = UiI18n.T("仅看剧情相关目标（775 项）", "Story-tagged goals only");
  includeRewardsCheck.Content = UiI18n.T("包含剧情奖励与遗物", "Include story rewards / relics");

  var root = new DockPanel { Margin = new Thickness(12) };
  var banner = new Border {
   Background = new SolidColorBrush(Color.FromRgb(32, 43, 59)),
   BorderBrush = new SolidColorBrush(Color.FromRgb(70, 96, 128)),
   BorderThickness = new Thickness(1),
   CornerRadius = new CornerRadius(4),
   Padding = new Thickness(10, 6, 10, 6),
   Margin = new Thickness(0, 0, 0, 10)
  };
  var bannerRow = new DockPanel();
  var locateBtn = new Button {
   Content = UiI18n.T("定位当前导航目标", "Locate Active Goal"),
   Padding = new Thickness(10, 4, 10, 4),
   Margin = new Thickness(10, 0, 0, 0),
   IsEnabled = !string.IsNullOrWhiteSpace(activeGoalId) && doc.goals.ContainsKey(activeGoalId!)
  };
  locateBtn.Click += (_, _) => LocateGoal(activeGoalId);
  DockPanel.SetDock(locateBtn, Dock.Right);
  bannerRow.Children.Add(locateBtn);
  bannerRow.Children.Add(new TextBlock {
   Text = UiI18n.T(
    $"只读查询视图（共 {doc.stats.ready} 项已发布目标 / {doc.stats.tagged} 项剧情关联 / {doc.stats.tagCount} 个标签）。不会改动当前全收集进度或导航派发；剧情筛选派发将在 0.4 版补齐沿路赐福连通后上线。",
    $"Read-only browser ({doc.stats.ready} ready goals / {doc.stats.tagged} story-tagged / {doc.stats.tagCount} tags). Does not alter full-collection progress or navigation dispatch."),
   TextWrapping = TextWrapping.Wrap,
   Foreground = Brushes.LightSteelBlue,
   FontSize = 12
  });
  banner.Child = bannerRow;
  DockPanel.SetDock(banner, Dock.Top);
  root.Children.Add(banner);

  var split = new Grid();
  split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(250) });
  split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(12) });
  split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

  // Left: multi-tag selector
  var left = new DockPanel();
  var leftTop = new StackPanel();
  leftTop.Children.Add(new TextBlock { Text = UiI18n.T("剧情标签（多选取并集）", "Story Tags (Multi-Select Union)"), FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 4) });
  tagSearch.ToolTip = UiI18n.T("输入关键词筛选标签", "Filter tags by keyword");
  leftTop.Children.Add(tagSearch);
  var tagBtns = new WrapPanel { Margin = new Thickness(0, 0, 0, 4) };
  var btnClear = new Button { Content = UiI18n.T("清空标签", "Clear Tags"), Padding = new Thickness(8, 2, 8, 2), Margin = new Thickness(0, 0, 6, 4) };
  btnClear.Click += (_, _) => { foreach (var cb in tagChecks.Values) cb.IsChecked = false; RefreshGoals(); };
  tagBtns.Children.Add(btnClear);
  leftTop.Children.Add(tagBtns);
  leftTop.Children.Add(onlyStoryCheck);
  leftTop.Children.Add(includeRewardsCheck);
  DockPanel.SetDock(leftTop, Dock.Top);
  left.Children.Add(leftTop);

  var tagCounts = new Dictionary<string, int>(StringComparer.Ordinal);
  foreach (var g in doc.goals.Values) {
   if (g.role == "draft" || g.tags == null) continue;
   foreach (var t in g.tags) tagCounts[t] = tagCounts.GetValueOrDefault(t) + 1;
  }
  foreach (var tagId in doc.labels.Keys.OrderBy(k => StoryIndexCatalog.TagDisplay(doc, k), StringComparer.CurrentCultureIgnoreCase)) {
   var cb = new CheckBox {
    Content = $"{StoryIndexCatalog.TagDisplay(doc, tagId)} ({tagCounts.GetValueOrDefault(tagId)})",
    Foreground = Brushes.WhiteSmoke,
    Margin = new Thickness(2, 2, 2, 2),
    Tag = tagId
   };
   cb.Checked += (_, _) => RefreshGoals();
   cb.Unchecked += (_, _) => RefreshGoals();
   tagChecks[tagId] = cb;
   tagListPanel.Children.Add(cb);
  }
  var tagScroll = new ScrollViewer {
   Content = tagListPanel,
   VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
   Background = new SolidColorBrush(Color.FromRgb(18, 24, 34)),
   Padding = new Thickness(4)
  };
  left.Children.Add(tagScroll);
  Grid.SetColumn(left, 0);
  split.Children.Add(left);

  // Right: search + goal list + detail
  var right = new Grid();
  right.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
  right.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
  right.RowDefinitions.Add(new RowDefinition { Height = new GridLength(8) });
  right.RowDefinitions.Add(new RowDefinition { Height = new GridLength(240) });

  var rightTop = new StackPanel();
  rightTop.Children.Add(new TextBlock { Text = UiI18n.T("搜索目标 ID / 标题 / 模块", "Search Goal ID / Title / Module"), FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 4) });
  rightTop.Children.Add(goalSearch);
  rightTop.Children.Add(countText);
  Grid.SetRow(rightTop, 0);
  right.Children.Add(rightTop);

  Grid.SetRow(goalList, 1);
  right.Children.Add(goalList);
  Grid.SetRow(detailBox, 3);
  right.Children.Add(detailBox);
  Grid.SetColumn(right, 2);
  split.Children.Add(right);

  root.Children.Add(split);
  Content = root;

  tagSearch.TextChanged += (_, _) => FilterTags();
  goalSearch.TextChanged += (_, _) => RefreshGoals();
  onlyStoryCheck.Checked += (_, _) => RefreshGoals();
  onlyStoryCheck.Unchecked += (_, _) => RefreshGoals();
  includeRewardsCheck.Checked += (_, _) => RefreshGoals();
  includeRewardsCheck.Unchecked += (_, _) => RefreshGoals();
  goalList.SelectionChanged += (_, _) => {
   if (goalList.SelectedItem is GoalRowItem row)
    detailBox.Text = StoryIndexCatalog.FormatDetail(doc, row.Id, statusLookup);
  };

  RefreshGoals();
  if (!string.IsNullOrWhiteSpace(activeGoalId) && doc.goals.ContainsKey(activeGoalId!))
   LocateGoal(activeGoalId);
 }

 void FilterTags() {
  var q = (tagSearch.Text ?? "").Trim();
  foreach (var kv in tagChecks) {
   var vis = q.Length == 0 ||
    kv.Key.Contains(q, StringComparison.OrdinalIgnoreCase) ||
    (kv.Value.Content?.ToString() ?? "").Contains(q, StringComparison.OrdinalIgnoreCase);
   kv.Value.Visibility = vis ? Visibility.Visible : Visibility.Collapsed;
  }
 }

 void LocateGoal(string? id) {
  if (string.IsNullOrWhiteSpace(id) || !doc.goals.ContainsKey(id)) return;
  foreach (var cb in tagChecks.Values) cb.IsChecked = false;
  onlyStoryCheck.IsChecked = false;
  goalSearch.Text = id;
  RefreshGoals();
  var item = goalList.Items.OfType<GoalRowItem>().FirstOrDefault(r => r.Id == id);
  if (item != null) {
   goalList.SelectedItem = item;
   goalList.ScrollIntoView(item);
  }
  detailBox.Text = StoryIndexCatalog.FormatDetail(doc, id, statusLookup);
 }

 void RefreshGoals() {
  var selectedTags = tagChecks.Where(kv => kv.Value.IsChecked == true).Select(kv => kv.Key).ToList();
  currentIds = StoryIndexCatalog.QueryGoals(doc, selectedTags, onlyStoryCheck.IsChecked == true, includeRewardsCheck.IsChecked == true, goalSearch.Text);
  countText.Text = UiI18n.T($"匹配目标：{currentIds.Count} 项", $"Matching goals: {currentIds.Count}");
  var rows = currentIds.Select(id => {
   var g = doc.goals[id];
   var title = UiI18n.IsEnglish ? UiI18n.StepTitleById(id, g.title) : g.title;
   var st = statusLookup != null ? $"[{statusLookup(id)}] " : "";
   return new GoalRowItem(id, $"{st}[{StoryIndexCatalog.RoleLabel(g.role)}] {title}  ({id})");
  }).ToList();
  goalList.ItemsSource = rows;
  if (rows.Count > 0) goalList.SelectedIndex = 0;
  else detailBox.Text = UiI18n.T("无匹配目标。", "No matching goals.");
 }
}

sealed partial class Hud {
 readonly Button storyBrowserButton = new() { Content = UiI18n.T("剧情线与前后置查看…", "Story Lines & Dependencies..."), Margin = new Thickness(0, 3, 0, 2) };
 StoryIndexDoc? cachedStoryIndex;

 void AddStoryIndexBrowserControl(StackPanel panel) {
  if (!File.Exists(Path.Combine(Root, "data/guides/story-index.json"))) return;
  storyBrowserButton.ToolTip = UiI18n.T("只读查看各剧情线、多标签归属、前置依赖与后续影响（不改变当前全收集进度或导航）。", "Read-only viewer for story lines, tags, prerequisites, and follow-ups (does not change full-collection progress or navigation).");
  storyBrowserButton.Click += (_, _) => OpenStoryIndexBrowserDialog();
  panel.Children.Add(storyBrowserButton);
 }

 void OpenStoryIndexBrowserDialog() {
  cachedStoryIndex ??= StoryIndexCatalog.TryLoad(Root);
  if (cachedStoryIndex is not { } doc) {
   MessageBox.Show(this, UiI18n.T("未找到 data/guides/story-index.json。", "data/guides/story-index.json not found."), UiI18n.T("剧情线查看", "Story Browser"), MessageBoxButton.OK, MessageBoxImage.Information);
   return;
  }
  string ReadOnlyStatus(string id) {
   if (!fixedGuide.StepsById.TryGetValue(id, out var step)) return UiI18n.T("未在当前库", "Not in library");
   if (fixedGuide.IsManuallySkipped(id)) return UiI18n.T("已手动跳过", "Manually Skipped");
   var live = fixedGuide.LiveCompletionState(step, default);
   if (live == true) return UiI18n.T("已完成", "Done");
   if (fixedGuide.LastDispatchedStep?.id == id) return UiI18n.T("当前目标", "Active");
   return UiI18n.T("未完成／待核对", "Pending");
  }
  var win = new StoryIndexBrowserWindow(doc, ReadOnlyStatus, fixedGuide.LastDispatchedStep?.id) { Owner = this };
  win.ShowDialog();
 }
}

static class StoryIndexBrowser {
 internal static void Tests() {
  var doc = StoryIndexCatalog.TryLoad(Hud.Root) ?? throw new Exception("StoryIndexBrowser.Tests: failed to load data/guides/story-index.json");
  if (doc.stats.ready < 5621 || doc.stats.tagged < 775 || doc.stats.tagCount < 85)
   throw new Exception($"StoryIndexBrowser.Tests: unexpected stats ready={doc.stats.ready} tagged={doc.stats.tagged} tags={doc.stats.tagCount}");
  if (!doc.goals.TryGetValue("boss.1047400800", out var avatar) || avatar.role != "collection")
   throw new Exception("StoryIndexBrowser.Tests: v0.2.21 boss.1047400800 missing or misclassified");
  if (!doc.goals.TryGetValue("story.blaidd-howl", out var howl) || howl.deferIfAny == null || howl.deferIfAny.Length != 11 || !howl.deferIfAny.Contains("3607") || !howl.deferIfAny.Contains("3617"))
   throw new Exception("StoryIndexBrowser.Tests: story.blaidd-howl deferIfAny 3607..3617 missing");

  // Multi-tag union & dedup + reward toggle
  var withRewards = StoryIndexCatalog.QueryGoals(doc, new[] { "blaidd", "ranni" }, onlyTagged: true, includeRewards: true, searchText: "");
  var noRewards = StoryIndexCatalog.QueryGoals(doc, new[] { "blaidd", "ranni" }, onlyTagged: true, includeRewards: false, searchText: "");
  if (withRewards.Count != withRewards.Distinct(StringComparer.Ordinal).Count())
   throw new Exception("StoryIndexBrowser.Tests: duplicate goals returned on multi-tag union");
  if (withRewards.Count <= noRewards.Count || !noRewards.Contains("story.ranni.fingerslayer-safe"))
   throw new Exception("StoryIndexBrowser.Tests: reward toggle or core Ranni goal check failed");

  // Bidirectional dependency detail check
  var fingerslayer = doc.goals["story.ranni.fingerslayer-safe"];
  if (fingerslayer.before.Length == 0 || fingerslayer.after.Length == 0)
   throw new Exception("StoryIndexBrowser.Tests: story.ranni.fingerslayer-safe missing before/after edges");

  // English UI zero-CJK check
  var prevSelf = UiI18n.InSelfTest;
  var prevEnv = Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG");
  var temp = Path.Combine(Path.GetTempPath(), "elden-story-en-test-" + Guid.NewGuid().ToString("N"));
  Directory.CreateDirectory(temp);
  try {
   UiI18n.InSelfTest = false;
   Environment.SetEnvironmentVariable("WITCHERGUIDE_LANG", "en");
   UiI18n.ResetForTests();
   UiI18n.Initialize(temp);
   static bool HasCjk(string? s) => !string.IsNullOrEmpty(s) && Regex.IsMatch(s, @"[\u4e00-\u9fff]");
   var win = new StoryIndexBrowserWindow(doc, _ => "Pending", "story.ranni.fingerslayer-safe");
   if (HasCjk(win.Title)) throw new Exception("StoryIndexBrowser English title leaked CJK: " + win.Title);
   var detail = StoryIndexCatalog.FormatDetail(doc, "story.blaidd-howl", _ => "Pending");
   if (HasCjk(detail)) throw new Exception("StoryIndexBrowser English detail leaked CJK: " + detail);
   foreach (var role in new[] { "event", "key", "support", "reward", "collection", "mechanism", "draft" })
    if (HasCjk(StoryIndexCatalog.RoleLabel(role))) throw new Exception("English role label leaked CJK: " + role);
   foreach (var kind in new[] { "requires", "storyRequires", "visit", "story", "checkpoint" })
    if (HasCjk(StoryIndexCatalog.EdgeKindLabel(kind))) throw new Exception("English edge label leaked CJK: " + kind);
   foreach (var tag in doc.labels.Keys)
    if (HasCjk(StoryIndexCatalog.TagDisplay(doc, tag))) throw new Exception("English tag display leaked CJK: " + tag);
  } finally {
   UiI18n.InSelfTest = prevSelf;
   Environment.SetEnvironmentVariable("WITCHERGUIDE_LANG", prevEnv);
   UiI18n.ResetForTests();
   try { Directory.Delete(temp, true); } catch { }
  }
  Console.WriteLine("PASS StoryIndexBrowser tests (5621+ index, multi-tag union/dedup, before/after, English zero-CJK)");
 }
}
