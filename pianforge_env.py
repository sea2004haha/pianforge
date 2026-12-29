"""PianForge runtime environment checks and self-installers (stdlib only).

This module is safe to import before third-party packages are installed, so it
is shared by ``scripts/bootstrap.py`` (pre-launch setup), the web API
(``/api/environment``) and ``scripts/fetch_models.py``.
"""
from __future__ import annotations

import copy
import functools
import hashlib
import importlib
import importlib.metadata
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent
REQUIREMENTS_FILE = ROOT / "requirements.txt"
MIN_PYTHON = (3, 11)
MIN_PYTHON_TEXT = "3.11"

# Keep this list in display order. Pins live in requirements.txt (single source).
PACKAGES = [
    {"id": "fastapi", "pip_name": "fastapi", "import_names": ["fastapi"], "label": "FastAPI Web 框架", "group": "core"},
    {"id": "uvicorn", "pip_name": "uvicorn", "import_names": ["uvicorn"], "label": "Uvicorn 本地服务", "group": "core"},
    {"id": "python-multipart", "pip_name": "python-multipart", "import_names": ["python_multipart", "multipart"], "label": "表单与文件上传解析", "group": "core"},
    {"id": "numpy", "pip_name": "numpy", "import_names": ["numpy"], "label": "NumPy 数值计算", "group": "core"},
    {"id": "opencv-python", "pip_name": "opencv-python", "import_names": ["cv2"], "label": "OpenCV 图像与视频处理", "group": "core"},
    {"id": "pillow", "pip_name": "pillow", "import_names": ["PIL"], "label": "Pillow 图像合成", "group": "core"},
    {"id": "paddlepaddle", "pip_name": "paddlepaddle", "import_names": ["paddle"], "label": "PaddlePaddle 推理引擎", "group": "ai"},
    {"id": "paddleocr", "pip_name": "paddleocr", "import_names": ["paddleocr"], "label": "PaddleOCR 文字识别", "group": "ai"},
    {"id": "rembg", "pip_name": "rembg", "import_names": ["rembg"], "label": "rembg 通用抠图", "group": "ai"},
    {"id": "onnxruntime", "pip_name": "onnxruntime", "import_names": ["onnxruntime"], "label": "ONNX Runtime 模型推理", "group": "ai"},
    {"id": "faster-whisper", "pip_name": "faster-whisper", "import_names": ["faster_whisper"], "label": "faster-whisper 语音转写", "group": "ai"},
    {"id": "edge-tts", "pip_name": "edge-tts", "import_names": ["edge_tts"], "label": "Edge TTS 中文配音", "group": "ai"},
]

GROUPS = [
    {"id": "core", "title": "核心服务", "description": "启动 Web 界面、上传素材和读写图像必需。", "required": True},
    {"id": "tools", "title": "媒体工具", "description": "视频探测、音轨处理和成片编码；Windows 可由软件自动下载。", "required": True},
    {"id": "ai", "title": "拆层与重炼组件", "description": "准备模板、OCR、ASR 与配音需要；缺失时对应功能不可用。", "required": False},
    {"id": "models", "title": "本地 AI 模型", "description": "主体轮廓分析与换背景抠像权重；只下载到本机 models/，不上传视频。", "required": False},
]

MODELS = {
    "birefnet": {
        "id": "birefnet",
        "filename": "birefnet_lite.onnx",
        "name": "BiRefNet-Lite 轮廓分析",
        "detail": "birefnet_lite.onnx（约 214MB，仅模板准备阶段分析用）",
        "url": "https://huggingface.co/onnx-community/BiRefNet_lite-ONNX/resolve/main/onnx/model.onnx?download=true",
        "sha256": "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333",
        "size": 224005088,
    },
    "bgm": {
        "id": "bgm",
        "filename": "bgm_hd.onnx",
        "name": "BackgroundMattingV2-HD 抠像",
        "detail": "bgm_hd.onnx（约 19MB，换背景抠像用）",
        "url": "https://huggingface.co/onnx-community/BackgroundMattingV2-hd/resolve/main/onnx/model.onnx?download=true",
        "sha256": "6d6c3fbecbc330d070c3d89c7542ef476f849e7d5e7e8c914f85ba5730d744dd",
        "size": 20007646,
    },
}

