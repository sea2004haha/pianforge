using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

public static class DesktopContract
{
    public static bool IsAppUri(Uri origin, Uri uri)
    {
        return origin != null && uri != null && uri.IsAbsoluteUri &&
            uri.Scheme == Uri.UriSchemeHttp && origin.Scheme == uri.Scheme &&
            uri.Host == "127.0.0.1" && origin.Host == uri.Host && origin.Port == uri.Port &&
            String.IsNullOrEmpty(uri.UserInfo);
    }

    public static bool TryOutputUri(Uri origin, string address, out Uri uri)
    {
        uri = null;
        if (String.IsNullOrWhiteSpace(address) || address.StartsWith("//") ||
            address.IndexOf('\\') >= 0 ||
            address.IndexOf("%2f", StringComparison.OrdinalIgnoreCase) >= 0 ||
            address.IndexOf("%5c", StringComparison.OrdinalIgnoreCase) >= 0 ||
            address.IndexOf("%2e", StringComparison.OrdinalIgnoreCase) >= 0) return false;
        Uri candidate;
        if (!Uri.TryCreate(origin, address, out candidate) || !IsAppUri(origin, candidate)) return false;
        string path = candidate.AbsolutePath;
        if (!(path.StartsWith("/media/", StringComparison.Ordinal) || path.StartsWith("/workshop_media/", StringComparison.Ordinal))) return false;
        string ext = Path.GetExtension(path).ToLowerInvariant();
        if (!(new[] { ".mp4", ".mov", ".mkv", ".webm", ".m4v", ".jpg", ".jpeg", ".png", ".webp", ".wav", ".mp3" }).Contains(ext)) return false;
        uri = candidate;
        return true;
    }

    public static string SafeOutputName(string suggested, Uri uri)
    {
        string raw = suggested ?? "";
        int cut = Math.Max(raw.LastIndexOf('\\'), raw.LastIndexOf('/'));
        if (cut >= 0) raw = raw.Substring(cut + 1);
        if (String.IsNullOrWhiteSpace(raw)) raw = Uri.UnescapeDataString(uri.Segments.Last());
        foreach (char ch in Path.GetInvalidFileNameChars()) raw = raw.Replace(ch, '_');
        raw = Path.GetFileNameWithoutExtension(raw).Trim(' ', '.');
        if (raw.Length > 96) raw = raw.Substring(0, 96);
        if (String.IsNullOrWhiteSpace(raw)) raw = "PianForge";
        string upper = raw.ToUpperInvariant();
        if (new[]{"CON","PRN","AUX","NUL","COM1","COM2","COM3","COM4","COM5","COM6","COM7","COM8","COM9","LPT1","LPT2","LPT3","LPT4","LPT5","LPT6","LPT7","LPT8","LPT9"}.Contains(upper)) raw = "PianForge_" + raw;
        return raw + Path.GetExtension(uri.AbsolutePath).ToLowerInvariant();
    }

    // Match CommandLineToArgvW quoting even for paths ending in a slash.
    public static string QuoteArg(string arg)
    {
        var b = new StringBuilder("\"");
        int slash = 0;
        foreach (char ch in arg ?? "") {
            if (ch == '\\') { slash++; continue; }
            if (ch == '"') { b.Append('\\', slash * 2 + 1); b.Append('"'); }
            else { b.Append('\\', slash); b.Append(ch); }
            slash = 0;
        }
        b.Append('\\', slash * 2); b.Append('"'); return b.ToString();
    }

    public static bool IsStoragePickerKind(string kind)
    {
        return kind=="template" || kind=="output";
    }

    // Only ordinary, existing local drive folders. Backend repeats the check,
    // including actual write access and free space, before persisting a choice.
    public static bool TryStorageDirectory(string input, out string directory)
    {
        directory=null;
        if(String.IsNullOrWhiteSpace(input) || input.Length<3 ||
            !Char.IsLetter(input[0]) || input[1]!=':' ||
            (input[2]!='\\' && input[2]!='/')) return false;
        try {
            string full=Path.GetFullPath(input);
            if(!Directory.Exists(full)) return false;
            for(DirectoryInfo current=new DirectoryInfo(full);current!=null;current=current.Parent)
                if((current.Attributes & FileAttributes.ReparsePoint)!=0) return false;
            directory=full;
            return true;
        } catch {return false;}
    }

