"""Installed v0.3.2 workflow: real synthetic silent videos, never production data."""
from __future__ import annotations
import argparse, hashlib, json, os, re, secrets, socket, subprocess, time, uuid
from pathlib import Path
from urllib import request, error


def sha(p: Path):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main(root: Path):
    root = root.resolve()
    assert "test" in root.name.lower() and "pianforge" in str(root).lower(), "dedicated test installation required"
    assert (root / ".pianforge-install").is_file()
    py = Path((root / "runtime/python-path.txt").read_text(encoding="utf-8-sig").strip())
    app = root / "app"
    assert (app / "server.py").is_file()
    run = root.parent / (root.name + "-storage-verify-" + uuid.uuid4().hex[:8])
    run.mkdir()
    print("ISOLATED", run, flush=True)
    inputs = run / "自制静音素材"
    old_assets = run / "internal" / "workshop" / "templates"
    custom = run / "自选抠像素材"
    auto = run / "默认成片"
    batch = run / "批量导出"
    for p in (inputs, custom, auto, batch, run / "internal/projects", run / "internal/workshop", run/"tmp"):
        p.mkdir(parents=True)
    env = os.environ.copy()
    # This local synthetic test requires no external provider credentials.
    for key in list(env):
        if re.search(r"api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd|credential|bearer|token$",key,re.I):
            env.pop(key,None)
    for k, v in {
        "PIANFORGE_DATA": run/"internal/projects", "PIANFORGE_WORKSHOP":run/"internal/workshop",
        "PIANFORGE_MODELS":root/"models", "PIANFORGE_TOOLS":root/"tools",
        "HF_HOME":root/"cache/huggingface", "PADDLE_PDX_CACHE_HOME":root/"cache/paddle",
        "U2NET_HOME":root/"cache/u2net", "PIANFORGE_PRIVATE_U2NET_HOME":root/"cache/u2net",
        "PIP_CACHE_DIR":root/"cache/pip", "NUMBA_CACHE_DIR":root/"cache/numba",
        "TEMP":run/"tmp", "TMP":run/"tmp", "TORCH_HOME":root/"cache/torch",
        "XDG_CACHE_HOME":root/"cache/xdg"
    }.items():
        env[k] = str(v)
    reuse = root/"runtime/reuse.json"
    if reuse.is_file():
        allowed = {"PIANFORGE_BIREFNET_PATH","PIANFORGE_BGM_PATH","PIANFORGE_OCR_DET_DIR","PIANFORGE_OCR_REC_DIR",
                   "PIANFORGE_ASR_MODEL","U2NET_HOME","PIANFORGE_FFMPEG","PIANFORGE_FFPROBE"}
        for k, v in json.loads(reuse.read_text(encoding="utf-8-sig"))["environment"].items():
            if k in allowed and isinstance(v,str) and Path(v).is_absolute() and Path(v).exists():
                env[k] = v
    env.update(PIANFORGE_DESKTOP="1",HF_HUB_OFFLINE="1",PIANFORGE_NO_SEED="1",PIANFORGE_SEED_BACKGROUNDS="0",
               PIANFORGE_AUTO_PREPARE_DEMO="0",PIANFORGE_PREP_CONCURRENCY="1",PIANFORGE_GEN_CONCURRENCY="1",
               PIANFORGE_BGM_THREADS="3",PYTHONIOENCODING="utf-8",PYTHONDONTWRITEBYTECODE="1")
    opener = request.build_opener(request.ProxyHandler({}))
    proc = None
    logfile = None
    base = token = ""
    proof = {"test_run":str(run),"partial_checks":[]}

    def call(path, method="GET", body=None, *, auth=True, binary=False):
        req = request.Request(base+path,method=method,data=None if body is None else json.dumps(body).encode(),
            headers=({"X-PianForge-Desktop":token} if auth else {}) | ({"Content-Type":"application/json"} if body is not None else {}))
        with opener.open(req,timeout=30) as response:
            return response.read() if binary else json.loads(response.read())

    def wait(fn, timeout=240):
        end = time.monotonic()+timeout
        while time.monotonic()<end:
            if proc.poll() is not None:
                raise RuntimeError("App service stopped: "+str(proc.returncode))
            value = fn()
            if value:
                return value
            time.sleep(.65)
        raise TimeoutError("Timed out; check isolated service logs")

    def assert_rejected(path, method="GET", body=None, *, auth=True):
        try:
            call(path,method,body,auth=auth)
        except error.HTTPError as exc:
            assert 400 <= exc.code < 500, exc.code
            return exc.code
        raise AssertionError("Invalid or unauthorized request was accepted")

    def start(phase):
        nonlocal proc, logfile, base, token
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0)); port=sock.getsockname()[1]
        token=secrets.token_hex(32)
        base=f"http://127.0.0.1:{port}"
        env.update(PIANFORGE_PORT=str(port),PIANFORGE_DESKTOP_TOKEN=token)
        logfile=(run/f"server-{phase}.log").open("wb")
        proc=subprocess.Popen([str(py),"-u","server.py"],cwd=app,env=env,stdout=logfile,stderr=subprocess.STDOUT,
                               creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        def healthy():
            try:return call("/api/health")
            except (OSError,error.URLError):return None
        return wait(healthy,120)

    def stop():
        nonlocal proc, logfile
        if proc is not None:
            if proc.poll() is None:
                if os.name=="nt":
                    subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                else: proc.terminate()
                proc.wait(timeout=15)
            proc=None
        if logfile:
            logfile.close();logfile=None

    def prepare_info(tid):
        item=next(x for x in call("/api/workshop/templates?ids="+tid)["items"] if x["id"]==tid)
        assert item["status"]!="failed", item.get("error")
        return item if item["status"]=="ready" else None

    def output_file(url):
        prefix="/workshop_media/"
        assert url.startswith(prefix)
        return run/"internal/workshop"/url[len(prefix):]

    try:
        health=start("initial")
        assert health["ok"], health
        storage="/api/workshop/storage"
        initial=call(storage)
        assert health["version"]=="0.3.2", health
        assert Path(initial["template_dir"])==old_assets and not initial["output_dir"]
        assert assert_rejected(storage,auth=False)==403
        proof["partial_checks"].append("new API available; unauthenticated 403; defaults correct")
        ff=health["ffmpeg"]
        for name,color in (("旧模板","0x324739"),("新模板","0x403931")):
            src=inputs/(name+".mp4")
            subprocess.run([ff,"-hide_banner","-v","error","-y","-f","lavfi","-i",f"color=c={color}:s=180x320:r=12:d=1",
                "-vf","drawbox=x=48:y=95:w=84:h=50:color=yellow:t=fill:enable='gte(t,0.4)'","-t","1","-c:v","libx264","-pix_fmt","yuv420p","-an",str(src)],check=True,env=env)
        for name,color in (("浅蓝背景","(65,110,205)"),("暖橙背景","(220,140,76)")):
            subprocess.run([str(py),"-c",f"from PIL import Image;import sys;Image.new('RGB',(180,320),{color}).save(sys.argv[1])",str(inputs/(name+".png"))],check=True,env=env)
        old=call("/api/workshop/templates/import_path","POST",{"path":str(inputs/"旧模板.mp4"),"auto_prepare":True})["added_ids"][0]
        changed=call(storage,"PUT",{"template_dir":str(custom),"output_dir":str(auto)})
        assert Path(changed["template_dir"])==custom and Path(changed["output_dir"])==auto
        assert_rejected(storage,"PUT",{"template_dir":"relative/path"})
        assert Path(call(storage)["template_dir"])==custom
        new=call("/api/workshop/templates/import_path","POST",{"path":str(inputs/"新模板.mp4"),"auto_prepare":True})["added_ids"][0]
        old_meta=wait(lambda:prepare_info(old))
        new_meta=wait(lambda:prepare_info(new))
        assert old_meta["pack_ready"] and new_meta["pack_ready"], (old_meta,new_meta)
        for tid,meta,assets in ((old,old_meta,old_assets/old),(new,new_meta,custom/new)):
            for leaf,key in (("thumb.jpg","thumb_url"),("clean.jpg","clean_url"),("matte.png","matte_url")):
                f=assets/leaf; assert f.is_file() and f.read_bytes()==call(meta[key],binary=True),(f,key)
            assert (assets/"pack"/"pack.json").is_file()
        assert not (old_assets/new).exists() and not (custom/old).exists()
        assert_rejected(f"/workshop_media/templates/{new}/_result.json")
        print("Old and new real template packs + guarded previews OK",flush=True)
        proof["partial_checks"].append("old and new real packs; old folder preserved; protected external preview whitelist")

        for name in ("浅蓝背景","暖橙背景"):
            call("/api/workshop/backgrounds/import_path","POST",{"path":str(inputs/(name+".png"))})
        bgs=[x["id"] for x in call("/api/workshop/backgrounds")["items"] if x["name"] in ("浅蓝背景","暖橙背景")]
        assert len(bgs)==2
        jid=call("/api/workshop/generate","POST",{"template_ids":[new],"background_ids":bgs,"motion":0})["job_id"]
        # A queued job keeps its chosen export location even when preference changes.
        reset=call(storage,"PUT",{"output_dir":""})
        assert not reset["output_dir"]
        def generated():
            j=call("/api/workshop/jobs/"+jid)
            if any(x["status"]=="failed" for x in j["items"]):
                raise RuntimeError(str(j))
            if any(x.get("export_status")=="failed" for x in j["items"]):
                raise RuntimeError(str(j))
            return j if all(x["status"]=="done" and x.get("export_status")=="completed" for x in j["items"]) else None
        j=wait(generated,240)
        items=j["items"]
        assert len(items)==2
        originals={}
        for item in items:
            original=output_file(item["output_url"])
            exported=Path(item["export_path"])
            assert original.is_file() and exported.parent==auto and exported.is_file()
            assert original.read_bytes()==exported.read_bytes()==call(item["output_url"],binary=True)
            originals[item["idx"]]=sha(original)
        print("Two actual generated clips saved to snapshotted default folder",flush=True)
        proof["partial_checks"].append("two automatic output copies matched internal originals after changing default")
        # Simulate an older file with same suggested name; never replace it.
        marker=batch/items[0]["download_name"]
        marker.write_bytes(b"existing-user-file-must-remain")
        chosen=[{"job_id":jid,"idx":item["idx"]} for item in items]
        exports="/api/workshop/exports"
        created=call(exports,"POST",{"items":chosen,"directory":str(batch)})
        export_id=created["id"]
        def copied():
            job=call(exports+"/"+export_id)
            return job if job["status"] in ("completed","failed","cancelled","partial") else None
        exported=wait(copied,90)
        assert exported["done"]==2 and exported["failed"]==0,exported
        for item in exported["items"]:
            p=Path(exported["directory"])/item["output_name"]
            assert p.parent==batch and p.is_file() and sha(p)==originals[item["idx"]]
        assert marker.read_bytes()==b"existing-user-file-must-remain"
        assert len(list(batch.glob("*.mp4")))==3
        for item in items:assert sha(output_file(item["output_url"]))==originals[item["idx"]]
        print("Batch selected 2/2, duplicate filename left unchanged; both bytes match",flush=True)
        proof["partial_checks"].append("batch both exported intact; collision sentinel preserved")

        stop(); health2=start("restarted")
        assert health2["ok"]
        persisted=call(storage)
        assert Path(persisted["template_dir"])==custom and not persisted["output_dir"]
        assert wait(lambda:prepare_info(old))["pack_ready"] and wait(lambda:prepare_info(new))["pack_ready"]
        assert len(call("/api/workshop/outputs")["items"])==2
        call(storage,"PUT",{"template_dir":""})
        assert Path(call(storage)["template_dir"])==old_assets
        assert call(new_meta["thumb_url"],binary=True)==(custom/new/"thumb.jpg").read_bytes()
        proof.update(ok=True,storage_before=initial,storage_persisted=persisted,
                     old_template=old,new_template=new,generated_items=2,auto_copies=[str(i["export_path"]) for i in items],
                     batch=exported,original_hashes=originals,collision_preserved=True,unauthorized=403)
        print("Storage persistence + old/new material compatibility verified",flush=True)
    except BaseException as exc:
        proof.update(ok=False,error=repr(exc))
        raise
    finally:
        stop()
        (run/"proof.json").write_text(json.dumps(proof,ensure_ascii=False,indent=2),encoding="utf-8")
        print("PROOF",run/"proof.json",flush=True)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--target",type=Path,required=True)
    main(ap.parse_args().target)