FFMPEG_WIN_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
FFMPEG_WIN_CHECKSUM_URL = FFMPEG_WIN_URL + ".sha256"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def models_dir() -> Path:
    return Path(os.environ.get("PIANFORGE_MODELS", str(ROOT / "models")))


def tools_dir() -> Path:
    return Path(os.environ.get("PIANFORGE_TOOLS", str(ROOT / "data" / "tools")))


def requirement_map() -> dict[str, str]:
    """pip_name (lowercase) -> exact requirement line from requirements.txt."""
    out: dict[str, str] = {}
    if not REQUIREMENTS_FILE.exists():
        return out
    for raw in REQUIREMENTS_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        match = re.match(r"^([A-Za-z0-9_.\-]+)", line)
        if match:
            out[match.group(1).lower()] = line
    return out


def package_specs(package_ids: list[str] | None = None) -> list[str]:
    reqs = requirement_map()
    wanted = set(package_ids) if package_ids is not None else None
    specs = []
    for pkg in PACKAGES:
        if wanted is not None and pkg["id"] not in wanted:
            continue
        specs.append(reqs.get(pkg["pip_name"].lower(), pkg["pip_name"]))
    return specs


def _find_spec(names: list[str]) -> str | None:
    for name in names:
        try:
            if importlib.util.find_spec(name) is not None:
                return name
        except (ImportError, AttributeError, ValueError):
            continue
    return None


def _installed_version(pip_name: str) -> str | None:
    try:
        return importlib.metadata.version(pip_name)
    except importlib.metadata.PackageNotFoundError:
        return None
    except Exception:
        return None


def _resolve_executable(candidate: str | os.PathLike | None) -> str | None:
    if not candidate:
        return None
    text = str(candidate)
    path = Path(text)
    if path.is_file():
        return str(path.resolve())
    return shutil.which(text)


def resolve_tool(name: str, base_tools_dir: Path | None = None) -> str | None:
    """Resolve ffmpeg/ffprobe: env override -> tools dir -> PATH."""
    key = "PIANFORGE_FFMPEG" if name == "ffmpeg" else "PIANFORGE_FFPROBE"
    suffix = ".exe" if os.name == "nt" else ""
    local_dir = Path(base_tools_dir) if base_tools_dir else tools_dir()
    candidates = [
        os.environ.get(key),
        local_dir / "ffmpeg" / "bin" / f"{name}{suffix}",
        local_dir / f"{name}{suffix}",
        name,
    ]
    for candidate in candidates:
        found = _resolve_executable(candidate)
        if found:
            return found
    return None


def run_tool_version(path: str, timeout: float = 6.0) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            [path, "-version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=timeout, creationflags=_NO_WINDOW,
        )
        first = proc.stdout.decode("utf-8", "replace").splitlines()
        text = first[0].strip() if first else ""
        return proc.returncode == 0, text[:160]
    except Exception as exc:
        return False, str(exc)


def tool_status(name: str, base_tools_dir: Path | None = None) -> dict:
    path = resolve_tool(name, base_tools_dir)
    available, version = (run_tool_version(path) if path else (False, "未找到可执行文件"))
    return {
        "path": path,
        "available": available,
        "version": version if available else "",
        "error": "" if available else version,
    }


MODEL_OVERRIDE_ENV = {"birefnet": "PIANFORGE_BIREFNET_PATH", "bgm": "PIANFORGE_BGM_PATH"}


@functools.lru_cache(maxsize=24)
def _cached_model_hash(path: str, size: int, mtime_ns: int, ctime_ns: int) -> str:
    return sha256_file(Path(path))


def verified_model_path(key: str, path: Path) -> bool:
    try:
        stat = path.stat()
        expected = MODELS[key]
        return (path.is_file() and stat.st_size == expected["size"]
                and _cached_model_hash(str(path.resolve()), stat.st_size,
                                       stat.st_mtime_ns, stat.st_ctime_ns) == expected["sha256"])
    except (OSError, ValueError):
        return False


