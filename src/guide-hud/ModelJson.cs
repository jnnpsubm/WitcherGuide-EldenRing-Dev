using System;
using System.IO;
using System.Text;
using System.Text.Json;
namespace GuideTestHud;
static class ModelJson {
 // Agent streams may contain a short explanation before the structured final answer.
 // Accept only a complete object with the expected root property; never partial JSON.
 public static JsonElement Object(string text,string property){
  try{using var direct=JsonDocument.Parse(text);if(direct.RootElement.ValueKind==JsonValueKind.Object&&direct.RootElement.TryGetProperty(property,out _))return direct.RootElement.Clone();}catch(JsonException){}
  JsonElement? result=null;
  for(var i=0;i<text.Length;i++)if(text[i]=='{')try{
   var reader=new Utf8JsonReader(Encoding.UTF8.GetBytes(text[i..]));
   if(JsonDocument.TryParseValue(ref reader,out var d)){using(d){if(d!.RootElement.ValueKind==JsonValueKind.Object&&d.RootElement.TryGetProperty(property,out _))result=d.RootElement.Clone();}}
  }catch(JsonException){}
  return result??throw new Exception("模型未返回完整的"+property+"结构，保留现有缓存并重试。");
 }
 public static void Tests(){
  if(Object("正在准备。\n```json\n{\"steps\":[1]}\n```","steps").GetProperty("steps").GetArrayLength()!=1)throw new Exception("Structured final not extracted");
  var rejected=false;try{Object("说明{\"steps\":[1", "steps");}catch{rejected=true;}if(!rejected)throw new Exception("Partial JSON accepted");
  File.WriteAllText(Path.Combine(Hud.Root,"model-json-tests.json"),"{\"passed\":2,\"failed\":0}");
 }
}
