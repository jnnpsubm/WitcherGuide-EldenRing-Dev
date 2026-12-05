using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace GuideTestHud;
sealed record FeedbackCategory(string id,string label,string template);
sealed record FeedbackCategoryAssignment(string categoryId,string descriptionSha256,string source);
sealed record FeedbackCategoryFile(int schemaVersion,List<FeedbackCategory> categories,Dictionary<string,FeedbackCategoryAssignment> assignments);

sealed class FeedbackCategories {
 public readonly List<FeedbackCategory> Items;
 readonly Dictionary<string,FeedbackCategoryAssignment> assignments;
 public FeedbackCategories(List<FeedbackCategory> items,Dictionary<string,FeedbackCategoryAssignment>? assignments=null){Items=items;this.assignments=assignments??new();}
 public static FeedbackCategories Load(string feedbackRoot){
  try{
   var path=Path.Combine(Path.GetDirectoryName(Path.GetFullPath(feedbackRoot))!,"data","feedback-categories.json");
   var value=JsonSerializer.Deserialize<FeedbackCategoryFile>(File.ReadAllText(path));
   if(value is not {schemaVersion:1}||value.categories.Count==0||value.categories.Select(c=>c.id).Distinct().Count()!=value.categories.Count||value.categories.Any(c=>string.IsNullOrWhiteSpace(c.id)||string.IsNullOrWhiteSpace(c.label)))throw new InvalidDataException();
   return new(value.categories,value.assignments);
  }catch{return new(new(){new("other","其他问题","")});}
 }
 public FeedbackCategory? Find(string? id)=>Items.FirstOrDefault(c=>c.id==id);
 public bool CanSubmit(string text,string? id)=>!string.IsNullOrWhiteSpace(text)||Find(id) is {template.Length:>0};
 public (string text,FeedbackCategory? category) ResolveDraft(string text,string? id){
  var category=Find(id);
  if(!string.IsNullOrEmpty(id)&&category==null)throw new ArgumentException("反馈类别无效，请重新选择。");
  text=text.Trim();if(text.Length==0)text=category?.template??"";
  if(text.Length==0||text.Length>8000)throw new ArgumentException("请选择常用类别，或填写补充说明（最多8000字）；其他问题需要说明。");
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
