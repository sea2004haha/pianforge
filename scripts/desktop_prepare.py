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
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import pianforge_env as penv
from scripts import ocr_resources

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
    if env.get("PIANFORGE_DESKTOP") == "1" and env.get("XDG_CACHE_HOME"):
        env.setdefault("NUMBA_CACHE_DIR", str(Path(env["XDG_CACHE_HOME"])/"numba"))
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


OCR_OVERRIDE_ENV = ("PIANFORGE_OCR_DET_DIR", "PIANFORGE_OCR_REC_DIR")


def _ocr_model_valid(d: Path, name: str) -> bool:
    # Official versions have fixed member bytes. This prevents partially
    # downloaded or silently altered old cache from masking the offline bundle.
    return ocr_resources.verified_model(name,d)


def _private_ocr_candidates(name: str) -> list[Path]:
    return [_cache_roots()[1]/"official_models"/name,
            penv.models_dir()/"ocr-bundled"/name,
            penv.models_dir()/"ocr-repair-v1"/name,
            ROOT/"models"/"bundled-ocr"/name]


def _ocr_dirs() -> list[Path]:
    result = []
    for name, key in zip(OCR_MODEL_NAMES, OCR_OVERRIDE_ENV):
        raw = os.environ.get(key)
        override = Path(raw) if raw else None
        candidates = ([override] if override is not None and override.is_absolute() else []) + _private_ocr_candidates(name)
        chosen=next((d for d in candidates if _ocr_model_valid(d,name)),None)
        result.append(chosen or _private_ocr_candidates(name)[0])
    return result


def _ensure_ocr_models() -> None:
    # Installed Setup normally releases only the missing embedded model(s).
    # Source/older repair path can acquire missing files from two official
    # sources without letting PaddleOCR's implicit downloader touch a shared cache.
    for name,d in zip(OCR_MODEL_NAMES,_ocr_dirs()):
        if _ocr_model_valid(d,name):
            log(f"[ok] OCR 模型已存在并通过精确校验：{name}")
            continue
        if os.environ.get("PIANFORGE_DESKTOP")!="1" or not os.environ.get("PIANFORGE_MODELS"):
            raise RuntimeError("OCR 修复需要片炉桌面私有模型目录")
        private=penv.models_dir()/"ocr-repair-v1"/name
        ocr_resources.obtain_model(name,private,log=log)
    if not _ocr_cached():
        raise RuntimeError("OCR 模型未能完整就绪；不会使用不完整的模型缓存")


def ocr_model_options() -> dict:
    """Use verified explicit model directories; invalid reuse falls back to
    PaddleOCR's private cache (no shared cache mutation/download)."""
    options={}
    for key,d,name in zip(("text_detection_model_dir", "text_recognition_model_dir"), _ocr_dirs(), OCR_MODEL_NAMES):
        if not _ocr_model_valid(d,name):
            continue
        if os.environ.get("PIANFORGE_DESKTOP")=="1":
            extra=[Path.home()/".paddlex"/"official_models"/name,*_private_ocr_candidates(name)]
            d=ocr_resources.ascii_compatible_model(name,d,penv.models_dir(),extra_ascii_sources=extra,log=log)
        options[key]=str(d)
    return options


def _ocr_cached() -> bool:
    return all(_ocr_model_valid(d, name) for d, name in zip(_ocr_dirs(), OCR_MODEL_NAMES))


def _whisper_name() -> str:
    name = os.environ.get("PIANFORGE_ASR_MODEL", "small").strip() or "small"
    # A missing/corrupt absolute reuse override must not be interpreted as an
    # arbitrary hub repository. Use the ordinary private small-model cache.
    p = Path(name)
    if p.is_absolute() and not _whisper_dir_valid(p):
        return "small"
    return name


