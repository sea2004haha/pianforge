"""Real installed MCP SDK + recycle-bin acceptance using only synthetic silent media."""
from __future__ import annotations
import argparse,asyncio,hashlib,importlib.metadata,json,os,re,secrets,socket,subprocess,time,uuid
from pathlib import Path
from urllib import request,error
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client


def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

async def main(root,descriptor_helper=None):
    root=root.resolve()
    assert "install-test-" in root.name.lower() and "pianforge" in str(root).lower()
    assert (root/".pianforge-install").is_file()
    app=root/"app"
    py=Path((root/"runtime/python-path.txt").read_text(encoding="utf-8-sig").strip())
    script=app/"scripts/mcp_server.py"
    assert script.is_file()
    run=root.parent/(root.name+"-mcp-e2e-"+uuid.uuid4().hex[:8]);run.mkdir()
    print("ISOLATED_MCP",run,flush=True)
    inp=run/"测试输入";assets=run/"抠像素材";outs=run/"用户指定成片";work=run/"internal/workshop"
    local=run/"private";tmp=run/"tmp"
    for p in (inp,assets,outs,work,local,tmp,run/"internal/projects"):p.mkdir(parents=True)
    env={k:v for k,v in os.environ.items() if not re.search(r"api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd|credential|bearer|token$",k,re.I)}
    for k,v in {"PIANFORGE_DATA":run/"internal/projects","PIANFORGE_WORKSHOP":work,"PIANFORGE_MODELS":root/"models",
      "PIANFORGE_TOOLS":root/"tools","HF_HOME":root/"cache/huggingface","PADDLE_PDX_CACHE_HOME":root/"cache/paddle",
      "U2NET_HOME":root/"cache/u2net","PIANFORGE_PRIVATE_U2NET_HOME":root/"cache/u2net","PIP_CACHE_DIR":root/"cache/pip",
      "TEMP":tmp,"TMP":tmp,"NUMBA_CACHE_DIR":root/"cache/numba","TORCH_HOME":root/"cache/torch",
      "XDG_CACHE_HOME":root/"cache/xdg","LOCALAPPDATA":local}.items():env[k]=str(v)
    allow={"PIANFORGE_BIREFNET_PATH","PIANFORGE_BGM_PATH","PIANFORGE_OCR_DET_DIR","PIANFORGE_OCR_REC_DIR",
           "PIANFORGE_ASR_MODEL","U2NET_HOME","PIANFORGE_FFMPEG","PIANFORGE_FFPROBE"}
    reuse=root/"runtime/reuse.json"
    if reuse.is_file():
        for k,v in json.loads(reuse.read_text(encoding="utf-8-sig"))["environment"].items():
            if k in allow and isinstance(v,str) and Path(v).is_absolute() and Path(v).exists():env[k]=v
    env.update(PIANFORGE_DESKTOP="1",HF_HUB_OFFLINE="1",PIANFORGE_NO_SEED="1",PIANFORGE_SEED_BACKGROUNDS="0",
       PIANFORGE_AUTO_PREPARE_DEMO="0",PIANFORGE_PREP_CONCURRENCY="1",PIANFORGE_GEN_CONCURRENCY="1",
       PIANFORGE_BGM_THREADS="3",PYTHONIOENCODING="utf8",PYTHONDONTWRITEBYTECODE="1")
    opener=request.build_opener(request.ProxyHandler({}));base="";desk="";token="";port=0;proc=None;log=None
    session_file=local/"PianForgeMcpSessions"/(hashlib.sha256(os.path.normpath(str(root)).upper().encode("utf8")).hexdigest()[:24]+".json")
    session_file.parent.mkdir()
    blocked_local=run/"blocked-session-directory"
    if descriptor_helper:
        blocked_local.write_bytes(b"test primary path is not a directory")
    fallback_file=root/"runtime/PianForgeMcpSessions"/session_file.name

    def native_descriptor(action):
        payload={"root":str(root),"port":port,"token":token,"pid":proc.pid if proc else 1}
        result=subprocess.run([str(descriptor_helper),action,str(blocked_local)],
                              input=json.dumps(payload),encoding="utf8",capture_output=True,env=env,timeout=10)
        assert result.returncode==0 and result.stdout.strip()=="OK","Test native private descriptor failed"
    proof={"sdk_version":importlib.metadata.version("mcp"),"run":str(run),"checks":[]}

    def api(path,method="GET",body=None,auth="desktop",binary=False,expect=None):
        key,value=("X-PianForge-Desktop",desk) if auth=="desktop" else ("X-PianForge-MCP",token)
        headers={key:value}
        if body is not None:headers["Content-Type"]="application/json"
        req=request.Request(base+path,headers=headers,method=method,data=None if body is None else json.dumps(body).encode())
        try:
            with opener.open(req,timeout=30) as r:
                if expect is not None:assert r.status==expect
                return r.read() if binary else json.loads(r.read())
        except error.HTTPError as ex:
            if expect is not None and ex.code==expect:return ex.code
            raise

    def start(phase):
        nonlocal proc,log,base,desk,token,port
        with socket.socket() as sock:sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
        base=f"http://127.0.0.1:{port}";desk=secrets.token_hex(32);token=secrets.token_hex(32)
        env.update(PIANFORGE_PORT=str(port),PIANFORGE_DESKTOP_TOKEN=desk,PIANFORGE_MCP_TOKEN=token)
        log=(run/f"server-{phase}.log").open("wb")
        proc=subprocess.Popen([str(py),"-u","server.py"],cwd=app,env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        end=time.monotonic()+120
        while time.monotonic()<end:
            if proc.poll() is not None:raise RuntimeError("Installed service exited")
            try:return api("/api/health")
            except OSError:time.sleep(.4)
        raise TimeoutError("Installed service startup timed out")

    def stop():
        nonlocal proc,log
        if proc and proc.poll() is None:
            subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            proc.wait(timeout=15)
        proc=None
        if log:log.close();log=None
        if descriptor_helper:
            native_descriptor("remove")
        else:session_file.unlink(missing_ok=True)

    def enable():
        assert api("/api/mcp/status")=={"enabled":False}
        assert api("/api/mcp/tool","POST",{"name":"health","arguments":{}},auth="mcp",expect=403)==403
        assert api("/api/mcp/control","POST",{"enabled":True})=={"enabled":True}
        # Only an isolated synthetic session. The optional native harness proves the exact secure installed fallback.
        if descriptor_helper:
            native_descriptor("publish")
            assert fallback_file.is_file() and not session_file.exists()
        else:
            session_file.write_text(json.dumps({"port":port,"token":token,"pid":proc.pid,"install_root":str(root)}),encoding="utf8")

    def params():
        return StdioServerParameters(command=str(py),args=["-u",str(script)],env={"LOCALAPPDATA":str(local),"PYTHONIOENCODING":"utf8"})

    async def call(session,name,args=None,error_expected=False):
        result=await session.call_tool(name,args or {})
        if error_expected:
            assert result.isError,name
            return None
        assert not result.isError,name
        assert isinstance(result.structuredContent,dict)
        data=result.structuredContent
        assert desk not in json.dumps(data) and token not in json.dumps(data)
        return data

    async def poll(fn,timeout=240):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            value=await fn()
            if value:return value
            await asyncio.sleep(.65)
        raise TimeoutError("Job did not reach completion")

    def internal(url):
        assert url.startswith("/workshop_media/")
        return work/url[len("/workshop_media/"):]

    try:
        health=start("initial");assert health["ok"] and health["version"]=="0.3.4"
        ff=health["ffmpeg"]
        source=inp/"自制无音轨视频.mp4"
        subprocess.run([ff,"-hide_banner","-v","error","-y","-f","lavfi","-i","color=c=0x324739:s=180x320:r=12:d=1",
            "-vf","drawbox=x=48:y=95:w=84:h=50:color=yellow:t=fill:enable='gte(t,0.4)'","-t","1","-c:v","libx264","-pix_fmt","yuv420p","-an",str(source)],check=True,env=env)
        for name,color in (("浅蓝背景","(65,110,205)"),("暖橙背景","(220,140,76)")):
            subprocess.run([str(py),"-c",f"from PIL import Image;import sys;Image.new('RGB',(180,320),{color}).save(sys.argv[1])",str(inp/(name+".png"))],check=True,env=env)
        api("/api/workshop/storage","PUT",{"template_dir":str(assets),"output_dir":str(outs)})
        tid=api("/api/workshop/templates/import_path","POST",{"path":str(source),"auto_prepare":False})["added_ids"][0]
        for name in ("浅蓝背景","暖橙背景"):api("/api/workshop/backgrounds/import_path","POST",{"path":str(inp/(name+".png"))})
        enable()
        async with stdio_client(params()) as (reader,writer):
            async with ClientSession(reader,writer) as session:
                init=await session.initialize();assert init.serverInfo.name=="pianforge"
                tool_names={t.name for t in (await session.list_tools()).tools}
                assert len(tool_names)==11 and not any("delete" in t or "trash" in t or "import" in t for t in tool_names)
                proof["protocol"]=init.protocolVersion;proof["tools"]=sorted(tool_names)
                assert (await call(session,"health"))["output_folder_configured"]
                listed=(await call(session,"list_templates"))["items"]
                assert listed[0]["id"]==tid and "source_path" not in listed[0]
                bgs=(await call(session,"list_backgrounds"))["items"]
                assert len(bgs)==2 and "path" not in bgs[0]
                b_ids=[b["id"] for b in bgs]
                prepared=await call(session,"prepare_templates",{"template_ids":[tid]})
                assert prepared["items"][0]["queued"]
                async def ready():
                    t=next(x for x in (await call(session,"list_templates"))["items"] if x["id"]==tid)
                    assert t["status"]!="failed"
                    return t if t["status"]=="ready" else None
                t=await poll(ready)
                assert t["pack_ready"] and (assets/tid/"pack/pack.json").is_file()
                print("MCP SDK prepared the actual local template",flush=True)
                job=await call(session,"render",{"template_ids":[tid],"background_ids":b_ids,"motion":0})
                jid=job["id"]
                async def complete():
                    j=await call(session,"job_status",{"job_id":jid})
                    assert not j["failed"],j
                    return j if j["done"]==2 and all(i["export_status"]=="completed" for i in j["items"]) else None
                job=await poll(complete)
                listed=(await call(session,"list_outputs"))["items"]
                assert len(listed)==2 and all("output_url" not in i and "download_url" not in i for i in listed)
                refs=[{"job_id":jid,"idx":i["idx"]} for i in listed]
                actual=api("/api/workshop/jobs/"+jid)["items"]
                originals={i["idx"]:internal(i["output_url"]) for i in actual}
                hashes={i:sha(p) for i,p in originals.items()}
                for i in actual:assert Path(i["export_path"]).parent==outs and sha(i["export_path"])==hashes[i["idx"]]
                export=await call(session,"export_outputs",{"items":refs})
                eid=export["id"]
                async def exported():
                    b=await call(session,"export_status",{"export_id":eid})
                    assert not b["failed"],b
                    return b if b["done"]==2 else None
                copied=await poll(exported)
                for i in copied["items"]:assert sha(outs/i["output_name"])==hashes[i["idx"]]
                print("MCP SDK rendered and exported 2/2 silent clips, originals byte-identical",flush=True)
                assert api("/api/workshop/trash","POST",{"items":[{"kind":"template","id":tid}]},auth="mcp",expect=403)==403
                # Desk-authorized deletion is metadata-only and remains reversible.
                targets=[{"kind":"template","id":tid},{"kind":"background","id":b_ids[0]},{"kind":"output","job_id":jid,"idx":refs[0]["idx"]}]
                protected={str(p):sha(p) for p in [source,*list((assets/tid).rglob("*")),*originals.values(),*list(outs.glob("*.mp4"))] if Path(p).is_file()}
                trash=api("/api/workshop/trash","POST",{"items":targets})
                assert trash["done"]==3 and trash["failed"]==0 and trash["space_freed_bytes"]==0,trash
                assert not (await call(session,"list_templates"))["items"]
                assert len((await call(session,"list_outputs"))["items"])==1
                await call(session,"prepare_templates",{"template_ids":[tid]},error_expected=True)
                assert all(sha(p)==h for p,h in protected.items())
                proof.update(templates_prepared=1,rendered=2,batch_exported=2,internal_sha256=hashes,
                             trash_moves=trash["done"],protected_files=len(protected),space_freed_bytes=0,
                             mcp_delete_denied=403,trash_original_bytes_unchanged=True)
                assert api("/api/mcp/control","POST",{"enabled":False})=={"enabled":False}
                await call(session,"health",error_expected=True)
        stop();health=start("restart")
        assert health["version"]=="0.3.4" and api("/api/mcp/status")=={"enabled":False}
        trash_list=api("/api/workshop/trash")
        assert len(trash_list["items"])==3
        restored=api("/api/workshop/trash/restore","POST",{"items":targets})
        assert restored["done"]==3 and restored["failed"]==0 and restored["space_freed_bytes"]==0
        assert not api("/api/workshop/trash")["items"]
        assert len(api("/api/workshop/templates")["items"])==1 and len(api("/api/workshop/outputs")["items"])==2
        assert all(sha(p)==h for p,h in protected.items())
        proof.update(restored=3,restart_persistence=True,authorization_revoked=True,native_private_fallback=bool(descriptor_helper),ok=True)
        print("Recycle bin persisted over restart, restored 3/3 without deleting bytes; MCP revoked",flush=True)
    except BaseException as exc:
        proof.update(ok=False,error_type=type(exc).__name__)
        raise
    finally:
        stop()
        (run/"proof.json").write_text(json.dumps(proof,indent=2,ensure_ascii=False),encoding="utf8")
        print("PROOF",run/"proof.json",flush=True)

if __name__=="__main__":
    ap=argparse.ArgumentParser();ap.add_argument("--target",type=Path,required=True)
    ap.add_argument("--descriptor-helper",type=Path)
    args=ap.parse_args();asyncio.run(main(args.target,args.descriptor_helper))
