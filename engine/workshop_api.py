"""片炉 PianForge · 模板换背景工坊（Workshop）后端。

数据独立于旧的单视频拆解项目，默认存放在 data/workshop/（可用 PIANFORGE_WORKSHOP 覆盖）。
- 模板：登记参考短视频 → 子进程提取首帧参考底帧与主体轮廓分析（BiRefNet / 回退 u2net）→ 可反复换任意背景
- 背景：6 张内置样例 + 上传 / 导入文件夹（图片或视频首帧）
- 生成：整帧换底 + 只迁移后加叠加层（旧主体/旧场景不保留）；单个或笛卡尔积批量，每个成片由独立 worker 子进程完成
- 成片：H.264 MP4，原音轨不重编码（AAC/MP3 copy），带音轨 MD5 一致性校验
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import cv2
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from engine import imwrite_unicode, probe
from engine.template import matte_backend_info, read_background
from engine.template_pack import load_pack
from engine.storage import DiskSpaceError, estimate_prepare, estimate_render, require_space

ROOT = Path(__file__).resolve().parents[1]
WORKSHOP_DIR = Path(os.environ.get("PIANFORGE_WORKSHOP", str(ROOT / "data" / "workshop")))
SAMPLES_BG_DIR = ROOT / "samples" / "backgrounds"
SAMPLES_PICK_DIR = ROOT / "samples" / "workshop" / "templates"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

GEN_CONCURRENCY = max(1, min(8, int(os.environ.get("PIANFORGE_GEN_CONCURRENCY", "3"))))
PREP_CONCURRENCY = max(1, min(4, int(os.environ.get("PIANFORGE_PREP_CONCURRENCY", "2"))))
MAX_BATCH_ITEMS = max(1, min(600, int(os.environ.get("PIANFORGE_MAX_BATCH_ITEMS", "120"))))
DEFAULT_MOTION = 0.035
DEFAULT_DATASET = os.environ.get("PIANFORGE_DATASET", str(SAMPLES_PICK_DIR))

DEMO_TEMPLATES = [
    ("dog.mp4", "狗狗 · 撒娇小心思"),
    ("dogbig.mp4", "狗狗 · 大特写"),
    ("fruit.mp4", "水果 · 夏日元气"),
    ("plant.mp4", "绿植 · 治愈日常"),
    ("pot.mp4", "多肉盆栽 · 萌趣"),
    ("publish.mp4", "发布页 · 关注引导"),
]

router = APIRouter(prefix="/api/workshop", tags=["workshop"])


def _now() -> float:
    return time.time()


def _atomic_write(path: Path, data: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Windows: 另一个线程/进程短暂读取目标文件时 os.replace 会抛 PermissionError。
    # 临时文件必须带 pid+线程+时间戳，避免多线程写同一目标时互相覆盖临时文件；
    # 替换失败则退避重试（读方只是毫秒级读取）。
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for attempt in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 39:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass
                raise
            time.sleep(0.03)


def _read_json(path: Path, default: Any):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _safe_stem(name: str, fallback: str = "video") -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(name or "")).strip(" ._")
    return (s or fallback)[:60]


class GenerateReq(BaseModel):
    template_ids: list[str] = Field(default_factory=list)
    background_ids: list[str] = Field(default_factory=list)
    motion: float | None = None
    title: str | None = None


class SingleGenerateReq(BaseModel):
    template_id: str
    background_id: str
    motion: float | None = None


class ImportPathReq(BaseModel):
    path: str
    recursive: bool = True
    auto_prepare: bool = True


class PrepareBatchReq(BaseModel):
    ids: list[str] = Field(default_factory=list)


class BackgroundPathReq(BaseModel):
    path: str


class WorkshopService:
    def __init__(self, root: Path | None = None, *, seed: bool | None = None):
        self.root = Path(root or WORKSHOP_DIR)
        self.root.mkdir(parents=True, exist_ok=True)
        self.templates_dir = self.root / "templates"
        self.jobs_dir = self.root / "jobs"
        self.bg_dir = self.root / "backgrounds"
        self.bg_files = self.bg_dir / "files"
        self.bg_thumbs = self.bg_dir / "thumbs"
        self.uploads_dir = self.root / "uploads" / "templates"
        for d in (self.templates_dir, self.jobs_dir, self.bg_files, self.bg_thumbs, self.uploads_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.templates: list[dict] = []
        self.backgrounds: list[dict] = []
        self.jobs: list[dict] = []
        self._prep_running: set[str] = set()
        self._gen_running: set[tuple[str, int]] = set()
        self._load()
        self.gen_pool = ThreadPoolExecutor(max_workers=GEN_CONCURRENCY, thread_name_prefix="pf-gen")
        self.prep_pool = ThreadPoolExecutor(max_workers=PREP_CONCURRENCY, thread_name_prefix="pf-prep")
        self._recover_interrupted()
        if seed is None:
            seed = os.environ.get("PIANFORGE_NO_SEED", "0") != "1" and not os.environ.get("PIANFORGE_WORKSHOP") and not os.environ.get("PIANFORGE_WORKSHOP_DIR")
        seed_bg = os.environ.get("PIANFORGE_SEED_BACKGROUNDS", "1") != "0"
        if seed and not self.backgrounds and not self.templates:
            # 默认 data/workshop 首次启动：内置背景 + 6 条示例模板（后台自动准备）
            self._seed_builtin_backgrounds()
            self._save_backgrounds()
            self._seed_demo_templates()
            self._save_templates()
        elif seed_bg and not self.backgrounds:
            # 隔离目录 / NO_SEED 测试：至少提供内置背景
            self._seed_builtin_backgrounds()
            self._save_backgrounds()
        if os.environ.get("PIANFORGE_AUTO_PREPARE_DEMO", "1") != "0":
            pending_demo = [t["id"] for t in self.templates if t.get("demo") and t.get("status") == "pending"]
            if pending_demo:
                # 后台线程等 __init__ 完成后再提交，避免在锁内启动线程
                threading.Thread(target=self._later_prepare, args=(pending_demo,), daemon=True).start()

    # ------------------------------------------------------------------ storage
    def _load(self):
        self.templates = _read_json(self.root / "templates.json", [])
        self.backgrounds = _read_json(self.root / "backgrounds.json", [])
        self.jobs = _read_json(self.root / "jobs.json", [])
        if not isinstance(self.templates, list): self.templates = []
        if not isinstance(self.backgrounds, list): self.backgrounds = []
        if not isinstance(self.jobs, list): self.jobs = []
        # v1.1：工坊渲染改为整帧换底；旧缓存里的「主体已就绪」不再是产品口径
        for t in self.templates:
            if t.get("status") == "ready" and t.get("stage") in ("主体已就绪", "模板已就绪"):
                t["stage"] = "模板已就绪"

    def _save_templates(self):
        _atomic_write(self.root / "templates.json", self.templates)

    def _save_backgrounds(self):
        _atomic_write(self.root / "backgrounds.json", self.backgrounds)

    def _save_jobs(self):
        _atomic_write(self.root / "jobs.json", self.jobs)

    def _later_prepare(self, ids: list[str]):
        for tid in ids:
            self.enqueue_prepare(tid)

    def _recover_interrupted(self):
        now = _now()
        changed_t = False
        for t in self.templates:
            if t.get("status") in ("queued", "extracting"):
                t.update(status="failed", error="服务重启导致准备中断，请重新准备", stage="已中断", updated_at=now)
                changed_t = True
        if changed_t:
            self._save_templates()
        changed_j = False
        for j in self.jobs:
            dirty = False
            for it in j.get("items", []):
                if it.get("status") in ("running", "pending"):
                    it.update(status="failed", error="服务重启导致任务中断，请重新生成", stage="已中断")
                    dirty = True
            if dirty:
                self._refresh_job(j, save=False)
                changed_j = True
        if changed_j:
            self._save_jobs()

    # ------------------------------------------------------------------ builtin seeds
    def _add_bg_record(self, name: str, file_path: Path, *, builtin: bool = False) -> dict | None:
        bid = "b_" + uuid.uuid4().hex[:8]
        thumb = self.bg_thumbs / (bid + ".jpg")
        try:
            img = read_background(file_path, 270, 405)
            if not imwrite_unicode(thumb, img, [int(cv2.IMWRITE_JPEG_QUALITY), 92]):
                pass
        except Exception:
            # 背景缩略图生成失败不阻止登记，后续预览会显示占位
            pass
        kind = "image" if file_path.suffix.lower() in IMAGE_EXTS else "video"
        rec = {
            "id": bid, "name": name, "path": str(file_path.resolve()), "kind": kind,
            "thumb": f"backgrounds/thumbs/{bid}.jpg", "builtin": builtin, "created_at": _now(),
        }
        return rec

    def _seed_builtin_backgrounds(self):
        if not SAMPLES_BG_DIR.exists():
            return
        names = {
            "01": "海边日落", "02": "森林晨雾", "03": "雪山湖泊",
            "04": "城市夜色", "05": "温暖咖啡馆", "06": "花海草甸",
        }
        for f in sorted(SAMPLES_BG_DIR.glob("*.jpg")):
            if f.name.startswith("_"):
                continue
            key = f.stem[:2]
            name = names.get(key, f.stem.replace("_", " "))
            rec = self._add_bg_record(name, f, builtin=True)
            if rec:
                self.backgrounds.append(rec)

    def _seed_demo_builtin(self):
        self._seed_builtin_backgrounds()
        self._save_backgrounds()
        if not self.templates:
            self._seed_demo_templates()
            self._save_templates()

    def _seed_demo_templates(self):
        for fname, title in DEMO_TEMPLATES:
            src = SAMPLES_PICK_DIR / fname
            if src.exists():
                self._register_template_path(src, name=title, demo=True, prepare_now=False)

    # ------------------------------------------------------------------ templates
    def _register_template_path(self, src: Path, *, name: str | None = None, demo: bool = False,
                                prepare_now: bool = False) -> dict:
        tid = "t_" + uuid.uuid4().hex[:8]
        tdir = self.templates_dir / tid
        tdir.mkdir(parents=True, exist_ok=True)
        rec = {
            "id": tid, "name": name or src.stem, "source_path": str(src.resolve()), "filename": src.name,
            "status": "pending", "progress": 0.0, "stage": "等待准备", "error": None,
            "width": None, "height": None, "fps": None, "duration": None, "size": src.stat().st_size if src.exists() else 0,
            "has_audio": None, "audio_codec": None, "audio_md5_src": "",
            "matte_backend": None, "matte_seconds": None, "subject_area_pct": None, "subject_bbox": None,
            "thumb_url": "", "clean_url": "", "matte_url": "", "source_url": f"/api/workshop/templates/{tid}/source",
            "pack_ready": False, "pack_error": "",
            "demo": bool(demo), "created_at": _now(), "prepared_at": None, "updated_at": _now(),
        }
        self.templates.append(rec)
        return rec

    def _apply_template_meta(self, t: dict, meta: dict):
        tdir = self.templates_dir / t["id"]
        t.update({
            "width": meta.get("width"), "height": meta.get("height"), "fps": meta.get("fps"),
            "duration": meta.get("duration"), "frames": meta.get("frames"),
            "has_audio": meta.get("has_audio"), "audio_codec": meta.get("audio_codec"),
            "audio_md5_src": meta.get("audio_md5_src", ""),
            "matte_backend": meta.get("matte_backend"), "matte_seconds": meta.get("matte_seconds"),
            "subject_area_pct": meta.get("subject_area_pct"), "subject_bbox": meta.get("subject_bbox"),
            "pack_ready": bool(meta.get("pack_ready")), "pack_error": meta.get("pack_error") or "",
            "pack_bake_seconds": meta.get("pack_bake_seconds"), "pack_bytes": meta.get("pack_bytes"),
            "status": "ready", "progress": 100.0, "stage": "模板已就绪", "error": None,
            "prepared_at": meta.get("prepared_at") or _now(),
            "thumb_url": f"/workshop_media/templates/{t['id']}/thumb.jpg",
            "clean_url": f"/workshop_media/templates/{t['id']}/clean.jpg",
            "matte_url": f"/workshop_media/templates/{t['id']}/matte.png",
            "updated_at": _now(),
        })
        if meta.get("source_size"):
            t["size"] = meta["source_size"]

    def _find_template(self, tid: str) -> dict | None:
        for t in self.templates:
            if t["id"] == tid:
                return t
        return None

    def _find_bg(self, bid: str) -> dict | None:
        for b in self.backgrounds:
            if b["id"] == bid:
                return b
        return None

    def _find_job(self, jid: str) -> dict | None:
        for j in self.jobs:
            if j["id"] == jid:
                return j
        return None

    def import_templates_path(self, path_str: str, *, recursive: bool = True, auto_prepare: bool = True) -> dict:
        raw = (path_str or "").strip().strip('"')
        if not raw:
            raise HTTPException(400, "请填写视频文件或文件夹路径")
        p = Path(raw).expanduser()
        try:
            p = p.resolve()
        except Exception:
            pass
        if not p.exists():
            raise HTTPException(400, f"路径不存在：{raw}")
        if p.is_file():
            if p.suffix.lower() not in VIDEO_EXTS:
                raise HTTPException(400, f"不是支持的视频格式：{p.suffix}")
            files = [p]
        else:
            it = p.rglob("*") if recursive else p.iterdir()
            files = sorted([f for f in it if f.is_file() and f.suffix.lower() in VIDEO_EXTS and not f.name.startswith(".")],
                           key=lambda x: str(x).lower())
            if len(files) > 20000:
                files = files[:20000]
        if not files:
            raise HTTPException(400, "这个路径下没有找到视频文件（支持 mp4/mov/mkv/webm/m4v 等）")

        with self.lock:
            existing = {os.path.normcase(t.get("source_path", "")) for t in self.templates}
            added = []
            skipped = 0
            for f in files:
                key = os.path.normcase(str(f))
                if key in existing:
                    skipped += 1
                    continue
                try:
                    size = f.stat().st_size
                except OSError:
                    continue
                if size < 512:
                    continue
                rec = self._register_template_path(f, prepare_now=False)
                existing.add(key)
                added.append(rec)
            if added:
                self._save_templates()
            added_ids = [t["id"] for t in added]

        queue_ids: list[str] = []
        note = ""
        if auto_prepare and added_ids:
            if len(added_ids) <= 20:
                queue_ids = added_ids
                for tid in queue_ids:
                    self.enqueue_prepare(tid)
            else:
                note = f"已登记 {len(added_ids)} 条；数量较多，未自动开始抠图，请点『准备待处理模板』分批/全部准备。"
        return {"added": len(added), "skipped": skipped, "scanned": len(files), "added_ids": added_ids,
                "queued": len(queue_ids), "note": note}

    def register_uploaded_template(self, stored_path: Path, original_name: str) -> dict:
        with self.lock:
            rec = self._register_template_path(stored_path, name=Path(original_name).stem or "未命名模板", prepare_now=False)
            self._save_templates()
        return rec

    def enqueue_prepare(self, tid: str) -> bool:
        with self.lock:
            t = self._find_template(tid)
            if not t:
                raise HTTPException(404, "模板不存在")
            if t["status"] == "ready":
                return False
            if tid in self._prep_running:
                return False
            self._prep_running.add(tid)
            t.update(status="queued", progress=0.0, stage="排队中", error=None, updated_at=_now())
            self._save_templates()
        try:
            self.prep_pool.submit(self._prep_one, tid)
        except Exception as e:
            with self.lock:
                self._prep_running.discard(tid)
                t = self._find_template(tid)
                if t:
                    t.update(status="failed", error=f"无法提交准备任务：{e}", updated_at=_now())
                    self._save_templates()
            raise
        return True

    def _set_template(self, tid: str, **kw):
        with self.lock:
            t = self._find_template(tid)
            if not t:
                return
            t.update(kw)
            t["updated_at"] = _now()
            self._save_templates()

    def _prep_one(self, tid: str):
        tdir = self.templates_dir / tid
        tdir.mkdir(parents=True, exist_ok=True)
        progress_path = tdir / "_progress.json"
        result_path = tdir / "_result.json"
        log_path = tdir / "_worker.log"
        try:
            for f in (progress_path, result_path):
                try: f.unlink(missing_ok=True)
                except Exception: pass
            with self.lock:
                t = self._find_template(tid)
                if not t:
                    return
                video = t["source_path"]
                if os.environ.get("PIANFORGE_DESKTOP") == "1":
                    require_space(self.root, estimate_prepare(t.get("size") or 0), "准备模板")
                t.update(status="extracting", progress=1.0, stage="启动首帧与叠加层分析…", error=None, updated_at=_now())
                self._save_templates()
            cmd = [sys.executable, "-m", "engine.workshop_worker", "--mode", "extract",
                   "--progress", str(progress_path), "--result", str(result_path),
                   "--template-dir", str(tdir), "--video", video]
            env = dict(os.environ); env["PYTHONIOENCODING"] = "utf-8"; env["PYTHONUNBUFFERED"] = "1"
            with open(log_path, "wb") as logf:
                proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=logf, stderr=subprocess.STDOUT, env=env,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                last = 0.0
                while proc.poll() is None:
                    now = _now()
                    if now - last > 0.3:
                        last = now
                        pr = _read_json(progress_path, None)
                        if isinstance(pr, dict):
                            self._set_template(tid, progress=min(96.0, max(0.0, float(pr.get("pct", 0.0)))),
                                               stage=str(pr.get("stage") or "处理中…"))
                    time.sleep(0.2)
            res = _read_json(result_path, None)
            if isinstance(res, dict) and res.get("ok"):
                with self.lock:
                    t = self._find_template(tid)
                    if t:
                        self._apply_template_meta(t, res.get("meta") or {})
                        self._save_templates()
            else:
                err = (res or {}).get("error") if isinstance(res, dict) else None
                if not err:
                    tail = ""
                    try:
                        tail = log_path.read_text(encoding="utf-8", errors="replace")[-500:]
                    except Exception:
                        pass
                    err = f"准备进程退出（code {proc.returncode}）：{tail.strip() or '未知错误'}"
                self._set_template(tid, status="failed", error=err, stage="准备失败")
        except Exception as e:
            self._set_template(tid, status="failed", error=f"{type(e).__name__}: {e}", stage="准备失败")
        finally:
            with self.lock:
                self._prep_running.discard(tid)

    def delete_template(self, tid: str) -> dict:
        with self.lock:
            t = self._find_template(tid)
            if not t:
                raise HTTPException(404, "模板不存在")
            if tid in self._prep_running:
                raise HTTPException(409, "该模板正在准备中，请稍后再删除")
            for j in self.jobs:
                for it in j.get("items", []):
                    if it.get("template_id") == tid and it.get("status") in ("pending", "running"):
                        raise HTTPException(409, "该模板正被生成任务使用，请等待任务完成后再删除")
            self.templates.remove(t)
            self._save_templates()
        shutil.rmtree(self.templates_dir / tid, ignore_errors=True)
        return {"deleted": tid}

    def templates_view(self, q: str = "", status: str = "", ids: list[str] | None = None) -> list[dict]:
        with self.lock:
            out = []
            ql = (q or "").strip().lower()
            idset = set(ids) if ids else None
            for t in self.templates:
                if idset is not None and t.get("id") not in idset:
                    continue
                if ql and ql not in t.get("name", "").lower() and ql not in t.get("filename", "").lower():
                    continue
                if status and t.get("status") != status:
                    continue
                c = copy.deepcopy(t)
                c["ready"] = t.get("status") == "ready"
                pack_ok = c["ready"] and load_pack(self.templates_dir / str(t.get("id"))) is not None
                c["pack_ready"] = bool(pack_ok)
                c["render_mode"] = "pack" if pack_ok else "live"
                c["source_exists"] = Path(t.get("source_path", "")).exists()
                out.append(c)
            return out

    # ------------------------------------------------------------------ backgrounds
    def _unique_bg_name(self, name: str) -> str:
        base = _safe_stem(name, "背景")
        names = {b.get("name") for b in self.backgrounds}
        if base not in names:
            return base
        i = 2
        while f"{base} {i}" in names:
            i += 1
        return f"{base} {i}"

    def add_background_file(self, src: Path, *, name: str | None = None, copy_into_store: bool = True,
                            builtin: bool = False) -> dict:
        ext = src.suffix.lower()
        if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
            raise HTTPException(400, f"不支持的背景文件格式：{src.name}")
        with self.lock:
            if copy_into_store:
                bid = "b_" + uuid.uuid4().hex[:8]
                dest = self.bg_files / (bid + ext)
                shutil.copyfile(src, dest)
                stored = dest
            else:
                bid = "b_" + uuid.uuid4().hex[:8]
                stored = src.resolve()
            thumb = self.bg_thumbs / (bid + ".jpg")
            try:
                img = read_background(stored, 270, 405)
                imwrite_unicode(thumb, img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
            except Exception:
                pass
            kind = "image" if ext in IMAGE_EXTS else "video"
            rec = {
                "id": bid, "name": self._unique_bg_name(name or src.stem), "path": str(stored),
                "kind": kind, "thumb": f"backgrounds/thumbs/{bid}.jpg", "builtin": bool(builtin),
                "created_at": _now(),
            }
            self.backgrounds.append(rec)
            self._save_backgrounds()
            return copy.deepcopy(rec)

    def import_backgrounds_path(self, path_str: str) -> dict:
        raw = (path_str or "").strip().strip('"')
        if not raw:
            raise HTTPException(400, "请填写图片/视频文件或文件夹路径")
        p = Path(raw).expanduser()
        if not p.exists():
            raise HTTPException(400, f"路径不存在：{raw}")
        if p.is_file():
            files = [p]
        else:
            files = sorted([f for f in p.iterdir() if f.is_file() and f.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS)
                            and not f.name.startswith("_")], key=lambda x: x.name.lower())
            files = files[:100]
        if not files:
            raise HTTPException(400, "这个路径下没有可用的图片或视频背景")
        added = []
        for f in files:
            try:
                added.append(self.add_background_file(f, name=f.stem, copy_into_store=True))
            except HTTPException:
                continue
        return {"added": len(added), "items": added}

    def add_uploaded_background(self, stored_path: Path, original_name: str) -> dict:
        return self.add_background_file(stored_path, name=Path(original_name).stem, copy_into_store=False)

    def delete_background(self, bid: str) -> dict:
        with self.lock:
            b = self._find_bg(bid)
            if not b:
                raise HTTPException(404, "背景不存在")
            if b.get("builtin"):
                raise HTTPException(400, "内置样例背景不可删除")
            self.backgrounds.remove(b)
            self._save_backgrounds()
        if b.get("path", "").startswith(str(self.bg_files)):
            try: Path(b["path"]).unlink(missing_ok=True)
            except Exception: pass
        try: (self.bg_thumbs / (bid + ".jpg")).unlink(missing_ok=True)
        except Exception: pass
        return {"deleted": bid}

    def backgrounds_view(self) -> list[dict]:
        with self.lock:
            out = []
            for b in self.backgrounds:
                c = copy.deepcopy(b)
                c["thumb_url"] = f"/workshop_media/{b['thumb']}" if b.get("thumb") else ""
                c["exists"] = Path(b.get("path", "")).exists()
                out.append(c)
            return out

    # ------------------------------------------------------------------ generation jobs
    def _refresh_job(self, j: dict, *, save: bool = True):
        items = j.get("items", [])
        total = len(items)
        done = sum(1 for it in items if it.get("status") == "done")
        failed = sum(1 for it in items if it.get("status") == "failed")
        running = sum(1 for it in items if it.get("status") == "running")
        pending = sum(1 for it in items if it.get("status") == "pending")
        j["done"] = done; j["failed"] = failed; j["running"] = running; j["pending"] = pending
        j["total"] = total
        j["progress"] = round(sum(float(it.get("progress", 0.0)) for it in items) / max(1, total), 1)
        if pending == 0 and running == 0:
            j["status"] = "done" if failed == 0 and done > 0 else ("failed" if done == 0 else "partial")
            if j.get("finished_at") is None:
                j["finished_at"] = _now()
            j["eta_seconds"] = 0
            j["stage_text"] = "全部完成" if failed == 0 else f"完成 {done} 条，失败 {failed} 条"
        elif running or done or failed:
            j["status"] = "running"
            # 用已完成条目的平均耗时估算剩余时间
            done_items = [it for it in items if it.get("status") == "done" and it.get("elapsed")]
            if done_items:
                avg = sum(float(it["elapsed"]) for it in done_items) / len(done_items)
                j["eta_seconds"] = int(round(avg * (pending + running) / max(1, GEN_CONCURRENCY)))
            else:
                j["eta_seconds"] = None
            j["stage_text"] = f"正在生成 {done}/{total}，并发 {GEN_CONCURRENCY}"
        else:
            j["status"] = "queued"
            j["stage_text"] = "排队中"
        j["updated_at"] = _now()
        if save:
            self._save_jobs()
            try:
                _atomic_write(self.jobs_dir / j["id"] / "job.json", j)
            except Exception:
                pass

    def _job_item_view(self, it: dict, j: dict) -> dict:
        return it

    def create_job(self, template_ids: list[str], background_ids: list[str], *, motion: float | None = None,
                   title: str | None = None) -> dict:
        tids = list(dict.fromkeys([x for x in template_ids if x]))
        bids = list(dict.fromkeys([x for x in background_ids if x]))
        if not tids:
            raise HTTPException(400, "请至少选择一个模板")
        if not bids:
            raise HTTPException(400, "请至少选择一张背景")
        with self.lock:
            templates = []
            for tid in tids:
                t = self._find_template(tid)
                if not t:
                    raise HTTPException(404, f"模板不存在：{tid}")
                if t.get("status") != "ready":
                    raise HTTPException(409, f"模板《{t.get('name')}》尚未准备完成（当前：{t.get('status')}），请先准备模板")
                if not Path(t.get("source_path", "")).exists():
                    raise HTTPException(409, f"模板《{t.get('name')}》的源视频已不在原路径：{t.get('source_path')}")
                templates.append(t)
            bgs = []
            for bid in bids:
                b = self._find_bg(bid)
                if not b:
                    raise HTTPException(404, f"背景不存在：{bid}")
                if not Path(b.get("path", "")).exists():
                    raise HTTPException(409, f"背景《{b.get('name')}》的文件已丢失，请重新导入")
                bgs.append(b)
            total = len(templates) * len(bgs)
            if total > MAX_BATCH_ITEMS:
                raise HTTPException(400, f"单次最多生成 {MAX_BATCH_ITEMS} 条（本次选择 {len(templates)}×{len(bgs)}={total} 条）。请分批生成。")
            if os.environ.get("PIANFORGE_DESKTOP") == "1":
                try:
                    require_space(self.root, sum(estimate_render(t.get("duration"), len(bgs)) for t in templates), "批量生成")
                except DiskSpaceError as exc:
                    raise HTTPException(507, str(exc)) from exc
            try:
                mv = float(DEFAULT_MOTION if motion is None else motion)
            except Exception:
                mv = DEFAULT_MOTION
            mv = max(0.0, min(0.12, mv))
            jid = "j_" + uuid.uuid4().hex[:8]
            jdir = self.jobs_dir / jid
            jdir.mkdir(parents=True, exist_ok=True)
            items = []
            idx = 0
            for t in templates:
                for b in bgs:
                    idx += 1
                    items.append({
                        "idx": idx, "template_id": t["id"], "template_name": t["name"],
                        "background_id": b["id"], "background_name": b["name"],
                        "status": "pending", "progress": 0.0, "stage": "排队中", "error": None,
                        "elapsed": None, "audio_ok": None, "audio_md5_src": "", "audio_md5_out": "",
                        "output_size": None, "duration": None, "width": None, "height": None,
                        "output_url": "", "poster_url": "", "download_name": "",
                    })
            if not title:
                if len(templates) == 1 and len(bgs) == 1:
                    title = f"《{templates[0]['name']}》换背景 → {bgs[0]['name']}"
                else:
                    title = f"{len(templates)} 模板 × {len(bgs)} 背景"
            job = {
                "id": jid, "title": title, "created_at": _now(), "updated_at": _now(), "finished_at": None,
                "status": "queued", "total": total, "done": 0, "failed": 0, "running": 0, "pending": total,
                "progress": 0.0, "motion": mv, "concurrency": GEN_CONCURRENCY, "items": items,
                "eta_seconds": None, "stage_text": "排队中",
            }
            self.jobs.insert(0, job)
            for it in items:
                self._gen_running.add((jid, it["idx"]))
            self._refresh_job(job, save=True)
            _atomic_write(jdir / "job.json", job)

        for it in list(items):
            try:
                self.gen_pool.submit(self._gen_one, jid, it["idx"])
            except Exception as e:
                self._fail_item(jid, it["idx"], f"无法提交渲染任务：{e}")
        with self.lock:
            j = self._find_job(jid)
            return copy.deepcopy(j) if j else job

    def _set_item(self, jid: str, idx: int, *, refresh: bool = True, **kw) -> dict | None:
        with self.lock:
            j = self._find_job(jid)
            if not j:
                return None
            it = next((x for x in j.get("items", []) if x.get("idx") == idx), None)
            if not it:
                return None
            it.update(kw)
            if refresh:
                self._refresh_job(j, save=True)
            return j

    def _fail_item(self, jid: str, idx: int, err: str):
        with self.lock:
            self._gen_running.discard((jid, idx))
            self._set_item(jid, idx, status="failed", error=err, stage="渲染失败", progress=100.0)

    def _gen_one(self, jid: str, idx: int):
        with self.lock:
            j = self._find_job(jid)
            if not j:
                self._gen_running.discard((jid, idx))
                return
            it = next((x for x in j.get("items", []) if x.get("idx") == idx), None)
            t = self._find_template(it["template_id"]) if it else None
            b = self._find_bg(it["background_id"]) if it else None
            if not it or not t or not b:
                self._gen_running.discard((jid, idx))
                self._set_item(jid, idx, status="failed", error="模板或背景已被删除", stage="渲染失败", progress=100.0)
                return
            motion = float(j.get("motion", DEFAULT_MOTION))
            tdir = self.templates_dir / t["id"]
            item_dir = self.jobs_dir / jid / f"item_{idx:03}"
            item_dir.mkdir(parents=True, exist_ok=True)
            output_path = item_dir / "output.mp4"
            poster_path = item_dir / "poster.jpg"
            progress_path = item_dir / "_progress.json"
            result_path = item_dir / "_result.json"
            spec_path = item_dir / "spec.json"
            log_path = item_dir / "_worker.log"
            for f in (output_path, poster_path, progress_path, result_path):
                try: f.unlink(missing_ok=True)
                except Exception: pass
            spec = {
                "template_dir": str(tdir), "source_video": t["source_path"], "background_path": b["path"],
                "output_path": str(output_path), "poster_path": str(poster_path), "motion": motion,
                "crf": 20, "job_id": jid, "item_idx": idx,
            }
            _atomic_write(spec_path, spec)
            it.update(status="running", progress=1.0, stage="启动渲染…", error=None)
            self._refresh_job(j, save=True)

        try:
            if os.environ.get("PIANFORGE_DESKTOP") == "1":
                require_space(self.root, estimate_render(t.get("duration")), "生成成片")
            cmd = [sys.executable, "-m", "engine.workshop_worker", "--mode", "render",
                   "--spec", str(spec_path), "--progress", str(progress_path), "--result", str(result_path)]
            env = dict(os.environ); env["PYTHONIOENCODING"] = "utf-8"; env["PYTHONUNBUFFERED"] = "1"
            with open(log_path, "wb") as logf:
                proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=logf, stderr=subprocess.STDOUT, env=env,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                last = 0.0
                while proc.poll() is None:
                    now = _now()
                    if now - last > 0.35:
                        last = now
                        pr = _read_json(progress_path, None)
                        if isinstance(pr, dict):
                            with self.lock:
                                jj = self._find_job(jid)
                                if jj:
                                    ii = next((x for x in jj["items"] if x["idx"] == idx), None)
                                    if ii:
                                        ii["progress"] = min(97.0, max(0.0, float(pr.get("pct", 0.0))))
                                        ii["stage"] = str(pr.get("stage") or "渲染中…")
                                        self._refresh_job(jj, save=True)
                    time.sleep(0.2)
            res = _read_json(result_path, None)
            if isinstance(res, dict) and res.get("ok"):
                meta = res.get("meta") or {}
                out_rel = f"jobs/{jid}/item_{idx:03}/output.mp4"
                post_rel = f"jobs/{jid}/item_{idx:03}/poster.jpg"
                with self.lock:
                    jj = self._find_job(jid)
                    if jj:
                        ii = next((x for x in jj["items"] if x["idx"] == idx), None)
                        if ii:
                            ii.update({
                                "status": "done", "progress": 100.0, "stage": "完成", "error": None,
                                "elapsed": res.get("elapsed"), "audio_ok": res.get("audio_ok"),
                                "audio_status": res.get("audio_status"),
                                "audio_md5_src": res.get("audio_md5_src", ""), "audio_md5_out": res.get("audio_md5_out", ""),
                                "output_size": meta.get("size"), "duration": meta.get("duration"),
                                "frames": meta.get("frames_rendered"),
                                "width": meta.get("width"), "height": meta.get("height"),
                                "matting_mode": meta.get("matting_mode"), "matting_error": meta.get("matting_error") or "",
                                "render_engine": meta.get("render_engine") or "",
                                "render_seconds": meta.get("render_seconds"), "pack_bake_seconds": meta.get("pack_bake_seconds"),
                                "output_url": f"/workshop_media/{out_rel}", "download_url": f"/workshop_media/{out_rel}",
                                "poster_url": f"/workshop_media/{post_rel}",
                                "download_name": f"{ii['template_name']}__{ii['background_name']}.mp4",
                            })
            else:
                err = (res or {}).get("error") if isinstance(res, dict) else None
                if not err:
                    tail = ""
                    try:
                        tail = log_path.read_text(encoding="utf-8", errors="replace")[-500:]
                    except Exception:
                        pass
                    err = f"渲染进程退出（code {proc.returncode}）：{tail.strip() or '未知错误'}"
                with self.lock:
                    jj = self._find_job(jid)
                    if jj:
                        ii = next((x for x in jj["items"] if x["idx"] == idx), None)
                        if ii:
                            ii.update(status="failed", progress=100.0, stage="渲染失败", error=err)
        except Exception as e:
            with self.lock:
                jj = self._find_job(jid)
                if jj:
                    ii = next((x for x in jj["items"] if x["idx"] == idx), None)
                    if ii:
                        ii.update(status="failed", progress=100.0, stage="渲染失败", error=f"{type(e).__name__}: {e}")
        finally:
            with self.lock:
                self._gen_running.discard((jid, idx))
                jj = self._find_job(jid)
                if jj:
                    self._refresh_job(jj, save=True)
                    try:
                        _atomic_write(self.jobs_dir / jid / "job.json", jj)
                    except Exception:
                        pass

    def jobs_view(self, limit: int = 30) -> list[dict]:
        with self.lock:
            return copy.deepcopy(self.jobs[:max(1, int(limit))])

    def job_view(self, jid: str) -> dict:
        with self.lock:
            j = self._find_job(jid)
            if not j:
                raise HTTPException(404, "任务不存在")
            return copy.deepcopy(j)

    def delete_job(self, jid: str) -> dict:
        with self.lock:
            j = self._find_job(jid)
            if not j:
                raise HTTPException(404, "任务不存在")
            if j.get("status") in ("queued", "running"):
                raise HTTPException(409, "任务仍在生成中，暂不能删除")
            self.jobs.remove(j)
            self._save_jobs()
        shutil.rmtree(self.jobs_dir / jid, ignore_errors=True)
        return {"deleted": jid}

    def outputs_view(self, limit: int = 200) -> list[dict]:
        out = []
        with self.lock:
            for j in self.jobs:
                for it in j.get("items", []):
                    if it.get("status") == "done":
                        c = copy.deepcopy(it)
                        c.update({"job_id": j["id"], "job_title": j["title"], "created_at": j["created_at"],
                                  "finished_at": j.get("finished_at"), "motion": j.get("motion")})
                        out.append(c)
        out.sort(key=lambda x: (x.get("finished_at") or x.get("created_at") or 0), reverse=True)
        return out[:max(1, int(limit))]

    def overview(self) -> dict:
        with self.lock:
            t_by = {}
            for t in self.templates:
                st = t.get("status", "pending")
                t_by[st] = t_by.get(st, 0) + 1
            jobs_count = len(self.jobs)
            running_jobs = sum(1 for j in self.jobs if j.get("status") in ("queued", "running"))
            outputs = sum(1 for j in self.jobs for it in j.get("items", []) if it.get("status") == "done")
        sample_bg = []
        if SAMPLES_BG_DIR.exists():
            for f in sorted(SAMPLES_BG_DIR.glob("*.jpg")):
                if not f.name.startswith("_"):
                    sample_bg.append({"name": f.stem, "url": f"/samples/backgrounds/{f.name}"})
        return {
            "name": "片炉 PianForge · 模板换背景工坊",
            "templates": len(self.templates), "templates_by_status": t_by,
            "backgrounds": len(self.backgrounds), "jobs": jobs_count, "running_jobs": running_jobs, "outputs": outputs,
            "gen_concurrency": GEN_CONCURRENCY, "prep_concurrency": PREP_CONCURRENCY,
            "max_batch_items": MAX_BATCH_ITEMS, "default_motion": DEFAULT_MOTION,
            "default_dataset": DEFAULT_DATASET, "model": matte_backend_info(),
            "dirs": {"workshop": str(self.root), "templates": str(self.templates_dir), "jobs": str(self.jobs_dir)},
        }




service = WorkshopService()


def reset_service_for_tests(root: Path | None = None, seed: bool | None = None) -> WorkshopService:
    """测试辅助：重建全局 service（不自动 seed，除非显式要求）。"""
    global service
    try:
        service.gen_pool.shutdown(wait=False, cancel_futures=True)
        service.prep_pool.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass
    service = WorkshopService(root, seed=seed)
    return service


# ---------------------------------------------------------------------- routes
@router.get("/overview")
def workshop_overview():
    return service.overview()


@router.get("/templates")
def workshop_templates(q: str = "", status: str = "", limit: int = 0, offset: int = 0, ids: str = "", sort: str = ""):
    """模板列表。limit=0 返回全部（兼容旧前端）；分页参数供 5000+ 模板库的界面按页读取。"""
    id_list = [x.strip() for x in (ids or "").split(",") if x.strip()]
    items = service.templates_view(q=q, status=status, ids=id_list or None)
    if sort == "new":
        items.sort(key=lambda t: t.get("created_at") or 0, reverse=True)
    total = len(items)
    offset = max(0, int(offset or 0))
    limit = max(0, int(limit or 0))
    page = items[offset:offset + limit] if limit else items[offset:]
    return {"items": page, "total": total}


@router.post("/templates/import_path")
def workshop_import_templates(req: ImportPathReq):
    return service.import_templates_path(req.path, recursive=req.recursive, auto_prepare=req.auto_prepare)


@router.post("/templates/upload")
async def workshop_upload_templates(files: list[UploadFile] = File(...)):
    added = []
    errors = []
    for f in files[:50]:
        ext = Path(f.filename or "").suffix.lower()
        if ext not in VIDEO_EXTS:
            errors.append(f"{f.filename}: 不支持的视频格式")
            continue
        tid = "t_" + uuid.uuid4().hex[:8]
        dest = service.uploads_dir / (tid + ext)
        try:
            with open(dest, "wb") as out:
                while True:
                    chunk = await f.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
            if dest.stat().st_size < 512:
                dest.unlink(missing_ok=True)
                errors.append(f"{f.filename}: 文件为空")
                continue
            rec = service.register_uploaded_template(dest, f.filename or dest.name)
            added.append(rec["id"])
            try:
                service.enqueue_prepare(rec["id"])
            except Exception:
                pass
        except Exception as e:
            errors.append(f"{f.filename}: {e}")
    return {"added": len(added), "added_ids": added, "errors": errors}


@router.post("/templates/{tid}/prepare")
def workshop_prepare_template(tid: str):
    queued = service.enqueue_prepare(tid)
    return {"queued": queued, "id": tid, "template": next((t for t in service.templates_view() if t["id"] == tid), None)}


@router.post("/templates/prepare_batch")
def workshop_prepare_batch(req: PrepareBatchReq):
    ids = req.ids or [t["id"] for t in service.templates if t.get("status") in ("pending", "failed")]
    queued = 0
    for tid in ids:
        t = service._find_template(tid)
        if t and t.get("status") != "ready":
            try:
                if service.enqueue_prepare(tid):
                    queued += 1
            except HTTPException:
                pass
    return {"queued": queued, "requested": len(ids)}


@router.delete("/templates/{tid}")
def workshop_delete_template(tid: str):
    return service.delete_template(tid)


@router.get("/templates/{tid}/source")
def workshop_template_source(tid: str):
    t = service._find_template(tid)
    if not t:
        raise HTTPException(404, "模板不存在")
    p = Path(t.get("source_path", ""))
    if not p.exists():
        raise HTTPException(404, "模板源视频不在原路径")
    media = "video/mp4" if p.suffix.lower() in (".mp4", ".m4v") else "application/octet-stream"
    return FileResponse(str(p), media_type=media, filename=p.name)


@router.get("/backgrounds")
def workshop_backgrounds():
    return {"items": service.backgrounds_view()}


@router.post("/backgrounds/import_path")
def workshop_import_backgrounds(req: BackgroundPathReq):
    return service.import_backgrounds_path(req.path)


@router.post("/backgrounds/upload")
async def workshop_upload_backgrounds(files: list[UploadFile] = File(...)):
    added = []
    errors = []
    for f in files[:100]:
        ext = Path(f.filename or "").suffix.lower()
        if ext not in (IMAGE_EXTS | VIDEO_EXTS):
            errors.append(f"{f.filename}: 不支持的背景格式")
            continue
        bid = "b_" + uuid.uuid4().hex[:8]
        dest = service.bg_files / (bid + ext)
        try:
            with open(dest, "wb") as out:
                while True:
                    chunk = await f.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
            if dest.stat().st_size < 64:
                dest.unlink(missing_ok=True)
                errors.append(f"{f.filename}: 文件为空")
                continue
            rec = service.add_uploaded_background(dest, f.filename or dest.name)
            added.append(rec)
        except Exception as e:
            errors.append(f"{f.filename}: {e}")
    return {"added": len(added), "items": added, "errors": errors}


@router.delete("/backgrounds/{bid}")
def workshop_delete_background(bid: str):
    return service.delete_background(bid)


@router.post("/generate")
def workshop_generate(req: GenerateReq):
    job = service.create_job(req.template_ids, req.background_ids, motion=req.motion, title=req.title)
    # 返回时重新读取，避免提交后瞬间进入 running 的进度被旧快照覆盖
    return {"job_id": job["id"]}


@router.post("/generate_single")
def workshop_generate_single(req: SingleGenerateReq):
    job = service.create_job([req.template_id], [req.background_id], motion=req.motion)
    return {"job_id": job["id"]}


@router.get("/jobs")
def workshop_jobs(limit: int = 30):
    return {"items": service.jobs_view(limit=limit)}


@router.get("/jobs/{jid}")
def workshop_job(jid: str):
    return service.job_view(jid)


@router.delete("/jobs/{jid}")
def workshop_delete_job(jid: str):
    return service.delete_job(jid)


@router.get("/outputs")
def workshop_outputs(limit: int = 200):
    return {"items": service.outputs_view(limit=limit)}
