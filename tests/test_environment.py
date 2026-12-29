"""片炉 PianForge · 运行组件自检与自安装回归（不联网）。

覆盖环境报告、工具路径解析、模型哈希校验、FFmpeg 压缩包安全解压、
后台安装任务状态机，以及 /api/environment 路由。
"""
from __future__ import annotations

import hashlib
import importlib.util
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pianforge_env as penv  # noqa: E402


def _load_bootstrap():
    name = "pianforge_bootstrap_under_test"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "bootstrap.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _tiny_model(monkeypatch, key: str, content: bytes) -> None:
    monkeypatch.setitem(penv.MODELS, key, {
        **penv.MODELS[key], "size": len(content), "sha256": hashlib.sha256(content).hexdigest(),
    })


def test_requirements_are_pinned_and_cover_every_package():
    reqs = penv.requirement_map()
    for pkg in penv.PACKAGES:
        assert pkg["pip_name"].lower() in reqs, pkg["id"]
        assert "==" in reqs[pkg["pip_name"].lower()], pkg["id"]
    specs = penv.package_specs()
    assert len(specs) == len(penv.PACKAGES)
    assert penv.package_specs(["rembg"]) == [reqs["rembg"]]
    assert set(penv.MODELS) == {"birefnet", "bgm"}
    for model in penv.MODELS.values():
        assert model["url"].startswith("https://huggingface.co/")
        assert len(model["sha256"]) == 64 and model["size"] > 1_000_000


def test_environment_report_missing_and_ready(monkeypatch, tmp_path):
    monkeypatch.setattr(penv, "_find_spec", lambda names: None)
    monkeypatch.setattr(penv, "_installed_version", lambda name: None)
    monkeypatch.setattr(penv, "resolve_tool", lambda name, base=None: None)
    report = penv.environment_report(base_models_dir=tmp_path / "models", base_tools_dir=tmp_path / "tools")
    assert report["ready"] is False and report["launch_ready"] is False
    assert report["summary"] == {"total": 16, "ok": 0, "missing": 16, "required_missing": 8, "groups": 4}
    assert [g["id"] for g in report["groups"]] == ["core", "tools", "ai", "models"]
    tools_group = next(g for g in report["groups"] if g["id"] == "tools")
    assert all(it["installable"] == (penv.os.name == "nt") for it in tools_group["items"])
    text = penv.format_report(report)
    assert "0/16" in text and "缺失 16 项" in text and "[缺 6 项] 核心服务" in text

    # 全部就绪（把两个模型替换为小文件，直接走同一套报告逻辑）。
    _tiny_model(monkeypatch, "birefnet", b"ref")
    _tiny_model(monkeypatch, "bgm", b"bgm")
    models = tmp_path / "models2"
    models.mkdir()
    (models / penv.MODELS["birefnet"]["filename"]).write_bytes(b"ref")
    (models / penv.MODELS["bgm"]["filename"]).write_bytes(b"bgm")
    monkeypatch.setattr(penv, "_find_spec", lambda names: names[0])
    monkeypatch.setattr(penv, "_installed_version", lambda name: "1.2.3")
    monkeypatch.setattr(penv, "resolve_tool", lambda name, base=None: "C:/fake/" + name + ".exe")
    monkeypatch.setattr(penv, "run_tool_version", lambda path: (True, "fake version 1.0"))
    report2 = penv.environment_report(base_models_dir=models, base_tools_dir=tmp_path / "tools")
    assert report2["ready"] is True and report2["launch_ready"] is True
    assert report2["summary"]["missing"] == 0 and report2["summary"]["ok"] == 16
    for item in report2["items"]:
        if item["kind"] == "package":
            assert item["version"] == "1.2.3"
        if item["kind"] == "model":
            assert item["ok"] is True and item["path"]


def test_resolve_tool_prefers_env_then_local(monkeypatch, tmp_path):
    monkeypatch.delenv("PIANFORGE_FFMPEG", raising=False)
    monkeypatch.delenv("PIANFORGE_FFPROBE", raising=False)
    local = tmp_path / "ffmpeg" / "bin"
    local.mkdir(parents=True)
    exe = local / ("ffmpeg.exe" if penv.os.name == "nt" else "ffmpeg")
    exe.write_bytes(b"fake")
    assert penv.resolve_tool("ffmpeg", tmp_path) == str(exe.resolve())

    override = tmp_path / "override" / ("ffmpeg.exe" if penv.os.name == "nt" else "ffmpeg")
    override.parent.mkdir()
    override.write_bytes(b"fake")
    monkeypatch.setenv("PIANFORGE_FFMPEG", str(override))
    assert penv.resolve_tool("ffmpeg", tmp_path) == str(override.resolve())

    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(penv.shutil, "which", lambda *a, **k: None)
    assert penv.resolve_tool("ffprobe", tmp_path / "empty") is None


