// Current fingerprint: +AC changes 0 (play) -> 7 (pause root) -> 1 (System).
// +CD alone covers the world map, not the pause/inventory controller.
static class MenuState {
 public static object Read(Reader reader,long slot){
  try{var p=reader.Pointer(slot);var b=reader.Read(p,0x105);if(reader.Pointer(slot)!=p)throw new System.Exception("Menu root changed");return new{known=true,menuOpen=b[0xac]!=0||b[0xcd]!=0||b[0x104]!=0,topMenu=(int)b[0xac],menuKind=(int)b[0xcd],modal=(int)b[0x104]};}
  catch{return new{known=false,menuOpen=false,menuKind=-1,modal=-1};}
 }
}
