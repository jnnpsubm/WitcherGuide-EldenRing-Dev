// Game builds the guide supports (Claude 2026-10-20). 2.7.2.0 (Steam update 2026-10-20 20:10 +08) is a bug-fix patch:
// params/maps/MSB/navmesh unchanged (user audit 20:28); code globals moved +0x3020 (verified: 92/92 fromsoftware-rs mapper
// entries found, RIP-relative xrefs to the moved globals). Data built against 2.7.1.0 stays valid for 2.7.2.0.
static class KnownBuilds {
 public const string V2710="1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891";
 public const string V2720="F9118FEA2CFD8FA3901E8060BFADB1552CB2471771DED8A5B662C4E298FFB328";
 public static bool Has(string? hash)=>string.Equals(hash,V2710,System.StringComparison.OrdinalIgnoreCase)||string.Equals(hash,V2720,System.StringComparison.OrdinalIgnoreCase);
 public static long Rva(string? hash,long v2710,long v2720)=>string.Equals(hash,V2720,System.StringComparison.OrdinalIgnoreCase)?v2720:v2710;
 public static bool IsLive(System.Diagnostics.Process? p){
  if(p==null)return false;
  try{p.Refresh();return !p.HasExited&&p.Threads.Count>0;}catch{return false;}
 }
 public static System.Diagnostics.Process[] LiveGames(){
  var all=System.Diagnostics.Process.GetProcessesByName("eldenring");
  var live=new System.Collections.Generic.List<System.Diagnostics.Process>(all.Length);
  foreach(var p in all){if(IsLive(p))live.Add(p);else p.Dispose();}
  return live.ToArray();
 }
 public static System.Diagnostics.Process? FirstLiveGame(){
  var live=LiveGames();
  if(live.Length==0)return null;
  for(int i=1;i<live.Length;i++)live[i].Dispose();
  return live[0];
 }
}