    public static readonly string[] AllowedReuseKeys = {
        "PIANFORGE_BIREFNET_PATH", "PIANFORGE_BGM_PATH", "PIANFORGE_OCR_DET_DIR",
        "PIANFORGE_OCR_REC_DIR", "PIANFORGE_ASR_MODEL", "U2NET_HOME",
        "PIANFORGE_FFMPEG", "PIANFORGE_FFPROBE"
    };
    public static Dictionary<string,string> ReuseEnvironment(Dictionary<string,object> configured)
    {
        var result = new Dictionary<string,string>(StringComparer.Ordinal);
        if (configured == null) return result;
        foreach (var key in AllowedReuseKeys) {
            object entry;
            if (!configured.TryGetValue(key,out entry) || !(entry is string)) continue;
            string path=(string)entry;
            // Only a local absolute drive path, never a relative/UNC URL or arbitrary environment variable.
            if (path.Length<3 || !Char.IsLetter(path[0]) || path[1]!=':' ||
                (path[2]!='\\' && path[2]!='/')) continue;
            try {
                path=Path.GetFullPath(path);
                bool file = key=="PIANFORGE_BIREFNET_PATH" || key=="PIANFORGE_BGM_PATH" ||
                    key=="PIANFORGE_FFMPEG" || key=="PIANFORGE_FFPROBE";
                if (file ? File.Exists(path) : Directory.Exists(path)) result[key]=path;
            } catch {}
        }
        return result;
    }

    public static Dictionary<string,string> RuntimeEnvironment(string root,int port,string token)
    {
        return new Dictionary<string,string> {
            {"PIANFORGE_DESKTOP","1"}, {"PIANFORGE_DESKTOP_TOKEN",token}, {"PIANFORGE_PORT",port.ToString(CultureInfo.InvariantCulture)},
            {"PIANFORGE_NO_BROWSER","1"}, {"PIANFORGE_DATA",Path.Combine(root,"data","projects")},
            {"PIANFORGE_WORKSHOP",Path.Combine(root,"data","workshop")}, {"PIANFORGE_MODELS",Path.Combine(root,"models")},
            {"PIANFORGE_TOOLS",Path.Combine(root,"tools")}, {"HF_HOME",Path.Combine(root,"cache","huggingface")},
            {"PADDLE_PDX_CACHE_HOME",Path.Combine(root,"cache","paddle")}, {"U2NET_HOME",Path.Combine(root,"cache","u2net")}, {"PIANFORGE_PRIVATE_U2NET_HOME",Path.Combine(root,"cache","u2net")},
            {"PIP_CACHE_DIR",Path.Combine(root,"cache","pip")}, {"TEMP",Path.Combine(root,"cache","tmp")}, {"TMP",Path.Combine(root,"cache","tmp")},
            {"NUMBA_CACHE_DIR",Path.Combine(root,"cache","numba")}, {"TORCH_HOME",Path.Combine(root,"cache","torch")}, {"XDG_CACHE_HOME",Path.Combine(root,"cache","xdg")}, {"MPLCONFIGDIR",Path.Combine(root,"cache","matplotlib")},
            {"HF_HUB_OFFLINE","1"}, {"PYTHONIOENCODING","utf-8"}, {"PYTHONUNBUFFERED","1"}, {"PYTHONDONTWRITEBYTECODE","1"},
            {"PIANFORGE_PREP_CONCURRENCY","1"}, {"PIANFORGE_GEN_CONCURRENCY","2"},
            {"PIANFORGE_BGM_THREADS",Math.Max(1,Math.Min(4,Environment.ProcessorCount/3)).ToString(CultureInfo.InvariantCulture)}
        };
    }
}
