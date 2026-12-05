using System;
using System.Text.Json;
namespace GuideTestHud;
sealed class MenuVisibility {
 public static bool HudSuppressed(JsonElement sample)=>sample.ValueKind==JsonValueKind.Object&&sample.TryGetProperty("presentation",out var p)&&p.TryGetProperty("known",out var k)&&k.ValueKind==JsonValueKind.True&&p.TryGetProperty("hudHidden",out var h)&&h.ValueKind==JsonValueKind.True;
 bool hidden;long clearSince=-1;
 public bool Update(JsonElement sample,long now,bool fresh,bool unavailableWhileRunning=false){
  if(unavailableWhileRunning){hidden=true;clearSince=-1;return true;}
  if(!fresh){hidden=false;clearSince=-1;return false;}
  if(HudSuppressed(sample)){hidden=true;clearSince=-1;return true;}
  if(!sample.TryGetProperty("ui",out var ui)||!ui.TryGetProperty("known",out var known)||known.ValueKind!=JsonValueKind.True)return hidden;
  if(ui.GetProperty("menuOpen").GetBoolean()){hidden=true;clearSince=-1;}
  else if(hidden){if(clearSince<0)clearSince=now;if(now-clearSince>=350){hidden=false;clearSince=-1;}}
  return hidden;
 }
 public static void Tests(){
  var p=new MenuVisibility();JsonElement S(bool b)=>JsonSerializer.SerializeToElement(new{ui=new{known=true,menuOpen=b}});
  var cg=JsonSerializer.SerializeToElement(new{ui=new{known=true,menuOpen=false},presentation=new{known=true,hudHidden=true}});
  if(!new MenuVisibility().Update(cg,0,true)||HudSuppressed(S(false)))throw new Exception("Game HUD suppression ignored or fabricated");
  if(p.Update(S(false),0,true)||!p.Update(S(true),10,true)||!p.Update(S(false),100,true)||p.Update(S(false),500,true)||p.Update(S(true),1000,false))throw new Exception("Menu visibility transition failed");
  var bink=new MenuVisibility();
  if(!bink.Update(default,0,false,true)||!bink.Update(default,4000,false,true)||bink.Update(default,4500,false,false))throw new Exception("Cutscene unavailable transition failed");
 }
}
