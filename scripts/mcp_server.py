"""PianForge local MCP STDIO server; Python standard library only.
Protocol: https://modelcontextprotocol.io/specification/2026-07-28
Legacy: https://modelcontextprotocol.io/specification/2025-11-25
"""
from __future__ import annotations
import argparse
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

VERSION="0.3.4"
MODERN="2026-07-28"
LEGACY=("2025-11-25","2025-06-18","2025-03-26","2024-11-05")
VERSIONS=(MODERN,*LEGACY)
PREFIX="io.modelcontextprotocol/"
INFO={"name":"pianforge","version":VERSION}
CAPS={"tools":{}}
MAX_LINE=1024*1024
INSTRUCTIONS="Use only the active local workshop library. Prepare templates, render with existing backgrounds, poll jobs and export to the folder configured by the desktop user. No arbitrary paths, uploads, delete, or cloud services."

def obj(props=None,required=()):
    return {"type":"object","properties":props or {},"required":list(required),"additionalProperties":False}

def ident(prefix):
    return {"type":"string","pattern":r"^"+prefix+r"[0-9a-f]{8}$"}

def array(item,n=120):
    return {"type":"array","items":item,"minItems":1,"maxItems":n,"uniqueItems":True}

LIMIT={"type":"integer","minimum":1,"maximum":200}
OFFSET={"type":"integer","minimum":0,"maximum":1000000}
PAGE=obj({"limit":LIMIT,"offset":OFFSET})
TID=ident("t_"); BID=ident("b_"); JID=ident("j_")
EID={"type":"string","pattern":r"^[0-9a-f]{32}$"}
INDEX={"type":"integer","minimum":1,"maximum":600}

def tool(name,description,schema,read=True,idempotent=True):
    return {"name":name,"description":description,"inputSchema":schema,
            "annotations":{"readOnlyHint":read,"destructiveHint":False,"idempotentHint":idempotent,"openWorldHint":False}}

TOOLS=[
    tool("health","Check whether local workshop MCP is enabled and available.",obj()),
    tool("list_templates","List active local template summaries. Paginated.",PAGE),
    tool("list_backgrounds","List active background summaries. Paginated.",PAGE),
    tool("list_jobs","List current workshop render jobs. Paginated.",PAGE),
    tool("list_outputs","List completed current workshop output summaries. Paginated.",PAGE),
    tool("prepare_templates","Queue preparation of selected registered template IDs.",obj({"template_ids":array(TID)},["template_ids"]),False),
    tool("render","Queue a render using existing ready templates and backgrounds; poll job_status. Any configured automatic export applies.",obj({"template_ids":array(TID),"background_ids":array(BID),"motion":{"type":"number","minimum":0,"maximum":0.12}},["template_ids","background_ids"]),False,False),
    tool("job_status","Get current render job status and output item indexes.",obj({"job_id":JID},["job_id"])),
    tool("export_outputs","Copy selected completed render items to the desktop-configured output folder only.",obj({"items":array(obj({"job_id":JID,"idx":INDEX},["job_id","idx"]),600)},["items"]),False,False),
    tool("export_status","Get status of an export job.",obj({"export_id":EID},["export_id"])),
    tool("retry_export","Retry unsuccessful export items only if original destination is still the current configured folder.",obj({"export_id":EID},["export_id"]),False,False),
]
SCHEMAS={t["name"]:t["inputSchema"] for t in TOOLS}

def validates(value,schema):
    ty=schema["type"]
    if ty=="object":
        return (isinstance(value,dict) and set(schema["required"])<=value.keys()
                and value.keys()<=schema["properties"].keys()
                and all(validates(v,schema["properties"][k]) for k,v in value.items()))
    if ty=="array":
        return (isinstance(value,list) and schema["minItems"]<=len(value)<=schema["maxItems"]
                and all(validates(x,schema["items"]) for x in value)
                and len({json.dumps(x,sort_keys=True) for x in value})==len(value))
    if ty=="string":
        return isinstance(value,str) and re.fullmatch(schema["pattern"],value) is not None
    if ty=="integer":
        return type(value) is int and schema["minimum"]<=value<=schema["maximum"]
    if ty=="number":
        return type(value) in (int,float) and schema["minimum"]<=value<=schema["maximum"] and math.isfinite(value)
    return False

