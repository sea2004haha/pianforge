"""Desktop runtime regression tests; no model/network downloads."""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import pianforge_env as penv


def _bootstrap():
    spec = importlib.util.spec_from_file_location("desktop_test_bootstrap", ROOT / "scripts/bootstrap.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_bootstrap_existing_service_has_no_attribute_error(monkeypatch):
    bs = _bootstrap()
    monkeypatch.setattr(penv, "environment_report", lambda: {"ready": True, "launch_ready": True})
    monkeypatch.setattr(bs, "_port_open", lambda port: True)
    monkeypatch.setattr(bs, "_health", lambda *a, **kw: {"name": "PianForge"})
    opened = []
    monkeypatch.delenv("PIANFORGE_NO_BROWSER", raising=False)
    monkeypatch.setattr(bs.webbrowser, "open", opened.append)
    assert bs.main([]) == 0
    assert opened == ["http://127.0.0.1:8765"]


def test_corrupt_same_size_model_is_not_reported_ready(monkeypatch, tmp_path):
    good = b"abc123"
    bad = b"xyz123"
    import hashlib
    monkeypatch.setitem(penv.MODELS, "birefnet", {
        **penv.MODELS["birefnet"], "size": len(good), "sha256": hashlib.sha256(good).hexdigest()
    })
    target = tmp_path / penv.MODELS["birefnet"]["filename"]
    target.write_bytes(good)
    assert penv.model_available("birefnet", tmp_path)
    target.write_bytes(bad)
    assert not penv.model_available("birefnet", tmp_path)


def test_silent_pip_child_cannot_avoid_timeout(monkeypatch):
    real_popen = subprocess.Popen
    def slow_child(cmd, **kw):
        return real_popen([sys.executable, "-B", "-c", "import time; time.sleep(2.5)"], **kw)
    monkeypatch.setattr(penv.subprocess, "Popen", slow_child)
    logs = []
    now = time.monotonic()
    assert not penv.run_pip_install(["fake"], log=logs.append, timeout=0.1)
    assert time.monotonic() - now < 1.5
    assert any("超时" in line for line in logs)


def test_desktop_profiles_keep_core_workshop_and_full_features():
    from scripts import desktop_prepare as dp
    core = dp.package_ids("core")
    full = dp.package_ids("full")
    assert {"fastapi", "opencv-python", "onnxruntime", "rembg"} <= set(core)
    assert {"paddleocr", "paddlepaddle", "faster-whisper", "edge-tts"} <= set(full)
    assert set(core) < set(full)
    assert set(dp.cache_tasks("core")) == set()
    assert set(dp.cache_tasks("full")) == {"ocr", "whisper", "u2net", "u2netp"}


def test_check_only_missing_items_never_installs(monkeypatch):
    from scripts import desktop_prepare as dp
    monkeypatch.setattr(dp, "runtime_status", lambda profile: {
        "packages": ["fastapi"], "tools": ["ffmpeg"], "models": ["bgm"], "caches": ["ocr"],
    })
    def must_not(*a, **kw):
        pytest.fail("check-only attempted a download")
    monkeypatch.setattr(penv, "run_pip_install", must_not)
    monkeypatch.setattr(penv, "install_ffmpeg", must_not)
    monkeypatch.setattr(penv, "install_models", must_not)
    monkeypatch.setattr(dp, "prepare_cache", must_not)
    assert dp.main(["--profile", "full", "--check-only"]) == 1


def test_desktop_server_rejects_foreign_host_origin_and_missing_token(tmp_path):
    env = os.environ.copy()
    env.update({
        "PIANFORGE_DESKTOP": "1", "PIANFORGE_DESKTOP_TOKEN": "regression-test-random-token",
        "PIANFORGE_PORT": "18423", "PIANFORGE_DATA": str(tmp_path / "projects"),
        "PIANFORGE_WORKSHOP": str(tmp_path / "workshop"), "PIANFORGE_NO_SEED": "1",
        "PIANFORGE_SEED_BACKGROUNDS": "0", "PIANFORGE_AUTO_PREPARE_DEMO": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    script = '''
from fastapi.testclient import TestClient
import server
c=TestClient(server.app, base_url="http://127.0.0.1:18423")
token={"X-PianForge-Desktop":"regression-test-random-token"}
assert c.get("/").status_code==403
assert c.get("/static/index.html").status_code==403
assert c.get("/media/private.mp4",headers={"X-PianForge-Desktop":"wrong"}).status_code==403
assert c.post("/api/projects/import",json={"path":"private.mp4"}).status_code==403
assert c.get("/",headers={**token,"Host":"attacker.example"}).status_code==403
assert c.post("/api/projects/import",headers={**token,"Origin":"https://attacker.example"},json={"path":"private.mp4"}).status_code==403
assert c.get("/",headers={**token,"Origin":"null"}).status_code==403
assert c.get("/",headers=token).status_code==200
'''
    proc = subprocess.run([sys.executable, "-B", "-c", script], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr

def test_desktop_environment_report_lists_missing_model_caches(monkeypatch):
    from scripts import desktop_prepare as dp
    monkeypatch.setenv("PIANFORGE_DESKTOP", "1")
    monkeypatch.setattr(dp, "cache_status", lambda key: key != "ocr")
    monkeypatch.setattr(penv, "_find_spec", lambda names: names[0])
    monkeypatch.setattr(penv, "_installed_version", lambda name: "1.2")
    monkeypatch.setattr(penv, "tool_status", lambda name, *args: {"available": True, "path": name, "version": "ok", "error": ""})
    monkeypatch.setattr(penv, "model_available", lambda *args: True)
    report = penv.environment_report()
    entries = {x["id"]: x for x in report["items"]}
    assert entries["cache:ocr"]["ok"] is False
    assert entries["cache:whisper"]["ok"] is True
    assert report["ready"] is False
    assert report["launch_ready"] is True


def test_ffmpeg_bad_publisher_checksum_never_extracts(monkeypatch, tmp_path):
    import hashlib
    monkeypatch.setattr(penv, "_ffmpeg_expected_checksum", lambda: hashlib.sha256(b"good").hexdigest())
    monkeypatch.setattr(penv, "_download_file", lambda url, target, **kw: target.write_bytes(b"bad"))
    monkeypatch.setattr(penv, "_extract_ffmpeg_archive", lambda *a, **kw: pytest.fail("unverified download extracted"))
    assert penv.install_ffmpeg(tmp_path) is False


def test_ffmpeg_publisher_checksum_parses_sha256(monkeypatch):
    import io
    expected = "a" * 64
    monkeypatch.setattr(penv.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO((expected+"  ffmpeg-release-essentials.zip\n").encode()))
    assert penv._ffmpeg_expected_checksum() == expected

def test_slow_rembg_cold_import_allows_initial_numba_compile(monkeypatch):
    from scripts import desktop_prepare as dp
    from types import SimpleNamespace
    monkeypatch.setattr(dp.penv,"_find_spec",lambda _: "rembg")
    monkeypatch.setattr(dp.penv,"requirement_map",lambda: {})
    timeouts=[]
    def fake_run(*args,**kwargs):
        timeouts.append(kwargs["timeout"])
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(dp.subprocess,"run",fake_run)
    assert dp._package_importable({"id":"rembg","pip_name":"rembg","import_names":["rembg"],"label":"rembg"})
    assert timeouts[0]>=240
