using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;

namespace GuideTestHud;
static class FeedbackCategoryTests {
 public static void Run(){
  var root=Path.Combine(Path.GetTempPath(),"elden-feedback-category-test-"+Guid.NewGuid().ToString("N"));
  Directory.CreateDirectory(Path.Combine(root,"data"));
  try{
   var cats=new List<FeedbackCategory>{new("collect_earlier","物品提前 / 顺路收集","截图物品应提前收集。"),new("other","其他问题","")};
   var catalog=new FeedbackCategoryFile(1,cats,new());
   var catalogPath=Path.Combine(root,"data/feedback-categories.json");File.WriteAllText(catalogPath,JsonSerializer.Serialize(catalog));
   var store=new FeedbackStore(Path.Combine(root,"feedback"));var shot=JsonSerializer.SerializeToElement(new{map="m11_00_00_00",saveSlot=1,position=new{x=1,y=2,z=3}});
   var draft=new FeedbackDraft(DateTimeOffset.Now,shot,"打开时目标",null,Task.FromResult(new FeedbackCapture(null,"test")));
   bool Reject(string text,string? id){try{store.Save("问题",text,draft,shot,"提交时目标",root,id).GetAwaiter().GetResult();return false;}catch(ArgumentException){return true;}}
   if(!Reject(" ",null)||!Reject("","other")||!Reject("正文","unknown"))throw new Exception("Category validation accepted an invalid empty/unknown draft");
   var saved=store.Save("问题","",draft,shot,"提交时目标",root,"collect_earlier").GetAwaiter().GetResult();
   if(saved.description!=cats[0].template||saved.categoryId!="collect_earlier"||saved.categorySource!="user"||saved.goal!="打开时目标")throw new Exception("Category-only submission lost its template, explicit choice or frozen goal");
   var custom=store.Save("建议","用户补充保留",draft,shot,"另一个目标",root,"collect_earlier").GetAwaiter().GetResult();
   if(custom.description!="用户补充保留")throw new Exception("Template overwrote user text");
   var file=Path.Combine(saved.folder,"report.json");var tree=JsonNode.Parse(File.ReadAllText(file))!.AsObject();
   tree.Remove("categoryId");tree.Remove("categoryLabel");tree.Remove("categorySource");File.WriteAllText(file,tree.ToJsonString());
   var original=File.ReadAllBytes(file);catalog.assignments[saved.id]=new("collect_earlier",Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(saved.description))),"classified");
   File.WriteAllText(catalogPath,JsonSerializer.Serialize(catalog));
   var legacy=store.List().Single(e=>e.id==saved.id);
   if(legacy.categoryId!="collect_earlier"||legacy.categorySource!="classified"||!original.SequenceEqual(File.ReadAllBytes(file)))throw new Exception("Historical classification mutated evidence or failed");
   tree["description"]="后来改过的描述";File.WriteAllText(file,tree.ToJsonString());
   if(store.List().Single(e=>e.id==saved.id).categoryId!=null)throw new Exception("Stale historical assignment was reused after description changed");
   var withdrawn=store.UserMark(custom,"withdraw");store.UserMark(withdrawn,"undo");
   if(store.List().Single(e=>e.id==custom.id).categoryId!="collect_earlier")throw new Exception("User mark/undo lost category");
   Console.WriteLine("PASS feedback categories: category-only, custom text, validation, legacy read-only classification, drift and mark preservation");
  }finally{Directory.Delete(root,true);}
 }
}
