"""Purge security tests run in an isolated interpreter, never user's workshop."""
import os
from pathlib import Path
import subprocess
import sys
import textwrap

ROOT=Path(__file__).resolve().parents[1]

def isolated(tmp_path, code):
    env={k:v for k,v in os.environ.items()
         if not any(t in k.upper() for t in ("API_KEY","SECRET","TOKEN","PASSWORD"))}
    env.update(PIANFORGE_DESKTOP="1",PIANFORGE_DESKTOP_TOKEN="d"*64,
               PIANFORGE_MCP_TOKEN="m"*64,PIANFORGE_PORT="8765",
               PIANFORGE_DATA=str(tmp_path/"projects"),
               PIANFORGE_WORKSHOP=str(tmp_path/"workshop"),
               PIANFORGE_NO_SEED="1",PIANFORGE_SEED_BACKGROUNDS="0",
               PIANFORGE_AUTO_PREPARE_DEMO="0",PYTHONDONTWRITEBYTECODE="1",
               PF_PURGE_TEST_ROOT=str(tmp_path))
    p=subprocess.run([sys.executable,"-B","-c",textwrap.dedent(code)],cwd=ROOT,
                     env=env,capture_output=True,text=True,encoding="utf8",errors="replace",timeout=40)
    assert p.returncode==0,p.stdout+"\n"+p.stderr


def test_mcp_never_authorizes_desktop_permanent_delete(tmp_path):
    isolated(tmp_path,'''
        from fastapi.testclient import TestClient
        from server import app
        from scripts.mcp_server import TOOLS,valid_args,Protocol,MODERN,PREFIX
        from pathlib import Path
        c=TestClient(app,base_url="http://127.0.0.1:8765")
        desktop={"X-PianForge-Desktop":"d"*64}
        mcp={"X-PianForge-MCP":"m"*64}
        assert c.post("/api/mcp/control",json={"enabled":True},headers=desktop).status_code==200
        routes={r.path for r in app.routes}
        for path in ("/api/workshop/trash/purge-preview","/api/workshop/trash/purge"):
            assert path in routes
            assert c.post(path,json={"confirm":True},headers=mcp).status_code==403
            assert c.post(path,json={"confirm":True}).status_code==403
        assert not any("purge" in t["name"] or "delete" in t["name"] for t in TOOLS)
        for name in ("purge","purge_preview","trash_purge","/api/workshop/trash/purge"):
            assert not valid_args(name,{})
            assert c.post("/api/mcp/tool",json={"name":name,"arguments":{}},headers=mcp).status_code==400
            response=Protocol(Path.cwd()).handle({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{
                "_meta":{PREFIX+"protocolVersion":MODERN,PREFIX+"clientCapabilities":{}},"name":name,"arguments":{}}})
            assert response["error"]["code"]==-32602
    ''')


def test_owned_output_purge_protects_external_hardlinked_and_stale(tmp_path):
    isolated(tmp_path,'''
        import os,json
        from pathlib import Path
        from fastapi.testclient import TestClient
        from server import app
        from engine import workshop_api as api
        root=Path(os.environ["PF_PURGE_TEST_ROOT"])
        s=api.service
        user=root/"user-original.mp4";user.write_bytes(b"original"*300)
        exported=root/"exported.mp4";exported.write_bytes(b"exported"*300)
        custom=root/"user-custom";custom.mkdir()
        unknown=custom/"family-photo.jpg";unknown.write_bytes(b"personal")
        def job(jid,mode):
            d=s.jobs_dir/jid/"item_001";d.mkdir(parents=True)
            out=d/"output.mp4"
            if mode=="hardlink":os.link(user,out)
            else:out.write_bytes(b"generated"*300)
            poster=d/"poster.jpg";poster.write_bytes(b"poster"*300)
            prefix=f"/workshop_media/jobs/{jid}/item_001/"
            item={"idx":1,"status":"done","template_id":"t_11111111","background_id":"b_11111111",
                  "output_url":prefix+"output.mp4","download_url":prefix+"output.mp4",
                  "poster_url":prefix+"poster.jpg","output_size":out.stat().st_size,
                  "download_name":"clip.mp4","export_status":"completed","export_path":str(exported)}
            rec={"id":jid,"title":jid,"status":"done","items":[item],"created_at":1,"updated_at":1}
            s.jobs.append(rec);s._save_jobs()
            (d.parent/"job.json").write_text(json.dumps(rec),encoding="utf8")
            return out,{"kind":"output","job_id":jid,"idx":1}
        normal,a=job("j_11111111","normal")
        linked,b=job("j_22222222","hardlink")
        changed,c_ref=job("j_33333333","normal")
        c=TestClient(app,base_url="http://127.0.0.1:8765")
        h={"X-PianForge-Desktop":"d"*64}
        def post(path,payload):
            return c.post("/api/workshop/trash/"+path,json=payload,headers=h)
        assert c.post("/api/workshop/trash",json={"items":[a,b,c_ref]},headers=h).json()["done"]==3
        def preview(ref):
            r=post("purge-preview",{"items":[ref],"all":False})
            assert r.status_code==200,r.text
            return r.json()
        def purge(p,confirm=True):
            return post("purge",{"items":p["items"],"preview_token":p["preview_token"],"confirm":confirm})
        p=preview(a)
        assert normal.is_file()
        bad=purge(p,False)
        assert bad.status_code>=400 or not bad.json().get("removed")
        assert normal.is_file()
        p=preview(a)
        res=purge(p)
        assert res.status_code==200,res.text
        assert not normal.exists(),res.text
        assert res.json()["released_bytes"]>0
        assert exported.read_bytes()==b"exported"*300
        # A hard link to a user file is never treated as reclaimable storage.
        p=preview(b)
        res=purge(p)
        assert linked.exists() and user.read_bytes()==b"original"*300
        assert res.status_code>=400 or res.json()["released_bytes"]<=len(b"poster"*300)
        # A new file version after explicit preview must not be deleted.
        p=preview(c_ref)
        changed.write_bytes(b"new-user-content")
        res=purge(p)
        assert changed.read_bytes()==b"new-user-content"
        assert res.status_code>=400 or not res.json().get("removed")
        assert unknown.read_bytes()==b"personal"
    ''')


