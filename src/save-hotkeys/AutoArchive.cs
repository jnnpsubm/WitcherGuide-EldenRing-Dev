using System.Text;
using System.Text.Json;
namespace EldenSaveHotkeys;

sealed record AutoEntry(Store Store,Snapshot Snapshot,string Character,string Reasons,string Note="");
static class AutoArchive {
 public static void Tests(){
  var b=new byte[1000001];int h=0x40+10*0x20;BitConverter.GetBytes((long)0x60010).CopyTo(b,h+8);BitConverter.GetBytes((uint)0x300).CopyTo(b,h+16);
  int p=0x310+0x14c+8;b[p+1]=1;Encoding.Unicode.GetBytes("测试角色\0").CopyTo(b,p+10+0x24c);
  if(Character(b,1)!="测试角色"||SafeCharacter(b,0)!="角色槽 1")throw new Exception("Profile identity decoding failed");
  BitConverter.GetBytes(uint.MaxValue).CopyTo(b,0x310+0x14c+4);if(SafeCharacter(b,1)!="角色槽 2")throw new Exception("Malformed profile accepted");
  if(Describe(new[]{new AutoReason("enemy_death","a",1),new AutoReason("item_gain","b",3,"锻造石【１】"),new AutoReason("item_gain","b",2,"锻造石【１】")} )!="击杀 1 个敌人；获得 锻造石【１】 ×5")throw new Exception("Named trigger aggregation failed");
  if(Describe(new[]{new AutoReason("enemy_death","a",1),new AutoReason("boss_flag","12090800",1,"祖灵森林｜击败祖灵之王"),new AutoReason("boss_flag","1",1)})!="击杀 1 个敌人；头目：祖灵森林｜击败祖灵之王；头目：标记 1")throw new Exception("Boss flag trigger description failed");
 }
 public static string SafeCharacter(byte[] data,int slot){try{return Character(data,slot);}catch{return "角色槽 "+(slot+1);}}
 public static string Character(byte[] data,int slot){
  // USER_DATA010 profile summary: variable menu payload, then ten active bytes
  // and ten 0x24c-byte profiles. Same layout as the local read-only er_save.py.
  if(slot is <0 or >9)throw new Exception("角色槽无效");
  var header=0x40+10*0x20;var size=BitConverter.ToInt64(data,header+8);var offset=BitConverter.ToUInt32(data,header+16);
  if(size<0x160||size>0x100000||offset+size>data.Length)throw new Exception("角色摘要边界无效");
  var start=checked((int)offset+16);var p=start+0x14c;
  var menu=BitConverter.ToUInt32(data,p+4);if(menu>size)throw new Exception("角色摘要长度无效");
  p=checked(p+8+(int)menu);if(p+10+10*0x24c>offset+size)throw new Exception("角色摘要不完整");
  if(data[p+slot]!=1)throw new Exception("此角色槽为空");
  var name=Encoding.Unicode.GetString(data,p+10+slot*0x24c,32).Split('\0')[0];
  if(string.IsNullOrWhiteSpace(name)||name.Any(char.IsControl))throw new Exception("角色名无效");
  return name;
 }
 public static List<AutoEntry> Read(out int errors,CancellationToken cancellation=default){
  errors=0;var result=new List<AutoEntry>();var root=Path.Combine(Program.Root,"auto-snapshots");if(!Directory.Exists(root))return result;
  foreach(var slotDir in Directory.GetDirectories(root,"slot-*")){
   if(!int.TryParse(Path.GetFileName(slotDir)[5..],out var slot)||slot is <0 or >9)continue;
   var store=new Store(slotDir,Controller.SavePath,Controller.Guide,true);
   foreach(var dir in Directory.EnumerateDirectories(slotDir))try{
    cancellation.ThrowIfCancellationRequested();
    var snapshot=JsonSerializer.Deserialize<Snapshot>(File.ReadAllText(Path.Combine(dir,"manifest.json")))??throw new Exception("缺少快照");
    if(snapshot.slot!=slot||!string.Equals(store.Folder(snapshot.id),dir,StringComparison.OrdinalIgnoreCase))throw new Exception("快照目录不匹配");
    string character=string.IsNullOrWhiteSpace(snapshot.character)?"角色槽 "+(slot+1):snapshot.character,reason="旧快照未记录触发原因",note="";
    var trigger=Path.Combine(dir,"trigger.json");
    if(File.Exists(trigger)){
     using var doc=JsonDocument.Parse(File.ReadAllText(trigger));var e=doc.RootElement;
     if(e.TryGetProperty("character",out var n)&&n.ValueKind==JsonValueKind.String)character=n.GetString()!;
     if(e.TryGetProperty("note",out var nt)&&nt.ValueKind==JsonValueKind.String)note=nt.GetString()!;
     if(e.TryGetProperty("kind",out var kd)&&kd.ValueKind==JsonValueKind.String&&kd.GetString()=="user_note")reason="手动备注存档";
     else if(e.TryGetProperty("reasons",out var reasons))reason=Describe(reasons.Deserialize<AutoReason[]>()??Array.Empty<AutoReason>());
    }
    // Browsing is metadata-only. RestoreAutomatic validates the selected payload
    // before any title request or merge. Never unpack every legacy save for a name.
    result.Add(new(store,snapshot,character+"（槽 "+(slot+1)+"）",reason,note));
   }catch(OperationCanceledException){throw;}catch{errors++;}
  }
  return result.OrderByDescending(x=>x.Snapshot.at).ToList();
 }
 internal static string Describe(AutoReason[] reasons){
  var kills=reasons.Count(r=>r.kind=="enemy_death");
  var parts=new List<string>();if(kills>0)parts.Add($"击杀 {kills} 个敌人");
  // Claude 2026-10-28: boss defeat flags (KillFlags) are named by the guide step that watches them.
  parts.AddRange(reasons.Where(r=>r.kind=="boss_flag").Select(r=>"头目："+(string.IsNullOrWhiteSpace(r.name)?"标记 "+r.identity:r.name)).Distinct());
  var items=reasons.Where(r=>r.kind=="item_gain").Select(ReasonNames.Resolve).GroupBy(r=>r.identity).Select(g=>(name:g.First().name??("物品 #"+g.Key),quantity:g.Sum(r=>r.quantity))).Where(g=>g.quantity>0);
  parts.AddRange(items.Select(i=>$"获得 {i.name} ×{i.quantity}"));
  if(parts.Count==0)parts.Add("未识别的触发事件");return string.Join("；",parts);
 }
}