def test_install_models_verifies_hash_and_redownloads_corrupt_file(monkeypatch, tmp_path):
    _tiny_model(monkeypatch, "birefnet", b"good-model")
    target = tmp_path / penv.MODELS["birefnet"]["filename"]
    calls: list[Path] = []

    def fake_download(url, dest, log=None, expected_size=None, timeout=120):
        calls.append(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"good-model")

    monkeypatch.setattr(penv, "_download_file", fake_download)
    logs: list[str] = []
    assert penv.install_models(["birefnet"], base_models_dir=tmp_path, log=logs.append) is True
    assert target.read_bytes() == b"good-model" and len(calls) == 1
    # 已存在且哈希正确：不重复下载
    assert penv.install_models(["birefnet"], base_models_dir=tmp_path, log=logs.append) is True
    assert len(calls) == 1
    # 同大小但内容被篡改：报告仍按大小快速判就绪，但安装器必须严格校验并重下
    target.write_bytes(b"evil-model")
    assert penv.install_models(["birefnet"], base_models_dir=tmp_path, log=logs.append) is True
    assert len(calls) == 2 and target.read_bytes() == b"good-model"
    assert any("校验失败" in line for line in logs)


def test_install_models_rejects_bad_hash_and_removes_target(monkeypatch, tmp_path):
    _tiny_model(monkeypatch, "bgm", b"expected")

    def fake_download(url, dest, log=None, expected_size=None, timeout=120):
        dest.write_bytes(b"tampered")

    monkeypatch.setattr(penv, "_download_file", fake_download)
    logs: list[str] = []
    assert penv.install_models(["bgm"], base_models_dir=tmp_path, log=logs.append) is False
    assert not (tmp_path / penv.MODELS["bgm"]["filename"]).exists()
    assert any("校验失败" in line for line in logs)
    # 未知模型不会悄悄忽略
    assert penv.install_models(["nope"], base_models_dir=tmp_path, log=logs.append) is False


def test_extract_ffmpeg_archive_only_takes_binaries(tmp_path):
    archive = tmp_path / "ffmpeg.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("ffmpeg-7.1-essentials_build/bin/ffmpeg.exe", b"ffmpeg-bytes")
        zf.writestr("ffmpeg-7.1-essentials_build/bin/ffprobe.exe", b"ffprobe-bytes")
        zf.writestr("ffmpeg-7.1-essentials_build/bin/ffplay.exe", b"not-wanted")
        zf.writestr("ffmpeg-7.1-essentials_build/README.txt", b"readme")
        zf.writestr("elsewhere/ffmpeg.exe", b"not-in-bin")
    out = tmp_path / "tools"
    logs: list[str] = []
    files = penv._extract_ffmpeg_archive(archive, out, log=logs.append)
    bin_dir = out / "ffmpeg" / "bin"
    assert sorted(p.name for p in files) == ["ffmpeg.exe", "ffprobe.exe"]
    assert (bin_dir / "ffmpeg.exe").read_bytes() == b"ffmpeg-bytes"
    assert (bin_dir / "ffprobe.exe").read_bytes() == b"ffprobe-bytes"
    assert not (bin_dir / "ffplay.exe").exists()
    assert not (out / "ffmpeg" / "README.txt").exists()
    assert len(logs) == 2

    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("ffmpeg/bin/ffmpeg.exe", b"only-one")
    with pytest.raises(RuntimeError, match="ffprobe"):
        penv._extract_ffmpeg_archive(bad, tmp_path / "tools2")


