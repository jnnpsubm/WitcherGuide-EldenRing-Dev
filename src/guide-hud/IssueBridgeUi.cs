using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;

namespace GuideTestHud;

sealed partial class FeedbackWindow {
    readonly IssueBridge bridge;
    readonly TabControl feedbackTabs=new(){Margin=new Thickness(16),SelectedIndex=0};
    readonly TextBox historySearch=new(){Padding=new Thickness(7),Margin=new Thickness(0,0,0,10)};
    readonly ComboBox submissionMode=new(){Margin=new Thickness(0,0,0,8),MinWidth=260,HorizontalAlignment=HorizontalAlignment.Left};
    readonly TextBlock retestContext=new(){FontSize=12,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,8),Foreground=Brushes.DarkSlateBlue};
    string? boundIssue,boundAttempt;
    internal bool IsSubmitting=>submitting;
    bool IsRetestSubmission=>submissionMode.SelectedIndex>0;

    void BindRetest(){
        var s=bridge.Session;boundIssue=s?.phase=="active"?s.issueId:null;boundAttempt=boundIssue==null?null:s!.attemptId;
        submissionMode.ItemsSource=boundIssue==null?new[]{UiI18n.T("新建独立反馈","New Standalone Feedback")}:new[]{UiI18n.T("新建独立反馈（与复测无关）","New Standalone Feedback (unrelated to retest)"),UiI18n.T("仍有问题 · 追加到原 issue","Still Broken · Append to Issue"),UiI18n.T("复测通过 · 追加到原 issue","Retest Passed · Append to Issue")};
        submissionMode.SelectedIndex=boundIssue==null?0:1;
        retestContext.Text=boundIssue==null?UiI18n.T("新问题会创建独立反馈单。","Creates a new standalone feedback ticket."):UiI18n.T($"正在复测 #{boundIssue}\n结果和新截图追加到原单；失败会重新待处理，若曾通过则取消当前通过标记，旧标记历史保留。",$"Retesting #{boundIssue}\nResults and new screenshots will be appended to the original ticket.");
    }
    void AddIssueSubmitControls(StackPanel panel){BindRetest();panel.Children.Add(submissionMode);panel.Children.Add(retestContext);}
    void AddHistorySearch(Grid grid){
        historySearch.ToolTip=UiI18n.T("按完整单号、描述或目标搜索","Search by ticket ID, description, or goal");
        var panel=new DockPanel();var label=new TextBlock{Text=UiI18n.T("搜索单号／内容　","Search ID / Text  "),VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(0,0,0,10)};
        panel.Children.Add(label);panel.Children.Add(historySearch);Grid.SetColumnSpan(panel,2);grid.Children.Add(panel);
        historySearch.TextChanged+=(_,_)=>Refresh();
    }
    internal void RefreshFromBridge()=>Refresh();
    internal void ShowIssue(string id){
        if(!IssueBridge.ValidIssue(id))throw new ArgumentException(UiI18n.T("反馈单号无效","Invalid feedback ticket ID"));
        if(submitting)throw new Exception(UiI18n.T("正在保存反馈，请完成后再定位。","Saving feedback; please wait before locating a ticket."));
        historySearch.Text=id;Refresh();var row=(history.ItemsSource as IEnumerable<FeedbackEntry>)?.SingleOrDefault(e=>e.id==id);
        if(row==null)throw new Exception(UiI18n.T("HUD 未找到这张反馈单。","Ticket not found in HUD history."));
        feedbackTabs.SelectedIndex=2;history.SelectedItem=row;history.ScrollIntoView(row);
    }
    internal string? SelectedIssue=>(history.SelectedItem as FeedbackEntry)?.id;
    internal void BeginResultEntry(bool passed){
        if(submitting||submitted)throw new Exception(UiI18n.T("请关闭已提交的窗口，再记录复测结果。","Close this submitted window before recording a retest result."));
        BindRetest();if(boundIssue==null)throw new Exception(UiI18n.T("尚未确认反馈角色载入成功，不能记录复测结果。","Feedback save restore not confirmed yet; cannot record retest result."));
        submissionMode.SelectedIndex=passed?2:1;feedbackTabs.SelectedIndex=0;
        if(passed&&string.IsNullOrWhiteSpace(description.Text))description.Text=UiI18n.T("已按原反馈步骤复测，问题已解决。","Retested following the original report; issue is resolved.");
        description.Focus();
    }
    void AddIssueHistoryButtons(WrapPanel bar){
        Button Add(string label,Action action){var b=new Button{Content=label,Padding=new Thickness(12,6,12,6),Margin=new Thickness(0,0,12,6)};b.Click+=(_,_)=>{try{action();}catch(Exception ex){if(quiet)throw;MessageBox.Show(this,ex.Message,UiI18n.T("反馈联动","Issue Bridge"));}};bar.Children.Add(b);return b;}
        Add(UiI18n.T("打开网站 issue","Open Web Issue"),()=>{if(history.SelectedItem is FeedbackEntry e)bridge.OpenWebsite(e.id);});
        Add(UiI18n.T("复制单号","Copy ID"),()=>{if(history.SelectedItem is FeedbackEntry e)Clipboard.SetText(e.id);});
        Add(UiI18n.T("记录复测通过","Record Retest Pass"),()=>BeginResultEntry(true));
        Add(UiI18n.T("仍有问题 · 追加原单","Still Broken · Append"),()=>BeginResultEntry(false));
        Add(UiI18n.T("结束复测","End Retest"),()=>{bridge.End();BindRetest();status.Text=UiI18n.T("复测会话已结束；原始记录和用户标记保留。","Retest session ended; original records and marks preserved.");});
    }
    async Task SubmitRetest(){
        if(submitting||submitted)return;
        if(boundIssue==null||boundAttempt==null){status.Text=UiI18n.T("没有有效复测关联，请先载入原反馈。","No active retest session; load the original ticket first.");return;}
        submitting=true;submit.IsEnabled=false;description.IsReadOnly=true;submissionMode.IsEnabled=false;
        status.Text=UiI18n.T("正在把复测现场追加到原 issue…","Appending retest evidence to original issue…");
        try{
            var id=boundIssue;await bridge.Complete(id,boundAttempt,submissionMode.SelectedIndex==2?"pass":"fail",description.Text,draft,snapshot,goal);
            if(bridge.Session?.phase!="completed")throw new Exception(UiI18n.T("证据已保存，但状态同步发生冲突，请打开网站检查。","Evidence saved, but status sync conflicted. Please check the web tracker."));
            submitted=true;submit.Content=UiI18n.T("已追加原单","Appended");status.Text=UiI18n.T($"复测记录已追加到 #{id}。\n原始截图与角色存档未覆盖；网站刷新后可见本次结果与证据。",$"Retest appended to #{id}.\nOriginal screenshots and save are preserved.");Refresh();
        }catch(Exception ex){status.Text=UiI18n.T("复测结果未完整同步：","Retest sync incomplete: ")+ex.Message;description.IsReadOnly=false;submissionMode.IsEnabled=true;}
        finally{submitting=false;submit.IsEnabled=!submitted&&!string.IsNullOrWhiteSpace(description.Text);}
    }
}

