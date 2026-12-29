"""Local dependency discovery must never redownload or mutate shared models."""
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import pianforge_env as penv
from scripts import desktop_prepare as dp


def _model(monkeypatch, key, content):
    monkeypatch.setitem(penv.MODELS, key, {**penv.MODELS[key], "size": len(content),
        "sha256": hashlib.sha256(content).hexdigest()})


def test_valid_shared_override_is_used_and_not_downloaded(monkeypatch, tmp_path):
    good = b"good model"
    _model(monkeypatch, "birefnet", good)
    shared = tmp_path / "source" / "birefnet_lite.onnx"
    shared.parent.mkdir()
    shared.write_bytes(good)
    private = tmp_path / "private"
    monkeypatch.setenv("PIANFORGE_MODELS", str(private))
    monkeypatch.setenv("PIANFORGE_BIREFNET_PATH", str(shared))
    monkeypatch.setattr(penv, "_download_file", lambda *a, **k: pytest.fail("redownloaded verified shared model"))
    assert penv.model_path("birefnet") == shared
    assert penv.model_available("birefnet")
    assert penv.install_models(["birefnet"])
    assert shared.read_bytes() == good and not private.exists()


def test_corrupt_override_falls_back_to_private_and_shared_untouched(monkeypatch, tmp_path):
    good = b"good model"
    _model(monkeypatch, "bgm", good)
    shared = tmp_path / "shared.onnx"
    shared.write_bytes(b"bad  model")
    private = tmp_path / "private"
    monkeypatch.setenv("PIANFORGE_MODELS", str(private))
    monkeypatch.setenv("PIANFORGE_BGM_PATH", str(shared))
    expected = private / penv.MODELS["bgm"]["filename"]
    assert penv.model_path("bgm") == expected
    assert not penv.model_available("bgm")
    def fake_download(url, candidate, **kw):
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_bytes(good)
    monkeypatch.setattr(penv, "_download_file", fake_download)
    assert penv.install_models(["bgm"])
    assert expected.read_bytes() == good
    assert shared.read_bytes() == b"bad  model"


def _make_ocr(root, name):
    d = root / name
    d.mkdir(parents=True)
    (d / "inference.json").write_text(json.dumps({"model": "x" * 1200}))
    (d / "inference.pdiparams").write_bytes(b"w" * 100001)
    (d / "inference.yml").write_text("Global:\n  model_name: "+name+"\n# "+("x"*100))
    return d


