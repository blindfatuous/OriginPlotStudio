using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class WorkbenchWindow : Form
{
    private readonly Uri page;
    private readonly string profileDirectory;
    private readonly WebView2 view = new WebView2();
    private readonly Label loading = new Label();
    private readonly Timer startupTimer = new Timer();

    public WorkbenchWindow(Uri page, string profileDirectory)
    {
        this.page = page;
        this.profileDirectory = profileDirectory;
        Text = "Origin 绘图工作台";
        Icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        MinimumSize = new Size(760, 560);
        ClientSize = new Size(1280, 810);

        view.Dock = DockStyle.Fill;
        view.DefaultBackgroundColor = Color.FromArgb(245, 246, 248);
        Controls.Add(view);
        loading.Dock = DockStyle.Fill;
        loading.BackColor = view.DefaultBackgroundColor;
        loading.ForeColor = Color.FromArgb(64, 72, 92);
        loading.Text = "正在打开绘图工作台…";
        loading.TextAlign = ContentAlignment.MiddleCenter;
        Controls.Add(loading);
        loading.BringToFront();

        startupTimer.Interval = 25000;
        startupTimer.Tick += (sender, args) => StartFailed("初始化窗口超时。");
        Shown += Initialize;
        FormClosed += (sender, args) => { startupTimer.Dispose(); view.Dispose(); };
    }

    private async void Initialize(object sender, EventArgs args)
    {
        startupTimer.Start();
        try
        {
            var environment = await CoreWebView2Environment.CreateAsync(null, profileDirectory);
            await view.EnsureCoreWebView2Async(environment);
            if (IsDisposed)
                return;
            var core = view.CoreWebView2;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.IsPasswordAutosaveEnabled = false;
            core.Settings.IsGeneralAutofillEnabled = false;
            core.NavigationStarting += (source, e) => e.Cancel = e.Uri != page.AbsoluteUri;
            core.WebMessageReceived += WebMessageReceived;
            core.NewWindowRequested += (source, e) => e.Handled = true;
            core.NavigationCompleted += (source, e) =>
            {
                startupTimer.Stop();
                if (e.IsSuccess)
                    loading.Hide();
                else
                    StartFailed("工作台页面加载失败。" + e.WebErrorStatus);
            };
            core.ProcessFailed += (source, e) =>
            {
                if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                    e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited)
                    BeginInvoke(new Action(() => StartFailed("窗口组件已退出。请重新启动绘图工作台。")));
            };
            core.Navigate(page.AbsoluteUri);
        }
        catch (WebView2RuntimeNotFoundException)
        {
            StartFailed("找不到 Microsoft Edge WebView2 Runtime。请安装微软提供的 WebView2 Runtime 后重试。");
        }
        catch (Exception error)
        {
            StartFailed("无法初始化 WebView2 窗口。" + Environment.NewLine + error.Message);
        }
    }

    private void WebMessageReceived(object sender, CoreWebView2WebMessageReceivedEventArgs args)
    {
        if (args.Source != page.AbsoluteUri)
            return;
        if (args.WebMessageAsJson.StartsWith("{", StringComparison.Ordinal))
        {
            BrowseOutputFolder(args.WebMessageAsJson);
            return;
        }
        if (!args.WebMessageAsJson.StartsWith("\"file-sources/", StringComparison.Ordinal))
            return;
        string request = args.TryGetWebMessageAsString();
        const string prefix = "file-sources/";
        Guid id;
        if (request == null || !request.StartsWith(prefix, StringComparison.Ordinal) ||
            !Guid.TryParse(request.Substring(prefix.Length), out id))
            return;
        var paths = new List<string>();
        try
        {
            foreach (object item in args.AdditionalObjects)
            {
                var file = item as CoreWebView2File;
                var info = item as FileInfo;
                paths.Add(file != null ? file.Path : info != null ? info.FullName : null);
            }
        }
        catch (NotImplementedException) { paths.Clear(); }
        catch (System.Runtime.InteropServices.COMException) { paths.Clear(); }
        var reply = new JavaScriptSerializer().Serialize(new { request, paths });
        view.CoreWebView2.PostWebMessageAsJson(reply);
    }

    private void BrowseOutputFolder(string message)
    {
        var serializer = new JavaScriptSerializer();
        Dictionary<string, string> input;
        try { input = serializer.Deserialize<Dictionary<string, string>>(message); }
        catch (ArgumentException) { return; }
        catch (InvalidOperationException) { return; }
        string action, request, folder;
        Guid id;
        if (input == null || !input.TryGetValue("action", out action) || action != "browse-output-folder" ||
            !input.TryGetValue("request", out request) || !Guid.TryParse(request, out id) ||
            !input.TryGetValue("path", out folder) || string.IsNullOrEmpty(folder) ||
            !Path.IsPathRooted(folder) || !Directory.Exists(folder))
            return;
        view.CoreWebView2.PostWebMessageAsJson(serializer.Serialize(new { request, started = true }));
        // Show the native dialog after the WebView2 event handler has returned.
        BeginInvoke(new Action(() =>
        {
            bool shown = false;
            string selected = "";
            try
            {
                using (var browser = new OpenFileDialog())
                {
                    browser.Title = "浏览输出文件夹";
                    browser.InitialDirectory = folder;
                    browser.RestoreDirectory = true;
                    browser.Filter = "所有文件 (*.*)|*.*";
                    if (browser.ShowDialog(this) == DialogResult.OK)
                        selected = browser.FileName;
                    shown = true;
                }
            }
            catch (System.ComponentModel.Win32Exception) { }
            catch (System.Runtime.InteropServices.COMException) { }
            if (!IsDisposed)
                view.CoreWebView2.PostWebMessageAsJson(serializer.Serialize(new { request, shown, selected }));
        }));
    }

    private void StartFailed(string reason)
    {
        if (IsDisposed)
            return;
        startupTimer.Stop();
        Environment.ExitCode = 1;
        loading.Text = reason;
        loading.Padding = new Padding(36);
        loading.Visible = true;
        loading.BringToFront();
    }

    [STAThread]
    private static int Main(string[] args)
    {
        Uri page;
        if (args.Length != 2 || !Uri.TryCreate(args[0], UriKind.Absolute, out page) ||
            page.Scheme != Uri.UriSchemeHttp || page.Host != "127.0.0.1" ||
            !page.AbsolutePath.EndsWith("/index.html", StringComparison.Ordinal) ||
            !Path.IsPathRooted(args[1]))
            return 2;

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new WorkbenchWindow(page, args[1]));
        return Environment.ExitCode;
    }
}
