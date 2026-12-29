"""片炉 PianForge · 模板换背景工坊（Workshop）后端。

数据独立于旧的单视频拆解项目，默认存放在 data/workshop/（可用 PIANFORGE_WORKSHOP 覆盖）。
- 模板：登记参考短视频 → 子进程提取首帧参考底帧与主体轮廓分析（BiRefNet / 回退 u2net）→ 可反复换任意背景
- 背景：6 张内置样例 + 上传 / 导入文件夹（图片或视频首帧）
- 生成：整帧换底 + 只迁移后加叠加层（旧主体/旧场景不保留）；单个或笛卡尔积批量，每个成片由独立 worker 子进程完成
- 成片：H.264 MP4，原音轨不重编码（AAC/MP3 copy），带音轨 MD5 一致性校验
"""
from __future__ import annotations

import copy
import hmac
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Literal

import cv2
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from engine import imwrite_unicode, probe
from engine.template import matte_backend_info, read_background
from engine.template_pack import load_pack
from engine.storage import DiskSpaceError, estimate_prepare, estimate_render, require_space
from engine.workshop_paths import check_destination_length, check_path_components, validate_destination
from engine.output_export import ExportManager, copy_output, _guard_directories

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


class StorageReq(BaseModel):
    template_dir: str | None = None
    output_dir: str | None = None


class TrashRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["template", "background", "output", "job"]
    id: str | None = None
    job_id: str | None = None
    idx: int | None = Field(default=None, gt=0, strict=True)


class TrashReq(BaseModel):
    items: list[TrashRef] = Field(min_length=1, max_length=600)


class PurgePreviewReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[TrashRef] = Field(default_factory=list, max_length=600)
    all: bool = Field(default=False, strict=True)


class PurgeReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[TrashRef] = Field(min_length=1, max_length=10000)
    confirm: bool = Field(strict=True)
    preview_token: str = Field(min_length=32, max_length=64)


class ExportItemReq(BaseModel):
    job_id: str
    idx: int = Field(gt=0)


class ExportReq(BaseModel):
    items: list[ExportItemReq] = Field(min_length=1, max_length=600)
    directory: str


def _desktop_only(request: Request):
    host = "127.0.0.1:" + os.environ.get("PIANFORGE_PORT", "8765")
    token = os.environ.get("PIANFORGE_DESKTOP_TOKEN", "")
    provided = request.headers.get("X-PianForge-Desktop", "")
    origin = request.headers.get("Origin")
    if (os.environ.get("PIANFORGE_DESKTOP") != "1" or not token
            or not hmac.compare_digest(token.encode("utf-8"), provided.encode("utf-8"))
            or request.headers.get("Host") != host
            or (origin is not None and origin != "http://" + host)
            or request.headers.get("Sec-Fetch-Site") == "cross-site"):
        raise HTTPException(403, "仅允许片炉桌面应用操作存储及批量导出")


