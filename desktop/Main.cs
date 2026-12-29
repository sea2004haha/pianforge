using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Drawing;
using System.Collections.Generic;
using System.Diagnostics;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class Program
{
    [STAThread] static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        string smoke = args.Length == 2 && args[0] == "--smoke-test" ? Path.GetFullPath(args[1]) : null;
        string app = Path.GetFullPath(AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar));
        string root=Path.GetDirectoryName(app);
        Application.Run(new MainWindow(app,root,smoke));
        return smoke!=null && !File.Exists(smoke) ? 1 : 0;
    }
}

internal sealed class MainWindow : Form
{
    readonly string appDir, root, smokeResult;
    readonly WebView2 web = new WebView2();
    readonly Panel panel = new Panel();
    readonly Label state = new Label();
    readonly Button retry = new Button();
    readonly Button logs = new Button();
    readonly TextBox detail = new TextBox();
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    readonly HashSet<string> exported = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    readonly object logLock = new object();
    string logFile, token, mcpToken;
    bool mcpEnabled, mcpChanging;
    Process backend;
    KillJob job;
    Uri origin;
    HttpClient http;
    bool initializing, ready, closing, smokeFinished, viewInitialized;
    string lastError = "";
    public MainWindow(string appPath,string rootPath,string smoke)
    {
        appDir=appPath;root=rootPath;smokeResult=smoke;
        Text="片炉 PianForge · 本地短视频工作台";
        MinimumSize=new Size(990,680);
        Size=new Size(1280,850);
        StartPosition=FormStartPosition.CenterScreen;
        BackColor=Color.FromArgb(245,247,250);
        web.Dock=DockStyle.Fill; web.Visible=false; Controls.Add(web);
        panel.Dock=DockStyle.Fill; panel.Padding=new Padding(40); Controls.Add(panel);
        state.AutoSize=false; state.Dock=DockStyle.Top; state.Height=95;
        state.Text="片炉 PianForge\n正在启动本地视频工作台…";
        state.Font=new Font("Microsoft YaHei UI",16,FontStyle.Bold);
        state.ForeColor=Color.FromArgb(31,48,72);
        var btns=new FlowLayoutPanel{Dock=DockStyle.Top,Height=56,FlowDirection=FlowDirection.LeftToRight};
        retry.Text="重新启动";retry.Width=120;retry.Height=38;retry.Enabled=false;
        retry.Click+=async delegate { await StartEngine(); };
        logs.Text="打开运行日志";logs.Width=145;logs.Height=38;
        logs.Click+=delegate { try {Process.Start("explorer.exe",DesktopContract.QuoteArg(Path.Combine(root,"logs")));}catch{} };
        btns.Controls.Add(retry);btns.Controls.Add(logs);
        detail.Dock=DockStyle.Fill; detail.Multiline=true;detail.ReadOnly=true;detail.ScrollBars=ScrollBars.Vertical;
        detail.BackColor=Color.White;detail.Font=new Font("Microsoft YaHei UI",10);
        detail.Text="您的视频、模型和生成记录默认只存本机。";
        panel.Controls.Add(detail);panel.Controls.Add(btns);panel.Controls.Add(state);
        Shown+=async delegate { await StartEngine(); };
        FormClosing+=OnClosing;
    }

    void Note(string msg)
    {
        if (String.IsNullOrEmpty(msg)) return;
        lock(logLock) {
            try { if(logFile!=null) File.AppendAllText(logFile,DateTime.Now.ToString("HH:mm:ss")+" "+msg+Environment.NewLine,Encoding.UTF8); } catch{}
        }
        if(IsDisposed || !IsHandleCreated) return;
        try { BeginInvoke((Action)delegate {
            if(detail.TextLength>45000) detail.Text=detail.Text.Substring(detail.TextLength-30000);
            detail.AppendText(Environment.NewLine+msg);
        }); }catch{}
    }