def test_install_manager_runs_one_job_and_refreshes(monkeypatch, tmp_path):
    missing = {
        "ready": False, "ok": False, "launch_ready": True, "python": {"ok": True, "version": "3.13.0", "min": "3.11"},
        "summary": {"total": 3, "ok": 1, "missing": 2, "required_missing": 1},
        "groups": [], "items": [
            {"id": "pkg:rembg", "kind": "package", "key": "rembg", "name": "rembg", "ok": False, "installable": True},
            {"id": "tool:ffmpeg", "kind": "tool", "key": "ffmpeg", "name": "FFmpeg", "ok": False, "installable": True},
            {"id": "pkg:fastapi", "kind": "package", "key": "fastapi", "name": "FastAPI", "ok": True, "installable": True},
        ],
    }
    ready = {**missing, "ready": True, "ok": True, "summary": {"total": 3, "ok": 3, "missing": 0, "required_missing": 0},
             "items": [dict(it, ok=True) for it in missing["items"]]}
    calls = {"report": 0, "pip": [], "tool": 0, "refresh": 0}

    def fake_report(base_models_dir=None, base_tools_dir=None):
        calls["report"] += 1
        # 第一次 start 判断缺失；安装期间报告仍缺；完成后报告就绪。
        return ready if calls["pip"] and fake_report.done else missing

    fake_report.done = False
    release = threading.Event()

    def fake_pip(specs, log=None, index_url=None, timeout=1800):
        calls["pip"].append(list(specs))
        log("pip line")
        release.wait(5)
        fake_report.done = True
        return True

    def fake_ffmpeg(base=None, log=None):
        calls["tool"] += 1
        log("ffmpeg installed")
        return True

    monkeypatch.setattr(penv, "environment_report", fake_report)
    monkeypatch.setattr(penv, "run_pip_install", fake_pip)
    monkeypatch.setattr(penv, "install_ffmpeg", fake_ffmpeg)
    mgr = penv.InstallManager(refresh_callback=lambda: calls.__setitem__("refresh", calls["refresh"] + 1))
    job, started = mgr.start()
    assert started is True and job["status"] in ("queued", "running")
    assert [p["id"] for p in job["plan"]] == ["pkg:rembg", "tool:ffmpeg"]
    active = mgr.active_job()
    assert active and active["id"] == job["id"]
    # 并发只允许一个安装任务：返回同一个 job 且 started=False
    again, started2 = mgr.start()
    assert started2 is False and again["id"] == job["id"]
    deadline = time.time() + 5
    while time.time() < deadline and mgr.active_job() is not None:
        time.sleep(0.02)
    release.set()
    deadline = time.time() + 5
    while time.time() < deadline and mgr.active_job() is not None:
        time.sleep(0.02)
    final = mgr.snapshot(job["id"])
    assert final and final["status"] == "done", final
    assert final["stage"] == "全部组件就绪" and final["pct"] == 100
    assert final["result"]["report"]["ready"] is True and final["result"]["before_missing"] == 2
    assert "pip line" in final["logs"] and "ffmpeg installed" in final["logs"]
    assert calls["pip"] == [[penv.package_specs(["rembg"])[0]]]
    assert calls["tool"] == 1 and calls["refresh"] == 1
    payload = mgr.payload()
    assert payload["active_job"] is None and payload["job_limits"]["one_at_a_time"] is True
    # 已就绪时无需安装：不启动线程，status=done
    noop, started3 = mgr.start()
    assert started3 is False and noop["status"] == "done" and noop["plan"] == []


def test_install_manager_unactionable_missing_reports_failed(monkeypatch):
    report = {
        "ready": False, "ok": False, "launch_ready": False, "python": {"ok": True},
        "summary": {"total": 2, "ok": 0, "missing": 2, "required_missing": 1},
        "groups": [], "items": [
            {"id": "tool:ffmpeg", "kind": "tool", "key": "ffmpeg", "name": "FFmpeg", "ok": False, "installable": False},
        ],
    }
    monkeypatch.setattr(penv, "environment_report", lambda *a, **k: report)
    mgr = penv.InstallManager()
    job, started = mgr.start()
    assert started is False and job["status"] == "failed" and job["pct"] == 100
    assert "手动" in job["stage"] and job["error"]
    assert mgr.active_job() is None


