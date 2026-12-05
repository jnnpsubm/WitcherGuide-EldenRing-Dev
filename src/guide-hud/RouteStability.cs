using System;
namespace GuideTestHud;
sealed class RouteStability {
 long lastRequest=long.MinValue,badSince=long.MinValue;
 public void Reset(){lastRequest=badSince=long.MinValue;}
 public bool ShouldRequest(long now,bool hasRoute,bool mapChanged,bool blocked,bool rejoining,float deviation){
  bool bad=blocked||rejoining||deviation>3f;
  if(!bad)badSince=long.MinValue;else if(badSince==long.MinValue)badSince=now;
  if(hasRoute&&!mapChanged&&!bad)return false;
  if(hasRoute&&!mapChanged&&now-badSince<2000)return false;
  if(!mapChanged&&lastRequest!=long.MinValue&&now-lastRequest<6000)return false;
  return true;
 }
 public void Requested(long now)=>lastRequest=now;
 public static void Tests(){
  var p=new RouteStability();if(!p.ShouldRequest(0,false,false,false,false,0))throw new Exception("Initial route delayed");p.Requested(0);
  if(p.ShouldRequest(3000,true,false,false,false,1)||p.ShouldRequest(3000,true,false,true,false,0)||!p.ShouldRequest(6100,true,false,true,false,0))throw new Exception("Route debounce failed");p.Requested(6100);
  if(p.ShouldRequest(6200,true,false,true,false,0)||!p.ShouldRequest(6200,true,true,false,false,0))throw new Exception("Route cooldown/map change failed");p.Reset();if(!p.ShouldRequest(6200,false,false,false,false,0))throw new Exception("New goal delayed");
 }
}