    static int PickPort()
    {
        var listener=new TcpListener(IPAddress.Loopback,0); listener.Start();
        int p=((IPEndPoint)listener.LocalEndpoint).Port;listener.Stop();return p;
    }
    static string RandomToken()
    {
        byte[] buffer=new byte[32]; using(var rng=RandomNumberGenerator.Create()) rng.GetBytes(buffer);
        return BitConverter.ToString(buffer).Replace("-","").ToLowerInvariant();
    }
    void PrepareFolders()
    {
        foreach(string p in new[]{"logs","data\\projects","data\\workshop","models","tools","cache\\huggingface","cache\\paddle","cache\\u2net","cache\\pip","cache\\tmp","cache\\webview2","cache\\numba","cache\\torch","cache\\xdg","cache\\matplotlib"})
            Directory.CreateDirectory(Path.Combine(root,p));
        logFile=Path.Combine(root,"logs","desktop-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+".log");
    }

    async Task StartEngine()
    {
        if(initializing || closing) return;
        initializing=true; retry.Enabled=false; ready=false; panel.Visible=true; web.Visible=false;
        panel.BringToFront();state.Text="片炉 PianForge\n正在准备本地工作台，请稍等…";
        try {
            StopBackend(); PrepareFolders();
            string config=Path.Combine(root,"runtime","python-path.txt");
            if(!File.Exists(config)) throw new InvalidOperationException("安装组件尚未准备好。请再次运行安装程序，选择同一安装目录进行修复。");
            string exe=File.ReadAllText(config,Encoding.UTF8).Trim('\uFEFF',' ','\r','\n','"');
            if(!File.Exists(exe)) throw new FileNotFoundException("Python运行组件不存在，请重新运行安装程序修复。");
            int port=PickPort(); token=RandomToken();mcpToken=RandomToken();mcpEnabled=false; origin=new Uri("http://127.0.0.1:"+port+"/");
            http=new HttpClient(new HttpClientHandler{UseProxy=false,AllowAutoRedirect=false});
            http.Timeout=TimeSpan.FromSeconds(180);
            http.DefaultRequestHeaders.Add("X-PianForge-Desktop",token);
            var pi=new ProcessStartInfo(exe,DesktopContract.QuoteArg(Path.Combine(appDir,"server.py")));
            pi.WorkingDirectory=appDir;pi.UseShellExecute=false;pi.CreateNoWindow=true;
            pi.RedirectStandardOutput=true;pi.RedirectStandardError=true;
            pi.StandardOutputEncoding=Encoding.UTF8;pi.StandardErrorEncoding=Encoding.UTF8;
            foreach(var key in DesktopContract.AllowedReuseKeys) pi.EnvironmentVariables.Remove(key);
            foreach(var kv in DesktopContract.RuntimeEnvironment(root,port,token)) pi.EnvironmentVariables[kv.Key]=kv.Value;
            // Independent, short-lived credential; never sent to page or copied configuration.
            pi.EnvironmentVariables["PIANFORGE_MCP_TOKEN"]=mcpToken;
            string reusePath=Path.Combine(root,"runtime","reuse.json");
            if(File.Exists(reusePath)){
                try {
                    var reuse=json.DeserializeObject(File.ReadAllText(reusePath,Encoding.UTF8)) as Dictionary<string,object>;
                    object envValue;
                    if(reuse!=null&&reuse.TryGetValue("environment",out envValue)){
                        foreach(var pair in DesktopContract.ReuseEnvironment(envValue as Dictionary<string,object>)) {
                            pi.EnvironmentVariables[pair.Key]=pair.Value;
                            Note("已加载本机组件复用配置："+pair.Key);
                        }
                    }
                }catch(Exception e){Note("复用配置无法读取，将使用安装目录组件："+e.Message);}
            }
            backend=new Process();backend.StartInfo=pi;backend.EnableRaisingEvents=true;
            backend.OutputDataReceived+=(s,e)=>Note(e.Data);
            backend.ErrorDataReceived+=(s,e)=>Note(e.Data);
            backend.Exited+=(s,e)=> {
                if(ready && !closing && IsHandleCreated) try {BeginInvoke((Action)delegate{Fail("本地引擎意外停止。可以重新启动；已保存文件不会丢失。");});}catch{}
            };
            if(!backend.Start()) throw new InvalidOperationException("无法启动本地视频引擎。");
            job=new KillJob(backend);
            backend.BeginOutputReadLine();backend.BeginErrorReadLine();
            bool healthy=false;
            var timer=Stopwatch.StartNew();
            while(timer.Elapsed<TimeSpan.FromSeconds(125) && !closing) {
                if(backend.HasExited) throw new InvalidOperationException("本地引擎启动失败（退出码 "+backend.ExitCode+"）。请查看日志，或重新安装缺失运行组件。");
                try {
                    using(var cts=new System.Threading.CancellationTokenSource(TimeSpan.FromSeconds(4)))
                    using(var res=await http.GetAsync(new Uri(origin,"/api/health"),cts.Token)) {
                        if(res.IsSuccessStatusCode) {
                            string v=await res.Content.ReadAsStringAsync(); if(v.Contains("PianForge")) {healthy=true;break;}
                        }
                    }
                }catch{}
                await Task.Delay(400);
            }
            if(closing) return;
            if(!healthy) throw new TimeoutException("本地引擎启动超时。可能正在初始化模型；请查看日志，再点击重新启动。");
            await InitWebView();
            if(closing)return;
            state.Text="正在加载工作台…";
            web.Visible=true; web.BringToFront();
            web.CoreWebView2.Navigate(origin.AbsoluteUri);
        }
        catch(Exception ex) {
            if(!closing) {StopBackend();Fail(ex.Message);}
        }
        finally {initializing=false;}
    }

    async Task InitWebView()
    {
        if(viewInitialized) return;
        var env=await CoreWebView2Environment.CreateAsync(null,Path.Combine(root,"cache","webview2"));
        await web.EnsureCoreWebView2Async(env);
        var core=web.CoreWebView2;
        core.Settings.AreDevToolsEnabled=false;
        core.Settings.AreDefaultContextMenusEnabled=false;
        core.Settings.IsStatusBarEnabled=false;
        core.Settings.AreBrowserAcceleratorKeysEnabled=false;
        core.Settings.IsWebMessageEnabled=true;
        core.NavigationStarting+=(s,e)=>{
            Uri u;
            if(!Uri.TryCreate(e.Uri,UriKind.Absolute,out u) || !DesktopContract.IsAppUri(origin,u)) e.Cancel=true;
        };
        core.NewWindowRequested+=(s,e)=>{e.Handled=true;};
        core.PermissionRequested+=(s,e)=>{e.State=CoreWebView2PermissionState.Deny;};
        core.AddWebResourceRequestedFilter("*",CoreWebView2WebResourceContext.All);
        core.WebResourceRequested+=(s,e)=>{
            Uri u;
            if(Uri.TryCreate(e.Request.Uri,UriKind.Absolute,out u) && DesktopContract.IsAppUri(origin,u)){
                e.Request.Headers.SetHeader("X-PianForge-Desktop",token);
            } else if(u!=null && (u.Scheme=="data" || u.Scheme=="blob" || u.Scheme=="about")) {
                // Inline application images and browser's own blob URLs are local.
            } else {
                e.Response=env.CreateWebResourceResponse(new MemoryStream(new byte[0]),403,"Blocked","Content-Type: text/plain");
            }
        };
        core.WebMessageReceived+=OnMessage;
        core.DownloadStarting+=(s,e)=> {
            // Existing legacy download links use the browser download event. Always land in a native save dialog.
            using(var def=e.GetDeferral()){
                try {
                    Uri u;
                    if(!DesktopContract.TryOutputUri(origin,e.DownloadOperation.Uri,out u)) {e.Cancel=true;return;}
                    using(var dialog=SaveDialog(Path.GetFileName(e.ResultFilePath),u)){
                        if(dialog.ShowDialog(this)!=DialogResult.OK){e.Cancel=true;return;}
                        e.ResultFilePath=dialog.FileName;e.Handled=true;
                    }
                }finally{def.Complete();}
            }
        };
        core.ProcessFailed+=(s,e)=> {if(!closing) Fail("桌面界面发生错误。请退出后重新启动片炉；本地文件仍在。");};
        await core.AddScriptToExecuteOnDocumentCreatedAsync(@"(() => {
 const pending=new Map(); let i=0;
 chrome.webview.addEventListener('message',event=>{
   const m=event.data;if(!m||!pending.has(m.id))return;
   const p=pending.get(m.id);pending.delete(m.id);
   if(m.ok)p.resolve(m.result);else p.reject(new Error(m.error||'桌面操作失败'));
 });
 Object.defineProperty(window,'pianforgeDesktop',{value:Object.freeze({request(action,payload={}){
   return new Promise((resolve,reject)=>{const id='pf-'+(++i);pending.set(id,{resolve,reject});
   chrome.webview.postMessage(JSON.stringify({id,action,payload}));});
 }})});
 window.dispatchEvent(new Event('pianforge-desktop-ready'));
})();");
        core.NavigationCompleted+=async (s,e)=>{
            if(closing)return;
            if(!e.IsSuccess){Fail("工作台加载失败："+e.WebErrorStatus+"。请点重新启动。");return;}
            panel.Visible=false; web.Visible=true;ready=true;retry.Enabled=false;
            if(smokeResult!=null && !smokeFinished) await SmokeTest();
        };
        viewInitialized=true;
    }

