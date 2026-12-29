"""片炉 PianForge · 模板换背景引擎

把一条参考短视频拆成「模板」并整帧换上任意新背景：
  - 模板首帧保存为 clean.jpg，作为「哪些是后来叠加的」参考；提取阶段仍可用 BiRefNet/u2net
    生成 matte.png 供拆解分析预览，但渲染不再拿它抠原片主体。
  - 整帧换底：原片里的动物、人物、静物、旧场景与旧界面一起被新背景替换，不做主体抠像合成。
  - 只迁移「后加」的层。默认走 BackgroundMattingV2 引导的融合路径（composite_matted）：
      · 模型以首帧为干净背景参考，逐帧估计叠加层的 alpha 与前景色，再合成到新底图 B；
      · 模型偶尔会漏掉/打碎清晰的不透明字幕，因此对经典变化域里的连通组件做筛选：
        面积足、颜色饱和、边缘清晰，且模型在这些组件内部留下明显空洞的，才把原帧像素贴回；
      · 未变化区域严格输出新底图；模型缺失时自动回退到经典 transfer_overlays。
  - 经典回退（transfer_overlays）：不透明组件外轮廓填实后保留原帧像素；半透明区域拟合
    F ≈ s·C + g，再输出 s·B + g。
  - 新背景默认轻微缓推（motion=0.035），输出 H.264 + 原音轨（-c:a copy，不重编码）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from . import imread_unicode, imwrite_unicode

from . import FFMPEG, probe

ROOT = Path(__file__).resolve().parents[1]
MODELS_DIR = Path(os.environ.get("PIANFORGE_MODELS", str(ROOT / "models")))
from pianforge_env import model_path as _model_path
BIREFNET_PATH = _model_path("birefnet")
BGM_PATH = _model_path("bgm")

_lock = threading.RLock()
_sessions: dict[str, object] = {}

Progress = Callable[[float, str], None] | None


def _emit(progress: Progress, pct: float, stage: str):
    if progress:
        try:
            progress(max(0.0, min(1.0, float(pct))), stage)
        except Exception:
            pass


def matte_backend_info() -> dict:
    return {
        "birefnet": BIREFNET_PATH.exists(),
        "birefnet_path": str(BIREFNET_PATH),
        "birefnet_size": BIREFNET_PATH.stat().st_size if BIREFNET_PATH.exists() else 0,
        "default": "birefnet" if BIREFNET_PATH.exists() else "u2net",
        "bgm_matting": BGM_PATH.exists(),
        "bgm_path": str(BGM_PATH),
        "render_matting": "background_matting" if BGM_PATH.exists() else "classic_fallback",
    }


def _biref_session():
    with _lock:
        if "birefnet" not in _sessions:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            # 4 线程是 CPU 上的甜点：单张耗时接近默认 16 线程，但并行跑多模板时不会互相抢核
            opts.intra_op_num_threads = int(os.environ.get("PIANFORGE_ORT_THREADS", "4"))
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            _sessions["birefnet"] = ort.InferenceSession(str(BIREFNET_PATH), sess_options=opts,
                                                         providers=["CPUExecutionProvider"])
        return _sessions["birefnet"]


def _bgm_session():
    """BackgroundMattingV2-HD（720×1080）的 ONNX 会话，按进程缓存。"""
    with _lock:
        if "bgm" not in _sessions:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = int(os.environ.get(
                "PIANFORGE_BGM_THREADS", os.environ.get("PIANFORGE_ORT_THREADS", "4")))
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            _sessions["bgm"] = ort.InferenceSession(str(BGM_PATH), sess_options=opts,
                                                    providers=["CPUExecutionProvider"])
        return _sessions["bgm"]


def _u2net_session():
    with _lock:
        if "u2net" not in _sessions:
            if os.environ.get("PIANFORGE_DESKTOP") == "1":
                from scripts.desktop_prepare import select_u2net_home
                os.environ["U2NET_HOME"] = str(select_u2net_home())
            from rembg import new_session
            _sessions["u2net"] = new_session("u2net")
        return _sessions["u2net"]


def subject_matte(frame_bgr: np.ndarray, backend: str = "auto") -> tuple[np.ndarray, str]:
    """返回 (float32 alpha [H,W] ∈ [0,1], 实际使用的后端名)。auto 优先 BiRefNet lite。"""
    H, W = frame_bgr.shape[:2]
    use = backend
    if use == "auto":
        use = "birefnet" if BIREFNET_PATH.exists() else "u2net"
    if use == "birefnet":
        try:
            sess = _biref_session()
            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            rgb = cv2.resize(rgb, (1024, 1024), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
            mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
            std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
            rgb = (rgb - mean) / std
            inp = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None, ...])
            out = sess.run(None, {"input_image": inp})[0]
            pred = np.asarray(out).squeeze().astype(np.float32)
            # 模型输出 logits；若已是 0..1 概率则不再 sigmoid
            if pred.min() < -0.05 or pred.max() > 1.05:
                pred = 1.0 / (1.0 + np.exp(-np.clip(pred, -80, 80)))
            matte = cv2.resize(pred, (W, H), interpolation=cv2.INTER_LINEAR)
            return np.clip(matte, 0.0, 1.0).astype(np.float32), "birefnet"
        except Exception:
            if backend == "birefnet":
                raise
            use = "u2net"
    # 快速回退：rembg u2net（细叶植物容易漏，仅作模型缺失/失败时兜底）
    from PIL import Image
    session = _u2net_session()
    from rembg import remove
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    mask = remove(Image.fromarray(rgb), session=session, only_mask=True, post_process_mask=False)
    matte = np.asarray(mask.convert("L"), dtype=np.float32) / 255.0
    if matte.shape[:2] != (H, W):
        matte = cv2.resize(matte, (W, H), interpolation=cv2.INTER_LINEAR)
    return np.clip(matte, 0.0, 1.0).astype(np.float32), "u2net"


def read_frame(video: Path | str, t: float = 0.0) -> tuple[np.ndarray, dict]:
    """按时间读取一帧及视频基础参数。t 会被夹到有效范围内。"""
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise RuntimeError("无法打开视频：" + str(video))
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    idx = max(0, min(max(0, total - 1), int(round(max(0.0, t) * fps))))
    if idx:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
    ok, frame = cap.read()
    if not ok or frame is None:
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        ok, frame = cap.read()
    cap.release()
    if not ok or frame is None:
        raise RuntimeError("无法读取视频画面：" + str(video))
    H, W = frame.shape[:2]
    meta = {"width": W, "height": H, "fps": round(fps, 3) if fps else 30.0,
            "frames": int(total or 0), "duration": round((total / fps) if total and fps else 0.0, 3)}
    return frame, meta


def inspect_video_fast(path: str | Path) -> dict:
    """文件夹批量登记用：只读容器头，不启动 ffprobe，单条几毫秒。"""
    p = Path(path)
    cap = cv2.VideoCapture(str(p))
    if not cap.isOpened():
        return {"invalid": True}
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    cap.release()
    dur = round(total / fps, 3) if total and fps else 0.0
    # 读取真实第一帧的尺寸，防止容器头不靠谱
    if not W or not H or not dur:
        try:
            _frame, m = read_frame(p, 0)
            W = W or m["width"]; H = H or m["height"]; fps = fps or m["fps"]; dur = dur or m["duration"]
        except Exception:
            return {"invalid": True}
    return {"width": W, "height": H, "fps": round(fps, 3), "frames": total, "duration": dur,
            "size": p.stat().st_size}


def make_thumbnail(clean_bgr: np.ndarray, out_path: Path, max_w: int = 270):
    H, W = clean_bgr.shape[:2]
    tw = max(1, min(max_w, W))
    th = max(1, int(round(H * tw / float(W))))
    small = cv2.resize(clean_bgr, (tw, th), interpolation=cv2.INTER_AREA)
    imwrite_unicode(out_path, small, [cv2.IMWRITE_JPEG_QUALITY, 82])


def extract_template_assets(video_path: str | Path, template_dir: str | Path, *, backend: str = "auto",
                            clean_plate: float = 0.0, progress: Progress = None,
                            force: bool = False) -> dict:
    """抠出模板主体 → 写 matte.png / thumb.jpg，返回主体相关信息。"""
    video_path = Path(video_path)
    template_dir = Path(template_dir)
    template_dir.mkdir(parents=True, exist_ok=True)
    matte_path = template_dir / "matte.png"
    thumb_path = template_dir / "thumb.jpg"
    clean_path = template_dir / "clean.jpg"
    info_path = template_dir / "matte_meta.json"
    if matte_path.exists() and thumb_path.exists() and info_path.exists() and not force:
        try:
            old = json.loads(info_path.read_text(encoding="utf-8"))
            if old.get("width") and old.get("height"):
                return old
        except Exception:
            pass
    _emit(progress, 0.04, "读取干净底帧…")
    # 目前统一以第 0 帧作为干净底帧（后续残差转移也从第 0 帧起算）
    clean, fm = read_frame(video_path, 0.0)
    H, W = clean.shape[:2]
    resolved_backend = backend
    try:
        _emit(progress, 0.12, "识别主体轮廓（BiRefNet）…" if (backend == "auto" and BIREFNET_PATH.exists()) or backend == "birefnet" else "识别主体轮廓…")
        t0 = time.time()
        matte, used = subject_matte(clean, backend)
        resolved_backend = used
        # 极少量脏点清理：只保留主区域附近的连通域
        mask8 = np.clip(matte * 255.0 + 0.5, 0, 255).astype(np.uint8)
        n, labels, stats, _ = cv2.connectedComponentsWithStats((mask8 > 96).astype(np.uint8), 8)
        if n > 2:
            areas = stats[1:, cv2.CC_STAT_AREA]
            largest = int(areas.max())
            keep = np.zeros(n, dtype=bool)
            for i, a in enumerate(areas, start=1):
                x, y, w, h = [int(v) for v in stats[i, :4]]
                touches_edge = x <= 2 or y <= 2 or x + w >= W - 2 or y + h >= H - 2
                # 保留最大连通域、面积≥8% 的较大连通域，以及贴边的中等碎块（可能是被裁切的枝叶）
                if a == largest or a >= max(600, int(largest * 0.08)) or (touches_edge and a >= max(300, int(largest * 0.015))):
                    keep[i] = True
            kept = keep[labels]
            # 被剔除的域：只有远离保留区域的地方才抹掉，避免误删主区域的细小连接
            near = cv2.dilate(kept.astype(np.uint8), np.ones((31, 31), np.uint8)) > 0
            matte = np.where(kept | near, matte, 0.0).astype(np.float32)
            mask8 = np.clip(matte * 255.0 + 0.5, 0, 255).astype(np.uint8)
        imwrite_unicode(matte_path, mask8, [cv2.IMWRITE_PNG_COMPRESSION, 4])
        make_thumbnail(clean, thumb_path)
        imwrite_unicode(clean_path, clean, [cv2.IMWRITE_JPEG_QUALITY, 95])
        ys, xs = np.where(mask8 > 48)
        if len(xs):
            bbox = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
            area_pct = round(float((mask8 > 96).mean() * 100.0), 1)
        else:
            bbox = [0, 0, W, H]; area_pct = 0.0
        info = {"width": W, "height": H, "fps": fm["fps"], "frames": fm["frames"],
                "duration": fm["duration"], "matte_backend": resolved_backend, "matte_seconds": round(time.time() - t0, 2),
                "subject_bbox": bbox, "subject_area_pct": area_pct, "clean_plate": 0.0,
                "matte_file": "matte.png", "thumb_file": "thumb.jpg", "clean_file": "clean.jpg"}
        info_path.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        _emit(progress, 0.2, "主体轮廓已就绪")
        return info
    except Exception:
        # 清掉残缺产物，避免下次误当缓存
        for f in (matte_path, thumb_path, clean_path, info_path):
            try: f.unlink(missing_ok=True)
            except Exception: pass
        raise


def cover_image(img_bgr: np.ndarray, target_w: int, target_h: int, scale: float = 1.0) -> np.ndarray:
    """等比缩放裁切（cover）到目标画幅；scale>1 时用于缓慢推近。"""
    H, W = img_bgr.shape[:2]
    s = max(target_w / float(W), target_h / float(H)) * max(1.0, float(scale))
    nw, nh = max(target_w, int(round(W * s))), max(target_h, int(round(H * s)))
    interp = cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC
    resized = cv2.resize(img_bgr, (nw, nh), interpolation=interp)
    x0 = max(0, (nw - target_w) // 2)
    y0 = max(0, (nh - target_h) // 2)
    return resized[y0:y0 + target_h, x0:x0 + target_w]


class _MotionBackground:
    """One current six-frame bucket; sequential rendering never revisits old buckets.

    Replacing the historical dict prevents per-video memory growth while
    keeping exactly the same cover crop, scale, interpolation and frame index.
    """
    def __init__(self, bg_orig: np.ndarray, width: int, height: int,
                 total: int, motion: float):
        self.bg_orig = bg_orig
        self.width, self.height = width, height
        self.total, self.motion = total, motion
        self._key: int | None = None
        self._frame: np.ndarray | None = None

    def for_idx(self, idx: int) -> np.ndarray:
        key = 0 if self.motion <= 0 else int(idx // 6)
        if key == self._key and self._frame is not None:
            return self._frame
        frame_idx = 0 if key == 0 else min(self.total, key * 6)
        scale = 1.0 + self.motion * (frame_idx / float(self.total))
        self._frame = (cover_image(self.bg_orig, self.width, self.height, scale=scale)
                       if scale > 1.0005 else self.bg_orig)
        self._key = key
        return self._frame


def read_background(path: str | Path, W: int, H: int) -> np.ndarray:
    """读取背景图/视频首帧并 cover 到 W×H (BGR uint8)。"""
    p = Path(path)
    if not p.exists():
        raise RuntimeError("背景文件不存在：" + str(p))
    ext = p.suffix.lower()
    if ext in (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"):
        frame, _ = read_frame(p, 0)
        return cover_image(frame, W, H)
    data = np.fromfile(str(p), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("无法读取背景图片：" + str(p))
    return cover_image(img, W, H)


def transfer_overlays(base_u8: np.ndarray, clean: np.ndarray, frame: np.ndarray, *,
                      energy_floor: float = 3.0, corr_thr: float = 0.42,
                      win: int = 7, reg_win: int = 31, ridge: float = 4.0) -> np.ndarray:
    """整帧换底，只把后加的叠加层从原片迁到新底图上（不抠原片主体）。

    关键点：原片里的动物/静物/人物和旧场景一起被替换。首帧 clean 只用来做参考，
    后续帧里真正「后加」的层才保留：
      · 不透明层（贴纸、文字、图片抠图、细杆等）：帧与首帧结构不相关（局部灰度相关低），
        用外轮廓填实保留原帧像素，内部同色洞不漏；
      · 半透明层（蓝条、白雾、光晕）：在变化像素上做局部仿射 F ≈ s·C + g，输出 s·B + g；
      · 未变化区域（含与首帧只差压缩噪声的原背景）：严格输出新底图 B。
    """
    if base_u8.dtype != np.uint8:
        base_u8 = np.clip(base_u8 + 0.5, 0, 255).astype(np.uint8)
    if clean.shape != frame.shape or base_u8.shape != frame.shape:
        raise ValueError("clean / frame / base 尺寸必须一致")
    base = np.ascontiguousarray(base_u8)
    out = base.copy()
    diff = cv2.absdiff(frame, clean)
    energy = diff.max(axis=2)
    changed = energy > float(energy_floor)
    if not changed.any():
        return out

    # 补 1px 小缝（半透明层恰好与旧底色相同的像素）；只闭合、不外扩轮廓。
    closed = cv2.morphologyEx(changed.astype(np.uint8) * 255, cv2.MORPH_CLOSE,
                             np.ones((3, 3), np.uint8)) > 0

    def box(img: np.ndarray, k: int) -> np.ndarray:
        return cv2.boxFilter(img, -1, (k, k), normalize=True, borderType=cv2.BORDER_REFLECT)

    # 7×7 局部结构相关：不透明贴纸会盖掉旧场景纹理 → 相关低；半透明层/原背景运动 → 相关高。
    fg = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    cg = cv2.cvtColor(clean, cv2.COLOR_BGR2GRAY).astype(np.float32)
    mf, mc = box(fg, win), box(cg, win)
    cov = box(fg * cg, win) - mf * mc
    vf = np.maximum(box(fg * fg, win) - mf * mf, 0)
    vc = np.maximum(box(cg * cg, win) - mc * mc, 0)
    corr = cov / np.sqrt(vf * vc + 0.25)
    corr = cv2.GaussianBlur(corr, (0, 0), 0.6)
    seeds = (changed & (energy >= max(8.0, float(energy_floor))) & (corr < corr_thr)).astype(np.uint8) * 255
    seeds = cv2.morphologyEx(seeds, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    seeds = cv2.morphologyEx(seeds, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats((seeds > 0).astype(np.uint8), 8)
    opaque = np.zeros_like(changed)
    for i in range(1, n):
        if int(stats[i, cv2.CC_STAT_AREA]) < 4:
            continue
        mm = (labels == i).astype(np.uint8) * 255
        cnts, _ = cv2.findContours(mm, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        fill = np.zeros_like(mm)
        cv2.drawContours(fill, cnts, -1, 255, thickness=cv2.FILLED)
        opaque |= fill > 0
    opaque &= closed
    out[opaque] = frame[opaque]

    # 半透明区域：31×31 掩码窗口内估计 F ≈ s·C + g，再把同一套 s、g 作用到新底图 B。
    trans = (closed & ~opaque).astype(np.float32)
    if not trans.any():
        return out
    k = int(reg_win)
    wsum = np.maximum(box(trans, k), 1e-4)
    cf = clean.astype(np.float32)
    ff = frame.astype(np.float32)
    bf = base.astype(np.float32)
    cl = cg
    fl = fg
    mc_l = box(cl * trans, k) / wsum
    mf_l = box(fl * trans, k) / wsum
    vc_l = np.maximum(box(cl * cl * trans, k) / wsum - mc_l * mc_l, 0)
    cov_l = box(cl * fl * trans, k) / wsum - mc_l * mf_l
    s = np.clip((cov_l + ridge) / (vc_l + ridge), 0.05, 1.02)
    s = cv2.GaussianBlur(s, (0, 0), 1.2)
    for c in range(3):
        m_c = box(cf[..., c] * trans, k) / wsum
        mf_c = box(ff[..., c] * trans, k) / wsum
        g = mf_c - s * m_c
        model = np.clip(s * bf[..., c] + g, 0, 255)
        ch = out[..., c]
        ch[trans > 0] = np.clip(model[trans > 0] + 0.5, 0, 255).astype(np.uint8)
    return out


def composite_residual(base_new, clean: np.ndarray, frame: np.ndarray, **kwargs) -> np.ndarray:
    """兼容旧调用名：转调 :func:`transfer_overlays`（整帧换底，不保留旧主体）。

    旧参数 noise_floor / full_delta / overlay_floor / min_overlay_area / replace_overlays
    只为兼容保留，不再影响结果。
    """
    return transfer_overlays(base_new, clean, frame)


def _bgm_matte(session, frame: np.ndarray, clean: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """跑 BackgroundMattingV2-HD，返回 (alpha[H,W]∈[0,1], fgr[H,W,3]∈[0,255])。"""
    H, W = frame.shape[:2]
    mh, mw = 1080, 720
    src, bgr = frame, clean
    if (W, H) != (mw, mh):
        src = cv2.resize(frame, (mw, mh), interpolation=cv2.INTER_AREA)
        bgr = cv2.resize(clean, (mw, mh), interpolation=cv2.INTER_AREA)
    # 模型训练/导出时输入为 BGR、0..1、NCHW；顺序与已校准的本地原型一致。
    src_in = np.ascontiguousarray(src.astype(np.float32).transpose(2, 0, 1)[None] / 255.0)
    bgr_in = np.ascontiguousarray(bgr.astype(np.float32).transpose(2, 0, 1)[None] / 255.0)
    outs = session.run(None, {"src": src_in, "bgr": bgr_in})
    alpha = np.asarray(outs[0][0, 0], dtype=np.float32)
    fgr = np.asarray(outs[1][0].transpose(1, 2, 0), dtype=np.float32) * 255.0
    if (W, H) != (mw, mh):
        alpha = cv2.resize(alpha, (W, H), interpolation=cv2.INTER_LINEAR)
        fgr = cv2.resize(fgr, (W, H), interpolation=cv2.INTER_LINEAR)
    return np.clip(alpha, 0.0, 1.0), fgr


def salvage_overlay_mask(frame: np.ndarray, clean: np.ndarray, alpha: np.ndarray, *,
                         area_min: int = 300, grad_min: float = 55.0, sat_min: float = 75.0,
                         hole_min: float = 0.18, energy_floor: float = 3.0) -> np.ndarray:
    """在经典不透明候选组件里，挑出 BGM 抠漏/抠碎的清晰字幕与贴纸（bool 掩码）。

    经典法靠结构相关找大块不透明区域，会把半透明拼贴/旧背景一起贴回来；这里用
    「BGM alpha 在组件内部是否明显 < 0.6」做判据，只救清晰、饱和、边界强且模型
    确实留洞的组件。整个组件贴回原帧，避免半截笔画/半透明边缘混色。
    """
    changed = cv2.absdiff(frame, clean).max(axis=2) > float(energy_floor)
    if not changed.any():
        return np.zeros(changed.shape, dtype=bool)
    closed = cv2.morphologyEx(changed.astype(np.uint8) * 255, cv2.MORPH_CLOSE,
                              np.ones((3, 3), np.uint8)) > 0

    def box(img: np.ndarray, k: int) -> np.ndarray:
        return cv2.boxFilter(img, -1, (k, k), normalize=True, borderType=cv2.BORDER_REFLECT)

    fg = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    cg = cv2.cvtColor(clean, cv2.COLOR_BGR2GRAY).astype(np.float32)
    mf, mc = box(fg, 7), box(cg, 7)
    cov = box(fg * cg, 7) - mf * mc
    vf = np.maximum(box(fg * fg, 7) - mf * mf, 0)
    vc = np.maximum(box(cg * cg, 7) - mc * mc, 0)
    corr = cv2.GaussianBlur(cov / np.sqrt(vf * vc + 0.25), (0, 0), 0.6)
    seeds = (changed & (corr < 0.42)).astype(np.uint8)
    seeds = cv2.morphologyEx(seeds, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    seeds = cv2.morphologyEx(seeds, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(seeds, 8)
    opaque = np.zeros(changed.shape, dtype=bool)
    for i in range(1, n):
        if int(stats[i, cv2.CC_STAT_AREA]) < 4:
            continue
        mm = (labels == i).astype(np.uint8) * 255
        cnts, _ = cv2.findContours(mm, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        fill = np.zeros_like(mm)
        cv2.drawContours(fill, cnts, -1, 255, thickness=cv2.FILLED)
        opaque |= fill > 0
    opaque &= closed
    if not opaque.any():
        return np.zeros(changed.shape, dtype=bool)

    gx = cv2.Sobel(fg, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(fg, cv2.CV_32F, 0, 1, ksize=3)
    grad = np.sqrt(gx * gx + gy * gy)
    sat = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[..., 1].astype(np.float32)
    n2, l2, s2, _ = cv2.connectedComponentsWithStats(opaque.astype(np.uint8), 8)
    chosen = np.zeros(changed.shape, dtype=bool)
    kernel = np.ones((5, 5), np.uint8)
    for i in range(1, n2):
        if int(s2[i, cv2.CC_STAT_AREA]) < int(area_min):
            continue
        m = l2 == i
        if float(sat[m].mean()) < float(sat_min):
            continue
        core = cv2.erode(m.astype(np.uint8), kernel, iterations=1) > 0
        if not core.any():
            continue
        holes = float((alpha[core] < 0.6).mean())
        # 真实素材上选中的都是高梯度清晰字/贴纸；高饱和组件若内部几乎全被模型判成背景
        # （holes≥0.65，典型是合成纯色块被模型整体漏检），也整块救回，避免内部色块被挖空。
        sharp_enough = float(grad[m].mean()) >= float(grad_min) or holes >= 0.65
        if holes >= float(hole_min) and sharp_enough:
            chosen |= m
    return chosen & opaque & changed


def composite_matted(base_u8: np.ndarray, clean: np.ndarray, frame: np.ndarray, session, *,
                     salvage: bool = True) -> np.ndarray:
    """BGM 引导换底：模型前景合成到新底图，经典不透明组件只按需回贴原帧像素。"""
    if clean.shape != frame.shape or base_u8.shape != frame.shape:
        raise ValueError("clean / frame / base 尺寸必须一致")
    if base_u8.dtype != np.uint8:
        base = np.clip(base_u8 + 0.5, 0, 255).astype(np.uint8)
    else:
        base = base_u8
    changed = cv2.absdiff(frame, clean).max(axis=2) > 3.0
    if not changed.any():
        return base.copy()
    alpha, fgr = _bgm_matte(session, frame, clean)
    a3 = alpha[..., None]
    blended = a3 * fgr + (1.0 - a3) * base.astype(np.float32)
    out = np.clip(blended + 0.5, 0, 255).astype(np.uint8)
    # 未变化区域严格回到新底图，不把模型对旧背景的微小残差带进来。
    out[~changed] = base[~changed]
    if salvage:
        chosen = salvage_overlay_mask(frame, clean, alpha)
        out[chosen] = frame[chosen]
    return out


def _ffmpeg_audio_args(src_meta: dict) -> list[str]:
    if not src_meta.get("has_audio"):
        return ["-an"]
    codec = str(src_meta.get("audio_codec") or "").lower()
    if codec in ("aac", "mp3"):
        return ["-c:a", "copy"]
    return ["-c:a", "aac", "-b:a", "192k"]


def render_replaced(template_dir: str | Path, source_video: str | Path, background_path: str | Path,
                    output_path: str | Path, *, src_meta: dict | None = None, motion: float = 0.035,
                    noise_floor: float = 2.5, full_delta: float = 11.0, crf: int = 20,
                    preset: str = "veryfast", progress: Progress = None) -> dict:
    """整帧换成 background_path，只把后加的叠加层迁过去；输出 H.264 + 原音轨 MP4。

    默认用 models/bgm_hd.onnx 逐帧抠出叠加层再合成；模型缺失或加载失败时自动回退到
    transfer_overlays（经典变化域迁移）。noise_floor / full_delta 仅为兼容旧调用保留。
    """
    template_dir = Path(template_dir); source_video = Path(source_video); output_path = Path(output_path)
    clean_path = template_dir / "clean.jpg"
    if not clean_path.exists():
        raise RuntimeError("模板缺少 clean.jpg，请先提取模板")
    if src_meta is None:
        src_meta = probe(source_video)
    W, H = int(src_meta["width"]), int(src_meta["height"])
    fps = float(src_meta.get("fps") or 30.0)
    duration = float(src_meta.get("duration") or 0.0)
    cap = cv2.VideoCapture(str(source_video))
    if not cap.isOpened():
        raise RuntimeError("无法打开模板源视频")
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    # 首帧作为「原片底图参考」：只后加的叠加层才从后续帧迁移。
    ok, clean = cap.read()
    if not ok or clean is None:
        cap.release()
        raise RuntimeError("模板视频没有可读画面")
    if clean.shape[1] != W or clean.shape[0] != H:
        clean = cv2.resize(clean, (W, H), interpolation=cv2.INTER_AREA)
    bg_orig = read_background(background_path, W, H)
    out_tmp = output_path.with_suffix(".tmp.mp4")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", f"{fps:.6f}",
           "-i", "-", "-i", str(source_video), "-map", "0:v:0"]
    if src_meta.get("has_audio"):
        cmd += ["-map", "1:a:0?"]
    cmd += ["-c:v", "libx264", "-preset", preset, "-crf", str(int(crf)), "-pix_fmt", "yuv420p",
            "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
    cmd += _ffmpeg_audio_args(src_meta)
    cmd += ["-movflags", "+faststart", str(out_tmp)]
    # 管道写入；stderr 单独收集，避免死锁（-v error 输出很少）
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    frames_done = 0
    total_est = max(1, total if total > 0 else int(round(duration * fps)))
    motion = max(0.0, min(0.2, float(motion or 0.0)))

    motion_bg = _MotionBackground(bg_orig, W, H, total_est, motion)
    matte_state: dict[str, object] = {"session": None, "error": ""}
    if BGM_PATH.exists():
        try:
            matte_state["session"] = _bgm_session()
        except Exception as e:  # onnxruntime 缺失、DLL 不兼容、模型损坏 → 仍可交付经典结果
            matte_state["error"] = ("加载背景抠像模型失败：" + str(e))[:240]
    else:
        matte_state["error"] = "未找到背景抠像模型，已回退经典迁移"

    def push(frame_bgr: np.ndarray, idx: int):
        base_u8 = motion_bg.for_idx(idx)
        sess = matte_state["session"]
        if idx == 0:
            result = base_u8.copy()
        elif sess is not None:
            try:
                result = composite_matted(base_u8, clean, frame_bgr, sess)
            except Exception as e:  # 单帧模型异常 → 本帧与后续帧退回经典迁移，不中断渲染
                matte_state["error"] = ("背景抠像推理失败，后续帧回退经典迁移：" + str(e))[:240]
                matte_state["session"] = None
                result = transfer_overlays(base_u8, clean, frame_bgr)
        else:
            result = transfer_overlays(base_u8, clean, frame_bgr)
        try:
            proc.stdin.write(result.tobytes())
        except (BrokenPipeError, ValueError) as e:
            raise RuntimeError("视频编码器提前退出：" + str(e))

    try:
        push(clean, 0)
        frames_done = 1
        idx = 1
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if frame.shape[1] != W or frame.shape[0] != H:
                frame = cv2.resize(frame, (W, H), interpolation=cv2.INTER_AREA)
            push(frame, idx)
            idx += 1
            frames_done += 1
            if idx % 15 == 0 or idx == total_est:
                stage = "背景抠像＋叠加层回贴" if matte_state["session"] is not None else "迁移叠加层"
                _emit(progress, 0.08 + 0.86 * min(1.0, idx / float(total_est)), f"逐帧换底 · {stage} · {idx}/{total_est} 帧")
    finally:
        cap.release()
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
        rc = proc.wait()
    if rc != 0:
        try: out_tmp.unlink(missing_ok=True)
        except Exception: pass
        raise RuntimeError("ffmpeg 合成失败：" + err[-700:])
    if not out_tmp.exists() or out_tmp.stat().st_size < 1000:
        raise RuntimeError("合成输出为空")
    os.replace(out_tmp, output_path)
    _emit(progress, 0.99, "写入成片…")
    matte_mode = "background_matting" if matte_state["session"] is not None else "classic_fallback"
    out_meta = {"width": W, "height": H, "fps": round(fps, 3), "frames_rendered": frames_done,
                "duration": round(duration, 3), "has_audio": bool(src_meta.get("has_audio")),
                "audio_codec": src_meta.get("audio_codec") if src_meta.get("has_audio") else None,
                "size": output_path.stat().st_size, "crf": int(crf), "motion": motion,
                "matting_mode": matte_mode, "matting_error": str(matte_state["error"] or "")}
    _emit(progress, 1.0, "完成")
    return out_meta


def audio_md5(path: str | Path) -> str:
    """解码为 PCM 后取 MD5，用来验证成片音轨与模板逐样本一致。"""
    proc = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "md5", "-"],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if proc.returncode != 0:
        return ""
    return proc.stdout.decode("utf-8", "replace").strip()


def preview_sheet(pairs: list[tuple[Path, Path]], out_path: Path, cols: int = 2, thumb_w: int = 360):
    """简单对比图：每行 模板原帧 | 换背景后中间帧。"""
    rows = []
    for src, out in pairs:
        cap = cv2.VideoCapture(str(src)); fps = cap.get(cv2.CAP_PROP_FPS) or 30
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(total * 0.52)))
        ok, a = cap.read(); cap.release()
        if not ok:
            continue
        cap = cv2.VideoCapture(str(out)); total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(total * 0.52)))
        ok, b = cap.read(); cap.release()
        if not ok:
            continue
        def fit(img):
            h, w = img.shape[:2]
            return cv2.resize(img, (thumb_w, int(round(h * thumb_w / w))), interpolation=cv2.INTER_AREA)
        a, b = fit(a), fit(b)
        rows.append(np.hstack([a, b]))
    if not rows:
        return
    sheet = np.vstack(rows)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    imwrite_unicode(out_path, sheet, [cv2.IMWRITE_JPEG_QUALITY, 92])