sealed partial class Hud {
    readonly IssueBridge issueBridge=new(Path.Combine(Root,"feedback"),Root);
    readonly DispatcherTimer issueTimer=new(){Interval=TimeSpan.FromSeconds(2)};
    readonly TextBlock issueLabel=new(){FontSize=11,TextWrapping=TextWrapping.Wrap,Foreground=Brushes.Tan};
    bool issueBusy;
    JsonElement IssueSample()=>latestSample.ValueKind==JsonValueKind.Undefined?default:latestSample.Clone();
    string IssueGoal(){var st=fixedGuide.Library.modules.SelectMany(m=>m.steps).FirstOrDefault(s=>s.id==fixedActive);return st!=null?UiI18n.StepTitle(st):UiI18n.ModuleTitle(fixedGuide.Module);}
    async Task<FeedbackWindow> IssueWindow(){
        if(feedbackWindow==null){
            feedbackWindow=new FeedbackWindow(this,IssueSample,IssueGoal,issueBridge:issueBridge);
            feedbackWindow.Closed+=(_,_)=>feedbackWindow=null;
            await feedbackWindow.WaitForCapture();if(!closing)feedbackWindow?.Show();
        }
        return feedbackWindow??throw new Exception(UiI18n.T("反馈窗口已关闭","Feedback window closed"));
    }
    void AddIssueBridgeUi(StackPanel parent){
        var box=new StackPanel{Margin=new Thickness(0,2,0,6),Visibility=Visibility.Collapsed};box.Children.Add(issueLabel);
        var buttons=new WrapPanel();box.Children.Add(buttons);parent.Children.Add(box);
        void Add(string title,Func<Task> action){var b=new Button{Content=title,Padding=new Thickness(7,2,7,2),Margin=new Thickness(0,3,6,0),FontSize=11};b.Click+=async(_,_)=>{try{await action();}catch(Exception ex){note.Text=ex.Message;}};buttons.Children.Add(b);}
        Add(UiI18n.T("记录复测结果","Record Retest"),async()=>{var w=await IssueWindow();w.BeginResultEntry(false);w.Activate();});
        Add(UiI18n.T("打开 issue","Open Issue"),()=>{var s=issueBridge.Session;if(s!=null)issueBridge.OpenWebsite(s.issueId);return Task.CompletedTask;});
        Add(UiI18n.T("结束复测","End Retest"),()=>{issueBridge.End();return Task.CompletedTask;});
        issueTimer.Tick+=async(_,_)=>{
            if(closing||issueBusy)return;issueBusy=true;
            try{
                issueBridge.Observe(IssueSample());issueBridge.Heartbeat();
                var s=issueBridge.Session;box.Visibility=issueBridge.IsOpen(s)?Visibility.Visible:Visibility.Collapsed;
                if(s!=null)issueLabel.Text=UiI18n.T($"复测 #{s.issueId} · ",$"Retest #{s.issueId} · ")+(s.phase switch{"awaiting_restore"=>UiI18n.T("等待载入确认","Awaiting restore"),"active"=>UiI18n.T("已载入，可记录结果","Loaded · Ready to record"),"paused"=>s.reason,"saving_result"=>UiI18n.T("正在同步结果","Syncing result"),_=>s.reason});
                var command=issueBridge.Next();if(command!=null)await HandleIssueCommand(command);
            }catch(Exception ex){note.Text=UiI18n.T("反馈联动：","Issue Bridge: ")+ex.Message;}
            finally{issueBusy=false;}
        };
        Closed+=(_,_)=>issueTimer.Stop();issueTimer.Start();
    }
    async Task HandleIssueCommand(IssueBridgeCommand command){
        try{
            if(command.kind=="locate"){
                var window=await IssueWindow();window.ShowIssue(command.issueId);window.Activate();
                issueBridge.Ack(command,"selected","HUD 已选中此单。读档仍需点击“载入当时角色验收”并确认。");
            }else if(command.kind=="user-result"){
                issueBridge.ConfirmUserResult(command);feedbackWindow?.RefreshFromBridge();
                issueBridge.Ack(command,"applied","用户复测确认及原反馈状态已同步；未载入旧档或自动采集现场。");
            }else if(command.kind=="result"){
                if(issueBridge.CommandAlreadyApplied(command)){issueBridge.Ack(command,"applied","复测结果已保存（恢复回执，无重复记录）。");return;}
                var sample=IssueSample();issueBridge.RequireActive(command.issueId,command.sessionId??"",sample);
                var draft=new FeedbackDraft(DateTimeOffset.Now,sample,IssueGoal(),FeedbackScreenshots.Guide(this),FeedbackScreenshots.Game(),FeedbackStore.CaptureContext(Root));
                await issueBridge.Complete(command.issueId,command.sessionId!,command.outcome??"",command.body??"",draft,IssueSample,IssueGoal,command.requestId);
                if(issueBridge.Session?.phase!="completed")throw new Exception("复测证据已保存，但反馈状态已变化，未覆盖；请检查时间线。");
                issueBridge.Ack(command,"applied","复测现场与结果已追加到原 issue。");
            }else{
                var s=issueBridge.Session;
                if(s==null||s.issueId!=command.issueId||s.attemptId!=command.sessionId)throw new Exception("复测会话已变化，未结束其他单的复测。");
                issueBridge.End();issueBridge.Ack(command,"applied","复测会话已结束。");
            }
        }catch(Exception ex){issueBridge.Ack(command,"error",ex.Message);}
    }
}