def model_path(key: str, base_models_dir: Path | None = None) -> Path:
    # A discovered shared model is read-only. Validate every resolution (hash
    # cache keyed by file stat); invalid/missing shared path falls back to the
    # isolated installed model directory, never gets repaired in place.
    folder = Path(base_models_dir) if base_models_dir else models_dir()
    if base_models_dir is None:
        override = os.environ.get(MODEL_OVERRIDE_ENV[key])
        if override:
            path = Path(override)
            if path.is_absolute() and verified_model_path(key, path):
                return path
    return folder / MODELS[key]["filename"]


def model_available(key: str, base_models_dir: Path | None = None) -> bool:
    return verified_model_path(key, model_path(key, base_models_dir))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_model(key: str, path: Path) -> tuple[bool, str]:
    expected = MODELS[key]
    if not path.is_file():
        return False, "missing"
    size = path.stat().st_size
    if size != expected["size"]:
        return False, f"size {size} != {expected['size']}"
    actual = sha256_file(path)
    if actual != expected["sha256"]:
        return False, f"sha256 {actual} != {expected['sha256']}"
    return True, actual


def environment_report(base_models_dir: Path | None = None, base_tools_dir: Path | None = None) -> dict:
    """Return a fast, side-effect-free environment report for CLI/UI."""
    py_version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    python_ok = sys.version_info >= MIN_PYTHON
    reqs = requirement_map()
    items: list[dict] = []

    for pkg in PACKAGES:
        spec_name = _find_spec(pkg["import_names"])
        version = _installed_version(pkg["pip_name"])
        installed = spec_name is not None
        items.append({
            "id": f"pkg:{pkg['id']}", "kind": "package", "key": pkg["id"], "group": pkg["group"],
            "name": pkg["label"], "detail": reqs.get(pkg["pip_name"].lower(), pkg["pip_name"]),
            "ok": installed, "version": version or "", "path": "", "installable": True,
            "error": "" if installed else "Python 包未安装",
        })

    for key, label in (("ffmpeg", "FFmpeg 媒体编码器"), ("ffprobe", "ffprobe 媒体探测")):
        info = tool_status(key, base_tools_dir)
        items.append({
            "id": f"tool:{key}", "kind": "tool", "key": key, "group": "tools",
            "name": label, "detail": info["path"] or "PATH 与本机工具目录均未找到",
            "ok": info["available"], "version": info["version"], "path": info["path"] or "",
            "installable": os.name == "nt",
            "error": "" if info["available"] else (info["error"] or "未找到"),
        })

    for key, model in MODELS.items():
        path = model_path(key, base_models_dir)
        ok = model_available(key, base_models_dir)
        items.append({
            "id": f"model:{key}", "kind": "model", "key": key, "group": "models",
            "name": model["name"], "detail": model["detail"],
            "ok": ok, "version": f"{model['size'] / 1048576:.0f} MB" if ok else "",
            "path": str(path) if ok else "", "installable": True,
            "error": "" if ok else "模型文件缺失或 SHA-256 完整性校验失败",
        })

    group_defs = list(GROUPS)
    if os.environ.get("PIANFORGE_DESKTOP") == "1":
        from scripts import desktop_prepare as dprep
        group_defs.append({"id": "caches", "title": "完整拆解所需模型",
                           "description": "可选：文字识别、语音转写和手动抠图模型缓存；缺失时可一键下载。安装器会实际加载、复检。", "required": False})
        for key, name in dprep.CACHE_LABELS.items():
            ok = dprep.cache_status(key)
            items.append({"id": f"cache:{key}", "kind": "cache", "key": key, "group": "caches",
                          "name": name, "detail": "本地模型缓存（离线检测）", "ok": ok,
                          "version": "已缓存" if ok else "", "path": "", "installable": True,
                          "error": "" if ok else "完整功能需要此模型；可重新安装缺失模型"})
    groups = []
    for meta in group_defs:
        grouped = [it for it in items if it["group"] == meta["id"]]
        for it in grouped:
            it["required"] = bool(meta["required"])
        missing = sum(1 for it in grouped if not it["ok"])
        groups.append({
            "id": meta["id"], "title": meta["title"], "description": meta["description"],
            "required": meta["required"], "ok": missing == 0, "missing": missing,
            "total": len(grouped), "items": grouped,
        })

    missing_total = sum(1 for it in items if not it["ok"])
    required_missing = sum(1 for it in items if not it["ok"] and it["required"])
    if not python_ok:
        required_missing += 1
    ready = python_ok and missing_total == 0
    launch_ready = python_ok and required_missing == 0
    return {
        "ok": ready, "ready": ready, "launch_ready": launch_ready,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "python": {"version": py_version, "ok": python_ok, "min": MIN_PYTHON_TEXT,
                   "executable": sys.executable},
        "summary": {
            "total": len(items), "ok": len(items) - missing_total, "missing": missing_total,
            "required_missing": required_missing, "groups": len(groups),
        },
        "groups": groups, "items": items,
        "models_dir": str(Path(base_models_dir) if base_models_dir else models_dir()),
        "tools_dir": str(Path(base_tools_dir) if base_tools_dir else tools_dir()),
    }


