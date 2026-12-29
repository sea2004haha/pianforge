using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Web.Script.Serialization;
class McpSessionTests {
    static void Check(bool ok,string why){if(!ok)throw new Exception("FAILED: "+why);}
    static int Main(){
        string baseDir=Path.Combine(Path.GetTempPath(),"pf-mcp-contract-"+Guid.NewGuid().ToString("N"));
        try{
            string root=Path.Combine(baseDir,"中文安装"),local=Path.Combine(baseDir,"private");
            Directory.CreateDirectory(root);Directory.CreateDirectory(local);
            Directory.CreateDirectory(Path.Combine(root,"runtime"));Directory.CreateDirectory(Path.Combine(root,"app","scripts"));
            string python=Path.Combine(root,"runtime","python.exe");
            File.WriteAllText(python,"fixture");
            File.WriteAllText(Path.Combine(root,"runtime","python-path.txt"),python);
            string script=Path.Combine(root,"app","scripts","mcp_server.py");File.WriteAllText(script,"# fixture");
            string expected;
            using(var h=SHA256.Create())expected=BitConverter.ToString(h.ComputeHash(Encoding.UTF8.GetBytes(Path.GetFullPath(root).TrimEnd('\\').ToUpperInvariant()))).Replace("-","").ToLowerInvariant().Substring(0,24);
            string file=McpSession.SessionFile(root,local);
            Check(file==Path.Combine(local,"PianForgeMcpSessions",expected+".json"),"stable installation-specific descriptor location");
            Check(!File.Exists(file),"disabled starts without credential file");
            string first=new string('a',64),other=new string('b',64);
            int pid=Process.GetCurrentProcess().Id;
            McpSession.Publish(root,49123,first,pid,local);
            Check(McpSession.IsCurrent(root,first,local),"authorized native session exists");
            Check(!McpSession.IsCurrent(root,other,local),"wrong token rejected");
            var data=new JavaScriptSerializer().DeserializeObject(File.ReadAllText(file,Encoding.UTF8)) as Dictionary<string,object>;
            Check((int)data["port"]==49123 && (int)data["pid"]==pid && (string)data["install_root"]==Path.GetFullPath(root),"descriptor contract");
            Check(File.GetAccessControl(file).GetOwner(typeof(SecurityIdentifier)).Equals(WindowsIdentity.GetCurrent().User),"descriptor current owner");
            Check(File.GetAccessControl(file).AreAccessRulesProtected,"descriptor access rules protected");
            McpSession.Remove(root,other,local);
            Check(File.Exists(file),"unrelated token cannot delete current session");
            string config=McpSession.Configuration(root);
            var configs=new JavaScriptSerializer().DeserializeObject(config) as Dictionary<string,object>;
            var servers=(Dictionary<string,object>)configs["mcpServers"];var entry=(Dictionary<string,object>)servers["pianforge"];
            Check((string)entry["command"]==python && ((System.Collections.IList)entry["args"]).Count==2 && !entry.ContainsKey("env"),"config has only command and args");
            Check(!config.Contains(first)&&!config.Contains(other)&&!config.Contains("token"),"configuration contains no private session credential");
            bool threw=false;
            try{McpSession.Publish(root,0,first,pid,local);}catch{threw=true;}
            Check(threw&&McpSession.IsCurrent(root,first,local),"invalid publication cannot replace valid session");
            McpSession.Remove(root,first,local);
            Check(!File.Exists(file),"disabled removes only its own descriptor");
            // A real non-directory primary base forces the secure install-owned fallback.
            string blockedLocal=Path.Combine(baseDir,"not-a-directory");File.WriteAllText(blockedLocal,"preserve");
            McpSession.Publish(root,49124,other,pid,blockedLocal);
            string fallback=Path.Combine(root,"runtime","PianForgeMcpSessions",expected+".json");
            Check(File.Exists(fallback)&&McpSession.IsCurrent(root,other,blockedLocal),"secure install-owned fallback");
            Check(File.GetAccessControl(fallback).AreAccessRulesProtected&&File.GetAccessControl(fallback).GetOwner(typeof(SecurityIdentifier)).Equals(WindowsIdentity.GetCurrent().User),"fallback has verified private ACL");
            McpSession.Remove(root,other,blockedLocal);
            Check(!File.Exists(fallback)&&File.ReadAllText(blockedLocal)=="preserve","fallback revoked and invalid primary preserved");
            Console.WriteLine("MCP native session: 15 checks passed.");return 0;
        }catch(Exception e){Console.Error.WriteLine(e.Message);return 1;}
        finally{
            // Only the random test-owned fixture, never the real user session directory.
            if(Directory.Exists(baseDir))Directory.Delete(baseDir,true);
        }
    }
}