class WorkshopService:
    def __init__(self, root: Path | None = None, *, seed: bool | None = None):
        self.root = Path(root or WORKSHOP_DIR).absolute()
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
        self.settings_file = self.root / "storage_settings.json"
        saved = _read_json(self.settings_file, {})
        self.storage_settings = {
            key: (saved.get(key) if isinstance(saved, dict) and isinstance(saved.get(key), str) else "")
            for key in ("template_dir", "output_dir")
        }
        self.export_manager = ExportManager()
        self._export_jobs: dict[str, set[str]] = {}
        self._load()
        self.trash_file = self.root / "trash.json"
        self._purge_previews = {}
        self._trash = {}
        if self.trash_file.exists():
            saved_trash = json.loads(self.trash_file.read_text(encoding="utf-8"))
            if not isinstance(saved_trash, dict):
                raise ValueError("Invalid recycle bin metadata")
            self._trash = saved_trash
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
    def _protected_destination(self, p: Path) -> None:
        """Reject app code, managed data, model, runtime and system paths."""
        app = ROOT.resolve()
        # Choosing an ancestor of the app/workshop (e.g. the disk root) is
        # ambiguous. Encourage an ordinary, dedicated folder instead.
        if app.is_relative_to(p) or self.root.resolve().is_relative_to(p):
            raise ValueError("请选择独立文件夹，不要选择程序或工作坊的上级目录")
        protected = [self.root.resolve(), *(app / name for name in (
            "engine", "scripts", "static", "models", "data", "desktop",
            "tests", "dist", ".git")), Path(sys.prefix), Path(sys.base_prefix)]
        # Installed app's sibling runtime/cache directories are private.
        if app.name.lower() == "app":
            protected += [app, *(app.parent / name for name in (
                "runtime", "models", "tools", "cache", "logs", "data"))]
        for key in ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)",
                    "ProgramData", "PIANFORGE_MODELS", "PIANFORGE_TOOLS",
                    "PIANFORGE_DATA", "HF_HOME", "U2NET_HOME", "PADDLE_PDX_CACHE_HOME",
                    "NUMBA_CACHE_DIR", "TORCH_HOME", "XDG_CACHE_HOME"):
            value = os.environ.get(key)
            if value and Path(value).is_absolute():
                protected.append(Path(value))
        for protected_path in protected:
            try:
                q = protected_path.resolve()
                if p.is_relative_to(q) or q.is_relative_to(p):
                    raise ValueError(f"不可将素材或导出目录设置在程序、模型或系统目录：{q}")
            except OSError:
                continue

    def _external_dir(self, path: Path | str, *, writable: bool = True,
                      forbid_assets: bool = False) -> Path:
        check_destination_length(path)
        p = check_path_components(path)
        if not p.is_dir():
            raise ValueError(f"请选择存在的文件夹：{p}")
        self._protected_destination(p)
        if forbid_assets:
            for t in self.templates:
                if t.get("asset_custom") and isinstance(t.get("asset_dir"), str):
                    raw = Path(t["asset_dir"])
                    if raw.is_absolute() and p.is_relative_to(raw):
                        raise ValueError("不能把保存位置设为已有模板的专属素材文件夹")
        return validate_destination(p) if writable else p

    @staticmethod
    def _free_bytes(path: Path) -> int | None:
        try:
            return shutil.disk_usage(check_path_components(path)).free
        except (OSError, ValueError):
            return None

    def storage_view(self) -> dict:
        with self.lock:
            t = self.storage_settings["template_dir"]
            o = self.storage_settings["output_dir"]
            template = Path(t) if t else self.templates_dir
            output = Path(o) if o else self.jobs_dir
            return {
                "template_dir": str(template), "output_dir": o,
                "default_template_dir": str(self.templates_dir), "default_output_dir": str(self.jobs_dir),
                "template_custom": bool(t), "output_custom": bool(o),
                "template_free_bytes": self._free_bytes(template), "output_free_bytes": self._free_bytes(output),
            }

    def update_storage(self, changes: dict) -> dict:
        """Only mutate explicitly provided preferences, never move existing assets."""
        with self.lock:
            values = dict(self.storage_settings)
            try:
                for key, default in (("template_dir", self.templates_dir), ("output_dir", self.jobs_dir)):
                    if key not in changes:
                        continue
                    text = (changes[key] or "").strip()
                    if not text:
                        values[key] = ""
                        continue
                    lexical = Path(text)
                    if lexical.is_absolute() and lexical == default:
                        values[key] = ""
                        continue
                    selected = self._external_dir(text, forbid_assets=True)
                    values[key] = str(selected)
            except (ValueError, OSError) as exc:
                raise HTTPException(400, str(exc)) from exc
            _atomic_write(self.settings_file, values)
            self.storage_settings = values
            return self.storage_view()

    @staticmethod
    def _valid_template_id(tid: str) -> bool:
        return re.fullmatch(r"t_[0-9a-f]{8}", str(tid)) is not None

    @staticmethod
    def _write_asset_marker(path: Path, tid: str) -> None:
        with (path / ".pianforge-template").open("x", encoding="ascii") as f:
            f.write(tid)

    def _template_asset_dir(self, t: dict, *, create: bool = False) -> Path:
        """Resolve the template's original asset location, never current preference."""
        tid = str(t.get("id") or "")
        if not self._valid_template_id(tid):
            raise ValueError("模板标识无效")
        default = self.templates_dir / tid
        path = Path(t["asset_dir"]) if t.get("asset_dir") else default
        if not path.is_absolute() or path.name != tid:
            raise ValueError("模板素材路径无效，请检查原目录")
        external = path != default
        if external and create:
            self._external_dir(path.parent, writable=False)
        path = check_path_components(path, allow_missing=create)
        if not path.exists() and create:
            path.mkdir(exist_ok=False)
            if external:
                self._write_asset_marker(path, tid)
        if not path.is_dir():
            raise ValueError(f"模板素材目录不存在：{path}")
        if external:
            marker = check_path_components(path / ".pianforge-template")
            if not marker.is_file() or marker.read_text(encoding="ascii") != tid:
                raise ValueError(f"外置模板目录不属于此模板，请勿覆盖：{path}")
        return path

    def _guard_template(self, t: dict, guards: ExitStack, *, create: bool = False) -> Path:
        """Hold ordinary custom-directory identities until the owning worker exits."""
        tid = str(t.get("id") or "")
        if not self._valid_template_id(tid):
            raise ValueError("模板标识无效")
        default = self.templates_dir / tid
        raw = Path(t["asset_dir"]) if t.get("asset_dir") else default
        external = raw != default
        if external:
            if not raw.is_absolute() or raw.name != tid:
                raise ValueError("外置素材路径无效")
            parent = self._external_dir(raw.parent, writable=False)
            guards.enter_context(_guard_directories(parent))
        folder = self._template_asset_dir(t, create=create)
        if external:
            guards.enter_context(_guard_directories(folder))
            # Marker and directory attributes checked again after acquiring
            # the non-delete-sharing handles, not merely before locking.
            if self._template_asset_dir(t) != folder:
                raise ValueError("外置模板目录已变化")
            self._check_template_writes(folder)
            pack = folder / "pack"
            if create:
                pack.mkdir(exist_ok=True)
            if pack.exists():
                guards.enter_context(_guard_directories(pack))
        self._check_template_writes(folder)
        return folder

    def template_asset_file(self, tid: str, filename: str) -> Path:
        if not self._valid_template_id(tid) or filename not in {"thumb.jpg", "clean.jpg", "matte.png"}:
            raise HTTPException(404, "模板图片不存在")
        with self.lock:
            t = self._find_template(tid)
            if not t:
                raise HTTPException(404, "模板不存在")
            if t.get("asset_custom") and os.environ.get("PIANFORGE_DESKTOP") != "1":
                raise HTTPException(403, "外置素材仅在桌面应用中读取")
            try:
                folder = self._template_asset_dir(t)
                if folder != self.templates_dir / tid and os.environ.get("PIANFORGE_DESKTOP") != "1":
                    raise HTTPException(403, "外置素材仅在桌面应用中读取")
                path = check_path_components(folder / filename)
                if not path.is_file() or path.parent != folder:
                    raise ValueError("不是模板素材文件")
                return path
            except (ValueError, OSError) as exc:
                raise HTTPException(404, "模板图片不存在或外置目录已断开") from exc

    def _check_template_writes(self, tdir: Path) -> None:
        external = tdir.parent != self.templates_dir.resolve()
        def check(path: Path):
            checked = check_path_components(path, allow_missing=True)
            # Existing custom assets must not be NTFS hard links to unrelated
            # documents that an extraction worker might overwrite.
            if external and checked.is_file() and checked.stat().st_nlink > 1:
                raise ValueError(f"外置模板文件是硬链接，拒绝覆盖：{checked.name}")
        for name in ("clean.jpg", "thumb.jpg", "matte.png", "matte_meta.json",
                     "_progress.json", "_result.json", "_worker.log", "pack"):
            check(tdir / name)
        pack = tdir / "pack"
        for name in ("foreground.mkv", "foreground.webm", "audio.mp3", "audio.m4a",
                     "pack.json", "audio.mp3.tmp.mp3", "audio.m4a.tmp.m4a"):
            check(pack / name)
        if external and pack.is_dir():
            for temporary in pack.glob("foreground.tmp.*"):
                check(temporary)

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
                    it.update(status="failed", error="服务重启导致任务中断，请重新生成", stage="已中断",
                              export_status="not_requested")
                    dirty = True
                elif it.get("status") == "done" and it.get("export_status") in ("queued", "running"):
                    it.update(export_status="failed", export_path="", export_error="服务重启导致导出中断，可从成片列表重新导出")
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
        custom = self.storage_settings["template_dir"]
        try:
            with ExitStack() as guards:
                base = self._external_dir(custom, writable=False) if custom else self.templates_dir
                if custom:
                    guards.enter_context(_guard_directories(base))
                tdir = check_path_components(base / tid, allow_missing=True)
                tdir.mkdir(exist_ok=False)
                if custom:
                    guards.enter_context(_guard_directories(tdir))
                    self._write_asset_marker(tdir, tid)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, f"无法建立模板素材目录：{exc}") from exc
        rec = {
            "asset_dir": str(tdir), "asset_custom": bool(custom),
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

    @staticmethod
    def _trash_key(ref: dict) -> str:
        kind = ref.get("kind")
        if kind == "output":
            jid, idx = ref.get("job_id"), ref.get("idx")
            if not isinstance(jid, str) or not re.fullmatch(r"j_[0-9a-f]{8}", jid) or type(idx) is not int or idx < 1:
                raise HTTPException(400, "成片标识无效")
            if ref.get("id") is not None:
                raise HTTPException(400, "成片标识格式错误")
            return f"output:{jid}:{idx}"
        prefixes = {"template":"t", "background":"b", "job":"j"}
        rid = ref.get("id")
        if (kind not in prefixes or not isinstance(rid, str)
                or not re.fullmatch(prefixes[kind] + r"_[0-9a-f]{8}", rid)
                or ref.get("job_id") is not None or ref.get("idx") is not None):
            raise HTTPException(400, "回收站条目标识无效")
        return f"{kind}:{rid}"

    def _hidden(self, kind: str, rid: str, idx: int | None = None) -> bool:
        if kind == "output":
            return f"job:{rid}" in self._trash or f"output:{rid}:{idx}" in self._trash
        return f"{kind}:{rid}" in self._trash

    def _job_busy(self, j: dict) -> bool:
        jid = j.get("id")
        if j.get("status") in ("queued", "running") or any(
            it.get("status") in ("pending", "running") or
            it.get("export_status") in ("queued", "running") for it in j.get("items", [])
        ) or any(jid == key[0] for key in self._gen_running):
            return True
        return any(jid in refs and self.export_get(eid).get("status") in ("queued", "running")
                   for eid, refs in self._export_jobs.items())

    def _trash_record(self, ref: dict, *, restore: bool) -> dict:
        kind = ref["kind"]
        rid = ref.get("job_id") if kind == "output" else ref.get("id")
        records = self.templates if kind == "template" else self.backgrounds if kind == "background" else self.jobs
        rec = next((r for r in records if r.get("id") == rid), None)
        if rec is None:
            raise HTTPException(404, "条目不存在")
        if rec.get("builtin"):
            raise HTTPException(400, "内置素材不能删除")
        name = rec.get("name") or rec.get("title") or rid
        if kind == "output":
            if self._hidden("job", rid):
                raise HTTPException(409, "请先恢复所属任务")
            it = next((x for x in rec.get("items", []) if x.get("idx") == ref["idx"]), None)
            if not it or it.get("status") != "done":
                raise HTTPException(404, "只能删除已完成的成片")
            name = it.get("download_name") or name
        if not restore:
            if kind == "job" and any(v.get("kind") == "output" and v.get("job_id") == rid and v.get("purging")
                                     for v in self._trash.values()):
                raise HTTPException(409, "有成片的永久删除尚未完成，请先完成该成片")
            if kind in ("job", "output") and self._job_busy(rec):
                raise HTTPException(409, "任务正在生成或导出，请完成后再删除")
            if kind == "template" and (rid in self._prep_running or rec.get("status") in ("queued", "extracting")):
                raise HTTPException(409, "模板正在准备中，请完成后再删除")
            if kind in ("template", "background"):
                field = kind + "_id"
                if any(it.get(field) == rid and (it.get("status") in ("pending", "running")
                           or (j.get("id"), it.get("idx")) in self._gen_running)
                       for j in self.jobs for it in j.get("items", [])):
                    raise HTTPException(409, "素材正在生成任务中使用，请完成后再删除")
        clean_ref = {"kind":kind, "job_id":rid, "idx":ref["idx"]} if kind == "output" else {"kind":kind, "id":rid}
        return dict(clean_ref, name=name, deleted_at=_now())

    def trash_view(self) -> dict:
        with self.lock:
            items = sorted((copy.deepcopy(v) for v in self._trash.values()
                            if not v.get("purged") and not (v.get("kind") == "output" and
                                self._trash.get("job:" + v.get("job_id", ""), {}).get("purged"))),
                           key=lambda x:x["deleted_at"], reverse=True)
            for item in items:
                item.pop("purge_files", None)
                item.pop("purge_retained", None)
            return {"items":items, "total":len(items), "space_freed_bytes":0}

    def trash_change(self, items: list[dict], *, restore: bool = False) -> dict:
        if not items or len(items) > 600:
            raise HTTPException(400, "请选择1至600个条目")
        results = []
        with self.lock:
            # Commit each independently: failure never makes successful siblings
            # disappear and the old in-memory state survives a failed save.
            for ref in items:
                clean = {k:ref[k] for k in ("kind","id","job_id","idx") if ref.get(k) is not None}
                try:
                    key = self._trash_key(ref)
                    existing = self._trash.get(key, {})
                    if existing.get("purged") or existing.get("purging"):
                        raise HTTPException(409, "条目已开始永久删除，不能恢复")
                    rec = self._trash_record(ref, restore=restore)
                    updated = dict(self._trash)
                    if restore:
                        updated.pop(key, None)
                    else:
                        updated.setdefault(key, rec)
                    if updated != self._trash:
                        _atomic_write(self.trash_file, updated)
                        self._trash = updated
                    results.append(dict(clean, status="done", message="已恢复" if restore else "已移入回收站"))
                except (HTTPException, OSError) as exc:
                    results.append(dict(clean, status="failed", message=str(exc.detail if isinstance(exc, HTTPException) else exc),
                                        error_code=exc.status_code if isinstance(exc, HTTPException) else 500))
        done = sum(r["status"] == "done" for r in results)
        return {"items":results, "done":done, "failed":len(results)-done, "space_freed_bytes":0}

    @staticmethod
    def _is_managed_leaf(path: Path, directory: Path, prefix: str, extensions: set[str]) -> bool:
        p = Path(path)
        return (p.is_absolute() and p.parent == directory.absolute() and
                re.fullmatch(prefix + r"_[0-9a-f]{8}", p.stem) is not None and p.suffix.lower() in extensions)

    @staticmethod
    def _purge_ref(entry: dict) -> dict:
        return {k:entry[k] for k in ("kind","id","job_id","idx") if k in entry}

    @staticmethod
    def _path_key(path) -> str:
        if not path:
            return ""
        try:
            return os.path.normcase(str(Path(path).resolve()))
        except (ValueError, OSError):
            return ""

    @staticmethod
    def _purge_file_info(path: Path) -> dict | None:
        # Inspect every lexical ancestor before resolving the leaf; never follow
        # junctions, symlinks or other Windows reparse points.
        safe = check_path_components(path, allow_missing=True)
        if safe != path.absolute():
            raise ValueError("路径不安全（可能是链接或连接点），已保留")
        try:
            st = safe.lstat()
        except FileNotFoundError:
            return None
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or
                getattr(st, "st_file_attributes", 0) & 0x400):
            raise ValueError("非普通文件或存在硬链接，已保留")
        return {"path":str(safe), "size":st.st_size, "dev":st.st_dev, "ino":st.st_ino, "mtime":st.st_mtime_ns}

    @staticmethod
    def _purge_meta(path: Path) -> dict:
        try:
            info = WorkshopService._purge_file_info(path)
            if info and info["size"] <= 256 * 1024:
                value = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(value, dict):
                    return value
        except (ValueError, OSError):
            pass
        return {}

    def _purge_owner(self, ref: dict) -> dict:
        kind = ref["kind"]
        rid = ref.get("job_id") if kind == "output" else ref["id"]
        records = self.templates if kind == "template" else self.backgrounds if kind == "background" else self.jobs
        rec = next((r for r in records if r.get("id") == rid), None)
        if rec is None or rec.get("builtin"):
            raise HTTPException(409, "无法确认条目所有权")
        if kind in ("job", "output") and self._job_busy(rec):
            raise HTTPException(409, "素材或任务仍在准备、生成或导出")
        if kind == "job" and any(v.get("kind") == "output" and v.get("job_id") == rid and v.get("purging")
                                 for v in self._trash.values()):
            raise HTTPException(409, "有成片的永久删除尚未完成，请先完成该成片")
        if kind == "output":
            if self._hidden("job", rid):
                raise HTTPException(409, "请先恢复所属任务，再单独永久删除成片")
            if not any(it.get("idx") == ref["idx"] and it.get("status") == "done" for it in rec.get("items", [])):
                raise HTTPException(409, "无法确认条目所有权")
        if kind in ("template","background"):
            if kind == "template" and (rid in self._prep_running or rec.get("status") in ("queued","extracting")):
                raise HTTPException(409, "素材或任务仍在准备、生成或导出")
            if any(it.get(kind+"_id") == rid and (it.get("status") in ("pending","running") or
                       (j.get("id"),it.get("idx")) in self._gen_running)
                   for j in self.jobs for it in j.get("items", [])):
                raise HTTPException(409, "素材或任务仍在准备、生成或导出")
        return rec

    def _purge_referenced(self, path: Path, ref: dict, owner: dict) -> bool:
        target = self._path_key(path)
        if not target:
            return True
        for t in self.templates:
            same = ref["kind"] == "template" and t is owner
            if self._path_key(t.get("source_path")) == target and not (
                    same and self._path_key(t.get("owned_upload_path"))==target
                    and self._is_managed_leaf(path,self.uploads_dir,"t",VIDEO_EXTS)):
                return True
            if self._trash.get("template:"+t["id"],{}).get("purged"):
                continue
            if same:
                continue
            tdir = self._path_key(t.get("asset_dir") or self.templates_dir/t["id"])
            if tdir and (target == tdir or target.startswith(tdir + os.sep)):
                return True
        for b in self.backgrounds:
            same=ref["kind"] == "background" and b is owner
            if self._path_key(b.get("path")) == target and not (
                    same and self._is_managed_leaf(path,self.bg_files,"b",IMAGE_EXTS|VIDEO_EXTS)
                    and (path.stem==b["id"] or self._path_key(b.get("owned_upload_path"))==target)):
                return True
            if self._trash.get("background:"+b["id"],{}).get("purged") or same:
                continue
            thumb = b.get("thumb")
            if thumb and self._path_key(self.root / thumb) == target:
                return True
        # Exported copies are user files even if a destination is unexpectedly
        # inside a generated area. Never delete any recorded export path.
        for j in self.jobs:
            for it in j.get("items", []):
                if self._path_key(it.get("export_path")) == target:
                    return True
                own = j is owner and (ref["kind"] == "job" or
                                     ref["kind"] == "output" and ref["idx"] == it.get("idx"))
                if own:
                    continue
                for field in ("output_url","download_url","poster_url"):
                    value = it.get(field,"")
                    if isinstance(value,str) and value.startswith("/workshop_media/") and self._path_key(self.root/value.removeprefix("/workshop_media/")) == target:
                        return True
        return False

    def _purge_bounds(self, ref: dict, rec: dict) -> set[Path]:
        """Only fixed app-generated filenames in their own registered roots."""
        kind = ref["kind"]
        out = set()
        if kind == "template":
            rid = rec["id"]
            tdir = Path(rec.get("asset_dir") or self.templates_dir/rid)
            if tdir.is_absolute() and tdir.name == rid and (
                    tdir == self.templates_dir/rid or rec.get("asset_custom")):
                # External marker checked separately before any candidates/read;
                # retry cannot bypass the exact owner marker.
                if tdir != self.templates_dir/rid:
                    try:
                        marker = tdir/".pianforge-template"
                        m = self._purge_file_info(marker)
                        if not m or m["size"] != len(rid) or marker.read_text(encoding="ascii") != rid:
                            raise ValueError("marker")
                        self._external_dir(tdir.parent, writable=False)
                    except (ValueError,OSError,UnicodeError):
                        tdir = None
                if tdir:
                    out.update(tdir/n for n in ("clean.jpg","thumb.jpg","matte.png","matte_meta.json"))
                    out.update(tdir/"pack"/n for n in ("foreground.mkv","foreground.webm","audio.m4a","audio.mp3","pack.json"))
            source=Path(rec.get("source_path") or ".")
            if rec.get("owned_upload_path")==str(source) and self._is_managed_leaf(source,self.uploads_dir,"t",VIDEO_EXTS):
                out.add(source)
        elif kind == "background":
            source=Path(rec.get("path") or ".")
            if self._is_managed_leaf(source,self.bg_files,"b",IMAGE_EXTS|VIDEO_EXTS) and (
                    source.stem==rec["id"] or rec.get("owned_upload_path")==str(source)):
                out.add(source)
            if rec.get("thumb")==f"backgrounds/thumbs/{rec['id']}.jpg":
                out.add(self.bg_thumbs/(rec["id"]+".jpg"))
        else:
            for it in rec.get("items", []):
                idx=it.get("idx")
                if type(idx) is not int or idx<1 or (kind=="output" and idx!=ref["idx"]):
                    continue
                if self._trash.get(f"output:{rec['id']}:{idx}",{}).get("purged"):
                    continue
                for field,name in (("output_url","output.mp4"),("poster_url","poster.jpg")):
                    rel=f"jobs/{rec['id']}/item_{idx:03}/{name}"
                    if it.get("status")=="done" and it.get(field)=="/workshop_media/"+rel:
                        out.add(self.root/rel)
        return out

    def _purge_plan(self, ref: dict, entry: dict) -> dict:
        rec = self._purge_owner(ref)
        bounds = self._purge_bounds(ref,rec)
        retained=copy.deepcopy(entry.get("purge_retained",[])) if entry.get("purging") else []
        files=[]
        def keep(path,why):
            retained.append(dict(ref, path=str(path), reason=why))
        candidates=set(bounds)
        if entry.get("purging"):
            # A crash or unlink failure leaves the exact original identities;
            # do not discover new files or require already deleted manifests.
            candidates = {Path(f["path"]) for f in entry.get("purge_files",[])}
        elif ref["kind"]=="template":
            tdir=Path(rec.get("asset_dir") or self.templates_dir/rec["id"])
            source=Path(rec.get("source_path") or ".")
            if source not in bounds:
                keep(source,"原始素材或来源不明确的上传文件已保留")
            matte=self._purge_meta(tdir/"matte_meta.json") if tdir/"matte_meta.json" in bounds else {}
            matte_ok=bool(rec.get("prepared_at") and self._path_key(matte.get("source_video"))==self._path_key(rec.get("source_path")) and
                          all(matte.get(key)==name for key,name in (("clean_file","clean.jpg"),("thumb_file","thumb.jpg"),("matte_file","matte.png"))))
            for name in ("clean.jpg","thumb.jpg","matte.png","matte_meta.json"):
                path=tdir/name
                if not matte_ok:
                    candidates.discard(path)
                    if path in bounds:
                        try:
                            if self._purge_file_info(path) is not None:
                                keep(path,"无法确认是应用生成的文件，已保留")
                        except (ValueError,OSError):
                            keep(path,"无法确认是应用生成的文件，已保留")
            pack=load_pack(tdir) if tdir/"pack"/"pack.json" in bounds else None
            pack_ok=pack and self._path_key(pack.get("source_video"))==self._path_key(rec.get("source_path"))
            names={"pack.json",pack.get("foreground")} if pack_ok else set()
            if pack_ok and pack.get("has_audio"):names.add(pack.get("audio_file"))
            for name in ("foreground.mkv","foreground.webm","audio.m4a","audio.mp3","pack.json"):
                path=tdir/"pack"/name
                if name not in names:
                    candidates.discard(path)
                    if path in bounds:
                        try:
                            if self._purge_file_info(path) is not None:
                                keep(path,"无法确认是应用生成的文件，已保留")
                        except (ValueError,OSError):
                            keep(path,"无法确认是应用生成的文件，已保留")
            # No walking user trees; unknown entries remain.
            keep(tdir,"目录及其中未识别文件已保留，不递归删除")
        elif ref["kind"]=="background":
            source=Path(rec.get("path") or ".")
            if source not in bounds:keep(source,"原始素材或来源不明确的上传文件已保留")
        else:
            for it in rec.get("items", []):
                if ref["kind"]=="output" and it.get("idx")!=ref["idx"]:continue
                if it.get("export_path"):keep(it["export_path"],"用户已导出的副本已保留")
                keep(self.jobs_dir/rec["id"]/f"item_{it.get('idx',0):03}","目录及其中未识别文件已保留，不递归删除")
        old={f["path"]:f for f in entry.get("purge_files",[])}
        # Delete media before provenance JSON, so partial retries preserve
        # manifest evidence as long as possible. Individual plan is durable.
        for path in sorted(candidates,key=lambda p:(p.suffix==".json",str(p))):
            if path not in bounds:
                keep(path,"无法确认是应用生成的文件，已保留");continue
            try:
                info=self._purge_file_info(path)
                if info is None:continue
                if self._purge_referenced(path,ref,rec):
                    keep(path,"其他素材或成片仍引用此文件，已保留");continue
                if entry.get("purging") and old.get(str(path))!=info:
                    keep(path,"文件身份或内容已经变化，请重新检查");continue
                files.append(info)
            except (ValueError,OSError):
                keep(path,"路径不安全（可能是链接或连接点），已保留")
        return {"ref":ref,"deleted_at":entry["deleted_at"],"files":files,"retained":retained}

    def _purge_snapshot(self, refs: list[dict]) -> list[dict]:
        if not refs or len(refs)>10000:
            raise HTTPException(400,"清空回收站最多支持10000条，请分批处理")
        keys=[self._trash_key(ref) for ref in refs]
        if len(keys)!=len(set(keys)):
            raise HTTPException(400,"删除清单中有重复条目")
        plans=[]
        for ref,key in zip(refs,keys):
            entry=self._trash.get(key)
            if not entry or entry.get("purged"):
                raise HTTPException(409,"预览已失效或文件发生变化，请重新预览确认")
            plans.append(self._purge_plan(ref,entry))
        return plans

    def purge_preview(self, refs: list[dict], *, all: bool=False) -> dict:
        with self.lock:
            if not all and len(refs)>600:
                raise HTTPException(400,"单次指定删除最多600条，请分批处理")
            if all and refs:
                raise HTTPException(400,"清空回收站和指定条目不能同时使用")
            if all:
                refs=[self._purge_ref(v) for v in self.trash_view()["items"]]
            # A selected parent includes all its children. Normalize once,
            # preventing overlapping physical deletion and double accounting.
            parents={r.get("id") for r in refs if r.get("kind")=="job"}
            refs=[r for r in refs if not (r.get("kind")=="output" and r.get("job_id") in parents)]
            plans=self._purge_snapshot(refs)
            token=uuid.uuid4().hex
            now=_now()
            self._purge_previews={k:v for k,v in self._purge_previews.items() if v[0]>now}
            if len(self._purge_previews)>=128:self._purge_previews.pop(next(iter(self._purge_previews)))
            self._purge_previews[token]=(now+600,copy.deepcopy(plans))
            retained=[r for plan in plans for r in plan["retained"]]
            return {"items":refs,"count":len(refs),"estimated_bytes":sum(f["size"] for plan in plans for f in plan["files"]),
                    "protected":sum(bool(plan["retained"]) for plan in plans),"retained":retained,"preview_token":token}

    def _purge_unlink(self, path: Path, info: dict) -> None:
        with _guard_directories(path.parent):
            if self._purge_file_info(path)!=info:
                raise ValueError("文件身份或内容已经变化，请重新检查")
            if os.name!="nt":
                path.unlink()
                return
            # Open the actual leaf with DELETE access and no writer/deleter
            # sharing; verify the opened inode and mark that handle for
            # deletion, not a potentially swapped path.
            import ctypes
            import msvcrt
            from ctypes import wintypes
            k32=ctypes.WinDLL("kernel32",use_last_error=True)
            create=k32.CreateFileW
            create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
            create.restype=wintypes.HANDLE
            close=k32.CloseHandle;close.argtypes=[wintypes.HANDLE];close.restype=wintypes.BOOL
            handle=create(str(path),0x10000|0x80,0x1,None,3,0x00200000,None)
            if handle in (None,ctypes.c_void_p(-1).value):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                fd=msvcrt.open_osfhandle(handle,os.O_RDONLY)
            except Exception:
                close(handle);raise
            try:
                st=os.fstat(fd)
                if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or getattr(st,"st_file_attributes",0)&0x400 or
                        (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)!=(info["dev"],info["ino"],info["size"],info["mtime"])):
                    raise ValueError("文件身份或内容已经变化，请重新检查")
                disposition=wintypes.BOOL(True)
                mark=k32.SetFileInformationByHandle
                mark.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
                mark.restype=wintypes.BOOL
                if not mark(handle,4,ctypes.byref(disposition),ctypes.sizeof(disposition)):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                os.close(fd)
            if path.exists():
                raise OSError("文件仍处于系统删除等待状态，请稍后重试")

    def purge(self, refs: list[dict], token: str, *, confirm: bool) -> dict:
        if confirm is not True:
            raise HTTPException(400,"永久删除必须明确确认")
        with self.lock:
            snapshot=self._purge_previews.pop(token,None)
            if not snapshot or snapshot[0]<_now() or refs!=[p["ref"] for p in snapshot[1]]:
                raise HTTPException(409,"预览已失效或文件发生变化，请重新预览确认")
            plans=self._purge_snapshot(refs)
            if plans!=snapshot[1]:
                raise HTTPException(409,"预览已失效或文件发生变化，请重新预览确认")
            removed=[];failed=[];retained=[];released=0
            for plan in plans:
                ref=plan["ref"];key=self._trash_key(ref)
                item=self._trash[key]
                retained.extend(plan["retained"])
                try:
                    started=dict(item,purging=True,purge_files=item.get("purge_files") or plan["files"],purge_retained=plan["retained"])
                    updated=dict(self._trash);updated[key]=started
                    _atomic_write(self.trash_file,updated);self._trash=updated
                    for info in plan["files"]:
                        self._purge_unlink(Path(info["path"]),info)
                        released+=info["size"]
                    updated=dict(self._trash)
                    finished=dict(started,purged=True,purging=False)
                    finished.pop("purge_files",None)
                    finished.pop("purge_retained",None)
                    updated[key]=finished
                    if ref["kind"]=="job":
                        for k,v in list(updated.items()):
                            if v.get("kind")=="output" and v.get("job_id")==ref["id"]:
                                # Parent purge permanently covers every child.
                                updated[k]=dict(v,purged=True,purging=False)
                                updated[k].pop("purge_files",None)
                                updated[k].pop("purge_retained",None)
                    _atomic_write(self.trash_file,updated);self._trash=updated
                    removed.append(ref)
                except (ValueError,OSError) as exc:
                    failed.append(dict(ref,message=str(exc)))
            return {"removed":removed,"failed":failed,"released_bytes":released,"space_freed_bytes":released,"retained":retained}

    def _legacy_trash(self, kind: str, rid: str) -> dict:
        result = self.trash_change([{"kind":kind, "id":rid}])["items"][0]
        if result["status"] != "done":
            raise HTTPException(result.get("error_code", 400), result["message"])
        return {"deleted":rid, "external_assets_preserved":True, "space_freed_bytes":0}

    def _find_template(self, tid: str) -> dict | None:
        for t in self.templates:
            if t["id"] == tid and not self._hidden("template", tid):
                return t
        return None

    def _find_bg(self, bid: str) -> dict | None:
        for b in self.backgrounds:
            if b["id"] == bid and not self._hidden("background", bid):
                return b
        return None

    def _find_job(self, jid: str) -> dict | None:
        for j in self.jobs:
            if j["id"] == jid and not self._hidden("job", jid):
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
            existing = {os.path.normcase(t.get("source_path", "")) for t in self.templates
                        if not self._trash.get("template:" + t["id"], {}).get("purged")}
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

    def register_uploaded_template(self, stored_path: Path, original_name: str, *, managed_upload: bool = False) -> dict:
        with self.lock:
            rec = self._register_template_path(stored_path, name=Path(original_name).stem or "未命名模板", prepare_now=False)
            if managed_upload and self._is_managed_leaf(stored_path, self.uploads_dir, "t", VIDEO_EXTS):
                rec["owned_upload_path"] = str(stored_path.absolute())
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
        guards = ExitStack()
        try:
            with self.lock:
                t = self._find_template(tid)
                if not t:
                    return
                tdir = self._guard_template(t, guards, create=True)
                progress_path = tdir / "_progress.json"
                result_path = tdir / "_result.json"
                log_path = tdir / "_worker.log"
                for f in (progress_path, result_path):
                    try: f.unlink(missing_ok=True)
                    except Exception: pass
                video = t["source_path"]
                if os.environ.get("PIANFORGE_DESKTOP") == "1" or t.get("asset_custom"):
                    require_space(tdir, estimate_prepare(t.get("size") or 0), "准备模板")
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
            try:
                guards.close()
            finally:
                with self.lock:
                    self._prep_running.discard(tid)

    def delete_template(self, tid: str) -> dict:
        return self._legacy_trash("template", tid)

    def templates_view(self, q: str = "", status: str = "", ids: list[str] | None = None) -> list[dict]:
        with self.lock:
            out = []
            ql = (q or "").strip().lower()
            idset = set(ids) if ids else None
            for t in self.templates:
                if self._hidden("template", t["id"]):
                    continue
                if idset is not None and t.get("id") not in idset:
                    continue
                if ql and ql not in t.get("name", "").lower() and ql not in t.get("filename", "").lower():
                    continue
                if status and t.get("status") != status:
                    continue
                c = copy.deepcopy(t)
                c["ready"] = t.get("status") == "ready"
                try:
                    tdir = self._template_asset_dir(t)
                    c["asset_exists"] = True
                    c["asset_dir"] = str(tdir)
                    if c["ready"]:
                        check_path_components(tdir / "pack" / "pack.json", allow_missing=True)
                    pack_ok = c["ready"] and load_pack(tdir) is not None
                except (ValueError, OSError):
                    c["asset_exists"] = False
                    pack_ok = False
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
                            builtin: bool = False, managed_upload: bool = False) -> dict:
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
            if managed_upload and self._is_managed_leaf(stored, self.bg_files, "b", IMAGE_EXTS | VIDEO_EXTS):
                rec["owned_upload_path"] = str(stored.absolute())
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

    def add_uploaded_background(self, stored_path: Path, original_name: str, *, managed_upload: bool = False) -> dict:
        return self.add_background_file(stored_path, name=Path(original_name).stem, copy_into_store=False, managed_upload=managed_upload)

    def delete_background(self, bid: str) -> dict:
        return self._legacy_trash("background", bid)

    def backgrounds_view(self) -> list[dict]:
        with self.lock:
            out = []
            for b in self.backgrounds:
                if self._hidden("background", b["id"]):
                    continue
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
                try:
                    self._check_template_writes(self._template_asset_dir(t))
                except (ValueError, OSError) as exc:
                    raise HTTPException(409, f"模板《{t.get('name')}》素材目录不可用：{exc}") from exc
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
            export_dir = self.storage_settings["output_dir"]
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
                        "export_status": "queued" if export_dir else "not_requested",
                        "export_path": "", "export_error": "",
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
                "export_directory": export_dir,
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
            self._set_item(jid, idx, status="failed", error=err, stage="渲染失败", progress=100.0,
                           export_status="not_requested")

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
                self._set_item(jid, idx, status="failed", error="模板或背景已被删除", stage="渲染失败", progress=100.0,
                               export_status="not_requested")
                return
            motion = float(j.get("motion", DEFAULT_MOTION))
            try:
                tdir = self._template_asset_dir(t)
                self._check_template_writes(tdir)
            except (ValueError, OSError) as exc:
                self._fail_item(jid, idx, f"模板素材目录不可用：{exc}")
                return
            export_dir = str(j.get("export_directory") or "")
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

        guards = ExitStack()
        try:
            if tdir.parent != self.templates_dir.resolve():
                if self._guard_template(t, guards) != tdir:
                    raise ValueError("外置模板素材目录已变化")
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
                # Export is a separate post-render copy. Rendering success is
                # retained even if the selected disk becomes unavailable.
                if export_dir:
                    self._auto_export(jid, idx, export_dir)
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
                            ii.update(status="failed", progress=100.0, stage="渲染失败", error=err,
                                      export_status="not_requested")
        except Exception as e:
            with self.lock:
                jj = self._find_job(jid)
                if jj:
                    ii = next((x for x in jj["items"] if x["idx"] == idx), None)
                    if ii:
                        if ii.get("status") == "done":
                            # Even persistence/copy failures after a completed
                            # render must not invalidate the internal video.
                            ii.update(export_status="failed", export_error=str(e), export_path="")
                        else:
                            ii.update(status="failed", progress=100.0, stage="渲染失败", error=f"{type(e).__name__}: {e}",
                                      export_status="not_requested")
        finally:
            guards.close()
            with self.lock:
                self._gen_running.discard((jid, idx))
                jj = self._find_job(jid)
                if jj:
                    self._refresh_job(jj, save=True)
                    try:
                        _atomic_write(self.jobs_dir / jid / "job.json", jj)
                    except Exception:
                        pass

    def _resolve_done_output(self, jid: str, idx: int, *, allow_missing: bool = False) -> dict:
        """Only a recorded, completed internal MP4, not a submitted raw path."""
        if not re.fullmatch(r"j_[0-9a-f]{8}", str(jid)) or not isinstance(idx, int) or idx < 1:
            raise HTTPException(400, "成片任务标识无效")
        j = self._find_job(jid)
        item = next((it for it in j.get("items", []) if it.get("idx") == idx), None) if j else None
        if not item or item.get("status") != "done" or self._hidden("output", jid, idx):
            raise HTTPException(404, "只能导出已完成的成片")
        try:
            source = check_path_components(self.jobs_dir / jid / f"item_{idx:03}" / "output.mp4",
                                           allow_missing=allow_missing)
            if ((source.exists() and not source.is_file()) or (not allow_missing and not source.is_file())
                    or not source.is_relative_to(self.jobs_dir.resolve())):
                raise ValueError("成片路径不在工坊内")
        except (ValueError, OSError) as exc:
            raise HTTPException(404, "内部成片文件缺失或无法访问") from exc
        caption = item.get("download_name") or f"{item.get('template_name','模板')}__{item.get('background_name','背景')}.mp4"
        name = _safe_stem(str(caption).removesuffix(".mp4"), "成片") + ".mp4"
        return {"job_id": jid, "idx": idx, "source": source, "name": name}

    def _auto_export(self, jid: str, idx: int, directory: str) -> None:
        try:
            with self.lock:
                item = self._resolve_done_output(jid, idx)
                destination = self._external_dir(directory, forbid_assets=True)
                self._set_item(jid, idx, export_status="running", export_error="")
            target = copy_output(item["source"], destination, item["name"])
            self._set_item(jid, idx, export_status="completed", export_path=str(target), export_error="")
        except Exception as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            self._set_item(jid, idx, export_status="failed", export_path="", export_error=str(detail))

    def start_export(self, items: list[dict], directory: str) -> dict:
        with self.lock:
            if not items or len(items) > 600:
                raise HTTPException(400, "请选择1至600条已完成的成片")
            try:
                dest = self._external_dir(directory, forbid_assets=True)
                refs = list(dict.fromkeys((x["job_id"], x["idx"]) for x in items))
                # Unknown/uncompleted references reject the whole request.
                # A known completed record with a missing file is a per-item
                # copy failure, so the other selected outputs still export.
                resolved = [self._resolve_done_output(jid, idx, allow_missing=True) for jid, idx in refs]
                rec = self.export_manager.start(resolved, dest)
            except (ValueError, OSError) as exc:
                raise HTTPException(400, str(exc)) from exc
            self._export_jobs[rec["id"]] = {j for j, _ in refs}
            return rec

    def export_get(self, eid: str) -> dict:
        try:
            return self.export_manager.get(eid)
        except KeyError as exc:
            raise HTTPException(404, "批量导出任务不存在") from exc

    def export_cancel(self, eid: str) -> dict:
        try:
            return self.export_manager.cancel(eid)
        except KeyError as exc:
            raise HTTPException(404, "批量导出任务不存在") from exc

    def export_retry(self, eid: str) -> dict:
        with self.lock:
            try:
                rec = self.export_get(eid)
                for it in rec.get("items", []):
                    if it.get("status") in ("failed", "cancelled"):
                        self._resolve_done_output(it["job_id"], it["idx"], allow_missing=True)
                self._external_dir(rec["directory"], forbid_assets=True)
                return self.export_manager.retry(eid)
            except (ValueError, OSError) as exc:
                raise HTTPException(400, str(exc)) from exc
            except RuntimeError as exc:
                raise HTTPException(409, str(exc)) from exc
            except KeyError as exc:
                raise HTTPException(404, "导出任务不存在") from exc

    def _visible_job(self, job: dict) -> dict:
        out = copy.deepcopy(job)
        out["items"] = [it for it in out.get("items", []) if not self._hidden("output", job["id"], it.get("idx"))]
        out["total"] = len(out["items"])
        for status in ("done", "failed", "running", "pending"):
            out[status] = sum(it.get("status") == status for it in out["items"])
        return out

    def jobs_view(self, limit: int = 30) -> list[dict]:
        with self.lock:
            return [self._visible_job(j) for j in self.jobs if not self._hidden("job", j["id"])][:max(1, int(limit))]

    def job_view(self, jid: str) -> dict:
        with self.lock:
            j = self._find_job(jid)
            if not j:
                raise HTTPException(404, "任务不存在")
            return self._visible_job(j)

    def delete_job(self, jid: str) -> dict:
        return self._legacy_trash("job", jid)

    def outputs_view(self, limit: int = 200) -> list[dict]:
        out = []
        with self.lock:
            for j in self.jobs:
                for it in j.get("items", []):
                    if it.get("status") == "done" and not self._hidden("output", j["id"], it.get("idx")):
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
                if self._hidden("template", t["id"]):
                    continue
                st = t.get("status", "pending")
                t_by[st] = t_by.get(st, 0) + 1
            jobs_count = sum(not self._hidden("job", j["id"]) for j in self.jobs)
            templates_count = sum(t_by.values())
            backgrounds_count = sum(not self._hidden("background", b["id"]) for b in self.backgrounds)
            running_jobs = sum(1 for j in self.jobs if j.get("status") in ("queued", "running"))
            outputs = sum(1 for j in self.jobs for it in j.get("items", []) if it.get("status") == "done" and not self._hidden("output", j["id"], it.get("idx")))
        sample_bg = []
        if SAMPLES_BG_DIR.exists():
            for f in sorted(SAMPLES_BG_DIR.glob("*.jpg")):
                if not f.name.startswith("_"):
                    sample_bg.append({"name": f.stem, "url": f"/samples/backgrounds/{f.name}"})
        return {
            "name": "片炉 PianForge · 模板换背景工坊",
            "templates": templates_count, "templates_by_status": t_by,
            "backgrounds": backgrounds_count, "jobs": jobs_count, "running_jobs": running_jobs, "outputs": outputs,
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
        service.export_manager.shutdown(wait=True)
    except Exception:
        pass
    service = WorkshopService(root, seed=seed)
    return service


# ---------------------------------------------------------------------- routes
@router.post("/trash/purge-preview", dependencies=[Depends(_desktop_only)])
def workshop_purge_preview(req: PurgePreviewReq):
    return service.purge_preview([item.model_dump(exclude_none=True) for item in req.items],all=req.all)


@router.post("/trash/purge", dependencies=[Depends(_desktop_only)])
def workshop_purge(req: PurgeReq):
    return service.purge([item.model_dump(exclude_none=True) for item in req.items],req.preview_token,confirm=req.confirm)


@router.get("/trash", dependencies=[Depends(_desktop_only)])
def workshop_trash():
    return service.trash_view()


@router.post("/trash", dependencies=[Depends(_desktop_only)])
def workshop_trash_items(req: TrashReq):
    return service.trash_change([item.model_dump(exclude_none=True) for item in req.items])


@router.post("/trash/restore", dependencies=[Depends(_desktop_only)])
def workshop_trash_restore(req: TrashReq):
    return service.trash_change([item.model_dump(exclude_none=True) for item in req.items], restore=True)


@router.delete("/jobs/{jid}/outputs/{idx}", dependencies=[Depends(_desktop_only)])
def workshop_delete_output(jid: str, idx: int):
    return service.trash_change([{"kind":"output", "job_id":jid, "idx":idx}])


@router.get("/storage", dependencies=[Depends(_desktop_only)])
def workshop_storage():
    return service.storage_view()


@router.put("/storage", dependencies=[Depends(_desktop_only)])
def workshop_update_storage(req: StorageReq):
    return service.update_storage(req.model_dump(exclude_unset=True))


@router.post("/exports", dependencies=[Depends(_desktop_only)])
def workshop_start_export(req: ExportReq):
    return service.start_export([item.model_dump() for item in req.items], req.directory)


@router.get("/exports/{eid}", dependencies=[Depends(_desktop_only)])
def workshop_get_export(eid: str):
    return service.export_get(eid)


@router.post("/exports/{eid}/cancel", dependencies=[Depends(_desktop_only)])
def workshop_cancel_export(eid: str):
    return service.export_cancel(eid)


@router.post("/exports/{eid}/retry", dependencies=[Depends(_desktop_only)])
def workshop_retry_export(eid: str):
    return service.export_retry(eid)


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
            rec = service.register_uploaded_template(dest, f.filename or dest.name, managed_upload=True)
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
    ids = req.ids or [t["id"] for t in service.templates if t.get("status") in ("pending", "failed") and not service._hidden("template", t["id"])]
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
            rec = service.add_uploaded_background(dest, f.filename or dest.name, managed_upload=True)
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
