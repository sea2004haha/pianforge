from engine import workshop_worker as worker

def test_audio_status_source_without_track_is_not_error(monkeypatch,tmp_path):
    monkeypatch.setattr(worker,"probe",lambda path:{"has_audio":False})
    result=worker.audio_validation({"has_audio":False},tmp_path/"source.mp4",tmp_path/"out.mp4")
    assert result["audio_ok"] is None
    assert result["audio_status"]=="no_audio"
    assert result["audio_md5_src"]==result["audio_md5_out"]==""

def test_audio_validation_does_not_hide_unexpected_track(monkeypatch,tmp_path):
    monkeypatch.setattr(worker,"probe",lambda path:{"has_audio":True})
    result=worker.audio_validation({"has_audio":False},tmp_path/"source.mp4",tmp_path/"out.mp4")
    assert result["audio_ok"] is False
    assert result["audio_status"]=="mismatch"

def test_audio_validation_true_match_and_mismatch(monkeypatch,tmp_path):
    src,out=tmp_path/"source.mp4",tmp_path/"out.mp4"
    monkeypatch.setattr(worker,"audio_md5",lambda path:"MD5=identical")
    assert worker.audio_validation({"has_audio":True},src,out)["audio_ok"] is True
    monkeypatch.setattr(worker,"audio_md5",lambda path:"MD5=orig" if path==src else "MD5=wrong")
    assert worker.audio_validation({"has_audio":True},src,out)["audio_ok"] is False