    static string Field(Dictionary<string,object> d,string k)
    {
        object o;return d!=null&&d.TryGetValue(k,out o)&&o!=null?o.ToString():"";
    }

    async void OnMessage(object sender,CoreWebView2WebMessageReceivedEventArgs e)
    {
        Uri u; if(closing || !Uri.TryCreate(e.Source,UriKind.Absolute,out u)||!DesktopContract.IsAppUri(origin,u))return;
        string id="";
        try {
            var m=json.DeserializeObject(e.TryGetWebMessageAsString()) as Dictionary<string,object>;
            id=Field(m,"id");string action=Field(m,"action");
            if(String.IsNullOrEmpty(id)||id.Length>100||m==null) return;
            object x;var payload=m.TryGetValue("payload",out x)?x as Dictionary<string,object>:null;
            object result; string kind=Field(payload,"kind");
            switch(action){
                case "ping": result=new{desktop=true,storagePicker=true,mcp=true};break;
                case "pickFiles":
                    using(var d=new OpenFileDialog{Multiselect=true,CheckFileExists=true,Title="选择本机素材",Filter=FilterFor(kind)}){
                        result=new{paths=d.ShowDialog(this)==DialogResult.OK?d.FileNames:new string[0]};
                    }break;
                case "pickFolder":
                    using(var d=new FolderBrowserDialog{Description="选择包含参考视频或背景的文件夹",ShowNewFolderButton=false}){
                        result=new{path=d.ShowDialog(this)==DialogResult.OK?d.SelectedPath:""};
                    }break;
                case "pickStorageFolder":
                    result=PickStorageFolder(kind,Field(payload,"current"));break;
                case "mcpStatus": result=await McpStatus();break;
                case "mcpEnable": result=await ToggleMcp(true);break;
                case "mcpDisable": result=await ToggleMcp(false);break;
                case "mcpCopyConfig":
                    Clipboard.SetText(McpSession.Configuration(root));result=new{copied=true};break;
                case "saveOutput":
                    result=await SaveOutput(Field(payload,"url"),Field(payload,"name"));break;
                case "revealOutput":
                    string path=Field(payload,"path");
                    if(!exported.Contains(path)||!File.Exists(path))throw new InvalidOperationException("请先在本应用中保存成片。");
                    Process.Start("explorer.exe","/select,"+DesktopContract.QuoteArg(path));result=new{revealed=true};break;
                default: throw new InvalidOperationException("不支持的桌面操作。");
            }
            Reply(id,true,result,null);
        }
        catch(Exception ex){if(!String.IsNullOrEmpty(id))Reply(id,false,null,ex.Message);}
    }