def valid_args(name,args):
    return isinstance(name,str) and name in SCHEMAS and validates(args,SCHEMAS[name])

class BridgeError(Exception): pass

def normalized(root):
    return os.path.normpath(str(root.resolve())).upper()

def descriptor_path(root):
    base=os.environ.get("LOCALAPPDATA")
    if not base and os.name == "nt":
        # Agent hosts may intentionally launch subprocesses with a minimal
        # environment. Resolve the current user's real Windows known folder.
        import ctypes
        buffer=ctypes.create_unicode_buffer(32768)
        try:
            if ctypes.windll.shell32.SHGetFolderPathW(None,0x001c,None,0,buffer)==0:
                base=buffer.value
        except (OSError,AttributeError):
            pass
    if not base or not Path(base).is_absolute():
        raise BridgeError("Open PianForge desktop and enable MCP in settings.")
    return Path(base)/"PianForgeMcpSessions"/_session_filename(root)

def _session_filename(root):
    return hashlib.sha256(normalized(root).encode("utf8")).hexdigest()[:24]+".json"

def _process_is_live(pid):
    if not 0 < pid <= 0xffffffff:
        return False
    if os.name=="nt":
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        kernel.OpenProcess.argtypes=(wintypes.DWORD,wintypes.BOOL,wintypes.DWORD)
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes=(wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD))
        kernel.CloseHandle.argtypes=(wintypes.HANDLE,)
        handle=kernel.OpenProcess(0x1000,False,pid) # query limited information
        if not handle:
            # A valid authenticated same-user descriptor may be readable
            # even under a restricted process query policy.
            return ctypes.get_last_error()==5
        try:
            code=wintypes.DWORD()
            return bool(kernel.GetExitCodeProcess(handle,ctypes.byref(code))) and code.value==259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid,0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False

def _read_candidate(path,root):
    try:
        for part in (*reversed(path.parents),path):
            info=part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info,"st_file_attributes",0)&0x400:
                return None
        if not stat.S_ISREG(info.st_mode) or info.st_size>4096:
            return None
        with path.open("rb") as fd:
            raw=fd.read(4097)
            stamp=os.fstat(fd.fileno()).st_mtime_ns
        if len(raw)>4096: return None
        desc=json.loads(raw.decode("utf-8-sig"))
        port=desc["port"];token=desc["token"];pid=desc["pid"]
        if (type(port) is not int or not 1024<=port<=65535 or type(pid) is not int
                or not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_.~-]{32,256}",token)
                or not isinstance(desc["install_root"],str)
                or not Path(desc["install_root"]).is_absolute()
                or normalized(Path(desc["install_root"]))!=normalized(root)
                or not _process_is_live(pid)):
            return None
        return stamp,port,token
    except (OSError,ValueError,TypeError,KeyError,RuntimeError):
        return None

def read_session(root):
    try:
        marker=root/".pianforge-install"
        if not marker.is_file() or marker.stat().st_size>128 or marker.read_text(encoding="utf8")!="PianForge.Desktop.Install.v1":
            raise ValueError
        paths=[root/"runtime"/"PianForgeMcpSessions"/_session_filename(root)]
        try:
            paths.append(descriptor_path(root))
        except (BridgeError,OSError,ValueError):
            pass
        found=[candidate for path in paths if (candidate:=_read_candidate(path,root)) is not None]
        if not found: raise ValueError
        _,port,token=max(found,key=lambda candidate:candidate[0])
        return port,token
    except (OSError,ValueError,TypeError,KeyError):
        raise BridgeError("Open PianForge desktop and enable MCP in settings.") from None

def call_local(root,name,args):
    port,token=read_session(root)
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
    try:
        body=json.dumps({"name":name,"arguments":args},ensure_ascii=False).encode("utf8")
        conn.request("POST","/api/mcp/tool",body=body,headers={"Content-Type":"application/json","X-PianForge-MCP":token})
        response=conn.getresponse()
        if response.status==403:
            raise BridgeError("MCP is disabled. Enable it in PianForge desktop.")
        if response.status!=200:
            raise BridgeError("Local request failed. Check the selected active items and desktop job status.")
        payload=json.loads(response.read(MAX_LINE+1))
        if "result" not in payload:
            raise ValueError
        return payload["result"]
    except BridgeError:
        raise
    except (OSError,ValueError,TypeError,http.client.HTTPException):
        raise BridgeError("Cannot reach PianForge desktop. Open it and enable MCP.") from None
    finally:
        conn.close()

