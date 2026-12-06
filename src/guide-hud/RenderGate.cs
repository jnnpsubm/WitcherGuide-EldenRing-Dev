using System;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.Json;

// Decides whether the native in-game route renderer may draw. The game window being in the
// background is deliberately NOT a hide condition: the native renderer draws inside the game's
// own frames, so it does not cover other applications, and feedback screenshots taken while the
// HUD/feedback window holds focus must still contain the route. Menus, cutscenes, stale reader
// snapshots and a minimized game still hide it; boss combat is forwarded as combatHidden.
static class RenderGate {
 [DllImport("user32.dll")]static extern bool IsIconic(IntPtr hwnd);
 public static bool Minimized(IntPtr hwnd)=>hwnd!=IntPtr.Zero&&IsIconic(hwnd);
 public static (bool enabled,string reason) Decide(bool userEnabled,bool hideForMenu,bool fresh,bool annotationsFresh,bool minimized,bool hideForCombat,bool hasContent,int targetCount,bool hasRoute,bool hideForRemoteWorld=false){
  var enabled=userEnabled&&!hideForMenu&&!hideForRemoteWorld&&(fresh||annotationsFresh)&&!minimized&&hasContent;
  var reason=!userEnabled?"user_disabled":hideForMenu?"game_menu_or_cinematic":hideForRemoteWorld?"remote_invasion_world":!fresh&&!annotationsFresh?"reader_snapshot_stale":minimized?"game_minimized":hideForCombat?"boss_encounter":targetCount==0?"no_active_target":!hasRoute?"waiting_for_route":"drawing_ready";
  return (enabled,reason);
 }
 static readonly string[] notDrawing={"disabled","no_producer","producer_stale","no_world","no_player","menu_or_loading","combat_hidden","no_renderer","invalid_draw_buffer","invalid_player","invalid_reference_pose","anchor_outside_area"};
 // Judges a native-status snapshot taken after the screenshot: the route counts as drawn in the
 // captured frame only if the game produced frames across the capture and the last frame drew
 // route geometry.
 public static (bool framesAdvanced,bool routeDrawn) CapturedFrame(JsonElement? before,JsonElement? after,long capturedAtMs){
  static long L(JsonElement? e,string n)=>e is JsonElement v&&v.ValueKind==JsonValueKind.Object&&v.TryGetProperty(n,out var p)&&p.ValueKind==JsonValueKind.Number?(long)p.GetDouble():-1;
  static string S(JsonElement? e,string n)=>e is JsonElement v&&v.ValueKind==JsonValueKind.Object&&v.TryGetProperty(n,out var p)&&p.ValueKind==JsonValueKind.String?p.GetString()??"":"";
  var advanced=L(before,"frames")>=0&&L(after,"frames")>L(before,"frames")&&L(after,"atMs")>=capturedAtMs;
  var drawn=advanced&&!notDrawing.Contains(S(after,"state"))&&L(after,"pathDotCount")+L(after,"routeArrowCount")>0;
  return (advanced,drawn);
 }
 public static void Tests(){
  var bg=Decide(true,false,true,false,false,false,true,1,true);
  if(!bg.enabled||bg.reason!="drawing_ready")throw new Exception("Render gate: background game must keep drawing");
  if(Decide(true,true,true,false,false,false,true,1,true) is var m&&(m.enabled||m.reason!="game_menu_or_cinematic"))throw new Exception("Render gate: menu must hide");
  if(Decide(true,false,false,false,false,false,true,1,true).enabled)throw new Exception("Render gate: stale snapshot must hide");
  if(Decide(true,false,true,false,true,false,true,1,true) is var z&&(z.enabled||z.reason!="game_minimized"))throw new Exception("Render gate: minimized must hide");
  if(Decide(false,false,true,false,false,false,true,1,true).reason!="user_disabled")throw new Exception("Render gate: user disabled");
  if(Decide(true,false,true,false,false,true,true,1,true).reason!="boss_encounter")throw new Exception("Render gate: combat reason");
  if(Decide(true,false,true,false,false,false,true,1,true,hideForRemoteWorld:true) is var rw&&(rw.enabled||rw.reason!="remote_invasion_world"))throw new Exception("Render gate: remote invasion world must hide");
  if(Decide(true,false,true,false,false,false,true,1,true,hideForRemoteWorld:false) is var lw&&(!lw.enabled||lw.reason!="drawing_ready"))throw new Exception("Render gate: returning from remote world must resume");
  var b=JsonDocument.Parse("{\"frames\":10,\"atMs\":100,\"state\":\"x\",\"pathDotCount\":0,\"routeArrowCount\":0}").RootElement;
  var a=JsonDocument.Parse("{\"frames\":40,\"atMs\":200,\"state\":\"x\",\"pathDotCount\":12,\"routeArrowCount\":1}").RootElement;
  var d=JsonDocument.Parse("{\"frames\":40,\"atMs\":200,\"state\":\"disabled\",\"pathDotCount\":0,\"routeArrowCount\":0}").RootElement;
  if(CapturedFrame(b,a,150)!=(true,true))throw new Exception("Captured frame: drawn");
  if(CapturedFrame(b,d,150)!=(true,false))throw new Exception("Captured frame: disabled");
  if(CapturedFrame(b,b,150)!=(false,false))throw new Exception("Captured frame: frozen game");
  if(CapturedFrame(b,a,300).framesAdvanced)throw new Exception("Captured frame: snapshot older than capture");
 }
}
