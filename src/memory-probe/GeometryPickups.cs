using System.Text.Json;

// Read-only persistent non-respawning geometry pickups. Layout from MapForGoblins
// goblin_collected.cpp (GeomFlagSaveDataManager, not GeomNonActiveBlockManager).
// Native entity keys, NOT synthetic event flags. No game writes.
static class GeometryPickups {
 public static Dictionary<string,int> Capture(Reader r,long global){
  var manager=r.Pointer(global);var count=BitConverter.ToUInt64(r.Read(manager+0x189d0,8));
  if(count>6300)throw new Exception("Geometry tile count invalid");
  var result=new Dictionary<string,int>();if(count==0)return result;
  var vector=r.Read(manager+8,checked((int)count*16));
  for(var i=0;i<(int)count;i++){
   var tile=BitConverter.ToUInt32(vector,i*16);var block=BitConverter.ToInt64(vector,i*16+8);
   if((tile>>24)<10||(tile>>24)>61||block<0x10000)throw new Exception("Invalid geometry tile identity");
   var n=BitConverter.ToUInt32(r.Read(block+8,4));if(n>100000)throw new Exception("Geometry record count invalid");if(n==0)continue;
   var rows=r.Read(block+16,checked((int)n*8));
   for(var j=0;j<(int)n;j++){
    var b=j*8;var low=rows[b+1];if(low!=0&&low!=128)continue;
    var instance=BitConverter.ToUInt16(rows,b+2)*2+(low>>7);var model=BitConverter.ToUInt32(rows,b+4);
    if(instance<9000||instance>99999||model<10000000||model>11000000)continue;
    var map=$"m{tile>>24:D2}_{(tile>>16)&255:D2}_{(tile>>8)&255:D2}_{tile&255:D2}";
    var key=$"{map}:{model}:{instance}";result[key]=result.GetValueOrDefault(key)+1;
   }
   if(BitConverter.ToUInt32(r.Read(block+8,4))!=n)throw new Exception("Geometry records changed during capture");
  }
  if(r.Pointer(global)!=manager||BitConverter.ToUInt64(r.Read(manager+0x189d0,8))!=count)throw new Exception("Geometry root changed during capture");
  return result;
 }
}
