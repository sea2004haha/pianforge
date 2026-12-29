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
using System.Web.Script.Serialization;
using Microsoft.Win32;

internal static class SetupCore {
    internal const string ProductId = "PianForge.Desktop.Install.v1";
    internal const string MarkerFile = ".pianforge-install";
    internal const string ReleaseVersion = "0.3.4";
    internal const string PythonUrl = "https://www.python.org/ftp/python/3.13.12/python-3.13.12-amd64.exe";
    internal const string PythonSha = "96159fcb523ae404b707186a75b4104ee23851e476a5e838e14584cf1e03f981";
    internal const string WebViewUrl = "https://go.microsoft.com/fwlink/p/?LinkId=2124703";
    internal const string WebViewGuid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
    internal const long GiB = 1073741824L;
    internal const long InitialReserveBytes = 512L * 1024 * 1024;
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
            rel=="models/README.md"||rel=="licenses/WebView2-LICENSE.txt"||rel=="licenses/WebView2-NOTICE.txt"||rel=="licenses/INSTALLATION.md"||rel=="licenses/OCR-models-LICENSE.txt"||rel=="licenses/OCR-models-NOTICE.md"||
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
    internal static void RequirePayloadFiles(ICollection<string> list) {
        foreach(string required in new[]{"app/PianForge.exe","app/server.py","app/pianforge_env.py","app/requirements.txt","app/static/index.html","app/scripts/desktop_prepare.py","app/scripts/ocr_resources.py","app/licenses/INSTALLATION.md","app/WebView2Loader.dll","app/Microsoft.Web.WebView2.WinForms.dll","app/Microsoft.Web.WebView2.Core.dll","app/engine/composite.py","app/engine/workshop_paths.py","app/engine/output_export.py","app/engine/mcp_api.py","app/scripts/mcp_server.py","app/licenses/OCR-models-LICENSE.txt","app/licenses/OCR-models-NOTICE.md"})
            if(!list.Contains(required))throw new InvalidDataException("缺少必需安装文件："+required);
    }
    static readonly string[] OcrNames={"PP-OCRv5_mobile_det","PP-OCRv5_mobile_rec"};
    static readonly string[] OcrFiles={"inference.json","inference.pdiparams","inference.yml"};
    static readonly string[] OcrLicenses={"OCR-models-LICENSE.txt","OCR-models-NOTICE.md"};
    internal static string ValidateOcrEntry(string entry) {
        if(!OcrNames.SelectMany(n=>OcrFiles.Select(f=>n+"/"+f)).Contains(entry,StringComparer.Ordinal))
            throw new InvalidDataException("OCR备用资源未列入批准的6件白名单："+entry);
        return entry;
    }
    sealed class OcrSpec {internal string Sha;internal long Bytes;}
    static Stream RequiredResource(string name) {
        var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
        if(stream==null)throw new InvalidDataException("安装器缺少必要资源："+name);
        return stream;
    }
    static Dictionary<string,OcrSpec> ReadOcrManifest() {
        string text;using(var stream=RequiredResource("PianForge.OcrManifest.json")){
            if(StreamSha(stream)!="4833fdefc614293d8e6b241a67076bab61d343c0a592094616e4513a515e0922")throw new InvalidDataException("OCR官方资源清单SHA不匹配。");
            stream.Position=0;using(var reader=new StreamReader(stream,Utf8,true))text=reader.ReadToEnd();
        }
        if(text.Length>32768)throw new InvalidDataException("OCR许可资源清单过大。");
        var raw=new JavaScriptSerializer().DeserializeObject(text) as Dictionary<string,object>;
        if(raw==null||!raw.ContainsKey("schema")||!(raw["schema"] is int)||(int)raw["schema"]!=1||!raw.ContainsKey("license")||raw["license"] as string!="Apache-2.0"||!raw.ContainsKey("files"))
            throw new InvalidDataException("OCR官方许可或清单格式错误。");
        var files=raw["files"] as Dictionary<string,object>;
        string[] expected=OcrNames.SelectMany(n=>OcrFiles.Select(f=>n+"/"+f)).Concat(OcrLicenses).ToArray();
        if(files==null||files.Count!=expected.Length||expected.Any(f=>!files.ContainsKey(f)))throw new InvalidDataException("OCR许可资源清单必须准确包含6模型与2许可文件。");
        var spec=new Dictionary<string,OcrSpec>(StringComparer.Ordinal);
        foreach(string f in expected) {
            var item=files[f] as Dictionary<string,object>;
            if(item==null||!item.ContainsKey("sha256")||!item.ContainsKey("size"))throw new InvalidDataException("OCR清单缺少校验项："+f);
            string sha=item["sha256"] as string;
            if(String.IsNullOrEmpty(sha)||sha.Length!=64||sha.Any(c=>!Uri.IsHexDigit(c)))throw new InvalidDataException("OCR资源SHA格式错误："+f);
            object rawSize=item["size"];
            if(!(rawSize is int)&&!(rawSize is long))throw new InvalidDataException("OCR资源字节数格式错误："+f);
            long length=Convert.ToInt64(rawSize,CultureInfo.InvariantCulture);
            if(length<1||length>64L*1024*1024)throw new InvalidDataException("OCR资源字节数异常："+f);
            spec[f]=new OcrSpec{Sha=sha.ToLowerInvariant(),Bytes=length};
        }
        return spec;
    }
    static string StreamSha(Stream stream) {
        using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","").ToLowerInvariant();
    }
    static void VerifyOcrEntry(ZipArchiveEntry entry,OcrSpec spec) {
        if(entry==null||entry.Length!=spec.Bytes)throw new InvalidDataException("OCR资源大小不匹配："+(entry==null?"缺失":entry.FullName));
        using(Stream data=entry.Open())if(StreamSha(data)!=spec.Sha)throw new InvalidDataException("OCR资源SHA不匹配："+entry.FullName);
    }
    static void VerifyOcrPayload(Stream mainPayload) {
        var spec=ReadOcrManifest();
        mainPayload.Position=0;
        using(var main=new ZipArchive(mainPayload,ZipArchiveMode.Read,true))
            foreach(string f in OcrLicenses)VerifyOcrEntry(main.GetEntry("app/licenses/"+f),spec[f]);
        using(var data=RequiredResource("PianForge.Ocr.zip"))using(var zip=new ZipArchive(data,ZipArchiveMode.Read)) {
            var seen=new HashSet<string>(StringComparer.Ordinal);
            foreach(var entry in zip.Entries){
                string key=ValidateOcrEntry(entry.FullName);if(!seen.Add(key))throw new InvalidDataException("OCR资源重复项目："+key);
                VerifyOcrEntry(entry,spec[key]);
            }
            if(seen.Count!=6)throw new InvalidDataException("OCR备用资源缺少批准的模型文件。");
        }
    }
    static bool PrivateOcrValid(string target,string model,Dictionary<string,OcrSpec> spec) {
        foreach(string f in OcrFiles) {
            string path=UnderRoot(target,"models/ocr-bundled/"+model+"/"+f);
            OcrSpec expected=spec[model+"/"+f];
            if(!File.Exists(path)||new FileInfo(path).Length!=expected.Bytes||Hash(path)!=expected.Sha)return false;
        }
        return true;
    }
    internal static bool ExtractOcrModel(string target,string name,Action<string> log) {
        if(!OcrNames.Contains(name,StringComparer.Ordinal))throw new InvalidDataException("未经批准的OCR模型名称："+name);
        target=NormalizeRoot(target);ValidateTargetForInstall(target);
        if(!IsOwned(target))throw new InvalidOperationException("只能释放到片炉独立安装目录。");
        var specs=ReadOcrManifest();
        if(PrivateOcrValid(target,name,specs)){log("本机私有OCR模型已校验有效，不重复释放："+name);return false;}
        string baseDir=UnderRoot(target,"models/ocr-bundled");Directory.CreateDirectory(baseDir);
        string destination=UnderRoot(target,"models/ocr-bundled/"+name);
        string stage=UnderRoot(target,"models/ocr-bundled/.installer-ocr-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(stage);
        using(var data=RequiredResource("PianForge.Ocr.zip"))using(var zip=new ZipArchive(data,ZipArchiveMode.Read)){
            foreach(string file in OcrFiles) {
                string key=ValidateOcrEntry(name+"/"+file);var spec=specs[key];
                var entry=zip.GetEntry(key);VerifyOcrEntry(entry,spec);
                string output=UnderRoot(stage,file);
                using(var src=entry.Open())using(var dst=new FileStream(output,FileMode.CreateNew,FileAccess.Write,FileShare.None))src.CopyTo(dst);
                if(new FileInfo(output).Length!=spec.Bytes||Hash(output)!=spec.Sha)throw new InvalidDataException("释放OCR备用资源后校验失败："+key);
            }
        }
        string backup=null;bool oldFile=File.Exists(destination);
        if(Directory.Exists(destination)||oldFile) {
            backup=UnderRoot(target,"models/ocr-bundled/"+name+".previous-"+Guid.NewGuid().ToString("N"));
            if(oldFile)File.Move(destination,backup);else Directory.Move(destination,backup);
            log("失效私有模型保留在备份："+backup);
        }
        try{Directory.Move(stage,destination);}
        catch{if(backup!=null&&!Directory.Exists(destination)&&!File.Exists(destination)){if(oldFile)File.Move(backup,destination);else Directory.Move(backup,destination);}throw;}
        if(!PrivateOcrValid(target,name,specs))throw new InvalidDataException("私有OCR模型最终复核失败："+name);
        log("已从安装包离线释放缺失的官方PP-OCR模型："+name+"（仅三件，SHA校验通过）");
        return true;
    }
    internal static List<string> MissingOcrModels(ReuseConfig cfg) {
        var missing=new List<string>();
        foreach(var x in cfg.Details) {
            var detail=x as Dictionary<string,string>;string key,status,kind;
            if(detail!=null&&detail.TryGetValue("kind",out kind)&&kind=="cache"&&detail.TryGetValue("key",out key)&&OcrNames.Contains(key,StringComparer.Ordinal)&&detail.TryGetValue("status",out status)&&status=="missing"&&!missing.Contains(key))
                missing.Add(key);
        }
        return missing;
    }
    internal static List<string> VerifyPayload() {
        using(var stream=Payload()) {
            List<string> list=ValidateArchive(stream);
            RequirePayloadFiles(list);
            VerifyOcrPayload(stream);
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
    internal static string UniqueOwnedInstall(IEnumerable<string> candidates,out bool multiple) {
        var verified=new List<string>();
        if(candidates!=null)foreach(string candidate in candidates)try {
            string p=LocalAbsolutePath(candidate).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);
            CheckNoReparseAncestors(p);
            if(OwnedSourceRoot(p)&&!verified.Contains(p,StringComparer.OrdinalIgnoreCase))verified.Add(p);
        }catch{}
        multiple=verified.Count>1;
        return verified.Count==1?verified[0]:null;
    }
    internal static string DefaultTarget() {
        string local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string existing=Path.Combine(local,"PianForge");
        var candidates=new List<string>{existing};
        try {
            using(var root=Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall")){
                if(root!=null)foreach(var key in root.GetSubKeyNames().Where(k=>k.StartsWith("PianForge.Desktop.",StringComparison.Ordinal)))using(var record=root.OpenSubKey(key)) {
                    if(record!=null){var path=record.GetValue("InstallLocation","") as string;if(!String.IsNullOrWhiteSpace(path))candidates.Add(path);}
                }
            }
        }catch{}
        bool multiple;string prior=UniqueOwnedInstall(candidates,out multiple);
        if(prior!=null)return prior;
        if(multiple)return null; // Multiple verified installs require an explicit choice, never guess.
        try {
            var drives=DriveInfo.GetDrives().Where(d=>d.IsReady&&d.DriveType==DriveType.Fixed).OrderByDescending(d=>d.AvailableFreeSpace).ToList();
            var localDrive=new DriveInfo(Path.GetPathRoot(local));
            if(localDrive.AvailableFreeSpace>=10*GiB)return existing;
            var roomy=drives.FirstOrDefault(d=>d.AvailableFreeSpace>=10*GiB);
            if(roomy!=null)return Path.Combine(roomy.RootDirectory.FullName,"PianForge");
        }catch{}
        return existing;
    }
    internal static void ValidateCapacity(long available,long required) {
        if(required<InitialReserveBytes || required>1024L*GiB)throw new InvalidDataException("运行组件空间估算无效，未继续安装。");
        if(available<required)throw new InvalidOperationException(String.Format(CultureInfo.InvariantCulture,
            "当前安装盘可用 {0:F2} GB，经检查还需约 {1:F2} GB。请选空间更大的磁盘，或选择已有片炉工程后重试；已有文件保持不变。",available/(double)GiB,required/(double)GiB));
    }
    internal static void RequireSpace(string target,long required,bool initial,Action<string> log) {
        DriveInfo drive=new DriveInfo(Path.GetPathRoot(target));
        if(!drive.IsReady || drive.DriveType!=DriveType.Fixed)throw new InvalidOperationException("请选择本机固定磁盘。");
        long free=drive.AvailableFreeSpace;
        log(String.Format(CultureInfo.InvariantCulture,initial?
            "安装盘 {0} 可用 {1:F2} GB，当前初始准备需 {2:F2} GB；稍后检测已有组件和模型，按实际缺失量判断空间。":
            "安装盘 {0} 可用 {1:F2} GB，查明实际尚需约 {2:F2} GB（含基础安全预留）；已存在且校验通过的模型不重复下载。",
            drive.Name,free/(double)GiB,required/(double)GiB));
        ValidateCapacity(free,required);
    }
    static readonly string[] ReuseKeys={"PIANFORGE_BIREFNET_PATH","PIANFORGE_BGM_PATH","PIANFORGE_OCR_DET_DIR","PIANFORGE_OCR_REC_DIR","PIANFORGE_ASR_MODEL","U2NET_HOME","PIANFORGE_FFMPEG","PIANFORGE_FFPROBE"};
    internal sealed class ReuseConfig {
        internal Dictionary<string,string> Environment=new Dictionary<string,string>(StringComparer.Ordinal);
        internal long EstimatedBytes;
        internal List<object> Details=new List<object>();
    }
    static string LocalAbsolutePath(string path) {
        if(String.IsNullOrWhiteSpace(path) || path.Length<3 || !Char.IsLetter(path[0]) || path[1]!=':' || (path[2]!='\\'&&path[2]!='/') || path.IndexOf('\0')>=0)
            throw new InvalidDataException("复用路径必须是本机绝对路径。");
        string result=Path.GetFullPath(path);
        if(result.IndexOf(':',2)>=0)throw new InvalidDataException("复用路径包含无效数据流。");
        return result;
    }
    internal static ReuseConfig ParseReuseConfig(string json,bool requireExists=true) {
        if(String.IsNullOrWhiteSpace(json)||json.Length>131072)throw new InvalidDataException("复用配置文件过大或为空。");
        var parser=new JavaScriptSerializer();
        var map=parser.DeserializeObject(json) as Dictionary<string,object>;
        if(map==null || !map.ContainsKey("environment") || !map.ContainsKey("estimated_additional_bytes"))throw new InvalidDataException("复用配置格式错误。");
        var env=map["environment"] as Dictionary<string,object>;
        if(env==null)throw new InvalidDataException("复用组件环境格式错误。");
        object raw=map["estimated_additional_bytes"];
        if(!(raw is int)&&!(raw is long))throw new InvalidDataException("复用空间估算格式错误。");
        long size=Convert.ToInt64(raw,CultureInfo.InvariantCulture);ValidateCapacity(Int64.MaxValue,size);
        var cfg=new ReuseConfig{EstimatedBytes=size};
        foreach(var item in env) {
            if(!ReuseKeys.Contains(item.Key,StringComparer.Ordinal))throw new InvalidDataException("拒绝未经允许的复用环境项："+item.Key);
            string value=LocalAbsolutePath(item.Value as string);
            bool dir=item.Key=="U2NET_HOME"||item.Key.EndsWith("_DIR",StringComparison.Ordinal)||item.Key=="PIANFORGE_ASR_MODEL";
            if(requireExists && !(dir?Directory.Exists(value):File.Exists(value)))throw new InvalidDataException("复用组件已不存在："+item.Key);
            cfg.Environment[item.Key]=value;
        }
        object detail;
        if(map.TryGetValue("details",out detail) && detail is object[])foreach(object x in (object[])detail) {
            if(cfg.Details.Count>=128)throw new InvalidDataException("复用详情格式错误。");
            string line=x as string;
            if(line!=null){if(line.Length>4096)throw new InvalidDataException("复用详情过长。");cfg.Details.Add(line);continue;}
            var entry=x as Dictionary<string,object>;
            if(entry==null)throw new InvalidDataException("复用详情格式错误。");
            var clean=new Dictionary<string,string>(StringComparer.Ordinal);
            foreach(var f in entry) {
                if(!new[]{"kind","key","status","path"}.Contains(f.Key,StringComparer.Ordinal))throw new InvalidDataException("复用详情字段错误。");
                string value=f.Value as string;
                if(String.IsNullOrWhiteSpace(value)||value.Length>4096)throw new InvalidDataException("复用详情值错误。");
                clean[f.Key]=f.Key=="path"?LocalAbsolutePath(value):value;
            }
            if(!clean.ContainsKey("kind")||!clean.ContainsKey("key")||!clean.ContainsKey("status"))throw new InvalidDataException("复用详情缺少字段。");
            cfg.Details.Add(clean);
        }
        return cfg;
    }
    static void ApplyReuse(ProcessStartInfo psi,IDictionary<string,string> environment) {
        if(environment==null)return;
        foreach(var item in environment) {
            if(!ReuseKeys.Contains(item.Key,StringComparer.Ordinal))throw new InvalidDataException("拒绝未经允许的复用环境项："+item.Key);
            psi.EnvironmentVariables[item.Key]=LocalAbsolutePath(item.Value);
        }
    }
    static bool SameOrChildPath(string path,string root) {
        if(String.IsNullOrEmpty(root))return false;
        string p=Path.GetFullPath(path).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);
        string r=Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);
        return String.Equals(p,r,StringComparison.OrdinalIgnoreCase)||p.StartsWith(r+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase);
    }
    static bool OwnedSourceRoot(string path) {
        if(!IsOwned(path))return false;
        foreach(string f in new[]{"app/server.py","app/requirements.txt","app/install-manifest.txt"}){
            string full=UnderRoot(path,f);if(!File.Exists(full))return false;
        }
        return true;
    }
    static bool DevSourceRoot(string path) {
        return File.Exists(UnderRoot(path,"server.py"))&&File.Exists(UnderRoot(path,"requirements.txt"))&&Directory.Exists(UnderRoot(path,"engine"));
    }
    static string ClassifySourceRoot(string target,string candidate,Action<string> log,bool explicitChoice) {
        if(String.IsNullOrWhiteSpace(candidate))return null;
        try {
            string p=LocalAbsolutePath(candidate).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);
            if(p.Length<3)throw new InvalidDataException("不使用整个盘符作为旧工程来源。");
            if(SameOrChildPath(p,target)) {
                if(explicitChoice)log("选择的已有工程就是本次安装目录或其子目录；已自动复用本次安装，不需要另填。");
                return null;
            }
            if(!Directory.Exists(p)) {
                if(explicitChoice)log("可选的已有工程目录不存在；已忽略，继续自动检测本机组件。");
                return null;
            }
            CheckNoReparseAncestors(p);
            if(String.Equals(Path.GetFileName(p),"app",StringComparison.OrdinalIgnoreCase)){
                string parent=Path.GetDirectoryName(p);
                if(parent!=null&&OwnedSourceRoot(parent))p=parent;
            }
            if(SameOrChildPath(p,target)){
                if(explicitChoice)log("选择的是本次安装自己的应用目录；已自动复用，无需额外来源。");
                return null;
            }
            // Only exact known roots are inspected. A genuine development root may be an ancestor of a test install.
            if(OwnedSourceRoot(p)){
                if(!String.IsNullOrWhiteSpace(target)&&SameOrChildPath(target,p)){
                    if(explicitChoice)log("所选旧安装是本次安装的上级目录；已忽略，不混用嵌套安装数据。");
                    return null;
                }
                if(explicitChoice)log("识别到另一个片炉旧安装，按已知组件位置复用。");
                return p;
            }
            if(DevSourceRoot(p)){
                if(explicitChoice)log("识别到有效的片炉开发工程，按已知组件位置复用。");
                return p;
            }
            if(explicitChoice)log("可选目录不是有效的片炉工程或旧安装；已忽略，不扫描无关目录，继续自动检测。");
        }catch(Exception) {
            if(explicitChoice)log("可选的已有工程路径不可访问或无效；已忽略，继续自动检测，不影响安装。");
        }
        return null;
    }
    internal static string SelectSourceRoot(string target,string requested,string installerPath,Action<string> log) {
        string found=ClassifySourceRoot(target,requested,log,true);
        if(found!=null)return found;
        if(String.IsNullOrWhiteSpace(installerPath))return null;
        try {
            string exeDir=Path.GetDirectoryName(Path.GetFullPath(installerPath));
            if(String.Equals(Path.GetFileName(exeDir),"dist",StringComparison.OrdinalIgnoreCase)){
                // Installer shipped in a development checkout: only this exact parent is considered.
                string parent=Path.GetDirectoryName(exeDir);
                return ClassifySourceRoot(target,parent,log,false);
            }
        }catch{}
        return null;
    }
    internal static string AutoSourceRoot() {return SelectSourceRoot(null,null,Assembly.GetExecutingAssembly().Location,s=>{});}
    static ReuseConfig DiscoverReuse(string target,string python,string source,Action<string> log) {
        string config=UnderRoot(target,"runtime/reuse.json");
        var previous=new Dictionary<string,string>(StringComparer.Ordinal);
        foreach(string key in ReuseKeys) {
            string path=System.Environment.GetEnvironmentVariable(key);
            if(String.IsNullOrWhiteSpace(path))continue;
            try {previous[key]=LocalAbsolutePath(path);}catch(InvalidDataException){}
        }
        if(File.Exists(config))try{
            foreach(var item in ParseReuseConfig(File.ReadAllText(config,Utf8)).Environment)previous[item.Key]=item.Value;
        }catch(Exception ex){log("此前复用目录已变更，将重新检测："+ex.Message);}
        string root=SelectSourceRoot(target,source,Assembly.GetExecutingAssembly().Location,log);
        if(root!=null)log("将检查已有片炉目录及本机缓存："+root);
        else log("自动检查当前安装、本机已有组件及常用模型缓存；不需要填写其他工程目录。");
        string temp=UnderRoot(target,"runtime/reuse-discovery-"+Guid.NewGuid().ToString("N")+".json");
        string prepare=UnderRoot(target,"app/scripts/desktop_prepare.py");
        string args="-u "+Q(prepare)+" --discover-existing --reuse-config "+Q(temp)+(root==null?"":" --source-root "+Q(root));
        int code=Run(python,args,UnderRoot(target,"app"),target,log,300000,previous);
        if((code!=0||!File.Exists(temp))&&root!=null){
            log("附加来源检测未完成；忽略可选来源并继续本机自动检测。");
            temp=UnderRoot(target,"runtime/reuse-discovery-"+Guid.NewGuid().ToString("N")+".json");
            args="-u "+Q(prepare)+" --discover-existing --reuse-config "+Q(temp);
            code=Run(python,args,UnderRoot(target,"app"),target,log,300000,previous);
        }
        if(code!=0 || !File.Exists(temp))throw new InvalidOperationException("本机运行组件发现未完成（"+code+"），请检查日志后重试。");
        ReuseConfig cfg=ParseReuseConfig(File.ReadAllText(temp,Utf8));
        var clean=new Dictionary<string,object>{{"environment",cfg.Environment},{"estimated_additional_bytes",cfg.EstimatedBytes},{"details",cfg.Details}};
        WriteAtomic(config,new JavaScriptSerializer().Serialize(clean));
        log(String.Format(CultureInfo.InvariantCulture,"找到 {0} 个可复用组件路径；仅下载真正缺失或失效的组件。",cfg.Environment.Count));
        foreach(object detail in cfg.Details)if(detail is string)log((string)detail); // structured per-item progress already emitted by the discovery helper.
        return cfg;
    }
    static string AppManifestPath(string target) {return Path.Combine(target,"app","install-manifest.txt");}
    static Dictionary<string,string> PayloadFileHashes() {
        // Validate entire main+OCR payload before using the embedded file hashes, never trust a previous disk manifest.
        List<string> verified=VerifyPayload();
        var hashes=new Dictionary<string,string>(StringComparer.Ordinal);
        using(var stream=Payload())using(var zip=new ZipArchive(stream,ZipArchiveMode.Read)){
            foreach(var entry in zip.Entries){
                string name=ValidateEntry(entry.FullName);
                using(var content=entry.Open())hashes.Add(name,StreamSha(content));
            }
        }
        if(hashes.Count!=verified.Count)throw new InvalidDataException("安装包哈希清单与已验证资源不一致。");
        return hashes;
    }
    internal static bool InstalledPayloadMatches(string target,IDictionary<string,string> expected) {
        try{
            if(expected==null||expected.Count==0)return false;
            string app=UnderRoot(target,"app"), manifest=UnderRoot(target,"app/install-manifest.txt");
            if(!Directory.Exists(app)||!File.Exists(manifest)||new FileInfo(manifest).Length>2*1024*1024)return false;
            var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach(string line in File.ReadAllLines(manifest,Utf8)) {
                int sep=line.IndexOf('\t');
                if(sep!=64)return false;
                string name=ValidateEntry(line.Substring(sep+1)), sha;
                if(!seen.Add(name)||!expected.TryGetValue(name,out sha)||!String.Equals(line.Substring(0,sep),sha,StringComparison.OrdinalIgnoreCase))return false;
            }
            if(seen.Count!=expected.Count)return false;
            foreach(var row in expected) {
                string path=UnderRoot(target,ValidateEntry(row.Key));
                if(!File.Exists(path)||!String.Equals(Hash(path),row.Value,StringComparison.OrdinalIgnoreCase))return false;
            }
            // Extra custom files/directories or links make the app non-exact; preserve it as an upgrade backup instead.
            var expectedFiles=new HashSet<string>(expected.Keys,StringComparer.OrdinalIgnoreCase);
            expectedFiles.Add("app/install-manifest.txt");
            var expectedDirs=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach(string file in expectedFiles){
                string prefix=file;
                while(prefix.IndexOf('/')>=0){prefix=prefix.Substring(0,prefix.LastIndexOf('/'));expectedDirs.Add(prefix);}
            }
            var stack=new Stack<string>();stack.Push(app);
            string root=Path.GetFullPath(target).TrimEnd(Path.DirectorySeparatorChar)+Path.DirectorySeparatorChar;
            int count=0;
            while(stack.Count>0){
                string directory=stack.Pop();
                foreach(string entry in Directory.EnumerateFileSystemEntries(directory)){
                    if(++count>8192||HasReparsePoint(entry))return false;
                    string full=Path.GetFullPath(entry);
                    if(!full.StartsWith(root,StringComparison.OrdinalIgnoreCase))return false;
                    string relative=full.Substring(root.Length).Replace('\\','/');
                    if(Directory.Exists(entry)){if(!expectedDirs.Contains(relative))return false;stack.Push(entry);}
                    else if(!expectedFiles.Contains(relative))return false;
                }
            }
            return true;
        }catch(Exception){return false;}
    }
    internal static void ExtractPayload(string target,Action<string> log) {
        ValidateTargetForInstall(target);Directory.CreateDirectory(target);
        string marker=UnderRoot(target,MarkerFile);
        if(!File.Exists(marker))File.WriteAllText(marker,ProductId,Utf8);
        var expected=PayloadFileHashes();
        if(InstalledPayloadMatches(target,expected)) {
            log("程序文件和安装清单与本安装包逐件SHA-256完全一致；仅修复运行组件，跳过程序释放，不新增旧版备份。");
            return;
        }
        string stage=UnderRoot(target,".installer-stage-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        var manifest=new List<string>();
        using(var stream=Payload())using(var z=new ZipArchive(stream,ZipArchiveMode.Read)) {
            foreach(var e in z.Entries) {
                string name=ValidateEntry(e.FullName);
                string p=UnderRoot(stage,name);
                Directory.CreateDirectory(Path.GetDirectoryName(p));
                using(Stream src=e.Open())using(Stream dst=new FileStream(p,FileMode.CreateNew,FileAccess.Write,FileShare.None))src.CopyTo(dst);
                string sha=Hash(p);
                if(sha!=expected[name])throw new InvalidDataException("程序文件释放后SHA校验失败："+name);
                manifest.Add(sha+"\t"+name);
            }
        }
        File.WriteAllLines(Path.Combine(stage,"app","install-manifest.txt"),manifest,Utf8);
        string newApp=UnderRoot(stage,"app"), oldApp=UnderRoot(target,"app"), backup=null;
        if(Directory.Exists(oldApp)) {
            // Owned install: an older or locally modified app is retained intact as a rollback, even if its manifest is damaged.
            if(!IsOwned(target))throw new InvalidOperationException("这不是已拥有的片炉安装，未修改原程序。");
            if(!File.Exists(AppManifestPath(target)))log("原 app 缺少安装清单，先保留整个旧程序目录再修复。");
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
        foreach(string key in ReuseKeys)spiRemove(psi,key);
        for(int i=0;i<vars.GetLength(0);i++)psi.EnvironmentVariables[vars[i,0]]=UnderRoot(target,vars[i,1]);
        psi.EnvironmentVariables["PIANFORGE_PRIVATE_U2NET_HOME"]=UnderRoot(target,"cache/u2net");
        psi.EnvironmentVariables["PIANFORGE_DESKTOP"]="1";psi.EnvironmentVariables["PIANFORGE_NO_BROWSER"]="1";
        psi.EnvironmentVariables["PIANFORGE_INSTALL_ROOT"]=target;
        psi.EnvironmentVariables["PYTHONIOENCODING"]="utf-8";psi.EnvironmentVariables["PYTHONUTF8"]="1";psi.EnvironmentVariables["PYTHONNOUSERSITE"]="1";psi.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"]="1";
        psi.EnvironmentVariables.Remove("PYTHONHOME");psi.EnvironmentVariables.Remove("PYTHONPATH");
        psi.EnvironmentVariables.Remove("VIRTUAL_ENV");spiRemove(psi,"HF_HUB_OFFLINE");spiRemove(psi,"TRANSFORMERS_OFFLINE");
    }
    static void spiRemove(ProcessStartInfo psi,string key){if(psi.EnvironmentVariables.ContainsKey(key))psi.EnvironmentVariables.Remove(key);}
    internal static int Run(string exe,string args,string cwd,string target,Action<string> log,int timeoutMs=0,IDictionary<string,string> reuse=null) {
        var psi=new ProcessStartInfo(exe,args){WorkingDirectory=cwd,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Utf8,StandardErrorEncoding=Utf8};
        if(target!=null)SetEnvironment(psi,target);
        ApplyReuse(psi,reuse);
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
    internal static string EnableSystemSitePackages(string config) {
        if(String.IsNullOrWhiteSpace(config))throw new InvalidDataException("片炉独立 Python 配置文件无效。");
        bool found=false;
        string[] lines=config.Replace("\r\n","\n").Split('\n');
        for(int i=0;i<lines.Length;i++) {
            int equals=lines[i].IndexOf('=');
            if(equals>=0&&String.Equals(lines[i].Substring(0,equals).Trim(),"include-system-site-packages",StringComparison.OrdinalIgnoreCase)){
                lines[i]="include-system-site-packages = true";found=true;
            }
        }
        string repaired=String.Join(Environment.NewLine,lines);
        return found?repaired:repaired.TrimEnd('\r','\n')+Environment.NewLine+"include-system-site-packages = true"+Environment.NewLine;
    }
    internal static string EnsurePython(string target,string testPython,bool legacyTest,bool noDownloads,Action<string> log) {
        string pathFile=UnderRoot(target,"runtime/python-path.txt");
        string venv=UnderRoot(target,@"runtime/venv/Scripts/python.exe");
        if(!String.IsNullOrEmpty(testPython)){
            testPython=LocalAbsolutePath(testPython);
            if(!Python313(testPython))throw new InvalidOperationException("明确测试 Python 不是受支持的 3.13 x64。");
            if(legacyTest){WriteAtomic(pathFile,testPython);log("旧测试模式：复用明确指定的现机Python，只做无网络核心检查。");return testPython;}
        }
        if(Python313(venv)){
            string cfg=UnderRoot(target,"runtime/venv/pyvenv.cfg");
            if(!File.Exists(cfg))throw new InvalidOperationException("片炉独立 Python 配置缺失，请保留原目录并重试。");
            string prior=File.ReadAllText(cfg,Utf8), repaired=EnableSystemSitePackages(prior);
            if(prior!=repaired){WriteAtomic(cfg,repaired);log("已调整片炉自己拥有的虚拟环境，复用本机已存在的兼容依赖；原 Python 不修改。");}
            WriteAtomic(pathFile,venv);log("片炉专用 Python 已准备。");return venv;
        }
        string privatePy=UnderRoot(target,@"runtime/python/python.exe");
        // Existing compatible base environment is reused read-only; install only missing packages into an owned venv.
        string basePy=!String.IsNullOrEmpty(testPython)?testPython:PythonCandidates().FirstOrDefault(Python313);
        if(String.IsNullOrEmpty(basePy)&&Python313(privatePy))basePy=privatePy;
        if(String.IsNullOrEmpty(basePy)){
            if(noDownloads)throw new InvalidOperationException("本机测试缺少兼容 Python，不会在测试模式下载。");
            string dir=UnderRoot(target,"runtime/downloads");Directory.CreateDirectory(dir);
            string installer=Path.Combine(dir,"python-3.13.12-amd64.exe");
            Download(PythonUrl,installer,PythonSha,log);
            string installDir=UnderRoot(target,"runtime/python");
            int result=Run(installer,"/quiet InstallAllUsers=0 TargetDir="+Q(installDir)+" Include_pip=1 Include_launcher=0 Include_test=0 Include_doc=0 Include_tcltk=0 Include_debug=0 Include_symbols=0 PrependPath=0 AssociateFiles=0 Shortcuts=0",dir,target,log,600000);
            if((result!=0&&result!=3010)||!Python313(privatePy))throw new InvalidOperationException("Python 安装未完成（"+result+"），请检查日志后重试。");
            basePy=privatePy;
        }else log("已找到兼容 Python 3.13 x64；将创建片炉专用环境，只读复用现有依赖，缺失或不兼容的包仅安装到片炉自己的环境。");
        // A failed previous venv attempt is never deleted recursively; let venv repair it in place.
        int code=Run(basePy,"-I -m venv --system-site-packages "+Q(UnderRoot(target,"runtime/venv")),UnderRoot(target,"app"),target,log,600000);
        if(code!=0||!Python313(venv))throw new InvalidOperationException("片炉独立 Python 环境创建失败（"+code+"）。");
        string venvCfg=UnderRoot(target,"runtime/venv/pyvenv.cfg");
        if(!File.Exists(venvCfg)||!File.ReadAllText(venvCfg,Utf8).Contains("include-system-site-packages = true"))throw new InvalidOperationException("片炉虚拟环境未正确启用本机包复用。");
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
    internal sealed class PrepareStatus {
        public string Profile,PendingSummary,NextAction;
        public bool Ready;
    }
    static string ReportText(Dictionary<string,object> map,string key) {
        object raw;if(!map.TryGetValue(key,out raw)||!(raw is string))throw new InvalidDataException("安装状态缺少字段："+key);
        string value=((string)raw).Trim();
        if(value.Length>4096 || value.Any(c=>Char.IsControl(c)&&c!='\r'&&c!='\n'&&c!='\t'))throw new InvalidDataException("安装状态文本无效："+key);
        return value;
    }
    internal static PrepareStatus ParsePrepareStatus(string json,string profile,int exitCode) {
        if(profile!="full"&&profile!="core")throw new InvalidDataException("安装状态配置类型无效。");
        if(String.IsNullOrWhiteSpace(json)||json.Length>262144)throw new InvalidDataException("安装状态缺失或过大。");
        var map=new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string,object>;
        if(map==null||ReportText(map,"profile")!=profile)throw new InvalidDataException("本次安装状态类型不匹配。");
        object ready;
        if(!map.TryGetValue("ready",out ready)||!(ready is bool)||((bool)ready)!=(exitCode==0))throw new InvalidDataException("安装状态与本次实际退出码不一致。");
        string summary=ReportText(map,"pending_summary"), action=ReportText(map,"next_action");
        if(!(bool)ready) {
            if(String.IsNullOrWhiteSpace(summary))summary="运行组件尚未通过核验，请查看安装日志。";
            if(String.IsNullOrWhiteSpace(action))action="查看或复制日志后，点击修复缺失/失败组件。";
        }
        return new PrepareStatus{Profile=profile,Ready=(bool)ready,PendingSummary=summary,NextAction=action};
    }
    internal static string NewStatusPath(string target,string profile) {
        if(profile!="full"&&profile!="core")throw new InvalidDataException("安装状态配置类型无效。");
        return UnderRoot(target,"runtime/"+profile+"-status-"+Guid.NewGuid().ToString("N")+".json");
    }
    internal static PrepareStatus ReadCurrentPrepareStatus(string path,string profile,int exitCode,Action<string> log) {
        try {
            if(!File.Exists(path))throw new InvalidDataException("本次未生成状态文件。");
            var report=ParsePrepareStatus(File.ReadAllText(path,Utf8),profile,exitCode);
            if(!report.Ready)log("本次未就绪项："+report.PendingSummary+"；下一步："+report.NextAction);
            return report;
        } catch(Exception ex) {
            log("无法确认本次"+profile+"状态："+ex.Message+"（退出码 "+exitCode+"）；不沿用旧状态。");
            return new PrepareStatus{Profile=profile,Ready=false,PendingSummary="详细状态未返回或未通过校验（退出码 "+exitCode+"），请查看安装日志。",NextAction="复制或打开本次日志，再点击修复缺失/失败组件；若仍失败，可将日志交给技术支持。"};
        }
    }
    static PrepareStatus RunPrepare(string python,string prepare,string profile,bool checkOnly,string app,string target,IDictionary<string,string> reuse,Action<string> log) {
        string path=NewStatusPath(target,profile);
        int exitCode=-1;
        try {exitCode=Run(python,"-u "+Q(prepare)+" --profile "+profile+(checkOnly?" --check-only":"")+" --status-out "+Q(path),app,target,log,0,reuse);}
        catch(Exception ex){log("本次组件核验执行异常："+ex.Message);}
        return ReadCurrentPrepareStatus(path,profile,exitCode,log);
    }
    internal class Result {public bool Full,Core;public string Python,PendingSummary,NextAction;}
    internal static Result SummarizePrepare(PrepareStatus full,PrepareStatus core,string python) {
        if(full!=null&&full.Ready)return new Result{Full=true,Core=true,Python=python,PendingSummary="",NextAction=String.IsNullOrWhiteSpace(full.NextAction)?"点击启动片炉。":full.NextAction};
        if(core!=null&&core.Ready)
            return new Result{Full=false,Core=true,Python=python,PendingSummary=full==null?"扩展组件未检查（开发测试模式）。":full.PendingSummary,NextAction=full==null?"启动基础功能，或运行完整组件检查。":full.NextAction};
        var detail=core??full;
        return new Result{Full=false,Core=false,Python=python,PendingSummary=detail==null?"详细状态未返回，请查看安装日志。":detail.PendingSummary,NextAction=detail==null?"查看日志后点击修复缺失/失败组件。":detail.NextAction};
    }
    internal static int ProgressPercent(Result result){return result.Full||result.Core?100:0;}
    internal static string SummaryText(Result result) {
        return result.Full?"完整安装完成，可立即启动片炉。":
            result.Core?"基础安装完成，可立即启动；扩展功能待修："+result.PendingSummary:
            "基础组件未就绪，暂不能启动："+result.PendingSummary;
    }
    internal static Result Install(string target,bool test,string testPython,string testModels,string sourceRoot,bool testReuse,Action<string> log) {
        target=NormalizeRoot(target);ValidateTargetForInstall(target);
        Directory.CreateDirectory(target);
        // Create a tiny marker/log directory only after validating it is empty or owned, even before space check.
        string marker=UnderRoot(target,MarkerFile);if(!File.Exists(marker))File.WriteAllText(marker,ProductId,Utf8);
        Directory.CreateDirectory(UnderRoot(target,"logs"));
        using(var guard=new FileStream(UnderRoot(target,".setup-lock"),FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None)){
            RequireSpace(target,InitialReserveBytes,true,log);
            string app=UnderRoot(target,"app"), runtime=UnderRoot(target,"runtime");Directory.CreateDirectory(runtime);
            ExtractPayload(target,log);
            var psi=new ProcessStartInfo();SetEnvironment(psi,target); // creates selected-dir caches
            if(!test) {
                string localSetup=UnderRoot(target,"PianForge-Setup.exe"), self=Assembly.GetExecutingAssembly().Location;
                if(!String.Equals(Path.GetFullPath(self),localSetup,StringComparison.OrdinalIgnoreCase)&&(!File.Exists(localSetup)||Hash(self)!=Hash(localSetup))){
                    string tmp=localSetup+".new-"+Guid.NewGuid().ToString("N");File.Copy(self,tmp);
                    if(File.Exists(localSetup))File.Replace(tmp,localSetup,null);else File.Move(tmp,localSetup);
                }
            }
            EnsureWebView(target,test,log);
            bool legacyTest=test&&!testReuse;
            string python=EnsurePython(target,testPython,legacyTest,test,log);
            var reuse=new ReuseConfig{EstimatedBytes=InitialReserveBytes};
            if(!legacyTest) {
                reuse=DiscoverReuse(target,python,sourceRoot,log);
                var missingOcr=MissingOcrModels(reuse);
                if(missingOcr.Count>0){
                    var manifest=ReadOcrManifest();
                    long bytes=missingOcr.SelectMany(n=>OcrFiles.Select(f=>manifest[n+"/"+f].Bytes)).Sum();
                    RequireSpace(target,InitialReserveBytes+bytes,false,log);
                    foreach(string model in missingOcr)ExtractOcrModel(target,model,log);
                    // Now the verified private bundle is a discovery candidate; compute actual remaining downloads again.
                    reuse=DiscoverReuse(target,python,sourceRoot,log);
                }else log("已有有效OCR模型；不释放安装包内的OCR备用权重，避免重复占用磁盘。");
                RequireSpace(target,reuse.EstimatedBytes,false,log);
            } else CopyTestModels(testModels,target,log);
            string prepare=UnderRoot(target,"app/scripts/desktop_prepare.py");
            log(test?(testReuse?"测试：以专用虚拟环境和已验证复用路径进行完整离线检查，不拷贝模型、不联网安装。":"测试只检查已有核心能力，不安装或联网。"):
                "正在自动配置完整运行组件及 AI 模型。已校验存在的组件不会重复下载；本步骤可能需要较长时间，请耐心等待。");
            PrepareStatus fullStatus=legacyTest?null:RunPrepare(python,prepare,"full",testReuse,app,target,reuse.Environment,log);
            PrepareStatus coreStatus=fullStatus!=null&&fullStatus.Ready?null:RunPrepare(python,prepare,"core",true,app,target,reuse.Environment,log);
            Result result=SummarizePrepare(fullStatus,coreStatus,python);
            string readiness=result.Full?"full":result.Core?"core":"incomplete";
            WriteAtomic(UnderRoot(target,"runtime/readiness.txt"),readiness);
            if(!test)Register(target,log);
            log(SummaryText(result));
            if(!String.IsNullOrWhiteSpace(result.NextAction))log("下一步："+result.NextAction);
            return result;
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
                k.SetValue("DisplayName","片炉 PianForge");k.SetValue("DisplayVersion",ReleaseVersion);k.SetValue("InstallLocation",target);k.SetValue("DisplayIcon",exe);k.SetValue("UninstallString",Q(uninstall)+" --uninstall --target "+Q(target));k.SetValue("NoModify",1,RegistryValueKind.DWord);k.SetValue("Publisher","PianForge");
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
    internal static bool ValidateNormalInstallArgs(string[] args) {
        if(args==null||!args.Contains("--install",StringComparer.Ordinal))return false;
        int i=Array.IndexOf(args,"--target");
        if(i<0||i+1>=args.Length||String.IsNullOrWhiteSpace(args[i+1])||args[i+1].StartsWith("--",StringComparison.Ordinal))return false;
        foreach(string forbidden in new[]{"--test-install","--reuse-tested-python","--test-models-source","--test-reuse-source","--verify-payload","--uninstall"})if(args.Contains(forbidden,StringComparer.Ordinal))return false;
        return true;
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
    readonly Button browse=new Button(),sourceBrowse=new Button(),clearSource=new Button(),install=new Button(),open=new Button(),close=new Button(),copyLog=new Button(),openLog=new Button();
    readonly Label status=new Label(),nextAction=new Label(),sourceInfo=new Label();readonly ProgressBar progress=new ProgressBar();
    bool running; string target, optionalSource; readonly object logGate=new object();
    public SetupWindow(string initial) {
        Text="片炉 PianForge 安装向导";Font=new Font("Microsoft YaHei UI",10F);Size=new Size(850,760);MinimumSize=new Size(720,580);StartPosition=FormStartPosition.CenterScreen;
        var root=new TableLayoutPanel{Dock=DockStyle.Fill,Padding=new Padding(22),ColumnCount=1,RowCount=9};Controls.Add(root);
        root.RowStyles.Add(new RowStyle(SizeType.Absolute,46));root.RowStyles.Add(new RowStyle(SizeType.Absolute,82));root.RowStyles.Add(new RowStyle(SizeType.Absolute,45));root.RowStyles.Add(new RowStyle(SizeType.Absolute,45));root.RowStyles.Add(new RowStyle(SizeType.Absolute,62));root.RowStyles.Add(new RowStyle(SizeType.Absolute,48));root.RowStyles.Add(new RowStyle(SizeType.Percent,100));root.RowStyles.Add(new RowStyle(SizeType.Absolute,34));root.RowStyles.Add(new RowStyle(SizeType.Absolute,52));
        root.Controls.Add(new Label{Text="安装片炉 · 本地视频工作台",AutoSize=true,Font=new Font("Microsoft YaHei UI",19F,FontStyle.Bold),Dock=DockStyle.Fill});
        root.Controls.Add(new Label{Text="无需手动配置 Python、FFmpeg、OCR、语音和抠像模型。自动检测并使用本机已有兼容组件，不重复下载模型；只按实际缺失量判断空间，初步准备约 512 MB。全新电脑可能需要联网下载数 GB；Edge TTS 仍需联网。点击安装即同意按组件原发布方许可下载使用。",Dock=DockStyle.Fill});
        var line=new TableLayoutPanel{ColumnCount=2,Dock=DockStyle.Fill};line.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));line.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,102));
        pathBox.Text=initial??SetupCore.DefaultTarget();pathBox.Dock=DockStyle.Fill;browse.Text="浏览…";browse.Dock=DockStyle.Fill;line.Controls.Add(pathBox);line.Controls.Add(browse);root.Controls.Add(line);
        // One installation path is sufficient for ordinary users. Optional alternate source is a separate advanced action, never a required second path.
        var sourceLine=new TableLayoutPanel{ColumnCount=3,Dock=DockStyle.Fill};sourceLine.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,240));sourceLine.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));sourceLine.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,72));
        sourceBrowse.Text="高级：另选旧来源（可选）";sourceBrowse.Dock=DockStyle.Fill;sourceLine.Controls.Add(sourceBrowse);
        sourceInfo.Text="默认自动查找，无需填写";sourceInfo.Dock=DockStyle.Fill;sourceInfo.TextAlign=ContentAlignment.MiddleLeft;sourceInfo.AutoEllipsis=true;sourceLine.Controls.Add(sourceInfo);
        clearSource.Text="清除";clearSource.Dock=DockStyle.Fill;clearSource.Enabled=false;sourceLine.Controls.Add(clearSource);root.Controls.Add(sourceLine);
        sourceBrowse.Click+=(s,e)=>{using(var dlg=new FolderBrowserDialog{Description="仅在确实有另一个旧片炉工程或安装目录时选择。本次安装目录会自动复用，无需另选。",ShowNewFolderButton=false}){
            if(dlg.ShowDialog()==DialogResult.OK){
                string current=null;try{current=SetupCore.NormalizeRoot(pathBox.Text);}catch{}
                string chosen=SetupCore.SelectSourceRoot(current,dlg.SelectedPath,null,Log);
                optionalSource=chosen;sourceInfo.Text=chosen??"已自动忽略此来源；无需手工填写";clearSource.Enabled=chosen!=null;
            }
        }};
        clearSource.Click+=(s,e)=>{optionalSource=null;sourceInfo.Text="默认自动查找，无需填写";clearSource.Enabled=false;};
        status.Text="准备安装。请核对安装位置；已有非片炉项目不会被覆盖。";status.Dock=DockStyle.Fill;status.Font=new Font("Microsoft YaHei UI",11F,FontStyle.Bold);root.Controls.Add(status);
        nextAction.Text="只需选择安装位置。当前安装和本机已有模型自动复用；不需要另填旧工程。";nextAction.Dock=DockStyle.Fill;root.Controls.Add(nextAction);
        logBox.Multiline=true;logBox.ReadOnly=true;logBox.ScrollBars=ScrollBars.Both;logBox.WordWrap=false;logBox.Font=new Font("Consolas",9F);logBox.Dock=DockStyle.Fill;root.Controls.Add(logBox);
        progress.Dock=DockStyle.Fill;progress.Style=ProgressBarStyle.Blocks;root.Controls.Add(progress);
        var buttons=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.RightToLeft};
        var widths=new Dictionary<Button,int>{{close,76},{open,110},{install,178},{copyLog,100},{openLog,100}};
        foreach(var b in new[]{close,open,install,copyLog,openLog}){b.Width=widths[b];b.Height=35;buttons.Controls.Add(b);}
        install.Text="一键完整安装";close.Text="关闭";open.Text="启动片炉";copyLog.Text="复制日志";openLog.Text="打开日志";open.Enabled=false;root.Controls.Add(buttons);
        copyLog.Click+=(s,e)=>CopyCurrentLog();
        openLog.Click+=(s,e)=>OpenCurrentLog();
        browse.Click+=(s,e)=>{using(var dlg=new FolderBrowserDialog{Description="请选择片炉安装位置",ShowNewFolderButton=true}){if(dlg.ShowDialog()==DialogResult.OK){string p=dlg.SelectedPath;pathBox.Text=SetupCore.IsOwned(p)?p:Path.Combine(p,"PianForge");}}};
        install.Click+=async(s,e)=>await StartInstall();close.Click+=(s,e)=>Close();open.Click+=(s,e)=>{try{SetupCore.Launch(target);Close();}catch(Exception ex){MessageBox.Show(ex.Message,"无法启动");}};
        pathBox.TextChanged+=(s,e)=>UpdateInstallMode();UpdateInstallMode();
        FormClosing+=(s,e)=>{if(running){e.Cancel=true;MessageBox.Show("当前正在配置运行组件。请等待当前步骤结束；已完成文件会保留供重试。","正在安装");}};
    }
    void UpdateInstallMode(){
        if(running)return;
        bool owned=false;string p=null;
        try{p=SetupCore.NormalizeRoot(pathBox.Text);owned=SetupCore.IsOwned(p);}catch{}
        if(optionalSource!=null&&p!=null){
            string resolved=SetupCore.SelectSourceRoot(p,optionalSource,null,s=>{});
            if(resolved==null){optionalSource=null;sourceInfo.Text="默认自动查找，无需填写";clearSource.Enabled=false;}
        }
        if(String.IsNullOrWhiteSpace(pathBox.Text)){
            install.Text="选择安装位置";
            status.ForeColor=SystemColors.ControlText;status.Text="请明确选择安装位置；如需升级/修复，请浏览到原来的片炉安装文件夹。";
            nextAction.Text="存在多个已验证旧安装时不会自动猜选。只需一个安装位置，不需另填旧工程。";
            return;
        }
        install.Text=owned?"升级/修复现有安装":"一键完整安装";
        status.ForeColor=SystemColors.ControlText;
        status.Text=owned?"已识别片炉原安装；升级/修复将保留原项目、模型和缓存。":"准备安装。选择安装位置；已有非片炉项目不会被覆盖。";
        nextAction.Text=owned?"无需卸载，也无需将当前安装路径再填作旧来源。片炉会自动检测并仅修复缺失组件。":"只需选择安装位置。已有组件自动查找、复用。";
    }
    void Log(string line){
        string stamp=DateTime.Now.ToString("HH:mm:ss")+" "+line;
        try{if(target!=null&&SetupCore.IsOwned(target)){
            string dir=SetupCore.UnderRoot(target,"logs");Directory.CreateDirectory(dir);
            lock(logGate)File.AppendAllText(Path.Combine(dir,"setup.log"),stamp+Environment.NewLine,SetupCore.Utf8);
        }}catch{}
        try{if(!IsDisposed)BeginInvoke((Action)(()=>{logBox.AppendText(stamp+Environment.NewLine);}));}catch{}
    }
    string CurrentLogPath() {
        if(target==null||!SetupCore.IsOwned(target))return null;
        string candidate=SetupCore.UnderRoot(target,"logs/setup.log");
        return File.Exists(candidate)?candidate:null;
    }
    void CopyCurrentLog() {
        try {
            string text=logBox.Text;
            if(String.IsNullOrWhiteSpace(text)){
                string p=CurrentLogPath();
                if(p!=null)using(var reader=new StreamReader(new FileStream(p,FileMode.Open,FileAccess.Read,FileShare.ReadWrite),SetupCore.Utf8,true))text=reader.ReadToEnd();
            }
            if(String.IsNullOrWhiteSpace(text)){MessageBox.Show("暂时没有安装日志。","复制日志");return;}
            Clipboard.SetText(text);
            MessageBox.Show("本次安装日志已复制，可以粘贴给技术支持。","复制日志");
        }catch(Exception ex){MessageBox.Show(ex.Message,"复制日志失败");}
    }
    void OpenCurrentLog() {
        try {
            string p=CurrentLogPath();
            if(p==null){MessageBox.Show("暂时没有安装日志文件。","打开日志");return;}
            string notepad=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows),@"System32\notepad.exe");
            Process.Start(new ProcessStartInfo(notepad,SetupCore.Q(p)){UseShellExecute=true});
        }catch(Exception ex){MessageBox.Show(ex.Message,"打开日志失败");}
    }
    async Task StartInstall(){
        if(running)return;try{target=SetupCore.NormalizeRoot(pathBox.Text);SetupCore.ValidateTargetForInstall(target);}catch(Exception ex){MessageBox.Show(ex.Message,"安装位置");return;}
        string source=optionalSource;running=true;install.Enabled=browse.Enabled=pathBox.Enabled=sourceBrowse.Enabled=clearSource.Enabled=close.Enabled=open.Enabled=false;
        status.ForeColor=SystemColors.ControlText;status.Text="正在核验已有组件，只修复缺失或失败项目…";nextAction.Text="安装过程可能需要几分钟；可随时复制或打开本次日志。";progress.Style=ProgressBarStyle.Marquee;
        try{
            var result=await Task.Run(()=>SetupCore.Install(target,false,null,null,source,false,Log));
            status.Text=SetupCore.SummaryText(result);
            status.ForeColor=result.Full?Color.DarkGreen:result.Core?Color.DarkOrange:Color.Firebrick;
            nextAction.Text=String.IsNullOrWhiteSpace(result.NextAction)?"点击启动片炉。":"下一步："+result.NextAction;
            open.Enabled=result.Core;install.Text="修复缺失/失败组件";progress.Style=ProgressBarStyle.Blocks;progress.Value=SetupCore.ProgressPercent(result);
        }catch(Exception ex){
            Log(ex.Message);status.ForeColor=Color.Firebrick;status.Text="基础安装未完成："+ex.Message;
            nextAction.Text="已保留现有内容。可打开或复制日志，处理后点击修复缺失/失败组件。";
            install.Text="修复缺失/失败组件";progress.Style=ProgressBarStyle.Blocks;progress.Value=0;
        }
        finally{running=false;install.Enabled=browse.Enabled=pathBox.Enabled=sourceBrowse.Enabled=close.Enabled=true;clearSource.Enabled=optionalSource!=null;}
    }
}

