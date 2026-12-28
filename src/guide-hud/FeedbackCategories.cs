using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace GuideTestHud;
sealed record FeedbackCategory(string id,string label,string template,string? labelEn=null,string? templateEn=null){
 [JsonIgnore]public string DisplayLabel=>UiI18n.IsEnglish?FeedbackCategories.EnglishLabel(id,labelEn,label):label;
 [JsonIgnore]public string EffectiveTemplate=>UiI18n.IsEnglish?FeedbackCategories.EnglishTemplate(id,templateEn,template):template;
}
sealed record FeedbackCategoryAssignment(string categoryId,string descriptionSha256,string source);
sealed record FeedbackCategoryFile(int schemaVersion,List<FeedbackCategory> categories,Dictionary<string,FeedbackCategoryAssignment> assignments);

sealed class FeedbackCategories {
 static readonly Dictionary<string,(string labelEn,string templateEn)> BuiltinEn=new(StringComparer.Ordinal){
  ["collect_earlier"]=("Collect Earlier / On the Way","The item shown in the screenshot should be collected earlier or along the way instead of backtracking."),
  ["grace_earlier"]=("Light Grace Earlier","The Site of Grace shown in the screenshot should be lit on the first pass."),
  ["nearest_grace"]=("Change Nearest Grace","The nearest Site of Grace for the current goal should be updated to the nearby or selected Site of Grace."),
  ["area_order"]=("Area Order / Backtracking","The collection order or area grouping here causes unnecessary backtracking; please reorder using this snapshot."),
  ["collect_missing"]=("Missing Item / Objective","The item or objective shown in the screenshot appears to be missing from the guide; please verify."),
  ["nav_missing"]=("No Route / Disconnected Navigation","Navigation is missing or disconnected for the current target; please fix using this location and snapshot."),
  ["nav_wrong"]=("Wrong Route / Clipping / Blocked","The current route is inaccurate, clips through geometry, or cannot be traversed as drawn; please check the screenshot."),
  ["route_simplify"]=("Simplify Route (Follow Field Trace)","The current route can be simplified or shortened; please refine using my field trace."),
  ["completion"]=("Completion / Detection Issue","Completion detection for the current goal is inaccurate; please check the live state and flag condition."),
  ["npc_quest"]=("NPC Dialogue / Quest Step","An NPC dialogue or quest step here needs to be added or adjusted for the current story phase."),
  ["boss_order"]=("Boss / Invasion Order","The boss or invasion encounter here should be added or reordered based on this snapshot."),
  ["target_text"]=("Split Goal / Unclear Hint","The current goal needs clearer instructions or should be split into distinct sub-steps."),
  ["map_marker"]=("Missing / Wrong Map Marker","The map marker for the current target is missing or placed at the wrong location."),
  ["feedback_tools"]=("Feedback / HUD Feature Request","Feedback dialog or HUD usability improvement suggestion."),
  ["other"]=("Other Issue",""),
 };
 internal static string EnglishLabel(string? id,string? explicitEn,string fallbackZh){
  if(!string.IsNullOrWhiteSpace(explicitEn))return explicitEn;
  if(!string.IsNullOrWhiteSpace(id)&&BuiltinEn.TryGetValue(id,out var b))return b.labelEn;
  return fallbackZh;
 }
 internal static string EnglishTemplate(string? id,string? explicitEn,string fallbackZh){
  if(!string.IsNullOrWhiteSpace(explicitEn))return explicitEn;
  if(!string.IsNullOrWhiteSpace(id)&&BuiltinEn.TryGetValue(id,out var b))return b.templateEn;
  return fallbackZh;
 }
 public readonly List<FeedbackCategory> Items;
 readonly Dictionary<string,FeedbackCategoryAssignment> assignments;
 public FeedbackCategories(List<FeedbackCategory> items,Dictionary<string,FeedbackCategoryAssignment>? assignments=null){Items=items;this.assignments=assignments??new();}
 public static FeedbackCategories Load(string feedbackRoot){
  try{
   var path=Path.Combine(Path.GetDirectoryName(Path.GetFullPath(feedbackRoot))!,"data","feedback-categories.json");
   var value=JsonSerializer.Deserialize<FeedbackCategoryFile>(File.ReadAllText(path));
   if(value is not {schemaVersion:1}||value.categories.Count==0||value.categories.Select(c=>c.id).Distinct().Count()!=value.categories.Count||value.categories.Any(c=>string.IsNullOrWhiteSpace(c.id)||string.IsNullOrWhiteSpace(c.label)))throw new InvalidDataException();
   return new(value.categories,value.assignments);
  }catch{return new(new(){new("other","其他问题","","Other Issue","")});}
 }
 public FeedbackCategory? Find(string? id)=>Items.FirstOrDefault(c=>c.id==id);
 public bool CanSubmit(string text,string? id)=>!string.IsNullOrWhiteSpace(text)||Find(id) is {template.Length:>0};
 public (string text,FeedbackCategory? category) ResolveDraft(string text,string? id){
  var category=Find(id);
  if(!string.IsNullOrEmpty(id)&&category==null)throw new ArgumentException(UiI18n.T("反馈类别无效，请重新选择。","Invalid feedback category. Please choose again."));
  text=text.Trim();if(text.Length==0)text=category?.EffectiveTemplate??"";
  if(text.Length==0||text.Length>8000)throw new ArgumentException(UiI18n.T("请选择常用类别，或填写补充说明（最多8000字）；其他问题需要说明。","Select a category or enter a description (max 8000 chars); 'Other Issue' requires a description."));
  return (text,category);
 }
 public FeedbackEntry Classify(FeedbackEntry entry){
  if(Find(entry.categoryId) is FeedbackCategory explicitCategory)return entry with{categoryLabel=explicitCategory.label};
  var digest=Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(entry.description)));
  if(assignments.TryGetValue(entry.id,out var assigned)&&string.Equals(assigned.descriptionSha256,digest,StringComparison.OrdinalIgnoreCase)&&Find(assigned.categoryId) is FeedbackCategory inferred)
   return entry with{categoryId=inferred.id,categoryLabel=inferred.label,categorySource="classified"};
  return entry;
 }
}
