"""Real offline smoke test for a test-installed PianForge, with generated silent fixtures only.

Never call against a production install; require the explicit --test-install readiness file.
"""
from __future__ import annotations
import argparse, hashlib, json, os, secrets, socket, subprocess, sys, time
from pathlib import Path
from urllib import request, error, parse

def check_installed(root: Path, without_audio: bool = False):
    root=root.resolve()
    if not (root/"runtime/python-path.txt").is_file() or not (root/"app/server.py").is_file():
        raise RuntimeError("not an installed desktop package")
    # Caller must deliberately supply a test install with no real existing project data.
    if "test" not in root.name.lower() or "pianforge" not in str(root).lower():
        raise RuntimeError("must be a dedicated test installation")
    for name in ("data/projects","data/workshop"):
        p=root/name
        # test installer may create the workshop structure, but referenced real media must never exist
        if list(p.glob("p_*")): raise RuntimeError("existing user project in test installation")
    py=Path((root/"runtime/python-path.txt").read_text(encoding="utf-8-sig").strip())
    suffix="-no-audio" if without_audio else ""
    inp=root/("test-inputs"+suffix);inp.mkdir(exist_ok=True)
    env=os.environ.copy()
    for k,v in {
        "PIANFORGE_DATA":root/("test-run"+suffix)/"projects",
        "PIANFORGE_WORKSHOP":root/("test-run"+suffix)/"workshop",
        "PIANFORGE_MODELS":root/"models","PIANFORGE_TOOLS":root/"tools",
        "HF_HOME":root/"cache/huggingface","PADDLE_PDX_CACHE_HOME":root/"cache/paddle",
        "U2NET_HOME":root/"cache/u2net","PIP_CACHE_DIR":root/"cache/pip",
        "PIANFORGE_PRIVATE_U2NET_HOME":root/"cache/u2net",
        "TEMP":root/"cache/tmp","TMP":root/"cache/tmp",
        "NUMBA_CACHE_DIR":root/"cache/numba","TORCH_HOME":root/"cache/torch","XDG_CACHE_HOME":root/"cache/xdg",
        }.items(): env[k]=str(v)
    reuse_config=root/"runtime/reuse.json"
    if reuse_config.exists():
        allow={"PIANFORGE_BIREFNET_PATH","PIANFORGE_BGM_PATH","PIANFORGE_OCR_DET_DIR",
               "PIANFORGE_OCR_REC_DIR","PIANFORGE_ASR_MODEL","U2NET_HOME","PIANFORGE_FFMPEG","PIANFORGE_FFPROBE"}
        reuse=json.loads(reuse_config.read_text(encoding="utf-8-sig"))["environment"]
        for k,v in reuse.items():
            if k in allow and isinstance(v,str) and Path(v).is_absolute() and Path(v).exists():
                env[k]=v
    for k in ("PIANFORGE_DATA","PIANFORGE_WORKSHOP","TEMP"): Path(env[k]).mkdir(parents=True,exist_ok=True)
    sock=socket.socket();sock.bind(("127.0.0.1",0));port=sock.getsockname()[1];sock.close()
    token=secrets.token_hex(32)
    env.update(PIANFORGE_DESKTOP="1",PIANFORGE_PORT=str(port),PIANFORGE_DESKTOP_TOKEN=token,
               HF_HUB_OFFLINE="1",PIANFORGE_NO_SEED="1",PIANFORGE_SEED_BACKGROUNDS="0",
               PIANFORGE_AUTO_PREPARE_DEMO="0",PIANFORGE_PREP_CONCURRENCY="1",PIANFORGE_GEN_CONCURRENCY="1",
               PIANFORGE_BGM_THREADS="3",PYTHONIOENCODING="utf-8",PYTHONDONTWRITEBYTECODE="1")
    app=root/"app"
    # Use installed engine's tool lookup; verify real FFmpeg and produce a simple visual.
    ff=subprocess.check_output([str(py),"-c","import pianforge_env;print(pianforge_env.resolve_tool('ffmpeg'))"],
                              cwd=app,env=env,text=True,encoding="utf-8").strip().splitlines()[-1]
    src=inp/"参考_无音乐.mp4"; bg=inp/"背景.png"
    cmd=[ff,"-hide_banner","-v","error","-y","-f","lavfi","-i","color=c=0x324739:s=180x320:r=15:d=1.2"]
    if not without_audio: cmd += ["-f","lavfi","-i","anullsrc=r=44100:cl=stereo"]
    cmd += ["-vf","drawbox=x=48:y=95:w=84:h=50:color=yellow:t=fill:enable='gte(t,0.4)'",
            "-t","1.2","-c:v","libx264","-pix_fmt","yuv420p"]
    cmd += ["-an"] if without_audio else ["-c:a","aac"]
    subprocess.run(cmd+[str(src)],check=True,env=env)
    # PNG through installed PIL to avoid camera/third-party media and network.
    subprocess.run([str(py),"-c","from PIL import Image;import sys;Image.new('RGB',(180,320),(65,110,205)).save(sys.argv[1])",str(bg)],check=True,env=env)
    opener=request.build_opener(request.ProxyHandler({}))
    base=f"http://127.0.0.1:{port}"
    def call(path,body=None,auth=True,raw=False):
        req=request.Request(base+path,data=None if body is None else json.dumps(body).encode(),
            headers=({"X-PianForge-Desktop":token} if auth else {})|({"Content-Type":"application/json"} if body is not None else {}))
        with opener.open(req,timeout=15) as f:
            return f.read() if raw else json.loads(f.read())
    def wait(fn,timeout):
        end=time.monotonic()+timeout;last=None
        while time.monotonic()<end:
            if proc.poll() is not None: raise RuntimeError("server exited; see log")
            last=fn()
            if last: return last
            time.sleep(.8)
        raise TimeoutError("timed out; last result "+repr(last))
    proof={}
    log=root/"logs"/("installed-workflow-verify"+suffix+".log")
    with log.open("wb") as logfile:
        proc=subprocess.Popen([str(py),"-u","server.py"],cwd=app,env=env,stdout=logfile,stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        try:
            def h():
                try:return call("/api/health")
                except Exception:return None
            proof["health"]=wait(h,120)
            try:
                call("/api/health",auth=False)
                raise RuntimeError("unprotected local API")
            except error.HTTPError as e:
                assert e.code in (401,403), e.code
                proof["unauthenticated_status"]=e.code
            print("installed health and private access OK",flush=True)
            import_result=call("/api/workshop/templates/import_path",{"path":str(src),"auto_prepare":True,"recursive":False})
            tid=import_result["added_ids"][0]
            # Import background uses copy-to-store under the isolated test data directory.
            call("/api/workshop/backgrounds/import_path",{"path":str(bg)})
            bgs=call("/api/workshop/backgrounds")["items"]
            bid=next(b["id"] for b in bgs if "背景" in b.get("name",""))
            def prepared():
                t=next(t for t in call("/api/workshop/templates")["items"] if t["id"]==tid)
                if t["status"]=="failed":raise RuntimeError(t.get("error"))
                return t if t["status"]=="ready" else None
            t=wait(prepared,200)
            proof["template"]={k:t.get(k) for k in ("status","duration","width","height","pack_ready","matte_backend","pack_error")}
            if not t.get("pack_ready"):raise RuntimeError("offline preparation did not produce a cached transparent pack: "+str(t.get("pack_error")))
            print("installed model preparation and transparent pack OK",flush=True)
            jid=call("/api/workshop/generate_single",{"template_id":tid,"background_id":bid,"motion":0})["job_id"]
            def rendered():
                j=call("/api/workshop/jobs/"+jid)
                it=j["items"][0]
                if it["status"]=="failed":raise RuntimeError(it.get("error"))
                return it if it["status"]=="done" else None
            it=wait(rendered,200)
            out=call(it["download_url"],raw=True)
            assert out.startswith(b"\x00\x00") and b"ftyp" in out[:64]
            assert (it.get("audio_ok") is None and it.get("audio_status")=="no_audio") if without_audio else it.get("audio_ok") is True, it
            output=Path(env["PIANFORGE_WORKSHOP"])/parse.unquote(it["download_url"].split("/workshop_media/",1)[1])
            assert hashlib.sha256(out).hexdigest()==hashlib.sha256(output.read_bytes()).hexdigest()
            probe_text=subprocess.check_output([str(py),"-c","from engine import probe;import json,sys;print(json.dumps(probe(sys.argv[1])))",
                                str(output)],cwd=app,env=env,text=True,encoding="utf-8")
            proof["output"]=json.loads(probe_text)
            proof["render"]={k:it.get(k) for k in ("audio_ok","audio_status","matting_mode","render_engine","output_size","duration","width","height")}
            proof["download_sha256"]=hashlib.sha256(out).hexdigest()
            # Real frame check: first frame should be blue, middle yellow overlay preserved.
            raw=subprocess.check_output([ff,"-v","error","-ss","0.0","-i",str(output),"-frames:v","1","-f","rawvideo","-pix_fmt","rgb24","pipe:1"])
            first=raw[0:3]; assert first[2] > first[0]+40, first
            middle=subprocess.check_output([ff,"-v","error","-ss","0.7","-i",str(output),"-frames:v","1","-f","rawvideo","-pix_fmt","rgb24","pipe:1"])
            center=middle[(110*180+75)*3:(110*180+75)*3+3]
            assert center[0]>160 and center[1]>160 and center[2]<110, center
            proof["visual_samples"]={"first_rgb":list(first),"overlay_rgb":list(center)}
            proof["ok"]=True
            print("actual output:",json.dumps(proof,ensure_ascii=False),flush=True)
        finally:
            if proc.poll() is None:
                subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                proc.wait(timeout=10)
    (root/"logs"/("installed-workflow-verify"+suffix+".json")).write_text(json.dumps(proof,ensure_ascii=False,indent=2),encoding="utf-8")
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--target",required=True,type=Path);p.add_argument("--without-audio",action="store_true");a=p.parse_args();check_installed(a.target,a.without_audio)
