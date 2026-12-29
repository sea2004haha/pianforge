using System;
using System.IO;
using System.IO.Compression;
using System.Text;

internal static class SetupTests {
    private static int assertions;
    private static void True(bool condition, string name) {
        assertions++;
        if(!condition) throw new Exception("FAIL " + name);
    }
    private static void Throws(Action action, string name) {
        bool didThrow = false;
        try { action(); } catch (InvalidDataException) { didThrow = true; } catch (InvalidOperationException) { didThrow = true; }
        True(didThrow,name);
    }
    public static int Main() {
        string root = Path.Combine(Path.GetTempPath(), "PianForgeSetupTests-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        try {
            True(SetupCore.InitialReserveBytes == 512L*1024*1024, "initial gate is 512 MiB, not 8 GiB");
            SetupCore.ValidateCapacity(6L*SetupCore.GiB, 512L*1024*1024);
            True(true,"reuse estimate passes on 6 GiB drive");
            Throws(delegate { SetupCore.ValidateCapacity(6L*SetupCore.GiB, 8L*SetupCore.GiB); },"fresh required capacity fails safely");
            Throws(delegate { SetupCore.ValidateCapacity(0, -1); },"negative estimate denied");
            var reuse=SetupCore.ParseReuseConfig("{\"environment\":{\"PIANFORGE_BGM_PATH\":\"C:\\\\models\\\\bgm_hd.onnx\"},\"estimated_additional_bytes\":536870912,\"details\":[\"validated\"]}",false);
            True(reuse.Environment.Count==1 && reuse.EstimatedBytes==536870912L,"valid reuse config and estimate");
            var structured=SetupCore.ParseReuseConfig("{\"environment\":{},\"estimated_additional_bytes\":536870912,\"details\":[{\"kind\":\"model\",\"key\":\"bgm\",\"status\":\"reuse\",\"path\":\"C:\\\\models\\\\bgm_hd.onnx\"}]}",false);
            True(structured.Details.Count==1 && structured.Details[0] is System.Collections.Generic.Dictionary<string,string>,"accept structured discovery details");
            Throws(delegate { SetupCore.ParseReuseConfig("{\"environment\":{\"PATH\":\"C:\\\\evil\"},\"estimated_additional_bytes\":536870912}",false); },"untrusted environment key denied");
            Throws(delegate { SetupCore.ParseReuseConfig("{\"environment\":{\"PIANFORGE_BGM_PATH\":\"relative.onnx\"},\"estimated_additional_bytes\":536870912}",false); },"relative reuse path denied");
            Throws(delegate { SetupCore.ParseReuseConfig("{\"environment\":{\"PIANFORGE_BGM_PATH\":\"C:relative.onnx\"},\"estimated_additional_bytes\":536870912}",false); },"drive-relative reuse path denied");
            Throws(delegate { SetupCore.ParseReuseConfig("{\"environment\":{},\"estimated_additional_bytes\":-1}",false); },"negative discovery estimate denied");
            string sampleCfg="home = C:\\Python\r\ninclude-system-site-packages = false\r\nversion = 3.13.12\r\n";
            string repaired=SetupCore.EnableSystemSitePackages(sampleCfg);
            True(repaired.Contains("include-system-site-packages = true") && repaired.Contains("home = C:\\Python"),"owned venv enables read-only package reuse without changing Python home");
            var fullOK=SetupCore.ParsePrepareStatus("{\"profile\":\"full\",\"ready\":true,\"pending_summary\":\"\",\"next_action\":\"可以启动\"}","full",0);
            var coreOK=SetupCore.ParsePrepareStatus("{\"profile\":\"core\",\"ready\":true,\"pending_summary\":\"\",\"next_action\":\"可以启动\"}","core",0);
            var fullMissing=SetupCore.ParsePrepareStatus("{\"profile\":\"full\",\"ready\":false,\"pending_summary\":\"缺少 OCR 识别模型\",\"next_action\":\"联网后修复缺失项\"}","full",1);
            var coreMissing=SetupCore.ParsePrepareStatus("{\"profile\":\"core\",\"ready\":false,\"pending_summary\":\"FFmpeg 媒体编码器失败\",\"next_action\":\"检查网络后重试\"}","core",1);
            var done=SetupCore.SummarizePrepare(fullOK,null,"python");
            True(done.Full&&done.Core&&SetupCore.ProgressPercent(done)==100,"full-ready progress 100");
            var partial=SetupCore.SummarizePrepare(fullMissing,coreOK,"python");
            True(!partial.Full&&partial.Core&&SetupCore.ProgressPercent(partial)==100,"partial core complete progress 100");
            True(partial.PendingSummary=="缺少 OCR 识别模型"&&SetupCore.SummaryText(partial).Contains("基础安装完成，可立即启动"),"partial names exact pending component");
            True(partial.NextAction=="联网后修复缺失项","partial preserves actual guidance");
            var failed=SetupCore.SummarizePrepare(fullMissing,coreMissing,"python");
            True(!failed.Core&&!failed.Full&&SetupCore.ProgressPercent(failed)==0,"core failure progress not complete");
            True(failed.PendingSummary=="FFmpeg 媒体编码器失败"&&failed.NextAction=="检查网络后重试","core failure reports exact cause");
            Throws(delegate { SetupCore.ParsePrepareStatus("{\"profile\":\"core\",\"ready\":true}","full",0); },"wrong profile status rejected");
            Throws(delegate { SetupCore.ParsePrepareStatus("{\"profile\":\"full\",\"ready\":true}","full",1); },"nonzero status cannot say ready");
            string oldStatus=SetupCore.NewStatusPath(root,"full");
            Directory.CreateDirectory(Path.GetDirectoryName(oldStatus));File.WriteAllText(oldStatus,"{\"profile\":\"full\",\"ready\":false,\"pending_summary\":\"旧的失败模型\",\"next_action\":\"旧操作\"}");
            string currentStatus=SetupCore.NewStatusPath(root,"full");
            True(oldStatus!=currentStatus,"status paths unique each attempt");
            var missingReport=SetupCore.ReadCurrentPrepareStatus(currentStatus,"full",1,s=>{});
            True(!missingReport.Ready&&missingReport.PendingSummary.Contains("详细状态未返回")&&!missingReport.PendingSummary.Contains("旧"),"no stale status when current report missing");
            True(SetupCore.ValidateOcrEntry("PP-OCRv5_mobile_det/inference.pdiparams")=="PP-OCRv5_mobile_det/inference.pdiparams","approved OCR weight case");
            Throws(delegate { SetupCore.ValidateOcrEntry("PP-OCRv5_mobile_det/extra.onnx"); },"other OCR weight excluded");
            Throws(delegate { SetupCore.ValidateOcrEntry("PP-OCRv5_mobile_det/../inference.json"); },"OCR traversal excluded");
            Throws(delegate { SetupCore.ValidateEntry("app/models/bundled-ocr/PP-OCRv5_mobile_det/inference.pdiparams"); },"main payload cannot release OCR weights unconditionally");
            var bothValid=SetupCore.ParseReuseConfig("{\"environment\":{},\"estimated_additional_bytes\":536870912,\"details\":[{\"kind\":\"cache\",\"key\":\"PP-OCRv5_mobile_det\",\"status\":\"reuse\"},{\"kind\":\"cache\",\"key\":\"PP-OCRv5_mobile_rec\",\"status\":\"installed\"}]}",false);
            True(SetupCore.MissingOcrModels(bothValid).Count==0,"no extraction when both OCR models valid");
            var detMissing=SetupCore.ParseReuseConfig("{\"environment\":{},\"estimated_additional_bytes\":536870912,\"details\":[{\"kind\":\"cache\",\"key\":\"PP-OCRv5_mobile_det\",\"status\":\"missing\"},{\"kind\":\"cache\",\"key\":\"PP-OCRv5_mobile_rec\",\"status\":\"reuse\"}]}",false);
            True(SetupCore.MissingOcrModels(detMissing).Count==1&&SetupCore.MissingOcrModels(detMissing)[0]=="PP-OCRv5_mobile_det","only missing detector selected");
            True(SetupCore.ValidateNormalInstallArgs(new[]{"--install","--target","D:\\PianForge","--no-launch"}),"normal install explicit target allowed");
            True(!SetupCore.ValidateNormalInstallArgs(new[]{"--install","--no-launch"}),"normal install requires target");
            True(!SetupCore.ValidateNormalInstallArgs(new[]{"--install","--target","D:\\PianForge","--reuse-tested-python","C:\\python.exe"}),"normal install disallows test reuse mode");
            True(SetupCore.ReleaseVersion == "0.3.2", "release version 0.3.2");
            True(SetupCore.ValidateEntry("app/engine/composite.py") == "app/engine/composite.py", "vectorized composite module allowed");
            var complete=new System.Collections.Generic.List<string>{"app/PianForge.exe","app/server.py","app/pianforge_env.py","app/requirements.txt","app/static/index.html","app/scripts/desktop_prepare.py","app/scripts/ocr_resources.py","app/licenses/INSTALLATION.md","app/WebView2Loader.dll","app/Microsoft.Web.WebView2.WinForms.dll","app/Microsoft.Web.WebView2.Core.dll","app/engine/composite.py","app/engine/workshop_paths.py","app/engine/output_export.py","app/licenses/OCR-models-LICENSE.txt","app/licenses/OCR-models-NOTICE.md"};
            SetupCore.RequirePayloadFiles(complete);
            True(true, "complete v0.3.2 payload accepted");
            True(SetupCore.ValidateEntry("app/engine/workshop_paths.py")=="app/engine/workshop_paths.py","workshop path module allowed");
            True(SetupCore.ValidateEntry("app/engine/output_export.py")=="app/engine/output_export.py","output export module allowed");
            complete.Remove("app/engine/workshop_paths.py");
            Throws(delegate { SetupCore.RequirePayloadFiles(complete); }, "missing workshop path module rejected");
            complete.Add("app/engine/workshop_paths.py");
            complete.Remove("app/engine/output_export.py");
            Throws(delegate { SetupCore.RequirePayloadFiles(complete); }, "missing output export module rejected");
            complete.Add("app/engine/output_export.py");
            complete.Remove("app/engine/composite.py");
            Throws(delegate { SetupCore.RequirePayloadFiles(complete); }, "missing composite module rejected");
            True(SetupCore.ValidateEntry("app/server.py") == "app/server.py", "valid runtime file");
            True(SetupCore.ValidateEntry("app/static/index.html") == "app/static/index.html", "valid frontend file");
            Throws(delegate { SetupCore.ValidateEntry("../evil.txt"); }, "path traversal");
            Throws(delegate { SetupCore.ValidateEntry("app/../../escape.txt"); }, "nested traversal");
            Throws(delegate { SetupCore.ValidateEntry("app/static/data.html:evil"); }, "ADS blocked");
            Throws(delegate { SetupCore.ValidateEntry("app/models/unknown.onnx"); }, "model weights excluded");
            Throws(delegate { SetupCore.ValidateEntry("app/data/projects/secret.json"); }, "private data excluded");
            Throws(delegate { SetupCore.ValidateEntry("app/samples/source.mp4"); }, "unlicensed samples excluded");
            Throws(delegate { SetupCore.ValidateEntry("app/.env"); }, "credentials excluded");
            string target = Path.Combine(root, "empty");
            SetupCore.ValidateTargetForInstall(target);
            Directory.CreateDirectory(target);
            SetupCore.ValidateTargetForInstall(target);
            File.WriteAllText(Path.Combine(target,"unrelated.txt"),"preserve");
            Throws(delegate { SetupCore.ValidateTargetForInstall(target); }, "nonempty unrelated path denied");
            File.WriteAllText(Path.Combine(target, SetupCore.MarkerFile), SetupCore.ProductId, new UTF8Encoding(false));
            SetupCore.ValidateTargetForInstall(target);
            True(File.ReadAllText(Path.Combine(target,"unrelated.txt")) == "preserve", "existing content untouched during validation");
            File.WriteAllText(Path.Combine(target, SetupCore.MarkerFile),"Not PianForge");
            Throws(delegate { SetupCore.ValidateTargetForInstall(target); }, "unrelated marker denied");
            using(MemoryStream stream = new MemoryStream()) {
                using(var zip = new ZipArchive(stream,ZipArchiveMode.Create,true)) {
                    var e = zip.CreateEntry("app/server.py");
                    using(var writer = new StreamWriter(e.Open())) writer.Write("hello");
                    zip.CreateEntry("app/static/index.html");
                }
                stream.Position=0;
                var list=SetupCore.ValidateArchive(stream);
                True(list.Count==2, "valid zip manifest");
            }
            using(MemoryStream stream = new MemoryStream()) {
                using(var zip = new ZipArchive(stream,ZipArchiveMode.Create,true)) {
                    zip.CreateEntry("app/server.py"); zip.CreateEntry("APP/SERVER.PY");
                }
                stream.Position=0;
                Throws(delegate { SetupCore.ValidateArchive(stream); }, "case-insensitive duplicate denied");
            }
            Console.WriteLine("PASS "+assertions+" packaging assertions");
            return 0;
        } catch(Exception ex) { Console.Error.WriteLine(ex.ToString()); return 1; }
        finally {
            string full=Path.GetFullPath(root);
            string temp=Path.GetFullPath(Path.GetTempPath()).TrimEnd(Path.DirectorySeparatorChar)+Path.DirectorySeparatorChar;
            if(full.StartsWith(temp,StringComparison.OrdinalIgnoreCase) && Path.GetFileName(full).StartsWith("PianForgeSetupTests-",StringComparison.Ordinal)) Directory.Delete(full,true);
        }
    }
}
