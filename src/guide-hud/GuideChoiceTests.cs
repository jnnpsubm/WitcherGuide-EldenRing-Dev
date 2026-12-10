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
    // Choosing melina skips accept-frenzied and goes straight to story.melina.burn-erdtree
    if(!gBf.Choose("burn-erdtree-flame","melina",0))throw new Exception("burn-erdtree-flame failed to choose melina");
    d=Feed(gBf,()=>BfSample(true,false,false));
    if(d.kind!="active"||d.step?.id!="story.melina.burn-erdtree")throw new Exception("Choosing melina did not dispatch story.melina.burn-erdtree: "+d.step?.id);
    // Switching to frenzied-self dispatches accept-frenzied first, then advances to story.melina.burn-erdtree once 108=true
    if(!gBf.Choose("burn-erdtree-flame","frenzied-self",0))throw new Exception("burn-erdtree-flame failed to switch to frenzied-self");
    d=Feed(gBf,()=>BfSample(true,false,false));
    if(d.kind!="active"||d.step?.id!="ag.burn-erdtree.accept-frenzied")throw new Exception("Choosing frenzied-self did not dispatch accept-frenzied: "+d.step?.id);
    d=Feed(gBf,()=>BfSample(true,true,false));
    if(d.kind!="active"||d.step?.id!="story.melina.burn-erdtree"||gBf.ChoiceDecidedByFlag("burn-erdtree-flame")!="frenzied-self")throw new Exception("Inheriting Frenzied Flame (108=true) did not advance to burn-self: "+d.step?.id);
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