def _emit(log, line: str) -> None:
    if log is not None:
        log(str(line).rstrip())


def run_pip_install(specs: list[str], log=None, index_url: str | None = None, timeout: float = 1800) -> bool:
    """Run pip in the current interpreter and stream its output to ``log``."""
    if not specs:
        return True
    if os.environ.get("PIANFORGE_DESKTOP") == "1" and sys.prefix == sys.base_prefix:
        _emit(log, "[FAIL] 桌面版必须在片炉专用虚拟环境安装依赖；已保护系统 Python 不被修改")
        return False
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
           "--progress-bar", "off", "--timeout", "30", "--retries", "2"]
    if index_url:
        cmd += ["--index-url", index_url]
    cmd += list(specs)
    shown = list(cmd)
    if "--index-url" in shown:
        shown[shown.index("--index-url") + 1] = "<configured index>"
    _emit(log, "$ " + " ".join(shown))
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=_NO_WINDOW,
        )
    except Exception as exc:
        _emit(log, f"[FAIL] 无法启动 pip：{exc}")
        return False
    # A blocking stdout iterator before wait() made the timeout ineffective
    # when pip hung without emitting a line. Drain concurrently with the timer.
    def drain_output():
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                _emit(log, line)
        except (OSError, ValueError):
            pass

    reader = threading.Thread(target=drain_output, daemon=True, name="pianforge-pip-log")
    reader.start()
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        reader.join(timeout=1)
        _emit(log, f"[FAIL] pip 安装超时（{timeout:g}s）；请检查网络、磁盘空间后重试")
        return False
    reader.join(timeout=2)
    if code == 0:
        importlib.invalidate_caches()
        _emit(log, "[ok] Python 组件安装完成")
        return True
    _emit(log, f"[FAIL] pip 退出码 {code}")
    return False


def install_requirements(log=None, index_url: str | None = None) -> bool:
    return run_pip_install(["-r", str(REQUIREMENTS_FILE)], log=log, index_url=index_url)


def _download_file(url: str, target: Path, log=None, expected_size: int | None = None, timeout: float = 120) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "PianForge-installer/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, part.open("wb") as out:
            total = int(response.headers.get("Content-Length") or expected_size or 0)
            written = 0
            last_report = 0
            while True:
                chunk = response.read(1024 * 512)
                if not chunk:
                    break
                out.write(chunk)
                written += len(chunk)
                if written - last_report >= 8 * 1024 * 1024 or (total and written == total):
                    last_report = written
                    if total:
                        _emit(log, f"  下载 {written / 1048576:.1f}/{total / 1048576:.1f} MB（{written * 100 // total}%）")
                    else:
                        _emit(log, f"  已下载 {written / 1048576:.1f} MB")
        part.replace(target)
    except Exception:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def install_models(keys: list[str] | None = None, base_models_dir: Path | None = None, log=None) -> bool:
    """Download model weights, verify SHA-256, and keep partial files out of the target name."""
    folder = Path(base_models_dir) if base_models_dir else models_dir()
    selected = list(keys) if keys is not None else list(MODELS)
    all_ok = True
    for key in selected:
        if key not in MODELS:
            _emit(log, f"[FAIL] 未知模型：{key}")
            all_ok = False
            continue
        expected = MODELS[key]
        target = folder / expected["filename"]
        resolved = model_path(key, base_models_dir)
        if resolved != target and verified_model_path(key, resolved):
            _emit(log, f"[ok] {expected['name']} 复用现有已校验模型（只读）：{resolved}")
            continue
        if target.is_file():
            ok, info = verify_model(key, target)
            if ok:
                _emit(log, f"[ok] {expected['name']} 已存在：{target}")
                continue
            _emit(log, f"[warn] {expected['name']} 已存在但校验失败（{info}），重新下载")
        _emit(log, f"正在下载 {expected['name']}（{expected['size'] / 1048576:.0f} MB）…")
        # Never replace a live model until the complete candidate is verified.
        candidate = target.with_name(f"{target.name}.{uuid.uuid4().hex}.download")
        try:
            _download_file(expected["url"], candidate, log=log, expected_size=expected["size"])
            ok, info = verify_model(key, candidate)
            if not ok:
                _emit(log, f"[FAIL] {expected['name']} 校验失败：{info}")
                all_ok = False
                continue
            candidate.replace(target)
            _emit(log, f"[ok] {expected['name']} 下载并校验完成（SHA-256 {info[:12]}…）")
        except Exception as exc:
            _emit(log, f"[FAIL] {expected['name']} 下载失败：{exc}；检查网络后重试")
            all_ok = False
        finally:
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass
    return all_ok


