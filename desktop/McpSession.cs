using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

internal static class McpSession
{
    static readonly UTF8Encoding Utf8=new UTF8Encoding(false);
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer();
    static string InstallRoot(string root){return Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);}
    static string LocalData(string explicitLocal){
        string p=explicitLocal??Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        if(String.IsNullOrWhiteSpace(p)||!Path.IsPathRooted(p))throw new IOException("无法定位当前Windows用户的私有MCP目录。");
        return Path.GetFullPath(p);
    }
    static string SessionKey(string root){
        using(var sha=SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(Utf8.GetBytes(InstallRoot(root).ToUpperInvariant()))).Replace("-","").ToLowerInvariant().Substring(0,24)+".json";
    }
    internal static string SessionFile(string root,string explicitLocal=null) {
        return Path.Combine(LocalData(explicitLocal),"PianForgeMcpSessions",SessionKey(root));
    }
    static string FallbackFile(string root){
        return Path.Combine(InstallRoot(root),"runtime","PianForgeMcpSessions",SessionKey(root));
    }
    static IEnumerable<string> SessionFiles(string root,string explicitLocal){
        string primary=null;
        try{primary=SessionFile(root,explicitLocal);}catch{}
        if(primary!=null)yield return primary;
        // A dedicated protected directory in the explicitly installed application's runtime.
        yield return FallbackFile(root);
    }
    static void CheckOrdinaryPath(string path) {
        string current=Path.GetFullPath(path);
        while(!String.IsNullOrEmpty(current)){
            try {
                if((File.GetAttributes(current)&FileAttributes.ReparsePoint)!=0)
                    throw new IOException("MCP会话目录不能使用链接或重解析点。");
            }catch(FileNotFoundException){}catch(DirectoryNotFoundException){}
            string next=Path.GetDirectoryName(current);
            if(String.Equals(next,current,StringComparison.OrdinalIgnoreCase))break;
            current=next;
        }
    }
    static SecurityIdentifier UserSid(){return WindowsIdentity.GetCurrent().User;}
    static SecurityIdentifier SystemSid(){return new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null);}
    static DirectorySecurity PrivateDirectoryRules(){
        var acl=new DirectorySecurity();acl.SetAccessRuleProtection(true,false);
        acl.SetOwner(UserSid());
        foreach(var sid in new[]{UserSid(),SystemSid()})
            acl.AddAccessRule(new FileSystemAccessRule(sid,FileSystemRights.FullControl,InheritanceFlags.ContainerInherit|InheritanceFlags.ObjectInherit,PropagationFlags.None,AccessControlType.Allow));
        return acl;
    }
    static FileSecurity PrivateFileRules(){
        var acl=new FileSecurity();acl.SetAccessRuleProtection(true,false);
        acl.SetOwner(UserSid());
        foreach(var sid in new[]{UserSid(),SystemSid()})
            acl.AddAccessRule(new FileSystemAccessRule(sid,FileSystemRights.FullControl,AccessControlType.Allow));
        return acl;
    }
    static void VerifyPrivateRules(FileSystemSecurity acl){
        SecurityIdentifier user=UserSid(),system=SystemSid();
        if(!acl.AreAccessRulesProtected||!acl.GetOwner(typeof(SecurityIdentifier)).Equals(user))
            throw new IOException("MCP私有会话的ACL或所有者验证失败。");
        bool own=false,sys=false;
        foreach(FileSystemAccessRule rule in acl.GetAccessRules(true,true,typeof(SecurityIdentifier))){
            if(rule.AccessControlType!=AccessControlType.Allow||
                (rule.FileSystemRights&FileSystemRights.FullControl)!=FileSystemRights.FullControl)
                throw new IOException("MCP私有会话权限验证失败。");
            if(rule.IdentityReference.Equals(user))own=true;
            else if(rule.IdentityReference.Equals(system))sys=true;
            else throw new IOException("MCP私有会话不能允许其他账户访问。");
        }
        if(!own||!sys)throw new IOException("MCP私有会话权限不完整。");
    }
    static void EnsurePrivateDirectory(string dir){
        CheckOrdinaryPath(dir);
        if(!Directory.Exists(dir))Directory.CreateDirectory(dir,PrivateDirectoryRules());
        CheckOrdinaryPath(dir);
        if(!Directory.GetAccessControl(dir,AccessControlSections.Owner).GetOwner(typeof(SecurityIdentifier)).Equals(UserSid()))
            throw new IOException("MCP会话目录不属于当前账户，无法安全启用。");
        // Only this dedicated application-owned directory, never change parent permissions.
        Directory.SetAccessControl(dir,PrivateDirectoryRules());
        VerifyPrivateRules(Directory.GetAccessControl(dir));
    }
    static Dictionary<string,object> Read(string file){
        try{
            CheckOrdinaryPath(file);
            if(!File.Exists(file)||new FileInfo(file).Length>4096)return null;
            VerifyPrivateRules(File.GetAccessControl(file));
            return Json.DeserializeObject(File.ReadAllText(file,Utf8)) as Dictionary<string,object>;
        }catch{return null;}
    }
    static string Property(Dictionary<string,object> d,string key){
        object v;return d!=null&&d.TryGetValue(key,out v)&&v!=null?v.ToString():"";
    }
    static bool SameRoot(Dictionary<string,object> d,string root){
        return String.Equals(Property(d,"install_root"),InstallRoot(root),StringComparison.OrdinalIgnoreCase);
    }
    static bool OtherLiveWindow(Dictionary<string,object> d,int pid) {
        int other;
        if(!Int32.TryParse(Property(d,"pid"),NumberStyles.None,CultureInfo.InvariantCulture,out other)||other==pid||other<=0)return false;
        try{using(var p=Process.GetProcessById(other))return !p.HasExited&&String.Equals(p.ProcessName,"PianForge",StringComparison.OrdinalIgnoreCase);}
        catch(ArgumentException){return false;}catch(InvalidOperationException){return false;}catch{return true;}
    }
    static void PublishAt(string root,string file,int port,string token,int pid){
        string dir=Path.GetDirectoryName(file);
        EnsurePrivateDirectory(dir);
        CheckOrdinaryPath(file);
        if(File.Exists(file)){
            if(!File.GetAccessControl(file,AccessControlSections.Owner).GetOwner(typeof(SecurityIdentifier)).Equals(UserSid()))
                throw new IOException("旧MCP会话文件不属于当前账户，无法安全替换。");
            var previous=Read(file);
            if(previous!=null&&(!SameRoot(previous,root)||OtherLiveWindow(previous,pid)))
                throw new InvalidOperationException("另一个片炉窗口正在使用此MCP连接。请关闭它后重试。");
        }
        string temporary=Path.Combine(dir,Path.GetFileName(file)+"."+Guid.NewGuid().ToString("N")+".tmp");
        try{
            // Parent directory is protected before any credential bytes are written.
            using(var stream=new FileStream(temporary,FileMode.CreateNew,FileAccess.Write,FileShare.None))
            using(var writer=new StreamWriter(stream,Utf8))
                writer.Write(Json.Serialize(new{port,token,pid,install_root=InstallRoot(root)}));
            File.SetAccessControl(temporary,PrivateFileRules());
            VerifyPrivateRules(File.GetAccessControl(temporary));
            CheckOrdinaryPath(file);
            if(File.Exists(file))File.Replace(temporary,file,null);else File.Move(temporary,file);
            File.SetAccessControl(file,PrivateFileRules());
            VerifyPrivateRules(File.GetAccessControl(file));
            var written=Read(file);
            if(!SameRoot(written,root)||!String.Equals(Property(written,"token"),token,StringComparison.Ordinal))
                throw new IOException("MCP会话文件校验失败。");
        }finally{
            if(File.Exists(temporary))try{File.Delete(temporary);}catch{}
        }
    }
    internal static void Publish(string root,int port,string token,int pid,string explicitLocal=null){
        if(port<1||port>65535||pid<=0||token==null||!Regex.IsMatch(token,"^[a-f0-9]{64}$"))
            throw new IOException("MCP会话参数无效。");
        foreach(string file in SessionFiles(root,explicitLocal)){
            // Never bypass another live window by choosing a different directory.
            var previous=Read(file);
            if(previous!=null&&(!SameRoot(previous,root)||OtherLiveWindow(previous,pid)))
                throw new InvalidOperationException("另一个片炉窗口正在使用此MCP连接。请关闭它后重试。");
        }
        foreach(string file in SessionFiles(root,explicitLocal)){
            try {PublishAt(root,file,port,token,pid);return;}
            catch(UnauthorizedAccessException){}
            catch(IOException){}
            catch(System.Security.SecurityException){}
        }
        throw new IOException("无法创建经过权限验证的私有MCP会话目录；MCP未启用。片炉普通功能仍可使用。");
    }
    internal static bool IsCurrent(string root,string token,string explicitLocal=null){
        if(String.IsNullOrEmpty(token))return false;
        foreach(string file in SessionFiles(root,explicitLocal)){
            var d=Read(file);
            if(SameRoot(d,root)&&String.Equals(Property(d,"token"),token,StringComparison.Ordinal))return true;
        }
        return false;
    }
    internal static void Remove(string root,string token,string explicitLocal=null){
        if(String.IsNullOrEmpty(token))return;
        foreach(string file in SessionFiles(root,explicitLocal)){
            var d=Read(file);
            if(!SameRoot(d,root)||!String.Equals(Property(d,"token"),token,StringComparison.Ordinal))continue;
            CheckOrdinaryPath(file);
            // Only this window's credential, in a verified protected directory.
            if(File.Exists(file))File.Delete(file);
        }
    }
    internal static string Configuration(string root){
        string install=InstallRoot(root),path=Path.Combine(install,"runtime","python-path.txt");
        string script=Path.Combine(install,"app","scripts","mcp_server.py");
        if(!File.Exists(path)||new FileInfo(path).Length>4096||!File.Exists(script))
            throw new IOException("MCP程序未就绪，请使用完整新版安装包修复。");
        string python=File.ReadAllText(path,Utf8).Trim('\uFEFF',' ','\r','\n','"');
        if(!Path.IsPathRooted(python)||!File.Exists(python))throw new IOException("片炉专用Python未准备好。");
        // Only the executable and stdio script are shareable. Never include credentials.
        return Json.Serialize(new {mcpServers=new Dictionary<string,object>{{"pianforge",new{command=Path.GetFullPath(python),args=new[]{"-u",script}}}}});
    }
}