    void Reply(string id,bool ok,object result,string error)
    {
        if(!closing)try{web.CoreWebView2.PostWebMessageAsJson(json.Serialize(new{id,ok,result,error}));}catch{}
    }
    async Task<bool> BackendMcpEnabled()
    {
        if(http==null||origin==null)throw new InvalidOperationException("请先启动片炉工作台。");
        using(var response=await http.GetAsync(new Uri(origin,"/api/mcp/status"))){
            if(!response.IsSuccessStatusCode)throw new IOException("本地MCP状态暂不可用，请稍后重试。");
            var result=json.DeserializeObject(await response.Content.ReadAsStringAsync()) as Dictionary<string,object>;
            return Field(result,"enabled")=="True";
        }
    }

    async Task SetMcpEnabled(bool enable)
    {
        if(http==null||origin==null)throw new InvalidOperationException("请先启动片炉工作台。");
        using(var body=new StringContent(enable?"{\"enabled\":true}":"{\"enabled\":false}",Encoding.UTF8,"application/json"))
        using(var response=await http.PostAsync(new Uri(origin,"/api/mcp/control"),body)){
            if(!response.IsSuccessStatusCode)throw new IOException("本地MCP授权状态未能更新，请重试。");
            var result=json.DeserializeObject(await response.Content.ReadAsStringAsync()) as Dictionary<string,object>;
            if((Field(result,"enabled")=="True")!=enable)throw new IOException("MCP授权状态校验失败。");
        }
    }

