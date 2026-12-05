// Read-only mirror of the native map-open battle gate on the fingerprinted build.
// 007EFAD3 calls 00DA8EF0; sound manager +328 -> 00DB4C80 -> 000D74B3
// returns the byte at +4. No guessed EnemyIns AI offsets or lock-on heuristic.
static class CombatState {
 public static object Read(Reader reader,long image,string hash){
  if(!KnownBuilds.Has(hash))return new{known=false,active=false,source="unsupported_build"};
  try{
   var manager=reader.Pointer(image+KnownBuilds.Rva(hash,0x3d87d48,0x3d8ad68));
   var state=BitConverter.ToInt64(reader.Read(manager+0x328,8));
   // The original function returns false for a null sub-object.
   byte value=state==0?(byte)0:reader.Read(state+4,1)[0];
   if(value>1)throw new System.Exception("Invalid battle gate");
   if(reader.Pointer(image+KnownBuilds.Rva(hash,0x3d87d48,0x3d8ad68))!=manager||BitConverter.ToInt64(reader.Read(manager+0x328,8))!=state)throw new System.Exception("Battle root changed");
   return new{known=true,active=value!=0,source="native_map_battle_gate"};
  }catch{return new{known=false,active=false,source="unavailable"};}
 }
}
