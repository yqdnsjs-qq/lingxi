// 灵犀独立窗口。网页没有停止服务的权限，退出操作由窗口处理。
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

sealed class CloseChoices : Form {
    readonly bool dark;
    readonly float scale;
    readonly Color ink, muted;
    int Px(int n) { return (int)Math.Round(n * scale); }

    public CloseChoices(Icon icon) {
        Text = "关闭灵犀";
        Icon = icon;
        ShowInTaskbar = MaximizeBox = MinimizeBox = false;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterParent;
        AutoScaleMode = AutoScaleMode.None;
        using (Graphics g = CreateGraphics()) scale = g.DpiX / 96f;
        dark = (int)Microsoft.Win32.Registry.GetValue(
            @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            "AppsUseLightTheme", 1) == 0;
        BackColor = dark ? Color.FromArgb(36,36,36) : Color.FromArgb(245,245,245);
        ink = dark ? Color.WhiteSmoke : Color.FromArgb(28,28,28);
        muted = dark ? Color.Silver : Color.FromArgb(90,90,90);
        Font = new Font("Microsoft YaHei UI", 10);
        ClientSize = new Size(Px(448), Px(352));
        Controls.Add(new Label { Text="要怎么关闭灵犀？", AutoSize=true, ForeColor=ink,
            Font=new Font(Font.FontFamily, 14, FontStyle.Bold), Location=new Point(Px(20), Px(16)) });
        AddChoice(0, "\uE8BB", "关闭窗口", "服务继续运行。双击「启动灵犀」可以重新打开。", DialogResult.OK);
        AddChoice(1, "\uE896", "隐藏至系统托盘", "保留当前页面。点击任务栏右下角的灵犀图标即可回来。", DialogResult.Retry);
        AddChoice(2, "\uE7E8", "彻底退出灵犀", "关闭窗口并停止本机服务。正在进行的任务可能会中断。", DialogResult.Abort);
        var cancel = new Button { Text="取消", ForeColor=ink, FlatStyle=FlatStyle.Flat,
            BackColor=dark ? Color.FromArgb(55,55,55) : Color.White, DialogResult=DialogResult.Cancel,
            Bounds=new Rectangle(Px(330),Px(301),Px(98),Px(33)), TabIndex=3 };
        cancel.FlatAppearance.BorderColor = dark ? Color.DimGray : Color.LightGray;
        Controls.Add(cancel);
        CancelButton = cancel;
    }

    void AddChoice(int i, string glyph, string title, string note, DialogResult result) {
        var b = new Button { AccessibleName=title, AccessibleDescription=note, TabIndex=i,
            DialogResult=result, FlatStyle=FlatStyle.Flat, BackColor=dark ? Color.FromArgb(48,48,48) : Color.White,
            Bounds=new Rectangle(Px(20), Px(60+i*78), Px(408), Px(70)) };
        b.FlatAppearance.BorderColor = dark ? Color.FromArgb(70,70,70) : Color.Gainsboro;
        b.FlatAppearance.MouseOverBackColor = dark ? Color.FromArgb(60,60,60) : Color.FromArgb(232,244,253);
        b.Paint += delegate(object sender, PaintEventArgs e) {
            var accent = dark ? Color.SkyBlue : Color.FromArgb(0,103,170);
            if (i==2) accent = dark ? Color.LightSalmon : Color.Firebrick;
            using (var symbol = new Font("Segoe MDL2 Assets", 14))
            using (var bold = new Font(Font.FontFamily, 10.5f, FontStyle.Bold))
            using (var small = new Font(Font.FontFamily, 9)) {
                TextRenderer.DrawText(e.Graphics, glyph, symbol, new Point(Px(13),Px(24)), accent);
                TextRenderer.DrawText(e.Graphics, title, bold, new Point(Px(47),Px(11)), ink);
                TextRenderer.DrawText(e.Graphics, note, small, new Point(Px(47),Px(38)), muted);
            }
        };
        Controls.Add(b);
    }
}

sealed class LingxiWindow : Form {
    readonly WebView2 web = new WebView2();
    readonly NotifyIcon tray = new NotifyIcon();
    readonly EventWaitHandle show, stop;
    readonly System.Windows.Forms.Timer signals = new System.Windows.Forms.Timer { Interval=200 };
    bool exiting, stopping;
    CloseChoices dialog;

