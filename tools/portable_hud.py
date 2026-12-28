"""Build the portable-only HUD bindings from a local, private snapshot of production sources."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import re


def replace_once(path, before, after):
    text = path.read_text(encoding="utf-8-sig")
    if text.count(before) != 1:
        raise ValueError(f"Portable binding needs review: {path.name} / {before[:72]}")
    path.write_text(text.replace(before, after), encoding="utf8")


def apply_patches(path, patches):
    for before, after in patches:
        replace_once(path, before, after)


def compile_project(project,work):
    env=dict(os.environ,DOTNET_CLI_HOME=str(work/"cli"),NUGET_PACKAGES=str(work/"packages"),
             DOTNET_NOLOGO="1",DOTNET_CLI_TELEMETRY_OPTOUT="1",DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1",
             TEMP=str(work),TMP=str(work))
    conf=work/"NuGet.Config"
    conf.write_text('<configuration><packageSources><clear /></packageSources></configuration>',encoding="utf8")
    subprocess.run(["dotnet","restore",project,"--configfile",conf,"--disable-parallel"],cwd=work,env=env,check=True)
    subprocess.run(["dotnet","build",project,"-c","Release","--no-restore","--disable-build-servers","-m:1",
                    "-p:UseSharedCompilation=false","-p:Deterministic=true","-p:ContinuousIntegrationBuild=true",
                    "-p:DebugType=none","-p:DebugSymbols=false","-o",work/"out"],cwd=work,env=env,check=True)


def build_hotkeys(game,release,output):
    source=game/"outputs/elden-save-hotkeys/src"
    with tempfile.TemporaryDirectory(prefix=".hotkeys-build-",dir=release) as scratch:
        work=Path(scratch)
        src=work/"src"
        src.mkdir()
        for file in source.glob("*.cs"):
            content=file.read_text(encoding="utf-8-sig")
            if file.name=="Controller.cs":
                content,n=re.subn(r'public static string SavePath=>[^\n]*"EldenRing/7656119\d{10}/ER0000\.sl2"\);',
                                  "public static string SavePath => PortableSaveSelection.GetSavePath();",content)
                if n!=1:
                    raise ValueError("Save path binding needs review")
                eager_store='readonly Store store=new(Path.Combine(Program.Root,"snapshots"),SavePath,Guide);'
                if content.count(eager_store)!=1:
                    raise ValueError("Portable Controller store initialization needs review")
                content=content.replace(eager_store,'Store store => new(Path.Combine(Program.Root,"snapshots"),SavePath,Guide);')
                guide='Path.Combine(Program.Root,"../elden-guide-lab")'
                if content.count(guide)!=1:
                    raise ValueError("Portable guide location needs review")
                content=content.replace(guide,'Path.Combine(AppContext.BaseDirectory,"..")')
            elif file.name=="Program.cs":
                content=re.sub(r'EldenSaveHotkeys-7656119\d{10}',"EldenSaveHotkeys-Portable",content)
                sel_anchor='if(args.Contains("--test-single-character"))'
                if content.count(sel_anchor)!=1:
                    raise ValueError("Portable EldenSaveHotkeys Program.cs anchor needs review")
                content=content.replace(sel_anchor,'if(args.Contains("--test-portable-save-selection")){Environment.ExitCode=PortableSaveSelection.RunSelfTest();return;}\n  '+sel_anchor,1)
                run_anchor='ApplicationConfiguration.Initialize();Application.Run(new Host());'
                if content.count(run_anchor)!=1:
                    raise ValueError("Portable EldenSaveHotkeys Application.Run anchor needs review")
                content=content.replace(run_anchor,'ApplicationConfiguration.Initialize();PortableSaveSelection.TryPrepareAtStartup();Application.Run(new Host());',1)
                catch_anchor='}catch(Exception e){File.WriteAllText(Path.Combine(Root,"error.txt"),e.ToString());Environment.ExitCode=1;}}'
                if content.count(catch_anchor)!=1:
                    raise ValueError("Portable EldenSaveHotkeys catch anchor needs review")
                content=content.replace(catch_anchor,'}catch(OperationCanceledException){PortableSaveSelection.LogEvent("INFO","startup picker cancelled by user; exiting cleanly");return;}catch(Exception e){PortableSaveSelection.LogEvent("ERROR",e.ToString());File.WriteAllText(Path.Combine(Root,"error.txt"),e.ToString());Environment.ExitCode=1;}}',1)
            elif file.name=="Store.cs":
                tx_old='Path.Combine(Guide,"../elden-save-hotkeys/restore-transactions")'
                if content.count(tx_old)!=1:
                    raise ValueError("Portable Store.cs restore-transactions path needs review")
                content=content.replace(tx_old,'Path.Combine(Guide,"save-hotkeys/restore-transactions")',1)
            elif file.name=="SingleCharacterTests.cs":
                content=re.sub(r'7656119\d{10}UL',"1UL",content)
            if re.search(r"7656119\d{10}",content):
                raise ValueError(f"Personal identifier remains in {file.name}")
            if file.name in ("Controller.cs","Store.cs") and ("../elden-save-hotkeys/" in content or "../elden-guide-lab" in content):
                raise ValueError(f"Residual dev-only relative path in portable SaveHotkeys {file.name}")
            (src/file.name).write_text(content,encoding="utf8")
        project=src/"SaveHotkeys.csproj"
        shutil.copy2(source/project.name,project)
        shutil.copy2(release/"tools/PortableSaveSelection.cs",src/"PortableSaveSelection.cs")
        compile_project(project,work)
        shutil.copy2(work/"out/EldenSaveHotkeys.dll",output/"EldenSaveHotkeys.dll")


def _apply_i18n_patches(hud):
    apply_patches(hud/"Program.cs", [
        ('if(args.Contains("--self-test")){', 'if(args.Contains("--self-test")){PortableI18n.InSelfTest=true;'),
        ('"已有一个指引 HUD 在运行（同一时间只允许一个，避免重复读取游戏和重复加载组件）。\\n请先关闭正在运行的 HUD，再打开这一份。"',
         'PortableI18n.T("已有一个指引 HUD 在运行（同一时间只允许一个，避免重复读取游戏和重复加载组件）。\\n请先关闭正在运行的 HUD，再打开这一份。","Another GuideTestHud instance is already running.\\nPlease close it before opening a new one.")'),
        ('"向导启动失败："+ex.Message+"\\n\\n详情已写入 hud-trial.jsonl（hud_start_failed）。"',
         'PortableI18n.T("向导启动失败：","Guide failed to start: ")+ex.Message+PortableI18n.T("\\n\\n详情已写入 hud-trial.jsonl（hud_start_failed）。","\\n\\nDetails written to hud-trial.jsonl (hud_start_failed).")'),
        ('  new RouteModeOption("off","关闭"),\n  new RouteModeOption("cyan_arrows","青色箭头"),\n  new RouteModeOption("grace_guidance","赐福模式"),\n  new RouteModeOption("grace_particles","赐福（全粒子）"),\n  new RouteModeOption("starry_grace","星辰导虫（实验）"),',
         '  new RouteModeOption("off",PortableI18n.T("关闭","Off")),\n  new RouteModeOption("cyan_arrows",PortableI18n.T("青色箭头","Cyan Arrows")),\n  new RouteModeOption("grace_guidance",PortableI18n.T("赐福模式","Grace Mode")),\n  new RouteModeOption("grace_particles",PortableI18n.T("赐福（全粒子）","Grace Particles")),\n  new RouteModeOption("starry_grace",PortableI18n.T("星辰导虫（实验）","Starry Trail")),'),
        ('Title="法环攻略 · 固定流程";', 'Title=PortableI18n.T("法环攻略 · 固定流程","ELDEN RING Guide");'),
        ('FontFamily=new FontFamily("Microsoft YaHei UI");', 'FontFamily=PortableI18n.Font;'),
        ('WorldMarkerBridge.LoadSavedUiLanguage(Root);', 'WorldMarkerBridge.LoadSavedUiLanguage(Root);if(PortableI18n.IsEnglish&&!File.Exists(Path.Combine(Root,"ui-language.json")))WorldMarkerBridge.SetEnglishUi(true,Root);'),
        ('readonly Button closeButton=new(){Content="关闭"', 'readonly Button closeButton=new(){Content=PortableI18n.T("关闭","Close")'),
        ('worldToggle.Content="地面：关";', 'worldToggle.Content=PortableI18n.T("地面：关","Ground: Off");'),
        ('readonly Button budgetButton=new(){Content="装备预算"', 'readonly Button budgetButton=new(){Content=PortableI18n.T("装备预算","Gear Budget")'),
        ('Text="固定攻略 · 自动推进"', 'Text=PortableI18n.T("固定攻略 · 自动推进","Fixed Guide · Auto")'),
        ('Header="章节与向导设置"', 'Header=PortableI18n.T("章节与向导设置","Chapters & Settings")'),
        ('state.Text="准备读取…";', 'state.Text=PortableI18n.T("准备读取…","Ready…");'),
        ('stats.Text="不会暂停游戏或抢占键盘焦点";', 'stats.Text=PortableI18n.T("不会暂停游戏或抢占键盘焦点","Read-only · Never steals focus");'),
        ('readonly Button feedbackButton=new(){Content="问题／建议"', 'readonly Button feedbackButton=new(){Content=PortableI18n.T("问题／建议","Feedback")'),
        ('Text="通路箭头："', 'Text=PortableI18n.T("通路箭头：","Route Style: ")'),
        ('hint.Text="等待有效状态快照。";', 'hint.Text=PortableI18n.T("等待有效状态快照。","Waiting for game snapshot…");'),
        ('readonly Button goalDetailsButton=new(){Content="目标详情"', 'readonly Button goalDetailsButton=new(){Content=PortableI18n.T("目标详情","Goal Details")'),
        ('note.Text="正常自动推进，漏检时才手动补推。";', 'note.Text=PortableI18n.T("正常自动推进，漏检时才手动补推。","Auto-advances on completion.");'),
        ('readonly Button backButton=new(){Content="本段概览"', 'readonly Button backButton=new(){Content=PortableI18n.T("本段概览","Overview")'),
        ('next.Content="漏检了，下一步";', 'next.Content=PortableI18n.T("漏检了，下一步","Recheck");'),
        ('readonly Button registryButton=new(){Content="区域清单"', 'readonly Button registryButton=new(){Content=PortableI18n.T("区域清单","Region Index")'),
        ('note.Text="区域清单暂时无法读取："+ex.Message;', 'note.Text=PortableI18n.T("区域清单暂时无法读取：","Unable to load Region Index: ")+ex.Message;'),
        ('restart.Content="开始读取";', 'restart.Content=PortableI18n.T("开始读取","Start");'),
        ('else{state.Text="读取已暂停";hint.Text="点击“开始读取”继续自动推进。";}',
         'else{state.Text=PortableI18n.T("读取已暂停","Paused");hint.Text=PortableI18n.T("点击“开始读取”继续自动推进。","Click Start to resume.");}'),
        ('state.Text="状态过期，暂不推进";next.IsEnabled=false;hint.Text="等待下一次可信快照。";',
         'state.Text=PortableI18n.T("状态过期，暂不推进","Stale snapshot · Paused");next.IsEnabled=false;hint.Text=PortableI18n.T("等待下一次可信快照。","Waiting for fresh snapshot.");'),
        ('restart.Content="暂停读取";next.IsEnabled=false;state.Text="只读连接中…";',
         'restart.Content=PortableI18n.T("暂停读取","Pause");next.IsEnabled=false;state.Text=PortableI18n.T("只读连接中…","Connecting…");'),
        ('state.Text="暂时无法读取，等待加载完成";', 'state.Text=PortableI18n.T("暂时无法读取，等待加载完成","Waiting for game load…");'),
        ('var ptLabel=value.TryGetProperty("playthrough",out var ptEl)&&ptEl.ValueKind==JsonValueKind.Number&&ptEl.TryGetInt32(out var ptv)&&ptv>=1?$"第 {ptv} 周目　":"";\n    stats.Text=$"{ptLabel}生命 {hp} / {max}　等级 {value.GetProperty("level").GetInt32()}　自动监测中";',
         'var ptLabel=value.TryGetProperty("playthrough",out var ptEl)&&ptEl.ValueKind==JsonValueKind.Number&&ptEl.TryGetInt32(out var ptv)&&ptv>=1?PortableI18n.T($"第 {ptv} 周目　",$"NG+{ptv-1}  "):"";\n    stats.Text=PortableI18n.T($"{ptLabel}生命 {hp} / {max}　等级 {value.GetProperty("level").GetInt32()}　自动监测中",$"{ptLabel}HP {hp}/{max}  Lv {value.GetProperty("level").GetInt32()}  Live");'),
        ('if(!closing)state.Text=paused?"读取已暂停":"读取已结束 · 游戏可能已退出";',
         'if(!closing)state.Text=paused?PortableI18n.T("读取已暂停","Paused"):PortableI18n.T("读取已结束 · 游戏可能已退出","Stopped · Game exited");'),
        ('if(!closing){state.Text="读取停止";', 'if(!closing){state.Text=PortableI18n.T("读取停止","Stopped");'),
        ('restart.Content="继续读取";stats.Text=stats.Text.Replace("自动监测中","最后读数，已停止更新");',
         'restart.Content=PortableI18n.T("继续读取","Resume");stats.Text=stats.Text.Replace("自动监测中","最后读数，已停止更新").Replace("  Live","  Idle");'),
    ])

    apply_patches(hud/"FixedGuideUi.cs", [
        ('foreach(var s in fixedGuide.Library.modules.SelectMany(m=>m.steps).Where(s=>s.status=="ready"))Acceptance.Parse(JsonSerializer.Serialize(s.plan),catalog);',
         'foreach(var s in fixedGuide.Library.modules.SelectMany(m=>m.steps).Where(s=>s.status=="ready"))Acceptance.Parse(JsonSerializer.Serialize(s.plan),catalog);\n  PortableI18n.TranslateLibrary(fixedGuide.Library);'),
        ('nearbyToggle=new(){Content="附近物品标记：开"', 'nearbyToggle=new(){Content=PortableI18n.T("附近物品标记：开","Nearby Items: On")'),
        ('worldMarkers?.ToggleNearby();nearbyToggle.Content=worldMarkers?.Settings.nearbyItems==true?"附近物品标记：开":"附近物品标记：关";',
         'worldMarkers?.ToggleNearby();nearbyToggle.Content=worldMarkers?.Settings.nearbyItems==true?PortableI18n.T("附近物品标记：开","Nearby Items: On"):PortableI18n.T("附近物品标记：关","Nearby Items: Off");'),
        ('nearbyToggle.Content=worldMarkers?.Settings.nearbyItems==true?"附近物品标记：开":"附近物品标记：关";\n  nearbyLegend.Visibility',
         'nearbyToggle.Content=worldMarkers?.Settings.nearbyItems==true?PortableI18n.T("附近物品标记：开","Nearby Items: On"):PortableI18n.T("附近物品标记：关","Nearby Items: Off");\n  nearbyLegend.Visibility'),
        ('var archives=new Button{Content="自动存档：选择与恢复…"', 'var archives=new Button{Content=PortableI18n.T("自动存档：选择与恢复…","Auto-Saves: Browse & Restore...")'),
        ('MessageBox.Show(ex.Message,"自动存档管理")', 'MessageBox.Show(ex.Message,PortableI18n.T("自动存档管理","Auto-Save Manager"))'),
        ('var resetSlot=new Button{Content="重置本槽向导（重新核对进度）",Margin=new Thickness(0,3,0,2),ToolTip="清除当前槽位的向导缓存并保留备份，随后按游戏中的真实完成记录重新接续。不会重置游戏进度，也不会影响其他角色槽位。"};',
         'var resetSlot=new Button{Content=PortableI18n.T("重置本槽向导（重新核对进度）","Reset Slot Progress"),Margin=new Thickness(0,3,0,2),ToolTip=PortableI18n.T("清除当前槽位的向导缓存并保留备份，随后按游戏中的真实完成记录重新接续。不会重置游戏进度，也不会影响其他角色槽位。","Clears guide cache for this save slot (backing it up) and re-syncs from live game flags.")};'),
        ('state.Text="等待有效角色槽";', 'state.Text=PortableI18n.T("等待有效角色槽","Waiting for character slot");'),
        ('nearbyLegend.Text="附近80米：◆固定物品　▲怪物掉落　○其他掉落\\n红＝当前目标　蓝＝本段　橙＝后续／回访　白＝未收录　灰＝状态未读"+(nearby.candidates>NearbyCollectibles.Limit?$"\\n仅显示最近{NearbyCollectibles.Limit}处，共{nearby.candidates}处":"")+(nearby.groundState is "ready" or "nearest_64"?"":"\\n掉落来源暂未读到，收录标记仍可显示");',
         'nearbyLegend.Text=PortableI18n.T("附近80米：◆固定物品　▲怪物掉落　○其他掉落\\n红＝当前目标　蓝＝本段　橙＝后续／回访　白＝未收录　灰＝状态未读","Within 80m: ◆Fixed  ▲Enemy Drop  ○Other\\nRed=Active  Blue=Chapter  Orange=Later  White=Unlisted  Gray=Unknown")+(nearby.candidates>NearbyCollectibles.Limit?PortableI18n.T($"\\n仅显示最近{NearbyCollectibles.Limit}处，共{nearby.candidates}处",$"\\nShowing nearest {NearbyCollectibles.Limit} of {nearby.candidates}"):"")+(nearby.groundState is "ready" or "nearest_64"?"":PortableI18n.T("\\n掉落来源暂未读到，收录标记仍可显示","\\nDrop source unread; catalog markers active"));'),
        ('nearbyLegend.ToolTip="标记随实际拾取状态消失；墙后或80米外不显示。橙色包含正常后续顺路收集和明确回访，不代表该物品现在一定无法取得。";',
         'nearbyLegend.ToolTip=PortableI18n.T("标记随实际拾取状态消失；墙后或80米外不显示。橙色包含正常后续顺路收集和明确回访，不代表该物品现在一定无法取得。","Markers clear automatically when looted; hidden behind walls or beyond 80m.");'),
        ('var ptPrefix=fixedGuide.Playthrough is int livePt?$"第 {livePt} 周目 · ":"";',
         'var ptPrefix=fixedGuide.Playthrough is int livePt?PortableI18n.T($"第 {livePt} 周目 · ",$"NG+{livePt-1} · "):"";'),
        ('"manual_wait"=>decision.message,"active"=>PortableFeatures.On("guide_auto_advance")?"攻略进行中 · 完成后自动补位":"手动接续 · 当前目标"',
         '"manual_wait"=>decision.message,"active"=>PortableFeatures.On("guide_auto_advance")?PortableI18n.T("攻略进行中 · 完成后自动补位","Active · Auto-Advancing"):PortableI18n.T("手动接续 · 当前目标","Manual · Active Goal")'),
        ('"waiting"=>"等待角色状态","content_pending"=>"后续路线待补齐","prerequisites_pending"=>"等待前置进度","story_unavailable"=>"当前剧情阶段受限","irreversible_pending"=>"不可逆操作前检查未通过","choice_pending"=>"等你选择剧情分支","visit_return"=>"本次访问完成 · 回返接续","visit_review_required"=>"后续访问流程待复核","guide_complete"=>"本周目已全部收集完毕 · 可以开启新周目",_=>"已编排的目标已完成"',
         '"waiting"=>PortableI18n.T("等待角色状态","Waiting for character"),"content_pending"=>PortableI18n.T("后续路线待补齐","Route pending review"),"prerequisites_pending"=>PortableI18n.T("等待前置进度","Waiting for prerequisites"),"story_unavailable"=>PortableI18n.T("当前剧情阶段受限","Gated by story state"),"irreversible_pending"=>PortableI18n.T("不可逆操作前检查未通过","Irreversible check pending"),"choice_pending"=>PortableI18n.T("等你选择剧情分支","Choose story branch"),"visit_return"=>PortableI18n.T("本次访问完成 · 回返接续","Visit complete · Return"),"visit_review_required"=>PortableI18n.T("后续访问流程待复核","Visit review pending"),"guide_complete"=>PortableI18n.T("本周目已全部收集完毕 · 可以开启新周目","Playthrough 100% Complete"),_=>PortableI18n.T("已编排的目标已完成","Planned goals complete")'),
        ('bufferInfo.Text=decision.kind=="guide_complete"?"全部章节已收齐 · 可以开启新周目":decision.kind=="visit_return"?"返回入口后接续 · 按当前回程指引操作":decision.step!=null?$"显示 {1+Math.Min(2,decision.next.Count)} 条待办 · 按访问顺序接续":"当前没有可下发的待办";',
         'bufferInfo.Text=decision.kind=="guide_complete"?PortableI18n.T("全部章节已收齐 · 可以开启新周目","All chapters complete"):decision.kind=="visit_return"?PortableI18n.T("返回入口后接续 · 按当前回程指引操作","Return to entrance to resume"):decision.step!=null?PortableI18n.T($"显示 {1+Math.Min(2,decision.next.Count)} 条待办 · 按访问顺序接续",$"Showing {1+Math.Min(2,decision.next.Count)} tasks in visit order"):PortableI18n.T("当前没有可下发的待办","No pending tasks");'),
        ('currentCheck.ToolTip="勾选可手动跳过当前目标，接续下一项；不代表自动检测完成。可在“手动跳过记录”撤销。";manualSkipHistory.Content=$"手动跳过记录（{fixedGuide.ManualSkipped.Length}）";',
         'currentCheck.ToolTip=PortableI18n.T("勾选可手动跳过当前目标，接续下一项；不代表自动检测完成。可在“手动跳过记录”撤销。","Check to manually skip this goal (can be undone in Skipped Steps).");manualSkipHistory.Content=PortableI18n.T($"手动跳过记录（{fixedGuide.ManualSkipped.Length}）",$"Skipped Steps ({fixedGuide.ManualSkipped.Length})");'),
        ('(locked?(queued.storyRequires is {Length:>0}?"为保留剧情，先完成：":"需先完成：")+fixedGuide.PrerequisiteNames(queued)+"\\n":"")',
         '(locked?PortableI18n.T(queued.storyRequires is {Length:>0}?"为保留剧情，先完成：":"需先完成：",queued.storyRequires is {Length:>0}?"Story req: ":"Requires: ")+fixedGuide.PrerequisiteNames(queued)+"\\n":"")'),
        ('navigationStatus.Text=worldMarkers?.NavigationStatus??"导航：尚未初始化";',
         'navigationStatus.Text=worldMarkers?.NavigationStatus??PortableI18n.T("导航：尚未初始化","Nav: Initializing");'),
        ('note.Text=decision.kind=="active"?(fixedGuide.HasVisitPlan?"按本次访问顺序推进。":"完成任意一条后自动补位。")+(uncheckedPoints>0?$"本段仍有 {uncheckedPoints} 项待核对，详见概览。":"")+(fixedGuide.PendingReviewTitles.Length>0?"前段待核对点也已保留。":""):decision.message;',
         'note.Text=decision.kind=="active"?PortableI18n.T(fixedGuide.HasVisitPlan?"按本次访问顺序推进。":"完成任意一条后自动补位。",fixedGuide.HasVisitPlan?"Advancing in visit order.":"Auto-advancing on completion.")+(uncheckedPoints>0?PortableI18n.T($"本段仍有 {uncheckedPoints} 项待核对，详见概览。",$" {uncheckedPoints} pending in overview."):"")+(fixedGuide.PendingReviewTitles.Length>0?PortableI18n.T("前段待核对点也已保留。"," Prior pending items kept."):""):decision.message;'),
        ('next.Content="重新核对";next.IsEnabled=true;', 'next.Content=PortableI18n.T("重新核对","Recheck");next.IsEnabled=true;'),
        ('hint.Text+=pickedGrace.state==false?$"\\n中转赐福未激活：{pickedGrace.name}（地图橙色标注）。已从其他路线到达时，无需折返。":$"\\n中转赐福状态未读：{pickedGrace.name}（地图橙色标注）。";',
         'hint.Text+=pickedGrace.state==false?PortableI18n.T($"\\n中转赐福未激活：{pickedGrace.name}（地图橙色标注）。已从其他路线到达时，无需折返。",$"\\nTransit Grace Unlit: {PortableI18n.GraceName(pickedGrace.flag,pickedGrace.name)} (orange on map)."):PortableI18n.T($"\\n中转赐福状态未读：{pickedGrace.name}（地图橙色标注）。",$"\\nTransit Grace Unknown: {PortableI18n.GraceName(pickedGrace.flag,pickedGrace.name)} (orange on map).");'),
        ('if(fixedGuide.CurrentModuleCategorySkippedCount>0)note.Text+=" 本段已按收集筛选跳过 "+fixedGuide.CurrentModuleCategorySkippedCount+" 项。";',
         'if(fixedGuide.CurrentModuleCategorySkippedCount>0)note.Text+=PortableI18n.T(" 本段已按收集筛选跳过 "+fixedGuide.CurrentModuleCategorySkippedCount+" 项。",$" ({fixedGuide.CurrentModuleCategorySkippedCount} filtered out in this section.)");'),
    ])

    apply_patches(hud/"CompactGuideText.cs", [
        ('if(!pickup)return text;', 'if(!pickup)return text;if(PortableI18n.IsEnglish)return text;'),
    ])

    apply_patches(hud/"GuideChoiceUi.cs", [
        ('Content="剧情／结局分支选择"', 'Content=PortableI18n.T("剧情／结局分支选择","Story / Ending Branches")'),
        ('ToolTip="只决定本角色的向导走哪一支；不修改游戏存档或事件旗标，不算完成。游戏里尚未不可逆锁定的分支与结局可随时点击改选。"',
         'ToolTip=PortableI18n.T("只决定本角色的向导走哪一支；不修改游戏存档或事件旗标，不算完成。游戏里尚未不可逆锁定的分支与结局可随时点击改选。","Selects which guide branch to follow for this character without modifying save data.")'),
        ('state.Text="已选择："+option.title;', 'state.Text=PortableI18n.T("已选择：","Selected: ")+option.title;'),
        ('(saved==null?"请选择分支：":"分支选择（未锁定前可随时切换）：")+group.title',
         'PortableI18n.T(saved==null?"请选择分支：":"分支选择（未锁定前可随时切换）：",saved==null?"Choose Branch: ":"Branch (Changeable): ")+group.title'),
        ('Title="本角色 · 剧情／结局分支选择"', 'Title=PortableI18n.T("本角色 · 剧情／结局分支选择","Story / Ending Branch Selection"),FontFamily=PortableI18n.Font'),
        ('Text="这里只决定向导给你走哪一支：不修改游戏存档，不算完成。游戏里已经做出的选择以游戏为准，不能改选。"',
         'Text=PortableI18n.T("这里只决定向导给你走哪一支：不修改游戏存档，不算完成。游戏里已经做出的选择以游戏为准，不能改选。","Only controls guide routing for this character; does not modify game saves or flags.")'),
        ('Content="取消选择（回到未定）"', 'Content=PortableI18n.T("取消选择（回到未定）","Clear Choice")'),
    ])

    apply_patches(hud/"GuideMapOverlay.cs", [
        ('traversalPoints.Add(new(p.GetProperty("id").GetString()!,"","灵魂气流",',
         'traversalPoints.Add(new(p.GetProperty("id").GetString()!,"",PortableI18n.T("灵魂气流","Spiritspring"),'),
        ('Title="法环向导 · 地图标注";', 'Title=PortableI18n.T("法环向导 · 地图标注","WitcherGuide · Map Overlay");'),
        ('selected=SelectPoints(targets.points,ids,sample,compound,primary?.id,pickedGrace?.flag,pickedGrace?.name);selected.AddRange(NpcSummonSigns.MapPoints(primary?.id,summonSigns,sample));',
         'selected=SelectPoints(targets.points,ids,sample,compound,primary?.id,pickedGrace?.flag,pickedGrace?.name);selected.AddRange(NpcSummonSigns.MapPoints(primary?.id,summonSigns,sample));if(PortableI18n.IsEnglish)selected=selected.Select(p=>p.kind=="navigation"?p:p with{title=PortableI18n.MapPointTitle(p)}).ToList();'),
        ('var suffix=FlagState(sample,chosenNav.flag) switch{true=>"（已激活）",false=>"（未激活）",_=>"（未确认激活）"};\n   nonNav.Add(chosenNav with{title=chosenNav.title+suffix});',
         'var suffix=FlagState(sample,chosenNav.flag) switch{true=>PortableI18n.T("（已激活）"," (Lit)"),false=>PortableI18n.T("（未激活）"," (Unlit)"),_=>PortableI18n.T("（未确认激活）"," (Unknown)")};\n   var navTitle=PortableI18n.IsEnglish?PortableI18n.MapPointTitle(chosenNav):chosenNav.title;\n   nonNav.Add(chosenNav with{title=navTitle+suffix});'),
        ('CultureInfo.GetCultureInfo("zh-CN"),FlowDirection.LeftToRight,new Typeface("Microsoft YaHei UI")',
         'CultureInfo.GetCultureInfo(PortableI18n.IsEnglish?"en-US":"zh-CN"),FlowDirection.LeftToRight,new Typeface(PortableI18n.FontName)'),
        ('var info="向导目标 · 青色标注"+(points.Any(p=>p.kind=="npc_summon")?" · 金色为战前可召唤NPC":"")+(points.Any(p=>p.kind is "navigation" or "traversal")?" · 橙色为中转赐福与通路":"")+(interior?" · 洞内物品需进入对应洞窟":"")+(points.Any(p=>p.page!=view.page)?" · 另有目标在其他地图层":"")+(missing>0?$" · {missing} 项暂缺坐标":"");',
         'var info=PortableI18n.T("向导目标 · 青色标注","Guide Targets · Cyan")+(points.Any(p=>p.kind=="npc_summon")?PortableI18n.T(" · 金色为战前可召唤NPC"," · Gold: Summons"):"")+(points.Any(p=>p.kind is "navigation" or "traversal")?PortableI18n.T(" · 橙色为中转赐福与通路"," · Orange: Graces/Paths"):"")+(interior?PortableI18n.T(" · 洞内物品需进入对应洞窟"," · Interior items inside dungeon"):"")+(points.Any(p=>p.page!=view.page)?PortableI18n.T(" · 另有目标在其他地图层"," · Other layer targets"):"")+(missing>0?PortableI18n.T($" · {missing} 项暂缺坐标",$" · {missing} unmapped"):"");'),
    ])

    apply_patches(hud/"BossDetailsUi.cs", [
        ('bossDetailsButton=new(){Content="查看详细"', 'bossDetailsButton=new(){Content=PortableI18n.T("查看详细","Boss Details")'),
        ('var b=new Button{Content="查看详细"', 'var b=new Button{Content=PortableI18n.T("查看详细","Boss Details")'),
        ('if(!bossDetails.TryGetValue(stepId,out var selected))selected=new(stepId,step?.title??"Boss",fixedGuide.Module.title,new[]{step?.plan?.instruction??"专属攻略尚待补充。"},Array.Empty<BossVariant>(),"待核对","抗性数据尚未核定，不显示猜测数值。");',
         'if(!bossDetails.TryGetValue(stepId,out var selected))selected=new(stepId,step?.title??"Boss",fixedGuide.Module.title,new[]{step?.plan?.instruction??PortableI18n.T("专属攻略尚待补充。","Boss strategy pending.")},Array.Empty<BossVariant>(),PortableI18n.T("待核对","Pending"),PortableI18n.T("抗性数据尚未核定，不显示猜测数值。","Resistance data pending."));selected=PortableI18n.TranslateBossDetail(selected);'),
        ('Text="Boss 详细攻略",FontSize=24', 'Text=PortableI18n.T("Boss 详细攻略","Boss Strategy & Resistances"),FontSize=24'),
        ('void Render(BossDetail boss){', 'void Render(BossDetail boss){\n   boss=PortableI18n.TranslateBossDetail(boss);'),
        ('Text("打法",19,Brushes.Gold);', 'Text(PortableI18n.T("打法","Strategy"),19,Brushes.Gold);'),
        ('Text("遭遇个体 "+(Array.IndexOf(boss.variants,variant)+1)', 'Text(PortableI18n.T("遭遇个体 ","Phase / Variant ")+(Array.IndexOf(boss.variants,variant)+1)'),
        ('Text("伤害属性｜基础减伤越低越有利，负值表示易伤",17,Brushes.Gold);',
         'Text(PortableI18n.T("伤害属性｜基础减伤越低越有利，负值表示易伤","Damage Negations (Lower is better; negative = weak)"),17,Brushes.Gold);'),
        ('Text("异常状态",17,Brushes.Gold);', 'Text(PortableI18n.T("异常状态","Status Resistances"),17,Brushes.Gold);'),
        ('Title="Boss 详细攻略",Width=720,Height=780,MinWidth=520,MinHeight=450,Owner=this,ShowActivated=false,Topmost=true,Content=panel,Background=new SolidColorBrush(Color.FromRgb(24,31,42)),Foreground=Brushes.White,FontFamily=new FontFamily("Microsoft YaHei UI")',
         'Title=PortableI18n.T("Boss 详细攻略","Boss Strategy & Resistances"),Width=720,Height=780,MinWidth=520,MinHeight=450,Owner=this,ShowActivated=false,Topmost=true,Content=panel,Background=new SolidColorBrush(Color.FromRgb(24,31,42)),Foreground=Brushes.White,FontFamily=PortableI18n.Font'),
        ('return "当前装备读数暂不可用，以下为该遭遇的固定攻略与基础抗性。";',
         'return PortableI18n.T("当前装备读数暂不可用，以下为该遭遇的固定攻略与基础抗性。","Live equipment unread; showing fixed strategy and base resistances.");'),
        ('if(fang==0)return "以下为该遭遇的固定攻略与基础抗性。当前武器的专属建议尚未编排。";',
         'if(fang==0)return PortableI18n.T("以下为该遭遇的固定攻略与基础抗性。当前武器的专属建议尚未编排。","Showing fixed strategy and base resistances for this encounter.");'),
    ])

    apply_patches(hud/"PreparationUi.cs", [
        ('preparationSummary.Text="装备预算：资料尚未就绪";', 'preparationSummary.Text=PortableI18n.T("装备预算：资料尚未就绪","Gear Budget: Data unavailable");'),
        ('Content="预留下一次当前右手武器强化费用"', 'Content=PortableI18n.T("预留下一次当前右手武器强化费用","Reserve runes for next right-hand weapon upgrade")'),
        ('Text="额外保留卢恩（用于角色升级、补给等）"', 'Text=PortableI18n.T("额外保留卢恩（用于角色升级、补给等）","Additional Rune Reserve (levels, supplies, etc.)")'),
        ('Content="保存预留设置"', 'Content=PortableI18n.T("保存预留设置","Save Reserve")'),
        ('error.Text="请输入0至999999999之间的卢恩数。";', 'error.Text=PortableI18n.T("请输入0至999999999之间的卢恩数。","Enter a value between 0 and 999999999.");'),
        ('error.Text="已保存；只影响预算提示，不会花费卢恩。";', 'error.Text=PortableI18n.T("已保存；只影响预算提示，不会花费卢恩。","Saved (display-only; never spends runes).");'),
        ('Title="装备与卢恩预算"', 'Title=PortableI18n.T("装备与卢恩预算","Equipment & Rune Budget")'),
        ('FontFamily=new FontFamily("Microsoft YaHei UI")', 'FontFamily=PortableI18n.Font'),
    ])

    apply_patches(hud/"PreparationAdvisor.cs", [
        ('return new(false,"装备预算：等待新鲜读数","数据已过期，不以旧卢恩数安排购物。");',
         'return new(false,PortableI18n.T("装备预算：等待新鲜读数","Gear Budget: Stale snapshot"),PortableI18n.T("数据已过期，不以旧卢恩数安排购物。","Snapshot expired; waiting for fresh rune read."));'),
        ('return new(false,"装备预算：状态未知","当前没有可核对的装备与随身库存读数。");',
         'return new(false,PortableI18n.T("装备预算：状态未知","Gear Budget: Unknown"),PortableI18n.T("当前没有可核对的装备与随身库存读数。","Equipment and inventory data unavailable."));'),
        ('return new(true,$"{weaponName} · {(allWeights?$"负重 {weight:0.0}"+(weightType==2?"（中）":""):"负重未知")}\\n卢恩 {runes} · 强化预留 {reserve} · 可购物 {budget}",string.Join("\\n",lines),runes,reserve,budget,allWeights?weight:null,limit);',
         'return new(true,PortableI18n.T($"{weaponName} · {(allWeights?$"负重 {weight:0.0}"+(weightType==2?"（中）":""):"负重未知")}\\n卢恩 {runes} · 强化预留 {reserve} · 可购物 {budget}",$"{weaponName} · {(allWeights?$"Load {weight:0.0}"+(weightType==2?" (Med)":""):"Load Unknown")}\\nRunes {runes} · Upgrade {reserve} · Spendable {budget}"),string.Join("\\n",lines),runes,reserve,budget,allWeights?weight:null,limit);'),
    ])

    apply_patches(hud/"RouteSafetyUi.cs", [
        ('Content="机关／不可逆检查"', 'Content=PortableI18n.T("机关／不可逆检查","Safety & Progression Check")'),
        ('var text="尚不能确认王城或 DLC 全收集完成。此页的地区提醒已启用；具体晚期机关顺序及逐件受影响清单仍待编排。\\n\\n"+string.Join("\\n\\n",entries.Select(e=>e.GetProperty("title").GetString()+"\\n"+e.GetProperty("warning").GetString()+"\\n检查状态：受影响清单未完整核对"));',
         'var text=PortableI18n.T("尚不能确认王城或 DLC 全收集完成。此页的地区提醒已启用；具体晚期机关顺序及逐件受影响清单仍待编排。\\n\\n","Progression safety reminders active:\\n\\n")+string.Join("\\n\\n",entries.Select(e=>{var id=e.TryGetProperty("id",out var idEl)?idEl.GetString():null;var (t,w)=PortableI18n.TranslateSafetyPolicy(id,e.GetProperty("title").GetString()??"",e.GetProperty("warning").GetString()??"");return t+"\\n"+w;}));'),
        ('MessageBox.Show(this,text,"机关与不可逆操作检查",MessageBoxButton.OK,MessageBoxImage.Warning);',
         'MessageBox.Show(this,text,PortableI18n.T("机关与不可逆操作检查","Safety & Irreversible Check"),MessageBoxButton.OK,MessageBoxImage.Warning);'),
        ('var warnings=SafetyPolicies().Where(e=>e.GetProperty("maps").EnumerateArray().Any(m=>m.GetString()==currentMap)).Select(e=>e.GetProperty("title").GetString()+"："+e.GetProperty("warning").GetString()).ToArray();',
         'var warnings=SafetyPolicies().Where(e=>e.GetProperty("maps").EnumerateArray().Any(m=>m.GetString()==currentMap)).Select(e=>{var id=e.TryGetProperty("id",out var idEl)?idEl.GetString():null;var (t,w)=PortableI18n.TranslateSafetyPolicy(id,e.GetProperty("title").GetString()??"",e.GetProperty("warning").GetString()??"");return t+": "+w;}).ToArray();'),
    ])

    apply_patches(hud/"ManualGuideSkipUi.cs", [
        ('Content="手动跳过记录",Margin=new Thickness(0,3,0,2),ToolTip="仅影响本角色的向导顺序；可撤销并返回目标，不修改游戏存档或事件旗标。"',
         'Content=PortableI18n.T("手动跳过记录","Skipped Steps"),Margin=new Thickness(0,3,0,2),ToolTip=PortableI18n.T("仅影响本角色的向导顺序；可撤销并返回目标，不修改游戏存档或事件旗标。","Affects only this character\'s guide queue; never writes game saves or flags.")'),
        ('state.Text="已手动跳过，正在接续下一目标";', 'state.Text=PortableI18n.T("已手动跳过，正在接续下一目标","Skipped; advancing to next goal");'),
        ('Title="本角色 · 手动跳过记录"', 'Title=PortableI18n.T("本角色 · 手动跳过记录","Skipped Steps (This Character)"),FontFamily=PortableI18n.Font'),
        ('Text="这些目标仅由玩家跳过，不计为自动检测完成。撤销后返回该章节重新核对。"',
         'Text=PortableI18n.T("这些目标仅由玩家跳过，不计为自动检测完成。撤销后返回该章节重新核对。","Manually skipped steps are not counted as completed. Undo to resume checking them.")'),
        ('Content="撤销跳过并返回"', 'Content=PortableI18n.T("撤销跳过并返回","Undo Skip & Return")'),
    ])

    apply_patches(hud/"RegionalOverview.cs", [
        ('Title="区域清单 · 当前已编排攻略"', 'Title=PortableI18n.T("区域清单 · 当前已编排攻略","Region Index · Planned Guide")'),
        ('FontFamily=new FontFamily("Microsoft YaHei UI")', 'FontFamily=PortableI18n.Font'),
        ('Content="更多攻略资料（本体＋DLC）"', 'Content=PortableI18n.T("更多攻略资料（本体＋DLC）","More References (Base + DLC)")'),
        ('Content="查看对应章节"', 'Content=PortableI18n.T("查看对应章节","Jump to Chapter")'),
    ])

    apply_patches(hud/"GuideReferences.cs", [
        ('Title="攻略资料库 · 本体与黄金树幽影"', 'Title=PortableI18n.T("攻略资料库 · 本体与黄金树幽影","Reference Library · Base & Shadow of the Erdtree")'),
        ('FontFamily=new FontFamily("Microsoft YaHei UI")', 'FontFamily=PortableI18n.Font'),
    ])

    _tc_txt = (hud/"TrajectoryControls.cs").read_text(encoding="utf-8-sig")
    if 'ToolTip="只开关角色实走轨迹采集（写入 field-traces）。' in _tc_txt:
        apply_patches(hud/"TrajectoryControls.cs", [
            ('enabled?"角色实走记录：开":"角色实走记录：关"',
             'enabled?PortableI18n.T("角色实走记录：开","Trace Recording: On"):PortableI18n.T("角色实走记录：关","Trace Recording: Off")'),
            ('ToolTip="只开关角色实走轨迹采集（写入 field-traces）。不影响目标检测、自动推进、导航、反馈或 Probe。关闭后不再新增采样或导出；已有记录保留。开启后按原语义续记。"',
             'ToolTip=PortableI18n.T("只开关角色实走轨迹采集（写入 field-traces）。不影响目标检测、自动推进、导航、反馈或 Probe。关闭后不再新增采样或导出；已有记录保留。开启后按原语义续记。","Toggles local trajectory trace capture only.")'),
        ])

    apply_patches(hud/"NearestGraceAdvice.cs", [
        ('if(choice==null)return "最近可达赐福：待核实";\n  if(choice.state==true)return choice.skippedInactiveName!=null?"最近已激活赐福："+choice.name+"（最近「"+choice.skippedInactiveName+"」未激活，已切换）":"最近已激活赐福："+choice.name+"（已激活）";\n  return choice.state==false?"最近可达赐福："+choice.name+"（尚未激活，附近暂无已激活赐福）":"最近可达赐福："+choice.name+"（激活状态未知，仅供参考）";',
         'if(choice==null)return PortableI18n.T("最近可达赐福：待核实","Nearest Grace: Pending");\n  var gName=PortableI18n.GraceName(choice.flag,choice.name);\n  if(choice.state==true)return choice.skippedInactiveName!=null?PortableI18n.T("最近已激活赐福："+choice.name+"（最近「"+choice.skippedInactiveName+"」未激活，已切换）",$"Nearest Lit Grace: {gName} (nearest unlit skipped)"):PortableI18n.T("最近已激活赐福："+choice.name+"（已激活）",$"Nearest Lit Grace: {gName} (Lit)");\n  return choice.state==false?PortableI18n.T("最近可达赐福："+choice.name+"（尚未激活，附近暂无已激活赐福）",$"Nearest Grace: {gName} (Unlit)"):PortableI18n.T("最近可达赐福："+choice.name+"（激活状态未知，仅供参考）",$"Nearest Grace: {gName} (State unknown)");'),
    ])

    apply_patches(hud/"WorldMarkerBridge.cs", [
        ('internal static bool IsEnglishUi(){',
         'internal static bool IsEnglishUi(){if(!PortableI18n.InSelfTest)return PortableI18n.IsEnglish;'),
        ('var reg=string.IsNullOrWhiteSpace(route?.ernavRegion)?"":"·"+route!.ernavRegion;',
         'var regName=en?PortableI18n.RegionTitle(route?.ernavRegion):route?.ernavRegion; var reg=string.IsNullOrWhiteSpace(regName)?"":(en?" · ":"·")+regName;'),
        ('return !Settings.pathDots?"导航：已关闭":!Connected?$"导航：等待绘制组件连接 · {connectionSeconds:0} 秒":renderReason=="game_not_foreground"?$"导航：游戏在后台 · {(Environment.TickCount64-renderReasonSince)/1000d:0} 秒":offline.WaitReason.Length>0?$"导航：{offline.WaitReason} · {offline.WaitSeconds:0} 秒":offline.State=="planning"?$"导航：正在计算 · {offline.PlanningSeconds:0} 秒"+(curRoute!=null?$" · 保留有效路线 {badge}":""):offline.State=="travel_handoff"?"导航：需先完成接驳 · "+(offline.TravelHint??""):offline.State=="ready"?(transitionKind=="upper_wall_approach"?$"导航 {badge}：仅入口段已生成，尚未到物品{distSuffix}":$"导航 {badge}：路线已生成{distSuffix}"):offline.State=="no_active_target"?$"导航：当前没有待前往目标 · {offline.StateSeconds:0} 秒":offline.State=="not_requested"?$"导航：等待当前位置／目标 · {offline.StateSeconds:0} 秒":"导航："+RouteHint;',
         'return !Settings.pathDots?PortableI18n.T("导航：已关闭","Nav: Off"):!Connected?PortableI18n.T($"导航：等待绘制组件连接 · {connectionSeconds:0} 秒",$"Nav: Connecting DX12 overlay · {connectionSeconds:0}s"):renderReason=="game_not_foreground"?PortableI18n.T($"导航：游戏在后台 · {(Environment.TickCount64-renderReasonSince)/1000d:0} 秒",$"Nav: Game in background · {(Environment.TickCount64-renderReasonSince)/1000d:0}s"):offline.WaitReason.Length>0?PortableI18n.T($"导航：{offline.WaitReason} · {offline.WaitSeconds:0} 秒",$"Nav: {offline.WaitReason} · {offline.WaitSeconds:0}s"):offline.State=="planning"?PortableI18n.T($"导航：正在计算 · {offline.PlanningSeconds:0} 秒"+(curRoute!=null?$" · 保留有效路线 {badge}":""),$"Nav: Planning · {offline.PlanningSeconds:0}s"+(curRoute!=null?$" · Holding {badge}":"")):offline.State=="travel_handoff"?PortableI18n.T("导航：需先完成接驳 · ","Nav: Travel handoff · ")+(PortableI18n.TranslateTravelHint(offline.TravelHint,offline.TravelGrace?.flag,offline.TravelGrace?.name)??""):offline.State=="ready"?(transitionKind=="upper_wall_approach"?PortableI18n.T($"导航 {badge}：仅入口段已生成，尚未到物品{distSuffix}",$"Nav {badge}: Entrance approach only{distSuffix}"):PortableI18n.T($"导航 {badge}：路线已生成{distSuffix}",$"Nav {badge}: Route ready{distSuffix}")):offline.State=="no_active_target"?PortableI18n.T($"导航：当前没有待前往目标 · {offline.StateSeconds:0} 秒",$"Nav: No active target · {offline.StateSeconds:0}s"):offline.State=="not_requested"?PortableI18n.T($"导航：等待当前位置／目标 · {offline.StateSeconds:0} 秒",$"Nav: Waiting for position/target · {offline.StateSeconds:0}s"):PortableI18n.T("导航：","Nav: ")+RouteHint;'),
        ('public string RouteHint{get{',
         'public string RouteHint => PortableI18n.TranslateRouteHint(RouteHintZh);\n string RouteHintZh{get{'),
        ('if(Settings.pathDots&&offline.State=="travel_handoff")return offline.TravelHint??"按本步骤提示前往中转赐福，抵达后继续导航。";',
         'if(Settings.pathDots&&offline.State=="travel_handoff")return PortableI18n.TranslateTravelHint(offline.TravelHint,offline.TravelGrace?.flag,offline.TravelGrace?.name)??PortableI18n.T("按本步骤提示前往中转赐福，抵达后继续导航。","Fast travel to the recommended Site of Grace, then follow ground guidance.");'),
        ('if(Settings.pathDots&&offline.Current?.operation is string operation)return operation;',
         'if(Settings.pathDots&&offline.Current?.operation is string operation)return PortableI18n.TranslateOperationHint(operation)??operation;'),
    ])

    apply_patches(hud/"OfflineNavigator.cs", [
        ('return action.instruction??"骑上托雷特，在标记处起跳并使用二段跳，沿连续箭头落到登记的平台。";',
         'return PortableI18n.TranslateOperationHint(action.instruction)??PortableI18n.T("骑上托雷特，在标记处起跳并使用二段跳，沿连续箭头落到登记的平台。","Mount Torrent and double-jump at the marker onto the indicated ledge.");'),
        ('if(map.Length!=12){Waiting("等待有效地图与位置");return;}if(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()-status.GetProperty("atMs").GetInt64()>2500){Waiting("等待位置数据恢复更新");return;}',
         'if(map.Length!=12){Waiting(PortableI18n.T("等待有效地图与位置","Waiting for valid map & position"));return;}if(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()-status.GetProperty("atMs").GetInt64()>2500){Waiting(PortableI18n.T("等待位置数据恢复更新","Waiting for position updates"));return;}'),
        ('if(start.Length!=3||start.Any(v=>!float.IsFinite(v))){Waiting("当前位置数据无效");return;}',
         'if(start.Length!=3||start.Any(v=>!float.IsFinite(v))){Waiting(PortableI18n.T("当前位置数据无效","Invalid player position"));return;}'),
        ('if(status.GetProperty("state").GetString() is "menu_or_loading" or "combat_hidden"){Waiting("等待菜单、加载或战斗结束");return;}',
         'if(status.GetProperty("state").GetString() is "menu_or_loading" or "combat_hidden"){Waiting(PortableI18n.T("等待菜单、加载或战斗结束","Paused during menu, loading, or combat"));return;}'),
        ('Waiting("等待上一项寻路请求退出");',
         'Waiting(PortableI18n.T("等待上一项寻路请求退出","Waiting for previous route request"));'),
        ('Waiting("等待位置读取恢复（"+ex.GetType().Name+"）");',
         'Waiting(PortableI18n.T("等待位置读取恢复（","Waiting for position read (")+ex.GetType().Name+PortableI18n.T("）",")"));'),
    ])

    if (hud/"CollectionFilter.cs").is_file():
        apply_patches(hud/"CollectionFilter.cs", [
            ('Content = "收集范围筛选…"', 'Content = PortableI18n.T("收集范围筛选…", "Collection Filter...")'),
            ('collectionFilterButton.ToolTip = "勾选或跳过特定类型的收集目标（主线／支线／门机关与前置依赖始终受保护）。";',
             'collectionFilterButton.ToolTip = PortableI18n.T("勾选或跳过特定类型的收集目标（主线／支线／门机关与前置依赖始终受保护）。", "Select or skip optional collection categories (story, quests, and doors stay protected).");'),
            ('MessageBox.Show(this, "请先读取有效角色存档槽后再调整收集范围。", "收集范围筛选", MessageBoxButton.OK, MessageBoxImage.Information);',
             'MessageBox.Show(this, PortableI18n.T("请先读取有效角色存档槽后再调整收集范围。", "Load an active character save slot before changing collection filters."), PortableI18n.T("收集范围筛选", "Collection Filter"), MessageBoxButton.OK, MessageBoxImage.Information);'),
            ('Text = "自定义本角色需要向导提示的收集分类（不修改游戏存档，仅跳过不关心类别；任何前置／开门／支线依赖自动保留）。",',
             'Text = PortableI18n.T("自定义本角色需要向导提示的收集分类（不修改游戏存档，仅跳过不关心类别；任何前置／开门／支线依赖自动保留）。", "Choose collection categories for this character (save file untouched; story, door, and prerequisite steps stay protected)."),'),
            ('Content = preset.title,', 'Content = PortableI18n.IsEnglish && !string.IsNullOrWhiteSpace(preset.titleEn) ? preset.titleEn : preset.title,'),
            ('Content = $"{c.title}（{cnt} 项）",',
             'Content = PortableI18n.T($"{c.title}（{cnt} 项）", $"{(string.IsNullOrWhiteSpace(c.titleEn) ? c.title : c.titleEn)} ({cnt})"),'),
            ('Text = c.description,',
             'Text = PortableI18n.IsEnglish && !string.IsNullOrWhiteSpace(c.descriptionEn) ? c.descriptionEn : c.description,'),
            ('var btnSave = new Button { Content = "确认应用筛选",',
             'var btnSave = new Button { Content = PortableI18n.T("确认应用筛选", "Apply Filter"),'),
            ('Title = "本角色 · 收集范围自定义筛选",',
             'Title = PortableI18n.T("本角色 · 收集范围自定义筛选", "Character · Collection Filter"),'),
            ('$"重新勾选分类后，将恢复提示：前序章节 {earlier} 项待补收、当前及后续章节 {later} 项未完成目标（不会重置已完成记录）。\\n是否立即生效？",\n     "变更影响预览",',
             'PortableI18n.T($"重新勾选分类后，将恢复提示：前序章节 {earlier} 项待补收、当前及后续章节 {later} 项未完成目标（不会重置已完成记录）。\\n是否立即生效？", $"Enabling this category will restore {earlier} earlier and {later} current/upcoming items (completed records stay untouched).\\nApply now?"),\n     PortableI18n.T("变更影响预览", "Preview Changes"),'),
        ])


def _apply_portable_feedback_patches(hud):
    """Redirect portable HUD feedback to sanitized single-file .wgfb.zip packages in <installDir>\\user-feedback\\."""
    fb = hud / "Feedback.cs"
    apply_patches(fb, [
        ('AddIssueSubmitControls(labelPanel);AddRelatedControls(labelPanel);',
         '/* portable: standalone sanitized .wgfb.zip export only */'),
        ('footer.Children.Add(new TextBlock{Text=UiI18n.T("附带当前角色存档、游戏截图、攻略截图及目标、位置、路线和日志。\\n可在“截图预览”检查采集状态；反馈保存在项目本地。","Attaches character snapshot, game & HUD screenshots, active goal, coordinates, route, and logs.\\nInspect captures in \'Screenshot Preview\'; feedback is saved locally."),',
         'footer.Children.Add(new TextBlock{Text=UiI18n.T("提交后将在安装目录 user-feedback\\\\ 生成脱敏反馈包（.wgfb.zip，含截图与路线诊断，不含存档与 SteamID），方便直接发送给我们。","Exports a sanitized .wgfb.zip package (screenshots & route diagnostics, no save files or SteamID) to user-feedback\\\\ for easy sharing."),'),
        ('var folder=new Button{Content=UiI18n.T("打开反馈文件夹","Open Folder"),Padding=new Thickness(12,6,12,6),Margin=new Thickness(0,0,12,6)};folder.Click+=(_,_)=>{var path=(history.SelectedItem as FeedbackEntry)?.folder??store.Root;Directory.CreateDirectory(path);Process.Start(new ProcessStartInfo("explorer.exe",\'"\'+path+\'"\'){UseShellExecute=true});};',
         'var folder=new Button{Content=UiI18n.T("打开用户反馈目录","Open user-feedback"),Padding=new Thickness(12,6,12,6),Margin=new Thickness(0,0,12,6)};folder.Click+=(_,_)=>{var path=PortableFeedback.ResolveOutputDir(Hud.Root);Directory.CreateDirectory(path);Process.Start(new ProcessStartInfo("explorer.exe",\'"\'+path+\'"\'){UseShellExecute=true});};'),
        ('bar.Children.Add(load);AddIssueHistoryButtons(bar);',
         'var copyId=new Button{Content=UiI18n.T("复制单号","Copy ID"),Padding=new Thickness(12,6,12,6),Margin=new Thickness(0,0,12,6)};copyId.Click+=(_,_)=>{if(history.SelectedItem is FeedbackEntry e)Clipboard.SetText(e.id);};bar.Children.Add(copyId);'),
        ('bar.Children.Add(withdraw);bar.Children.Add(accept);',
         'var portableWithdraw=new Button{Content=UiI18n.T("撤回","Withdraw"),Padding=new Thickness(12,6,12,6),Margin=new Thickness(0,0,12,6),IsEnabled=false};portableWithdraw.Click+=(_,_)=>{if(history.SelectedItem is not FeedbackEntry e)return;try{var updated=e.status==FeedbackStore.Withdrawn?PortableFeedback.RestorePackage(e.folder):PortableFeedback.WithdrawPackage(e.folder);Refresh();history.SelectedItem=(history.ItemsSource as IEnumerable<FeedbackEntry>)?.FirstOrDefault(x=>x.id==updated.id);status.Text=updated.status==FeedbackStore.Withdrawn?UiI18n.T($"已撤回反馈包 {updated.id}（已移出 user-feedback\\\\）",$"Withdrew feedback package {updated.id} (moved out of user-feedback\\\\)"):UiI18n.T($"已取消撤回 {updated.id}（已恢复到 user-feedback\\\\）",$"Restored feedback package {updated.id} to user-feedback\\\\");}catch(Exception ex){status.Text=UiI18n.T("撤回操作失败：","Withdraw failed: ")+ex.Message;}};bar.Children.Add(portableWithdraw);'),
        ('detail.Text=UiI18n.T($"反馈单号：{e.id}\\n{e.createdAt.LocalDateTime:yyyy-MM-dd HH:mm:ss}\\n{e.kind} · {e.status}{marked}\\n优先级：{FeedbackStore.PriorityLabel(e.priority)}\\n周目：{FeedbackStore.PlaythroughLabel(e.playthrough)}\\n类别：{catDisplay}{graceLine}{saveAccLine}\\n目标：{e.goal}\\n\\n{e.description}\\n\\n处理说明：{e.response??"尚未处理"}{optional}\\n\\n角色存档：{FeedbackCharacter.Text(e.folder)}\\n\\n附件位置：\\n{e.folder}",$"Ticket ID: {e.id}\\n{e.createdAt.LocalDateTime:yyyy-MM-dd HH:mm:ss}\\n{FeedbackStore.KindLabel(e.kind)} · {FeedbackStore.StatusLabel(e.status)}{marked}\\nPriority: {FeedbackStore.PriorityLabel(e.priority)}\\nCycle: {FeedbackStore.PlaythroughLabel(e.playthrough)}\\nCategory: {catDisplay}{graceLine}{saveAccLine}\\nGoal: {e.goal}\\n\\n{e.description}\\n\\nResponse: {e.response??"Pending"}{optional}\\n\\nCharacter Save: {FeedbackCharacter.Text(e.folder)}\\n\\nLocation:\\n{e.folder}");load.IsEnabled=FeedbackCharacter.Loadable(e.folder);',
         'var isW=e.status==FeedbackStore.Withdrawn;var stText=isW?UiI18n.T("用户撤回（已移出待发目录）","Withdrawn (moved out of user-feedback)"):UiI18n.T("已脱敏导出","Sanitized Export");detail.Text=UiI18n.T($"反馈包编号：{e.id}\\n{e.createdAt.LocalDateTime:yyyy-MM-dd HH:mm:ss}\\n{e.kind} · {stText}\\n优先级：{FeedbackStore.PriorityLabel(e.priority)}\\n周目：{FeedbackStore.PlaythroughLabel(e.playthrough)}\\n类别：{catDisplay}{graceLine}{saveAccLine}\\n目标：{e.goal}\\n\\n{e.description}\\n\\n反馈包路径：\\n{e.folder}",$"Package ID: {e.id}\\n{e.createdAt.LocalDateTime:yyyy-MM-dd HH:mm:ss}\\n{FeedbackStore.KindLabel(e.kind)} · {stText}\\nPriority: {FeedbackStore.PriorityLabel(e.priority)}\\nCycle: {FeedbackStore.PlaythroughLabel(e.playthrough)}\\nCategory: {catDisplay}{graceLine}{saveAccLine}\\nGoal: {e.goal}\\n\\n{e.description}\\n\\nArchive path:\\n{e.folder}");portableWithdraw.Content=isW?UiI18n.T("取消撤回","Undo Withdraw"):UiI18n.T("撤回","Withdraw");portableWithdraw.IsEnabled=File.Exists(e.folder);'),
        ('}else{load.IsEnabled=false;withdraw.IsEnabled=false;accept.IsEnabled=false;}};',
         '}else{load.IsEnabled=false;withdraw.IsEnabled=false;accept.IsEnabled=false;portableWithdraw.IsEnabled=false;}};'),
        ('var entry=await store.Save(SelectedKind(),description.Text,draft,current.ValueKind==JsonValueKind.Undefined?default:current.Clone(),goal(),Hud.Root,category.SelectedValue as string,prioCode,SelectedNearestGrace(),wantSave);\n   var characterNote=wantSave?UiI18n.T("角色存档：已请求保存（几秒后在“历史记录”可见）","Character save: requested (visible in History shortly)"):UiI18n.T("角色存档：未勾选附带验收存档","Character save: not requested");if(wantSave){try{FeedbackCharacter.MarkRequested(entry.folder);FeedbackCharacter.Request("--feedback-save",entry.id);}catch(Exception ex){characterNote=UiI18n.T("角色存档：未能请求存档工具（","Character save: failed to contact save tool (")+ex.Message+UiI18n.T("）",")");try{File.WriteAllText(Path.Combine(entry.folder,"character-save.json"),JsonSerializer.Serialize(new{state="failed",at=DateTimeOffset.Now,error=ex.Message}),new UTF8Encoding(false));}catch{}}}status.Text=UiI18n.T("已提交到本地，编号 "+entry.id+"。\\n游戏截图："+(File.Exists(Path.Combine(entry.folder,"game.png"))?"已附带":"未取得，已保留原因")+"；攻略截图："+(File.Exists(Path.Combine(entry.folder,"guide.png"))?"已附带":"未取得")+"。\\n"+characterNote+"。可以关闭页面继续游戏。","Saved locally as "+entry.id+".\\nGame screenshot: "+(File.Exists(Path.Combine(entry.folder,"game.png"))?"Attached":"Unavailable (reason logged)")+"; HUD screenshot: "+(File.Exists(Path.Combine(entry.folder,"guide.png"))?"Attached":"Unavailable")+".\\n"+characterNote+". You may close this window and resume playing.");submitted=true;kind.IsEnabled=false;priority.IsEnabled=false;saveAcceptance.IsEnabled=false;category.IsEnabled=false;submit.Content=UiI18n.T("已提交","Submitted");Refresh();history.SelectedItem=store.List().FirstOrDefault(x=>x.id==entry.id);',
         'var gameShot=await draft.gameCapture;\n'
         '   var selCatId=category.SelectedValue as string;\n'
         '   var selGrace=SelectedNearestGrace();\n'
         '   var draftText=description.Text.Trim();\n'
         '   if(selGrace!=null){var gsum=FeedbackStore.FormatSuggestedGraceSummary(selGrace);draftText=draftText.Length==0?gsum:(draftText.Contains(selGrace.flag,StringComparison.Ordinal)?draftText:draftText+"\\n"+gsum);}\n'
         '   var resolved=catalog.ResolveDraft(draftText,selCatId);\n'
         '   var pkg=PortableFeedback.ExportPackage(SelectedKind(),resolved.text,draft,current.ValueKind==JsonValueKind.Undefined?default:current.Clone(),goal(),resolved.category?.id,resolved.category?.label,prioCode,gameShot.image,saveAcceptanceRequested:wantSave);\n'
         '   var saveHint=wantSave?UiI18n.T("\\n本地 F11 验收存档：已请求保存（几秒后可在 F11 存档管理器查看；脱敏反馈包本身不含存档）。","\\nLocal F11 verification snapshot: requested (stored locally in F11 Save Manager; never included in .wgfb.zip)."):"";\n'
         '   status.Text=UiI18n.T($"已生成外部反馈包：{Path.GetFileName(pkg.ZipPath)}\\n存放位置：{pkg.ZipPath}\\n（已脱敏，不含存档与 SteamID；点击“打开用户反馈目录”即可将该 .wgfb.zip 发给我们）{saveHint}",$"Exported sanitized feedback package: {Path.GetFileName(pkg.ZipPath)}\\nSaved to: {pkg.ZipPath}\\n(No save files or SteamID included. Open user-feedback to share this .wgfb.zip file.){saveHint}");\n'
         '   submitted=true;kind.IsEnabled=false;priority.IsEnabled=false;saveAcceptance.IsEnabled=false;category.IsEnabled=false;nearestGracePicker.IsEnabled=false;submit.Content=UiI18n.T("已导出","Exported");Refresh();history.SelectedItem=PortableFeedback.ListPackages().FirstOrDefault(x=>x.id==pkg.PackageId);'),
        ('void Refresh(){var selected=(history.SelectedItem as FeedbackEntry)?.id;var q=historySearch.Text.Trim();history.ItemsSource=store.List().Where(e=>q.Length==0||$"{e.id} {e.description} {e.goal} {e.status} {FeedbackStore.StatusLabel(e.status)} {FeedbackStore.KindLabel(e.kind)} {e.categoryLabel} {FeedbackCategories.EnglishLabel(e.categoryId,null,e.categoryLabel??"")} {e.priority} {FeedbackStore.PriorityLabel(e.priority)} {FeedbackStore.PlaythroughLabel(e.playthrough)}".Contains(q,StringComparison.OrdinalIgnoreCase)).ToList();if(selected!=null)history.SelectedItem=(history.ItemsSource as IEnumerable<FeedbackEntry>)?.FirstOrDefault(e=>e.id==selected);}',
         'void Refresh(){var selected=(history.SelectedItem as FeedbackEntry)?.id;var q=historySearch.Text.Trim();history.ItemsSource=PortableFeedback.ListPackages().Where(e=>q.Length==0||$"{e.id} {e.description} {e.goal} {e.status} {FeedbackStore.StatusLabel(e.status)} {FeedbackStore.KindLabel(e.kind)} {e.categoryLabel} {FeedbackCategories.EnglishLabel(e.categoryId,null,e.categoryLabel??"")} {e.priority} {FeedbackStore.PriorityLabel(e.priority)} {FeedbackStore.PlaythroughLabel(e.playthrough)}".Contains(q,StringComparison.OrdinalIgnoreCase)).ToList();if(selected!=null)history.SelectedItem=(history.ItemsSource as IEnumerable<FeedbackEntry>)?.FirstOrDefault(e=>e.id==selected);}'),
        ('Console.WriteLine("PASS English FeedbackWindow UI i18n checks (zero CJK across title, tabs, dropdowns, templates, buttons, tooltips, history detail, search, errors)");',
         'var portableOut=Path.Combine(temp,"portable-out");var resolvedCat=cats.ResolveDraft("","nav_wrong");var expPkg=PortableFeedback.ExportPackage("问题",resolvedCat.text,new FeedbackDraft(DateTimeOffset.Now,sample,"Lump of Flesh",null,Task.FromResult(new FeedbackCapture(null,"ok"))),sample,"Lump of Flesh",resolvedCat.category?.id,resolvedCat.category?.label,"P2",null,outputDirOverride:portableOut);using(var pz=System.IO.Compression.ZipFile.OpenRead(expPkg.ZipPath)){using var psr=new StreamReader(pz.GetEntry("description.txt")!.Open(),Encoding.UTF8);var pdesc=psr.ReadToEnd();if(string.IsNullOrWhiteSpace(pdesc)||HasCjk(pdesc))throw new Exception("Portable category-only English export lost template or leaked CJK: "+pdesc);}\n'
         '   var histBtns=new List<string>();void CollectBtns(DependencyObject d){if(d is Button b&&b.Content is string bs)histBtns.Add(bs);foreach(var ch in LogicalTreeHelper.GetChildren(d).OfType<DependencyObject>())CollectBtns(ch);}\n'
         '   if(tabs.Items[2] is TabItem hti&&hti.Content is DependencyObject hdep)CollectBtns(hdep);\n'
         '   if(histBtns.Any(x=>x.Contains("Web Issue")||x.Contains("Load Snapshot"))||!histBtns.Contains("Withdraw")||!histBtns.Contains("Refresh")||!histBtns.Contains("Open user-feedback")||!histBtns.Contains("Copy ID"))throw new Exception("Portable History buttons incorrect: "+string.Join("|",histBtns));\n'
         '   Console.WriteLine("PASS English FeedbackWindow UI i18n checks (zero CJK across title, tabs, dropdowns, templates, buttons, tooltips, history detail, search, errors, portable export)");'),
    ])


def _copy_hud_inputs(source, work, released_source):
    """Preserve SDK-relative compile paths, including nested HUD and linked shared files."""
    for folder in (source/"hud", source/"shared"):
        for file in folder.rglob("*.cs"):
            # Match the SDK's root output exclusions, just like hud_sources.
            if file.relative_to(folder).parts[0].casefold() in {"bin","obj"}:
                continue
            target = work/file.relative_to(source)
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(released_source(file),target)
    project = work/"hud/GuideTestHud.csproj"
    shutil.copy2(released_source(source/"hud"/project.name),project)
    return project


def build(game, release, output, released_source=lambda p:p):
    source = game / "outputs/elden-guide-lab"
    with tempfile.TemporaryDirectory(prefix=".hud-build-", dir=release) as scratch:
        work = Path(scratch)
        hud = work / "hud"
        project = _copy_hud_inputs(source,work,released_source)
        shutil.copy2(release/"tools/PortableFeatures.cs",hud/"PortableFeatures.cs")
        shutil.copy2(release/"tools/PortableFeedback.cs",hud/"PortableFeedback.cs")
        shutil.copy2(release/"tools/PortableHudPosition.cs",hud/"PortableHudPosition.cs")
        has_native_i18n = (hud/"UiI18n.cs").is_file()
        if not has_native_i18n:
            shutil.copy2(release/"tools/PortableI18n.cs",hud/"PortableI18n.cs")
        program = hud/"Program.cs"
        cli_hooks = (
            '[STAThread]static void Main(string[] args){'
            'AppDomain.CurrentDomain.UnhandledException+=(_,ue)=>{PortableFeedback.AppendLog("hud.log","UNHANDLED: "+(ue.ExceptionObject?.ToString()??"unknown"));};'
            'if(!args.Contains("--self-test")&&!args.Contains("--validate-library")&&!args.Contains("--verify-i18n")&&!args.Contains("--print-portable-features")&&!args.Contains("--test-portable-feedback")){'
            'var (gr,ur)=PortableFeedback.ReadReleaseVersion();PortableFeedback.AppendLog("hud.log",$"HUD START pid={Environment.ProcessId} release={gr} upstream={ur}");}'
            'if(args.Contains("--print-portable-features")){'
            'foreach(var key in new[]{"guide_hud","ground_guide_dx12","guide_auto_advance","guide_map_markers","offline_nav_planner","ernav_experimental","trajectory_recording"})'
            'Console.WriteLine(key+"="+PortableFeatures.On(key,key!="trajectory_recording"));return;}'
            'if(args.Contains("--test-portable-feedback")){var oAt=Array.IndexOf(args,"--out-dir");'
            'Environment.ExitCode=PortableFeedback.RunSelfTest(oAt>=0&&oAt+1<args.Length?args[oAt+1]:null);return;}'
        )
        if not has_native_i18n:
            cli_hooks += (
                'if(args.Contains("--verify-i18n")){var rootAt=Array.IndexOf(args,"--data-root");'
                'var dataRoot=rootAt>=0?Path.GetFullPath(args[rootAt+1]):Hud.Root;'
                'Environment.ExitCode=PortableI18n.VerifyI18n(dataRoot);return;}'
            )
        replace_once(program,'[STAThread]static void Main(string[] args){', cli_hooks)
        if "PortableHudPosition.Tests();" not in program.read_text(encoding="utf-8-sig"):
            replace_once(program,'if(args.Contains("--self-test")){UiI18n.InSelfTest=true;UiI18n.Tests();',
                         'if(args.Contains("--self-test")){UiI18n.InSelfTest=true;PortableHudPosition.Tests();UiI18n.Tests();')
        # Upgrade portable ClampPositionToGameScreen to Win32 same-coordinate-space placement
        # if upstream Program.cs has not already adopted PortableHudPosition.
        prog_txt = program.read_text(encoding="utf-8-sig")
        if "  IntPtr positionedGameHwnd=IntPtr.Zero;\n  void ClampPositionToGameScreen(){" in prog_txt:
            clamp_start = prog_txt.index("  IntPtr positionedGameHwnd=IntPtr.Zero;\n  void ClampPositionToGameScreen(){")
            clamp_end = prog_txt.index("  SourceInitialized+=(_,_)=>{", clamp_start)
            replacement_clamp = (
                '  string lastHudPositionSig="";\n'
                '  void ClampPositionToGameScreen()=>PortableHudPosition.ClampWindow(this,ref lastHudPositionSig);\n'
                '  EventHandler onDisplayChanged=(_,_)=>{try{Dispatcher.BeginInvoke(()=>ClampPositionToGameScreen());}catch{}};\n'
                '  Microsoft.Win32.SystemEvents.DisplaySettingsChanged+=onDisplayChanged;\n'
            )
            prog_txt = prog_txt[:clamp_start] + replacement_clamp + prog_txt[clamp_end:]
            program.write_text(prog_txt, encoding="utf8")
            replace_once(
                program,
                'using(var liveGame=KnownBuilds.FirstLiveGame()){var gh=liveGame?.MainWindowHandle??IntPtr.Zero;if(gh!=IntPtr.Zero&&gh!=positionedGameHwnd)ClampPositionToGameScreen();}',
                'ClampPositionToGameScreen();',
            )
            replace_once(
                program,
                'Closed+=(_,_)=>{closing=true;',
                'Closed+=(_,_)=>{closing=true;Microsoft.Win32.SystemEvents.DisplaySettingsChanged-=onDisplayChanged;',
            )
        replace_once(program,"var settingsPanel=new StackPanel{Margin=new Thickness(0,6,0,2)};","var settingsPanel=new StackPanel{Margin=new Thickness(0,6,0,2)};AddPortableControls(settingsPanel);")
        replace_once(program,"overlaysInitialized=true;try{guideMap=new GuideMapOverlay();",
                    'overlaysInitialized=true;if(!PortableFeatures.On("guide_hud"))Hide();try{if(PortableFeatures.On("guide_map_markers"))guideMap=new GuideMapOverlay();')
        replace_once(program,"try{worldMarkers=new WorldMarkerBridge();",
                    'try{if(PortableFeatures.On("ground_guide_dx12"))worldMarkers=new WorldMarkerBridge();')
        replace_once(program,"autoHidden=false;Show();",'autoHidden=false;if(PortableFeatures.On("guide_hud"))Show();')
        replace_once(program,"async Task RequestNext(bool automatic=false,bool recovery=false){",
                    'async Task RequestNext(bool automatic=false,bool recovery=false){if(automatic&&!PortableFeatures.On("guide_auto_advance"))return;')
        for token in ("if(!requestingNext&&acceptance.Fired&&preparationProblem", "if(!requestingNext&&acceptance.Observe(value", "if(!requestingNext&&resumeCompletedOnStartup&&acceptance.Fired"):
            replace_once(program,token,token.replace("if(", 'if(PortableFeatures.On("guide_auto_advance")&&',1))
        replace_once(program,"    EnsureBuffer();",'    if(PortableFeatures.On("guide_auto_advance"))EnsureBuffer();')
        replace_once(program,"var advanced=route.Detect(inside,grace,boss,reward);",
                    'var advanced=PortableFeatures.On("guide_auto_advance")?route.Detect(inside,grace,boss,reward):0;')
        fixed = hud/"FixedGuideUi.cs"
        ground = hud/"WorldMarkerBridge.cs"
        replace_once(ground,'../elden-ground-guide/bin-v45/native-status.json','ground-guide/native-status.json')
        # The portable offline game profile owns the graphics module for the whole
        # session. The HUD only maintains its normal overlay data channel.
        text=ground.read_text(encoding="utf8")
        start=text.index(" public void EnsureBackend(){")
        end=text.index("\n }\n",start)+len("\n }")
        if "GroundMarkerLoader.exe" not in text[start:end]:
            raise ValueError("Portable graphics module lifecycle needs review")
        ground.write_text(text[:start]+text[end:],encoding="utf8")
        replace_once(ground,"int loadRunning,attemptedPid;","int attemptedPid;")
        for prop in ("pathDots","nearbyItems","enabled"):
            replace_once(ground,"if(Settings."+prop+"){attemptedPid=0;EnsureBackend();}","")
        if "runTask=Task.Run(Run);EnsureBackend();" in ground.read_text(encoding="utf8"):
            replace_once(ground,"runTask=Task.Run(Run);EnsureBackend();","runTask=Task.Run(Run);")
        else:
            replace_once(ground,"_=Task.Run(Run);EnsureBackend();","_=Task.Run(Run);")
        replace_once(program,"worldMarkers?.EnsureBackend();","")
        replace_once(fixed,"fixedGuide.Evaluate(sample,DateTimeOffset.UtcNow)","PortableDecision(sample)")
        if has_native_i18n:
            replace_once(fixed,'"active"=>UiI18n.T("攻略进行中 · 完成后自动补位","Active · Auto-Advancing")',
                         '"manual_wait"=>decision.message,"active"=>PortableFeatures.On("guide_auto_advance")?UiI18n.T("攻略进行中 · 完成后自动补位","Active · Auto-Advancing"):UiI18n.T("手动接续 · 当前目标","Manual · Active Goal")')
        else:
            replace_once(fixed,'"active"=>"攻略进行中 · 完成后自动补位"',
                         '"manual_wait"=>decision.message,"active"=>PortableFeatures.On("guide_auto_advance")?"攻略进行中 · 完成后自动补位":"手动接续 · 当前目标"')
        navigator=hud/"OfflineNavigator.cs"
        replace_once(navigator,'../elden-ground-guide/bin-v45/native-status.json','ground-guide/native-status.json')
        replace_once(navigator,"if(disposed||targets.Length==0)",'if(!PortableFeatures.On("offline_nav_planner")||disposed||targets.Length==0)')
        if "public void Prewarm(){" in navigator.read_text(encoding="utf-8-sig"):
            replace_once(navigator,"if(disposed||UiI18n.InSelfTest||Interlocked.CompareExchange(ref prewarmStarted,1,0)!=0)return;",
                         'if(!PortableFeatures.On("offline_nav_planner")||disposed||UiI18n.InSelfTest||Interlocked.CompareExchange(ref prewarmStarted,1,0)!=0)return;')
        if "PythonRuntimeLocator.Check(" not in navigator.read_text(encoding="utf-8-sig"):
            replace_once(navigator,'Path.Combine(Hud.Root,"../../work/offline-nav-tools/python313/python.exe")','Path.Combine(Hud.Root,"python313/python.exe")')
        replace_once(navigator,'process.StartInfo.ArgumentList.Add(Path.Combine(Hud.Root,"navigation/route_server.py"));',
                     'process.StartInfo.Environment["ERNAV_MODE"]=PortableFeatures.On("ernav_experimental",true)?"primary":"off";'
                     'process.StartInfo.Environment["ERNAV_ROOT"]=Path.Combine(Hud.Root,"ernav");'
                     'process.StartInfo.ArgumentList.Add("-B");process.StartInfo.ArgumentList.Add(Path.Combine(Hud.Root,"navigation/route_server.py"));')
        # Also patch all remaining dev-relative paths in Feedback.cs, FixedGuideUi.cs, CalibrationUi.cs
        fb_cs = hud/"Feedback.cs"
        fb_txt = fb_cs.read_text(encoding="utf-8-sig")
        if fb_txt.count("../elden-ground-guide/bin-v45/native-status.json") != 3:
            raise ValueError("Portable Feedback.cs native-status.json binding needs review")
        fb_txt = fb_txt.replace("../elden-ground-guide/bin-v45/native-status.json", "ground-guide/native-status.json")
        fb_txt = fb_txt.replace("../elden-ground-guide/bin-v45/elden_ground_guide.dll", "ground-guide/elden_ground_guide.dll")
        fb_txt = fb_txt.replace("../elden-save-hotkeys/bin/EldenSaveHotkeys.exe", "save-hotkeys/EldenSaveHotkeys.exe")
        fb_cs.write_text(fb_txt, encoding="utf8")
        fixed_txt = fixed.read_text(encoding="utf-8-sig")
        if "../elden-save-hotkeys/bin/EldenSaveHotkeys.exe" in fixed_txt:
            replace_once(fixed,'../elden-save-hotkeys/bin/EldenSaveHotkeys.exe','save-hotkeys/EldenSaveHotkeys.exe')
        elif "SaveHotkeysPath.Resolve()" not in fixed_txt:
            raise ValueError("Portable binding needs review: FixedGuideUi.cs / SaveHotkeysPath.Resolve() or ../elden-save-hotkeys/bin/EldenSaveHotkeys.exe")
        cal_cs = hud/"CalibrationUi.cs"
        if cal_cs.is_file():
            replace_once(cal_cs,'Path.Combine(RepoRoot,"work","offline-nav-tools","python313","python.exe")','Path.Combine(Hud.Root,"python313","python.exe")')
        if not has_native_i18n:
            _apply_i18n_patches(hud)
        _apply_portable_feedback_patches(hud)
        # Portable standalone --self-test must not crash when dev-only private captures (fixtures/*.json) are excluded from dist/
        replace_once(
            hud/"FixedGuide.cs",
            'if(shipped.modules.SelectMany(m=>m.steps).Any(s=>s.id=="revisit.fia-weathered-dagger")){',
            'if(File.Exists(Path.Combine(Hud.Root,"fixtures/tower-stall.json"))&&shipped.modules.SelectMany(m=>m.steps).Any(s=>s.id=="revisit.fia-weathered-dagger")){',
        )
        replace_once(
            hud/"PreparationAdvisor.cs",
            'var fixture=System.Text.Json.Nodes.JsonNode.Parse(File.ReadAllText(Path.Combine(Hud.Root,"fixtures/preparation-observed.json")))!;',
            'var _prepFixturePath=Path.Combine(Hud.Root,"fixtures/preparation-observed.json");if(!File.Exists(_prepFixturePath))return;var fixture=System.Text.Json.Nodes.JsonNode.Parse(File.ReadAllText(_prepFixturePath))!;',
        )
        # Hard pre-compile guard: zero residual dev-tree paths may survive in portable HUD sources!
        forbidden_dev_tokens = ("../elden-ground-guide/", "../../work/", "../elden-save-hotkeys/bin/")
        leaked_dev_paths = []
        for cs_file in sorted(hud.rglob("*.cs")):
            cs_txt = cs_file.read_text(encoding="utf-8-sig")
            for tok in forbidden_dev_tokens:
                if tok in cs_txt:
                    leaked_dev_paths.append(f"{cs_file.name}: {tok}")
        if leaked_dev_paths:
            raise ValueError(f"Residual dev-only relative paths found in portable HUD sources: {leaked_dev_paths}")
        compile_project(project,work)
        output.mkdir(parents=True,exist_ok=True)
        shutil.copy2(work/"out/GuideTestHud.dll",output/"GuideTestHud.dll")