def _extract_ffmpeg_archive(zip_path: Path, base_tools_dir: Path, log=None) -> list[Path]:
    """Extract only ffmpeg.exe/ffprobe.exe from a BtbN/gyan style zip."""
    bin_dir = Path(base_tools_dir) / "ffmpeg" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    wanted = {"ffmpeg.exe", "ffprobe.exe"}
    found: set[str] = set()
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            normalized = info.filename.replace("\\", "/")
            base = PurePosixPath(normalized).name.lower()
            if base in wanted and "/bin/" in f"/{normalized.lower()}":
                out = bin_dir / base
                with archive.open(info) as src, out.open("wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                found.add(base)
                _emit(log, f"  已解压 {base} -> {out}")
    missing = sorted(wanted - found)
    if missing:
        raise RuntimeError("FFmpeg 压缩包缺少：" + "、".join(missing))
    return [bin_dir / name for name in sorted(found)]


def _ffmpeg_expected_checksum() -> str:
    """The build publisher's HTTPS checksum for exactly the downloaded ZIP."""
    req = urllib.request.Request(FFMPEG_WIN_CHECKSUM_URL,
                                 headers={"User-Agent": "PianForge-installer/1.0"})
    with urllib.request.urlopen(req, timeout=30) as response:
        raw = response.read(4097)
    if len(raw) > 4096:
        raise RuntimeError("FFmpeg SHA-256 校验文件异常")
    match = re.search(r"\b[0-9a-fA-F]{64}\b", raw.decode("ascii", "replace"))
    if not match:
        raise RuntimeError("FFmpeg 官方 SHA-256 校验文件不可识别")
    return match.group(0).lower()


def install_ffmpeg(base_tools_dir: Path | None = None, log=None) -> bool:
    """Windows: download a static FFmpeg essentials build into tools dir."""
    if os.name != "nt":
        _emit(log, "[i] 自动下载 FFmpeg 仅支持 Windows；Linux/macOS 请用系统包管理器安装 ffmpeg（需同时提供 ffprobe）。")
        return False
    folder = Path(base_tools_dir) if base_tools_dir else tools_dir()
    download_dir = folder / "ffmpeg" / "_download"
    download_dir.mkdir(parents=True, exist_ok=True)
    archive_path = download_dir / "ffmpeg-essentials.zip"
    _emit(log, f"正在下载 FFmpeg 静态包（约 100MB）：{FFMPEG_WIN_URL}")
    try:
        expected_hash = _ffmpeg_expected_checksum()
        _download_file(FFMPEG_WIN_URL, archive_path, log=log, timeout=180)
        if sha256_file(archive_path) != expected_hash:
            raise RuntimeError("FFmpeg 下载与发布方 SHA-256 不符；请重试")
        _emit(log, "[ok] FFmpeg ZIP 发布方 SHA-256 校验通过")
        _extract_ffmpeg_archive(archive_path, folder, log=log)
        ffmpeg = folder / "ffmpeg" / "bin" / "ffmpeg.exe"
        ffprobe = folder / "ffmpeg" / "bin" / "ffprobe.exe"
        for exe in (ffmpeg, ffprobe):
            ok, version = run_tool_version(str(exe))
            if not ok:
                _emit(log, f"[FAIL] {exe.name} 无法运行：{version}")
                return False
            _emit(log, f"  {exe.name}: {version}")
        _emit(log, f"[ok] FFmpeg 工具已安装到 {folder / 'ffmpeg' / 'bin'}")
        return True
    except Exception as exc:
        _emit(log, f"[FAIL] FFmpeg 自动安装失败：{exc}")
        _emit(log, "[i] 也可手动安装 FFmpeg 并加入 PATH，或设置 PIANFORGE_FFMPEG / PIANFORGE_FFPROBE。")
        return False
    finally:
        try:
            if archive_path.exists():
                archive_path.unlink()
            if download_dir.exists() and not any(download_dir.iterdir()):
                download_dir.rmdir()
        except OSError:
            pass


class InstallManager:
    """One-at-a-time background installer used by the local web API."""

    def __init__(self, refresh_callback=None, base_models_dir: Path | None = None,
                 base_tools_dir: Path | None = None, index_url: str | None = None):
        self._lock = threading.RLock()
        self._jobs: dict[str, dict] = {}
        self._active_id: str | None = None
        self._refresh_callback = refresh_callback
        self._base_models_dir = base_models_dir
        self._base_tools_dir = base_tools_dir
        self._index_url = index_url if index_url is not None else os.environ.get("PIANFORGE_PIP_INDEX_URL")

    def _report(self) -> dict:
        return environment_report(self._base_models_dir, self._base_tools_dir)

    def _log(self, job_id: str, line: str) -> None:
        text = str(line).rstrip()[:2000]
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            logs = job["logs"]
            logs.append(text)
            if len(logs) > 800:
                del logs[: len(logs) - 800]

    def snapshot(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return copy.deepcopy(job) if job else None

    def active_job(self) -> dict | None:
        with self._lock:
            if self._active_id:
                return self.snapshot(self._active_id)
        return None

    def payload(self) -> dict:
        report = self._report()
        report["active_job"] = self.active_job()
        report["job_limits"] = {"one_at_a_time": True, "index_url_configured": bool(self._index_url)}
        return report

    def start(self, targets: list[str] | None = None) -> tuple[dict, bool]:
        """Start installing missing targets (ids like pkg:rembg). Returns (job, started)."""
        with self._lock:
            if self._active_id:
                active = self.snapshot(self._active_id)
                if active and active["status"] in ("queued", "running"):
                    return active, False
            report = self._report()
            wanted = set(targets) if targets else None
            plan = []
            for item in report["items"]:
                if item["ok"] or not item["installable"]:
                    continue
                if wanted is not None and item["id"] not in wanted:
                    continue
                plan.append({"id": item["id"], "kind": item["kind"], "key": item["key"], "name": item["name"]})
            now = time.time()
            job_id = "env_" + uuid.uuid4().hex[:10]
            ready = bool(report["ready"])
            job = {
                "id": job_id, "kind": "environment",
                "status": "queued" if plan else ("done" if ready else "failed"),
                "stage": "排队中" if plan else ("无需安装" if ready else "需要手动处理"), "pct": 0 if plan else 100,
                "logs": [], "plan": plan, "error": None, "result": None,
                "created_at": now, "started_at": None, "finished_at": None if plan else now,
            }
            self._jobs[job_id] = job
            if not plan:
                if ready:
                    job["logs"].append("全部组件已就绪，无需安装。")
                else:
                    job["error"] = "没有可自动安装的缺失项；请检查 Python 版本或手动安装媒体工具。"
                    job["logs"].append(job["error"])
                job["result"] = {"report": report}
                return copy.deepcopy(job), False
            self._active_id = job_id
            thread = threading.Thread(target=self._run, args=(job_id, plan, report), daemon=True, name=f"pianforge-{job_id}")
            thread.start()
            return copy.deepcopy(job), True

    def _run(self, job_id: str, plan: list[dict], before: dict) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.update(status="running", stage="准备安装", started_at=time.time())
        self._log(job_id, "开始自动安装缺失组件：" + "、".join(x["name"] for x in plan))
        phases: list[tuple[str, list[dict]]] = []
        for kind, label in (("package", "安装 Python 组件"), ("tool", "安装媒体工具 FFmpeg"), ("model", "下载本地 AI 模型"), ("cache", "下载完整拆解模型")):
            subset = [x for x in plan if x["kind"] == kind]
            if subset:
                phases.append((kind, subset))
        errors: list[str] = []
        try:
            for index, (kind, subset) in enumerate(phases):
                stage = {"package": "安装 Python 组件", "tool": "安装媒体工具 FFmpeg", "model": "下载本地 AI 模型", "cache": "下载完整拆解模型"}[kind]
                with self._lock:
                    self._jobs[job_id]["stage"] = stage
                self._log(job_id, f"—— {stage}（{index + 1}/{len(phases)}）——")
                if kind == "package":
                    specs = package_specs([x["key"] for x in subset])
                    ok = run_pip_install(specs, log=lambda line: self._log(job_id, line), index_url=self._index_url)
                elif kind == "tool":
                    ok = install_ffmpeg(self._base_tools_dir, log=lambda line: self._log(job_id, line))
                    if ok and self._refresh_callback:
                        try:
                            self._refresh_callback()
                        except Exception as exc:
                            self._log(job_id, f"[warn] 刷新媒体工具路径失败：{exc}")
                elif kind == "model":
                    ok = install_models([x["key"] for x in subset], base_models_dir=self._base_models_dir,
                                        log=lambda line: self._log(job_id, line))
                else:
                    from scripts import desktop_prepare as dprep
                    results = []
                    for entry in subset:
                        # The model subprocess owns download/inference, and its
                        # output stays in the installer/server log. UI gets
                        # meaningful phase boundaries even when downloads are long.
                        self._log(job_id, "正在下载并复检：" + entry["name"])
                        loaded = dprep.prepare_cache(entry["key"])
                        results.append(loaded)
                        self._log(job_id, ("[ok] " if loaded else "[FAIL] ") + entry["name"])
                    ok = all(results)
                if not ok:
                    errors.append(stage)
                with self._lock:
                    self._jobs[job_id]["pct"] = int((index + 1) / max(1, len(phases)) * 100)
            report = self._report()
            missing = report["summary"]["missing"]
            with self._lock:
                job = self._jobs[job_id]
                job["result"] = {"report": report, "before_missing": before["summary"]["missing"]}
                job["pct"] = 100
                job["finished_at"] = time.time()
                if report["ready"]:
                    job["status"] = "done"
                    job["stage"] = "全部组件就绪"
                    job["error"] = None
                    self._log(job_id, "[ok] 环境复检通过，全部组件已就绪。")
                else:
                    job["status"] = "failed"
                    job["stage"] = f"仍有 {missing} 项未就绪"
                    failed = "、".join(errors) if errors else "部分组件未通过复检"
                    job["error"] = f"{failed}；仍有 {missing} 项未就绪，请查看安装日志"
                    self._log(job_id, "[FAIL] " + job["error"])
        except Exception as exc:
            self._log(job_id, f"[FAIL] 安装过程异常：{exc}")
            report = self._report()
            with self._lock:
                job = self._jobs[job_id]
                job.update(status="failed", stage="安装异常", pct=100, finished_at=time.time(),
                           error=str(exc), result={"report": report, "before_missing": before["summary"]["missing"]})
        finally:
            with self._lock:
                if self._active_id == job_id:
                    self._active_id = None


def format_report(report: dict) -> str:
    lines = [f"Python {report['python']['version']}（要求 {report['python']['min']}+）{'OK' if report['python']['ok'] else '版本过低'}",]
    for group in report["groups"]:
        mark = "OK" if group["ok"] else f"缺 {group['missing']} 项"
        lines.append(f"\n[{mark}] {group['title']}")
        for it in group["items"]:
            status = "已就绪" if it["ok"] else "缺失"
            extra = it.get("version") or it.get("detail") or ""
            lines.append(f"  [{'ok' if it['ok'] else '缺'}] {it['name']}  {extra}")
    s = report["summary"]
    lines.append(f"\n合计：{s['ok']}/{s['total']} 就绪，缺失 {s['missing']} 项。")
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    rep = environment_report()
    print(format_report(rep))
    raise SystemExit(0 if rep["ready"] else 1)
