"""Desktop setup status is explicit and truthful even on partial readiness."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import desktop_prepare as dp


def _check(monkeypatch, tmp_path, status):
    monkeypatch.setattr(dp,"runtime_status",lambda profile:status)
    monkeypatch.setattr(dp.penv,"run_pip_install",lambda *a,**k:pytest.fail("check-only mutated packages"))
    monkeypatch.setattr(dp.penv,"install_ffmpeg",lambda *a,**k:pytest.fail("check-only downloaded tools"))
    monkeypatch.setattr(dp.penv,"install_models",lambda *a,**k:pytest.fail("check-only downloaded weights"))
    monkeypatch.setattr(dp,"prepare_cache",lambda *a,**k:pytest.fail("check-only downloaded caches"))
    dest=tmp_path/"status.json"
    rc=dp.main(["--profile","full","--check-only","--status-out",str(dest)])
    assert dest.is_file()
    assert not list(tmp_path.glob("*.tmp"))
    return rc,json.loads(dest.read_text(encoding="utf8"))


def test_report_exact_missing_cache_and_repair_guidance(monkeypatch,tmp_path,capsys):
    status={"packages":[],"tools":[],"models":[],"caches":["whisper"],"probe_errors":[]}
    rc,report=_check(monkeypatch,tmp_path,status)
    assert rc==1 and report["ready"] is False and report["profile"]=="full"
    assert report["missing"]["caches"]==["whisper"]
    assert report["probe_errors"]==[]
    assert "语音识别" in report["pending_summary"]
    assert "安装" in report["next_action"] or "下载" in report["next_action"]
    assert report["failure_kind"]=="missing"
    assert any(x["key"]=="whisper" and "缺" in x["reason"] for x in report["details"])
    assert "语音识别" in capsys.readouterr().out


def test_report_valid_cache_load_failure_without_duplicate_fetch(monkeypatch,tmp_path,capsys):
    status={"packages":[],"tools":[],"models":[],"caches":[],"probe_errors":["cache:ocr"]}
    rc,report=_check(monkeypatch,tmp_path,status)
    assert rc==1 and report["ready"] is False
    assert report["missing"]["caches"]==[]
    assert report["probe_errors"]==["cache:ocr"] and report["failure_kind"]=="probe"
    assert "文字识别" in report["pending_summary"]
    assert "加载" in report["pending_summary"] and "不重复下载" in report["next_action"]
    assert any(x["key"]=="ocr" and x["status"]=="probe_error" for x in report["details"])
    assert "文字识别" in capsys.readouterr().out


def test_status_success_replaces_old_partial_atomically(monkeypatch,tmp_path):
    dest=tmp_path/"status.json"
    dest.write_text('{"ready":false}',encoding="utf8")
    monkeypatch.setattr(dp,"runtime_status",lambda p:{"packages":[],"tools":[],"models":[],"caches":[],"probe_errors":[]})
    assert dp.main(["--profile","core","--check-only","--status-out",str(dest)])==0
    report=json.loads(dest.read_text(encoding="utf8"))
    assert report["ready"] and report["profile"]=="core" and report["failure_kind"] is None
    assert not list(tmp_path.glob("*.tmp"))


def test_exception_status_does_not_expose_raw_exception(monkeypatch,tmp_path,capsys):
    def boom(*a):
        raise RuntimeError("token=VERY_PRIVATE")
    monkeypatch.setattr(dp,"runtime_status",boom)
    dest=tmp_path/"status.json"
    assert dp.main(["--profile","full","--check-only","--status-out",str(dest)])==1
    content=dest.read_text(encoding="utf8")
    assert "VERY_PRIVATE" not in content
    assert json.loads(content)["failure_kind"]=="exception"