def test_server_environment_endpoints(monkeypatch):
    import server

    fake_payload = {
        "ready": True, "items": [], "groups": [], "summary": {"total": 0, "ok": 0, "missing": 0, "required_missing": 0},
        "active_job": None,
    }
    job = {"id": "env_test123456", "status": "running", "pct": 25, "logs": ["hello"], "stage": "测试"}
    monkeypatch.setattr(server.ENV_MANAGER, "payload", lambda: dict(fake_payload))
    monkeypatch.setattr(server.ENV_MANAGER, "start", lambda targets=None: (dict(job, requested=targets), True))
    monkeypatch.setattr(server.ENV_MANAGER, "snapshot", lambda job_id: dict(job) if job_id == job["id"] else None)
    client = TestClient(server.app)
    r = client.get("/api/environment")
    assert r.status_code == 200 and r.json()["ready"] is True
    r = client.post("/api/environment/install", json={})
    assert r.status_code == 200 and r.json()["started"] is True and r.json()["job"]["id"] == job["id"]
    r = client.post("/api/environment/install", json={"targets": ["pkg:rembg"]})
    assert r.json()["job"]["requested"] == ["pkg:rembg"]
    r = client.get(f"/api/environment/jobs/{job['id']}")
    assert r.status_code == 200 and r.json()["job"]["pct"] == 25
    r = client.get("/api/environment/jobs/env_missing")
    assert r.status_code == 404 and "不存在" in r.json()["detail"]
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["version"] == "0.2.0" and r.json()["environment_ready"] is True


def _report_for_bootstrap(launch_ready: bool, ready: bool) -> dict:
    return {
        "ready": ready, "ok": ready, "launch_ready": launch_ready,
        "python": {"ok": True, "version": "3.13.0", "min": "3.11"},
        "summary": {"total": 2, "ok": 2 if ready else 1, "missing": 0 if ready else 1,
                    "required_missing": 0 if launch_ready else 1},
        "groups": [],
        "items": [
            {"id": "tool:ffmpeg", "kind": "tool", "key": "ffmpeg", "name": "FFmpeg", "ok": launch_ready, "installable": True},
            {"id": "model:bgm", "kind": "model", "key": "bgm", "name": "BGM", "ok": ready, "installable": True},
        ],
    }


def test_bootstrap_check_and_no_install_exit_codes(monkeypatch):
    bs = _load_bootstrap()
    logs: list[str] = []
    monkeypatch.setattr(bs, "log", logs.append)
    # 必需组件缺失：--check 退出 1；--no-install 也拒绝启动
    monkeypatch.setattr(penv, "environment_report", lambda: _report_for_bootstrap(False, False))
    assert bs.main(["--check"]) == 1
    assert bs.main(["--no-install", "--no-browser"]) == 1
    # 仅可选模型缺失：--check 退出 0（可启动），--no-install 继续检查/运行流程
    monkeypatch.setattr(penv, "environment_report", lambda: _report_for_bootstrap(True, False))
    assert bs.main(["--check"]) == 0
    monkeypatch.setattr(bs, "_port_open", lambda port: True)
    monkeypatch.setattr(bs, "_health", lambda port, timeout=1.5: {"name": "片炉 PianForge", "ok": True})
    assert bs.main(["--no-install", "--no-browser"]) == 0
    assert any("片炉已在运行" in line for line in logs)


def test_bootstrap_install_only_requires_full_success_unless_skipped(monkeypatch):
    bs = _load_bootstrap()
    monkeypatch.setattr(bs, "log", lambda *a: None)
    calls: list[dict] = []
    before = _report_for_bootstrap(True, False)

    def fake_install(report, include_models=True, index_url=None):
        calls.append({"include_models": include_models, "index_url": index_url})
        return True

    monkeypatch.setattr(bs, "install_missing", fake_install)
    # 自动安装后可选模型仍缺失：安装任务以失败退出，避免脚本用户误以为全部完成
    monkeypatch.setattr(penv, "environment_report", lambda: before)
    assert bs.main(["--install-only"]) == 1
    # 显式跳过模型时允许以「启动所需已就绪」退出
    monkeypatch.setattr(penv, "environment_report", lambda: _report_for_bootstrap(False, False))
    # 必需组件缺失时即使用 --no-models 也不能算成功
    assert bs.main(["--install-only", "--no-models"]) == 1
    monkeypatch.setattr(penv, "environment_report", lambda: _report_for_bootstrap(True, True))
    assert bs.main(["--install-only", "--no-models"]) == 0
    assert calls[-1]["include_models"] is False


def test_bootstrap_validates_port(monkeypatch):
    bs = _load_bootstrap()
    logs: list[str] = []
    monkeypatch.setattr(bs, "log", logs.append)
    assert bs.main(["--check", "--port", "0"]) == 2
    assert any("端口无效" in line for line in logs)
