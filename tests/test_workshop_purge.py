import os
import json
from pathlib import Path
import pytest
from fastapi import HTTPException
from engine import workshop_api as api

J="j_11111111"; T="t_11111111"; B="b_11111111"
O={"kind":"output","job_id":J,"idx":1}
TR={"kind":"template","id":T}; BR={"kind":"background","id":B}
JR={"kind":"job","id":J}

@pytest.fixture
def svc(tmp_path):
    s=api.WorkshopService(tmp_path/"workshop",seed=False)
    source=tmp_path/"original.mp4"; source.write_bytes(b"source")
    external=tmp_path/"exported.mp4"; external.write_bytes(b"export")
    bg=s.bg_files/(B+".jpg"); bg.write_bytes(b"background")
    (s.bg_thumbs/(B+".jpg")).write_bytes(b"thumb")
    d=s.jobs_dir/J/"item_001"; d.mkdir(parents=True)
    (d/"output.mp4").write_bytes(b"output")
    (d/"poster.jpg").write_bytes(b"poster")
    (d/"user_notes.txt").write_bytes(b"keep")
    tdir=s.templates_dir/T; tdir.mkdir()
    for n in ("clean.jpg","thumb.jpg","matte.png"):
        (tdir/n).write_bytes(b"image")
    (tdir/"matte_meta.json").write_text(json.dumps(dict(source_video=str(source),clean_file="clean.jpg",thumb_file="thumb.jpg",matte_file="matte.png")),encoding="utf-8")
    s.templates=[dict(id=T,name="Template",status="ready",source_path=str(source),asset_custom=False,asset_dir=str(tdir),prepared_at=1)]
    s.backgrounds=[dict(id=B,name="Background",path=str(bg),thumb=f"backgrounds/thumbs/{B}.jpg")]
    s.jobs=[dict(id=J,title="Job",created_at=1,status="done",items=[dict(idx=1,status="done",template_id=T,background_id=B,download_name="clip.mp4",export_status="completed",export_path=str(external),output_url=f"/workshop_media/jobs/{J}/item_001/output.mp4",poster_url=f"/workshop_media/jobs/{J}/item_001/poster.jpg")])]
    s._save_templates();s._save_backgrounds();s._save_jobs()
    yield s
    s.gen_pool.shutdown();s.prep_pool.shutdown();s.export_manager.shutdown()

def preview(s,refs):
    return s.purge_preview(refs)
def execute(s,p):
    return s.purge(p["items"],p["preview_token"],confirm=True)
def output(s):
    return s.jobs_dir/J/"item_001"/"output.mp4"

def test_actual_purge_safe_files(svc):
    s=svc
    assert s.trash_change([TR,BR,O])["done"]==3
    p=preview(s,[TR,BR,O])
    assert p["count"]==3 and p["estimated_bytes"]>0
    r=execute(s,p)
    assert len(r["removed"])==3 and not r["failed"] and r["released_bytes"]==p["estimated_bytes"]
    assert not output(s).exists() and not output(s).with_name("poster.jpg").exists()
    assert output(s).with_name("user_notes.txt").exists()
    assert (s.root.parent/"original.mp4").exists() and (s.root.parent/"exported.mp4").exists()
    assert not (s.bg_files/(B+".jpg")).exists()
    assert s.trash_view()["total"]==0 and s.trash_change([O],restore=True)["failed"]==1

def test_preview_snapshot_and_changed_identity(svc):
    s=svc
    s.trash_change([O])
    p=s.purge_preview([],all=True)
    s.trash_change([BR])
    output(s).write_bytes(b"changed")
    with pytest.raises(HTTPException): execute(s,p)
    assert output(s).read_bytes()==b"changed"
    p=s.purge_preview([],all=True)
    s.trash_change([BR],restore=True)
    with pytest.raises(HTTPException): execute(s,p)
    assert output(s).exists()

def test_shared_path_and_link_retained(svc):
    s=svc
    s.templates.append(dict(id="t_22222222",source_path=str(output(s)),name="shared"))
    poster=output(s).with_name("poster.jpg")
    linked=s.root.parent/"hardlinked.jpg"
    os.link(poster,linked)
    s.trash_change([O]);p=preview(s,[O])
    assert p["estimated_bytes"]==0 and p["protected"]==1
    r=execute(s,p)
    assert len(r["removed"])==1 and r["retained"]
    assert output(s).exists() and poster.exists() and linked.exists()

def test_partial_failure_persisted_retry(svc,monkeypatch):
    s=svc;s.trash_change([O]);p=preview(s,[O])
    real=s._purge_unlink
    def fail(path,info):
        if path.name=="poster.jpg": raise PermissionError("locked")
        return real(path,info)
    monkeypatch.setattr(s,"_purge_unlink",fail)
    r=execute(s,p)
    assert r["failed"] and not output(s).exists()
    assert s.trash_change([O],restore=True)["failed"]==1
    s2=api.WorkshopService(s.root,seed=False)
    try:
        assert s2.trash_view()["items"][0]["purging"]
        p2=preview(s2,[O]);r2=execute(s2,p2)
        assert len(r2["removed"])==1 and r2["released_bytes"]==len(b"poster")
        assert s2.trash_view()["total"]==0
    finally:
        s2.gen_pool.shutdown();s2.prep_pool.shutdown();s2.export_manager.shutdown()

