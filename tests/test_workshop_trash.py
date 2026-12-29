from pathlib import Path
import pytest
from fastapi import HTTPException
from engine import workshop_api as api

T="t_11111111"
B="b_11111111"
J="j_11111111"
def ref(kind,id):
    return {"kind":kind,"id":id}
O={"kind":"output","job_id":J,"idx":1}

@pytest.fixture
def service(tmp_path):
    s=api.WorkshopService(tmp_path/"workshop",seed=False)
    source=tmp_path/"source.mp4"; source.write_bytes(b"source")
    bg=s.bg_files/"b.jpg"; bg.write_bytes(b"background")
    d=s.jobs_dir/J/"item_001"; d.mkdir(parents=True)
    (d/"output.mp4").write_bytes(b"output")
    external=tmp_path/"external"; external.mkdir()
    (external/"asset.bin").write_bytes(b"asset")
    s.templates=[dict(id=T, name="Template", status="ready",source_path=str(source),asset_custom=True,asset_dir=str(external))]
    s.backgrounds=[dict(id=B,name="Background",path=str(bg)),dict(id="b_22222222",name="Builtin",path=str(bg),builtin=True)]
    s.jobs=[dict(id=J,title="Job",created_at=1,status="done",items=[dict(idx=1,status="done",template_id=T,background_id=B,download_name="clip.mp4",export_status="not_requested")])]
    s._save_templates(); s._save_backgrounds(); s._save_jobs()
    yield s
    s.gen_pool.shutdown(); s.prep_pool.shutdown(); s.export_manager.shutdown()

def snapshot(root):
    return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob("*") if p.is_file() and p.name!="trash.json"}

def test_soft_delete_restore_restart(service):
    s=service; base=snapshot(s.root.parent)
    assert s.trash_change([ref("template",T),ref("background",B),O])["done"]==3
    assert not s.templates_view()
    assert [b["id"] for b in s.backgrounds_view()]==["b_22222222"]
    assert not s.outputs_view()
    assert not s.job_view(J)["items"]
    assert snapshot(s.root.parent)==base
    assert s.trash_view()["space_freed_bytes"]==0
    s2=api.WorkshopService(s.root,seed=False)
    try:
        assert s2.trash_view()["total"]==3
        assert s2.trash_change([ref("template",T),ref("background",B),O],restore=True)["done"]==3
        assert s2._find_template(T)
        assert s2.outputs_view()[0]["idx"]==1
        assert snapshot(s.root.parent)==base
    finally:
        s2.gen_pool.shutdown();s2.prep_pool.shutdown();s2.export_manager.shutdown()

def test_guards_partial_and_duplicate(service):
    s=service
    s._prep_running.add(T)
    s._gen_running.add((J,1))
    r=s.trash_change([ref("template",T),O,ref("job",J),ref("background","b_22222222"),ref("job","../x")])
    assert r["failed"]==5 and r["done"]==0
    s._prep_running.clear();s._gen_running.clear()
    s.jobs[0]["items"][0]["status"]="pending"
    assert s.trash_change([ref("template",T),ref("background",B)])["failed"]==2
    s.jobs[0]["items"][0]["status"]="done"
    assert s.trash_change([O,O])["done"]==2
    assert s.trash_view()["total"]==1
    with pytest.raises(HTTPException): s._resolve_done_output(J,1)
    assert s.trash_change([ref("job",J)])["done"]==1
    assert not s.jobs_view()
    assert s.trash_change([O],restore=True)["failed"]==1
    assert s.trash_change([ref("job",J)],restore=True)["done"]==1
    assert not s.outputs_view()
    assert s.trash_change([O],restore=True)["done"]==1
    assert s.outputs_view()

def test_legacy_delete_preserves_bytes(service):
    s=service; base=snapshot(s.root.parent)
    s.delete_template(T); s.delete_background(B); s.delete_job(J)
    assert snapshot(s.root.parent)==base
    assert not s.jobs_view()
    assert s.trash_view()["total"]==3

def test_trash_failed_write_not_visible(service,monkeypatch):
    s=service
    def broken(*a,**k): raise OSError("disk")
    monkeypatch.setattr(api,"_atomic_write",broken)
    assert s.trash_change([O])["failed"]==1
    assert s.outputs_view()
    assert s.trash_view()["total"]==0


def test_export_busy_and_retry_guard(service, monkeypatch):
    s=service
    s._export_jobs["fake"]={J}
    monkeypatch.setattr(s,"export_get",lambda eid: {"status":"running"})
    assert s.trash_change([O,ref("job",J)])["failed"]==2
    monkeypatch.setattr(s,"export_get",lambda eid: {"status":"failed","directory":str(s.root.parent),"items":[dict(job_id=J,idx=1,status="failed")]})
    assert s.trash_change([O])["done"]==1
    with pytest.raises(HTTPException): s.export_retry("fake")

def test_desktop_routes_and_active_use(service, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    monkeypatch.setattr(api,"service",service)
    monkeypatch.setenv("PIANFORGE_DESKTOP","1")
    monkeypatch.setenv("PIANFORGE_DESKTOP_TOKEN","test-only")
    monkeypatch.setenv("PIANFORGE_PORT","8765")
    app=FastAPI()
    app.include_router(api.router)
    client=TestClient(app,base_url="http://127.0.0.1:8765")
    assert client.get("/api/workshop/trash").status_code==403
    headers={"X-PianForge-Desktop":"test-only"}
    response=client.post("/api/workshop/trash",json={"items":[ref("template",T)]},headers=headers)
    assert response.status_code==200 and response.json()["done"]==1
    assert client.get("/api/workshop/outputs").json()["items"]
    assert client.get("/api/workshop/trash",headers=headers).json()["total"]==1
    with pytest.raises(HTTPException): service.enqueue_prepare(T)
    with pytest.raises(HTTPException): service.create_job([T],[B])
    assert client.post("/api/workshop/trash/restore",json={"items":[ref("template",T)]},headers=headers).json()["done"]==1