def test_discovery_bounded_verified_assets_and_zero_large_duplicate(monkeypatch, tmp_path):
    source = tmp_path / "source"
    (source / "models").mkdir(parents=True)
    (source / "server.py").touch()
    (source / "requirements.txt").touch()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for var in ("PIANFORGE_BIREFNET_PATH", "PIANFORGE_BGM_PATH", "PIANFORGE_OCR_DET_DIR",
                "PIANFORGE_OCR_REC_DIR", "PIANFORGE_ASR_MODEL", "PIANFORGE_FFMPEG", "PIANFORGE_FFPROBE"):
        monkeypatch.delenv(var, raising=False)
    for key, data in (("birefnet", b"verified-b"), ("bgm", b"verified-g")):
        _model(monkeypatch,key,data)
        (source / "models" / penv.MODELS[key]["filename"]).write_bytes(data)
    ocr = home / ".paddlex" / "official_models"
    det = _make_ocr(ocr, dp.OCR_MODEL_NAMES[0])
    rec = _make_ocr(ocr, dp.OCR_MODEL_NAMES[1])
    for d in (det,rec):
        release=dict(dp.ocr_resources.RELEASES[d.name])
        release["files"]={p.name:(p.stat().st_size,hashlib.sha256(p.read_bytes()).hexdigest())
                          for p in d.iterdir() if p.is_file()}
        monkeypatch.setitem(dp.ocr_resources.RELEASES,d.name,release)
    whisper = home / ".cache" / "huggingface" / "hub" / "models--Systran--faster-whisper-small" / "snapshots" / "abcdef"
    whisper.mkdir(parents=True)
    (whisper/"model.bin").write_bytes(b"x"*(10*2**20+1))
    (whisper/"config.json").write_text("{}")
    (whisper/"tokenizer.json").write_text("{}")
    (whisper/"vocabulary.txt").write_text("vocab")
    rembg = home/".rembg"
    for k in dp.U2NET_DIGESTS:
        p=rembg/"models"/k/(k+".onnx")
        p.parent.mkdir(parents=True)
        data=("model:"+k).encode()
        p.write_bytes(data)
        monkeypatch.setitem(dp.U2NET_DIGESTS,k,hashlib.md5(data,usedforsecurity=False).hexdigest())
    target = tmp_path/"target"
    monkeypatch.setenv("PIANFORGE_MODELS",str(target/"models"))
    monkeypatch.setenv("PIANFORGE_TOOLS",str(target/"tools"))
    monkeypatch.setenv("HF_HOME",str(target/"hf"))
    monkeypatch.setenv("HF_HUB_CACHE",str(target/"hf"/"hub"))
    monkeypatch.setenv("PADDLE_PDX_CACHE_HOME",str(target/"paddlex"))
    monkeypatch.setenv("U2NET_HOME",str(target/"u2net"))
    fake_tools={}
    for name in ("ffmpeg","ffprobe"):
        p=source/"tools"/"ffmpeg"/"bin"/(name+".exe")
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(b"executable")
        fake_tools[name]=p
    monkeypatch.setattr(penv,"resolve_tool",lambda name,*args: None)
    monkeypatch.setattr(penv,"run_tool_version",lambda path,*a: (True,"ok"))
    monkeypatch.setattr(penv,"_find_spec",lambda names:names[0])
    monkeypatch.setattr(penv,"_installed_version",lambda name:penv.requirement_map()[name].split("==")[1])
    monkeypatch.setattr(penv,"run_pip_install",lambda *a,**k:pytest.fail("discovery installed"))
    monkeypatch.setattr(dp,"prepare_cache",lambda *a,**k:pytest.fail("discovery downloaded"))
    cfg = tmp_path/"reuse.json"
    assert dp.main(["--discover-existing","--source-root",str(source),"--reuse-config",str(cfg)]) == 0
    report=json.loads(cfg.read_text(encoding="utf8"))
    env=report["environment"]
    assert env["PIANFORGE_BIREFNET_PATH"]==str(source/"models"/"birefnet_lite.onnx")
    assert env["PIANFORGE_BGM_PATH"]==str(source/"models"/"bgm_hd.onnx")
    assert env["PIANFORGE_OCR_DET_DIR"]==str(det)
    assert env["PIANFORGE_OCR_REC_DIR"]==str(rec)
    assert env["PIANFORGE_ASR_MODEL"]==str(whisper)
    assert env["U2NET_HOME"]==str(rembg)
    assert env["PIANFORGE_FFMPEG"]==str(fake_tools["ffmpeg"])
    assert env["PIANFORGE_FFPROBE"]==str(fake_tools["ffprobe"])
    assert report["estimated_additional_bytes"]<1024**3
    assert not target.exists()


def test_invalid_shared_u2net_pair_selects_private_without_touching_shared(monkeypatch,tmp_path):
    shared=tmp_path/"shared"
    private=tmp_path/"private"
    monkeypatch.setenv("PIANFORGE_DESKTOP","1")
    monkeypatch.setenv("U2NET_HOME",str(shared))
    monkeypatch.setenv("PIANFORGE_PRIVATE_U2NET_HOME",str(private))
    for name in dp.U2NET_DIGESTS:
        f=shared/"models"/name/(name+".onnx")
        f.parent.mkdir(parents=True)
        data=name.encode()
        f.write_bytes(data)
        monkeypatch.setitem(dp.U2NET_DIGESTS,name,hashlib.md5(data,usedforsecurity=False).hexdigest())
    assert dp.select_u2net_home()==shared
    corrupt=shared/"models"/"u2netp"/"u2netp.onnx"
    corrupt.write_bytes(b"broken")
    assert dp.select_u2net_home()==private
    assert dp._u2net_cached_path("u2net") is None
    assert corrupt.read_bytes()==b"broken" and not private.exists()


def test_pip_install_protects_global_interpreter(monkeypatch):
    monkeypatch.setenv("PIANFORGE_DESKTOP","1")
    monkeypatch.setattr(penv.sys,"prefix","same")
    monkeypatch.setattr(penv.sys,"base_prefix","same")
    monkeypatch.setattr(penv.subprocess,"Popen", lambda *a,**k: pytest.fail("global pip was called"))
    assert not penv.run_pip_install(["numpy"])
