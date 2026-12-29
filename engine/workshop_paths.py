"""Validated local workshop directory and known-asset path helpers."""
from __future__ import annotations

import os
import shutil
import stat
import uuid
from pathlib import Path


def check_path_components(path: Path | str, *, allow_missing: bool = False) -> Path:
    """Read-only validation of lexical absolute paths; never follow links/junctions."""
    try:
        raw = os.fspath(path)
        p = Path(raw)
        if not raw or not p.is_absolute() or ".." in p.parts:
            raise ValueError("请选择现有的绝对目录（不支持相对或上级路径）")
        if str(raw).replace("/", "\\").startswith("\\\\"):
            raise ValueError("请选择本机目录，不支持 UNC 网络共享或设备命名空间路径")
        for part in (*reversed(p.parents), p):
            try:
                st = part.lstat()
            except FileNotFoundError:
                if allow_missing:
                    continue
                raise ValueError(f"文件夹不存在或已断开：{part}") from None
            if stat.S_ISLNK(st.st_mode) or (
                    getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
                raise ValueError(f"不支持符号链接或连接点：{part}")
        return p.resolve(strict=not allow_missing)
    except OSError as exc:
        raise ValueError(f"无法访问路径，请检查磁盘与权限：{path}（{exc}）") from exc


def check_destination_length(path: Path | str) -> None:
    """Leave room for app-owned template IDs, FFmpeg/cache and temporary files."""
    if os.name == "nt" and len(os.fspath(path).encode("utf-16-le", errors="surrogatepass")) // 2 > 180:
        raise ValueError("目录路径太长，请选择更短的文件夹（需要为视频缓存和临时文件预留路径长度）")


def validate_destination(path: Path | str, *, required_bytes: int = 0) -> Path:
    """Existing writable, real absolute directory. Do not create user paths."""
    check_destination_length(path)
    p = check_path_components(path)
    if not p.is_dir():
        raise ValueError(f"请选择文件夹而不是文件：{p}")
    try:
        free = shutil.disk_usage(p).free
    except OSError as exc:
        raise ValueError(f"无法检查目录空间：{p}（{exc}）") from exc
    need = max(0, int(required_bytes))
    if free < need:
        raise ValueError(f"请选择空间充足的磁盘：{p}（可用 {free} 字节，需要 {need} 字节）")
    probe = p / f".pianforge-write-probe-{uuid.uuid4().hex}"
    created = False
    try:
        # O_EXCL ensures no user-owned file is ever opened or overwritten.
        with open(probe, "xb") as f:
            created = True
            f.write(b"pianforge")
            f.flush()
    except OSError as exc:
        raise ValueError(f"目录不可写，请检查权限或选择其他目录：{p}（{exc}）") from exc
    finally:
        if created:
            try:
                probe.unlink()
            except OSError as exc:
                raise ValueError(f"目录无法清理权限探测文件，请检查权限：{p}（{exc}）") from exc
    return p
