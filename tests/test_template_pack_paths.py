"""External template packs never resolve media outside their own canonical files."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import pytest

from engine.template_pack import load_pack


def _pack(tmp_path, fg="foreground.mkv", audio="audio.m4a", has_audio=True):
    tdir=tmp_path/"template"
    pdir=tdir/"pack"
    pdir.mkdir(parents=True)
    for name in ("foreground.mkv","foreground.webm","audio.m4a","audio.mp3"):
        (pdir/name).write_bytes(b"x"*2048)
    meta={"schema":1,"frames":8,"width":48,"height":64,"fps":10,
          "foreground":fg,"has_audio":has_audio,"audio_file":audio}
    (pdir/"pack.json").write_text(json.dumps(meta),encoding="utf8")
    return tdir,pdir


@pytest.mark.parametrize("fg,audio",[("foreground.mkv","audio.m4a"),("foreground.webm","audio.mp3")])
def test_valid_historical_pack_canonical_names(tmp_path,fg,audio):
    tdir,pdir=_pack(tmp_path,fg,audio)
    result=load_pack(tdir)
    assert result and result["foreground"]==fg and result["audio_file"]==audio
    assert Path(result["_dir"])==pdir


@pytest.mark.parametrize("kind",["foreground","audio_file"])
@pytest.mark.parametrize("absolute",[False,True])
def test_pack_rejects_absolute_or_parent_media_path(tmp_path,kind,absolute):
    tdir,pdir=_pack(tmp_path)
    other=tdir/"unrelated.mp4"
    other.write_bytes(b"outside"*400)
    meta=json.loads((pdir/"pack.json").read_text())
    meta[kind]=str(other) if absolute else "../unrelated.mp4"
    (pdir/"pack.json").write_text(json.dumps(meta))
    assert load_pack(tdir) is None
    assert other.read_bytes()==b"outside"*400


def test_pack_rejects_foreground_hardlink_to_other_video(tmp_path):
    tdir,pdir=_pack(tmp_path)
    other=tdir/"unrelated.mp4"
    other.write_bytes(b"outside"*400)
    target=pdir/"foreground.mkv"
    target.unlink()
    try:
        os.link(other,target)
    except OSError:
        pytest.skip("hard links not supported")
    assert load_pack(tdir) is None
    assert other.read_bytes()==b"outside"*400


def test_pack_rejects_directory_junction(tmp_path):
    if os.name!="nt":
        pytest.skip("Windows junction regression")
    tdir,pdir=_pack(tmp_path)
    other=tmp_path/"other-pack"
    pdir.rename(other)
    proc=subprocess.run(["cmd.exe","/d","/c","mklink","/J",str(pdir),str(other)],
                        capture_output=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if proc.returncode:
        pytest.skip("junction unsupported by fixture volume")
    try:
        assert load_pack(tdir) is None
        assert (other/"foreground.mkv").exists()
    finally:
        # Remove only the junction itself; never the junction target.
        pdir.rmdir()


def test_no_audio_and_legacy_default_foreground(tmp_path):
    tdir,pdir=_pack(tmp_path,has_audio=False,audio=None)
    meta=json.loads((pdir/"pack.json").read_text())
    meta.pop("foreground")
    (pdir/"pack.json").write_text(json.dumps(meta))
    result=load_pack(tdir)
    assert result and result["foreground"]=="foreground.mkv"