def _whisper_dir_valid(path: Path) -> bool:
    try:
        if not ((path / "model.bin").stat().st_size > 10 * 2**20
                and (path / "config.json").stat().st_size > 0
                and (path / "tokenizer.json").stat().st_size > 0
                and any(p.is_file() and p.stat().st_size > 0 for p in path.glob("vocabulary.*"))):
            return False
        return (isinstance(json.loads((path/"config.json").read_text(encoding="utf8")), dict)
                and isinstance(json.loads((path/"tokenizer.json").read_text(encoding="utf8")), dict))
    except (OSError, ValueError, UnicodeError):
        return False


def _whisper_cached_dir() -> Path | None:
    name = _whisper_name()
    given = Path(name)
    if given.is_absolute() and given.is_dir():
        candidates = [given]
    elif name == "small":
        snapshots = _cache_roots()[0] / "models--Systran--faster-whisper-small" / "snapshots"
        candidates = sorted(snapshots.glob("*"), reverse=True)
    else:
        return None
    return next((p for p in candidates if _whisper_dir_valid(p)), None)


@functools.lru_cache(maxsize=12)
def _md5_cached(path: str, size: int, mtime_ns: int, ctime_ns: int):
    digest = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _u2net_in(root: Path, name: str) -> Path | None:
    for p in (root / "models" / name / (name + ".onnx"), root / (name + ".onnx")):
        try:
            stat = p.stat()
            if p.is_file() and _md5_cached(str(p.resolve()), stat.st_size,
                                           stat.st_mtime_ns, stat.st_ctime_ns) == U2NET_DIGESTS[name]:
                return p
        except OSError:
            continue
    return None


def select_u2net_home() -> Path:
    """Select valid whole shared pair, or private writable fallback.
    Called by runtime and repair before rembg loads. Never re-download into an
    invalid shared cache, even if contents changed after installation."""
    home = _cache_roots()[2]
    private_raw = os.environ.get("PIANFORGE_PRIVATE_U2NET_HOME")
    if os.environ.get("PIANFORGE_DESKTOP") == "1" and private_raw:
        private = Path(private_raw)
        if home.resolve() != private.resolve() and not all(_u2net_in(home, n) for n in U2NET_DIGESTS):
            return private
    return home


def _u2net_cached_path(name: str) -> Path | None:
    home = select_u2net_home()
    p = _u2net_in(home, name)
    if p is not None:
        return p
    # Legacy compatibility only outside private desktop mode; do not accept
    # incomplete shared caches as a writable fallback within installed app.
    if os.environ.get("PIANFORGE_DESKTOP") != "1":
        return _u2net_in(Path(os.environ.get("U2NET_HOME") or str(Path.home()/".u2net")), name)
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
            if not check:
                _ensure_ocr_models()
            from paddleocr import PaddleOCR
            options = dict(text_detection_model_name=OCR_MODEL_NAMES[0],
                           text_recognition_model_name=OCR_MODEL_NAMES[1],
                           use_doc_orientation_classify=False, use_doc_unwarping=False,
                           use_textline_orientation=False, enable_mkldnn=False,
                           text_det_limit_side_len=960, text_det_limit_type="max", device="cpu")
            # Explicit local directories prevent PaddleOCR from downloading in
            # check-only mode even if its model registry changes.
            options.update(ocr_model_options())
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
                # An invalid shared model pair automatically uses the private
                # fallback before rembg initializes its writable model cache.
                os.environ["U2NET_HOME"] = str(select_u2net_home())
                from rembg import new_session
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
    except subprocess.TimeoutExpired as exc:
        log(f"[warn] {pkg['label']} 首次冷启动检查超时；不会据此重复下载已安装包，请稍后重试")
        return None
    except OSError as exc:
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
    probe_errors = []
    for pkg in penv.PACKAGES:
        if pkg["id"] not in selected:
            continue
        log(f"正在检查 {pkg['label']}…")
        ready = _package_importable(pkg)
        if ready is None:
            probe_errors.append(pkg["id"])
        elif not ready:
            packages.append(pkg["id"])
    tools = [name for name in ("ffmpeg", "ffprobe") if not penv.tool_status(name)["available"]]
    models = []
    for name in penv.MODELS:
        if not penv.model_available(name):
            models.append(name)
            continue
        # A verified file does not become missing just because a required
        # loader is absent or its cold import/power-up fails.
        if "onnxruntime" in packages or "onnxruntime" in probe_errors:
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
                probe_errors.append("model:"+name)
                log("[warn] 模型完整但不能实际加载（不重复下载）：" + proc.stderr.decode("utf-8","replace")[-500:])
        except (OSError, subprocess.TimeoutExpired) as exc:
            probe_errors.append("model:"+name)
            log(f"[warn] 模型加载检查失败（不重复下载）：{exc}")
    caches = []
    for task in cache_tasks(profile):
        needs = {"ocr": {"paddleocr", "paddlepaddle"}, "whisper": {"faster-whisper"},
                 "u2net": {"rembg", "onnxruntime"}, "u2netp": {"rembg", "onnxruntime"}}[task]
        if not cache_status(task):
            caches.append(task)
        elif not needs.intersection(packages) and not needs.intersection(probe_errors):
            if not _run_cache_action(task, check=True):
                probe_errors.append("cache:"+task)
                log("[warn] 现有模型已找到但加载失败；不重复下载现有缓存。")
    return {"packages": packages, "tools": tools, "models": models, "caches": caches, "probe_errors": probe_errors}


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
    rembg = select_u2net_home()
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


