using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
// Claude 2026-11-11 (ticket 20261110-204237) + Antigravity 2026-11-27 (ticket 20261127-150553-7e7bb38d): self-tests for story-branch choice & outer side-by-side radio visibility.
static class GuideChoiceTests {
 public static void Tests(){
  GuideStep S(string id,string flag)=>new(id,id,new(id,"flag_true",flag,"fixture",""),"ready",true,true,true,new[]{"fixture"},Array.Empty<string>());
  GuideStep B(string id,string flag,string option)=>S(id,flag) with{choice=new("grp",option)};
  var group=new GuideChoice("grp","帮谁","选了以后另一支拿不到",new(){new("s","帮甲","甲的奖励","11"),new("j","帮乙","乙的奖励","12")});
  GuideLibrary L(List<GuideStep> steps,List<GuideChoice>? choices)=>new(1,"g",new(){new("g","g","","","",new[]{"m"})},new(){new GuideModule("m","m",new[]{"map"},true,"",steps)},choices:choices);
  var l=L(new(){S("pre","1"),B("sa","2","s"),B("ja","3","j"),S("post","4")},new(){group});
  var stamp=DateTimeOffset.UtcNow;int tick=0;
  // known=false leaves the two result flags out of the snapshot (not read yet).
  JsonElement Sample(bool pre,bool sa,bool ja,bool f11=false,bool f12=false,bool known=true){
   var flags=new Dictionary<string,bool>{{"1",pre},{"2",sa},{"3",ja},{"4",false}};if(known){flags["11"]=f11;flags["12"]=f12;}
   return JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(tick++*200),hp=100,flags});
  }
  FixedDecision Feed(FixedGuide e,Func<JsonElement> sample){FixedDecision d=null!;for(int i=0;i<6;i++)d=e.Evaluate(sample(),stamp.AddMilliseconds(tick*200));return d;}
  var temp=Path.GetFullPath(Path.Combine(Hud.Root,"choice-tests-"+Guid.NewGuid().ToString("N")));Directory.CreateDirectory(temp);
  try{
   var file=Path.Combine(temp,"choice.json");var e=new FixedGuide(l,file);e.Initialize(0,"map",null);
   // Before the group is reached nothing changes.
   var d=Feed(e,()=>Sample(false,false,false));if(d.kind!="active"||d.step?.id!="pre"||e.PendingChoice!=null||Hud.ResolveVisibleChoiceGroup(e,d.step,false)!=null)throw new Exception("Choice group stopped a step outside the group");
   // Result flags not read yet: wait, never ask and never dispatch.
   d=Feed(e,()=>Sample(true,false,false,known:false));if(d.kind!="waiting"||d.step!=null||e.PendingChoice!=null||e.Choose("grp","s",0))throw new Exception("Unread choice flags did not wait");
   // Undecided: stop on the choice, neither branch dispatched, outer radio group visible.
   d=Feed(e,()=>Sample(true,false,false));if(d.kind!="choice_pending"||d.step!=null||e.PendingChoice?.id!="grp"||d.next.Single().id!="sa"||Hud.ResolveVisibleChoiceGroup(e,d.step,false)?.id!="grp")throw new Exception("Undecided branch was dispatched");
   if(e.Choose("grp","s",1)||e.Choose("grp","x",0)||e.Choose("nope","s",0)||e.SavedChoice("grp")!=null)throw new Exception("Choice identity/option check failed");
   if(!e.Choose("grp","j",0)||e.Completed.Any(x=>x.id is "sa" or "ja"))throw new Exception("Choice was refused or counted as completion");
   // Chosen branch only; outer radio group stays visible on active branch step until game flag locks it in!
   d=Feed(e,()=>Sample(true,false,false));if(d.kind!="active"||d.step?.id!="ja"||e.PendingChoice!=null)throw new Exception("Chosen branch was not dispatched");
   if(Hud.ResolveVisibleChoiceGroup(e,d.step,false)?.id!="grp"||Hud.ResolveVisibleChoiceGroup(e,d.step,true)!=null)throw new Exception("Active branch step hid outer HUD radio buttons");
   // Per slot, kept across a restart.
   e.Initialize(1,"map",null);if(e.SavedChoice("grp")!=null)throw new Exception("Choice leaked into another character");
   d=Feed(e,()=>Sample(true,false,false));if(d.kind!="choice_pending")throw new Exception("Second character was not asked");
   var resumed=new FixedGuide(l,file);resumed.Initialize(0,"map",null);if(resumed.SavedChoice("grp")!="j")throw new Exception("Choice lost on restart");
   // Re-choose while the game has not decided; clearing returns to undecided.
   d=Feed(resumed,()=>Sample(true,false,false));if(d.step?.id!="ja"||!resumed.Choose("grp","s",0))throw new Exception("Re-choice refused");
   d=Feed(resumed,()=>Sample(true,false,false));if(d.kind!="active"||d.step?.id!="sa")throw new Exception("Re-choice did not change the dispatched branch");
   if(resumed.ClearChoice("grp",1)||!resumed.ClearChoice("grp",0))throw new Exception("Clear choice identity failure");
   d=Feed(resumed,()=>Sample(true,false,false));if(d.kind!="choice_pending")throw new Exception("Cleared choice did not return to undecided");
   // The game's own result flag wins over a saved choice and hides editable radio buttons.
   if(!resumed.Choose("grp","s",0))throw new Exception("Choice refused before the flag");
   d=Feed(resumed,()=>Sample(true,false,false,f12:true));
   if(d.kind!="active"||d.step?.id!="ja"||resumed.ChoiceDecidedByFlag("grp")!="j"||resumed.ChosenOption("grp")!="j")throw new Exception("Game flag did not override the saved choice");
   if(Hud.ResolveVisibleChoiceGroup(resumed,d.step,false)!=null)throw new Exception("Irreversible flag-decided branch still showed editable radio buttons");
   if(resumed.Choose("grp","s",0)||resumed.ClearChoice("grp",0))throw new Exception("Irreversible branch was re-chosen");
   // The branch not taken stays unfinished and is not a wall: the route goes on after the taken branch.
   d=Feed(resumed,()=>Sample(true,false,true,f12:true));if(d.kind!="active"||d.step?.id!="post"||resumed.Completed.Any(x=>x.id=="sa"))throw new Exception("Branch not taken became a wall");
   // Flag decided with no saved choice at all (existing characters).
   var third=new FixedGuide(l,file);third.Initialize(2,"map",null);
   d=Feed(third,()=>Sample(true,false,false,f11:true));if(d.kind!="active"||d.step?.id!="sa"||third.PendingChoice!=null)throw new Exception("Decided character was asked to choose");
   // A new journey forgets the choice.
   var savedLatch=DoorTopology.SwapLatchForTest(Path.Combine(temp,"door-latch.json"));
   try{resumed.ResetCurrentSlot();}finally{DoorTopology.RestoreLatchForTest(savedLatch);}
   if(resumed.SavedChoice("grp")!=null)throw new Exception("New journey retained a branch choice");
   // Ticket 20261130-171738-71690cef: frenzied-or-cure ending branch (108==false never prompts; 108==true toggles freely between cure & frenzied until 116 or 22 locks in).
   var fcGroup=new GuideChoice("frenzied-or-cure","龙王竞技场：是否用米凯拉的针解除癫火","未锁定前可改选",new(){new("cure","解除癫火","保住群星","116"),new("frenzied","不解除癫火","癫火结局","22")});
   var needle=S("farum.bosses.needle","116") with{phaseFlags=new[]{"108"},choice=new("frenzied-or-cure","cure")};
   var stars=S("ranni.age-of-stars","120") with{unavailableWhenAll=new[]{"108","!116"}};
   var frenzyEnd=S("ending.frenzied-lord","22") with{phaseFlags=new[]{"108"},unavailableIf=new[]{"116"},choice=new("frenzied-or-cure","frenzied")};
   var fcLib=L(new(){needle,stars,frenzyEnd},new(){fcGroup});
   JsonElement FcSample(bool f108,bool f116,bool f22,bool f120=false){
    var fl=new Dictionary<string,bool>{{"108",f108},{"116",f116},{"22",f22},{"120",f120}};
    return JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(tick++*200),hp=100,flags=fl});
   }
   var fc=new FixedGuide(fcLib,Path.Combine(temp,"fc.json"));fc.Initialize(0,"map",null);
   d=Feed(fc,()=>FcSample(false,false,false));
   if(d.kind!="active"||d.step?.id!="ranni.age-of-stars"||fc.PendingChoice!=null)throw new Exception("Non-frenzied player was prompted for needle choice: "+d.kind+" "+d.step?.id);
   d=Feed(fc,()=>FcSample(true,false,false));
   if(d.kind!="choice_pending"||fc.PendingChoice?.id!="frenzied-or-cure")throw new Exception("Frenzied player did not get frenzied-or-cure choice");
   if(!fc.Choose("frenzied-or-cure","frenzied",0))throw new Exception("Choosing frenzied failed");
   d=Feed(fc,()=>FcSample(true,false,false));
   if(d.kind!="active"||d.step?.id!="ending.frenzied-lord"||Hud.ResolveVisibleChoiceGroup(fc,d.step,false)?.id!="frenzied-or-cure")throw new Exception("Choosing frenzied did not dispatch ending.frenzied-lord with live switchable radio");
   if(!fc.Choose("frenzied-or-cure","cure",0))throw new Exception("Switching back to cure failed");
   d=Feed(fc,()=>FcSample(true,false,false));
   if(d.kind!="active"||d.step?.id!="farum.bosses.needle")throw new Exception("Switching back to cure did not restore farum.bosses.needle");
   d=Feed(fc,()=>FcSample(true,true,false));
   if(d.kind!="active"||d.step?.id!="ranni.age-of-stars"||fc.ChoiceDecidedByFlag("frenzied-or-cure")!="cure")throw new Exception("Using needle (116==true) did not unlock ranni.age-of-stars");
   // R213 Ticket 20261206-170330-e5aba1eb: NG+ gated choice (minClearCount=1, defaultOptionBelowMinClearCount="gideon", decidedByAnyFlags=[35009326,11109919])
   var potGroup=new GuideChoice("seluvis-potion-ngplus","二周目+分支｜赛尔维斯药水去向","可切换",new(){new("gideon","交给百智","销毁","11109553"),new("puppet","制傀儡","留给食粪者或涅菲丽","35009326",new[]{"35009326","11109919"})},minClearCount:1,defaultOptionBelowMinClearCount:"gideon");
   var potGideon=S("pot.gideon","11109553") with{choice=new("seluvis-potion-ngplus","gideon")};
   var potPuppet=S("pot.puppet","35009326") with{choice=new("seluvis-potion-ngplus","puppet")};
   var potAfter=S("pot.after","999");
   var potLib=L(new(){potGideon,potPuppet,potAfter},new(){potGroup});
   JsonElement PotSample(bool fGid=false,bool fDung=false,bool fNeph=false){
    var fl=new Dictionary<string,bool>{{"11109553",fGid},{"35009326",fDung},{"11109919",fNeph},{"999",false}};
    return JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(tick++*200),hp=100,flags=fl});
   }
   // NG0 (clearCount=0): NEVER prompts, hides radio buttons, defaults cleanly to gideon and excludes puppet
   var ng0=new FixedGuide(potLib,Path.Combine(temp,"pot-ng0.json"));ng0.Initialize(0,"map",null);ng0.SyncPlaythrough(0,out _);
   d=Feed(ng0,()=>PotSample());
   if(d.kind!="active"||d.step?.id!="pot.gideon"||ng0.PendingChoice!=null||Hud.ResolveVisibleChoiceGroup(ng0,d.step,false)!=null||ng0.Choose("seluvis-potion-ngplus","puppet",0))throw new Exception("NG0 leaked NG+-only potion choice: "+d.kind+" "+d.step?.id);
   d=Feed(ng0,()=>PotSample(fGid:true));
   if(d.kind!="active"||d.step?.id!="pot.after")throw new Exception("NG0 did not exclude puppet step after gideon completion: "+d.step?.id);
   // NG+ (clearCount=1): prompts choice_pending with 2 side-by-side radios, toggling works, and Nepheli flag 11109919 (2nd in decidedByAnyFlags) locks puppet!
   var ng1=new FixedGuide(potLib,Path.Combine(temp,"pot-ng1.json"));ng1.Initialize(0,"map",null);ng1.SyncPlaythrough(1,out _);
   d=Feed(ng1,()=>PotSample());
   if(d.kind!="choice_pending"||ng1.PendingChoice?.id!="seluvis-potion-ngplus"||Hud.ResolveVisibleChoiceGroup(ng1,d.step,false)?.id!="seluvis-potion-ngplus")throw new Exception("NG+ did not prompt seluvis-potion-ngplus choice");
   if(!ng1.Choose("seluvis-potion-ngplus","gideon",0))throw new Exception("NG+ failed to select gideon");
   d=Feed(ng1,()=>PotSample());
   if(d.kind!="active"||d.step?.id!="pot.gideon"||Hud.ResolveVisibleChoiceGroup(ng1,d.step,false)?.id!="seluvis-potion-ngplus")throw new Exception("NG+ active gideon step hid switchable radios");
   if(!ng1.Choose("seluvis-potion-ngplus","puppet",0))throw new Exception("NG+ failed to switch to puppet");
   d=Feed(ng1,()=>PotSample());
   if(d.kind!="active"||d.step?.id!="pot.puppet")throw new Exception("NG+ switch to puppet did not dispatch pot.puppet: "+d.step?.id);
   d=Feed(ng1,()=>PotSample(fNeph:true));
   if(ng1.ChoiceDecidedByFlag("seluvis-potion-ngplus")!="puppet"||Hud.ResolveVisibleChoiceGroup(ng1,d.step,false)!=null)throw new Exception("decidedByAnyFlags secondary flag 11109919 did not lock puppet choice");
   // R213r2 regression: NG+ puppet branch must NOT deadlock leyndell.sewers.y4 (before Dung Eater invasion/chair phase 4249),
   // must dispatch story.seluvis.potion-puppet from event.revisits once 4249 is active, and must mark revisit.dungeater-feed unavailable once 35009326 sets!
   {
    var mPot=new GuideModule("story.seluvis-potion-disposal","pot",new[]{"m11_10_00_00"},true,"",new(){S("story.seluvis.gideon-potion","11109553") with{choice=new("seluvis-potion-ngplus","gideon")}});
    var mY4=new GuideModule("leyndell.sewers.y4","y4",new[]{"m35_00_00_00"},true,"",new(){S("native.grace.73501","73501"),S("revisit.dungeater-release","35009308")},orderedCollection:true);
    var mY5=new GuideModule("leyndell.sewers.y5","y5",new[]{"m35_00_00_00"},true,"",new(){S("leyndell.sewers.y5.item","35007999")},orderedCollection:true);
    var mRev=new GuideModule("event.revisits","rev",Array.Empty<string>(),true,"",new(){
     S("story.seluvis.potion-puppet","35009326") with{plan=new("puppet","any_flags_true","35009326,11109919","ev","lim"),phaseFlags=new[]{"4249"},phaseAnyFlags=new[]{"4240","35009326","11109919"},requires=new[]{"native.grace.73501"},unavailableIf=new[]{"11109553","3563","400391"},choice=new("seluvis-potion-ngplus","puppet")},
     S("revisit.dungeater-feed","35009333") with{phaseFlags=new[]{"4249"},phaseAnyFlags=new[]{"4240","35009333"},requires=new[]{"native.grace.73501"},unavailableIf=new[]{"35009326"}}
    });
    var sewLib=new GuideLibrary(1,"sew",new(){new("sew","sew","","","",new[]{"story.seluvis-potion-disposal","leyndell.sewers.y4","leyndell.sewers.y5"})},new(){mPot,mY4,mY5,mRev},choices:new(){potGroup});
    JsonElement SewSample(bool released=false,bool chair4249=false,bool fedPotion=false,bool y5Done=false){
     var fl=new Dictionary<string,bool>{{"11109553",false},{"35009326",fedPotion},{"11109919",false},{"3563",false},{"400391",false},{"73501",true},{"35009308",released},{"35007999",y5Done},{"4249",chair4249},{"4240",true},{"35009333",false}};
     return JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(tick++*200),hp=100,map="m35_00_00_00",flags=fl});
    }
    var gSew=new FixedGuide(sewLib,Path.Combine(temp,"pot-sewer-ng1.json"));gSew.Initialize(0,"m11_10_00_00",null);gSew.SyncPlaythrough(1,out _);
    d=Feed(gSew,()=>SewSample());
    if(d.kind!="choice_pending")throw new Exception("NG+ sewer flow did not pause for choice: "+d.kind);
    if(!gSew.Choose("seluvis-potion-ngplus","puppet",0))throw new Exception("NG+ sewer flow failed to pick puppet");
    d=Feed(gSew,()=>SewSample(released:true,chair4249:false));
    if(d.kind!="active"||d.step?.id!="leyndell.sewers.y5.item")throw new Exception("NG+ puppet branch deadlocked leyndell.sewers.y4 instead of advancing to y5: "+d.kind+"/"+d.step?.id);
    // Once Dung Eater is tied to chair (4249=true) after y5 completes, story.seluvis.potion-puppet dispatches before revisit.dungeater-feed
    d=Feed(gSew,()=>SewSample(released:true,chair4249:true,fedPotion:false,y5Done:true));
    if(d.kind!="active"||d.step?.id!="story.seluvis.potion-puppet")throw new Exception("NG+ puppet revisit did not dispatch once 4249 became active: "+d.kind+"/"+d.step?.id);
    // Feeding Seluvis potion (35009326=true) completes potion-puppet AND marks revisit.dungeater-feed unavailable (no softlock)
    d=Feed(gSew,()=>SewSample(released:true,chair4249:true,fedPotion:true,y5Done:true));
    if(d.kind!="guide_complete")throw new Exception("Feeding Seluvis potion left revisit.dungeater-feed softlocking guide: "+d.kind+"/"+d.step?.id);
   }
   // R226 Ticket ext-20261210-083154-e1e0fbfb: burn-erdtree-flame choice (burn self via Frenzied Flame vs burn Melina)
   {
    var bfGroup=new GuideChoice("burn-erdtree-flame","巨人火焰大锅烧树：受赐癫火燃烧自己，还是由梅琳娜烧树","可切换",new(){new("frenzied-self","先去受赐癫火","燃烧自己","108"),new("melina","常规烧树","梅琳娜点燃","110")});
    var bfGrace=S("native.grace.76510","76510");
    var bfAccept=S("ag.burn-erdtree.accept-frenzied","108") with{requires=new[]{"native.grace.76510"},choice=new("burn-erdtree-flame","frenzied-self")};
    var bfBurn=S("story.melina.burn-erdtree","110") with{requires=new[]{"native.grace.76510"}};
    var bfLib=L(new(){bfGrace,bfAccept,bfBurn},new(){bfGroup});
    JsonElement BfSample(bool f76510=true,bool f108=false,bool f110=false){
     var fl=new Dictionary<string,bool>{{"76510",f76510},{"108",f108},{"110",f110}};
     return JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(tick++*200),hp=100,flags=fl});
    }
    var gBf=new FixedGuide(bfLib,Path.Combine(temp,"burn-flame.json"));gBf.Initialize(0,"m60_54_53_00",null);
    // Undecided pauses on choice_pending right before burning
    d=Feed(gBf,()=>BfSample(true,false,false));
    if(d.kind!="choice_pending"||gBf.PendingChoice?.id!="burn-erdtree-flame")throw new Exception("burn-erdtree-flame did not pause for choice: "+d.kind);
    // Choosing melina skips accept-frenzied and goes straight to story.melina.burn-erdtree while keeping switchable HUD radios visible
    if(!gBf.Choose("burn-erdtree-flame","melina",0))throw new Exception("burn-erdtree-flame failed to choose melina");
    d=Feed(gBf,()=>BfSample(true,false,false));
    if(d.kind!="active"||d.step?.id!="story.melina.burn-erdtree")throw new Exception("Choosing melina did not dispatch story.melina.burn-erdtree: "+d.step?.id);
    if(Hud.ResolveVisibleChoiceGroup(gBf,d.step,false)?.id!="burn-erdtree-flame")throw new Exception("Choosing melina hid switchable burn-erdtree-flame radio buttons");
    // Switching to frenzied-self dispatches accept-frenzied first, then advances to story.melina.burn-erdtree once 108=true
    if(!gBf.Choose("burn-erdtree-flame","frenzied-self",0))throw new Exception("burn-erdtree-flame failed to switch to frenzied-self");
    d=Feed(gBf,()=>BfSample(true,false,false));
    if(d.kind!="active"||d.step?.id!="ag.burn-erdtree.accept-frenzied")throw new Exception("Choosing frenzied-self did not dispatch accept-frenzied: "+d.step?.id);
    d=Feed(gBf,()=>BfSample(true,true,false));
    if(d.kind!="active"||d.step?.id!="story.melina.burn-erdtree"||gBf.ChoiceDecidedByFlag("burn-erdtree-flame")!="frenzied-self")throw new Exception("Inheriting Frenzied Flame (108=true) did not advance to burn-self: "+d.step?.id);
    if(Hud.ResolveVisibleChoiceGroup(gBf,d.step,false)!=null)throw new Exception("Locked 108=true still showed editable burn-erdtree-flame radios");
   }
   // R226 review fix: real ag.burn-erdtree ordered visit plan with executionPrerequisites:
   // (a) Fire Giant defeated (1052520800=true) + Fire Giant grace unlit (76509=false) MUST auto-dispatch 76509 (not deadlock prerequisites_pending);
   // (b) 76510=true + 73504=false + undecided burn-erdtree-flame MUST pause choice_pending (not force 73504 before choosing);
   // (c) choosing melina skips 73504 with switchable radios; switching to frenzied-self auto-dispatches 73504 first!
   {
    var bfGroup=new GuideChoice("burn-erdtree-flame","烧树分支","可切换",new(){new("frenzied-self","受赐癫火","燃烧自己","108"),new("melina","常规烧树","梅琳娜点燃","110")});
    var mSew=new GuideModule("leyndell.sewers.z6","z6",new[]{"m35_00_00_00"},true,"",new(){S("native.grace.73504","73504")});
    var mFg=new GuideModule("mountaintops.sweep.76508","fg",new[]{"m60_53_52_00"},true,"",new(){S("boss.1052520800","1052520800"),S("native.grace.76509","76509") with{requires=new[]{"boss.1052520800"}}});
    var mBurn=new GuideModule("ag.burn-erdtree","burn",new[]{"m60_54_53_00"},true,"",new(){
     S("native.grace.76510","76510") with{requires=new[]{"boss.1052520800","native.grace.76509"}},
     S("ag.burn-erdtree.accept-frenzied","108") with{requires=new[]{"native.grace.76510","native.grace.73504"},choice=new("burn-erdtree-flame","frenzied-self")},
     S("story.melina.burn-erdtree","110") with{requires=new[]{"native.grace.76510"}}
    },orderedCollection:true);
    var libBurn=new GuideLibrary(1,"burn",new(){new("burn","burn","","","",new[]{"leyndell.sewers.z6","mountaintops.sweep.76508","ag.burn-erdtree"})},new(){mSew,mFg,mBurn},choices:new(){bfGroup});
    var visitsBurn=new VisitPlans(new[]{
     new VisitPlan("ag.burn-erdtree","ag.burn-erdtree",new[]{"native.grace.76510","ag.burn-erdtree.accept-frenzied","story.melina.burn-erdtree"},true,true,"","entry","approach",new VisitExit("walk",null,"done"),"rec",null,new[]{"fixture"},new VisitEvidence("source_reviewed","native","none"),new VisitNavigation("local",new[]{"walk_gap"},15.05f),mBurn.steps.Select(s=>new VisitObservation(s.id,s.plan?.mode,s.plan?.target,s.requires,s.storyRequires??Array.Empty<string>(),s.unavailableUnless)).ToArray(),new[]{
      new VisitPrerequisite("native.grace.76510",new[]{"native.grace.76509"},"补点火焰巨人赐福",new[]{"fixture"}),
      new VisitPrerequisite("ag.burn-erdtree.accept-frenzied",new[]{"native.grace.73504"},"先点癫火封印赐福",new[]{"fixture"})
     })
    });
    JsonElement BurnSample(bool fBoss=true,bool f76509=false,bool f76510=false,bool f73504=false,bool f108=false,bool f110=false){
     var fl=new Dictionary<string,bool>{{"1052520800",fBoss},{"76509",f76509},{"76510",f76510},{"73504",f73504},{"108",f108},{"110",f110}};
     return JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(tick++*200),hp=100,map="m60_54_53_00",flags=fl});
    }
    var gVp=new FixedGuide(libBurn,Path.Combine(temp,"burn-vp.json"),visitsBurn);gVp.Initialize(0,"m60_54_53_00",null);gVp.SelectModule("ag.burn-erdtree");
    d=Feed(gVp,()=>BurnSample(fBoss:true,f76509:false,f76510:false,f73504:false));
    if(d.kind!="active"||d.step?.id!="native.grace.76509")throw new Exception("P1 5c95514e regression: unlit Fire Giant grace deadlocked ag.burn-erdtree instead of dispatching 76509: "+d.kind+"/"+d.step?.id);
    d=Feed(gVp,()=>BurnSample(fBoss:true,f76509:true,f76510:false,f73504:false));
    if(d.kind!="active"||d.step?.id!="native.grace.76510")throw new Exception("Lighting 76509 did not resume 76510: "+d.kind+"/"+d.step?.id);
    d=Feed(gVp,()=>BurnSample(fBoss:true,f76509:true,f76510:true,f73504:false));
    if(d.kind!="choice_pending"||gVp.PendingChoice?.id!="burn-erdtree-flame")throw new Exception("Undecided burn-erdtree-flame with unlit 73504 forced sewer prereq instead of pausing choice_pending: "+d.kind+"/"+d.step?.id);
    if(!gVp.Choose("burn-erdtree-flame","melina",0))throw new Exception("Failed to choose melina with unlit 73504");
    d=Feed(gVp,()=>BurnSample(fBoss:true,f76509:true,f76510:true,f73504:false));
    if(d.kind!="active"||d.step?.id!="story.melina.burn-erdtree"||Hud.ResolveVisibleChoiceGroup(gVp,d.step,false)?.id!="burn-erdtree-flame")throw new Exception("Choosing melina with unlit 73504 failed or hid radios: "+d.kind+"/"+d.step?.id);
    if(!gVp.Choose("burn-erdtree-flame","frenzied-self",0))throw new Exception("Failed to switch to frenzied-self with unlit 73504");
    d=Feed(gVp,()=>BurnSample(fBoss:true,f76509:true,f76510:true,f73504:false));
    if(d.kind!="active"||d.step?.id!="native.grace.73504")throw new Exception("Switching to frenzied-self with unlit 73504 deadlocked instead of dispatching 73504: "+d.kind+"/"+d.step?.id);
    d=Feed(gVp,()=>BurnSample(fBoss:true,f76509:true,f76510:true,f73504:true));
    if(d.kind!="active"||d.step?.id!="ag.burn-erdtree.accept-frenzied")throw new Exception("Lighting 73504 did not resume accept-frenzied: "+d.kind+"/"+d.step?.id);
   }
   // R227 Ticket ext-20261210-121153-c25c3e1f: ending.ai3-frenzied / ai3.accept-flame MUST stay active/unblocked (choice==null)
   // if the player chose 'melina' at burn-erdtree-flame, and MUST auto-complete if the player chose 'frenzied-self' and acquired flag 108 (+35000500).
   {
    var bfGroup=new GuideChoice("burn-erdtree-flame","烧树分支","可切换",new(){new("frenzied-self","受赐癫火","燃烧自己","108"),new("melina","常规烧树","梅琳娜点燃","110")});
    var mBurn=new GuideModule("ag.burn-erdtree","burn",new[]{"m60_54_53_00"},true,"",new(){
     S("native.grace.76510","76510"),
     new GuideStep("ag.burn-erdtree.accept-frenzied","burn-frenzied",new("","all_flags_true","108,35000500","fixture",""),"ready",true,true,true,new[]{"fixture"},new[]{"native.grace.76510"},choice:new("burn-erdtree-flame","frenzied-self")),
     S("story.melina.burn-erdtree","110") with{requires=new[]{"native.grace.76510"}}
    });
    var mAi3=new GuideModule("ending.ai3-frenzied","ai3",new[]{"m35_00_00_00"},true,"",new(){
     new GuideStep("ai3.accept-flame","ai3-accept",new("","all_flags_true","108,35000500","fixture",""),"ready",true,true,true,new[]{"fixture"},Array.Empty<string>()),
     S("ai3.hyetta.touch-request","35009206") with{requires=new[]{"ai3.accept-flame"}}
    });
    var ai3Lib=new GuideLibrary(1,"ai3",new(){new("ai3","ai3","","","",new[]{"ag.burn-erdtree","ending.ai3-frenzied"})},new(){mBurn,mAi3},choices:new(){bfGroup});
    JsonElement Ai3Sample(bool f108=false,bool f35000500=false,bool f110=false,bool fHyetta=false){
     var fl=new Dictionary<string,bool>{{"76510",true},{"108",f108},{"35000500",f35000500},{"110",f110},{"35009206",fHyetta}};
     return JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(tick++*200),hp=100,map="m35_00_00_00",flags=fl});
    }
    // Path (a): player chooses melina at burn-erdtree-flame -> burns Erdtree (110=true, 108=false) -> ending.ai3-frenzied / ai3.accept-flame remains active & unblocked!
    var gMel=new FixedGuide(ai3Lib,Path.Combine(temp,"c25c-melina.json"));gMel.Initialize(0,"m60_54_53_00",null);
    d=Feed(gMel,()=>Ai3Sample());
    if(d.kind!="choice_pending"||gMel.PendingChoice?.id!="burn-erdtree-flame")throw new Exception("c25c3e1f (a): expected burn-erdtree-flame choice_pending: "+d.kind);
    if(!gMel.Choose("burn-erdtree-flame","melina",0))throw new Exception("c25c3e1f (a): failed to choose melina");
    d=Feed(gMel,()=>Ai3Sample(f110:true));
    if(d.kind!="active"||d.step?.id!="ai3.accept-flame"||d.step.choice!=null)throw new Exception("c25c3e1f (a): choosing melina hid or blocked ending.ai3-frenzied/ai3.accept-flame: "+d.kind+"/"+d.step?.id);
    // Path (b): player chooses frenzied-self -> acquires flag 108 + 35000500 -> burns Erdtree (110=true) -> ai3.accept-flame auto-completes and advances to ai3.hyetta.touch-request!
    var gFr=new FixedGuide(ai3Lib,Path.Combine(temp,"c25c-frenzied.json"));gFr.Initialize(0,"m60_54_53_00",null);
    d=Feed(gFr,()=>Ai3Sample());
    if(!gFr.Choose("burn-erdtree-flame","frenzied-self",0))throw new Exception("c25c3e1f (b): failed to choose frenzied-self");
    d=Feed(gFr,()=>Ai3Sample(f108:true,f35000500:true,f110:true));
    if(d.kind!="active"||d.step?.id!="ai3.hyetta.touch-request"||!gFr.Completed.Any(x=>x.id=="ai3.accept-flame"))throw new Exception("c25c3e1f (b): frenzied-self (108=true) did not auto-complete ai3.accept-flame: "+d.kind+"/"+d.step?.id);
   }
   // R227 Ticket ext-20261210-111808-f3e33be4: Placidusax defeat auto-sets 71301 on the same tick as 13000830;
   // farum.placidusax.grace-arrival (region_arrival + phaseFlags=[13000830]) MUST NOT complete during the fight,
   // MUST be dispatched immediately after Placidusax dies (never raced past by story.roderika.after-burn or story.gideon.after-burn),
   // and MUST advance to story.roderika.after-burn once the player walks to the central grace.
   {
    var mDrag=new GuideModule("farum.ah6-dragonlord","dragonlord",new[]{"m13_00_00_00"},true,"",new(){
     S("farum.bosses.placidusax","13000830"),
     S("native.grace.71301","71301") with{requires=new[]{"farum.bosses.placidusax"}},
     new GuideStep("farum.placidusax.grace-arrival","placidusax-grace-arrival",new("","region_arrival","farum.placidusax.grace-center","fixture",""),"ready",true,true,true,new[]{"fixture"},new[]{"farum.bosses.placidusax"},phaseFlags:new[]{"13000830"}),
     S("story.roderika.after-burn","11109275") with{requires=new[]{"farum.bosses.placidusax","farum.placidusax.grace-arrival"}},
     S("story.gideon.after-burn","11109666")
    });
    var dragLib=new GuideLibrary(1,"drag",new(){new("drag","drag","","","",new[]{"farum.ah6-dragonlord"})},new(){mDrag});
    JsonElement DragSample(bool fBoss,bool f71301,float x,float y,float z,bool fRod=false,bool fGid=false){
     var fl=new Dictionary<string,bool>{{"13000830",fBoss},{"71301",f71301},{"11109275",fRod},{"11109666",fGid}};
     return JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(tick++*200),hp=100,map="m13_00_00_00",position=new{x,y,z},flags=fl});
    }
    var gDrag=new FixedGuide(dragLib,Path.Combine(temp,"f3e3-placidusax.json"));gDrag.Initialize(0,"m13_00_00_00",null);
    // During boss fight, walking across arena center (14.94, 1009.61, 330.49) must NOT prematurely complete grace-arrival (phaseFlags 13000830==false).
    // Step 12 samples spaced 2.0s apart (=24s > 20s initial settle window, <=3s so Reset() does not fire) to genuinely simulate a multi-minute boss fight!
    for(int k=0;k<12;k++){tick+=9;d=gDrag.Evaluate(DragSample(false,false,14.94f,1009.61f,330.49f),stamp.AddMilliseconds(tick*200));}
    if(d.kind!="active"||d.step?.id!="farum.bosses.placidusax")throw new Exception("f3e33be4: pre-defeat step should be placidusax: "+d.kind+"/"+d.step?.id);
    // Boss dies while player stands at ticket click-context (-32.58, 1009.66, 428.64); 13000830 & 71301 flip true simultaneously!
    // Feed tick-by-tick to verify NO intermediate tick races ahead to story.roderika.after-burn or story.gideon.after-burn!
    for(int i=0;i<8;i++){
     d=gDrag.Evaluate(DragSample(true,true,-32.58f,1009.66f,428.64f),stamp.AddMilliseconds(tick*200));
     if(d.kind=="active"&&d.step?.id is "story.roderika.after-burn" or "story.gideon.after-burn")
      throw new Exception("f3e33be4: debounce race skipped farum.placidusax.grace-arrival and dispatched "+d.step?.id+" on tick "+i);
    }
    if(d.kind!="active"||d.step?.id!="farum.placidusax.grace-arrival")throw new Exception("f3e33be4: post-defeat step must be farum.placidusax.grace-arrival, got "+d.kind+"/"+d.step?.id);
    // Player walks to central grace (14.94, 1009.61, 330.49) -> completes grace-arrival and advances to story.roderika.after-burn.
    d=Feed(gDrag,()=>DragSample(true,true,14.94f,1009.61f,330.49f));
    if(d.kind!="active"||d.step?.id!="story.roderika.after-burn")throw new Exception("f3e33be4: reaching central grace did not advance to story.roderika.after-burn: "+d.kind+"/"+d.step?.id);
    // R227 review guard check (genuinely past 20s settle window): (1) a phased step whose flag is transiently unknown MUST NOT stall ready steps;
    // (2) a manually skipped unsettled phased step waking up on the exact same tick g.step1 completes MUST NOT stall progression in waiting!
    var mGuard=new GuideModule("guard.settle","guard",new[]{"m13_00_00_00"},true,"",new(){
     S("g.step1","5001"),
     S("g.phased","5002") with{phaseFlags=new[]{"5003"}},
     S("g.step3","5004")
    });
    var guardLib=new GuideLibrary(1,"gl",new(){new("gl","gl","","","",new[]{"guard.settle"})},new(){mGuard});
    var gGuard=new FixedGuide(guardLib,Path.Combine(temp,"f3e3-guard.json"));gGuard.Initialize(0,"m13_00_00_00",null);
    JsonElement GuardSample(bool f1,bool? f2,bool fPhase,bool f3){
     var fl=new Dictionary<string,bool>{{"5001",f1},{"5003",fPhase},{"5004",f3}};
     if(f2.HasValue)fl["5002"]=f2.Value;
     return JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(tick++*200),hp=100,map="m13_00_00_00",flags=fl});
    }
    for(int k=0;k<12;k++){tick+=9;d=gGuard.Evaluate(GuardSample(true,null,true,false),stamp.AddMilliseconds(tick*200));}
    if(d.kind!="active"||d.step?.id!="g.step3")throw new Exception("f3e33be4 guard: transient unknown phased step stalled ready g.step3: "+d.kind+"/"+d.step?.id);
    var gSkip=new FixedGuide(guardLib,Path.Combine(temp,"f3e3-skip.json"));gSkip.Initialize(0,"m13_00_00_00",null);
    for(int k=0;k<12;k++){tick+=9;d=gSkip.Evaluate(GuardSample(false,false,false,false),stamp.AddMilliseconds(tick*200));}
    if(d.kind!="active"||d.step?.id!="g.step1")throw new Exception("f3e33be4 skip setup expected g.step1: "+d.kind+"/"+d.step?.id);
    if(!gSkip.SkipManually("g.phased",0))throw new Exception("f3e33be4 skip setup failed SkipManually");
    for(int i=0;i<6;i++){
     d=gSkip.Evaluate(GuardSample(true,false,true,false),stamp.AddMilliseconds(tick*200));
     if(d.kind=="waiting")throw new Exception("f3e33be4 guard: manually skipped phased step stalled guide in waiting on tick "+i);
    }
    if(d.kind!="active"||d.step?.id!="g.step3")throw new Exception("f3e33be4 skip expected g.step3, got "+d.kind+"/"+d.step?.id);
   }
   // 2026-12-10 Dragon Communion Priestess better-ending choice (dragon-priestess-concoction):
   // (a) undecided pre-Bayle pauses choice_pending right after first-talk;
   // (b) choosing concoction -> give-concoction (2049399722) -> post-Bayle florissax-dragonbolt (400702) -> florissax-ash (400700), excluding 400704;
   // (c) choosing no-concoction -> skips give-concoction -> post-Bayle skips 400702/400700 and dispatches 400704;
   // (d) Bayle already dead (2054390800=true) without feeding (2049399722=false) NEVER prompts choice_pending and directly dispatches 400704;
   // (e) Thiollier dead/gone (4463=true) without concoction (400630=false) marks give-concoction unavailable via requires without prompting.
   {
    var dpGroup=new GuideChoice("dragon-priestess-concoction","龙飨大祭坛：夜晚喂休里耶的秘药（龙娘存活结局），还是不喂秘药","击败贝勒前决定",new(){
     new("concoction","夜晚喂休里耶的秘药","龙娘存活更好结局","2049399722",new[]{"2049399722","400702","400700"}),
     new("no-concoction","不喂秘药","女巫心脏＋花岩槌","400704")
    });
    var mP03=new GuideModule("dlc.zy.p03.a","p03",new[]{"m61_48_43_00"},true,"",new(){
     S("npc.thiollier.concoction","400630") with{unavailableIf=new[]{"4463"}}
    });
    var mP08=new GuideModule("dlc.zy.p08.a","p08",new[]{"m61_49_39_00"},true,"",new(){
     S("npc.dragon-priestess.first-talk","2049399728") with{unavailableIf=new[]{"2054390800"}},
     S("npc.dragon-priestess.give-concoction","2049399722") with{requires=new[]{"npc.dragon-priestess.first-talk","npc.thiollier.concoction"},choice=new("dragon-priestess-concoction","concoction"),unavailableIf=new[]{"2054390800"}},
     S("native.pickup.2049387020","2049387020")
    });
    var mP11c=new GuideModule("dlc.zy.p11.c","p11c",new[]{"m61_54_39_00"},true,"",new(){S("boss.2054390800","2054390800")});
    var mP11d=new GuideModule("dlc.zy.p11.d","p11d",new[]{"m61_49_39_00"},true,"",new(){
     S("npc.dragon-priestess.florissax-dragonbolt","400702") with{requires=new[]{"boss.2054390800","npc.dragon-priestess.give-concoction"},choice=new("dragon-priestess-concoction","concoction"),unavailableWhenAll=new[]{"2054390800","!2049399722"}},
     S("npc.dragon-priestess.florissax-ash","400700") with{requires=new[]{"npc.dragon-priestess.florissax-dragonbolt"},choice=new("dragon-priestess-concoction","concoction"),unavailableWhenAll=new[]{"2054390800","!2049399722"}},
     S("native.pickup.400704","400704") with{requires=new[]{"boss.2054390800","npc.dragon-priestess.first-talk"},unavailableIf=new[]{"2049399722"}}
    });
    var mAfter=new GuideModule("dlc.after","after",new[]{"m61_49_39_00"},true,"",new(){S("dlc.after.next","999999")});
    var dpLib=new GuideLibrary(1,"dp",new(){new("dp","dp","","","",new[]{"dlc.zy.p03.a","dlc.zy.p08.a","dlc.zy.p11.c","dlc.zy.p11.d","dlc.after"})},new(){mP03,mP08,mP11c,mP11d,mAfter},choices:new(){dpGroup});
    JsonElement DpSample(bool f400630=true,bool f4463=false,bool fFirst=true,bool fFed=false,bool f2020=false,bool fBayle=false,bool f400702=false,bool f400700=false,bool f400704=false){
     var fl=new Dictionary<string,bool>{
      {"400630",f400630},{"4463",f4463},{"2049399728",fFirst},{"2049399722",fFed},
      {"2049387020",f2020},{"2054390800",fBayle},{"400702",f400702},{"400700",f400700},{"400704",f400704},{"999999",false}
     };
     return JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(tick++*200),hp=100,map="m61_49_39_00",flags=fl});
    }
    // (a)+(b) Concoction branch end-to-end
    var gCon=new FixedGuide(dpLib,Path.Combine(temp,"dp-concoction.json"));gCon.Initialize(0,"m61_49_39_00",null);gCon.SelectModule("dlc.zy.p08.a");
    d=Feed(gCon,()=>DpSample());
    if(d.kind!="choice_pending"||gCon.PendingChoice?.id!="dragon-priestess-concoction")throw new Exception("dp (a): expected dragon-priestess-concoction choice_pending, got "+d.kind+"/"+d.step?.id);
    if(!gCon.Choose("dragon-priestess-concoction","concoction",0))throw new Exception("dp (b): Choose(concoction) failed");
    d=Feed(gCon,()=>DpSample());
    if(d.kind!="active"||d.step?.id!="npc.dragon-priestess.give-concoction"||Hud.ResolveVisibleChoiceGroup(gCon,d.step,false)?.id!="dragon-priestess-concoction")throw new Exception("dp (b): expected give-concoction with switchable radios, got "+d.kind+"/"+d.step?.id);
    // Feeding locks choice, hides switchable radios, advances to 2049387020
    d=Feed(gCon,()=>DpSample(fFed:true));
    if(d.kind!="active"||d.step?.id!="native.pickup.2049387020"||gCon.ChoiceDecidedByFlag("dragon-priestess-concoction")!="concoction"||Hud.ResolveVisibleChoiceGroup(gCon,d.step,false)!=null)throw new Exception("dp (b): feeding 2049399722 did not lock concoction & advance: "+d.kind+"/"+d.step?.id);
    // Post-Bayle: 400702 -> 400700 -> advances cleanly into dlc.after.next (400704 excluded, zero stall!)
    d=Feed(gCon,()=>DpSample(fFed:true,f2020:true,fBayle:true));
    if(d.kind!="active"||d.step?.id!="npc.dragon-priestess.florissax-dragonbolt")throw new Exception("dp (b): post-Bayle expected florissax-dragonbolt, got "+d.kind+"/"+d.step?.id);
    d=Feed(gCon,()=>DpSample(fFed:true,f2020:true,fBayle:true,f400702:true));
    if(d.kind!="active"||d.step?.id!="npc.dragon-priestess.florissax-ash")throw new Exception("dp (b): post-400702 expected florissax-ash, got "+d.kind+"/"+d.step?.id);
    d=Feed(gCon,()=>DpSample(fFed:true,f2020:true,fBayle:true,f400702:true,f400700:true));
    if(d.kind!="active"||d.step?.id!="dlc.after.next")throw new Exception("dp (b): post-400700 did not advance cleanly to dlc.after.next (400704 leaked): "+d.kind+"/"+d.step?.id);
    // (c) No-concoction branch end-to-end
    var gNo=new FixedGuide(dpLib,Path.Combine(temp,"dp-no-concoction.json"));gNo.Initialize(0,"m61_49_39_00",null);gNo.SelectModule("dlc.zy.p08.a");
    d=Feed(gNo,()=>DpSample());
    if(!gNo.Choose("dragon-priestess-concoction","no-concoction",0))throw new Exception("dp (c): Choose(no-concoction) failed");
    d=Feed(gNo,()=>DpSample());
    if(d.kind!="active"||d.step?.id!="native.pickup.2049387020")throw new Exception("dp (c): no-concoction did not skip give-concoction: "+d.kind+"/"+d.step?.id);
    d=Feed(gNo,()=>DpSample(f2020:true,fBayle:true));
    if(d.kind!="active"||d.step?.id!="native.pickup.400704")throw new Exception("dp (c): post-Bayle no-concoction expected 400704, got "+d.kind+"/"+d.step?.id);
    d=Feed(gNo,()=>DpSample(f2020:true,fBayle:true,f400704:true));
    if(d.kind!="active"||d.step?.id!="dlc.after.next"||gNo.ChoiceDecidedByFlag("dragon-priestess-concoction")!="no-concoction")throw new Exception("dp (c): 400704 did not lock no-concoction & advance: "+d.kind+"/"+d.step?.id);
    // (d) Post-Bayle existing save (undecided, Bayle dead, never fed): zero bogus prompt, directly dispatches 400704
    var gLate=new FixedGuide(dpLib,Path.Combine(temp,"dp-late.json"));gLate.Initialize(0,"m61_49_39_00",null);gLate.SelectModule("dlc.zy.p11.d");
    d=Feed(gLate,()=>DpSample(f2020:true,fBayle:true,fFed:false));
    if(d.kind!="active"||d.step?.id!="native.pickup.400704"||gLate.PendingChoice!=null)throw new Exception("dp (d): post-Bayle undecided save did not dispatch 400704 directly: "+d.kind+"/"+d.step?.id);
    // (e) Thiollier dead/gone (4463=true) without concoction: give-concoction unavailable via requires, advances to 2049387020 without prompting
    var gMiss=new FixedGuide(dpLib,Path.Combine(temp,"dp-thiollier-dead.json"));gMiss.Initialize(0,"m61_49_39_00",null);gMiss.SelectModule("dlc.zy.p08.a");
    d=Feed(gMiss,()=>DpSample(f400630:false,f4463:true));
    if(d.kind!="active"||d.step?.id!="native.pickup.2049387020"||gMiss.PendingChoice!=null)throw new Exception("dp (e): missed Thiollier still prompted or blocked: "+d.kind+"/"+d.step?.id);
   }
   // Library validation.
   void Bad(GuideLibrary bad,string what){try{FixedGuide.Validate(bad);}catch(Exception){return;}throw new Exception("Library validation accepted "+what);}
   Bad(L(new(){S("pre","1")},new(){potGroup with{defaultOptionBelowMinClearCount=null}}),"minClearCount without defaultOptionBelowMinClearCount");
   Bad(L(new(){S("pre","1")},new(){potGroup with{minClearCount=0}}),"minClearCount < 1");
   Bad(L(new(){S("pre","1"),B("sa","2","zz")},new(){group}),"an unknown choice option");
   Bad(L(new(){S("pre","1"),B("sa","2","s")},null),"a step choice without choices");
   Bad(L(new(){S("pre","1")},new(){group with{options=new(){new("s","帮甲","",""),new("j","帮乙","","12")}}}),"an empty decidedByFlag");
   Bad(L(new(){S("pre","1")},new(){group with{options=new(){new("s","帮甲","","11")}}}),"a single-option choice");
   Bad(L(new(){S("pre","1")},new(){group,group}),"a duplicate choice id");
  }finally{foreach(var item in Directory.GetFiles(temp)){if(Path.GetDirectoryName(Path.GetFullPath(item))!=temp)throw new Exception("Test cleanup escaped its directory");File.Delete(item);}Directory.Delete(temp);}
 }
}