    async Task<object> McpStatus()
    {
        bool enabled=await BackendMcpEnabled();
        if(enabled&&!McpSession.IsCurrent(root,mcpToken)){
            // Lost or foreign descriptor: revoke rather than imply a live authorization.
            await SetMcpEnabled(false);enabled=false;
        }
        mcpEnabled=enabled;
        return new{enabled,config=McpSession.Configuration(root)};
    }

    async Task<object> ToggleMcp(bool enable)
    {
        if(mcpChanging)throw new IOException("MCP授权正在更新，请稍候。");
        if(http==null||origin==null||String.IsNullOrEmpty(mcpToken))throw new IOException("请先启动片炉工作台。");
        mcpChanging=true;
        try {
            if(enable){
                McpSession.Publish(root,origin.Port,mcpToken,Process.GetCurrentProcess().Id);
                try{await SetMcpEnabled(true);mcpEnabled=true;}
                catch{try{McpSession.Remove(root,mcpToken);}catch{};throw;}
            }else{
                try{await SetMcpEnabled(false);mcpEnabled=false;}
                catch{
                    try{McpSession.Remove(root,mcpToken);}catch{}
                    throw new IOException("MCP入口已断开，但授权状态未能确认。请关闭片炉或重试停用。");
                }
                McpSession.Remove(root,mcpToken);
            }
            return new{enabled=mcpEnabled};
        }finally{mcpChanging=false;}
    }