def _component_label(kind: str, key: str) -> str:
    if kind == "packages":
        return next((p["label"] for p in penv.PACKAGES if p["id"] == key), key)
    if kind == "tools":
        return {"ffmpeg":"FFmpeg 媒体编码器", "ffprobe":"ffprobe 媒体探测"}.get(key,key)
    if kind == "models":
        return penv.MODELS.get(key,{}).get("name",key)
    if kind == "caches":
        return CACHE_LABELS.get(key,key)
    return key


def _probe_id(value: str) -> tuple[str, str]:
    prefix, sep, key = value.partition(":")
    if not sep:
        return "packages", value
    return {"package":"packages","tool":"tools","model":"models","cache":"caches"}.get(prefix,prefix), key


def _status_payload(profile, status, code, failure_kind=None, message=None, attempted_failures=()):
    status = status or {}
    missing = {kind:list(status.get(kind,[])) for kind in ("packages","tools","models","caches")}
    probes = list(status.get("probe_errors",[]))
    probe_pairs = {_probe_id(value) for value in probes}
    failed = set(attempted_failures)
    details = []
    labels = []
    reason_by_kind = {
        "packages":"组件缺失、版本不符或无法实际导入",
        "tools":"媒体工具缺失或不可执行",
        "models":"权重缺失或完整性校验失败",
        "caches":"本地模型缓存缺失或不完整",
    }
    all_components = {"packages":package_ids(profile),"tools":["ffmpeg","ffprobe"],
                      "models":list(penv.MODELS),"caches":cache_tasks(profile)}
    checked = bool(status)
    for kind, keys in all_components.items():
        # Preserve exact unknown IDs reported by a future runtime as well.
        for key in dict.fromkeys([*keys,*missing[kind],*(k for t,k in probe_pairs if t==kind)]):
            label = _component_label(kind,key)
            if key in missing[kind]:
                item_status = "install_failed" if (kind,key) in failed else "missing"
                reason = reason_by_kind[kind]
                if failure_kind=="space":
                    reason += "；磁盘余量不足，未开始安装/下载"
                elif item_status=="install_failed":
                    reason += "；安装或下载未成功"
                labels.append(f"{label}（{reason}）")
            elif (kind,key) in probe_pairs:
                item_status = "probe_error"
                reason = "已发现现有组件，但实际加载/离线复检未通过；不会因此重复下载"
                labels.append(f"{label}（加载复检未通过）")
            elif checked:
                item_status,reason="ready","复检通过"
            else:
                item_status,reason="unknown","本轮尚未完成检查"
            details.append({"kind":kind,"key":key,"label":label,"status":item_status,"reason":reason})
    ready = code==0 and not any(missing.values()) and not probes
    if ready:
        failure_kind=None
        pending_summary="全部选定组件已就绪"
        next_action="可直接使用；在线配音需要网络连接。" if profile=="full" else "可直接使用基础换背景工坊。"
    else:
        failure_kind=failure_kind or ("missing" if any(missing.values()) else "probe" if probes else "exception")
        pending_summary="；".join(labels) if labels else (message or "安装或环境检查未完成")
        if failure_kind=="space":
            pending_summary="磁盘空间不足。"+pending_summary
            next_action="释放目标磁盘空间或选择其他安装位置，再点击修复；不会自动删除素材。"
        elif failure_kind=="config":
            next_action="请从片炉安装器重新运行修复专用环境，不要在系统 Python 中安装。"
        elif failure_kind=="exception":
            next_action="请打开安装日志并重新运行环境检查；保存日志供排查。"
        elif failure_kind=="probe" or (probes and not any(missing.values())):
            next_action="现有文件已找到，暂不重复下载；关闭其他占用内存的软件，重新运行本地复检，仍失败请查看安装日志。"
        elif failed:
            next_action="安装/下载尚未完成；检查网络、代理与磁盘空间后，点击修复缺失组件；保留日志供排查。"
        else:
            next_action="点击安装器的修复缺失组件，补齐或修复当前列出的项目，再重新检查。"
        if message and not labels:
            details.append({"kind":"setup","key":failure_kind,"label":"安装状态","status":"error","reason":message})
    return {"profile":profile,"ready":ready,"missing":missing,"probe_errors":probes,
            "pending_summary":pending_summary,"next_action":next_action,"details":details,
            "failure_kind":failure_kind}


