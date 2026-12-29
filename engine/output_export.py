"""Safe local file export and a serial, cancelable batch worker.

Only the workshop backend resolves the source files. Never feed API-provided
source paths to this module.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
import errno
import hashlib
import os
import re
import stat
import threading
import time
import uuid

from .workshop_paths import check_path_components, validate_destination

_CHUNK_SIZE = 1024 * 1024
_RESERVED = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]|CONIN\$|CONOUT\$|CLOCK\$)$", re.I)
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_TERMINAL = {"done", "failed", "cancelled"}


class ExportCancelled(RuntimeError):
    """The caller cancelled before the atomic output publication."""


def _cancelled(cancel) -> bool:
    if cancel is None:
        return False
    is_set = getattr(cancel, "is_set", None)
    return bool(is_set() if callable(is_set) else cancel())


def _check_cancel(cancel) -> None:
    if _cancelled(cancel):
        raise ExportCancelled("导出已取消")


def _safe_name(name: str, suffix: str = ".mp4") -> str:
    if not isinstance(name, str) or "/" in name or "\\" in name or PureWindowsPath(name).drive or name.strip() in (".", ".."):
        raise ValueError("导出名称必须是文件名，不能包含目录或上级路径")
    name = _INVALID.sub("_", name).strip(" .")
    if not name:
        name = "成片"
    stem, ext = os.path.splitext(name)
    if not ext:
        ext = _INVALID.sub("_", suffix or ".mp4")
        if not ext.startswith("."):
            ext = "." + ext
    # Leave ample room for conflict suffix and the user's directory.
    ext = ext[:16].rstrip(" .") or ".mp4"
    stem = stem.rstrip(" .") or "成片"
    if _RESERVED.fullmatch(stem.split(".", 1)[0]):
        stem = "_" + stem
    while len((stem + ext).encode("utf-16-le", "surrogatepass")) // 2 > 200:
        stem = stem[:-1]
    return (stem or "成片") + ext


def _reparse(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) &
                                          getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _identity(st: os.stat_result) -> tuple[int, int]:
    return st.st_dev, st.st_ino


def _signature(st: os.stat_result) -> tuple:
    # Windows fstat and lstat can disagree on the historical st_ctime field—
    # compare the stable file ID, byte count and modification timestamp.
    return (*_identity(st), st.st_size, st.st_mtime_ns)


def _source_info(source: Path) -> tuple[Path, os.stat_result]:
    try:
        path = check_path_components(source)
        st = path.lstat()
        if _reparse(st) or not stat.S_ISREG(st.st_mode):
            raise ValueError
        return path, st
    except (ValueError, OSError):
        # The API may expose this message. Never include the backend source path.
        raise ValueError("待导出的视频不存在、不可读取或包含符号链接") from None


@contextmanager
def _guard_directories(path: Path):
    """Prevent Windows ancestor replacement during writes/atomic publication.

    Acquire directory handles from root downward, opening reparse points
    themselves rather than following them and withholding FILE_SHARE_DELETE.
    This also works for Unicode paths. On other platforms the path identity
    is rechecked before every operation that publishes a directory entry.
    """
    if os.name != "nt":
        yield
        return
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [
            ("attributes", wintypes.DWORD),
            ("creation", wintypes.FILETIME), ("access", wintypes.FILETIME),
            ("write", wintypes.FILETIME), ("volume", wintypes.DWORD),
            ("size_high", wintypes.DWORD), ("size_low", wintypes.DWORD),
            ("links", wintypes.DWORD), ("index_high", wintypes.DWORD),
            ("index_low", wintypes.DWORD),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_dir = k32.CreateFileW
    open_dir.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                         wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_dir.restype = wintypes.HANDLE
    info_handle = k32.GetFileInformationByHandle
    info_handle.argtypes = [wintypes.HANDLE, ctypes.POINTER(Info)]
    info_handle.restype = wintypes.BOOL
    close = k32.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    invalid_handle = ctypes.c_void_p(-1).value
    handles = []
    try:
        for part in (*reversed(path.parents), path):
            # FILE_LIST_DIRECTORY (1) participates in Windows sharing checks.
            # Zero access or FILE_READ_ATTRIBUTES alone permits rename on NTFS
            # despite omitting FILE_SHARE_DELETE (measured in regression).
            handle = open_dir(str(part), 0x1, 0x1 | 0x2, None, 3,
                              0x02000000 | 0x00200000, None)
            if handle is None or handle == invalid_handle:
                raise ValueError("无法安全锁定文件夹，请检查访问权限后重试")
            handles.append(handle)
            info = Info()
            if not info_handle(handle, ctypes.byref(info)):
                raise ValueError("无法检查文件夹安全属性")
            if info.attributes & 0x400 or not info.attributes & 0x10:
                raise ValueError("导出不支持符号链接、连接点或非目录路径")
        yield
    finally:
        for handle in reversed(handles):
            close(handle)


def _assert_directory(directory: Path, expected: tuple[int, int]) -> None:
    current = check_path_components(directory)
    st = current.lstat()
    if not stat.S_ISDIR(st.st_mode) or _reparse(st) or _identity(st) != expected:
        raise ValueError("导出目录已变化，请重新选择并重试")


def _same_temp(path: Path, expected: tuple[int, int]) -> bool:
    try:
        st = path.lstat()
        return stat.S_ISREG(st.st_mode) and not _reparse(st) and _identity(st) == expected
    except OSError:
        return False


def _publish(temp: Path, directory: Path, filename: str, directory_id: tuple[int, int],
             temp_id: tuple[int, int], cancel) -> Path:
    stem, ext = os.path.splitext(filename)
    for i in range(1, 10001):
        _check_cancel(cancel)
        _assert_directory(directory, directory_id)
        if not _same_temp(temp, temp_id):
            raise ValueError("导出临时文件已变化，请重试")
        dest = directory / (filename if i == 1 else f"{stem} ({i}){ext}")
        try:
            # Windows rename never overwrites an existing target. POSIX
            # rename would overwrite, so use atomic hard-link publication.
            if os.name == "nt":
                os.rename(temp, dest)
            else:
                os.link(temp, dest, follow_symlinks=False)
            return dest
        except FileExistsError:
            continue
        except OSError:
            # Windows may report access denied for an existing directory
            # or locked collision. It must never become an overwrite.
            if os.path.lexists(dest):
                continue
            raise
    raise ValueError("同名文件过多，请更换导出名称或文件夹")


def copy_output(source: Path, directory: Path, name: str, *, cancel=None, on_progress=None) -> Path:
    """Copy a trusted output file without replacing any existing destination.

    Publish only after full byte-count and SHA-256 verification. The source
    is read-only, and an interrupted copy cleans up only its own temporary
    file. on_progress receives (bytes_copied, total_bytes).
    """
    _check_cancel(cancel)
    source, source_stat = _source_info(Path(source))
    name = _safe_name(name, source.suffix)
    directory = check_path_components(directory)
    if not directory.is_dir():
        raise ValueError("请选择有效的导出文件夹")

    with ExitStack() as stack:
        stack.enter_context(_guard_directories(source.parent))
        stack.enter_context(_guard_directories(directory))
        directory = validate_destination(directory, required_bytes=source_stat.st_size)
        directory_id = _identity(directory.lstat())
        _assert_directory(directory, directory_id)
        _check_cancel(cancel)
        temp = directory / f".pianforge-export-{uuid.uuid4().hex}.part"
        temp_id = None
        try:
            digest = hashlib.sha256()
            copied = 0
            with source.open("rb") as reader:
                if _signature(os.fstat(reader.fileno())) != _signature(source_stat):
                    raise ValueError("源视频已变化，请重新选择后重试")
                _assert_directory(directory, directory_id)
                with temp.open("xb") as writer:
                    temp_id = _identity(os.fstat(writer.fileno()))
                    _assert_directory(directory, directory_id)
                    if not _same_temp(temp, temp_id):
                        raise ValueError("导出临时文件已变化，请重试")
                    while True:
                        _check_cancel(cancel)
                        chunk = reader.read(_CHUNK_SIZE)
                        if not chunk:
                            break
                        writer.write(chunk)
                        digest.update(chunk)
                        copied += len(chunk)
                        if on_progress is not None:
                            on_progress(copied, source_stat.st_size)
                    writer.flush()
                    os.fsync(writer.fileno())
                if _signature(os.fstat(reader.fileno())) != _signature(source_stat):
                    raise ValueError("源视频在导出期间发生变化")
            if copied != source_stat.st_size:
                raise ValueError("导出文件大小校验不一致")
            _check_cancel(cancel)
            _assert_directory(directory, directory_id)
            if not _same_temp(temp, temp_id):
                raise ValueError("导出临时文件已变化，请重试")
            verified = hashlib.sha256()
            verified_count = 0
            with temp.open("rb") as reader:
                if _identity(os.fstat(reader.fileno())) != temp_id:
                    raise ValueError("导出临时文件已变化，请重试")
                while True:
                    _check_cancel(cancel)
                    chunk = reader.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    verified.update(chunk)
                    verified_count += len(chunk)
            if verified_count != copied or verified.digest() != digest.digest():
                raise ValueError("导出文件内容校验失败，请重试")
            _, latest = _source_info(source)
            if _signature(latest) != _signature(source_stat):
                raise ValueError("源视频在导出期间发生变化")
            _check_cancel(cancel)
            if copied == 0 and on_progress is not None:
                on_progress(0, 0)
            result = _publish(temp, directory, name, directory_id, temp_id, cancel)
            return result
        finally:
            # After Windows publication the temp path no longer exists. On
            # POSIX remove the private hard-link only; never touch the result.
            if temp_id is not None:
                try:
                    _assert_directory(directory, directory_id)
                    if _same_temp(temp, temp_id):
                        temp.unlink()
                except (ValueError, OSError):
                    # A moved directory cannot be blindly followed to delete
                    # a file. Prefer leaving a clearly private .part artifact.
                    pass


@dataclass
class _Batch:
    id: str
    directory: Path
    requests: list[dict]
    items: list[dict]
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    cancel_flag: threading.Event = field(default_factory=threading.Event)


def _public_error(exc: Exception, source: Path) -> str:
    if isinstance(exc, PermissionError):
        return "导出失败：文件夹或视频不可访问，请检查权限"
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC:
            return "导出失败：磁盘空间不足"
        if isinstance(exc, FileNotFoundError):
            return "导出失败：视频或目标文件夹不存在"
        return "导出失败：文件读写异常，请检查磁盘和权限"
    if isinstance(exc, ValueError):
        msg = str(exc)
        for raw in {str(source), source.as_posix()}:
            msg = msg.replace(raw, "源视频")
        return msg
    return "导出失败，请重试"


class ExportManager:
    """Single-worker queue. Public snapshots contain no internal source paths."""

    def __init__(self):
        self._lock = threading.RLock()
        self._jobs: dict[str, _Batch] = {}
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pianforge-export")
        self._closed = False

    @staticmethod
    def _snapshot(batch: _Batch) -> dict:
        counts = {state: 0 for state in ("queued", "running", "done", "failed", "cancelled")}
        for item in batch.items:
            counts[item["status"]] += 1
        total = len(batch.items)
        if counts["running"]:
            status = "running"
        elif counts["queued"]:
            status = "queued"
        elif counts["failed"]:
            status = "failed"
        elif counts["cancelled"]:
            status = "cancelled"
        else:
            status = "completed"
        return {
            "id": batch.id, "directory": str(batch.directory), "status": status,
            "created_at": batch.created_at, "updated_at": batch.updated_at,
            "total": total, **counts,
            "progress": round(sum(item["progress"] for item in batch.items) / total, 2),
            "items": [dict(item) for item in batch.items],
        }

    def _lookup(self, ident: str) -> _Batch:
        return self._jobs[ident]

    def start(self, items: list[dict], directory: Path) -> dict:
        if not items:
            raise ValueError("请先选择要导出的视频")
        directory = validate_destination(directory)
        requests, public = [], []
        seen = set()
        for item in items:
            source = Path(item["source"])
            job_id, idx = str(item["job_id"]), int(item["idx"])
            if (job_id, idx) in seen:
                raise ValueError("导出列表不能包含重复视频")
            seen.add((job_id, idx))
            name = _safe_name(item["name"], source.suffix)
            requests.append({"source": source, "name": name})
            public.append({
                "job_id": job_id, "idx": idx, "name": name, "status": "queued",
                "progress": 0.0, "error": "", "output_name": None,
                "bytes": 0, "bytes_copied": 0, "total_bytes": 0,
            })
        with self._lock:
            if self._closed:
                raise RuntimeError("导出服务已关闭")
            batch = _Batch(uuid.uuid4().hex, directory, requests, public)
            self._jobs[batch.id] = batch
            self._pool.submit(self._run, batch)
            return self._snapshot(batch)

    def get(self, ident: str) -> dict:
        with self._lock:
            return self._snapshot(self._lookup(ident))

    def _cancel_locked(self, batch: _Batch) -> None:
        batch.cancel_flag.set()
        for item in batch.items:
            if item["status"] == "queued":
                item.update(status="cancelled", progress=100, error="导出已取消")
        batch.updated_at = time.time()

    def cancel(self, ident: str) -> dict:
        with self._lock:
            batch = self._lookup(ident)
            self._cancel_locked(batch)
            return self._snapshot(batch)

    def retry(self, ident: str) -> dict:
        with self._lock:
            batch = self._lookup(ident)
            if self._closed:
                raise RuntimeError("导出服务已关闭")
            if any(i["status"] not in _TERMINAL for i in batch.items):
                raise RuntimeError("导出仍在进行，完成或取消后才能重试")
            retry = [i for i in batch.items if i["status"] in {"failed", "cancelled"}]
            if retry:
                batch.cancel_flag = threading.Event()
                for item in retry:
                    item.update(status="queued", progress=0.0, error="", output_name=None,
                                bytes=0, bytes_copied=0, total_bytes=0)
                batch.updated_at = time.time()
                self._pool.submit(self._run, batch)
            return self._snapshot(batch)

    def _run(self, batch: _Batch) -> None:
        with self._lock:
            cancel = batch.cancel_flag
            positions = [n for n, i in enumerate(batch.items) if i["status"] == "queued"]
        for n in positions:
            with self._lock:
                if batch.cancel_flag is not cancel:
                    return
                item = batch.items[n]
                if item["status"] != "queued":
                    continue
                if cancel.is_set():
                    item.update(status="cancelled", progress=100, error="导出已取消")
                    batch.updated_at = time.time()
                    continue
                item.update(status="running", error="")
                batch.updated_at = time.time()
                private = batch.requests[n]
                source = private["source"]

            def progress(copied: int, total: int) -> None:
                with self._lock:
                    item.update(bytes=copied, bytes_copied=copied, total_bytes=total,
                                progress=round(min(99.0, copied * 100 / max(1, total)), 2))
                    batch.updated_at = time.time()

            try:
                result = copy_output(source, batch.directory, private["name"], cancel=cancel,
                                     on_progress=progress)
                with self._lock:
                    item.update(status="done", progress=100, output_name=result.name, error="")
            except ExportCancelled:
                with self._lock:
                    item.update(status="cancelled", progress=100, error="导出已取消")
            except Exception as exc:
                with self._lock:
                    item.update(status="failed", progress=100, error=_public_error(exc, source))
            finally:
                with self._lock:
                    batch.updated_at = time.time()

    def shutdown(self, wait: bool = True) -> None:
        with self._lock:
            self._closed = True
            for batch in self._jobs.values():
                if any(i["status"] not in _TERMINAL for i in batch.items):
                    self._cancel_locked(batch)
        self._pool.shutdown(wait=wait, cancel_futures=True)
