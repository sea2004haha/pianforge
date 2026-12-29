// PianForge native per-user setup. .NET Framework 4.6.2+ / Windows x64.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class SetupCore {
    internal const string ProductId = "PianForge.Desktop.Install.v1";
    internal const string MarkerFile = ".pianforge-install";
    internal const string PythonUrl = "https://www.python.org/ftp/python/3.13.12/python-3.13.12-amd64.exe";
    internal const string PythonSha = "96159fcb523ae404b707186a75b4104ee23851e476a5e838e14584cf1e03f981";
    internal const string WebViewUrl = "https://go.microsoft.com/fwlink/p/?LinkId=2124703";
    internal const string WebViewGuid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
    internal const long GiB = 1073741824L;
    internal static readonly Encoding Utf8 = new UTF8Encoding(false);
    internal static string NormalizeRoot(string path) {
        if(String.IsNullOrWhiteSpace(path) || !Path.IsPathRooted(path)) throw new InvalidOperationException("请选择本机绝对安装路径。");
        if(path.StartsWith(@"\\", StringComparison.Ordinal)) throw new InvalidOperationException("请使用本机磁盘，不要安装到网络共享。");
        string p=Path.GetFullPath(path).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);
        string drive=Path.GetPathRoot(p+Path.DirectorySeparatorChar).TrimEnd(Path.DirectorySeparatorChar);
        if(String.Equals(p,drive,StringComparison.OrdinalIgnoreCase)) throw new InvalidOperationException("请选独立文件夹，而非整个磁盘。");
        return p;
    }
    internal static bool IsOwned(string target) {
        string f = Path.Combine(target, MarkerFile);
        return File.Exists(f) && !HasReparsePoint(f) && String.Equals(File.ReadAllText(f,Utf8),ProductId,StringComparison.Ordinal);
    }
    static bool HasReparsePoint(string p) {
        return (File.Exists(p) || Directory.Exists(p)) && (File.GetAttributes(p)&FileAttributes.ReparsePoint) != 0;
    }
    internal static void CheckNoReparseAncestors(string p) {
        string full=Path.GetFullPath(p);
        while(!String.IsNullOrEmpty(full)) {
            if(HasReparsePoint(full)) throw new InvalidOperationException("不允许通过链接或重解析点安装、移动或卸载："+full);
            string next=Path.GetDirectoryName(full);
            if(String.Equals(next,full,StringComparison.OrdinalIgnoreCase)) break;
            full=next;
        }
    }
    internal static void ValidateTargetForInstall(string target) {
        target=NormalizeRoot(target); CheckNoReparseAncestors(target);
        if(File.Exists(target)) throw new InvalidOperationException("安装位置是文件而不是文件夹。");
        if(Directory.Exists(target) && Directory.EnumerateFileSystemEntries(target).Any() && !IsOwned(target))
            throw new InvalidOperationException("安装文件夹非空且不是片炉安装目录。请选择新建的空文件夹，旧文件不受影响。");
    }
    internal static string ValidateEntry(string name) {
        if(String.IsNullOrEmpty(name) || name.IndexOf('\\')>=0 || name.IndexOf(':')>=0 || name.StartsWith("/") || name.EndsWith("/")) throw new InvalidDataException("非法包路径："+name);
        var parts=name.Split('/');
        if(parts.Length < 2 || parts[0] != "app" || parts.Any(p=>String.IsNullOrEmpty(p)||p=="."||p==".."||p.StartsWith(".")||p.EndsWith(".")||p.EndsWith(" ")||p.IndexOfAny(Path.GetInvalidFileNameChars())>=0))
            throw new InvalidDataException("非法安装条目："+name);
        string rel=String.Join("/",parts.Skip(1).ToArray());
        bool allowed=rel=="PianForge.exe"||rel=="README.md"||rel=="requirements.txt"||rel=="pianforge_env.py"||rel=="server.py"||
            rel=="WebView2Loader.dll"||rel=="Microsoft.Web.WebView2.Core.dll"||rel=="Microsoft.Web.WebView2.WinForms.dll"||
            rel=="models/README.md"||rel=="licenses/WebView2-LICENSE.txt"||rel=="licenses/WebView2-NOTICE.txt"||rel=="licenses/INSTALLATION.md"||
            (parts.Length>=3 && (parts[1]=="engine"||parts[1]=="scripts") && rel.EndsWith(".py",StringComparison.OrdinalIgnoreCase) && !parts.Any(p=>p=="__pycache__"))||
            (parts.Length>=3 && parts[1]=="static" && new[]{".html",".css",".js",".png",".svg",".ico",".json",".woff",".woff2"}.Contains(Path.GetExtension(rel),StringComparer.OrdinalIgnoreCase));
        if(!allowed)throw new InvalidDataException("未列入允许清单的安装条目："+name);
        return name;
    }
    internal static List<string> ValidateArchive(Stream stream) {
        var list=new List<string>();var set=new HashSet<string>(StringComparer.OrdinalIgnoreCase);long size=0;
        using(var zip=new ZipArchive(stream,ZipArchiveMode.Read,true)) {
            foreach(var e in zip.Entries) {
                string n=ValidateEntry(e.FullName);
                if(!set.Add(n))throw new InvalidDataException("包内重复路径："+n);
                if(e.Length<0 || e.Length>128*1024*1024 || (size+=e.Length)>256*1024*1024 || list.Count>8192)throw new InvalidDataException("安装包内容异常过大。");
                list.Add(n);
            }
        }
        return list;
    }
    static Stream Payload() {
        var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("PianForge.Payload.zip");
        if(stream==null)throw new InvalidDataException("安装包资源缺失，请重新获取安装包。");
        return stream;
    }
    internal static List<string> VerifyPayload() {
        using(var stream=Payload()) {
            List<string> list=ValidateArchive(stream);
            foreach(string required in new[]{"app/PianForge.exe","app/server.py","app/pianforge_env.py","app/requirements.txt","app/static/index.html","app/scripts/desktop_prepare.py","app/licenses/INSTALLATION.md","app/WebView2Loader.dll","app/Microsoft.Web.WebView2.WinForms.dll","app/Microsoft.Web.WebView2.Core.dll"})if(!list.Contains(required))throw new InvalidDataException("缺少必需安装文件："+required);
            return list;
        }
    }
    internal static string UnderRoot(string root,string relative) {
        string full=Path.GetFullPath(Path.Combine(root,relative.Replace('/',Path.DirectorySeparatorChar)));
        string prefix=Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar)+Path.DirectorySeparatorChar;
        if(!full.StartsWith(prefix,StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("路径超出安装目录。");
        CheckNoReparseAncestors(full);return full;
    }
    internal static string Hash(string path) {
        using(var sha=SHA256.Create())using(var input=File.OpenRead(path))return BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();
    }
    internal static void WriteAtomic(string path,string text) {
        string temp=path+".new-"+Guid.NewGuid().ToString("N"); File.WriteAllText(temp,text,Utf8);
        if(File.Exists(path))File.Replace(temp,path,null);else File.Move(temp,path);
    }
    internal static string DefaultTarget() {
        string local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string existing=Path.Combine(local,"PianForge");
        if(IsOwned(existing))return existing;
        try {
            foreach(var key in Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall").GetSubKeyNames().Where(k=>k.StartsWith("PianForge.Desktop.",StringComparison.Ordinal)))using(var k=Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\"+key)) {
                string p=k.GetValue("InstallLocation","") as string;if(!String.IsNullOrEmpty(p)&&IsOwned(p))return p;
            }
        } catch {}
        try {
            var drives=DriveInfo.GetDrives().Where(d=>d.IsReady&&d.DriveType==DriveType.Fixed).OrderByDescending(d=>d.AvailableFreeSpace).ToList();
            var localDrive=new DriveInfo(Path.GetPathRoot(local));
            if(localDrive.AvailableFreeSpace>=10*GiB)return existing;
            var roomy=drives.FirstOrDefault(d=>d.AvailableFreeSpace>=10*GiB);
            if(roomy!=null)return Path.Combine(roomy.RootDirectory.FullName,"PianForge");
        }catch{}
        return existing;
    }
    internal static void RequireSpace(string target,bool test,Action<string> log) {
        DriveInfo drive=new DriveInfo(Path.GetPathRoot(target));
        if(!drive.IsReady || drive.DriveType!=DriveType.Fixed)throw new InvalidOperationException("请选择本机固定磁盘。");
        double free=drive.AvailableFreeSpace/(double)GiB;
        log(String.Format(CultureInfo.InvariantCulture,"安装盘 {0} 可用 {1:F1} GB；建议预留 10 GB 以上以容纳模型、缓存与视频。",drive.Name,free));
        long minimum=test?256L*1024*1024:(IsOwned(target)?1L*GiB:8L*GiB);
        if(drive.AvailableFreeSpace<minimum)throw new InvalidOperationException("空间不足，请选择空间更大的安装盘。为保护已有文件，未继续安装。");
    }
    static string AppManifestPath(string target) {return Path.Combine(target,"app","install-manifest.txt");}
    internal static void ExtractPayload(string target,Action<string> log) {
        ValidateTargetForInstall(target);Directory.CreateDirectory(target);
        string marker=Path.Combine(target,MarkerFile);
        if(!File.Exists(marker))File.WriteAllText(marker,ProductId,Utf8);
        List<string> entries=VerifyPayload();
        string stage=UnderRoot(target,".installer-stage-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        var manifest=new List<string>();
        using(var stream=Payload())using(var z=new ZipArchive(stream,ZipArchiveMode.Read)) {
            foreach(var e in z.Entries) {
                string p=UnderRoot(stage,ValidateEntry(e.FullName));
                Directory.CreateDirectory(Path.GetDirectoryName(p));
                using(Stream src=e.Open())using(Stream dst=File.Create(p))src.CopyTo(dst);
                manifest.Add(Hash(p)+"\t"+e.FullName);
            }
        }
        File.WriteAllLines(Path.Combine(stage,"app","install-manifest.txt"),manifest,Utf8);
        string newApp=UnderRoot(stage,"app"), oldApp=UnderRoot(target,"app"), backup=null;
        if(Directory.Exists(oldApp)) {
            // Retry/upgrade preserves all old app files (and any custom edits) as an explicit rollback.
            if(!File.Exists(AppManifestPath(target)))throw new InvalidOperationException("原 app 目录缺少安装清单，不覆盖；请选择其他空目录。");
            backup=UnderRoot(target,"app.previous-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+"-"+Guid.NewGuid().ToString("N").Substring(0,6));
            Directory.Move(oldApp,backup);
        }
        try {Directory.Move(newApp,oldApp);} catch {if(backup!=null&&!Directory.Exists(oldApp))Directory.Move(backup,oldApp);throw;}
        Directory.Delete(stage); // validated generated empty stage only.
        if(backup!=null)log("旧版本保留："+backup);
        log("程序文件校验、释放完成（不包含用户视频或模型）。");
    }
    internal static string Q(string s) {
        if(s==null)return "\"\"";
        // Standard Windows argv escaping for quotes and trailing slash.
        var b=new StringBuilder("\"");int slash=0;foreach(char c in s){
            if(c=='\\'){slash++;continue;}
            if(c=='"'){b.Append('\\',slash*2+1).Append(c);slash=0;continue;}
            b.Append('\\',slash).Append(c);slash=0;
        }b.Append('\\',slash*2).Append('"');return b.ToString();
    }
    internal static void SetEnvironment(ProcessStartInfo psi,string target) {
        foreach(var p in new[]{"runtime","data/projects","data/workshop","models","tools","logs","cache/huggingface","cache/paddle","cache/u2net","cache/pip","cache/webview2","cache/tmp","cache/torch","cache/xdg","cache/numba","cache/matplotlib"})Directory.CreateDirectory(UnderRoot(target,p));
        string[,] vars={
          {"PIANFORGE_DATA","data/projects"},{"PIANFORGE_WORKSHOP","data/workshop"},{"PIANFORGE_MODELS","models"},{"PIANFORGE_TOOLS","tools"},
          {"HF_HOME","cache/huggingface"},{"HUGGINGFACE_HUB_CACHE","cache/huggingface/hub"},{"PADDLE_PDX_CACHE_HOME","cache/paddle"},
          {"U2NET_HOME","cache/u2net"},{"PIP_CACHE_DIR","cache/pip"},{"TEMP","cache/tmp"},{"TMP","cache/tmp"},
          {"TORCH_HOME","cache/torch"},{"XDG_CACHE_HOME","cache/xdg"},{"NUMBA_CACHE_DIR","cache/numba"},{"MPLCONFIGDIR","cache/matplotlib"},{"WEBVIEW2_USER_DATA_FOLDER","cache/webview2"}
        };
        for(int i=0;i<vars.GetLength(0);i++)psi.EnvironmentVariables[vars[i,0]]=UnderRoot(target,vars[i,1]);
        psi.EnvironmentVariables["PIANFORGE_DESKTOP"]="1";psi.EnvironmentVariables["PIANFORGE_NO_BROWSER"]="1";
        psi.EnvironmentVariables["PIANFORGE_INSTALL_ROOT"]=target;
        psi.EnvironmentVariables["PYTHONIOENCODING"]="utf-8";psi.EnvironmentVariables["PYTHONUTF8"]="1";psi.EnvironmentVariables["PYTHONNOUSERSITE"]="1";psi.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"]="1";
        psi.EnvironmentVariables.Remove("PYTHONHOME");psi.EnvironmentVariables.Remove("PYTHONPATH");
        psi.EnvironmentVariables.Remove("VIRTUAL_ENV");spiRemove(psi,"HF_HUB_OFFLINE");spiRemove(psi,"TRANSFORMERS_OFFLINE");
    }
    static void spiRemove(ProcessStartInfo psi,string key){if(psi.EnvironmentVariables.ContainsKey(key))psi.EnvironmentVariables.Remove(key);}
    internal static int Run(string exe,string args,string cwd,string target,Action<string> log,int timeoutMs=0) {
        var psi=new ProcessStartInfo(exe,args){WorkingDirectory=cwd,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Utf8,StandardErrorEncoding=Utf8};
        if(target!=null)SetEnvironment(psi,target);
        using(var child=new Process()){child.StartInfo=psi;
            child.OutputDataReceived+=(s,e)=>{if(e.Data!=null)log(e.Data);};child.ErrorDataReceived+=(s,e)=>{if(e.Data!=null)log(e.Data);};
            if(!child.Start())throw new InvalidOperationException("无法启动："+Path.GetFileName(exe));
            child.BeginOutputReadLine();child.BeginErrorReadLine();
            if(timeoutMs>0&&!child.WaitForExit(timeoutMs)){try{child.Kill();}catch{}throw new InvalidOperationException("执行超时："+Path.GetFileName(exe));}
            child.WaitForExit();return child.ExitCode;
        }
    }
    static bool Python313(string path) {
        if(String.IsNullOrEmpty(path)||!Path.IsPathRooted(path)||!File.Exists(path)||path.IndexOf("\\Microsoft\\WindowsApps\\",StringComparison.OrdinalIgnoreCase)>=0||new FileInfo(path).Length==0)return false;
        try {
            var psi=new ProcessStartInfo(path,"-I -c "+Q("import sys, struct,sysconfig; sys.exit(0 if sys.version_info[:2]==(3,13) and struct.calcsize('P')==8 and not sysconfig.get_config_var('Py_GIL_DISABLED') else 1)")){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};
            using(var p=Process.Start(psi)){if(!p.WaitForExit(12000)){try{p.Kill();}catch{}return false;}return p.ExitCode==0;}
        }catch{return false;}
    }
    static IEnumerable<string> PythonCandidates() {
        var values=new List<string>();
        foreach(var h in new[]{RegistryHive.CurrentUser,RegistryHive.LocalMachine})foreach(var view in new[]{RegistryView.Registry64,RegistryView.Registry32})try {
            using(var b=RegistryKey.OpenBaseKey(h,view))using(var k=b.OpenSubKey(@"SOFTWARE\Python\PythonCore\3.13\InstallPath")){
                if(k!=null){string e=k.GetValue("ExecutablePath") as string;string d=k.GetValue("") as string;if(!String.IsNullOrEmpty(e))values.Add(e);if(!String.IsNullOrEmpty(d))values.Add(Path.Combine(d,"python.exe"));}
            }
        }catch{}
        string local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);values.Add(Path.Combine(local,@"Programs\Python\Python313\python.exe"));
        values.Add(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),@"Python313\python.exe"));
        foreach(var dir in (Environment.GetEnvironmentVariable("PATH")??"").Split(Path.PathSeparator))try{
            if(!String.IsNullOrWhiteSpace(dir)){string p=Path.Combine(dir.Trim('"'),"python.exe");if(File.Exists(p))values.Add(Path.GetFullPath(p));}
        }catch{}
        // Resolve registered launcher only (avoid arbitrary shell execution).
        foreach(var launch in new[]{Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows),"py.exe"),Path.Combine(local,@"Programs\Python\Launcher\py.exe")})if(File.Exists(launch))try{
            var psi=new ProcessStartInfo(launch,"-3.13 -I -c "+Q("import sys;print(sys.executable)")){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};
            using(var p=Process.Start(psi)){if(p.WaitForExit(15000)&&p.ExitCode==0){string s=p.StandardOutput.ReadToEnd().Trim();if(!String.IsNullOrEmpty(s))values.Add(s);}}
        }catch{}
        return values.Distinct(StringComparer.OrdinalIgnoreCase);
    }
    static void Download(string url,string dest,string sha,Action<string> log,bool authMicrosoft=false) {
        if(File.Exists(dest) && !String.IsNullOrEmpty(sha) && String.Equals(Hash(dest),sha,StringComparison.OrdinalIgnoreCase)){log("续用已校验下载："+Path.GetFileName(dest));return;}
        if(File.Exists(dest) && authMicrosoft && SignedByMicrosoft(dest)){log("续用已签名下载："+Path.GetFileName(dest));return;}
        string part=dest+".part.exe";
        // Never resume unknown partial data from arbitrary server. Verified completed downloads are reused.
        ServicePointManager.SecurityProtocol=SecurityProtocolType.Tls12;
        var request=(HttpWebRequest)WebRequest.Create(url);request.UserAgent="PianForge-Setup/1.0";request.Timeout=60000;request.ReadWriteTimeout=60000;request.AllowAutoRedirect=true;
        log("正在下载 "+Path.GetFileName(dest));
        using(var response=(HttpWebResponse)request.GetResponse())using(var source=response.GetResponseStream())using(var output=File.Create(part)) {
            if(response.ResponseUri.Scheme!="https")throw new InvalidOperationException("拒绝非HTTPS下载地址。");
            long total=response.ContentLength,done=0,last=0;
            byte[] buffer=new byte[128*1024];int n;
            while((n=source.Read(buffer,0,buffer.Length))>0){output.Write(buffer,0,n);done+=n;if(done-last>=1024*1024){last=done;log(String.Format(CultureInfo.InvariantCulture,"下载 {0:F1} MB{1}",done/(1024.0*1024),total>0?String.Format(CultureInfo.InvariantCulture," / {0:F1} MB",total/(1024.0*1024)):""));}if(done>256*1024*1024L)throw new InvalidOperationException("下载体积异常。");}
            if(total>=0 && done!=total)throw new InvalidDataException("下载未完成，请重试。");
        }
        if(!String.IsNullOrEmpty(sha)&&!String.Equals(Hash(part),sha,StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("下载SHA-256不匹配，不执行此文件。");
        if(authMicrosoft&&!SignedByMicrosoft(part))throw new InvalidDataException("微软下载文件签名验证失败，不执行。");
        if(File.Exists(dest))File.Replace(part,dest,null);else File.Move(part,dest);
        log("下载与完整性验证完成。");
    }
    static bool SignedByMicrosoft(string p) {
        string code="$s=Get-AuthenticodeSignature -LiteralPath '"+p.Replace("'","''")+"';if($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match '(^|,\\s*)(CN|O)=Microsoft Corporation(,|$)'){exit 0}else{exit 1}";
        try{
            string ps=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows),@"System32\WindowsPowerShell\v1.0\powershell.exe");
            return Run(ps,"-NoLogo -NoProfile -NonInteractive -EncodedCommand "+Convert.ToBase64String(Encoding.Unicode.GetBytes(code)),Path.GetDirectoryName(p),null,s=>{},60000)==0;
        }catch{return false;}
    }
    internal static bool WebViewReady(){
        foreach(var hive in new[]{RegistryHive.LocalMachine,RegistryHive.CurrentUser})foreach(var view in new[]{RegistryView.Registry32,RegistryView.Registry64})try {
            using(var b=RegistryKey.OpenBaseKey(hive,view))using(var k=b.OpenSubKey(@"SOFTWARE\Microsoft\EdgeUpdate\Clients\"+WebViewGuid)){
                Version v;string s=k==null?null:k.GetValue("pv") as string;if(Version.TryParse(s,out v)&&v>new Version(0,0,0,0))return true;
            }
        }catch{}
        return false;
    }
    static void EnsureWebView(string target,bool test,Action<string> log) {
        if(WebViewReady()){log("WebView2 桌面运行时已就绪。");return;}
        if(test)throw new InvalidOperationException("测试机缺少 WebView2；测试模式不会下载运行时。");
        string dir=UnderRoot(target,"runtime/downloads");Directory.CreateDirectory(dir);
        string installer=Path.Combine(dir,"MicrosoftEdgeWebView2Setup.exe");Download(WebViewUrl,installer,null,log,true);
        int result=Run(installer,"/silent /install",dir,target,log,900000);
        if(result!=0 || !WebViewReady())throw new InvalidOperationException("WebView2 安装未完成（"+result+"），请联网后重试。");
    }
    internal static string EnsurePython(string target,string testPython,Action<string> log) {
        string pathFile=UnderRoot(target,"runtime/python-path.txt");
        string venv=UnderRoot(target,@"runtime/venv/Scripts/python.exe");
        if(!String.IsNullOrEmpty(testPython)){
            testPython=Path.GetFullPath(testPython);
            if(!Python313(testPython))throw new InvalidOperationException("明确测试 Python 不是受支持的 3.13 x64。");
            WriteAtomic(pathFile,testPython);log("测试模式：复用明确指定的现机Python，只做无网络核心检查。");return testPython;
        }
        if(Python313(venv)){WriteAtomic(pathFile,venv);log("片炉专用 Python 已准备。");return venv;}
        string privatePy=UnderRoot(target,@"runtime/python/python.exe");
        string basePy=Python313(privatePy)?privatePy:PythonCandidates().FirstOrDefault(Python313);
        if(String.IsNullOrEmpty(basePy)){
            string dir=UnderRoot(target,"runtime/downloads");Directory.CreateDirectory(dir);
            string installer=Path.Combine(dir,"python-3.13.12-amd64.exe");
            Download(PythonUrl,installer,PythonSha,log);
            string installDir=UnderRoot(target,"runtime/python");
            int result=Run(installer,"/quiet InstallAllUsers=0 TargetDir="+Q(installDir)+" Include_pip=1 Include_launcher=0 Include_test=0 Include_doc=0 Include_tcltk=0 Include_debug=0 Include_symbols=0 PrependPath=0 AssociateFiles=0 Shortcuts=0",dir,target,log,600000);
            if((result!=0&&result!=3010)||!Python313(privatePy))throw new InvalidOperationException("Python 安装未完成（"+result+"），请检查日志后重试。");
            basePy=privatePy;
        }else log("已找到兼容 Python 3.13 x64，将仅创建片炉独立环境，不修改原来的包。");
        // A failed previous venv attempt is never deleted recursively; let venv repair it in place.
        int code=Run(basePy,"-I -m venv "+Q(UnderRoot(target,"runtime/venv")),UnderRoot(target,"app"),target,log,600000);
        if(code!=0||!Python313(venv))throw new InvalidOperationException("片炉独立 Python 环境创建失败（"+code+"）。");
        WriteAtomic(pathFile,venv);return venv;
    }
    static void CopyTestModels(string source,string target,Action<string> log) {
        if(String.IsNullOrWhiteSpace(source))return;
        string[,] rows={{"birefnet_lite.onnx","5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333"},{"bgm_hd.onnx","6d6c3fbecbc330d070c3d89c7542ef476f849e7d5e7e8c914f85ba5730d744dd"}};
        for(int i=0;i<rows.GetLength(0);i++){
            string src=Path.Combine(Path.GetFullPath(source),rows[i,0]);if(!File.Exists(src)||Hash(src)!=rows[i,1])throw new InvalidDataException("测试模型错误："+rows[i,0]);
            string dst=UnderRoot(target,"models/"+rows[i,0]);Directory.CreateDirectory(Path.GetDirectoryName(dst));
            if(!File.Exists(dst))File.Copy(src,dst);
            if(Hash(dst)!=rows[i,1])throw new InvalidDataException("测试模型目标冲突："+rows[i,0]);
        }
        log("测试：仅本机隔离复制2个已知校验值的模型；最终安装包中没有模型。");
    }
    internal class Result {public bool Full,Core;public string Python;}
    internal static Result Install(string target,bool test,string testPython,string testModels,Action<string> log) {
        target=NormalizeRoot(target);ValidateTargetForInstall(target);RequireSpace(target,test,log);
        Directory.CreateDirectory(target);
        // Root lock prevents simultaneous installs; persistent file is harmless and only under this install target.
        string marker=UnderRoot(target,MarkerFile);if(!File.Exists(marker))File.WriteAllText(marker,ProductId,Utf8);
        using(var guard=new FileStream(UnderRoot(target,".setup-lock"),FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None)){
            string app=UnderRoot(target,"app"), runtime=UnderRoot(target,"runtime");Directory.CreateDirectory(runtime);
            ExtractPayload(target,log);
            var psi=new ProcessStartInfo();SetEnvironment(psi,target); // creates selected-dir caches
            if(!test) {
                string localSetup=UnderRoot(target,"PianForge-Setup.exe"), self=Assembly.GetExecutingAssembly().Location;
                if(!String.Equals(Path.GetFullPath(self),localSetup,StringComparison.OrdinalIgnoreCase)){
                    string tmp=localSetup+".new-"+Guid.NewGuid().ToString("N");File.Copy(self,tmp);
                    if(File.Exists(localSetup))File.Replace(tmp,localSetup,null);else File.Move(tmp,localSetup);
                }
            }
            EnsureWebView(target,test,log);
            string python=EnsurePython(target,testPython,log);
            CopyTestModels(testModels,target,log);
            string prepare=UnderRoot(target,"app/scripts/desktop_prepare.py");
            log(test?"测试只检查已有核心能力，不安装或联网。":"正在自动配置完整运行组件及 AI 模型。本步骤可能需要较长时间，请耐心等待。");
            int code=Run(python,"-u "+Q(prepare)+" --profile "+(test?"core --check-only":"full"),app,target,log);
            bool full=!test&&code==0;bool core=full||(test?code==0:Run(python,"-u "+Q(prepare)+" --profile core --check-only",app,target,log)==0);
            string readiness=full?"full":core?"core":"incomplete";
            WriteAtomic(UnderRoot(target,"runtime/readiness.txt"),readiness);
            if(!test)Register(target,log);
            log(full?"全部运行组件和模型准备完成。":core?"核心能力就绪；完整插件未全部验证，可稍后重试。":"尚有必需运行组件未就绪，不能启动。请查看日志并重试。");
            return new Result{Full=full,Core=core,Python=python};
        }
    }
    static string InstallId(string target) {
        using(var h=SHA256.Create())return BitConverter.ToString(h.ComputeHash(Utf8.GetBytes(target.ToUpperInvariant()))).Replace("-","").Substring(0,12).ToLowerInvariant();
    }
    static string RegistryName(string target){return "PianForge.Desktop."+InstallId(target);}
    static string ShortcutPath(string target,bool desktop) {
        string parent=Environment.GetFolderPath(desktop?Environment.SpecialFolder.DesktopDirectory:Environment.SpecialFolder.Programs);
        return Path.Combine(parent,"片炉 PianForge ("+InstallId(target).Substring(0,6)+").lnk");
    }
    static void Shortcut(string path,string executable,string cwd) {
        Type type=Type.GetTypeFromProgID("WScript.Shell");if(type==null)throw new InvalidOperationException("快捷方式组件不可用。");
        dynamic shell=Activator.CreateInstance(type);dynamic link=shell.CreateShortcut(path);
        link.TargetPath=executable;link.WorkingDirectory=cwd;link.Description="片炉 PianForge 本地视频工作台";link.IconLocation=executable+",0";link.Save();
    }
    static void Register(string target,Action<string> log) {
        try{
            string exe=UnderRoot(target,"app/PianForge.exe");
            foreach(bool desktop in new[]{true,false}){
                string path=ShortcutPath(target,desktop);
                if(File.Exists(path)){
                    var type=Type.GetTypeFromProgID("WScript.Shell");dynamic shell=Activator.CreateInstance(type);dynamic link=shell.CreateShortcut(path);
                    if(!String.Equals((string)link.TargetPath,exe,StringComparison.OrdinalIgnoreCase)){log("保留已有快捷方式："+path);continue;}
                }
                Shortcut(path,exe,Path.GetDirectoryName(exe));
            }
            string uninstall=UnderRoot(target,"PianForge-Setup.exe");
            using(var k=Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\"+RegistryName(target))){
                k.SetValue("DisplayName","片炉 PianForge");k.SetValue("DisplayVersion","0.3.0");k.SetValue("InstallLocation",target);k.SetValue("DisplayIcon",exe);k.SetValue("UninstallString",Q(uninstall)+" --uninstall --target "+Q(target));k.SetValue("NoModify",1,RegistryValueKind.DWord);k.SetValue("Publisher","PianForge");
            }
            log("已建立桌面/开始菜单入口与 Windows 应用卸载记录。");
        }catch(Exception ex){log("快捷方式/卸载登记未完成："+ex.Message+"；仍可从安装目录打开 app\\PianForge.exe。");}
    }
    static void RemoveMatchingShortcut(string target,bool desktop) {
        string path=ShortcutPath(target,desktop);if(!File.Exists(path))return;
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));dynamic link=shell.CreateShortcut(path);
        if(String.Equals((string)link.TargetPath,UnderRoot(target,"app/PianForge.exe"),StringComparison.OrdinalIgnoreCase))File.Delete(path);
    }
    internal static void Uninstall(string target,Action<string> log) {
        target=NormalizeRoot(target);CheckNoReparseAncestors(target);if(!IsOwned(target))throw new InvalidOperationException("这不是片炉安装目录，未删除任何文件。");
        string manifest=AppManifestPath(target);
        if(!File.Exists(manifest))throw new InvalidOperationException("未找到安装清单；为保护资料，停止卸载。");
        // Preflight all entries, then remove only known unmodified application files.
        var items=new List<Tuple<string,string>>();
        foreach(var line in File.ReadAllLines(manifest,Utf8)){
            int sep=line.IndexOf('\t');if(sep!=64)throw new InvalidDataException("安装清单格式错误。");
            string p=UnderRoot(target,ValidateEntry(line.Substring(sep+1)));items.Add(Tuple.Create(p,line.Substring(0,sep)));
        }
        int removed=0,retained=0;
        foreach(var item in items)if(File.Exists(item.Item1)){
            if(Hash(item.Item1)==item.Item2){File.Delete(item.Item1);removed++;}else{retained++;log("保留用户修改："+item.Item1);}
        }
        foreach(bool desk in new[]{true,false})try{RemoveMatchingShortcut(target,desk);}catch(Exception ex){log("保留未确认快捷方式："+ex.Message);}
        try{Registry.CurrentUser.DeleteSubKeyTree(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\"+RegistryName(target),false);}catch{}
        log("已卸载"+removed+"个未改动程序文件。保留"+retained+"个本机修改文件、所有项目/视频/模型/缓存、独立Python、回退副本及安全安装清单："+target);
    }
    internal static void Launch(string target) {
        string exe=UnderRoot(target,"app/PianForge.exe");
        string ready=UnderRoot(target,"runtime/readiness.txt");if(!File.Exists(ready)||File.ReadAllText(ready,Utf8)=="incomplete")throw new InvalidOperationException("核心组件未至就绪状态，请先重试安装。");
        var p=new ProcessStartInfo(exe){WorkingDirectory=Path.GetDirectoryName(exe),UseShellExecute=false};
        SetEnvironment(p,target);Process.Start(p);
    }
}

internal sealed class SetupWindow : Form {
    readonly TextBox pathBox=new TextBox(),logBox=new TextBox();
    readonly Button browse=new Button(),install=new Button(),open=new Button(),close=new Button();
    readonly Label status=new Label();readonly ProgressBar progress=new ProgressBar();
    bool running; string target; readonly object logGate=new object();
    public SetupWindow(string initial) {
        Text="片炉 PianForge 安装向导";Font=new Font("Microsoft YaHei UI",10F);Size=new Size(790,635);MinimumSize=new Size(650,500);StartPosition=FormStartPosition.CenterScreen;
        var root=new TableLayoutPanel{Dock=DockStyle.Fill,Padding=new Padding(22),ColumnCount=1,RowCount=7};Controls.Add(root);
        root.RowStyles.Add(new RowStyle(SizeType.Absolute,46));root.RowStyles.Add(new RowStyle(SizeType.Absolute,82));root.RowStyles.Add(new RowStyle(SizeType.Absolute,45));root.RowStyles.Add(new RowStyle(SizeType.Absolute,34));root.RowStyles.Add(new RowStyle(SizeType.Percent,100));root.RowStyles.Add(new RowStyle(SizeType.Absolute,34));root.RowStyles.Add(new RowStyle(SizeType.Absolute,52));
        root.Controls.Add(new Label{Text="安装片炉 · 本地视频工作台",AutoSize=true,Font=new Font("Microsoft YaHei UI",19F,FontStyle.Bold),Dock=DockStyle.Fill});
        root.Controls.Add(new Label{Text="无需手动配置 Python、FFmpeg、OCR、语音、抠像模型。首次安装需要联网下载免费运行组件（可能数 GB），模型留在本机；Edge TTS 新配音仍需联网。建议安装盘至少预留 10 GB。点击安装即同意按组件原发布方许可下载使用；未授权再分发模型不会随本安装包提供。",Dock=DockStyle.Fill});
        var line=new TableLayoutPanel{ColumnCount=2,Dock=DockStyle.Fill};line.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));line.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,102));
        pathBox.Text=initial??SetupCore.DefaultTarget();pathBox.Dock=DockStyle.Fill;browse.Text="浏览…";browse.Dock=DockStyle.Fill;line.Controls.Add(pathBox);line.Controls.Add(browse);root.Controls.Add(line);
        status.Text="准备安装。请核对安装位置；已有非片炉项目不会被覆盖。";status.Dock=DockStyle.Fill;root.Controls.Add(status);
        logBox.Multiline=true;logBox.ReadOnly=true;logBox.ScrollBars=ScrollBars.Both;logBox.WordWrap=false;logBox.Font=new Font("Consolas",9F);logBox.Dock=DockStyle.Fill;root.Controls.Add(logBox);
        progress.Dock=DockStyle.Fill;progress.Style=ProgressBarStyle.Blocks;root.Controls.Add(progress);
        var buttons=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.RightToLeft};
        foreach(var b in new[]{close,open,install}){b.Width=150;b.Height=35;buttons.Controls.Add(b);}
        install.Text="一键完整安装";close.Text="关闭";open.Text="启动片炉";open.Enabled=false;root.Controls.Add(buttons);
        browse.Click+=(s,e)=>{using(var dlg=new FolderBrowserDialog{Description="请选择片炉安装位置",ShowNewFolderButton=true}){if(dlg.ShowDialog()==DialogResult.OK){string p=dlg.SelectedPath;pathBox.Text=SetupCore.IsOwned(p)?p:Path.Combine(p,"PianForge");}}};
        install.Click+=async(s,e)=>await StartInstall();close.Click+=(s,e)=>Close();open.Click+=(s,e)=>{try{SetupCore.Launch(target);Close();}catch(Exception ex){MessageBox.Show(ex.Message,"无法启动");}};
        FormClosing+=(s,e)=>{if(running){e.Cancel=true;MessageBox.Show("当前正在配置运行组件。请等待当前步骤结束；已完成文件会保留供重试。","正在安装");}};
    }
    void Log(string line){
        string stamp=DateTime.Now.ToString("HH:mm:ss")+" "+line;
        try{if(target!=null&&SetupCore.IsOwned(target)){
            string dir=SetupCore.UnderRoot(target,"logs");Directory.CreateDirectory(dir);
            lock(logGate)File.AppendAllText(Path.Combine(dir,"setup.log"),stamp+Environment.NewLine,SetupCore.Utf8);
        }}catch{}
        try{if(!IsDisposed)BeginInvoke((Action)(()=>{logBox.AppendText(stamp+Environment.NewLine);}));}catch{}
    }
    async Task StartInstall(){
        if(running)return;try{target=SetupCore.NormalizeRoot(pathBox.Text);SetupCore.ValidateTargetForInstall(target);}catch(Exception ex){MessageBox.Show(ex.Message,"安装位置");return;}
        running=true;install.Enabled=browse.Enabled=pathBox.Enabled=close.Enabled=open.Enabled=false;status.Text="正在准备程序及运行组件…";progress.Style=ProgressBarStyle.Marquee;
        try{
            var result=await Task.Run(()=>SetupCore.Install(target,false,null,null,Log));
            status.Text=result.Full?"完整安装完成，可以启动片炉。":result.Core?"核心可用，部分插件未就绪。可重试或启动核心功能。":"组件未就绪，请根据日志重试。";
            open.Enabled=result.Core;install.Text=result.Full?"重新检查／修复":"重试完整安装";progress.Style=ProgressBarStyle.Blocks;progress.Value=result.Full?100:result.Core?70:0;
        }catch(Exception ex){Log(ex.Message);status.Text="安装未完成，已保留现有内容。检查日志后重试。";install.Text="重试完整安装";progress.Style=ProgressBarStyle.Blocks;progress.Value=0;}
        finally{running=false;install.Enabled=browse.Enabled=pathBox.Enabled=close.Enabled=true;}
    }
}

