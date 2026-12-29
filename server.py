"""片炉 PianForge · 本地 Web 服务（FastAPI）"""
from __future__ import annotations

import hmac
import json
import os
import re
import shutil
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import engine as engine_core
from engine import FFMPEG, probe, save_frame
from engine.analyze import analyze_video, save_project, segment_rgba
from engine.render import render_video, font_path
from engine.tts import VOICES
from engine import workshop_api
import pianforge_env as penv

BASE = Path(__file__).resolve().parent
STATIC_DIR = BASE / "static"
DATA_DIR = Path(os.environ.get("PIANFORGE_DATA", str(BASE / "data" / "projects")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
PROJECT_LOCK = threading.RLock()
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
ANALYZE_LOCK = threading.Lock()  # OCR / ASR / 分割模型是进程级缓存，拆解任务串行执行更稳

app = FastAPI(title="片炉 PianForge", version="0.3.2")
if os.environ.get("PIANFORGE_DESKTOP") != "1":
    # Legacy source/browser mode is unchanged. Installed desktop is private
    # to the owning app's WebView; all resources require the ephemeral token.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def desktop_access(request: Request, call_next):
    if os.environ.get("PIANFORGE_DESKTOP") == "1":
        expected_host = "127.0.0.1:" + os.environ.get("PIANFORGE_PORT", "8765")
        expected_token = os.environ.get("PIANFORGE_DESKTOP_TOKEN", "")
        provided_token = request.headers.get("X-PianForge-Desktop", "")
        origin = request.headers.get("Origin")
        correct_token = bool(expected_token) and hmac.compare_digest(
            expected_token.encode("utf-8"), provided_token.encode("utf-8"))
        if (request.headers.get("Host") != expected_host or
                (origin is not None and origin != "http://" + expected_host) or
                request.headers.get("Sec-Fetch-Site") == "cross-site" or not correct_token):
            return JSONResponse({"detail": "仅允许片炉桌面应用访问"}, status_code=403)
    return await call_next(request)
app.mount("/media", StaticFiles(directory=str(DATA_DIR)), name="media")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
# Preserve legacy thumbnail URLs while only serving the three known asset
# filenames from the original per-template directory, including external ones.
@app.get("/workshop_media/templates/{tid}/{filename}")
def workshop_template_asset(tid: str, filename: str):
    path = workshop_api.service.template_asset_file(tid, filename)
    return FileResponse(str(path))


app.mount("/workshop_media", StaticFiles(directory=str(workshop_api.WORKSHOP_DIR)), name="workshop_media")
app.include_router(workshop_api.router)


def _pid(): return "p_" + uuid.uuid4().hex[:8]


def _jid(): return "j_" + uuid.uuid4().hex[:10]


def pdir(pid: str) -> Path:
    p = DATA_DIR / pid
    if not pid or not re.fullmatch(r"p_[0-9a-f]{8}", pid) or not p.is_dir():
        raise HTTPException(404, "项目不存在")
    return p


def load_project(pid: str) -> dict:
    d = pdir(pid)
    f = d / "project.json"
    if not f.exists():
        raise HTTPException(404, "项目不存在")
    return json.loads(f.read_text(encoding="utf-8"))


def _create_from_file(src: Path, name: str | None = None, original_path: str | None = None) -> dict:
    if not src.exists() or not src.is_file():
        raise HTTPException(400, f"文件不存在：{src}")
    ext = src.suffix.lower()
    if ext not in VIDEO_EXTS:
        raise HTTPException(400, "只支持视频文件：" + " / ".join(sorted(VIDEO_EXTS)))
    pid = _pid()
    d = DATA_DIR / pid
    d.mkdir(parents=True, exist_ok=True)
    ref_rel = "reference" + ext
    shutil.copyfile(src, d / ref_rel)
    try:
        meta = probe(d / ref_rel)
    except Exception as e:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, f"无法解析这个视频：{e}")
    assets = d / "assets"; assets.mkdir(exist_ok=True)
    # 封面图：取稍晚一点的非黑帧（导入后用 cv2 读帧更稳）
    thumb_rel = None
    try:
        import cv2
        cap = cv2.VideoCapture(str(d / ref_rel))
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        for ratio in (0.45, 0.25, 0.65, 0.08):
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(total * ratio)))
            ok, frame = cap.read()
            if ok and frame is not None and float(frame.mean()) > 4:
                cv2.imwrite(str(assets / "thumb.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
                thumb_rel = "assets/thumb.jpg"
                break
        cap.release()
    except Exception:
        thumb_rel = None
    if thumb_rel is None:
        try:
            save_frame(d / ref_rel, min(0.5, meta["duration"] * 0.2), assets / "thumb.jpg", 88)
            thumb_rel = "assets/thumb.jpg"
        except Exception:
            pass
    proj = {
        "id": pid, "name": (name or src.stem).strip()[:60] or src.stem, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "reference": {"file": ref_rel, "original_name": src.name, "original_path": original_path or str(src), "size": meta["size"]},
        "meta": meta, "thumb": thumb_rel, "status": "imported", "sprites": [], "texts": [], "events": [], "ocr": [],
        "audio": {}, "effects": {}, "outputs": [], "user_assets": [], "warnings": [],
    }
    save_project(d, proj)
    return proj


def _summary(proj: dict) -> dict:
    return {
        "id": proj["id"], "name": proj.get("name"), "created_at": proj.get("created_at"), "status": proj.get("status"),
        "style_label": (proj.get("effects") or {}).get("style_label") or "", "format": (proj.get("effects") or {}).get("format") or "",
        "thumb": proj.get("thumb"), "meta": proj.get("meta"), "output_count": len(proj.get("outputs") or []),
        "sprites": len(proj.get("sprites") or []), "texts": len(proj.get("texts") or []),
        "transcript": (proj.get("audio") or {}).get("transcript") or "",
        "first_output": (proj.get("outputs") or [None])[-1],
    }


def _new_job(pid: str, kind: str) -> dict:
    job = {"id": _jid(), "project_id": pid, "kind": kind, "status": "queued", "pct": 0, "stage": "排队中", "message": "",
           "error": None, "result": None, "created": time.time()}
    with JOBS_LOCK:
        JOBS[job["id"]] = job
    return job


def _update_job(job_id: str, **kw):
    with JOBS_LOCK:
        j = JOBS.get(job_id)
        if j is not None:
            j.update(kw)


def _job_progress(job_id: str):
    def cb(pct, stage, msg=""):
        _update_job(job_id, pct=int(pct), stage=stage, message=msg, status="running")
    return cb


def _refresh_runtime_binaries():
    """Refresh every module that captured FFMPEG at import time (after self-install)."""
    global FFMPEG
    exe, _ = engine_core.refresh_binaries()
    FFMPEG = exe
    for modname in ("engine.analyze", "engine.render", "engine.template", "engine.template_pack"):
        module = sys.modules.get(modname)
        if module is not None and hasattr(module, "FFMPEG"):
            setattr(module, "FFMPEG", exe)


ENV_MANAGER = penv.InstallManager(refresh_callback=_refresh_runtime_binaries)


class ImportIn(BaseModel):
    path: str
    name: str | None = None


class ImportFolderIn(BaseModel):
    path: str


class CutoutIn(BaseModel):
    t: float
    box: list[int]


class CopyIn(BaseModel):
    format: str = "auto"
    topic: str = ""
    option_a: str = ""
    option_b: str = ""
    option_c: str = ""


class EnvInstallIn(BaseModel):
    targets: list[str] | None = None


@app.get("/api/environment")
def environment():
    """Fresh runtime component report + currently running install job (if any)."""
    return ENV_MANAGER.payload()


@app.post("/api/environment/install")
def environment_install(body: EnvInstallIn | None = None):
    job, started = ENV_MANAGER.start(body.targets if body else None)
    return {"job": job, "started": started}


@app.get("/api/environment/jobs/{job_id}")
def environment_job(job_id: str):
    job = ENV_MANAGER.snapshot(job_id)
    if job is None:
        raise HTTPException(404, "安装任务不存在或服务已重启")
    return {"job": job}


@app.get("/")
def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
def health():
    return {"ok": True, "name": "片炉 PianForge", "version": "0.3.2", "ffmpeg": FFMPEG, "font": font_path(), "voices": len(VOICES),
            "environment_ready": ENV_MANAGER.payload()["ready"]}


@app.get("/api/voices")
def voices():
    return {"voices": VOICES}


@app.get("/api/projects")
def list_projects():
    items = []
    for d in sorted(DATA_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        f = d / "project.json"
        if d.is_dir() and f.exists():
            try:
                items.append(_summary(json.loads(f.read_text(encoding="utf-8"))))
            except Exception:
                pass
    return {"projects": items}


@app.post("/api/projects/upload")
async def upload_project(file: UploadFile = File(...), name: str | None = Form(None)):
    suffix = Path(file.filename or "upload.mp4").suffix.lower()
    if suffix not in VIDEO_EXTS:
        raise HTTPException(400, "只支持视频文件：" + " / ".join(sorted(VIDEO_EXTS)))
    pid = _pid(); d = DATA_DIR / pid; d.mkdir(parents=True)
    tmp = d / ("reference" + suffix)
    try:
        with open(tmp, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
        if tmp.stat().st_size == 0:
            raise HTTPException(400, "上传的文件是空的")
        meta = probe(tmp)
        assets = d / "assets"; assets.mkdir(exist_ok=True)
        thumb_rel = None
        try:
            import cv2
            cap = cv2.VideoCapture(str(tmp)); total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            for ratio in (0.45, 0.25, 0.65, 0.08):
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(total * ratio)))
                ok, frame = cap.read()
                if ok and frame is not None and float(frame.mean()) > 4:
                    cv2.imwrite(str(assets / "thumb.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 88]); thumb_rel = "assets/thumb.jpg"; break
            cap.release()
        except Exception:
            pass
        proj = {"id": pid, "name": (name or Path(file.filename or "参考片").stem).strip()[:60], "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "reference": {"file": tmp.name, "original_name": file.filename, "original_path": file.filename, "size": meta["size"]},
                "meta": meta, "thumb": thumb_rel, "status": "imported", "sprites": [], "texts": [], "events": [], "ocr": [],
                "audio": {}, "effects": {}, "outputs": [], "user_assets": [], "warnings": []}
        save_project(d, proj)
        return proj
    except HTTPException:
        raise
    except Exception as e:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, f"导入失败：{e}")


@app.post("/api/projects/import")
def import_project(body: ImportIn):
    src = Path(body.path.strip().strip('"'))
    if not src.exists():
        raise HTTPException(400, f"找不到文件：{src}")
    if src.is_dir():
        raise HTTPException(400, "这是一个文件夹，请使用「导入整个文件夹」")
    proj = _create_from_file(src, body.name)
    return proj


@app.post("/api/projects/import-folder")
def import_folder(body: ImportFolderIn):
    src = Path(body.path.strip().strip('"'))
    if not src.is_dir():
        raise HTTPException(400, f"找不到文件夹：{src}")
    files = sorted([p for p in src.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS], key=lambda p: p.name)
    if not files:
        raise HTTPException(400, "文件夹里没有可导入的视频文件")
    created = []
    new_ids = []
    for p in files[:30]:
        # 如果同名同路径已导入过，不重复导入
        dup = None
        for d in DATA_DIR.iterdir():
            f = d / "project.json"
            if d.is_dir() and f.exists():
                try:
                    j = json.loads(f.read_text(encoding="utf-8"))
                    if j.get("reference", {}).get("original_path") == str(p):
                        dup = j
                        break
                except Exception:
                    pass
        if dup is not None:
            created.append(dup); continue
        try:
            item = _create_from_file(p, p.stem, str(p))
            created.append(item); new_ids.append(item["id"])
        except HTTPException as e:
            pass
    return {"projects": [_summary(x) for x in created], "count": len(created), "new_ids": new_ids}


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    return load_project(pid)


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    d = pdir(pid)
    shutil.rmtree(d, ignore_errors=True)
    return {"ok": True}


@app.post("/api/projects/{pid}/analyze")
def start_analyze(pid: str):
    load_project(pid)
    with JOBS_LOCK:
        for j in JOBS.values():
            if j["project_id"] == pid and j["kind"] == "analyze" and j["status"] in ("queued", "running"):
                return j
    job = _new_job(pid, "analyze")
    _update_job(job["id"], status="running", pct=2, stage="准备拆解", message="读取参考片…")

    def work():
        queued = not ANALYZE_LOCK.acquire(blocking=False)
        if queued:
            _update_job(job["id"], status="running", pct=2, stage="排队等待", message="前一条参考片拆解完成后自动开始")
            ANALYZE_LOCK.acquire()
        try:
            d = DATA_DIR / pid
            proj = json.loads((d / "project.json").read_text(encoding="utf-8"))
            proj = analyze_video(proj, d, _job_progress(job["id"]))
            with PROJECT_LOCK:
                save_project(d, proj)
            _update_job(job["id"], status="done", pct=100, stage="拆解完成", message="配方已生成", result={"project_id": pid})
        except Exception as e:
            traceback.print_exc()
            _update_job(job["id"], status="error", stage="拆解失败", error=str(e))
        finally:
            ANALYZE_LOCK.release()

    threading.Thread(target=work, daemon=True).start()
    return job


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    with JOBS_LOCK:
        j = JOBS.get(job_id)
    if j is None:
        raise HTTPException(404, "任务不存在或服务已重启")
    return j


@app.post("/api/projects/{pid}/assets")
async def upload_asset(pid: str, kind: str = Query(..., pattern="^(bg|voice|bgm)$"), file: UploadFile = File(...)):
    d = pdir(pid)
    ext = Path(file.filename or "").suffix.lower()
    allowed = (VIDEO_EXTS | IMAGE_EXTS) if kind == "bg" else AUDIO_EXTS
    if ext not in allowed:
        raise HTTPException(400, f"不支持的文件格式 {ext or '(无扩展名)'}，可用：" + " / ".join(sorted(allowed)))
    user = d / "user"; user.mkdir(exist_ok=True)
    aid = "a_" + uuid.uuid4().hex[:10]
    stored = user / f"{kind}_{aid}{ext}"
    total = 0
    limit = 512 * 1024 * 1024
    with open(stored, "wb") as out:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                out.close(); stored.unlink(missing_ok=True)
                raise HTTPException(400, "文件太大（上限 512MB）")
            out.write(chunk)
    if total == 0:
        stored.unlink(missing_ok=True)
        raise HTTPException(400, "上传的文件是空的")
    asset = {"id": aid, "kind": kind, "name": file.filename or stored.name, "url": f"user/{stored.name}", "size": total, "ext": ext}
    with PROJECT_LOCK:
        proj = load_project(pid)
        proj.setdefault("user_assets", []).append(asset)
        save_project(d, proj)
    return asset


def _asset(proj: dict, aid: str | None, kind: str) -> dict | None:
    if not aid:
        return None
    for a in proj.get("user_assets", []):
        if a.get("id") == aid and a.get("kind") == kind:
            return a
    return None


@app.post("/api/projects/{pid}/generate")
def start_generate(pid: str, payload: dict):
    d = pdir(pid)
    with PROJECT_LOCK:
        proj = load_project(pid)
    if proj.get("status") != "analyzed":
        raise HTTPException(400, "请先拆解这条参考片，再生成新片")
    with JOBS_LOCK:
        for j in JOBS.values():
            if j["project_id"] == pid and j["kind"] == "generate" and j["status"] in ("queued", "running"):
                raise HTTPException(409, "这个项目已有一个生成任务在运行，请等它完成")
    # 解析并校验素材引用
    spec = {k: v for k, v in (payload or {}).items() if not str(k).startswith("_")}
    bg = dict(spec.get("background") or {})
    if bg.get("asset_id"):
        a = _asset(proj, bg.get("asset_id"), "bg")
        if not a:
            raise HTTPException(400, "背景素材不存在，请重新上传")
        spec["_bg_path"] = str(d / a["url"])
        bg["kind"] = "asset"; bg["name"] = a["name"]; bg.pop("asset_id", None)
    elif bg.get("kind") == "reference" or bg.get("kind") in (None, "", "ref"):
        bg = {"kind": "reference", "name": "参考片底图"}
    else:
        bg = {"kind": "reference", "name": "参考片底图"}
    spec["background"] = bg
    voice = dict(spec.get("voice") or {})
    if voice.get("provider") == "upload":
        a = _asset(proj, voice.get("asset_id"), "voice")
        if not a:
            raise HTTPException(400, "上传的配音音频不存在，请重新上传")
        spec["_voice_path"] = str(d / a["url"])
        voice["name"] = a.get("name")
        voice.pop("asset_id", None)
    elif voice.get("provider", "edge") == "edge":
        if not (spec.get("hook_text") or "").strip():
            voice["provider"] = "none"
        else:
            voice.setdefault("voice", "zh-CN-XiaoxiaoNeural"); voice.setdefault("rate", "+8%"); voice.setdefault("pitch", "+0Hz")
    voice.pop("asset_id", None)
    spec["voice"] = voice
    bgm = dict(spec.get("bgm") or {})
    if bgm.get("source") == "asset":
        a = _asset(proj, bgm.get("asset_id"), "bgm")
        if not a:
            raise HTTPException(400, "上传的配乐音频不存在，请重新上传")
        spec["_bgm_path"] = str(d / a["url"])
        bgm["name"] = a.get("name")
    bgm.pop("asset_id", None)
    if bgm.get("source") not in ("ref", "asset", "none"):
        bgm["source"] = "ref"
    spec["bgm"] = bgm
    if "labels" not in spec or spec["labels"] is None:
        spec["labels"] = []
    if not isinstance(spec["labels"], list):
        raise HTTPException(400, "labels 必须是数组")
    # 最多 12 条：空字符串是原槽位的占位符（清空某槽但不让后续标签错位），必须保留
    spec["labels"] = [str(x if x is not None else "").strip()[:40] for x in spec["labels"]][:12]
    ids_ok = {s["id"] for s in proj.get("sprites", [])}
    if spec.get("sprite_ids") is not None:
        if not isinstance(spec["sprite_ids"], list):
            raise HTTPException(400, "sprite_ids 必须是数组")
        spec["sprite_ids"] = [str(x) for x in spec["sprite_ids"] if str(x) in ids_ok]
    try:
        spec["duration"] = max(1.5, min(80.0, float(spec.get("duration") or proj["meta"]["duration"])))
    except Exception:
        raise HTTPException(400, "duration 必须是秒数")
    spec["hook_text"] = str(spec.get("hook_text") or "").strip()[:400]
    spec["sfx"] = bool(spec.get("sfx", True))
    spec["sync_timing"] = bool(spec.get("sync_timing", True))
    spec["title"] = str(spec.get("title") or "").strip()[:60]
    try:
        spec["text_size_scale"] = max(0.6, min(1.8, float(spec.get("text_size_scale") or 1.0)))
    except Exception:
        spec["text_size_scale"] = 1.0
    if spec.get("seed") in ("", None):
        spec.pop("seed", None)
    for k in ("fill", "stroke"):
        if spec.get(k) and not re.fullmatch(r"#[0-9a-fA-F]{6}", str(spec[k])):
            raise HTTPException(400, f"{k} 必须是 #RRGGBB 颜色")
    # 去掉内部字段，保存公开 spec
    public_spec = {k: v for k, v in spec.items() if not k.startswith("_")}
    out_id = uuid.uuid4().hex[:6]
    job = _new_job(pid, "generate")
    _update_job(job["id"], status="running", pct=2, stage="开始生成", message="正在准备配方…")

    def work():
        try:
            result = render_video(proj, d, spec, out_id, _job_progress(job["id"]))
            result["spec"] = public_spec
            with PROJECT_LOCK:
                fresh = load_project(pid)
                fresh.setdefault("outputs", []).append(result)
                save_project(d, fresh)
            _update_job(job["id"], status="done", pct=100, stage="生成完成", message="新片已合成", result=result)
        except Exception as e:
            traceback.print_exc()
            _update_job(job["id"], status="error", stage="生成失败", error=str(e))

    threading.Thread(target=work, daemon=True).start()
    return job


@app.post("/api/projects/{pid}/cutout")
def manual_cutout(pid: str, body: CutoutIn):
    d = pdir(pid)
    with PROJECT_LOCK:
        proj = load_project(pid)
    ref = d / proj["reference"]["file"]
    W, H = int(proj["meta"]["width"]), int(proj["meta"]["height"])
    x, y, w, h = [int(v) for v in body.box]
    x = max(0, min(W - 8, x)); y = max(0, min(H - 8, y)); w = max(8, min(w, W - x)); h = max(8, min(h, H - y))
    import cv2
    from PIL import Image
    import numpy as np
    cap = cv2.VideoCapture(str(ref))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    idx = max(0, min(total - 1, int(round(max(0.0, min(body.t, proj["meta"]["duration"] - 0.05)) * fps))))
    cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise HTTPException(400, "无法在该时间点读取画面")
    crop = frame[y:y + h, x:x + w]
    with _engine_lock():
        seg = segment_rgba(crop)
    arr = np.asarray(seg.convert("RGBA")); alpha = arr[..., 3]
    ys, xs = np.where(alpha > 16)
    if len(xs) < 20:
        raise HTTPException(400, "框选区域里没有可抠出的主体，请扩大选区或换一帧")
    dx, dy = int(xs.min()), int(ys.min())
    x2, y2 = int(xs.max()) + 1, int(ys.max()) + 1
    trim = seg.crop((dx, dy, x2, y2)); tw, th = trim.size
    if tw < 12 or th < 12:
        raise HTTPException(400, "选区太小，抠出的图层不足 12 像素")
    sp_dir = d / "assets" / "sprites"; sp_dir.mkdir(parents=True, exist_ok=True)
    existing = [s["id"] for s in proj.get("sprites", []) if str(s["id"]).startswith("m")]
    n = 1
    while f"m{n:02d}" in existing:
        n += 1
    sid = f"m{n:02d}"
    sfile = sp_dir / f"manual_{sid}.png"; trim.save(sfile)
    thumb = Image.new("RGB", (tw, th), (30, 32, 38)); thumb.paste(trim, (0, 0), trim); thumb.thumbnail((220, 220))
    tfile = sp_dir / f"manual_{sid}_thumb.jpg"; thumb.save(tfile, quality=88)
    bbox = [x + dx, y + dy, tw, th]
    sp = {"id": sid, "kind": "manual", "url": f"assets/sprites/{sfile.name}", "thumb": f"assets/sprites/{tfile.name}", "event_id": None,
          "t_start": 0.45, "bbox": bbox, "orig_bbox": bbox, "w": tw, "h": th, "moving": False, "track": [], "aspect": round(tw / max(1, th), 3), "label": f"手动图层 {sid}"}
    with PROJECT_LOCK:
        fresh = load_project(pid)
        fresh.setdefault("sprites", []).append(sp)
        save_project(d, fresh)
    return {"sprite": sp, "project": fresh}


def _engine_lock():
    from engine.analyze import get_lock
    return get_lock()


@app.post("/api/copy/generate")
def copy_generate(body: CopyIn):
    fmt = (body.format or "auto").lower()
    topic = (body.topic or "").strip() or "眼前这个选择"
    a = (body.option_a or "").strip(); b = (body.option_b or "").strip(); c = (body.option_c or "").strip()
    opts = [x for x in (a, b, c) if x]
    templates = {
        "dilemma": {
            "hook": f"只能选一个，{a or '左边'}还是{b or '右边'}？想好了再回答——选错，可就回不了头了。",
            "labels": opts[:2] if len(opts) >= 2 else [],
        },
        "suspense": {
            "hook": f"{topic}到底哪一个才安全？快点告诉我，来不及了，你只有三秒钟！",
            "labels": opts[:3] if len(opts) >= 2 else [],
        },
        "countdown": {
            "hook": f"来猜猜看，{topic}到底能撑多久？答案可能和你想的完全不一样。",
            "labels": opts[:3] if len(opts) >= 2 else ["很久很久", "一眨眼", "说不准"],
        },
        "emotional": {
            "hook": f"你认真算过吗？关于{topic}，还能陪你多少时间？别等来不及了才想起回头。",
            "labels": opts[:3] if len(opts) >= 2 else ["十年", "一百年", "永远"],
        },
        "brainrot": {
            "hook": f"别眨眼，{topic}下一秒就要出手了——你能撑到第几秒？我反正是没撑住。",
            "labels": opts[:3] if len(opts) >= 2 else ["啊？", "就这？", "？？？"],
        },
    }
    if fmt == "auto":
        if re.search(r"(陪|守护|爸妈|父母|家人|时间|多久)", topic + a + b):
            fmt = "emotional"
        elif len(opts) >= 2 and re.search(r"(选|还是|救|吃|要)", topic + a + b):
            fmt = "dilemma"
        elif re.search(r"(撑|活|多久|过期|几|倒计时|时间)", topic):
            fmt = "countdown"
        else:
            fmt = "suspense"
    tpl = templates.get(fmt, templates["suspense"])
    label_map = {"dilemma": "二选一互动", "suspense": "悬念钩子", "countdown": "倒计时悬念", "emotional": "亲情共鸣", "brainrot": "脑洞整活"}
    return {"format": fmt, "format_label": label_map.get(fmt, fmt), "hook_text": tpl["hook"], "labels": tpl["labels"], "source": "local-template"}


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PIANFORGE_PORT", "8765"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
