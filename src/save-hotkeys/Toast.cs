namespace EldenSaveHotkeys;
sealed class Toast:Form {
 readonly Label text=new(){Dock=DockStyle.Fill,TextAlign=System.Drawing.ContentAlignment.MiddleLeft,Padding=new Padding(16),ForeColor=System.Drawing.Color.White,Font=new System.Drawing.Font("Microsoft YaHei UI",11)};
 readonly System.Windows.Forms.Timer timer=new(){Interval=8000};
 public Toast(){FormBorderStyle=FormBorderStyle.None;ShowInTaskbar=false;TopMost=true;BackColor=System.Drawing.Color.FromArgb(25,34,44);Opacity=0.92;Size=new System.Drawing.Size(470,96);Controls.Add(text);timer.Tick+=(_,_)=>{timer.Stop();Hide();};}
 protected override bool ShowWithoutActivation=>true;
 protected override CreateParams CreateParams{get{var p=base.CreateParams;p.ExStyle|=0x08000000|0x80;return p;}}
 public void Present(string value){text.Text=value;var area=Screen.PrimaryScreen!.WorkingArea;Location=new System.Drawing.Point(area.Right-Width-30,area.Bottom-Height-40);Show();timer.Stop();timer.Start();}
}