    object PickStorageFolder(string kind,string current)
    {
        if(!DesktopContract.IsStoragePickerKind(kind))
            throw new InvalidOperationException("不支持的保存位置类别。");
        string description=kind=="template"?"选择新模板抠像素材保存位置":"选择成片保存文件夹";
        string initial;
        using(var dialog=new FolderBrowserDialog{
            Description=description,ShowNewFolderButton=true,RootFolder=Environment.SpecialFolder.MyComputer
        }){
            if(DesktopContract.TryStorageDirectory(current,out initial))dialog.SelectedPath=initial;
            else if(DesktopContract.TryStorageDirectory(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments),out initial))dialog.SelectedPath=initial;
            if(dialog.ShowDialog(this)!=DialogResult.OK)return new{path=""};
            string selected;
            if(!DesktopContract.TryStorageDirectory(dialog.SelectedPath,out selected))
                throw new IOException("请选择本机普通文件夹（不可使用网络路径或链接目录）。");
            return new{path=selected};
        }
    }

    static string FilterFor(string kind)
    {
        if(kind=="video") return "视频文件|*.mp4;*.mov;*.mkv;*.avi;*.webm;*.m4v;*.flv";
        if(kind=="background") return "图片或视频|*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.mp4;*.mov;*.mkv;*.avi;*.webm;*.m4v;*.flv";
        return "素材文件|*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.mp4;*.mov;*.mkv;*.avi;*.webm;*.m4v;*.wav;*.mp3;*.m4a";
    }
    SaveFileDialog SaveDialog(string name,Uri u)
    {
        string safe=DesktopContract.SafeOutputName(name,u), ext=Path.GetExtension(safe).TrimStart('.');
        return new SaveFileDialog{Title="保存到电脑",FileName=safe,DefaultExt=ext,AddExtension=true,
            Filter=ext.ToUpperInvariant()+" 文件|*."+ext,OverwritePrompt=true,CheckPathExists=true,RestoreDirectory=true};
    }

    async Task<object> SaveOutput(string address,string name)
    {
        Uri u;
        if(!DesktopContract.TryOutputUri(origin,address,out u))throw new InvalidOperationException("无效的成片下载地址。");
        string dst;
        using(var dialog=SaveDialog(name,u)){if(dialog.ShowDialog(this)!=DialogResult.OK)return new{saved=false,path=""};dst=dialog.FileName;}
        string tmp=dst+".pianforge-"+Guid.NewGuid().ToString("N")+".part";
        try {
            using(var response=await http.GetAsync(u,HttpCompletionOption.ResponseHeadersRead)){
                if(!response.IsSuccessStatusCode)throw new IOException("成片暂不可用。请确认渲染已完成后重试。");
                using(var input=await response.Content.ReadAsStreamAsync())
                using(var output=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None,65536,true)){
                    await input.CopyToAsync(output);await output.FlushAsync();
                    if(output.Length==0 || (response.Content.Headers.ContentLength.HasValue && output.Length!=response.Content.Headers.ContentLength.Value))
                        throw new IOException("成片传输不完整，请重试。");
                }
            }
            if(File.Exists(dst)) File.Replace(tmp,dst,null);else File.Move(tmp,dst);
            exported.Add(dst);return new{saved=true,path=dst};
        }finally{if(File.Exists(tmp))try{File.Delete(tmp);}catch{}}
    }

    async Task SmokeTest()
    {
        smokeFinished=true;
        try{
            await web.CoreWebView2.ExecuteScriptAsync(@"window.__pianforgeSmoke=null;(async()=>{
 const bridge=await window.pianforgeDesktop.request('ping',{});
 const response=await fetch('/api/health');
 const data=await response.json();
 const storageResp=await fetch('/api/workshop/storage');
 const storage=await storageResp.json();
 if(!document.getElementById('wsChooseTemplateDir'))document.getElementById('btnWorkshop')?.click();
 for(let i=0;i<40&&!document.getElementById('wsChooseTemplateDir');i++)await new Promise(r=>setTimeout(r,100));
 const template=!!document.getElementById('wsChooseTemplateDir')&&!!document.getElementById('wsResetTemplateDir');
 document.querySelector('[data-ws-tab=generate]')?.click();
 const output=!!document.getElementById('wsChooseOutputDirGenerate')&&!!document.getElementById('wsResetOutputDirGenerate');
 document.querySelector('[data-ws-tab=outputs]')?.click();
 const batch=!!document.getElementById('wsExportSelectAll')&&!!document.getElementById('wsBatchExportBtn')&&!!document.getElementById('wsExportCancelBtn')&&!!document.getElementById('wsExportRetryBtn');
 const trashedOutputs=!!document.getElementById('wsTrashOutputs');
 document.querySelector('[data-ws-tab=trash]')?.click();
 const trash=trashedOutputs&&!!document.getElementById('wsTrashList')&&!!document.getElementById('wsRestoreSelected')&&!!document.getElementById('wsTrashTemplates')&&!!document.getElementById('wsTrashBackgrounds');
 document.querySelector('[data-ws-tab=mcp]')?.click();
 const mcpControls=!!document.getElementById('wsMcpEnable')&&!!document.getElementById('wsMcpDisable')&&!!document.getElementById('wsMcpCopy')&&!!document.getElementById('wsMcpConfig');
 const mcp=await window.pianforgeDesktop.request('mcpStatus',{});
 const entry=JSON.parse(mcp.config).mcpServers.pianforge;
 const mcpDefault=bridge.mcp===true&&mcp.enabled===false&&typeof entry.command==='string'&&entry.args.length===2&&!('env' in entry);
 window.__pianforgeSmoke={title:document.title,ready:!!document.getElementById('btnWorkshop'),bridge:bridge.desktop,storagePicker:bridge.storagePicker,health:response.ok&&data.ok,version:data.version,storage:storageResp.ok&&typeof storage.template_dir==='string',template,output,batch,trash,mcpControls,mcpDefault,desktopMode:document.documentElement.classList.contains('desktop-mode')};
})().catch(e=>window.__pianforgeSmoke={error:String(e)});");
            string proof="null";
            for(int i=0;i<80;i++){
                proof=await web.CoreWebView2.ExecuteScriptAsync("window.__pianforgeSmoke");
                if(proof!="null" && proof!="undefined")break;await Task.Delay(250);
            }
            var parsed=json.DeserializeObject(proof) as Dictionary<string,object>;
            bool ok=parsed!=null && Field(parsed,"version")=="0.3.5" &&
                new[]{"ready","bridge","health","storagePicker","storage","template","output","batch","trash","mcpControls","mcpDefault","desktopMode"}.All(key=>Field(parsed,key)=="True");
            // Only the explicitly selected, dedicated integration-test installation may temporarily exercise opt-in.
            // Normal app starts, ordinary smoke checks and production installations never enable MCP automatically.
            bool testMcpToggle=false;
            string smokePrefix=Path.GetFullPath(Path.Combine(root,"logs")).TrimEnd(Path.DirectorySeparatorChar)+Path.DirectorySeparatorChar;
            if(ok && Path.GetFileName(root).IndexOf("install-test-",StringComparison.OrdinalIgnoreCase)==0 &&
                Path.GetFullPath(smokeResult).StartsWith(smokePrefix,StringComparison.OrdinalIgnoreCase)){
                Exception toggleError=null;
                try{
                    await ToggleMcp(true);
                    testMcpToggle=await BackendMcpEnabled()&&McpSession.IsCurrent(root,mcpToken);
                }catch(Exception ex){toggleError=ex;}
                try{await ToggleMcp(false);}catch(Exception ex){if(toggleError==null)toggleError=ex;}
                if(toggleError!=null)throw toggleError;
                testMcpToggle=testMcpToggle&&!await BackendMcpEnabled()&&!McpSession.IsCurrent(root,mcpToken);
                ok=ok&&testMcpToggle;parsed["mcpOptInAndRevoke"]=testMcpToggle;
            }
            using(var untrusted=new HttpClient(new HttpClientHandler{UseProxy=false,AllowAutoRedirect=false})){
                using(var noAuth=await untrusted.GetAsync(new Uri(origin,"/api/health"))) {
                    if(noAuth.IsSuccessStatusCode)ok=false;
                    File.WriteAllText(smokeResult,json.Serialize(new{ok=ok,dom=parsed,windowTitle=Text,backendPort=origin.Port,unauthorizedStatus=(int)noAuth.StatusCode,log=logFile}),Encoding.UTF8);
                }
            }
        }catch(Exception ex){File.WriteAllText(smokeResult,json.Serialize(new{ok=false,error=ex.Message,log=logFile}),Encoding.UTF8);}
        Close();
    }

    void Fail(string message)
    {
        lastError=message;ready=false;
        Note(message);state.Text="片炉未能启动\n"+message; panel.Visible=true;panel.BringToFront();web.Visible=false;retry.Enabled=true;
        if(smokeResult!=null&&!smokeFinished){smokeFinished=true;File.WriteAllText(smokeResult,json.Serialize(new{ok=false,error=message,log=logFile}),Encoding.UTF8);Close();}
    }
    void StopBackend()
    {
        ready=false;
        // Remove only this native window's descriptor. Backend shutdown revokes the token regardless.
        try{McpSession.Remove(root,mcpToken);}catch{}
        mcpToken=null;mcpEnabled=false;
        if(job!=null){job.Dispose();job=null;}
        if(backend!=null){
            try{if(!backend.HasExited){
                // Fallback if the child could not be assigned to the job object.
                var p=Process.Start(new ProcessStartInfo("taskkill.exe","/PID "+backend.Id+" /T /F"){UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden});
                if(p!=null){p.WaitForExit(3000);p.Dispose();}
                if(!backend.HasExited)backend.Kill();
            }}catch{}
            backend.Dispose();backend=null;
        }
        if(http!=null){http.Dispose();http=null;}
    }
    void OnClosing(object sender,FormClosingEventArgs e){
        if(closing)return;
        if(smokeResult==null && ready && e.CloseReason==CloseReason.UserClosing &&
            MessageBox.Show(this,"退出片炉会停止当前尚未完成的处理。已经完成的成片和项目会保留。\n确定退出吗？","片炉",MessageBoxButtons.YesNo,MessageBoxIcon.Question)!=DialogResult.Yes){e.Cancel=true;return;}
        closing=true; StopBackend();
    }
}

