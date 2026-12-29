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