class Protocol:
    def __init__(self,root):
        self.root=root
        self.legacy=None
        self.initialized=False

    def handle(self,msg):
        ident=msg.get("id") if isinstance(msg,dict) else None
        def err(code,message,data=None):
            result={"jsonrpc":"2.0","id":ident,"error":{"code":code,"message":message}}
            if data is not None: result["error"]["data"]=data
            return result
        if (not isinstance(msg,dict) or msg.get("jsonrpc")!="2.0" or not isinstance(msg.get("method"),str)
                or ("id" in msg and type(ident) not in (str,int))):
            return err(-32600,"Invalid Request")
        method=msg["method"]; params=msg.get("params",{})
        if "id" not in msg:
            if method=="notifications/initialized" and self.legacy:
                self.initialized=True
            return None
        if not isinstance(params,dict):
            return err(-32602,"Invalid params")
        meta=params.get("_meta",{})
        if not isinstance(meta,dict): return err(-32602,"Invalid metadata")
        version=meta.get(PREFIX+"protocolVersion")
        modern=method=="server/discover" or version is not None
        def success(result):
            if modern:
                result={**result,"resultType":"complete","_meta":{PREFIX+"serverInfo":INFO}}
            return {"jsonrpc":"2.0","id":ident,"result":result}
        if method=="initialize" and not modern:
            request_version=params.get("protocolVersion")
            if not isinstance(request_version,str) or not isinstance(params.get("capabilities"),dict) or not isinstance(params.get("clientInfo"),dict):
                return err(-32602,"Invalid initialize params")
            self.legacy=request_version if request_version in LEGACY else LEGACY[0]
            self.initialized=False
            return success({"protocolVersion":self.legacy,"capabilities":CAPS,"serverInfo":INFO,"instructions":INSTRUCTIONS})
        if modern:
            if version not in VERSIONS:
                return err(-32022,"Unsupported protocol version",{"supported":list(VERSIONS),"requested":version})
            if version != MODERN or not isinstance(meta.get(PREFIX+"clientCapabilities"),dict):
                return err(-32602,"Invalid modern protocol metadata")
        elif method!="ping" and not self.initialized:
            return err(-32600,"Initialize MCP session first")
        if method=="server/discover":
            return success({"supportedVersions":list(VERSIONS),"capabilities":CAPS,"instructions":INSTRUCTIONS,"ttlMs":60000,"cacheScope":"private"})
        if method=="ping":
            return success({})
        if method=="tools/list":
            if "cursor" in params:
                return err(-32602,"No further pages")
            result={"tools":TOOLS}
            if modern: result.update(ttlMs=60000,cacheScope="private")
            return success(result)
        if method=="tools/call":
            name=params.get("name");args=params.get("arguments",{})
            if not valid_args(name,args):
                return err(-32602,"Unknown tool or invalid arguments")
            try:
                result=call_local(self.root,name,args)
                return success({"content":[{"type":"text","text":json.dumps(result,ensure_ascii=False)}],"structuredContent":result,"isError":False})
            except BridgeError as exc:
                return success({"content":[{"type":"text","text":str(exc)}],"isError":True})
        return err(-32601,"Method not found")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--install-root",type=Path,default=Path(__file__).resolve().parents[2])
    args=parser.parse_args()
    protocol=Protocol(args.install_root.resolve())
    while True:
        line=sys.stdin.buffer.readline(MAX_LINE+1)
        if not line: break
        if len(line)>MAX_LINE:
            while line and not line.endswith(b"\n"):
                line=sys.stdin.buffer.readline(MAX_LINE+1)
            result={"jsonrpc":"2.0","id":None,"error":{"code":-32600,"message":"Request too large"}}
        else:
            try:
                msg=json.loads(line.decode("utf8"))
                result=protocol.handle(msg)
            except (UnicodeError,json.JSONDecodeError):
                result={"jsonrpc":"2.0","id":None,"error":{"code":-32700,"message":"Parse error"}}
            except Exception:
                result={"jsonrpc":"2.0","id":None,"error":{"code":-32603,"message":"Internal error"}}
        if result is not None:
            sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf8")+b"\n")
            sys.stdout.buffer.flush()
    return 0

if __name__=="__main__":
    raise SystemExit(main())