// OS process job ensures ffmpeg and model workers started by our private engine stop with the app.
internal sealed class KillJob:IDisposable
{
    IntPtr h;
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern IntPtr CreateJobObject(IntPtr attrs,string name);
    [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr job,int cls,IntPtr data,uint len);
    [DllImport("kernel32.dll")] static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr x);
    [StructLayout(LayoutKind.Sequential)] struct Basic {public long PerProcessUserTimeLimit,PerJobUserTimeLimit; public uint LimitFlags; public UIntPtr MinimumWorkingSetSize,MaximumWorkingSetSize; public uint ActiveProcessLimit; public UIntPtr Affinity;public uint PriorityClass,SchedulingClass;}
    [StructLayout(LayoutKind.Sequential)] struct Io {public ulong ReadOperationCount,WriteOperationCount,OtherOperationCount,ReadTransferCount,WriteTransferCount,OtherTransferCount;}
    [StructLayout(LayoutKind.Sequential)] struct Extended {public Basic BasicLimitInformation;public Io IoInfo;public UIntPtr ProcessMemoryLimit,JobMemoryLimit,PeakProcessMemoryUsed,PeakJobMemoryUsed;}
    public KillJob(Process p){
        try{
            h=CreateJobObject(IntPtr.Zero,null);
            if(h==IntPtr.Zero)return;
            var e=new Extended();e.BasicLimitInformation.LimitFlags=0x00002000;
            int n=Marshal.SizeOf(typeof(Extended));IntPtr mem=Marshal.AllocHGlobal(n);
            try{Marshal.StructureToPtr(e,mem,false);
                if(!SetInformationJobObject(h,9,mem,(uint)n)||!AssignProcessToJobObject(h,p.Handle)){CloseHandle(h);h=IntPtr.Zero;}
            }finally{Marshal.FreeHGlobal(mem);}
        }catch{Dispose();}
    }
    public void Dispose(){if(h!=IntPtr.Zero){CloseHandle(h);h=IntPtr.Zero;}}
}