def test_explicit_confirmation_and_desktop(svc,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    monkeypatch.setattr(api,"service",svc)
    monkeypatch.setenv("PIANFORGE_DESKTOP","1")
    monkeypatch.setenv("PIANFORGE_DESKTOP_TOKEN","test-only")
    monkeypatch.setenv("PIANFORGE_PORT","8765")
    app=FastAPI();app.include_router(api.router)
    c=TestClient(app,base_url="http://127.0.0.1:8765")
    svc.trash_change([O])
    assert c.post("/api/workshop/trash/purge-preview",json={"all":True}).status_code==403
    h={"X-PianForge-Desktop":"test-only"}
    p=c.post("/api/workshop/trash/purge-preview",json={"all":True},headers=h).json()
    assert p["count"]==1
    for bad in [False,"true"]:
        assert c.post("/api/workshop/trash/purge",json={"items":p["items"],"preview_token":p["preview_token"],"confirm":bad},headers=h).status_code>=400
    assert output(svc).exists()


def test_self_original_alias_is_never_deleted(svc):
    s=svc;t=s.templates[0];tdir=Path(t["asset_dir"])
    original=tdir/"clean.jpg"
    t["source_path"]=str(original)
    (tdir/"matte_meta.json").write_text(json.dumps(dict(source_video=str(original),clean_file="clean.jpg",thumb_file="thumb.jpg",matte_file="matte.png")),encoding="utf-8")
    s.trash_change([TR]);p=preview(s,[TR]);r=execute(s,p)
    assert r["removed"]==[TR]
    assert original.read_bytes()==b"image"
    assert not (tdir/"thumb.jpg").exists()

def test_custom_generated_pack_keeps_unknown_and_source(svc):
    s=svc;t=s.templates[0]
    tdir=s.root.parent/"custom"/T;tdir.mkdir(parents=True)
    (tdir/".pianforge-template").write_text(T,encoding="ascii")
    t.update(asset_dir=str(tdir),asset_custom=True)
    for name in ("thumb.jpg","matte.png","clean.jpg"):
        (tdir/name).write_bytes(b"generated")
    (tdir/"matte_meta.json").write_text(json.dumps(dict(source_video=t["source_path"],clean_file="clean.jpg",thumb_file="thumb.jpg",matte_file="matte.png")),encoding="utf-8")
    pack=tdir/"pack";pack.mkdir()
    (pack/"foreground.mkv").write_bytes(b"p"*2048)
    (pack/"pack.json").write_text(json.dumps(dict(source_video=t["source_path"],foreground="foreground.mkv",frames=12)),encoding="utf-8")
    (pack/"my_notes.txt").write_bytes(b"keep")
    (tdir/"custom.jpg").write_bytes(b"keep")
    s.trash_change([TR]);p=preview(s,[TR]);r=execute(s,p)
    assert r["removed"]==[TR] and r["released_bytes"]>2048
    assert not (pack/"foreground.mkv").exists() and not (pack/"pack.json").exists()
    assert (pack/"my_notes.txt").exists() and (tdir/"custom.jpg").exists()
    assert (tdir/".pianforge-template").exists() and Path(t["source_path"]).exists()

def test_new_upload_provenance_legacy_ambiguous_preserved(svc):
    s=svc
    src=s.uploads_dir/"t_abcdef12.mp4";src.write_bytes(b"u"*1024)
    rec=s.register_uploaded_template(src,"upload.mp4",managed_upload=True)
    old=s.uploads_dir/"t_abcdef13.mp4";old.write_bytes(b"legacy")
    old_rec=s.register_uploaded_template(old,"legacy.mp4")
    refs=[dict(kind="template",id=rec["id"]),dict(kind="template",id=old_rec["id"])]
    s.trash_change(refs);r=execute(s,preview(s,refs))
    assert len(r["removed"])==2
    assert not src.exists() and old.read_bytes()==b"legacy"

def test_whole_job_parent_snapshot_and_new_trash(svc):
    s=svc
    s.trash_change([O,JR])
    p=s.purge_preview([],all=True)
    assert p["items"]==[JR]
    s.trash_change([BR])
    r=execute(s,p)
    assert r["removed"]==[JR]
    assert not output(s).exists() and (s.bg_files/(B+".jpg")).exists()
    assert s.trash_view()["total"]==1


def test_missing_output_and_one_use_token(svc):
    s=svc
    output(s).unlink()
    s.trash_change([O])
    p=preview(s,[O])
    r=execute(s,p)
    assert r["released_bytes"]==len(b"poster") and r["removed"]==[O]
    with pytest.raises(HTTPException): execute(s,p)

def test_active_after_preview_blocks_before_unlink(svc):
    s=svc;s.trash_change([O]);p=preview(s,[O])
    s._gen_running.add((J,1))
    with pytest.raises(HTTPException): execute(s,p)
    assert output(s).read_bytes()==b"output"
    s._gen_running.clear()
