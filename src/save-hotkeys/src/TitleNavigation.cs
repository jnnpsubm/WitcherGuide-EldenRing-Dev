using System.Runtime.InteropServices;
namespace EldenSaveHotkeys;
static class TitleNavigation {
 internal static bool ReturnToGame(IntPtr archive){
  var games=Game.LiveProcesses();
  try{
   if(games.Length!=1)return false;
   var hwnd=games[0].MainWindowHandle;if(hwnd==IntPtr.Zero)return false;
   var fg=GetForegroundWindow();if(fg==hwnd)return true;
   if(fg!=archive)return false;
   GetWindowThreadProcessId(hwnd,out var pid);
   return pid==games[0].Id&&SetForegroundWindow(hwnd)&&GetForegroundWindow()==hwnd;
  }catch(InvalidOperationException){return false;}finally{foreach(var p in games)p.Dispose();}
 }
 [DllImport("user32.dll")]static extern bool SetForegroundWindow(IntPtr hwnd);
 // Only the title flow uses this. E is the game's default keyboard confirm key;
 // Enter is deliberately avoided because the user's chat overlay owns Enter.
 public static async Task<bool> Confirm(Game game){
  GetWindowThreadProcessId(GetForegroundWindow(),out var pid);
  if(pid!=game.Process.Id||game.Inspect().loaded)return false;
  var down=new INPUT{type=1,data=new InputUnion{keyboard=new KEYBDINPUT{scan=0x12,flags=0x0008}}};
  var up=down;up.data.keyboard.flags|=0x0002;
  if(SendInput(1,new[]{down},Marshal.SizeOf<INPUT>())!=1)throw new Exception("标题确认按键发送失败");
  await Task.Delay(90);SendInput(1,new[]{up},Marshal.SizeOf<INPUT>());return true;
 }
 [StructLayout(LayoutKind.Sequential)]struct INPUT{public uint type;public InputUnion data;}
 [StructLayout(LayoutKind.Explicit)]struct InputUnion{[FieldOffset(0)]public KEYBDINPUT keyboard;[FieldOffset(0)]public MOUSEINPUT mouse;}
 [StructLayout(LayoutKind.Sequential)]struct KEYBDINPUT{public ushort vk,scan;public uint flags,time;public nuint extra;}
 [StructLayout(LayoutKind.Sequential)]struct MOUSEINPUT{public int x,y;public uint data,flags,time;public nuint extra;}
 [DllImport("user32.dll")]static extern uint SendInput(uint count,INPUT[] input,int size);
 [DllImport("user32.dll")]static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")]static extern uint GetWindowThreadProcessId(IntPtr h,out uint pid);
}