sealed class AutoArchiveForm:Form {
 sealed class ArchiveGrid:DataGridView {public ArchiveGrid(){DoubleBuffered=true;}}
 readonly DataGridView grid=new ArchiveGrid(){VirtualMode=true,Dock=DockStyle.Fill,ReadOnly=true,AllowUserToAddRows=false,AllowUserToDeleteRows=false,MultiSelect=false,SelectionMode=DataGridViewSelectionMode.FullRowSelect,AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.Fill,RowHeadersVisible=false};
 List<AutoEntry> entries=new();
 readonly CancellationTokenSource lifetime=new();
 readonly Button refresh=new(){Text="刷新",AutoSize=true};
 bool operating;
 int sortColumn;bool sortAscending;
 readonly Label status=new(){Dock=DockStyle.Bottom,Height=35,Text="正在读取自动快照…"};
 readonly Button restore=new(){Text="恢复选中快照…",AutoSize=true,Enabled=false};
 readonly Func<AutoEntry,Task> restoreAction;readonly Func<string,Task> saveNoted;
 readonly Button noteSave=new(){Text="保存当前进度并备注…",AutoSize=true};
 public AutoArchiveForm(Func<AutoEntry,Task> action,Func<string,Task> saveNotedAction){
  restoreAction=action;saveNoted=saveNotedAction;Text="法环 · 自动存档管理";Width=900;Height=530;MinimumSize=new(720,400);StartPosition=FormStartPosition.CenterScreen;Font=new("Microsoft YaHei UI",10);
  var note=new Label{Text="F11 打开自动存档管理。所有角色合计保留最新 1024 份自动快照（带备注的不计入、不自动删除），触发原因显示物品名称与数量。\n新快照仅保存一个角色及其攻略进度；旧快照也仅提取选中角色恢复，其他角色保留当前数据。F9 读取当前角色的 F5 快照。",Dock=DockStyle.Top,Height=96,Padding=new(10)};
  grid.Columns.Add("at","保存时间（本地）");grid.Columns.Add("character","角色");grid.Columns.Add("note","备注");grid.Columns.Add("reason","触发原因");
  grid.Columns[0].FillWeight=20;grid.Columns[1].FillWeight=18;grid.Columns[2].FillWeight=30;grid.Columns[3].FillWeight=32;grid.Columns[2].DefaultCellStyle.WrapMode=DataGridViewTriState.True;grid.Columns[3].DefaultCellStyle.WrapMode=DataGridViewTriState.True;grid.AutoSizeRowsMode=DataGridViewAutoSizeRowsMode.DisplayedCells;
  grid.Columns[0].AutoSizeMode=DataGridViewAutoSizeColumnMode.None;grid.Columns[0].Width=TextRenderer.MeasureText("2026-11-17 23:59:59",Font).Width+24;
  note.SizeChanged+=(_,_)=>{if(note.ClientSize.Width>note.Padding.Horizontal){var height=TextRenderer.MeasureText(note.Text,note.Font,new Size(note.ClientSize.Width-note.Padding.Horizontal,int.MaxValue),TextFormatFlags.WordBreak).Height+note.Padding.Vertical;if(note.Height!=height)note.Height=height;}};
  foreach(DataGridViewColumn column in grid.Columns)column.SortMode=DataGridViewColumnSortMode.Programmatic;
  grid.Columns[0].HeaderCell.SortGlyphDirection=SortOrder.Descending;
  grid.ColumnHeaderMouseClick+=(_,e)=>{if(e.ColumnIndex<0||loading||operating)return;sortAscending=e.ColumnIndex==sortColumn?!sortAscending:true;sortColumn=e.ColumnIndex;ApplyEntries(SortEntries(entries),metadataErrors);};
  grid.CellValueNeeded+=(_,e)=>{if(e.RowIndex>=0&&e.RowIndex<entries.Count){var row=entries[e.RowIndex];e.Value=e.ColumnIndex switch{0=>row.Snapshot.at.ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss"),1=>row.Character,2=>row.Note,3=>row.Reasons,_=>null};}};
  var bar=new FlowLayoutPanel{Dock=DockStyle.Bottom,Height=48,Padding=new(8)};bar.Controls.Add(noteSave);bar.Controls.Add(restore);bar.Controls.Add(refresh);
  noteSave.Click+=async(_,_)=>{
   var text=NotePrompt.Ask(this);if(text==null)return;
   operating=true;UpdateButtons();status.Text="正在保存当前进度…（请保持游戏运行，角色不要死亡或切换）";
   try{await saveNoted(text);if(!IsDisposed)await Reload();}catch(Exception e){if(!IsDisposed){MessageBox.Show(this,e.Message,"未完成备注存档",MessageBoxButtons.OK,MessageBoxIcon.Error);status.Text=e.Message;}}finally{operating=false;if(!IsDisposed)UpdateButtons();}
  };
  Controls.Add(grid);Controls.Add(status);Controls.Add(bar);Controls.Add(note);
  refresh.Click+=async(_,_)=>await Reload();Shown+=async(_,_)=>await Reload();grid.SelectionChanged+=(_,_)=>UpdateButtons();
  restore.Click+=async(_,_)=>{
   if(loading||operating||SelectedEntry() is not AutoEntry selected)return;
   if(MessageBox.Show(this,$"恢复 {selected.Snapshot.at.ToLocalTime():yyyy-MM-dd HH:mm:ss}\n{selected.Character}\n{(selected.Note.Length>0?"备注："+selected.Note+"\n":"")}{selected.Reasons}\n\n将返回标题，仅合并恢复选中角色和该角色的攻略进度。其他角色、账号设置与内容版本不回退。恢复前会保存事务备份；跨角色时请在标题选择目标角色。确认恢复？","确认恢复自动存档",MessageBoxButtons.OKCancel,MessageBoxIcon.Warning)!=DialogResult.OK)return;
   operating=true;UpdateButtons();status.Text="正在校验并恢复选中的角色，请稍候…";
   try{
    // The user just confirmed in this foreground window. Hand focus back once;
    // never steal it while the user is doing something else during the restore.
    var focused=TitleNavigation.ReturnToGame(Handle);Hide();
    Controller.Log("f11_focus_handoff",new{focused,selected.Snapshot.slot});
    await restoreAction(selected);if(!IsDisposed)Close();
   }catch(Exception e){if(!IsDisposed){Show();status.Text=e.Message;MessageBox.Show(this,e.Message,"未完成恢复",MessageBoxButtons.OK,MessageBoxIcon.Error);}}finally{operating=false;if(!IsDisposed)UpdateButtons();}
  };
 }
 bool loading;
 int metadataErrors;
 List<AutoEntry> SortEntries(List<AutoEntry> rows){
  if(sortColumn==0)return (sortAscending?rows.OrderBy(e=>e.Snapshot.at):rows.OrderByDescending(e=>e.Snapshot.at)).ToList();
  Func<AutoEntry,string> key=e=>sortColumn switch{1=>e.Character,2=>e.Note,_=>e.Reasons};
  return (sortAscending?rows.OrderBy(key,StringComparer.CurrentCulture):rows.OrderByDescending(key,StringComparer.CurrentCulture)).ToList();
 }
 protected override void Dispose(bool disposing){if(disposing){lifetime.Cancel();}base.Dispose(disposing);}
 AutoEntry? SelectedEntry()=>grid.CurrentCell is {RowIndex:var row}&&row>=0&&row<entries.Count?entries[row]:null;
 void UpdateButtons(){restore.Enabled=!loading&&!operating&&SelectedEntry()!=null;refresh.Enabled=!loading&&!operating;noteSave.Enabled=!loading&&!operating;}
 void ApplyEntries(List<AutoEntry> rows,int errors){
  metadataErrors=errors;
  var selected=SelectedEntry();var top=grid.FirstDisplayedScrollingRowIndex;
  grid.SuspendLayout();
  try{
   entries=rows;grid.RowCount=rows.Count;
   if(rows.Count>0){var index=selected==null?-1:rows.FindIndex(e=>e.Snapshot.slot==selected.Snapshot.slot&&e.Snapshot.id==selected.Snapshot.id);grid.CurrentCell=grid[0,Math.Max(0,index)];if(top>=0)grid.FirstDisplayedScrollingRowIndex=Math.Min(top,rows.Count-1);}
   grid.Invalidate();
   foreach(DataGridViewColumn column in grid.Columns)column.HeaderCell.SortGlyphDirection=column.Index==sortColumn?(sortAscending?SortOrder.Ascending:SortOrder.Descending):SortOrder.None;
  }finally{grid.ResumeLayout();}
  status.Text=$"{rows.Count} 份自动快照；{errors} 份元数据异常。恢复前校验角色载荷、旧快照和其他角色隔离。";
 }
 async Task Reload(){if(loading||IsDisposed)return;loading=true;UpdateButtons();status.Text="读取角色和触发记录…";
  var token=lifetime.Token;
  try{var rows=await Task.Run(()=>{var list=AutoArchive.Read(out var errors,token);return(list,errors);},token);if(!IsDisposed&&!token.IsCancellationRequested)ApplyEntries(SortEntries(rows.list),rows.errors);}
  catch(OperationCanceledException)when(token.IsCancellationRequested){}
  catch(Exception e){if(!IsDisposed)status.Text=e.Message;}finally{loading=false;if(!IsDisposed)UpdateButtons();}
 }
}

static class NotePrompt {
 public static string? Ask(IWin32Window owner){
  using var f=new Form{Text="保存当前进度并备注",Width=520,Height=210,FormBorderStyle=FormBorderStyle.FixedDialog,MinimizeBox=false,MaximizeBox=false,StartPosition=FormStartPosition.CenterParent,Font=new("Microsoft YaHei UI",10)};
  var label=new Label{Text=$"备注（读档测试时用来辨认这份存档，最多 {Controller.NoteLimit} 字）：",Left=12,Top=12,Width=480};
  var box=new TextBox{Left=12,Top=40,Width=480,MaxLength=Controller.NoteLimit};
  var ok=new Button{Text="保存",Left=316,Top=90,Width=84,DialogResult=DialogResult.OK};var cancel=new Button{Text="取消",Left=408,Top=90,Width=84,DialogResult=DialogResult.Cancel};
  f.Controls.AddRange(new Control[]{label,box,ok,cancel});f.AcceptButton=ok;f.CancelButton=cancel;
  while(f.ShowDialog(owner)==DialogResult.OK){var t=box.Text.Trim();if(t.Length>0)return t;MessageBox.Show(f,"请输入备注。","备注为空");}
  return null;
 }
}
