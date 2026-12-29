#!/usr/bin/env python3
"""PianForge desktop first-run preparation. Uses only the private interpreter.

The desktop setup controls data/cache directories and the lifetime of this process.
No models are bundled here: download directly from original providers on the
user's machine. No cloud video upload or paid inference is used.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import pianforge_env as penv

# Stable IDs from the existing pinned requirements.txt.
CORE_PACKAGES = {"fastapi", "uvicorn", "python-multipart", "numpy", "opencv-python",
                 "pillow", "onnxruntime", "rembg"}
CACHE_LABELS = {
    "ocr": "中文/英文文字识别 PP-OCRv5",
    "whisper": "本地语音识别 faster-whisper-small",
    "u2net": "通用抠图回退 U²-Net",
    "u2netp": "拆解/手动补抠 U²-NetP",
}
# Source: rembg 2.0.83 official session classes; weights fetched by that library.
U2NET_DIGESTS = {"u2net": "60024c5c889badc19c04ad937298a77b",
                 "u2netp": "8e83ca70e441ab06c318d82300c84806"}
OCR_MODEL_NAMES = ("PP-OCRv5_mobile_det", "PP-OCRv5_mobile_rec")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(message):
    print(str(message), flush=True)


def package_ids(profile: str) -> list[str]:
    return [p["id"] for p in penv.PACKAGES if profile == "full" or p["id"] in CORE_PACKAGES]


def cache_tasks(profile: str) -> list[str]:
    return list(CACHE_LABELS) if profile == "full" else []


def _offline_env() -> dict:
    env = os.environ.copy()
    env.update({"PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
                "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
                "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True"})
    return env


def _cache_roots() -> tuple[Path, Path, Path]:
    home = Path.home()
    hf = Path(os.environ.get("HF_HOME", str(Path(os.environ.get("XDG_CACHE_HOME", str(home / ".cache"))) / "huggingface")))
    hub = Path(os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE") or str(hf / "hub"))
    paddle = Path(os.environ.get("PADDLE_PDX_CACHE_HOME", str(home / ".paddlex")))
    xdg = os.environ.get("XDG_DATA_HOME")
    rembg = Path(os.environ.get("U2NET_HOME") or os.environ.get("REMBG_HOME")
                 or str(Path(xdg) / "rembg" if xdg else home / ".rembg"))
    return hub, paddle, rembg


def _ocr_dirs() -> list[Path]:
    return [_cache_roots()[1] / "official_models" / name for name in OCR_MODEL_NAMES]


def _ocr_cached() -> bool:
    try:
        return all((d / "inference.json").stat().st_size > 1000
                   and (d / "inference.pdiparams").stat().st_size > 100000
                   and (d / "inference.yml").stat().st_size > 100 for d in _ocr_dirs())
    except OSError:
        return False


def _whisper_name() -> str:
    return os.environ.get("PIANFORGE_ASR_MODEL", "small").strip() or "small"


def _whisper_cached_dir() -> Path | None:
    name = _whisper_name()
    # Preserve a configured local model directory, but auto-download only our
    # default supported CPU model. Do not fetch arbitrary model IDs.
    given = Path(name)
    if given.is_dir():
        candidates = [given]
    elif name == "small":
        snapshots = _cache_roots()[0] / "models--Systran--faster-whisper-small" / "snapshots"
        candidates = sorted(snapshots.glob("*"), reverse=True)
    else:
        return None
    for path in candidates:
        try:
            if ((path / "model.bin").stat().st_size > 10 * 2**20
                    and (path / "config.json").stat().st_size > 0
                    and (path / "tokenizer.json").stat().st_size > 0
                    and any(p.is_file() and p.stat().st_size > 0 for p in path.glob("vocabulary.*"))):
                return path
        except OSError:
            continue
    return None


@functools.lru_cache(maxsize=12)
def _md5_cached(path: str, size: int, mtime_ns: int, ctime_ns: int):
    digest = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _u2net_cached_path(name: str) -> Path | None:
    rembg_home = _cache_roots()[2]
    legacy = Path(os.environ.get("U2NET_HOME") or str(Path(os.environ.get("XDG_DATA_HOME", str(Path.home()))) / ".u2net"))
    for p in (rembg_home / "models" / name / (name + ".onnx"),
              rembg_home / (name + ".onnx"), legacy / (name + ".onnx")):
        try:
            stat = p.stat()
            if p.is_file() and _md5_cached(str(p.resolve()), stat.st_size,
                                           stat.st_mtime_ns, stat.st_ctime_ns) == U2NET_DIGESTS[name]:
                return p
        except OSError:
            continue
    return None


def cache_status(task: str) -> bool:
    """Quick cache presence/integrity indicator; no model retrieval or network."""
    if task == "ocr":
        return _ocr_cached()
    if task == "whisper":
        return _whisper_cached_dir() is not None
    if task in U2NET_DIGESTS:
        return _u2net_cached_path(task) is not None
    raise ValueError(task)


def _cache_action(task: str, check: bool) -> int:
    # This executes in its own short-lived subprocess so heavy runtime imports,
    # model sessions, and global network settings never pollute the UI process.
    try:
        if check and not cache_status(task):
            raise RuntimeError("模型缓存缺失/不完整，未发起下载。")
        if task == "ocr":
            from paddleocr import PaddleOCR
            options = dict(text_detection_model_name=OCR_MODEL_NAMES[0],
                           text_recognition_model_name=OCR_MODEL_NAMES[1],
                           use_doc_orientation_classify=False, use_doc_unwarping=False,
                           use_textline_orientation=False, enable_mkldnn=False,
                           text_det_limit_side_len=960, text_det_limit_type="max", device="cpu")
            # Explicit local directories prevent PaddleOCR from downloading in
            # check-only mode even if its model registry changes.
            if check:
                det, rec = _ocr_dirs()
                options.update(text_detection_model_dir=str(det), text_recognition_model_dir=str(rec))
            engine = PaddleOCR(**options)
            if engine is None or not _ocr_cached():
                raise RuntimeError("OCR模型未能完整就绪")
        elif task == "whisper":
            from faster_whisper import WhisperModel
            path = _whisper_cached_dir()
            if path is None:
                if check or _whisper_name() != "small":
                    raise RuntimeError("本地语音模型缺失。安装默认 small，或配置已下载的模型目录。")
                from faster_whisper.utils import download_model
                log("下载开源 Whisper small 语音模型，约 465 MiB，请耐心等待……")
                path = Path(download_model("small", local_files_only=False))
            # Construct the actual CPU model from a real local directory; no
            # online fallback during this validation.
            model = WhisperModel(str(path), device="cpu", compute_type="int8",
                                 cpu_threads=2, num_workers=1, local_files_only=True)
            if model is None or _whisper_cached_dir() is None:
                raise RuntimeError("本地语音模型未能加载")
        else:
            if check:
                import onnxruntime as ort
                ort.InferenceSession(str(_u2net_cached_path(task)), providers=["CPUExecutionProvider"])
            else:
                from rembg import new_session
                # RemBG official downloader validates pinned checksum; explicitly
                # use CPU so installation doesn't require CUDA or GPU drivers.
                os.environ.pop("MODEL_CHECKSUM_DISABLED", None)
                new_session(task, providers=["CPUExecutionProvider"])
            if _u2net_cached_path(task) is None:
                raise RuntimeError("抠图权重未经校验")
        log(f"[ok] {CACHE_LABELS[task]} 已加载并通过本地复检")
        return 0
    except Exception as exc:
        log(f"[FAIL] {CACHE_LABELS[task]}：{type(exc).__name__}：{exc}")
        return 1


def _run_cache_action(task: str, check: bool) -> bool:
    env = _offline_env()
    if not check:
        # Install-time official model acquisition only. Source check probes are
        # disabled, not actual integrity checks. App runtime returns to offline.
        env["HF_HUB_OFFLINE"] = "0"
        env["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    cmd = [sys.executable, "-B", "-u", str(Path(__file__).resolve()), "--cache-task", task]
    if check:
        cmd.append("--check-only")
    log(("正在本地加载核验 " if check else "正在下载并加载 ") + CACHE_LABELS[task] + "…")
    try:
        result = subprocess.run(cmd, env=env, cwd=str(ROOT), creationflags=NO_WINDOW,
                                timeout=240 if check else 1200)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f"[FAIL] {CACHE_LABELS[task]}：{exc}；请检查空闲内存、网络与磁盘空间后重试")
        return False


def prepare_cache(task: str) -> bool:
    """One download/load operation, at most one identical retry (no cache deletion)."""
    for attempt in range(2):
        if _run_cache_action(task, check=False):
            return True
        if attempt == 0:
            log(f"[retry] {CACHE_LABELS[task]} 未就绪；重新尝试一次")
    return False


def _package_importable(pkg: dict) -> bool:
    spec_name = penv._find_spec(pkg["import_names"])
    pinned = penv.requirement_map().get(pkg["pip_name"].lower(), "")
    expected = pinned.split("==", 1)[-1] if "==" in pinned else ""
    if spec_name is None or (expected and penv._installed_version(pkg["pip_name"]) != expected):
        return False
    try:
        code = "import importlib,sys; importlib.import_module(sys.argv[1])"
        proc = subprocess.run([sys.executable, "-B", "-c", code, spec_name],
                              cwd=str(ROOT), env=_offline_env(), capture_output=True,
                              creationflags=NO_WINDOW, timeout=300 if spec_name == "rembg" else 120)
        if proc.returncode:
            detail = (proc.stderr or proc.stdout).decode("utf-8", "replace")[-500:]
            log(f"[warn] {pkg['label']} 无法实际导入：{detail}")
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f"[warn] {pkg['label']} 检查失败：{exc}")
        return False


def runtime_status(profile: str) -> dict:
    """Return exact missing items in selected profile; never initiate downloads.

    Import actual pinned package code and open the selected cached full models.
    Known ONNX weights use SHA-256. Model files which aren't present never trigger
    constructors, and load checks use explicit local paths.
    """
    selected = set(package_ids(profile))
    packages = []
    for pkg in penv.PACKAGES:
        if pkg["id"] not in selected:
            continue
        log(f"正在检查 {pkg['label']}…")
        if not _package_importable(pkg):
            packages.append(pkg["id"])
    tools = [name for name in ("ffmpeg", "ffprobe") if not penv.tool_status(name)["available"]]
    models = []
    for name in penv.MODELS:
        if not penv.model_available(name) or "onnxruntime" in packages:
            models.append(name)
            continue
        log("正在加载复检 " + penv.MODELS[name]["name"] + "…")
        try:
            code = ("import sys,onnxruntime as ort; o=ort.SessionOptions(); "
                    "o.intra_op_num_threads=2; o.inter_op_num_threads=1; "
                    "ort.InferenceSession(sys.argv[1], sess_options=o, providers=['CPUExecutionProvider'])")
            proc = subprocess.run([sys.executable, "-B", "-c", code, str(penv.model_path(name))],
                                  cwd=str(ROOT), env=_offline_env(), capture_output=True,
                                  creationflags=NO_WINDOW, timeout=120)
            if proc.returncode:
                models.append(name)
                log("[warn] 模型完整但不能实际加载：" + proc.stderr.decode("utf-8","replace")[-500:])
        except (OSError, subprocess.TimeoutExpired) as exc:
            models.append(name)
            log(f"[warn] 模型加载检查失败：{exc}")
    caches = []
    for task in cache_tasks(profile):
        needs = {"ocr": {"paddleocr", "paddlepaddle"}, "whisper": {"faster-whisper"},
                 "u2net": {"rembg", "onnxruntime"}, "u2netp": {"rembg", "onnxruntime"}}[task]
        if needs.intersection(packages) or not cache_status(task) or not _run_cache_action(task, check=True):
            caches.append(task)
    return {"packages": packages, "tools": tools, "models": models, "caches": caches}


def _disk_check(status: dict) -> bool:
    # Estimate conservative peak installation space on actual volume(s). This
    # doesn't reserve bytes or modify data; an installer can retry after freeing
    # space. FFmpeg download/extraction and model partial files need overhead.
    needs = {}
    def add(path: Path, amount: int):
        path = path.resolve()
        ancestor = path
        while not ancestor.exists() and ancestor.parent != ancestor:
            ancestor = ancestor.parent
        volume = ancestor.anchor
        if not volume:
            volume = str(ancestor)
        current = needs.get(volume, (ancestor, 0))
        needs[volume] = (current[0], current[1]+amount)
    mib = 2**20
    if status["packages"]:
        add(Path(sys.prefix), 2200*mib)
        add(Path(os.environ.get("PIP_CACHE_DIR") or os.environ.get("TEMP") or str(Path.home())), 1200*mib)
    if status["tools"]:
        add(penv.tools_dir(), 500*mib)
    if status["models"]:
        add(penv.models_dir(), sum(penv.MODELS[m]["size"] for m in status["models"])*2+64*mib)
    hub, paddle, rembg = _cache_roots()
    estimates = {"whisper": (hub, 1000*mib), "ocr": (paddle, 180*mib),
                 "u2net": (rembg, 400*mib), "u2netp": (rembg, 32*mib)}
    for task in status["caches"]:
        add(*estimates[task])
    for base, required in needs.values():
        free = shutil.disk_usage(base).free
        log(f"磁盘 {base.anchor or base}：可用 {free/2**30:.1f} GiB，预估安装需 {required/2**30:.1f} GiB")
        if free < required:
            log("[FAIL] 空闲空间不足；请先释放空间或选择其他安装位置后重试，不会删除素材。")
            return False
    return True


def _summarize(status: dict, profile: str) -> bool:
    missing = [(label, names) for label, names in status.items() if names]
    if missing:
        for label, names in missing:
            display = ", ".join(CACHE_LABELS.get(x, x) for x in names)
            log(f"[missing] {label}: {display}")
        log(f"[FAIL] {profile} 模式仍有 {sum(len(x) for _,x in missing)} 项未就绪。")
        return False
    if profile == "core":
        log("[ok] 基础换背景工坊已完整就绪；OCR、语音识别和通用回退模型不在基础模式中。")
    else:
        log("[ok] 完整模式：换背景、拆解文字/语音与抠图模型均可本地加载；联网配音仍需要网络。")
    return True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="片炉桌面应用 · 安装与首次使用环境准备")
    parser.add_argument("--profile", choices=["core", "full"], default="full")
    parser.add_argument("--check-only", action="store_true", help="仅离线核验，不下载或安装")
    parser.add_argument("--index-url", default=None)
    parser.add_argument("--cache-task", choices=list(CACHE_LABELS), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if args.cache_task:
        return _cache_action(args.cache_task, args.check_only)
    if not (sys.version_info[:2] in ((3,12), (3,13)) and sys.maxsize > 2**32):
        log("[FAIL] 桌面版要求 64 位 Python 3.12/3.13；请在片炉安装器内重新安装专用 Python。")
        return 2
    if not args.check_only and (os.environ.get("PIANFORGE_DESKTOP") != "1" or not all(
            os.environ.get(k) for k in ("PIANFORGE_MODELS", "PIANFORGE_TOOLS", "PIANFORGE_DATA", "PIANFORGE_WORKSHOP"))):
        log("[FAIL] 请使用片炉桌面安装器启动准备流程，防止修改其他 Python 环境。")
        return 2
    log(f"片炉 PianForge · {'完整' if args.profile=='full' else '基础'}运行环境 · {'仅离线检查' if args.check_only else '安装并检查'}")
    status = runtime_status(args.profile)
    if args.check_only:
        return 0 if _summarize(status,args.profile) else 1
    if not any(status.values()):
        return 0 if _summarize(status,args.profile) else 1
    if not _disk_check(status):
        return 1
    if status["packages"]:
        log("安装缺失/版本不符的 Python 组件（使用片炉专用解释器）…")
        specs = penv.package_specs(status["packages"])
        # A physically broken package with matching metadata won't be repaired
        # by "pip install" alone. Reinstall only on this explicit installed mode.
        reinstall = any(penv._installed_version(key) is not None for key in status["packages"])
        if reinstall:
            specs = ["--force-reinstall", *specs]
        if not penv.run_pip_install(specs, log=log, index_url=args.index_url or os.environ.get("PIANFORGE_PIP_INDEX_URL")):
            log("[warn] 部分 Python 组件未安装；继续其他可独立修复项，最后复检。")
    if status["tools"]:
        penv.install_ffmpeg(log=log)
    if status["models"]:
        log("下载工坊本地模型；校验通过才替换。模型仅存本机，不上传视频。")
        penv.install_models(status["models"], log=log)
    for task in status["caches"]:
        prepare_cache(task)
    log("重新核验完整安装结果…")
    return 0 if _summarize(runtime_status(args.profile), args.profile) else 1


if __name__ == "__main__":
    raise SystemExit(main())