    public LingxiWindow(int port, EventWaitHandle activate, EventWaitHandle close) {
        show = activate;
        stop = close;
        Text = "宇之语 · 灵犀 · 本地文件与知识中枢";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        MinimumSize = new Size(640, 450);
        var area = Screen.FromPoint(Cursor.Position).WorkingArea;
        Size = new Size(Math.Min(1500, area.Width), Math.Min(950, area.Height));
        tray.Icon = Icon;
        tray.Text = "灵犀 · 点击恢复窗口";
        tray.ContextMenuStrip = new ContextMenuStrip();
        tray.ContextMenuStrip.Items.Add("显示灵犀", null, delegate { Restore(); });
        tray.ContextMenuStrip.Items.Add("彻底退出灵犀", null, delegate { Quit(); });
        tray.MouseClick += delegate(object s, MouseEventArgs e) { if (e.Button == MouseButtons.Left) Restore(); };
        web.Dock = DockStyle.Fill;
        Controls.Add(web);
        signals.Tick += delegate {
            if (stop.WaitOne(0)) {
                exiting = true;
                if (dialog != null) dialog.Close();
                Close();
            } else if (show.WaitOne(0)) Restore();
        };
        Shown += async delegate {
            signals.Start();
            try {
                var env = await CoreWebView2Environment.CreateAsync(null,
                    Path.GetFullPath(@".browser\WebView2"));
                if (IsDisposed) return;
                await web.EnsureCoreWebView2Async(env);
                if (IsDisposed) return;
                var core = web.CoreWebView2;
                core.WindowCloseRequested += delegate { BeginInvoke(new Action(Close)); };
                core.NewWindowRequested += delegate(object s, CoreWebView2NewWindowRequestedEventArgs e) {
                    Uri uri;
                    if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out uri) ||
                        (uri.Scheme != "https" && uri.Scheme != "http") || uri.IsLoopback) return;
                    e.Handled = true;
                    if (e.IsUserInitiated) Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute=true });
                };
                web.KeyDown += delegate(object s, KeyEventArgs e) {
                    if (e.Control && e.KeyCode == Keys.W) {
                        e.Handled = true;
                        BeginInvoke(new Action(Close));
                    }
                };
                core.Navigate("http://127.0.0.1:" + port + "/search");
            } catch (Exception ex) {
                if (IsDisposed) return;
                MessageBox.Show(this, "灵犀服务已启动，窗口加载失败。请检查 Microsoft Edge WebView2 运行时。\n" +
                    ex.Message, "灵犀", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                exiting = true;
                Close();
            }
        };
    }

    void Restore() {
        tray.Visible = false;
        Show();
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        if (dialog != null) dialog.Activate();
        else Activate();
    }

    async void Quit() {
        if (stopping || exiting) return;
        stopping = true;
        var title = Text;
        Text = "正在停止灵犀服务…";
        try {
            var start = new ProcessStartInfo(@"venv\Scripts\python.exe", @"app\desktop_window.py --shutdown")
                { UseShellExecute=false, CreateNoWindow=true };
            int code = await Task.Run(delegate {
                using (var proc = Process.Start(start)) {
                    proc.WaitForExit();
                    return proc.ExitCode;
                }
            });
            if (code != 0) throw new InvalidOperationException();
            exiting = true;
            if (!IsDisposed) Close();
        } catch {
            if (IsDisposed) return;
            stopping = false;
            Text = title;
            Restore();
            MessageBox.Show(this, "暂时无法确认本机服务已经停止。请稍后再试，或运行 stop.bat。", "灵犀");
        }
    }

    protected override void OnFormClosing(FormClosingEventArgs e) {
        base.OnFormClosing(e);
        if (exiting || e.CloseReason != CloseReason.UserClosing) return;
        e.Cancel = true;
        if (dialog != null || stopping) return;
        DialogResult result;
        using (dialog = new CloseChoices(Icon)) result = dialog.ShowDialog(this);
        dialog = null;
        if (exiting) { e.Cancel = false; return; }
        if (result == DialogResult.OK) e.Cancel = false;
        if (result == DialogResult.Retry) { tray.Visible = true; Hide(); }
        if (result == DialogResult.Abort) Quit();
    }

    protected override void OnFormClosed(FormClosedEventArgs e) {
        signals.Dispose();
        tray.Visible = false;
        tray.ContextMenuStrip.Dispose();
        tray.Dispose();
        base.OnFormClosed(e);
    }

    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [STAThread] static void Main(string[] args) {
        var path = Encoding.UTF8.GetBytes(Environment.CurrentDirectory.ToLowerInvariant());
        string key;
        using (var hash = SHA256.Create())
            key = BitConverter.ToString(hash.ComputeHash(path)).Replace("-", "").Substring(0,20).ToLowerInvariant();
        bool first;
        using (var show = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\LingxiShow"+key, out first)) {
            if (!first) { show.Set(); return; }
            using (var close = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\LingxiClose"+key)) {
                try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch (EntryPointNotFoundException) {}
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                Application.Run(new LingxiWindow(Int32.Parse(args[0]), show, close));
            }
        }
    }
}