def _write_status_atomic(target: Path, payload: dict):
    import uuid
    target = target.resolve()
    target.parent.mkdir(parents=True,exist_ok=True)
    tmp = target.with_name(target.name+"."+uuid.uuid4().hex+".tmp")
    try:
        tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
        os.replace(tmp,target)
    finally:
        tmp.unlink(missing_ok=True)


def _finish_status(args, status, code, failure_kind=None, message=None, attempted_failures=()):
    payload = _status_payload(args.profile,status,code,failure_kind,message,attempted_failures)
    log(("[ok] " if payload["ready"] else "[FAIL] ") + payload["pending_summary"])
    if not payload["ready"]:
        log("[下一步] "+payload["next_action"])
    if args.status_out is not None:
        try:
            _write_status_atomic(args.status_out,payload)
        except OSError as exc:
            log(f"[FAIL] 无法写入安装状态文件（{type(exc).__name__}）；请查看安装目录权限或可用空间")
            return 1
    return code


def _unique_paths(paths):
    seen = set()
    for path in paths:
        if path is None:
            continue
        try:
            p = Path(path).expanduser().resolve()
        except (OSError, ValueError):
            continue
        if p not in seen:
            seen.add(p)
            yield p


def _explicit_path(key):
    value = os.environ.get(key)
    if value:
        p = Path(value).expanduser()
        if p.is_absolute():
            return p
    return None


def _optional_source(source_root: Path | None) -> tuple[Path | None, bool]:
    """Recognize only an explicit development or owned desktop root.
    An invalid optional choice must not prevent ordinary local discovery.
    """
    if source_root is None:
        return None, False
    try:
        source = source_root.resolve()
        target = _explicit_path("PIANFORGE_INSTALL_ROOT")
        ancestor = False
        if target is not None:
            target = target.resolve()
            if source == target:
                log("[INFO] 已选择当前安装目录，继续复用本地缓存。")
                return None, False
            if target in source.parents:
                raise ValueError("source inside target")
            ancestor = source in target.parents
        marker = source/".pianforge-install"
        app = source/"app"
        if (not ancestor and marker.is_file() and marker.stat().st_size <= 128
                and marker.read_text(encoding="utf8") == "PianForge.Desktop.Install.v1"
                and all((app/name).is_file() for name in
                        ("server.py", "requirements.txt", "install-manifest.txt"))):
            return source, True
        if (not marker.exists() and source.is_dir()
                and (source/"server.py").is_file()
                and (source/"requirements.txt").is_file()
                and (not ancestor or (source/"engine").is_dir())):
            return source, False
    except (OSError, ValueError, RuntimeError):
        pass
    log("[WARN] 可选来源目录无效或不是片炉目录，已跳过，继续自动搜索本地缓存。")
    return None, False


