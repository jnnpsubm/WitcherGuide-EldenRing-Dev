using System;
// Read-only, fingerprint-gated CSFeMan + CSRemo UI/cutscene state.
// Layouts verified against fromsoftware-rs (CSFeManImp) and installed eldenring.exe 2.7.2.0:
// - CSFeManImp effective HUD mode: RVA 0x76F363 ((sbyte)[fe+0x82C1] >= 0 ? [fe+0x82C1] : [fe+0x78])
// - CSRemo real-time cutscene: EcTestRemoPlaying RVA 0x5F2520 -> 0xA9E4C0 -> 0xAABA80 ((*(*(CSRemo)+0x08)+0x14C) & 1)
// Note: Pre-rendered Bink movies when WorldChrMan is unloaded are handled by MenuVisibility's unavailableWhileRunning gate.
static class PresentationState {
 internal static (bool visible,uint hp,uint maxHp) Tag(byte[] b){
  if(b.Length!=0x128||b[0]>1)throw new Exception("Invalid boss UI entry");
  uint hp=BitConverter.ToUInt32(b,0x18),max=BitConverter.ToUInt32(b,0x24);
  if(b[0]!=0&&(max==0||max>100000000||hp>max))throw new Exception("Invalid boss UI health");
  return (b[0]!=0,hp,max);
 }
 internal static int EffectiveHudState(byte mode,sbyte overrideByte){
  if(mode>3)throw new Exception("Invalid HUD state");
  if(overrideByte<-1||overrideByte>3)throw new Exception("Invalid HUD override state");
  return overrideByte>=0?overrideByte:mode;
 }
 internal static bool IsRemoFlagPlaying(int flags)=>(flags&1)!=0;
 static bool ValidPtr(long p)=>p>=0x10000&&p<=0x00007FFFFFFFFFFF;
 static (bool known,bool playing) ReadRemo(Reader reader,long remoSlot){
  if(remoSlot==0)return (false,false);
  try{
   var remo=BitConverter.ToInt64(reader.Read(remoSlot,8),0);
   if(remo==0)return (true,false);
   if(!ValidPtr(remo))return (false,false);
   var imp=BitConverter.ToInt64(reader.Read(remo+0x08,8),0);
   if(imp==0)return (true,false);
   if(!ValidPtr(imp))return (false,false);
   var flags=reader.Int(imp+0x14c);
   if(BitConverter.ToInt64(reader.Read(remoSlot,8),0)!=remo)return (false,false);
   return (true,IsRemoFlagPlaying(flags));
  }catch{return (false,false);}
 }
 public static object Read(Reader reader,long feSlot,long menuSlot,long remoSlot=0){
  var (remoKnown,remoPlaying)=ReadRemo(reader,remoSlot);
  try{
   if(feSlot==0||menuSlot==0)throw new Exception("UI signature unavailable");
   var fe=reader.Pointer(feSlot);if(reader.Pointer(fe+0x18)!=reader.Pointer(menuSlot))throw new Exception("UI root mismatch");
   var hudMode=reader.Read(fe+0x78,1)[0];
   var hudOverride=(sbyte)reader.Read(fe+0x82c1,1)[0];
   var effectiveHud=EffectiveHudState(hudMode,hudOverride);
   int visible=0;for(int i=0;i<3;i++)if(Tag(reader.Read(fe+0x1b90+i*0x128,0x128)).visible)visible++;
   if(reader.Pointer(feSlot)!=fe)throw new Exception("UI root changed");
   var hudHidden=effectiveHud==0||remoPlaying;
   return new{known=true,bossBarVisible=visible>0,bossBarCount=visible,hudHidden,hudState=effectiveHud,hudMode=(int)hudMode,hudOverride=(int)hudOverride,cutscenePlaying=remoPlaying,remoPlaying,source="native_frontend_boss_tags_hud_remo",cutsceneSpecific=remoKnown};
  }catch{
   return new{known=remoKnown,bossBarVisible=false,bossBarCount=0,hudHidden=remoPlaying,hudState=-1,hudMode=-1,hudOverride=-1,cutscenePlaying=remoPlaying,remoPlaying,source=remoKnown?"native_remo_only":"unavailable",cutsceneSpecific=remoKnown};
  }
 }
 public static void Tests(){
  var b=new byte[0x128];if(Tag(b).visible)throw new Exception("Empty boss tag visible");
  b[0]=1;BitConverter.GetBytes(500u).CopyTo(b,0x18);BitConverter.GetBytes(1000u).CopyTo(b,0x24);if(!Tag(b).visible)throw new Exception("Boss tag lost");
  b[0]=2;bool rejected=false;try{Tag(b);}catch{rejected=true;}if(!rejected)throw new Exception("Bad UI bool accepted");
  if(EffectiveHudState(3,-1)!=3||EffectiveHudState(3,0)!=0||EffectiveHudState(0,3)!=3)throw new Exception("EffectiveHudState override failed");
  bool badOv=false;try{EffectiveHudState(3,4);}catch{badOv=true;}if(!badOv)throw new Exception("Bad HUD override accepted");
  if(IsRemoFlagPlaying(0)||!IsRemoFlagPlaying(1)||!IsRemoFlagPlaying(0x21)||IsRemoFlagPlaying(0x40))throw new Exception("Remo flag bit check failed");
 }
}
