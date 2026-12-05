using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection.PortableExecutable;
using System.Runtime.InteropServices;
using System.Security.Cryptography;

namespace GuideTestHud;
// Read-only port of MapForGoblins' world-map probe. See vendor/mapforgoblins-LICENSE.txt.
// Source: quentin452/ERR-MapForGoblins-DLL, re_signatures.hpp / goblin_worldmap_probe.cpp.
sealed record MapView(double panX,double panZ,double zoom,double midX,double midZ,int page,double minU,double minV,double maxU,double maxV);
sealed class MapViewMemory:IDisposable {
 const string Build="1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891";
 readonly Process process;readonly IntPtr handle;readonly long imageBase,menuSlot,cursorVtable;
 public IntPtr GameWindow=>process.MainWindowHandle;
 public MapViewMemory(){
  if(Process.GetProcesses().Any(p=>p.ProcessName.StartsWith("EasyAntiCheat",StringComparison.OrdinalIgnoreCase)))throw new Exception("EAC active");
  var games=KnownBuilds.LiveGames();if(games.Length!=1){foreach(var g in games)g.Dispose();throw new Exception("Game unavailable");}process=games[0];
  var mod=process.MainModule??throw new Exception("Game module unavailable");
  using var stream=File.OpenRead(mod.FileName);if(!KnownBuilds.Has(Convert.ToHexString(SHA256.HashData(stream))))throw new Exception("Map view build unverified");stream.Position=0;
  imageBase=mod.BaseAddress.ToInt64();handle=OpenProcess(0x410,false,process.Id);if(handle==IntPtr.Zero)throw new Exception("Map read access unavailable");
  try{using var pe=new PEReader(stream);var hits=pe.PEHeaders.SectionHeaders.Where(s=>s.Name==".text").SelectMany(s=>Find(Read(imageBase+s.VirtualAddress,s.VirtualSize)).Select(i=>imageBase+s.VirtualAddress+i)).ToArray();
   if(hits.Length!=1)throw new Exception("Map menu signature ambiguous");menuSlot=hits[0]+7+I(hits[0]+3);
   var sections=pe.PEHeaders.SectionHeaders.Where(s=>s.Name==".rdata"||s.Name==".data").Select(s=>(rva:s.VirtualAddress,data:Read(imageBase+s.VirtualAddress,s.VirtualSize))).ToArray();
   var tag=System.Text.Encoding.ASCII.GetBytes(".?AVWorldMapCursorControl@CS@@\0");
   var descriptors=sections.SelectMany(s=>Enumerable.Range(0,s.data.Length-tag.Length).Where(i=>s.data.AsSpan(i,tag.Length).SequenceEqual(tag)).Select(i=>s.rva+i-16)).ToArray();
   if(descriptors.Length!=1)throw new Exception("Map cursor RTTI missing");
   var cols=sections.SelectMany(s=>Enumerable.Range(0,(s.data.Length-24)/4).Select(i=>i*4).Where(i=>BitConverter.ToInt32(s.data,i)==1&&BitConverter.ToInt32(s.data,i+4)==0&&BitConverter.ToInt32(s.data,i+12)==descriptors[0]&&BitConverter.ToInt32(s.data,i+20)==s.rva+i).Select(i=>s.rva+i)).ToArray();
   var vtables=sections.SelectMany(s=>Enumerable.Range(0,(s.data.Length-8)/8).Select(i=>i*8).Where(i=>cols.Any(c=>c==BitConverter.ToInt64(s.data,i)-imageBase)).Select(i=>imageBase+s.rva+i+8)).Distinct().ToArray();
   if(vtables.Length!=1)throw new Exception("Map cursor vtable ambiguous");cursorVtable=vtables[0];
  }catch{Dispose();throw;}
 }
 static int[] Find(byte[] b){var hits=new System.Collections.Generic.List<int>();for(int i=0;i<b.Length-14;i++)if(b[i]==0x48&&b[i+1]==0x8b&&b[i+2]==5&&b[i+7]==0x33&&b[i+8]==0xdb&&b[i+9]==0x48&&b[i+10]==0x89&&b[i+11]==0x74&&b[i+12]==0x24)hits.Add(i);return hits.ToArray();}
 byte[] Read(long a,int n){if(a<0x10000||a>0x7fffffffffff||n<1||n>128*1024*1024)throw new Exception("Invalid map read");var b=new byte[n];if(!ReadProcessMemory(handle,(IntPtr)a,b,(nuint)n,out var read)||read!=(nuint)n)throw new Exception("Map read unavailable");return b;}
 long P(long a)=>BitConverter.ToInt64(Read(a,8));int I(long a)=>BitConverter.ToInt32(Read(a,4));float F(long a)=>BitConverter.ToSingle(Read(a,4));byte B(long a)=>Read(a,1)[0];
 public MapView? ReadView(){
  if(process.HasExited)return null;
  var mm=P(menuSlot);if(B(mm+0xcd)!=7||B(mm+0x104)!=0)return null;
  var dialog=P(P(mm+0x80)+0x10);var cursor=dialog+0x2db0;
  if(P(cursor)!=cursorVtable)throw new Exception($"Map cursor layout mismatch: got {P(cursor)-imageBase:X}, expected {cursorVtable-imageBase:X}");
  var view=P(cursor+0xf0);var raw=Read(view+0x340,0x44);double V(int n)=>BitConverter.ToSingle(raw,n);
  var zoom=V(0x40);var panX=V(0x38);var panZ=V(0x3c);var midX=(V(0)+V(8))/2;var midZ=(V(4)+V(12))/2;
  var page=I(dialog+0xa88)==10?10:B(P(dialog+0x2b68)+0xb8);
  if(!double.IsFinite(zoom)||zoom<0.005||zoom>50||new[]{panX,panZ,midX,midZ}.Any(x=>!double.IsFinite(x)||Math.Abs(x)>1e7)||page is not (0 or 1 or 10))throw new Exception("Map view sanity failed");
  if(P(menuSlot)!=mm||B(mm+0xcd)!=7||P(P(mm+0x80)+0x10)!=dialog)return null;
  return new(panX,panZ,zoom,midX,midZ,page,V(0x10),V(0x14),V(0x18),V(0x1c));
 }
 public void Dispose(){if(handle!=IntPtr.Zero)CloseHandle(handle);process.Dispose();}
 [DllImport("kernel32.dll",SetLastError=true)]static extern IntPtr OpenProcess(uint access,bool inherit,int pid);
 [DllImport("kernel32.dll",SetLastError=true)]static extern bool ReadProcessMemory(IntPtr h,IntPtr a,byte[] b,nuint n,out nuint read);
 [DllImport("kernel32.dll")]static extern bool CloseHandle(IntPtr h);
}