internal static class SetupProgram {
    static string Arg(string[] args,string key){int i=Array.IndexOf(args,key);return i>=0&&i+1<args.Length?args[i+1]:null;}
    static bool Has(string[] args,string key){return Array.IndexOf(args,key)>=0;}
    static void ConsoleLog(string line){try{Console.WriteLine(line);}catch{}}
    [STAThread] public static int Main(string[] args) {
        try {
            if(Has(args,"--install")&&!SetupCore.ValidateNormalInstallArgs(args))return 2;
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
            if(Has(args,"--install")) {
                target=SetupCore.NormalizeRoot(target);SetupCore.ValidateTargetForInstall(target);
                string resultFile=Arg(args,"--result");
                object logGate=new object();
                Action<string> log=s=>{ConsoleLog(s);try{
                    if(SetupCore.IsOwned(target)){
                        string dir=SetupCore.UnderRoot(target,"logs");Directory.CreateDirectory(dir);
                        lock(logGate)File.AppendAllText(Path.Combine(dir,"setup.log"),DateTime.Now.ToString("HH:mm:ss")+" "+s+Environment.NewLine,SetupCore.Utf8);
                    }}catch{}};
                SetupCore.Result result;
                try {result=SetupCore.Install(target,false,null,null,null,false,log);}
                catch(Exception ex){log("基础安装未完成："+ex.Message);if(resultFile!=null)File.WriteAllText(resultFile,"install-incomplete"+Environment.NewLine+ex.Message,SetupCore.Utf8);return 1;}
                string state=result.Full?"install-full-ready":result.Core?"install-core-ready":"install-incomplete";
                if(resultFile!=null)File.WriteAllText(resultFile,state,SetupCore.Utf8);
                if(result.Core&&!Has(args,"--no-launch"))SetupCore.Launch(target);
                return result.Core?0:1;
            }
            if(Has(args,"--test-install")){
                string py=Arg(args,"--reuse-tested-python"); string reuseSource=Arg(args,"--test-reuse-source");
                bool testReuse=Has(args,"--test-reuse-source");
                if(String.IsNullOrEmpty(target)||String.IsNullOrEmpty(py)||(testReuse&&String.IsNullOrWhiteSpace(reuseSource))||(testReuse&&Has(args,"--test-models-source")))return 2;
                target=SetupCore.NormalizeRoot(target);SetupCore.ValidateTargetForInstall(target);
                string resultFile=Arg(args,"--result");
                object logGate=new object();
                Action<string> log=s=>{ConsoleLog(s);try{if(SetupCore.IsOwned(target)){string dir=SetupCore.UnderRoot(target,"logs");Directory.CreateDirectory(dir);lock(logGate)File.AppendAllText(Path.Combine(dir,"setup-test.log"),s+Environment.NewLine,SetupCore.Utf8);}}catch{}};
                var result=SetupCore.Install(target,true,py,Arg(args,"--test-models-source"),reuseSource,testReuse,log);
                bool ok=testReuse?result.Full:result.Core;
                string code=testReuse?(result.Full?"test-full-ready":result.Core?"test-full-incomplete-core-ready":"test-full-incomplete"):(result.Core?"test-core-ready":"test-core-incomplete");
                if(resultFile!=null)File.WriteAllText(resultFile,code,SetupCore.Utf8);
                if(ok&&!Has(args,"--no-launch"))SetupCore.Launch(target);return ok?0:1;
            }
            if(Has(args,"--reuse-tested-python")||Has(args,"--test-models-source")||Has(args,"--test-reuse-source"))return 2;
            Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);Application.Run(new SetupWindow(target));return 0;
        }catch(Exception ex){
            if(Has(args,"--verify-payload")||Has(args,"--test-install")||Has(args,"--install")){string output=Arg(args,"--result");if(output!=null)try{File.WriteAllText(output,ex.ToString(),SetupCore.Utf8);}catch{}ConsoleLog(ex.ToString());}
            else MessageBox.Show(ex.Message,"片炉安装失败",MessageBoxButtons.OK,MessageBoxIcon.Error);return 1;
        }
    }
}
