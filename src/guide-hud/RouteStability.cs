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
 static float Dist3(float[] a,float[] b){float dx=a[0]-b[0],dy=a[1]-b[1],dz=a[2]-b[2];return MathF.Sqrt(dx*dx+dy*dy+dz*dz);}
 internal static float PathLength(float[][] pts){
  float total=0;for(int i=1;i<pts.Length;i++)total+=Dist3(pts[i-1],pts[i]);return total;
 }
 internal static float[]? PointAtDistance(float[][] pts,float targetDist){
  if(pts.Length==0)return null;
  if(pts.Length==1||targetDist<=0)return pts[0];
  float acc=0;
  for(int i=1;i<pts.Length;i++){
   float seg=Dist3(pts[i-1],pts[i]);
   if(acc+seg>=targetDist&&seg>1e-4f){
    float t=Math.Clamp((targetDist-acc)/seg,0f,1f);
    return new[]{pts[i-1][0]+(pts[i][0]-pts[i-1][0])*t,pts[i-1][1]+(pts[i][1]-pts[i-1][1])*t,pts[i-1][2]+(pts[i][2]-pts[i-1][2])*t};
   }
   acc+=seg;
  }
  return pts[^1];
 }
 internal static (float dev,float remainingLen,float[]? midRemaining) ProjectRemaining(float[] p,float[][] pts){
  if(pts.Length<2)return(float.PositiveInfinity,0f,null);
  float bestDist=float.PositiveInfinity,bestAlong=0f,acc=0f;
  for(int i=1;i<pts.Length;i++){
   var a=pts[i-1];var b=pts[i];
   float dx=b[0]-a[0],dy=b[1]-a[1],dz=b[2]-a[2];
   float lenSq=dx*dx+dy*dy+dz*dz;float seg=MathF.Sqrt(lenSq);
   float t=lenSq<1e-6f?0f:Math.Clamp(((p[0]-a[0])*dx+(p[1]-a[1])*dy+(p[2]-a[2])*dz)/lenSq,0f,1f);
   float qx=a[0]+dx*t,qy=a[1]+dy*t,qz=a[2]+dz*t;
   float d=MathF.Sqrt((p[0]-qx)*(p[0]-qx)+(p[1]-qy)*(p[1]-qy)+(p[2]-qz)*(p[2]-qz));
   if(d<bestDist){bestDist=d;bestAlong=acc+seg*t;}
   acc+=seg;
  }
  float rem=Math.Max(0f,acc-bestAlong);
  var mid=PointAtDistance(pts,bestAlong+rem*0.5f);
  return(bestDist,rem,mid);
 }
 // R225 (Ticket ext-20261209-152123-01268c71): Prevent mid-run oscillation between near-equal-cost alternative corridors
 // while preserving immediate replan when blocked, deviated (>6m), target moved (>=8m), or a clearly shorter shortcut (>15%+10m) is found.
 internal static bool ShouldKeepCommittedRoute(OfflineRoute? current,OfflineRoute candidate,string playerMap,float[]? playerPos,bool wasBlocked){
  if(current==null||wasBlocked||playerPos==null||playerPos.Length!=3||string.IsNullOrEmpty(playerMap))return false;
  if(current.goalId!=candidate.goalId||current.map!=candidate.map)return false;
  if(current.points.Length<2||candidate.points.Length<2)return false;
  if(Dist3(current.target,candidate.target)>=8.0f)return false;
  var (world,wp)=OfflineNavigator.WorldPosition(playerMap,playerPos);
  if(world!=current.map)return false;
  var (dev,remCurrent,midCurrent)=ProjectRemaining(wp,current.points);
  if(dev>6.0f||midCurrent==null||remCurrent<15.0f)return false;
  float candLen=PathLength(candidate.points);
  var midCand=PointAtDistance(candidate.points,candLen*0.5f);
  if(midCand==null)return false;
  float midShift=Dist3(midCurrent,midCand);
  return midShift>18.0f&&candLen>remCurrent*0.85f-10.0f;
 }
 public static void Tests(){
  var p=new RouteStability();if(!p.ShouldRequest(0,false,false,false,false,0))throw new Exception("Initial route delayed");p.Requested(0);
  if(p.ShouldRequest(3000,true,false,false,false,1)||p.ShouldRequest(3000,true,false,true,false,0)||!p.ShouldRequest(6100,true,false,true,false,0))throw new Exception("Route debounce failed");p.Requested(6100);
  if(p.ShouldRequest(6200,true,false,true,false,0)||!p.ShouldRequest(6200,true,true,false,false,0))throw new Exception("Route cooldown/map change failed");p.Reset();if(!p.ShouldRequest(6200,false,false,false,false,0))throw new Exception("New goal delayed");
  // R225 (Ticket 01268c71): corridor-commitment hysteresis tests
  var tgt=new float[]{13000,1700,13700};
  var northCorridor=new OfflineRoute("g1","m60_00_00_00",tgt,new[]{new float[]{13140,1700,13700},new float[]{13070,1700,13760},tgt},1,1,Array.Empty<OfflineAction>());
  var southEqual=new OfflineRoute("g1","m60_00_00_00",tgt,new[]{new float[]{13140,1700,13700},new float[]{13070,1700,13640},tgt},2,1,Array.Empty<OfflineAction>());
  var southShortcut=new OfflineRoute("g1","m60_00_00_00",tgt,new[]{new float[]{13140,1700,13700},new float[]{13070,1700,13675},tgt},3,1,Array.Empty<OfflineAction>());
  // Player at m60_51_54 local (84, 1700, -124) -> world (13140, 1700, 13700) on northCorridor
  var onPathPos=new float[]{84,1700,-124};
  if(!ShouldKeepCommittedRoute(northCorridor,southEqual,"m60_51_54_00",onPathPos,false))throw new Exception("Mid-run equal-cost alternative corridor flip was not suppressed");
  if(ShouldKeepCommittedRoute(northCorridor,southEqual,"m60_51_54_00",onPathPos,true))throw new Exception("Blocked route failed to allow replan");
  var deviatedPos=new float[]{84,1700,-134}; // 10m off northCorridor
  if(ShouldKeepCommittedRoute(northCorridor,southEqual,"m60_51_54_00",deviatedPos,false))throw new Exception("Intentional player deviation (>6m) failed to accept alternative route");
  var movedTgtCand=southEqual with{target=new float[]{13012,1700,13700}};
  if(ShouldKeepCommittedRoute(northCorridor,movedTgtCand,"m60_51_54_00",onPathPos,false))throw new Exception("Moved target (>=8m) failed to accept updated route");
  // Much shorter route (140m vs 220m remaining) must be accepted
  var longNorth=new OfflineRoute("g1","m60_00_00_00",tgt,new[]{new float[]{13140,1700,13700},new float[]{13070,1700,13800},tgt},1,1,Array.Empty<OfflineAction>());
  if(ShouldKeepCommittedRoute(longNorth,southShortcut,"m60_51_54_00",onPathPos,false))throw new Exception("Clearly shorter shortcut failed to replace longer corridor");
 }
}
