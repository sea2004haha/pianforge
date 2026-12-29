from pathlib import Path
from collections import namedtuple
import shutil
import pytest
from engine.storage import DiskSpaceError, require_space, estimate_prepare, estimate_render
Usage = namedtuple("usage", "total used free")
MIB = 1024 * 1024
def test_low_disk_is_actionable(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda _: Usage(1024*MIB, 1000*MIB, 24*MIB))
    with pytest.raises(DiskSpaceError, match="磁盘空间不足") as e:
        require_space(tmp_path, 32*MIB, "准备模板")
    assert "准备模板" in str(e.value)
    assert str(tmp_path) in str(e.value)
def test_valid_disk_accepts_and_estimates(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda _: Usage(10000*MIB, 100*MIB, 9900*MIB))
    require_space(tmp_path, 32*MIB, "生成")
    assert estimate_prepare(1) >= 96*MIB
    assert estimate_render(12.0, 3) >= 60*MIB
    assert estimate_render(None, 1) >= 8*MIB
