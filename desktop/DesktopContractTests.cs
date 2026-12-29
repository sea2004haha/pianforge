using System;
using System.IO;
using System.Collections.Generic;
class DesktopContractTests {
    static int Main() {
        try {
            var o=new Uri("http://127.0.0.1:34123/");
            Check(DesktopContract.IsAppUri(o,new Uri(o,"/api/health")),"same origin");
            Check(!DesktopContract.IsAppUri(o,new Uri("http://127.0.0.1:34124/")),"different port");
            Check(!DesktopContract.IsAppUri(o,new Uri("https://127.0.0.1:34123/")),"scheme");
            Check(!DesktopContract.IsAppUri(o,new Uri("http://127.0.0.1.evil.com:34123/")),"foreign host");
            Uri result;
            Check(DesktopContract.TryOutputUri(o,"/workshop_media/jobs/j1/输出.mp4",out result),"unicode export");
            Check(DesktopContract.TryOutputUri(o,"http://127.0.0.1:34123/media/p/cover.jpg",out result),"valid cover");
            Check(!DesktopContract.TryOutputUri(o,"//evil.com/media/a.mp4",out result),"network path");
            Check(!DesktopContract.TryOutputUri(o,"/api/environment",out result),"deny API export");
            Check(!DesktopContract.TryOutputUri(o,"/media/../static/app.js",out result),"deny path traversal");
            Check(!DesktopContract.TryOutputUri(o,"/media/%2e%2e/static/a.mp4",out result),"deny encoded traversal");
            Check(!DesktopContract.TryOutputUri(o,"/media/p/%2f..%2fsecret.mp4",out result),"deny encoded separator");
            Check(DesktopContract.QuoteArg("C:\\中文 文件\\")=="\"C:\\中文 文件\\\\\"","Windows escaping trailing slash");
            Check(DesktopContract.QuoteArg("a\"b")=="\"a\\\"b\"","Windows escaping quotes");
            var name=DesktopContract.SafeOutputName("..\\坏:name.exe", new Uri(o,"/media/show.mp4"));
            Check(name=="坏_name.mp4","safe filename extension");
            var paths=DesktopContract.RuntimeEnvironment(@"D:\测试 片炉", 34123,"unit-token");
            Check(paths["PIANFORGE_DESKTOP"]=="1" && paths["PIANFORGE_DESKTOP_TOKEN"]=="unit-token","desktop env");
            Check(paths["PIANFORGE_PORT"]=="34123","port");
            Check(paths["PIANFORGE_DATA"]==@"D:\测试 片炉\data\projects","private data");
            Check(paths["HF_HOME"]==@"D:\测试 片炉\cache\huggingface","private model cache");
            var discovered=new Dictionary<string,object>{{"PIANFORGE_OCR_DET_DIR",Path.GetTempPath()},
              {"PIANFORGE_FFMPEG",Path.Combine(Path.GetTempPath(),"not-existing-pianforge-ffmpeg.exe")},
              {"PIANFORGE_DATA",Path.GetTempPath()},{"PIANFORGE_BGM_PATH",@"relative\file.onnx"}};
            var reusable=DesktopContract.ReuseEnvironment(discovered);
            Check(reusable.ContainsKey("PIANFORGE_OCR_DET_DIR"),"verified existing model directory config");
            Check(!reusable.ContainsKey("PIANFORGE_FFMPEG"),"missing executable ignored");
            Check(!reusable.ContainsKey("PIANFORGE_DATA"),"cannot override user data root");
            Check(!reusable.ContainsKey("PIANFORGE_BGM_PATH"),"relative model path ignored");
            string selected;
            var pickerRoot=Path.Combine(Path.GetTempPath(),"pf-picker-"+Guid.NewGuid().ToString("N"));
            var unicodeFolder=Path.Combine(pickerRoot,"自定义 素材");
            Directory.CreateDirectory(unicodeFolder);
            try {
                Check(DesktopContract.TryStorageDirectory(unicodeFolder,out selected) && selected==Path.GetFullPath(unicodeFolder),"Chinese directory for native picker");
                Check(!DesktopContract.TryStorageDirectory("relative/path",out selected),"deny relative storage directory");
                Check(!DesktopContract.TryStorageDirectory(@"\\server\share",out selected),"deny network UNC storage directory");
                Check(!DesktopContract.TryStorageDirectory(@"\\?\C:\Windows",out selected),"deny device path");
                Check(!DesktopContract.TryStorageDirectory(Path.Combine(unicodeFolder,"absent"),out selected),"nonexistent directory");
                var ordinaryFile=Path.Combine(unicodeFolder,"not-directory.txt");File.WriteAllText(ordinaryFile,"test");
                Check(!DesktopContract.TryStorageDirectory(ordinaryFile,out selected),"file is not directory");
                File.Delete(ordinaryFile);
            } finally { Directory.Delete(unicodeFolder);Directory.Delete(pickerRoot); }
            Check(DesktopContract.IsStoragePickerKind("template") && DesktopContract.IsStoragePickerKind("output"),"allowed native storage picker purposes");
            Check(!DesktopContract.IsStoragePickerKind("arbitrary"),"deny unknown storage picker purpose");
            Console.WriteLine("Desktop contract: 29 checks passed.");return 0;
        }catch(Exception e){Console.Error.WriteLine(e);return 1;}
    }
    static void Check(bool ok,string why){if(!ok)throw new Exception("FAILED: "+why);}
}