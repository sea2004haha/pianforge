"""Workshop custom storage/export: always execute under isolated test directories."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from engine import workshop_api as ws


def _new(root):
    return ws.WorkshopService(root, seed=False)


def _close(svc):
    svc.prep_pool.shutdown(wait=True, cancel_futures=True)
    svc.gen_pool.shutdown(wait=True, cancel_futures=True)
    manager = getattr(svc, "export_manager", None)
    if manager:
        manager.shutdown(wait=True)


def _template(svc, source):
    source.write_bytes(b"fake-video" * 100)
    return svc.import_templates_path(str(source), auto_prepare=False)["added_ids"][0]


def _result(svc, jid="j_1234abcd", idx=1, status="done"):
    p=svc.jobs_dir / jid / f"item_{idx:03}" / "output.mp4"
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_bytes(b"private-app-output" * 100)
    svc.jobs.append({"id":jid,"title":"测试任务","created_at":time.time(),"status":"done",
                     "items":[{"idx":idx,"status":status,"template_name":"模板","background_name":"背景",
                               "download_name":"测试输出.mp4","output_url":"/untrusted/override.mp4"}]})
    return p


def test_destination_rejects_invalid_paths_and_leaves_no_probe(tmp_path, monkeypatch):
    from engine.workshop_paths import validate_destination
    d=tmp_path/"用户目录"
    d.mkdir()
    assert validate_destination(d)==d.resolve()
    assert list(d.iterdir())==[]
    for invalid in ("", "relative/path", str(tmp_path/"missing"), str(tmp_path/"file")):
        if invalid.endswith("file"):
            Path(invalid).write_bytes(b"x")
        with pytest.raises(ValueError):
            validate_destination(invalid)
    from collections import namedtuple
    usage=namedtuple("usage","total used free")
    monkeypatch.setattr("engine.workshop_paths.shutil.disk_usage", lambda _p: usage(100,90,10))
    with pytest.raises(ValueError,match="空间"):
        validate_destination(d,required_bytes=11)


def test_selected_folder_persists_and_does_not_relocate_old_assets(tmp_path):
    root=tmp_path/"workshop"
    custom=tmp_path/"外置模板"
    out=tmp_path/"外置成片"
    custom.mkdir();out.mkdir()
    svc=_new(root)
    try:
        old=_template(svc,tmp_path/"old.mp4")
        rec=svc._find_template(old)
        # Emulate an old v0.3.1 record without stored asset_dir.
        rec.pop("asset_dir",None);rec.pop("asset_custom",None);svc._save_templates()
        old_dir=root/"templates"/old
        (old_dir/"keep.txt").write_text("old",encoding="utf8")
        assert svc.storage_view()["template_dir"]==str((root/"templates").resolve())
        assert svc.storage_view()["output_dir"]==""
        cfg=svc.update_storage({"template_dir":str(custom)})
        assert cfg["template_custom"] is True and not cfg["output_custom"]
        new=_template(svc,tmp_path/"new.mp4")
        new_dir=custom/new
        assert Path(svc._find_template(new)["asset_dir"])==new_dir
        assert new_dir.is_dir()
        (new_dir/"keep.txt").write_text("external",encoding="utf8")
        cfg=svc.update_storage({"output_dir":str(out)})
        assert cfg["template_dir"]==str(custom) and cfg["output_dir"]==str(out)
        # Failed partial update changes neither saved value.
        with pytest.raises(HTTPException):
            svc.update_storage({"template_dir":str(custom),"output_dir":str(root/"jobs"/"missing")})
        assert svc.storage_view()["output_dir"]==str(out)
    finally:
        _close(svc)
    svc=_new(root)
    try:
        assert svc.storage_view()["template_dir"]==str(custom)
        assert svc.storage_view()["output_dir"]==str(out)
        assert Path(svc._find_template(new)["asset_dir"])==new_dir
        svc.update_storage({"template_dir":None})
        assert svc.storage_view()["template_custom"] is False
        assert svc.storage_view()["output_custom"]
        assert (old_dir/"keep.txt").read_text()=="old"
        assert (new_dir/"keep.txt").read_text()=="external"
        # Record deletion must not remove externally selected material.
        deleted=svc.delete_template(new)
        assert deleted["external_assets_preserved"] is True
        assert (new_dir/"keep.txt").read_text()=="external"
    finally:
        _close(svc)


def test_storage_route_privacy_legacy_preview_and_whitelisted_external_assets(tmp_path,monkeypatch):
    import server
    root=tmp_path/"route_workshop"
    svc=ws.reset_service_for_tests(root,seed=False)
    ext=tmp_path/"预览外置"
    ext.mkdir()
    old=_template(svc,tmp_path/"legacy.mp4")
    (root/"templates"/old/"thumb.jpg").write_bytes(b"legacy-thumb")
    svc.update_storage({"template_dir":str(ext)})
    new=_template(svc,tmp_path/"selected.mp4")
    (ext/new/"thumb.jpg").write_bytes(b"external-thumb")
    (ext/new/"secret.txt").write_bytes(b"private contents")
    # Browser/source mode does not have authority to redirect or export.
    monkeypatch.delenv("PIANFORGE_DESKTOP",raising=False)
    browser=TestClient(server.app)
    assert browser.get(f"/workshop_media/templates/{old}/thumb.jpg").content==b"legacy-thumb"
    assert browser.get("/api/workshop/storage").status_code==403
    assert browser.put("/api/workshop/storage",json={"output_dir":str(ext)}).status_code==403
    assert browser.post("/api/workshop/exports",json={"items":[],"directory":str(ext)}).status_code==403
    monkeypatch.setenv("PIANFORGE_DESKTOP","1")
    monkeypatch.setenv("PIANFORGE_DESKTOP_TOKEN","isolated-test-token")
    monkeypatch.setenv("PIANFORGE_PORT","18765")
    desktop=TestClient(server.app,base_url="http://127.0.0.1:18765")
    headers={"X-PianForge-Desktop":"isolated-test-token"}
    assert desktop.get("/api/workshop/storage").status_code==403
    assert desktop.get("/api/workshop/storage",headers=headers).json()["template_dir"]==str(ext)
    assert desktop.get(f"/workshop_media/templates/{new}/thumb.jpg",headers=headers).content==b"external-thumb"
    assert desktop.get(f"/workshop_media/templates/{new}/secret.txt",headers=headers).status_code==404
    assert desktop.get(f"/workshop_media/templates/t_00000000/thumb.jpg",headers=headers).status_code==404
    assert desktop.put("/api/workshop/storage",headers=headers,json={"template_dir":"relative"}).status_code==400


def test_batch_export_uses_only_verified_done_job_outputs(tmp_path,monkeypatch):
    svc=_new(tmp_path/"workshop")
    output=tmp_path/"批量输出"
    output.mkdir()
    try:
        p=_result(svc)
        monkeypatch.setenv("PIANFORGE_DESKTOP","1")
        with pytest.raises(HTTPException):
            svc.start_export([{"job_id":"j_00000000","idx":1}],str(output))
        record=svc.start_export([{"job_id":"j_1234abcd","idx":1} ],str(output))
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            record=svc.export_manager.get(record["id"])
            if record["status"] in ("completed","failed","cancelled"): break
            time.sleep(.02)
        assert record["status"]=="completed"
        files=list(output.glob("*.mp4"))
        assert len(files)==1 and files[0].read_bytes()==p.read_bytes()
        assert p.is_file() and not list(output.glob("*.part"))
        assert "source" not in record["items"][0]
        svc.jobs[0]["items"][0]["status"]="failed"
        with pytest.raises(HTTPException):
            svc.start_export([{"job_id":"j_1234abcd","idx":1}],str(output))
    finally:
        _close(svc)


def test_generation_snapshots_export_folder_and_copy_failure_preserves_render(tmp_path,monkeypatch):
    from PIL import Image
    class NoWork:
        def submit(self, *args):
            pass
        def shutdown(self,*args,**kwargs):
            pass
    svc=_new(tmp_path/"workshop")
    try:
        first=tmp_path/"目标一";second=tmp_path/"目标二"
        first.mkdir();second.mkdir()
        svc.update_storage({"output_dir":str(first)})
        t=_template(svc,tmp_path/"template.mp4")
        svc._find_template(t)["status"]="ready"
        bg=tmp_path/"bg.png";Image.new("RGB",(32,64),(30,100,160)).save(bg)
        b=svc.add_background_file(bg,copy_into_store=True)
        svc.gen_pool.shutdown()
        svc.gen_pool=NoWork()
        job=svc.create_job([t],[b["id"]])
        jid=job["id"]
        assert job["export_directory"]==str(first)
        assert job["items"][0]["export_status"]=="queued"
        svc.update_storage({"output_dir":str(second)})
        item=svc._find_job(jid)["items"][0]
        item["status"]="done"
        p=svc.jobs_dir/jid/"item_001"/"output.mp4"
        p.parent.mkdir()
        p.write_bytes(b"rendered-data"*100)
        # The preference has changed, but this job must still export to first.
        svc._auto_export(jid,1,job["export_directory"])
        assert item["status"]=="done" and item["export_status"]=="completed"
        assert p.read_bytes()==Path(item["export_path"]).read_bytes()
        assert Path(item["export_path"]).parent==first
        assert not list(second.iterdir())
        # Inject a post-render disk-copy failure without destroying the source.
        def fail(*args,**kwargs):
            raise OSError("磁盘已断开")
        monkeypatch.setattr(ws,"copy_output",fail)
        svc._auto_export(jid,1,str(second))
        assert item["status"]=="done" and item["export_status"]=="failed"
        assert "磁盘已断开" in item["export_error"]
        assert p.is_file()
    finally:
        _close(svc)


def test_unc_and_reparse_destinations_rejected_without_following(tmp_path,monkeypatch):
    from engine.workshop_paths import validate_destination
    import stat
    from types import SimpleNamespace
    with pytest.raises(ValueError):
        validate_destination(r"\\invalid-host\share\folder")
    d=tmp_path/"junction-directory"
    d.mkdir()
    real=Path.lstat
    def fake(self,*args,**kwargs):
        st=real(self,*args,**kwargs)
        if self==d:
            return SimpleNamespace(st_mode=st.st_mode,st_file_attributes=getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0x400))
        return st
    monkeypatch.setattr(Path,"lstat",fake)
    with pytest.raises(ValueError,match="链接或连接点"):
        validate_destination(d)
    assert list(d.iterdir())==[]


def test_missing_recorded_output_is_partial_batch_failure(tmp_path):
    svc=_new(tmp_path/"workshop")
    output=tmp_path/"output";output.mkdir()
    try:
        p1=_result(svc,"j_1234abcd",1)
        p2=_result(svc,"j_2345bcde",1)
        p2.unlink()
        rec=svc.start_export([{"job_id":"j_2345bcde","idx":1},{"job_id":"j_1234abcd","idx":1}],str(output))
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            rec=svc.export_manager.get(rec["id"])
            if rec["status"] in ("completed","failed","cancelled"):break
            time.sleep(.02)
        assert rec["status"]=="failed"
        assert rec["done"]==1 and rec["failed"]==1
        assert len(list(output.glob("*.mp4")))==1
        assert next(output.glob("*.mp4")).read_bytes()==p1.read_bytes()
        assert p1.is_file()
    finally:
        _close(svc)


def test_disconnected_custom_storage_never_silently_falls_back(tmp_path):
    svc=_new(tmp_path/"workshop")
    selected=tmp_path/"external"
    selected.mkdir()
    try:
        svc.update_storage({"template_dir":str(selected)})
        tid=_template(svc,tmp_path/"old-source.mp4")
        rec=svc._find_template(tid)
        assert Path(rec["asset_dir"]).parent==selected
        renamed=tmp_path/"disconnected-old-storage"
        selected.rename(renamed)
        assert svc.storage_view()["template_dir"]==str(selected)
        with pytest.raises(HTTPException,match="无法建立模板素材目录"):
            _template(svc,tmp_path/"later-source.mp4")
        with pytest.raises(ValueError):
            svc._template_asset_dir(rec,create=True)
        assert not (svc.templates_dir/tid).exists()
        assert (renamed/tid/".pianforge-template").is_file()
    finally:
        _close(svc)


def test_external_template_known_hardlinked_leaf_is_not_overwritten(tmp_path):
    svc=_new(tmp_path/"workshop")
    destination=tmp_path/"external"
    destination.mkdir()
    try:
        svc.update_storage({"template_dir":str(destination)})
        tid=_template(svc,tmp_path/"reference.mp4")
        tdir=destination/tid
        original=tmp_path/"user-document.jpg"
        original.write_bytes(b"do-not-overwrite")
        try:
            os.link(original,tdir/"clean.jpg")
        except OSError:
            pytest.skip("当前文件系统不支持创建硬链接")
        with pytest.raises(ValueError,match="硬链接"):
            svc._check_template_writes(tdir)
        assert original.read_bytes()==b"do-not-overwrite"
    finally:
        _close(svc)


@pytest.mark.skipif(os.name!="nt",reason="Windows directory share-delete protection")
@pytest.mark.parametrize("worker_error",[False,True])
def test_external_prepare_holds_directory_handles_and_releases_on_exit(tmp_path,monkeypatch,worker_error):
    svc=_new(tmp_path/"workshop")
    target=tmp_path/"external"
    target.mkdir()
    try:
        svc.update_storage({"template_dir":str(target)})
        tid=_template(svc,tmp_path/"reference.mp4")
        tdir=target/tid
        def worker(cmd,**kwargs):
            # External template and its pack folder must be locked against
            # replacement while the subprocess writes.
            assert tdir.is_dir() and (tdir/"pack").is_dir()
            for folder in (target,tdir,tdir/"pack"):
                with pytest.raises(OSError):
                    folder.rename(folder.with_name(folder.name+"-attempted"))
            if worker_error:
                raise RuntimeError("simulated worker launch failure")
            result=Path(cmd[cmd.index("--result")+1])
            result.write_text(json.dumps({"ok":True,"meta":{"width":96,"height":128}}),encoding="utf8")
            class Done:
                returncode=0
                def poll(self):
                    return 0
            return Done()
        monkeypatch.setattr(ws.subprocess,"Popen",worker)
        svc._prep_one(tid)
        rec=svc._find_template(tid)
        assert rec["status"]==("failed" if worker_error else "ready")
        if worker_error:
            assert "simulated worker launch failure" in rec["error"]
        # Both the successful and failed exit release all directory handles.
        moved=target.with_name("external-after")
        target.rename(moved)
        moved.rename(target)
        pack=tdir/"pack"
        moved_pack=tdir/"pack-after"
        pack.rename(moved_pack)
        moved_pack.rename(pack)
    finally:
        _close(svc)


@pytest.mark.skipif(os.name!="nt",reason="Windows FFmpeg path length reserve")
def test_long_windows_custom_destination_has_actionable_error(tmp_path):
    from engine.workshop_paths import validate_destination
    long=tmp_path/"target"
    while len(str(long).encode("utf-16-le"))//2 <=180:
        long=long/("folder"+"x"*11)
    # The limit protects future internal leaf paths; directory itself exists.
    long.mkdir(parents=True)
    with pytest.raises(ValueError,match="更短"):
        validate_destination(long)
    assert list(long.iterdir())==[]


@pytest.mark.skipif(os.name!="nt",reason="Windows directory share-delete protection")
def test_external_render_worker_holds_read_directory_identity(tmp_path,monkeypatch):
    from PIL import Image
    class NoWork:
        def submit(self,*args):pass
        def shutdown(self,*args,**kwargs):pass
    svc=_new(tmp_path/"workshop")
    target=tmp_path/"external"
    target.mkdir()
    try:
        svc.update_storage({"template_dir":str(target)})
        tid=_template(svc,tmp_path/"reference.mp4")
        tdir=target/tid
        (tdir/"pack").mkdir()
        svc._find_template(tid)["status"]="ready"
        bg=tmp_path/"bg.png";Image.new("RGB",(32,64),(10,30,80)).save(bg)
        b=svc.add_background_file(bg,copy_into_store=True)
        svc.gen_pool.shutdown();svc.gen_pool=NoWork()
        job=svc.create_job([tid],[b["id"]])
        def worker(cmd,**kwargs):
            for folder in (target,tdir,tdir/"pack"):
                with pytest.raises(OSError):
                    folder.rename(folder.with_name(folder.name+"-attempted"))
            spec=json.loads(Path(cmd[cmd.index("--spec")+1]).read_text(encoding="utf8"))
            Path(spec["output_path"]).write_bytes(b"generated internal output")
            Path(cmd[cmd.index("--result")+1]).write_text(json.dumps({"ok":True,"meta":{"size":25}}),encoding="utf8")
            class Done:
                returncode=0
                def poll(self):return 0
            return Done()
        monkeypatch.setattr(ws.subprocess,"Popen",worker)
        svc._gen_one(job["id"],1)
        assert svc._find_job(job["id"])["items"][0]["status"]=="done"
        moved=target.with_name("external-after")
        target.rename(moved)
        moved.rename(target)
    finally:
        _close(svc)
