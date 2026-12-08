using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;
using System.Globalization;

namespace GuideTestHud;
sealed record GuideMapPoint(string stepId,string flag,string title,double u,double v,int page,double height,string map,string kind,string sourceId,string accuracy,string? whenFlag=null,string? unlessFlag=null);
sealed record GuideMapTargets(int schemaVersion,string exeHash,List<GuideMapPoint> points,List<string> missing);

// The projection is a C# port of MapForGoblins goblin_projection.hpp::project_screen.
// It draws OUR marks over the real map; it never reads or mutates user marker slots.
sealed class GuideMapOverlay:Window {
 readonly MapCanvas canvas=new();readonly DispatcherTimer timer;
 readonly GuideMapTargets targets;MapViewMemory? reader;DateTime retry=DateTime.MinValue,lastTargets=DateTime.MinValue,lastDiagnostic=DateTime.MinValue;
 List<GuideMapPoint> selected=new();int missing;bool stopping;public string LastError{get;private set;}="";
 bool traversalEnabled;readonly List<GuideMapPoint> traversalPoints=new();
 readonly NpcSummonSign[] summonSigns=NpcSummonSigns.Load();
 public void SetTraversalEnabled(bool enabled)=>traversalEnabled=enabled;
 public GuideMapOverlay(){
  targets=JsonSerializer.Deserialize<GuideMapTargets>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/map-targets.json")))??throw new Exception("Missing map targets");
  if(targets.schemaVersion!=1||targets.points.Any(p=>!double.IsFinite(p.u)||!double.IsFinite(p.v)||p.page is not (0 or 1 or 10)))throw new Exception("Invalid map coordinate data");
  try{using var doc=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/traversal-landmarks.json")));foreach(var p in doc.RootElement.GetProperty("points").EnumerateArray())traversalPoints.Add(new(p.GetProperty("id").GetString()!,"",UiI18n.T("灵魂气流","Spiritspring"),p.GetProperty("u").GetDouble(),p.GetProperty("v").GetDouble(),p.GetProperty("page").GetInt32(),p.GetProperty("height").GetDouble(),p.GetProperty("map").GetString()!,"traversal",p.GetProperty("id").GetString()!,"game-region-launch"));}catch{}
  Title=UiI18n.T("法环向导 · 地图标注","WitcherGuide · Map Overlay");WindowStyle=WindowStyle.None;ResizeMode=ResizeMode.NoResize;AllowsTransparency=true;Background=Brushes.Transparent;Topmost=true;ShowInTaskbar=false;ShowActivated=false;Focusable=false;IsHitTestVisible=false;Content=canvas;
  SourceInitialized+=(_,_)=>{var h=new WindowInteropHelper(this).Handle;SetWindowLongPtr(h,-20,(IntPtr)(GetWindowLongPtr(h,-20).ToInt64()|0x08000000|0x20|0x80));};
  timer=new DispatcherTimer(DispatcherPriority.Render){Interval=TimeSpan.FromMilliseconds(33)};timer.Tick+=(_,_)=>Tick();timer.Start();
  Closed+=(_,_)=>{stopping=true;timer.Stop();reader?.Dispose();reader=null;};
 }
 public void SetTargets(IEnumerable<GuideStep> steps,JsonElement sample,IReadOnlyList<RecoveryGrace>? recoveryGraces=null,RecoveryGrace? activeTravelGrace=null){
  var stepList=steps.ToArray();var primary=stepList.FirstOrDefault();
  var ids=TargetIds(stepList);missing=ids.Count(id=>!targets.points.Any(p=>p.stepId==id));
  var compound=stepList.Where(s=>s.plan?.mode is "all_flags_true" or "any_flags_true"&&targets.points.Count(p=>p.stepId==s.id&&p.kind is not ("navigation" or "traversal"))==1&&!Acceptance.Matches(s.plan!,sample)).Select(s=>s.id).ToHashSet();
  var pickedGrace=NearestGraceAdvice.Pick(primary,sample,recoveryGraces,activeTravelGrace);
  selected=SelectPoints(targets.points,ids,sample,compound,primary?.id,pickedGrace?.flag,pickedGrace?.name);selected.AddRange(NpcSummonSigns.MapPoints(primary?.id,summonSigns,sample));if(UiI18n.IsEnglish)selected=selected.Select(p=>p.kind=="navigation"?p:p with{title=UiI18n.MapPointTitle(p)}).ToList();if(RyaManorApproach.Resolve(primary?.id,sample) is {} rya){if(primary?.id==RyaManorApproach.TeleportGoal){selected.RemoveAll(p=>p.stepId==RyaManorApproach.TeleportGoal&&p.kind!="navigation");selected.Insert(0,RyaManorApproach.MapPoint(rya,RyaManorApproach.TeleportGoal));}else{selected.RemoveAll(p=>p.stepId==RyaManorApproach.Goal&&p.kind=="grace");selected.Insert(0,RyaManorApproach.MapPoint(rya));}}if(RoderikaRoundtableApproach.Resolve(primary?.id,sample) is {} rod){selected.RemoveAll(p=>p.stepId==rod.StepId);selected.Insert(0,RoderikaRoundtableApproach.MapPoint(rod));var rodNav=SelectPoints(targets.points,new HashSet<string>{rod.StepId},sample,null,rod.StepId,rod.GraceFlag,rod.GraceName).FirstOrDefault(p=>p.kind=="navigation");if(rodNav!=null)selected.Add(rodNav);}if(AcademyGateApproach.ResolveOutside(primary?.id,sample) is {} agOut){selected.RemoveAll(p=>p.stepId==agOut.StepId);selected.Insert(0,AcademyGateApproach.MapPoint(agOut));var agNav=SelectPoints(targets.points,new HashSet<string>{agOut.StepId},sample,null,agOut.StepId,agOut.GraceFlag,agOut.GraceName).FirstOrDefault(p=>p.kind=="navigation");if(agNav!=null)selected.Add(agNav);}lastTargets=DateTime.UtcNow;
 }
 internal static HashSet<string> TargetIds(IEnumerable<GuideStep> steps)=>steps.Take(24).Select(s=>s.id).ToHashSet();
 // Ticket 20261122-145516-f8577250: show at most ONE orange navigation grace on the map for the active primary goal
 // (nearest activated grace; falls back to the 2nd activated grace when the 1st is unlit, or the 1st nearest when none is lit),
 // never listing multiple graces across queued steps or multiple candidates for one step.
 internal static List<GuideMapPoint> SelectPoints(IEnumerable<GuideMapPoint> points,ISet<string> ids,JsonElement sample,ISet<string>? compoundPending=null,string? primaryStepId=null,string? preferredGraceFlag=null,string? preferredGraceTitle=null){
  var all=points as IList<GuideMapPoint> ?? points.ToList();
  var eligible=all.Where(p=>(p.whenFlag==null||FlagTrue(sample,p.whenFlag))&&(p.unlessFlag==null||!FlagTrue(sample,p.unlessFlag))).ToList();
  var nonNav=eligible.Where(p=>p.kind!="navigation"&&ids.Contains(p.stepId)&&(p.kind=="traversal"||compoundPending?.Contains(p.stepId)==true||!FlagTrue(sample,p.flag))).DistinctBy(p=>$"goal:{p.stepId}:{p.sourceId}:{p.page}:{p.u}:{p.v}").ToList();
  var navPool=eligible.Where(p=>p.kind=="navigation"&&(primaryStepId!=null?p.stepId==primaryStepId:ids.Contains(p.stepId))).DistinctBy(p=>p.flag).ToList();
  GuideMapPoint? chosenNav=null;
  if(!string.IsNullOrWhiteSpace(preferredGraceFlag)){
   chosenNav=navPool.FirstOrDefault(p=>p.flag==preferredGraceFlag);
   if(chosenNav==null&&eligible.FirstOrDefault(p=>p.flag==preferredGraceFlag&&p.kind is "navigation" or "grace") is {} fallbackPoint){
    var label=!string.IsNullOrWhiteSpace(preferredGraceTitle)?(preferredGraceTitle.Contains("赐福")?preferredGraceTitle:"最近赐福："+preferredGraceTitle):fallbackPoint.title;
    chosenNav=fallbackPoint with{stepId=primaryStepId??fallbackPoint.stepId,kind="navigation",title=label};
   }
  }
  chosenNav??=navPool.FirstOrDefault(p=>FlagState(sample,p.flag)==true)??navPool.FirstOrDefault();
  if(chosenNav!=null){
   var suffix=FlagState(sample,chosenNav.flag) switch{true=>UiI18n.T("（已激活）"," (Lit)"),false=>UiI18n.T("（未激活）"," (Unlit)"),_=>UiI18n.T("（未确认激活）"," (Unknown)")};
   var navTitle=UiI18n.IsEnglish?UiI18n.MapPointTitle(chosenNav):chosenNav.title;
   nonNav.Add(chosenNav with{title=navTitle+suffix});
  }
  return nonNav;
 }
 internal static bool CanDraw(MapView? view,TimeSpan age,bool foreground,bool minimized)=>view!=null&&age<=TimeSpan.FromSeconds(3)&&foreground&&!minimized;
 static bool FlagTrue(JsonElement sample,string flag)=>FlagState(sample,flag)==true;
 static bool? FlagState(JsonElement sample,string flag){if(!sample.TryGetProperty(flag.StartsWith("geo|")?"geometry":"flags",out var flags)||!flags.TryGetProperty(flag.StartsWith("geo|")?flag[4..]:flag,out var v))return null;return v.ValueKind==JsonValueKind.True?true:v.ValueKind==JsonValueKind.False?false:null;}
 public void ClearTargets(){selected.Clear();lastTargets=DateTime.MinValue;canvas.Clear();}
 void Tick(){
  if(stopping)return;
  try{
   if(reader==null){if(DateTime.UtcNow<retry)return;retry=DateTime.UtcNow.AddSeconds(5);reader=new MapViewMemory();}
   var game=reader.GameWindow;
   var view=reader.ReadView();
   if(!CanDraw(view,DateTime.UtcNow-lastTargets,GetForegroundWindow()==game,IsIconic(game))){canvas.Clear();if(IsVisible)Hide();return;}
   if(view==null)return;
   if(!GetClientRect(game,out var rect)||rect.right<100||rect.bottom<100)return;
   var origin=new NativePoint();if(!ClientToScreen(game,ref origin))return;
   var dpi=VisualTreeHelper.GetDpi(this);Left=origin.x/dpi.DpiScaleX;Top=origin.y/dpi.DpiScaleY;Width=rect.right/dpi.DpiScaleX;Height=rect.bottom/dpi.DpiScaleY;
   canvas.Set(view,traversalEnabled?selected.Concat(traversalPoints).ToList():selected,missing,Width,Height);if(!IsVisible)Show();LastError="";
   if(DateTime.UtcNow-lastDiagnostic>TimeSpan.FromSeconds(2)){lastDiagnostic=DateTime.UtcNow;File.WriteAllText(Path.Combine(Hud.Root,"map-overlay-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,mode="map_overlay_read_only",view,selected=selected.Select(p=>new{p.stepId,p.flag,p.page,p.u,p.v}),missing,nativeMarkerWrites=false}));}
  }catch(Exception e){LastError=e.Message;canvas.Clear();if(IsVisible)Hide();reader?.Dispose();reader=null;retry=DateTime.UtcNow.AddSeconds(5);if(DateTime.UtcNow-lastDiagnostic>TimeSpan.FromSeconds(3)){lastDiagnostic=DateTime.UtcNow;File.WriteAllText(Path.Combine(Hud.Root,"map-overlay-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,error=e.Message,nativeMarkerWrites=false}));}}
 }
 internal static Point Project(GuideMapPoint p,MapView v,double width,double height)=>new((p.u-(v.panX+v.midX)/v.zoom)*v.zoom*width/1920+width/2,(p.v-(v.panZ+v.midZ)/v.zoom)*v.zoom*height/1080+height/2);
 sealed class MapCanvas:FrameworkElement {
  MapView? view;List<GuideMapPoint> points=new();int missing;double w,h;
  public void Set(MapView v,List<GuideMapPoint> p,int m,double width,double height){view=v;points=p;missing=m;w=width;h=height;InvalidateVisual();}
  public void Clear(){if(view==null)return;view=null;InvalidateVisual();}
  FormattedText Text(string s,double size,Brush color)=>new(s,CultureInfo.GetCultureInfo(UiI18n.IsEnglish?"en-US":"zh-CN"),FlowDirection.LeftToRight,new Typeface(UiI18n.FontName),size,color,VisualTreeHelper.GetDpi(this).PixelsPerDip);
  protected override void OnRender(DrawingContext dc){
   base.OnRender(dc);if(view==null)return;
   var shown=points.Where(p=>p.page==view.page).ToArray();
   var clusters=new List<(Point pos,List<GuideMapPoint> items)>();
   var margin=w*0.035;var bottom=h*0.88;
   dc.PushClip(new RectangleGeometry(new Rect(margin,h*0.065,w-margin*2,bottom-h*0.065)));
   foreach(var p in shown){
    if(p.u<view.minU||p.u>view.maxU||p.v<view.minV||p.v>view.maxV)continue;
    var pos=Project(p,view,w,h);if(pos.X<margin||pos.X>w-margin||pos.Y<h*.065||pos.Y>bottom)continue;
    if(p.kind=="traversal"){var brush=new SolidColorBrush(Color.FromArgb(135,150,185,188));dc.DrawEllipse(brush,null,pos,2.5,2.5);if(view.zoom>1.5)dc.DrawText(Text(p.title,10,brush),new Point(pos.X+5,pos.Y-5));continue;}
    var group=clusters.FindIndex(c=>(c.pos-pos).Length<40);if(group>=0)clusters[group].items.Add(p);else clusters.Add((pos,new(){p}));
   }
   var labelRects=new List<Rect>();
   foreach(var cluster in clusters){
    var pos=cluster.pos;var isSummon=cluster.items.All(p=>p.kind=="npc_summon");var names=cluster.items.Select(p=>p.title).Distinct().ToArray();var text=Text(string.Join("\n",names),13,isSummon?Brushes.Gold:Brushes.White);text.MaxTextWidth=280;
    var x=Math.Min(w-margin-text.Width-20,pos.X+19);var y=pos.Y-text.Height/2;
    var label=new Rect(x,y-6,text.Width+16,text.Height+12);
    for(var i=0;i<8&&labelRects.Any(r=>r.IntersectsWith(label));i++)label.Offset(0,label.Height+5);labelRects.Add(label);
    var ink=isSummon?Brushes.Gold:cluster.items.All(p=>p.kind is "navigation" or "traversal")?Brushes.Orange:Brushes.Cyan;
    var ringR=isSummon?10.0:8.0;
    dc.DrawLine(new Pen(ink,isSummon?2.0:1.5),pos,new Point(label.X,label.Y+label.Height/2));
    dc.DrawEllipse(new SolidColorBrush(isSummon?Color.FromArgb(235,48,34,6):Color.FromArgb(230,12,40,49)),new Pen(ink,isSummon?3.0:2.5),pos,ringR,ringR);
    dc.DrawEllipse(ink,null,pos,isSummon?3.5:2.5,isSummon?3.5:2.5);
    dc.DrawRoundedRectangle(new SolidColorBrush(isSummon?Color.FromArgb(230,42,30,6):Color.FromArgb(220,15,29,36)),new Pen(new SolidColorBrush(isSummon?Color.FromArgb(230,255,213,79):Color.FromArgb(180,64,223,231)),isSummon?1.5:1),label,5,5);
    dc.DrawText(text,new Point(label.X+8,label.Y+6));
   }
   dc.Pop();
   var interior=shown.Any(p=>p.kind=="item"&&(p.map.StartsWith("m30")||p.map.StartsWith("m31")||p.map.StartsWith("m32")));
   var info=UiI18n.T("向导目标 · 青色标注","Guide Targets · Cyan")+(points.Any(p=>p.kind=="npc_summon")?UiI18n.T(" · 金色为战前可召唤NPC"," · Gold: Summons"):"")+(points.Any(p=>p.kind is "navigation" or "traversal")?UiI18n.T(" · 橙色为中转赐福与通路"," · Orange: Graces/Paths"):"")+(interior?UiI18n.T(" · 洞内物品需进入对应洞窟"," · Interior items inside dungeon"):"")+(points.Any(p=>p.page!=view.page)?UiI18n.T(" · 另有目标在其他地图层"," · Other layer targets"):"")+(missing>0?UiI18n.T($" · {missing} 项暂缺坐标",$" · {missing} unmapped"):"");
   var legend=Text(info,13,Brushes.Cyan);var box=new Rect(w*.38,h*.05,legend.Width+20,legend.Height+12);dc.DrawRoundedRectangle(new SolidColorBrush(Color.FromArgb(220,15,29,36)),null,box,5,5);dc.DrawText(legend,new Point(box.X+10,box.Y+6));
  }
 }
 public static void Tests(){
  var p=new GuideMapPoint("a","1","x",100,200,0,0,"m60","item","fixture","fixture");var v=new MapView(100,200,2,100,200,0,0,0,10496,10496);
  var a=Project(p,v,1920,1080);if(Math.Abs(a.X-960)>0.001||Math.Abs(a.Y-540)>0.001)throw new Exception("Map projection center");
  var b=Project(p,v with{panX=200},1920,1080);if(Math.Abs(b.X-860)>0.001)throw new Exception("Map pan wrongly scaled");
  var c=Project(p,v,2560,1440);if(Math.Abs(c.X-1280)>0.001||Math.Abs(c.Y-720)>0.001)throw new Exception("Map DPI projection");
  var d=Project(p with{u=120},v,1920,1080);if(Math.Abs(d.X-a.X-40)>0.001)throw new Exception("Map zoom projection");
  var sample=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false}}});if(!FlagTrue(sample,"1")||FlagTrue(sample,"2")||FlagTrue(sample,"3"))throw new Exception("Map completion filter");
  var list=new[]{p,p with{stepId="b",flag="2"},p with{stepId="c",flag="3"},p with{stepId="d",flag="4"}};
  if(!SelectPoints(list,new HashSet<string>{"a","b","c"},sample).Select(x=>x.stepId).SequenceEqual(new[]{"b","c"}))throw new Exception("Completed marker retained");
  if(!SelectPoints(list,new HashSet<string>{"b","c","d"},sample).Select(x=>x.stepId).SequenceEqual(new[]{"b","c","d"}))throw new Exception("Refill markers not synchronized");
  if(CanDraw(null,TimeSpan.Zero,true,false)||CanDraw(v,TimeSpan.FromSeconds(4),true,false)||CanDraw(v,TimeSpan.Zero,false,false)||CanDraw(v,TimeSpan.Zero,true,true)||!CanDraw(v,TimeSpan.Zero,true,false))throw new Exception("Map visibility lifecycle failed");
  if(list.Append(p with{page=1}).Count(x=>x.page==0)!=4)throw new Exception("Wrong map page");
  var nav=p with{kind="navigation"};var matched=SelectPoints(new[]{nav},new HashSet<string>{"a"},sample);if(matched.Count!=1||!matched[0].title.Contains("已激活"))throw new Exception("Activated transit grace hidden");
  var inactive=SelectPoints(new[]{nav with{flag="2"}},new HashSet<string>{"a"},sample);if(!inactive[0].title.Contains("（未激活）"))throw new Exception("Inactive transit grace did not report 未激活");
  var unknown=SelectPoints(new[]{nav with{flag="3"}},new HashSet<string>{"a"},sample);if(!unknown[0].title.Contains("未确认激活"))throw new Exception("Unknown transit grace assumed unlocked");
  var group=Enumerable.Range(1,8).Select(i=>new GuideStep("g"+i,"",null,"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>())).ToArray();var groupIds=TargetIds(group);if(groupIds.Count!=8||SelectPoints(Enumerable.Range(1,8).Select(i=>p with{stepId="g"+i,flag=i.ToString()}),groupIds,sample).Count!=7)throw new Exception("Same-site markers truncated to three");
  if(SelectPoints(new[]{nav,nav with{stepId="b"}},new HashSet<string>{"a","b"},sample).Count!=1)throw new Exception("Shared transit grace duplicated for a collection group");
  // Ticket 20261122-145516-f8577250: single active navigation grace per primary goal
  var multiStepNavs=new[]{p with{stepId="b",flag="2"},p with{stepId="c",flag="3"},nav with{stepId="b",flag="1",title="最近赐福：一号"},nav with{stepId="c",flag="2",title="最近赐福：二号"}};
  var primaryOnly=SelectPoints(multiStepNavs,new HashSet<string>{"b","c"},sample,primaryStepId:"b").Where(x=>x.kind=="navigation").ToArray();
  if(primaryOnly.Length!=1||primaryOnly[0].flag!="1")throw new Exception("Queued step navigation grace leaked onto map: "+primaryOnly.Length);
  var multiCand=new[]{nav with{stepId="b",flag="2",title="最近赐福：近但未点亮"},nav with{stepId="b",flag="1",title="最近赐福：次近已点亮"}};
  var fallbackSecond=SelectPoints(multiCand,new HashSet<string>{"b"},sample,primaryStepId:"b").Where(x=>x.kind=="navigation").ToArray();
  if(fallbackSecond.Length!=1||fallbackSecond[0].flag!="1"||!fallbackSecond[0].title.Contains("已激活"))throw new Exception("Unlit nearest grace did not fall back to second activated grace");
  var allUnlit=new[]{nav with{stepId="b",flag="2",title="最近赐福：第一未点亮"},nav with{stepId="b",flag="4",title="最近赐福：第二未知"}};
  var singleUnlit=SelectPoints(allUnlit,new HashSet<string>{"b"},sample,primaryStepId:"b").Where(x=>x.kind=="navigation").ToArray();
  if(singleUnlit.Length!=1||singleUnlit[0].flag!="2")throw new Exception("Multiple unlit graces listed instead of single nearest grace");
  var crossGracePool=new[]{nav with{stepId="b",flag="2",title="最近赐福：未点亮"},p with{stepId="other-grace",flag="1",kind="grace",title="次近赐福"}};
  var preferredCross=SelectPoints(crossGracePool,new HashSet<string>{"b"},sample,primaryStepId:"b",preferredGraceFlag:"1",preferredGraceTitle:"次近赐福").Where(x=>x.kind=="navigation").ToArray();
  if(preferredCross.Length!=1||preferredCross[0].flag!="1"||!preferredCross[0].title.Contains("次近赐福")||!preferredCross[0].title.Contains("已激活"))throw new Exception("Preferred activated fallback grace was not projected onto map");
  File.WriteAllText(Path.Combine(Hud.Root,"map-overlay-tests.json"),"{\"passed\":17,\"failed\":0}");
 }
 [StructLayout(LayoutKind.Sequential)]struct NativeRect{public int left,top,right,bottom;}
 [StructLayout(LayoutKind.Sequential)]struct NativePoint{public int x,y;}
 [DllImport("user32.dll")]static extern bool GetClientRect(IntPtr h,out NativeRect r);
 [DllImport("user32.dll")]static extern bool ClientToScreen(IntPtr h,ref NativePoint p);
 [DllImport("user32.dll")]static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")]static extern bool IsIconic(IntPtr h);
 [DllImport("user32.dll",EntryPoint="GetWindowLongPtrW")]static extern IntPtr GetWindowLongPtr(IntPtr h,int i);
 [DllImport("user32.dll",EntryPoint="SetWindowLongPtrW")]static extern IntPtr SetWindowLongPtr(IntPtr h,int i,IntPtr v);
}