def discover_existing(source_root: Path | None, profile: str = "full") -> dict:
    """Discover only the current install, an explicitly identified source
    checkout or owned install, and known ordinary model caches.
    External weights are referenced, never copied or modified.
    """
    home = Path.home()
    source, installed_source = _optional_source(source_root)
    env = {}
    details = []
    mib = 2**20
    missing_packages = []
    missing_tools = []
    missing_models = []
    missing_caches = []

    def record(kind, key, path=None, status="reuse"):
        item = {"kind": kind, "key": key, "status": status}
        if path is not None:
            item["path"] = str(path)
        details.append(item)
        display = {"reuse":"复用现有", "installed":"已在安装环境", "missing":"缺少，稍后自动安装或下载"}[status]
        log(f"[发现] {key}：{display}" + (f" · {path}" if path is not None else ""))

    ids = set(package_ids(profile))
    reqs = penv.requirement_map()
    for pkg in penv.PACKAGES:
        key = pkg["id"]
        if key not in ids:
            continue
        expected = reqs.get(pkg["pip_name"].lower(), "").partition("==")[2]
        version = penv._installed_version(pkg["pip_name"])
        if penv._find_spec(pkg["import_names"]) and version and (not expected or version == expected):
            record("package", key, status="installed")
        else:
            missing_packages.append(key)
            record("package", key, status="missing")
    for key, metadata in penv.MODELS.items():
        private = penv.models_dir()/metadata["filename"]
        candidates = [private, _explicit_path(penv.MODEL_OVERRIDE_ENV[key])]
        if source is not None:
            candidates.extend([source/"models"/metadata["filename"], source/"data"/"models"/metadata["filename"]])
        chosen = next((p for p in _unique_paths(candidates) if penv.verified_model_path(key,p)), None)
        if chosen is None:
            missing_models.append(key)
            record("model", key, status="missing")
        elif chosen == private.resolve():
            record("model", key, chosen, "installed")
        else:
            env[penv.MODEL_OVERRIDE_ENV[key]] = str(chosen)
            record("model", key, chosen)

    for tool in ("ffmpeg","ffprobe"):
        var = "PIANFORGE_FFMPEG" if tool=="ffmpeg" else "PIANFORGE_FFPROBE"
        suffix = ".exe" if os.name=="nt" else ""
        private = penv.tools_dir()
        candidates = [private/"ffmpeg"/"bin"/(tool+suffix), private/(tool+suffix),
                      _explicit_path(var)]
        if source is not None:
            candidates.extend([source/"data"/"tools"/"ffmpeg"/"bin"/(tool+suffix),
                               source/"tools"/"ffmpeg"/"bin"/(tool+suffix),
                               source/"ffmpeg"/"bin"/(tool+suffix)])
        existing = penv.resolve_tool(tool)
        if existing:
            candidates.append(Path(existing))
        chosen = next((p for p in _unique_paths(candidates) if p.is_file() and penv.run_tool_version(str(p))[0]), None)
        if chosen is None:
            missing_tools.append(tool)
            record("tool",tool,status="missing")
        else:
            env[var]=str(chosen)
            record("tool",tool,chosen)

    if profile == "full":
        hub, paddle, rembg = _cache_roots()
        failed_ocr = False
        for key, name in zip(OCR_OVERRIDE_ENV, OCR_MODEL_NAMES):
            private = paddle/"official_models"/name
            candidates = [private, _explicit_path(key), home/".paddlex"/"official_models"/name]
            if source is not None:
                candidates += [source/"models"/name, source/"models"/"paddlex"/"official_models"/name,
                               source/"data"/"models"/"paddlex"/"official_models"/name]
                if installed_source:
                    candidates += [source/"cache"/"paddle"/"official_models"/name,
                                   source/"models"/"ocr-bundled"/name,
                                   source/"models"/"ocr-repair-v1"/name,
                                   source/"app"/"models"/"bundled-ocr"/name]
            # Existing valid/shared/private resources first; an exact bundled
            # resource supersedes any corrupted or incomplete directory.
            candidates += [penv.models_dir()/"ocr-bundled"/name,
                           penv.models_dir()/"ocr-repair-v1"/name,
                           ROOT/"models"/"bundled-ocr"/name]
            chosen = next((p for p in _unique_paths(candidates) if _ocr_model_valid(p,name)),None)
            if chosen is None:
                failed_ocr=True
                record("cache",name,status="missing")
            elif chosen==private.resolve():
                record("cache",name,chosen,"installed")
            else:
                env[key]=str(chosen)
                record("cache",name,chosen)
        if failed_ocr:
            missing_caches.append("ocr")

        candidates = [_explicit_path("PIANFORGE_ASR_MODEL")]
        hub_roots = [hub,home/".cache"/"huggingface"/"hub"]
        if source is not None:
            hub_roots += [source/"models",source/"models"/"huggingface"/"hub",
                          source/"data"/"models"/"huggingface"/"hub"]
            candidates.append(source/"models"/"faster-whisper-small")
            if installed_source:
                hub_roots.append(source/"cache"/"huggingface"/"hub")
        for one in _unique_paths(hub_roots):
            snapshots = one/"models--Systran--faster-whisper-small"/"snapshots"
            try:
                candidates.extend(sorted(snapshots.glob("*"), reverse=True))
            except OSError:
                pass
        chosen=next((p for p in _unique_paths(candidates) if _whisper_dir_valid(p)),None)
        if chosen is None:
            missing_caches.append("whisper")
            record("cache","whisper",status="missing")
        else:
            env["PIANFORGE_ASR_MODEL"]=str(chosen)
            record("cache","whisper",chosen)

        # Only reuse a complete verified U²-Net pair in a single known cache.
        # If any file is bad, leave that shared cache alone and keep private.
        private = Path(os.environ.get("PIANFORGE_PRIVATE_U2NET_HOME") or str(rembg))
        candidates = [private,rembg,home/".rembg",home/".u2net"]
        if source is not None:
            candidates += [source/"models"/"u2net",source/"models"/".rembg",
                           source/"models"/"rembg",source/"data"/"models"/"u2net"]
            if installed_source:
                candidates.append(source/"cache"/"u2net")
        chosen = next((p for p in _unique_paths(candidates)
                       if all(_u2net_in(p, name) is not None for name in U2NET_DIGESTS)),None)
        if chosen is not None:
            env["U2NET_HOME"]=str(chosen)
            for name in U2NET_DIGESTS:
                record("cache",name,_u2net_in(chosen,name))
        else:
            for name in U2NET_DIGESTS:
                p=_u2net_in(private,name)
                if p is None:
                    missing_caches.append(name)
                    record("cache",name,status="missing")
                else:
                    record("cache",name,p,"installed")
    # Conservative incremental temporary+installed data. Existing model bytes
    # are not double-counted; only direct missing items and a 512MiB reserve.
    package_mib = {"fastapi":30,"uvicorn":20,"python-multipart":10,"numpy":100,
                   "opencv-python":220,"pillow":70,"onnxruntime":130,"rembg":400,
                   "paddleocr":300,"paddlepaddle":900,"faster-whisper":400,"edge-tts":40}
    additional=512*mib
    additional += sum(package_mib.get(k,100)*mib for k in missing_packages)
    if missing_tools:
        additional += 500*mib
    additional += sum(int(penv.MODELS[k]["size"])*2 for k in missing_models)
    additional += sum({"ocr":180,"whisper":1000,"u2net":400,"u2netp":32}[k]*mib for k in missing_caches)
    log(f"[发现] 预计额外安装空间 {additional/2**30:.2f} GiB（含安全暂存；有效现有文件不重复下载）")
    return {"environment":env,"estimated_additional_bytes":additional,"details":details,
            "missing":{"packages":missing_packages,"tools":missing_tools,"models":missing_models,"caches":missing_caches}}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="片炉桌面应用 · 安装与首次使用环境准备")
    parser.add_argument("--profile", choices=["core", "full"], default="full")
    parser.add_argument("--check-only", action="store_true", help="仅离线核验，不下载或安装")
    parser.add_argument("--index-url", default=None)
    parser.add_argument("--cache-task", choices=list(CACHE_LABELS), help=argparse.SUPPRESS)
    parser.add_argument("--discover-existing", action="store_true", help="只读查找可复用的现有组件")
    parser.add_argument("--source-root", type=Path, help="明确的旧片炉项目目录（可省略）")
    parser.add_argument("--reuse-config", type=Path, help="输出复用配置 JSON")
    parser.add_argument("--status-out", type=Path, help="将完整/基础安装最终状态原子写入 JSON")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if args.discover_existing:
        if args.reuse_config is None:
            parser.error("--discover-existing 需要 --reuse-config")
        try:
            result = discover_existing(args.source_root, args.profile)
            target = args.reuse_config.resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            import uuid
            temp = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
            try:
                temp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(temp, target)
            finally:
                temp.unlink(missing_ok=True)
            return 0
        except (OSError, ValueError) as exc:
            log(f"[FAIL] 现有组件发现失败：{exc}")
            return 1
    if args.cache_task:
        return _cache_action(args.cache_task, args.check_only)
    status = None
    failed = set()
    try:
        if not (sys.version_info[:2] in ((3,12), (3,13)) and sys.maxsize > 2**32):
            return _finish_status(args,None,2,"config","桌面版要求 64 位 Python 3.12/3.13")
        if not args.check_only and (os.environ.get("PIANFORGE_DESKTOP") != "1" or not all(
                os.environ.get(k) for k in ("PIANFORGE_MODELS", "PIANFORGE_TOOLS", "PIANFORGE_DATA", "PIANFORGE_WORKSHOP"))):
            return _finish_status(args,None,2,"config","请使用片炉桌面安装器启动准备流程，防止修改其他 Python 环境")
        log(f"片炉 PianForge · {'完整' if args.profile=='full' else '基础'}运行环境 · {'仅离线检查' if args.check_only else '安装并检查'}")
        status = runtime_status(args.profile)
        if args.check_only or not any(status.values()):
            return _finish_status(args,status,0 if not any(status.values()) else 1)
        if status.get("probe_errors") and not any(status[name] for name in ("packages","tools","models","caches")):
            return _finish_status(args,status,1,"probe")
        if not _disk_check(status):
            return _finish_status(args,status,1,"space")
        if status["packages"]:
            log("安装缺失/版本不符的 Python 组件（使用片炉专用解释器）…")
            specs = penv.package_specs(status["packages"])
            reinstall = any(penv._installed_version(key) is not None for key in status["packages"])
            if reinstall:
                specs = ["--force-reinstall", *specs]
            if not penv.run_pip_install(specs, log=log, index_url=args.index_url or os.environ.get("PIANFORGE_PIP_INDEX_URL")):
                failed.update(("packages",k) for k in status["packages"])
                log("[warn] 部分 Python 组件未安装；继续其他可独立修复项，最后复检。")
        if status["tools"]:
            if not penv.install_ffmpeg(log=log):
                failed.update(("tools",k) for k in status["tools"])
        if status["models"]:
            log("下载工坊本地模型；校验通过才替换。模型仅存本机，不上传视频。")
            if not penv.install_models(status["models"], log=log):
                failed.update(("models",k) for k in status["models"])
        for task in status["caches"]:
            if not prepare_cache(task):
                failed.add(("caches",task))
        log("重新核验完整安装结果…")
        status = runtime_status(args.profile)
        return _finish_status(args,status,0 if not any(status.values()) else 1,attempted_failures=failed)
    except Exception as exc:
        # A model/library/network exception may contain endpoints or credentials.
        # Only report its type to the structured result and final UI message.
        message = f"安装检查发生异常（{type(exc).__name__}）"
        return _finish_status(args,status,1,"exception",message,attempted_failures=failed)


if __name__ == "__main__":
    raise SystemExit(main())