internal static class SetupProgram {
    static string Arg(string[] args,string key){int i=Array.IndexOf(args,key);return i>=0&&i+1<args.Length?args[i+1]:null;}
    static bool Has(string[] args,string key){return Array.IndexOf(args,key)>=0;}
    static void ConsoleLog(string line){try{Console.WriteLine(line);}catch{}}
    [STAThread] public static int Main(string[] args) {
        try {
            if(Has(args,"--verify-payload")) {
                List<string> manifest=SetupCore.VerifyPayload();string output=Arg(args,"--result");
                if(output!=null)File.WriteAllLines(output,manifest,SetupCore.Utf8);ConsoleLog("Verified "+manifest.Count+" payload files.");return 0;
            }
            string target=Arg(args,"--target");
            if(Has(args,"--uninstall")){
                if(target==null)target=Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
                if(MessageBox.Show("卸载片炉程序？项目视频、模型、缓存、本地修改和备份均保留。","片炉卸载",MessageBoxButtons.YesNo,MessageBoxIcon.Question)!=DialogResult.Yes)return 0;
                var notes=new List<string>();SetupCore.Uninstall(target,s=>notes.Add(s));MessageBox.Show(String.Join(Environment.NewLine,notes.ToArray()),"已卸载程序");return 0;
            }
            if(Has(args,"--test-install")){
                string py=Arg(args,"--reuse-tested-python");if(String.IsNullOrEmpty(target)||String.IsNullOrEmpty(py))return 2;
                target=SetupCore.NormalizeRoot(target);SetupCore.ValidateTargetForInstall(target);
                string resultFile=Arg(args,"--result");
                Action<string> log=s=>{ConsoleLog(s);try{if(SetupCore.IsOwned(target)){string dir=SetupCore.UnderRoot(target,"logs");Directory.CreateDirectory(dir);File.AppendAllText(Path.Combine(dir,"setup-test.log"),s+Environment.NewLine,SetupCore.Utf8);}}catch{}};
                var result=SetupCore.Install(target,true,py,Arg(args,"--test-models-source"),log);
                if(resultFile!=null)File.WriteAllText(resultFile,result.Core?"test-core-ready":"test-core-incomplete",SetupCore.Utf8);
                if(result.Core&&!Has(args,"--no-launch"))SetupCore.Launch(target);return result.Core?0:1;
            }
            if(Has(args,"--reuse-tested-python")||Has(args,"--test-models-source"))return 2;
            Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);Application.Run(new SetupWindow(target));return 0;
        }catch(Exception ex){
            if(Has(args,"--verify-payload")||Has(args,"--test-install")){string output=Arg(args,"--result");if(output!=null)try{File.WriteAllText(output,ex.ToString(),SetupCore.Utf8);}catch{}ConsoleLog(ex.ToString());}
            else MessageBox.Show(ex.Message,"片炉安装失败",MessageBoxButtons.OK,MessageBoxIcon.Error);return 1;
        }
    }
}