def test_custom_template_unknown_children_source_and_linked_directory_preserved(tmp_path):
    isolated(tmp_path,'''
        import json,os,subprocess
        from pathlib import Path
        from fastapi.testclient import TestClient
        from server import app
        from engine import workshop_api as api
        root=Path(os.environ["PF_PURGE_TEST_ROOT"]);s=api.service
        user=root/"original.mp4";user.write_bytes(b"original movie"*500)
        parent=root/"custom";parent.mkdir()
        tid="t_12345678";folder=parent/tid;folder.mkdir()
        (folder/".pianforge-template").write_text(tid,encoding="ascii")
        unknown=folder/"family-photo.jpg";unknown.write_bytes(b"irreplaceable")
        outside=root/"outside";outside.mkdir()
        sentinel=outside/"clean.jpg";sentinel.write_bytes(b"private photo")
        linked=folder/"pack"
        if os.name=="nt":
            r=subprocess.run(["cmd.exe","/c","mklink","/J",str(linked),str(outside)],capture_output=True)
            assert r.returncode==0,"fixture must really create NTFS junction"
        else:
            linked.symlink_to(outside,target_is_directory=True)
        (folder/"clean.jpg").write_bytes(b"clean cached")
        (folder/"thumb.jpg").write_bytes(b"thumb cached")
        (folder/"matte.png").write_bytes(b"matte cached")
        (folder/"matte_meta.json").write_text(json.dumps({
            "source_video":str(user),"prepared_at":1,
            "clean_file":"clean.jpg","thumb_file":"thumb.jpg","matte_file":"matte.png"
        }),encoding="utf8")
        s.templates=[{"id":tid,"name":"custom","source_path":str(user),"status":"ready",
                      "asset_custom":True,"asset_dir":str(folder),"prepared_at":1}]
        s._save_templates()
        c=TestClient(app,base_url="http://127.0.0.1:8765")
        h={"X-PianForge-Desktop":"d"*64}
        ref={"kind":"template","id":tid}
        assert c.post("/api/workshop/trash",json={"items":[ref]},headers=h).json()["done"]==1
        p=c.post("/api/workshop/trash/purge-preview",json={"items":[ref],"all":False},headers=h)
        assert p.status_code==200,p.text
        p=p.json()
        r=c.post("/api/workshop/trash/purge",json={"items":p["items"],"preview_token":p["preview_token"],"confirm":True},headers=h)
        assert user.read_bytes()==b"original movie"*500
        assert unknown.read_bytes()==b"irreplaceable"
        assert sentinel.read_bytes()==b"private photo"
        assert linked.is_dir()
    ''')


def test_shared_background_and_restored_snapshot_protected(tmp_path):
    isolated(tmp_path,'''
        import os
        from pathlib import Path
        from fastapi.testclient import TestClient
        from server import app
        from engine import workshop_api as api
        s=api.service
        a="b_11111111";b="b_22222222";c_id="b_33333333"
        shared=s.bg_files/(a+".jpg");shared.write_bytes(b"shared background"*100)
        restored=s.bg_files/(c_id+".jpg");restored.write_bytes(b"keep this image"*100)
        s.backgrounds=[{"id":a,"name":"first","path":str(shared),"kind":"image","builtin":False},
                       {"id":b,"name":"second","path":str(shared),"kind":"image","builtin":False},
                       {"id":c_id,"name":"restorable","path":str(restored),"kind":"image","builtin":False}]
        s._save_backgrounds()
        c=TestClient(app,base_url="http://127.0.0.1:8765")
        h={"X-PianForge-Desktop":"d"*64}
        def ref(i):return {"kind":"background","id":i}
        def post(path,data):return c.post("/api/workshop/trash"+path,json=data,headers=h)
        def preview(ref):
            r=post("/purge-preview",{"items":[ref],"all":False})
            assert r.status_code==200,r.text
            return r.json()
        def execute(p):
            return post("/purge",{"items":p["items"],"preview_token":p["preview_token"],"confirm":True})
        assert post("",{"items":[ref(a),ref(c_id)]}).json()["done"]==2
        execute(preview(ref(a)))
        assert shared.read_bytes()==b"shared background"*100
        assert any(i["id"]==b for i in s.backgrounds_view())
        p=preview(ref(c_id))
        assert post("/restore",{"items":[ref(c_id)]}).json()["done"]==1
        r=execute(p)
        assert restored.read_bytes()==b"keep this image"*100
        assert any(i["id"]==c_id for i in s.backgrounds_view())
        assert r.status_code>=400 or not r.json().get("removed")
    ''')
