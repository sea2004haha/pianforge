"""Official OCR resource integrity and no-network offline fallback."""
import hashlib
import io
import os
import tempfile
import sys
import tarfile
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))
from scripts import ocr_resources as ocr
from scripts import desktop_prepare as dp


def _fixture_release(monkeypatch, name):
    files={"inference.json":b"json", "inference.yml":b"yaml","inference.pdiparams":b"weights"}
    entry=dict(ocr.RELEASES[name])
    entry["files"]={k:(len(v),hashlib.sha256(v).hexdigest()) for k,v in files.items()}
    monkeypatch.setitem(ocr.RELEASES,name,entry)
    return files


def test_bundled_models_win_over_corrupt_cache(monkeypatch,tmp_path):
    monkeypatch.setenv("PIANFORGE_MODELS",str(tmp_path/"model"))
    monkeypatch.setenv("PADDLE_PDX_CACHE_HOME",str(tmp_path/"cache"))
    for key in dp.OCR_OVERRIDE_ENV:
        monkeypatch.delenv(key,raising=False)
    for name in dp.OCR_MODEL_NAMES:
        data=_fixture_release(monkeypatch,name)
        good=tmp_path/"model"/"ocr-bundled"/name
        good.mkdir(parents=True)
        bad=tmp_path/"cache"/"official_models"/name
        bad.mkdir(parents=True)
        for fn,content in data.items():
            (good/fn).write_bytes(content)
            (bad/fn).write_bytes(b"corrupt")
    monkeypatch.setattr(ocr,"_download",lambda *a,**k:pytest.fail("verified bundle downloaded again"))
    dp._ensure_ocr_models()
    assert all("ocr-bundled" in p for p in dp.ocr_model_options().values())
    assert all((tmp_path/"cache"/"official_models"/n/"inference.json").read_bytes()==b"corrupt"
               for n in dp.OCR_MODEL_NAMES)


def test_archive_rejects_traversal_even_matching_download_pin(monkeypatch,tmp_path):
    name=dp.OCR_MODEL_NAMES[0]
    data=_fixture_release(monkeypatch,name)
    archive=tmp_path/"source.tar"
    with tarfile.open(archive,"w") as tf:
        for fn,content in data.items():
            i=tarfile.TarInfo(name+"_infer/"+fn);i.size=len(content)
            tf.addfile(i,io.BytesIO(content))
        i=tarfile.TarInfo("../escape.txt");i.size=3
        tf.addfile(i,io.BytesIO(b"bad"))
    release=dict(ocr.RELEASES[name])
    release.update(archive_size=archive.stat().st_size,archive_sha256=ocr.sha256(archive))
    monkeypatch.setitem(ocr.RELEASES,name,release)
    dest=tmp_path/"target"
    with pytest.raises(RuntimeError,match="不安全"):
        ocr.extract_archive(name,archive,dest)
    assert not dest.exists() and not (tmp_path/"escape.txt").exists()


def test_bos_failure_uses_only_pinned_official_hf_files(monkeypatch,tmp_path):
    name=dp.OCR_MODEL_NAMES[1]
    data=_fixture_release(monkeypatch,name)
    calls=[]
    def fetch(url,path,size,sha):
        calls.append(url)
        if url.startswith(ocr.BOS):
            raise OSError("fixture inaccessible")
        content=data[path.name]
        assert len(content)==size and hashlib.sha256(content).hexdigest()==sha
        path.write_bytes(content)
    monkeypatch.setattr(ocr,"_download",fetch)
    dest=tmp_path/"dest"
    ocr.obtain_model(name,dest)
    assert ocr.verified_model(name,dest)
    assert calls[0].startswith(ocr.BOS)
    assert len(calls)==4 and all(url.startswith("https://huggingface.co/PaddlePaddle/") for url in calls[1:])
    ocr.obtain_model(name,dest)  # no redownload of a valid complete directory
    assert len(calls)==4


@pytest.mark.skipif(os.name!="nt",reason="Windows native model path compatibility")
def test_unicode_compatibility_cache_verified_once_and_does_not_copy_ascii(monkeypatch,tmp_path):
    name=dp.OCR_MODEL_NAMES[0]
    files=_fixture_release(monkeypatch,name)
    source=tmp_path/"中文模型"/name
    source.mkdir(parents=True)
    for fn,data in files.items():
        (source/fn).write_bytes(data)
    # A test checkout or pytest basetemp may itself have Chinese ancestors.
    # Make the explicit bridge genuinely ASCII, not just its last component.
    bases=[Path(tempfile.gettempdir()),*tmp_path.parents]
    holder=None
    for parent in bases:
        if str(parent).isascii() and parent.is_dir():
            try:
                holder=tempfile.TemporaryDirectory(prefix="pianforge-test-ocr-",dir=parent)
                break
            except OSError:
                continue
    if holder is None:
        pytest.skip("No writable ASCII path available for the Windows compatibility fixture")
    with holder as path:
        bridge=Path(path)/"ascii-cache"
        monkeypatch.setenv("PIANFORGE_OCR_ASCII_CACHE",str(bridge))
        chosen=ocr.ascii_compatible_model(name,source,tmp_path/"install")
        assert str(chosen).isascii() and chosen.is_relative_to(bridge)
        assert ocr.verified_model(name,chosen) and ocr.verified_model(name,source)
        mtime={p.name:p.stat().st_mtime_ns for p in chosen.iterdir()}
        assert ocr.ascii_compatible_model(name,source,tmp_path/"install")==chosen
        assert {p.name:p.stat().st_mtime_ns for p in chosen.iterdir()}==mtime
        untouched=Path(path)/"unused-cache"
        monkeypatch.setenv("PIANFORGE_OCR_ASCII_CACHE",str(untouched))
        assert ocr.ascii_compatible_model(name,chosen,tmp_path/"install")==chosen
        assert not untouched.exists()
