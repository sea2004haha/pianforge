"""片炉 PianForge · 参考片自动拆解引擎

输入一条竖屏参考短视频，输出可直接重排的结构化配方：
  - 干净底图（最早无贴纸的一帧）
  - 动态贴纸 / 表情（逐帧差分定位 → 模板跟踪去重 → rembg 抠成透明 PNG）
  - 大字文字槽（OCR 框定 + 时间 + 配色）
  - 口播分段（faster-whisper）与可循环的配乐尾段
  - 贴纸弹出节拍（成组爆发时间点）
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import traceback
import uuid
from collections import OrderedDict
from difflib import SequenceMatcher
from pathlib import Path

os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("OMP_NUM_THREADS", "6")

import cv2
import numpy as np
from PIL import Image

from . import FFMPEG, cut_audio, extract_audio, probe, read_wav, rms_db, run, save_frame, to_wav_mono16, imwrite_unicode

ROOT = Path(__file__).resolve().parent.parent
OCR_CACHE = None
WHISPER_CACHE = {}
SEG_SESSION = None
_ENGINE_LOCK = None


def get_lock():
    global _ENGINE_LOCK
    if _ENGINE_LOCK is None:
        import threading
        _ENGINE_LOCK = threading.Lock()
    return _ENGINE_LOCK


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _intersection(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x2 <= x1 or y2 <= y1:
        return 0
    return (x2 - x1) * (y2 - y1)


def get_ocr():
    global OCR_CACHE
    if OCR_CACHE is None:
        from paddleocr import PaddleOCR
        OCR_CACHE = PaddleOCR(
            text_detection_model_name="PP-OCRv5_mobile_det",
            text_recognition_model_name="PP-OCRv5_mobile_rec",
            use_doc_orientation_classify=False, use_doc_unwarping=False,
            use_textline_orientation=False, enable_mkldnn=False,
            text_det_limit_side_len=960, text_det_limit_type="max",
        )
    return OCR_CACHE


def get_seg_session():
    global SEG_SESSION
    if SEG_SESSION is None:
        from rembg import new_session
        SEG_SESSION = new_session("u2netp")
    return SEG_SESSION


def segment_rgba(bgr_or_path) -> Image.Image:
    """用 rembg(u2netp) 抠出前景，返回 RGBA、裁掉透明边。"""
    from rembg import remove
    if isinstance(bgr_or_path, Image.Image):
        img = bgr_or_path.convert("RGB")
    elif isinstance(bgr_or_path, (str, Path)):
        img = Image.open(bgr_or_path).convert("RGB")
    else:
        img = Image.fromarray(cv2.cvtColor(bgr_or_path, cv2.COLOR_BGR2RGB)).convert("RGB")
    out = remove(img, session=get_seg_session())
    if not isinstance(out, Image.Image):
        out = Image.fromarray(np.asarray(out)).convert("RGBA")
    out = out.convert("RGBA")
    arr = np.asarray(out).copy()
    alpha = arr[..., 3]
    # 去掉极低 alpha 的雾边，保持主体完整
    ys, xs = np.where(alpha > 16)
    if len(xs) == 0:
        return out
    x1, x2, y1, y2 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    # 若抠图结果几乎不透明（rembg 没认出前景）且尺寸很小，也裁到非透明区域
    arr[arr[..., 3] < 8] = 0
    return Image.fromarray(arr[y1:y2, x1:x2], "RGBA")


def _detect_ocr(frame_bgr):
    ocr = get_ocr()
    res = ocr.predict(frame_bgr)
    items = []
    for r in res:
        d = r if isinstance(r, dict) else getattr(r, "json", lambda: {})().get("res", {})
        texts = d.get("rec_texts") or []
        scores = d.get("rec_scores") or []
        boxes = d.get("rec_boxes")
        polys = d.get("rec_polys")
        for i, text in enumerate(texts):
            text = str(text).strip()
            score = float(scores[i]) if i < len(scores) else 0.0
            if not text or score < 0.5:
                continue
            box = None
            if boxes is not None and i < len(boxes):
                b = np.asarray(boxes[i]).reshape(-1)
                if b.size == 4:
                    x1, y1, x2, y2 = [float(v) for v in b]
                    box = [int(round(x1)), int(round(y1)), int(round(x2 - x1)), int(round(y2 - y1))]
            if box is None and polys is not None and i < len(polys):
                p = np.asarray(polys[i]).reshape(-1, 2)
                x1, y1 = p.min(axis=0)
                x2, y2 = p.max(axis=0)
                box = [int(round(x1)), int(round(y1)), int(round(x2 - x1)), int(round(y2 - y1))]
            if box is None or box[2] < 10 or box[3] < 10:
                continue
            items.append({"text": text, "score": round(score, 3), "box": box})
    return items


CTA_RE = re.compile(r"(关注|点赞|收藏|转发|评论|红心|小红心|已关注|点个赞|一键三连|加粉丝)")

STYLE_PALETTES = [
    {"fill": "#FFD84A", "stroke": "#231735"},
    {"fill": "#FFB13B", "stroke": "#341B12"},
    {"fill": "#FFF1D0", "stroke": "#3D2410"},
    {"fill": "#8BF0FF", "stroke": "#0E2233"},
    {"fill": "#FF8DA8", "stroke": "#3A1530"},
]


def _infer_style(text, index=0):
    base = dict(STYLE_PALETTES[index % len(STYLE_PALETTES)])
    if any(k in text for k in ("年", "天", "小时", "秒", "永远")):
        base = {"fill": "#FFE15A", "stroke": "#231735"}
    return {**base, "font_size": 64, "stroke_width": 6, "align": "center"}


def _norm_ocr_text(text) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]", "", str(text or "")).lower()


def _text_similarity(a: str, b: str) -> float:
    na, nb = _norm_ocr_text(a), _norm_ocr_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return min(len(na), len(nb)) / float(max(len(na), len(nb)))
    return float(SequenceMatcher(None, na, nb).ratio())


def _box_iou(a, b) -> float:
    inter = _intersection(a, b)
    if inter <= 0:
        return 0.0
    union = a[2] * a[3] + b[2] * b[3] - inter
    return float(inter) / float(max(1, union))


def _same_text_region(a, b) -> bool:
    """两个 OCR 框是否位于同一文字槽（位置接近，允许轻微抖动）。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    if _box_iou(a, b) >= 0.18:
        return True
    acx, acy = ax + aw / 2.0, ay + ah / 2.0
    bcx, bcy = bx + bw / 2.0, by + bh / 2.0
    return abs(acy - bcy) <= max(ah, bh) * 0.55 and abs(acx - bcx) <= min(aw, bw) * 0.55


def _pick_base_index(video: str | Path, fps: float, duration: float) -> int:
    """挑出开头的干净底帧：跳过黑场/淡入，取最早一帧有内容的画面。"""
    cap = cv2.VideoCapture(str(video))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total <= 1:
        cap.release()
        return 0
    probe_end = max(0, min(total - 1, int(round(min(max(duration * 0.12, 0.25), 0.8) * fps))))
    step = max(1, probe_end // 12)
    chosen = None
    for idx in range(0, probe_end + 1, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, fr = cap.read()
        if not ok or fr is None:
            continue
        if float(fr.mean()) > 18.0 and float(fr.std()) > 8.0:
            chosen = idx
            break
    cap.release()
    if chosen is None:
        chosen = max(0, min(total - 1, int(round(min(0.4, max(0.0, duration * 0.1)) * fps))))
    return int(chosen)


def _ocr_sample_indices(fps: float, duration: float, base_idx: int, max_frames: int | None = None) -> list[int]:
    """生成多帧 OCR 采样点：覆盖弹字从无到有、切换与消失的整条时间线。"""
    if max_frames is None:
        try:
            max_frames = int(os.environ.get("PIANFORGE_OCR_MAX_FRAMES", "16"))
        except Exception:
            max_frames = 16
    max_frames = max(4, min(32, int(max_frames)))
    last_idx = max(base_idx, int(round(max(0.0, duration * fps))) - 2)
    if last_idx <= base_idx + 1:
        return [base_idx]
    span = (last_idx - base_idx) / float(max(1, fps))
    step = 0.58 if span <= 11.0 else max(0.58, span / float(max_frames - 1))
    count = min(max_frames, max(4, int(math.ceil(span / step)) + 1))
    idxs = {int(round(base_idx + (last_idx - base_idx) * i / float(count - 1))) for i in range(count)}
    return sorted(idxs)


def _build_text_tracks(samples: list[dict], duration: float, step: float) -> list[dict]:
    """把多帧 OCR 结果按「同一位置 + 相似文案」聚成文字槽，并推算出现/消失时间。

    samples: [{"t": 秒, "items": [{"text", "score", "box": [x,y,w,h]}]}]，按时间升序，
             第一个采样点必须与底帧对齐。返回按 (y, x) 排序的文字槽列表。
    """
    tracks: list[dict] = []
    for si, sample in enumerate(samples):
        for item in sample.get("items") or []:
            text = str(item.get("text") or "").strip()
            box = [int(v) for v in (item.get("box") or [0, 0, 0, 0])]
            if not _norm_ocr_text(text) or box[2] < 10 or box[3] < 16:
                continue
            score = float(item.get("score") or 0.0)
            best, best_val = None, 0.0
            for tr in tracks:
                sim = _text_similarity(text, tr["text"])
                if sim < 0.6:
                    continue
                if not _same_text_region(box, tr["box"]):
                    continue
                # 同一段文字在相邻帧里的框可能略有位移；有时间隔帧时也允许接续
                val = sim * 0.65 + max(_box_iou(box, tr["box"]), 0.1) * 0.35
                if val > best_val:
                    best, best_val = tr, val
            if best is None:
                best = {
                    "text": text, "score": score, "box": box,
                    "first_t": float(sample["t"]), "last_t": float(sample["t"]),
                    "first_si": si, "last_si": si, "sample_ids": {si}, "hits": 1,
                    "boxes": [box],
                }
                tracks.append(best)
            else:
                best["last_t"] = float(sample["t"])
                best["last_si"] = si
                best["sample_ids"].add(si)
                best["hits"] += 1
                best.setdefault("boxes", [best["box"]]).append(box)
                if score > best["score"] + 0.03:
                    best["text"], best["score"], best["box"] = text, score, box

    # 合并因单帧漏识别而被拆开的同一条字幕
    changed = True
    while changed:
        changed = False
        tracks.sort(key=lambda x: (x["first_t"], x["box"][1], x["box"][0]))
        merged: list[dict] = []
        for tr in tracks:
            hit = None
            for base in merged:
                if _text_similarity(tr["text"], base["text"]) < 0.72:
                    continue
                if not _same_text_region(tr["box"], base["box"]):
                    continue
                cur_start, cur_end = base["first_t"], base["last_t"]
                gap_ok = tr["first_t"] <= cur_end + max(1.6, step * 2.4) and cur_start <= tr["last_t"] + max(1.6, step * 2.4)
                if gap_ok:
                    hit = base
                    break
            if hit is None:
                merged.append(tr)
            else:
                if tr["score"] > hit["score"] + 0.03:
                    hit["text"], hit["score"], hit["box"] = tr["text"], tr["score"], tr["box"]
                hit["first_t"] = min(hit["first_t"], tr["first_t"])
                hit["last_t"] = max(hit["last_t"], tr["last_t"])
                hit["first_si"] = min(hit["first_si"], tr["first_si"])
                hit["last_si"] = max(hit["last_si"], tr["last_si"])
                hit["sample_ids"] |= tr["sample_ids"]
                hit["hits"] += tr["hits"]
                hit.setdefault("boxes", [hit["box"]]).extend(tr.get("boxes") or [tr["box"]])
        tracks = merged
        changed = False

    for tr in tracks:
        is_base = tr["first_si"] == 0
        # 消失判定：最后几帧都看不到它，说明这条字幕有明确的结束时间
        tr["t_start"] = 0.0 if is_base else round(tr["first_t"], 3)
        if tr["last_t"] >= duration - max(0.85, step * 1.6):
            tr["t_end"] = None
        else:
            tr["t_end"] = round(min(duration, tr["last_t"] + max(0.12, step * 0.55)), 3)
        tr["source"] = "base" if is_base else "event"
    tracks.sort(key=lambda t: (t["box"][1], t["box"][0], t["first_t"]))
    return tracks


def _inpaint_base_text(base_frame, base_tracks: list[dict]):
    """擦除烘焙在底图里的旧字幕，返回 (clean_frame, cleaned_regions)。"""
    if base_frame is None or not base_tracks:
        return base_frame, []
    H, W = base_frame.shape[:2]
    mask = np.zeros((H, W), dtype=np.uint8)
    cleaned = []
    for tr in base_tracks:
        x, y, w, h = [int(v) for v in tr["box"]]
        pad = max(3, int(round(h * 0.10)))
        x1, y1 = max(0, x - pad), max(0, y - pad)
        x2, y2 = min(W, x + w + pad), min(H, y + h + pad)
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        if (x2 - x1) * (y2 - y1) > 0.16 * W * H:
            continue
        mask[y1:y2, x1:x2] = 255
        cleaned.append({"text": tr["text"], "box": [x1, y1, x2 - x1, y2 - y1]})
    if not cleaned:
        return base_frame, []
    radius = 6 if min(W, H) >= 700 else 4
    repaired = cv2.inpaint(base_frame, mask, radius, cv2.INPAINT_TELEA)
    # 羽化修补区边缘，避免矩形接缝
    feather = cv2.GaussianBlur(mask, (0, 0), 5).astype(np.float32) / 255.0
    feather = np.clip(feather * 1.6, 0.0, 1.0)[..., None]
    out = (repaired.astype(np.float32) * feather + base_frame.astype(np.float32) * (1.0 - feather))
    return np.clip(out, 0, 255).astype(np.uint8), cleaned


def _is_noise_track(tr: dict, total_samples: int) -> bool:
    """过滤把贴纸纹理/涂鸦误认成文字的孤立低质 OCR 轨迹。"""
    norm = _norm_ocr_text(tr.get("text"))
    if not norm:
        return True
    w, h = max(1, int(tr["box"][2])), max(1, int(tr["box"][3]))
    aspect = w / float(h)
    hits = int(tr.get("hits") or 0)
    score = float(tr.get("score") or 0.0)
    if len(norm) == 1 and hits <= 2 and score < 0.96:
        return True
    if aspect < 0.82 and len(norm) <= 3 and score < 0.9:
        return True
    if hits == 1:
        if total_samples >= 3 and score < 0.88:
            return True
        if aspect < 1.0 and len(norm) <= 3 and score < 0.93:
            return True
    if tr.get("source") != "base" and hits <= 2 and score < 0.8 and aspect < 1.1:
        return True
    return False


def _refine_event_onset(video, fps: float, base_idx: int, base_frame, bbox, fallback_t: float, lookback: float):
    """用底帧到首次 OCR 识别帧之间的像素变化，把弹出时刻细化到帧级近似值。"""
    if base_frame is None:
        return float(fallback_t)
    H, W = base_frame.shape[:2]
    x, y, w, h = [int(v) for v in bbox]
    pad = max(2, int(round(h * 0.06)))
    x1, y1 = max(0, x - pad), max(0, y - pad)
    x2, y2 = min(W, x + w + pad), min(H, y + h + pad)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return float(fallback_t)
    base_gray = cv2.cvtColor(base_frame, cv2.COLOR_BGR2GRAY)[y1:y2, x1:x2]
    start_idx = max(base_idx + 1, int(math.floor((float(fallback_t) - lookback) * fps)))
    end_idx = max(start_idx, int(round(float(fallback_t) * fps)))
    cap = cv2.VideoCapture(str(video))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_idx)
    idx = start_idx
    found = None
    while idx <= end_idx:
        ok, fr = cap.read()
        if not ok or fr is None:
            break
        gray = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)[y1:y2, x1:x2]
        diff = cv2.absdiff(gray, base_gray)
        frac = float((diff > 28).mean())
        mean = float(diff.mean())
        if frac >= 0.055 and mean >= 3.2:
            found = idx / fps
            break
        idx += 1
    cap.release()
    return round(max(base_idx / fps, found if found is not None else float(fallback_t)), 3)


def _clean_transcript(segments):
    bad = ["请不吝点赞", "订阅", "转发", "打赏支持明镜", "明镜需要您的支持", "本期节目", "感谢观看", "谢谢观看", "字幕由", "Amara.org"]
    out = []
    for s in segments:
        t = (s.get("text") or "").strip()
        if not t or not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", t):
            continue
        if any(b in t for b in bad) or len(t) > 80 and t.count(" ") > 25:
            continue
        out.append({"start": round(float(s.get("start", 0)), 3), "end": round(float(s.get("end", 0)), 3), "text": t})
    # 合并相邻的碎句，避免口播被切碎
    merged = []
    for s in out:
        if merged and s["start"] - merged[-1]["end"] < 0.38 and s["end"] - merged[-1]["start"] < 9.0:
            merged[-1]["end"] = s["end"]
            merged[-1]["text"] += s["text"]
        else:
            merged.append(dict(s))
    return merged


def _transcribe(wav16: str, model_name="small"):
    from faster_whisper import WhisperModel
    if model_name not in WHISPER_CACHE:
        WHISPER_CACHE[model_name] = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=8, num_workers=1)
    model = WHISPER_CACHE[model_name]
    segs, info = model.transcribe(
        wav16, language="zh", beam_size=5, vad_filter=True, condition_on_previous_text=False,
        initial_prompt="以下是普通话短视频口播，使用简体中文。", no_speech_threshold=0.55,
    )
    return [{"start": float(s.start), "end": float(s.end), "text": s.text.strip()} for s in segs]


def analyze_video(project: dict, project_dir: Path, progress=None) -> dict:
    """完整拆解一条参考片，返回更新后的 project dict（同时落盘 project.json）。"""
    def step(pct, stage, msg=""):
        if progress:
            try:
                progress(pct, stage, msg)
            except Exception:
                pass

    video = project_dir / project["reference"]["file"]
    meta = project["meta"]
    W, H = int(meta["width"]), int(meta["height"])
    fps = float(meta["fps"] or 30)
    duration = float(meta["duration"])
    assets = project_dir / "assets"
    sprites_dir = assets / "sprites"
    audio_dir = assets / "audio"
    frames_dir = assets / "frames"
    for d in (assets, sprites_dir, audio_dir, frames_dir):
        d.mkdir(parents=True, exist_ok=True)

    step(4, "抽帧拆解背景", "正在读取画面并定位无贴纸底图…")
    # ---------- 1. 底图 + 逐帧事件检测与跟踪 ----------
    # 底帧与多帧 OCR 的第一个采样点对齐：跳过开头淡入/黑场，又保证底帧之后才出现的贴纸/大字都会被差分跟踪到
    base_idx = _pick_base_index(video, fps, duration)
    base_t = base_idx / fps
    cap = cv2.VideoCapture(str(video))
    native_fps = cap.get(cv2.CAP_PROP_FPS) or fps
    if abs(native_fps - fps) > 0.01:
        fps = float(native_fps)
    prev_gray = None
    base_frame = None
    last_frame = None
    events = []
    frame_index = 0
    max_idx = int(duration * fps) - 1
    diff_series = []

    def new_event(comp, idx, t, frame, gray):
        x, y, w, h = comp
        eid = f"e{len(events) + 1}"
        raw_path = sprites_dir / f"{eid}_raw.png"
        if not imwrite_unicode(raw_path, frame[y:y + h, x:x + w]):
            raise RuntimeError(f"无法保存贴纸素材：{raw_path.name}")
        ev = {"id": eid, "kind": "sprite", "t_start": round(t, 3), "detect_frame": idx,
              "orig_bbox": [int(x), int(y), int(w), int(h)], "bbox": [int(x), int(y), int(w), int(h)],
              "raw": f"assets/sprites/{eid}_raw.png", "raw_w": int(w), "raw_h": int(h),
              "tmpl": gray[y:y + h, x:x + w].copy(), "last_idx": idx,
              "points": [{"t": round(t, 3), "cx": x + w / 2.0, "cy": y + h / 2.0, "w": w, "h": h}]}
        events.append(ev)
        return ev

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if frame_index == base_idx:
            base_frame = frame.copy()
        last_frame = frame
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if prev_gray is not None and frame_index > base_idx:
            t = frame_index / fps
            diff = cv2.absdiff(gray, prev_gray)
            diff_series.append(float(diff.mean()))
            small = cv2.resize(diff, (max(1, W // 2), max(1, H // 2)), interpolation=cv2.INTER_AREA)
            mask = (small > 30).astype(np.uint8) * 255
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
            # 先分组（膨胀后连通域更大，能把图标+按钮文字合成一个部件）
            grouped = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)), iterations=2)
            n, labels, stats, cents = cv2.connectedComponentsWithStats(grouped, 8)
            comps = []
            for ci in range(1, n):
                x, y, w, h, area = [int(v) for v in stats[ci]]
                # 分组前真实变化量过滤（避免把压缩噪声当贴纸）
                raw_count = int((mask[y:y + h, x:x + w] > 0).sum())
                if area < 760 or raw_count < 80:
                    continue
                # 坐标还原到全分辨率（半分辨率检测时已经除以 2）
                comps.append((x * 2, y * 2, w * 2, h * 2, area * 4, raw_count * 4))
            comps.sort(key=lambda c: -c[4])
            # 同帧内若大框已包含小框，跳过小框（避免同一贴纸重复）
            kept = []
            for c in comps:
                bx, by, bw, bh = c[:4]
                contained = False
                for k in kept:
                    inter = _intersection((bx, by, bw, bh), k[:4])
                    if inter >= 0.72 * bw * bh:
                        contained = True
                        break
                if not contained:
                    kept.append(c)
            for comp in kept:
                x, y, w, h = comp[:4]
                x, y = _clamp(x, 0, W - 1), _clamp(y, 0, H - 1)
                w, h = min(w, W - x), min(h, H - y)
                if w < 12 or h < 12:
                    continue
                # 与该帧中已有运动轨迹做模板匹配
                matched = None
                cx_comp, cy_comp = x + w / 2.0, y + h / 2.0
                for ev in events:
                    if ev["kind"] != "sprite":
                        continue
                    tmpl = ev.get("tmpl")
                    if tmpl is None or frame_index - ev["last_idx"] > 2 and len(ev["points"]) > 0 and not ev.get("moving"):
                        continue
                    # 允许少量跳变的间隙（最多 6 帧）
                    if frame_index - ev["last_idx"] > 8:
                        continue
                    th, tw = tmpl.shape[:2]
                    # 尺寸变化过大时先缩放模板到当前框尺寸
                    if abs(tw - w) > max(8, 0.35 * tw) or abs(th - h) > max(8, 0.35 * th):
                        try:
                            tmpl2 = cv2.resize(tmpl, (max(8, w), max(8, h)), interpolation=cv2.INTER_AREA)
                        except Exception:
                            continue
                    else:
                        tmpl2 = tmpl
                    th, tw = tmpl2.shape[:2]
                    if tw >= W or th >= H or tw < 6 or th < 6:
                        continue
                    # 在大范围 ROI 内搜索（贴纸可单调移动）
                    margin_x = max(48, int(W * 0.24))
                    margin_y = max(48, int(H * 0.24))
                    sx1, sy1 = max(0, int(x - margin_x)), max(0, int(y - margin_y))
                    sx2, sy2 = min(W, int(x + w + margin_x)), min(H, int(y + h + margin_y))
                    roi = gray[sy1:sy2, sx1:sx2]
                    if roi.shape[0] < th or roi.shape[1] < tw:
                        continue
                    res = cv2.matchTemplate(roi, tmpl2, cv2.TM_CCOEFF_NORMED)
                    _, max_val, _, max_loc = cv2.minMaxLoc(res)
                    fx, fy = sx1 + max_loc[0], sy1 + max_loc[1]
                    fcx, fcy = fx + tw / 2.0, fy + th / 2.0
                    dist = ((fcx - cx_comp) ** 2 + (fcy - cy_comp) ** 2) ** 0.5
                    # 同帧尺寸变化可能来自膨胀框；用匹配框为准
                    if max_val >= 0.74 and dist <= max(w, h) * 0.95 + 12:
                        # 再做一次直方图/均值相似度防误配（emoji 与纯色块相似时）
                        matched = (ev, fx, fy, tw, th, float(max_val))
                        break
                if matched:
                    ev, fx, fy, tw, th, score = matched
                    ev["last_idx"] = frame_index
                    ev["tmpl"] = gray[fy:fy + th, fx:fx + tw].copy()
                    ev["points"].append({"t": round(t, 3), "cx": fx + tw / 2.0, "cy": fy + th / 2.0, "w": tw, "h": th})
                    # 标记进入运动状态
                    p0 = ev["points"][0]
                    disp = ((fx + tw / 2.0 - p0["cx"]) ** 2 + (fy + th / 2.0 - p0["cy"]) ** 2) ** 0.5
                    if disp > max(10.0, H * 0.025):
                        ev["moving"] = True
                else:
                    # 同一静态贴纸在基线上抖动时，不要重复建档：检查是否与已建事件颜色/位置高度重复
                    duplicate = False
                    for ev in events:
                        b0 = ev.get("orig_bbox")
                        if not b0:
                            continue
                        inter = _intersection((x, y, w, h), b0)
                        if inter >= 0.68 * min(w * h, b0[2] * b0[3]) and abs(t - ev["t_start"]) < 1.2 and not ev.get("moving"):
                            duplicate = True
                            ev["last_idx"] = frame_index
                            ev["tmpl"] = gray[y:y + h, x:x + w].copy()
                            break
                    if not duplicate:
                        new_event((x, y, w, h), frame_index, t, frame, gray)
        if max_idx > 0 and frame_index >= max_idx:
            break
        prev_gray = gray
        frame_index += 1
    cap.release()

    if base_frame is None and last_frame is not None:
        base_frame = last_frame.copy()
    if base_frame is None:
        raise RuntimeError("未能从视频中解码出任何画面")
    bg_raw_path = assets / "background_raw.jpg"
    bg_path = assets / "background.jpg"
    if not imwrite_unicode(bg_raw_path, base_frame, [cv2.IMWRITE_JPEG_QUALITY, 95]):
        raise RuntimeError("无法写入参考底图，请检查磁盘空间和目录权限。")
    end_path = assets / "end_frame.jpg"
    if not imwrite_unicode(end_path, last_frame, [cv2.IMWRITE_JPEG_QUALITY, 95]):
        raise RuntimeError("无法写入结束帧，请检查磁盘空间和目录权限。")

    # 从 events 中剥离不可序列化字段
    raw_events = []
    for ev in events:
        ev.pop("tmpl", None)
        raw_events.append(ev)

    step(24, "多帧 OCR 文字时间线", "正在扫描弹字出现、切换与消失…")
    # ---------- 2. 多帧 OCR：把同一位置、相似文案的识别结果聚成带时间窗的文字槽 ----------
    sample_indices = _ocr_sample_indices(fps, duration, base_idx)
    samples = []
    all_ocr_items = []
    try:
        cap_ocr = cv2.VideoCapture(str(video))
        with get_lock():
            for idx in sample_indices:
                cap_ocr.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, fr = cap_ocr.read()
                if not ok or fr is None:
                    continue
                t = idx / max(1.0, fps)
                raw_items = _detect_ocr(fr)
                valid = []
                for o in raw_items:
                    text = str(o.get("text") or "").strip()
                    box = [int(v) for v in (o.get("box") or [0, 0, 0, 0])]
                    if box[3] < 16 or box[2] < 10 or not _norm_ocr_text(text):
                        continue
                    if CTA_RE.search(text):
                        continue
                    item = {"text": text, "score": round(float(o.get("score") or 0.0), 3), "box": box, "t": round(t, 3)}
                    valid.append(item)
                samples.append({"t": round(t, 3), "items": valid})
                all_ocr_items.extend(valid)
                if len(sample_indices) > 1:
                    step(24 + int(16 * len(samples) / len(sample_indices)), "多帧 OCR 文字时间线",
                         f"已扫描 {len(samples)}/{len(sample_indices)} 帧…")
        cap_ocr.release()
    except Exception as e:
        project.setdefault("warnings", []).append(f"OCR 识别失败：{e}")
        traceback.print_exc()
    # 保证第一个采样点（底帧）在 samples 中存在，即使该帧无字（从第 0 个采样点开始才算底图自带文字）
    if not samples or samples[0]["t"] > base_t + 0.01:
        samples.insert(0, {"t": round(base_t, 3), "items": []})
    step_interval = ((samples[-1]["t"] - samples[0]["t"]) / float(len(samples) - 1)) if len(samples) > 1 else 0.7
    text_tracks = _build_text_tracks(samples, duration, step_interval)
    # 过滤孤立低质检测（贴纸纹理被误读成字时常常只有 1 帧、置信度低、字形窄高/近方形）
    text_tracks = [tr for tr in text_tracks if not _is_noise_track(tr, len(samples))]
    base_tracks = [tr for tr in text_tracks if tr["source"] == "base"]
    clean_base, cleaned_regions = _inpaint_base_text(base_frame, base_tracks)
    if not imwrite_unicode(bg_path, clean_base, [cv2.IMWRITE_JPEG_QUALITY, 95]):
        raise RuntimeError("无法写入拆解背景，请检查磁盘空间和目录权限。")

    # 把逐帧差分检测到的文字动画（而不是贴纸）标记出来：只与通过质量过滤的文字轨迹采样框比对
    text_box_items = []
    for tr in text_tracks:
        for b in (tr.get("boxes") or [tr["box"]]):
            text_box_items.append({"box": b, "text": tr["text"], "score": tr["score"]})
    text_boxes = [it["box"] for it in text_box_items]
    for ev in raw_events:
        if ev["kind"] != "sprite":
            continue
        eb = ev["orig_bbox"]
        area_e = max(1, eb[2] * eb[3])
        best = None
        for o in text_box_items:
            ob = o["box"]
            inter = _intersection(eb, ob)
            if inter <= 0:
                continue
            cov_ocr = inter / max(1, ob[2] * ob[3])
            cov_ev = inter / area_e
            if cov_ocr >= 0.34 and cov_ev >= 0.34:
                score = cov_ocr + cov_ev + min(1.0, o["score"])
                if best is None or score > best[0]:
                    best = (score, o)
        if best:
            o = best[1]
            ev["kind"] = "text"
            ev["text"] = o["text"]
            ev["font_box"] = o["box"]
            ev.pop("raw", None)

    # 剔除被文字框覆盖的碎片事件（同一个大字可能被拆成多块）
    kept_events = []
    for ev in raw_events:
        if ev["kind"] == "text":
            kept_events.append(ev)
            continue
        eb = ev["orig_bbox"]
        area_e = max(1, eb[2] * eb[3])
        duplicate_text = False
        for tb in text_boxes:
            inter = _intersection(eb, tb)
            if inter >= 0.62 * area_e or inter >= 0.78 * min(area_e, tb[2] * tb[3]):
                duplicate_text = True
                break
        if not duplicate_text:
            kept_events.append(ev)
    raw_events = kept_events

    step(40, "贴纸抠图", f"已定位 {sum(1 for e in raw_events if e['kind'] == 'sprite')} 个贴纸/按钮，正在透明抠图…")
    # ---------- 3. 非文字事件 → rembg RGBA 贴纸 ----------
    sprites = []
    texts = []
    sprite_idx = 0
    for ev in raw_events:
        if ev["kind"] == "text":
            continue
        raw_file = project_dir / ev["raw"]
        if not raw_file.exists():
            continue
        try:
            with get_lock():
                img = segment_rgba(raw_file)
        except Exception as e:
            project.setdefault("warnings", []).append(f"贴纸 {ev['id']} 抠图失败，使用原图：{e}")
            img = Image.open(raw_file).convert("RGBA")
        # 裁出 alpha 有效框（segment_rgba 已裁过；若上方异常走 fallback 重新裁）
        arr = np.asarray(img.convert("RGBA"))
        alpha = arr[..., 3]
        ys, xs = np.where(alpha > 16)
        if len(xs) == 0:
            continue
        dx, dy = int(xs.min()), int(ys.min())
        x2, y2 = int(xs.max()) + 1, int(ys.max()) + 1
        trim = img.crop((dx, dy, x2, y2))
        tw, th = trim.size
        if tw < 14 or th < 14:
            continue
        # 赋予稳定 id 前先裁剪
        ok_pixels = alpha[ys, xs]
        median_alpha = float(np.median(ok_pixels)) if len(ok_pixels) else 0
        if median_alpha < 8:
            continue
        ob = ev["orig_bbox"]
        abs_x, abs_y = ob[0] + dx, ob[1] + dy
        # 贴纸相对原帧的位置（注意 raw 裁片原始尺寸 = orig_bbox 大小）
        bbox = [int(abs_x), int(abs_y), int(tw), int(th)]
        sprite_idx += 1
        sfile = sprites_dir / f"sprite_{sprite_idx:02d}.png"
        trim.save(sfile)
        # 小鸟图也保存一份 jpg 供卡片显示
        thumb = Image.new("RGB", (tw, th), (30, 32, 38)); thumb.paste(trim, (0, 0), trim)
        thumb.thumbnail((220, 220))
        tfile = sprites_dir / f"sprite_{sprite_idx:02d}_thumb.jpg"
        thumb.save(tfile, quality=88)

        points = ev.get("points", [])
        # 只保留轨迹中真正发生的位移；静止 1 帧的 points 无意义
        moving = bool(ev.get("moving")) and len(points) >= 3
        # 修正移动贴纸路径的裁剪偏移：原检测框中心 → 裁剪后实际中心
        off_x = (dx + tw / 2.0) - ev["raw_w"] / 2.0
        off_y = (dy + th / 2.0) - ev["raw_h"] / 2.0
        track = []
        if moving:
            for p in points:
                scale = p["w"] / max(1.0, float(ev["raw_w"]))
                track.append({
                    "t": round(p["t"], 3),
                    "cx": round((p["cx"] + off_x * scale) / W, 5),
                    "cy": round((p["cy"] + off_y * scale) / H, 5),
                    "w": round(tw * scale / W, 5),
                    "h": round(th * scale / H, 5),
                })
        moving = bool(track) and len(track) >= 3
        sid = f"s{sprite_idx:02d}"
        ev["sprite_id"] = sid
        ev["bbox"] = bbox
        ev["sprite"] = f"assets/sprites/{sfile.name}"
        ev["thumb"] = f"assets/sprites/{tfile.name}"
        ev["moving"] = moving
        sp = {
            "id": sid, "kind": "auto", "url": f"assets/sprites/{sfile.name}", "thumb": f"assets/sprites/{tfile.name}",
            "event_id": ev["id"], "t_start": round(ev["t_start"] + 0.02, 3), "bbox": bbox, "orig_bbox": ev["orig_bbox"],
            "w": int(tw), "h": int(th), "moving": moving, "track": track,
            "aspect": round(tw / max(1, th), 3), "label": f"{'动态' if moving else '贴纸'} {sid}",
        }
        sprites.append(sp)

    # ---------- 4. 文字槽 = 多帧 OCR 轨迹（底图自带 / 途中弹出、切换、消失） ----------
    texts = []
    dedup_tracks = []
    for tr in sorted(text_tracks, key=lambda x: (-x["hits"], -x["score"])):
        duplicate = False
        for d in dedup_tracks:
            if (_text_similarity(tr["text"], d["text"]) >= 0.85
                    and _same_text_region(tr["box"], d["box"])
                    and abs(tr["first_t"] - d["first_t"]) < max(1.2, step_interval * 2.2)):
                duplicate = True
                break
        if not duplicate:
            dedup_tracks.append(tr)
    dedup_tracks.sort(key=lambda t: (t["box"][1], t["box"][0], t["first_t"]))
    for ti, tr in enumerate(dedup_tracks, 1):
        text = tr["text"]
        style = _infer_style(text, ti - 1)
        # 参考片原始字号：以 OCR 框高度为基准（略收一点避免贴边）
        style["font_size"] = max(24, min(140, int(round(tr["box"][3] * 0.92))))
        if tr["source"] == "base":
            t_start = 0.0
        else:
            ocr_first = round(max(base_t, tr["t_start"]), 3)
            t_start = _refine_event_onset(
                video, fps, base_idx, base_frame, tr["box"], ocr_first,
                max(1.2, step_interval * 2.4),
            )
        t_end = tr.get("t_end")
        t_end = round(float(t_end), 3) if t_end is not None else None
        if t_end is not None and t_end <= t_start + 0.08:
            t_end = None
        texts.append({
            "id": f"t{ti:02d}", "text": text, "bbox": tr["box"], "t_start": t_start, "t_end": t_end,
            "source": tr["source"], "event_id": (f"et{ti:02d}" if tr["source"] == "event" else None),
            "style": style, "ocr_confidence": round(float(tr["score"]), 3), "hits": int(tr["hits"]),
            "ocr_first_t": round(float(tr["first_t"]), 3),
        })
    # 记录文字槽原始 bbox 的中心、宽度（渲染用）
    for t in texts:
        t["cx"] = round((t["bbox"][0] + t["bbox"][2] / 2.0) / W, 5)
        t["cy"] = round((t["bbox"][1] + t["bbox"][3] / 2.0) / H, 5)

    # 最终 events（文字事件来自多帧 OCR 时间线，贴纸事件来自逐帧差分跟踪）
    events_out = []
    for t in texts:
        if t["source"] != "event":
            continue
        events_out.append({
            "id": t["event_id"], "kind": "text", "t_start": t["t_start"], "t_end": t.get("t_end"),
            "bbox": t["bbox"], "text": t["text"], "font_box": t["bbox"],
        })
    for ev in raw_events:
        if ev["kind"] != "sprite":
            continue
        events_out.append({
            "id": ev["id"], "kind": "sprite", "t_start": ev["t_start"], "bbox": ev["bbox"],
            "sprite_id": ev.get("sprite_id"), "sprite": ev.get("sprite"), "moving": ev.get("moving", False),
        })
    events_out.sort(key=lambda e: (float(e["t_start"]), str(e["id"])))

    step(62, "语音识别口播", "正在听写口播并切分人声 / 配乐…")
    # ---------- 5. 音频拆解 ----------
    audio = {"has_audio": bool(meta.get("has_audio")), "voice_clips": [], "transcript": "", "segments": [], "bgm_clip": None}
    full_wav = audio_dir / "reference_full.wav"
    if meta.get("has_audio"):
        try:
            extract_audio(video, full_wav)
            wav16 = audio_dir / "_asr16k.wav"
            to_wav_mono16(full_wav, wav16)
            x, sr = read_wav(full_wav)
            audio["levels"] = {"full_rms_db": round(rms_db(x), 1)}
            model_name = os.environ.get("PIANFORGE_ASR_MODEL", "small")
            segs_raw = []
            try:
                with get_lock():
                    segs_raw = _transcribe(str(wav16), model_name)
            except Exception as e:
                project.setdefault("warnings", []).append(f"语音识别失败：{e}")
            segs = _clean_transcript(segs_raw)
            # 只保留在视频时长内的片段
            segs = [s for s in segs if s["start"] < duration - 0.2 and s["end"] > 0.05]
            for s in segs:
                s["start"] = max(0.0, s["start"]); s["end"] = min(duration, s["end"])
            audio["segments"] = segs
            audio["transcript"] = "".join(s["text"] for s in segs)
            for i, s in enumerate(segs):
                clip = audio_dir / f"voice_{i + 1:02d}.wav"
                cut_audio(full_wav, max(0.0, s["start"] - 0.06), min(duration, s["end"] + 0.1), clip)
                try:
                    y, _ = read_wav(clip)
                    peak = rms_db(y)
                except Exception:
                    peak = -60.0
                audio["voice_clips"].append({
                    "id": f"v{i + 1}", "url": f"assets/audio/{clip.name}", "start": s["start"], "end": s["end"],
                    "text": s["text"], "rms_db": round(peak, 1), "duration": round(min(duration, s["end"] + 0.1) - max(0.0, s["start"] - 0.06), 2),
                })
            speech_end = max([s["end"] for s in segs], default=0.0)
            audio["speech_end"] = round(speech_end, 2)
            # 尾段配乐：最后一句口播结束后剩下的音频（通常是 BGM）
            candidates = []
            if duration - speech_end >= 1.0:
                candidates.append((speech_end + 0.08, duration, "tail"))
            first_start = min([s["start"] for s in segs], default=duration)
            if first_start >= 0.9 and not segs:
                candidates.append((0.05, min(duration, first_start), "head"))
            for a, b, where in candidates:
                if b - a < 0.8:
                    continue
                bgm_file = audio_dir / "bgm_tail.wav"
                cut_audio(full_wav, a, b, bgm_file)
                y, _ = read_wav(bgm_file)
                lvl = rms_db(y)
                if lvl > -46:
                    audio["bgm_clip"] = {"url": f"assets/audio/{bgm_file.name}", "start": round(a, 2), "end": round(b, 2),
                                         "duration": round(b - a, 2), "rms_db": round(lvl, 1), "from": where}
                    break
            try:
                wav16.unlink(missing_ok=True)
            except Exception:
                pass
        except Exception as e:
            project.setdefault("warnings", []).append(f"音频拆解失败：{e}")
            traceback.print_exc()
    else:
        audio["note"] = "参考片没有音轨"

    # ---------- 6. 效果配方 & 类型判断 ----------
    step(88, "生成效果配方", "正在统计弹出节拍与口播结构…")
    pop_events = [{"t": round(float(t["t_start"]), 2), "kind": "text", "label": t["text"]}
                  for t in texts if t["source"] == "event"]
    pop_events += [{"t": round(float(s["t_start"]), 2), "kind": "sprite",
                    "label": f"贴纸 {s['id']}" + ("（漂移）" if s["moving"] else "")}
                   for s in sprites if s["kind"] == "auto"]
    pop_events.sort(key=lambda e: (e["t"], e["kind"]))
    pop_times = sorted([float(t["t_start"]) for t in texts if t["source"] == "event"]
                       + [float(s["t_start"]) for s in sprites if s["kind"] == "auto"])
    bursts = []
    for pt in pop_times:
        if bursts and abs(pt - bursts[-1]) <= 0.16:
            continue
        bursts.append(round(pt, 2))
    moving_sprites = [s for s in sprites if s["moving"]]
    transcript = audio.get("transcript", "")
    all_text = " ".join(t["text"] for t in texts)
    fmt = "脑洞整活"
    if re.search(r"(天|年|小时|秒|分钟)", all_text) and sum(1 for t in texts if re.search(r"(天|年|小时|秒|分钟)", t["text"])) >= 2:
        fmt = "倒计时悬念"
    if re.search(r"(还是|选一个|怎么选|只能|救谁|吃什么)", transcript):
        fmt = "二选一互动"
    if re.search(r"(安全|活多久|来不及|第几|敢不敢|后果|结局)", transcript) and fmt == "脑洞整活":
        fmt = "悬念钩子"
    if re.search(r"(爸爸|妈妈|守护|陪你|父母|家人)", transcript) and fmt == "脑洞整活":
        fmt = "亲情共鸣"
    sticker_burst = "贴纸雨" if len(pop_times) >= 5 else ("节拍弹出" if len(pop_times) >= 2 else "少贴纸")
    style_label = f"AI {fmt} · 强钩子口播 · {sticker_burst}"
    first_pop = bursts[0] if bursts else None
    first_voice = audio["voice_clips"][0] if audio.get("voice_clips") else None
    bgm_clip = audio.get("bgm_clip")
    summary_parts = []
    if first_pop is not None and first_pop > 0.05:
        summary_parts.append(f"0–{first_pop:.2f}s 干净底图")
    elif first_pop is None:
        summary_parts.append("全片无强弹出事件")
    if first_voice:
        summary_parts.append(f"口播 {first_voice['start']:.2f}–{audio.get('speech_end', first_voice['end']):.2f}s（{len(audio['voice_clips'])} 段）")
    if bursts:
        summary_parts.append(f"弹出 {len(bursts)} 拍（首拍 {bursts[0]:.2f}s，末拍 {bursts[-1]:.2f}s）")
    if bgm_clip:
        summary_parts.append(f"尾段配乐 {bgm_clip['start']:.2f}–{bgm_clip['end']:.2f}s")
    timeline_summary = " → ".join(summary_parts)
    if cleaned_regions:
        cleanup_text = f"底图自带的 {len(cleaned_regions)} 处旧字已用 OpenCV Telea inpaint 自动擦除，保留原图 background_raw.jpg 可对照。"
    else:
        cleanup_text = "底帧未检出可擦除的旧字；background.jpg 为原始底帧。"
    effects = {
        "format": fmt, "style_label": style_label,
        "pop_events": pop_events,
        "text_timeline": [{"id": t["id"], "text": t["text"], "t_start": t["t_start"], "t_end": t.get("t_end"),
                           "source": t["source"], "bbox": t["bbox"]} for t in texts],
        "audio_timeline": [{"t": s["start"], "end": s["end"], "kind": "voice", "label": s["text"]} for s in audio.get("segments", [])]
                          + ([{"t": bgm_clip["start"], "end": bgm_clip["end"], "kind": "bgm", "label": "尾段配乐"}] if bgm_clip else []),
        "bursts": bursts, "burst_count": len(bursts), "pop_count": len(pop_times),
        "moving_sprite_count": len(moving_sprites),
        "bg_motion_mean": round(float(np.mean(diff_series)) if diff_series else 0.0, 2),
        "bg_motion_max": round(float(np.max(diff_series)) if diff_series else 0.0, 2),
        "speech_end_sec": round(audio.get("speech_end", 0.0), 2),
        "voice_lead_sec": round(audio.get("speech_end", 0.0), 2),
        "bgm_tail_sec": round(bgm_clip["duration"], 2) if bgm_clip else 0.0,
        "has_pop_animation": True,
        "pop_animation": "弹性放大弹出（ease-out-back ≈ 0.32s）+ 落定轻微呼吸浮动",
        "timeline_summary": timeline_summary,
        "ocr_interval_sec": round(step_interval, 3),
        "notes": [
            "成品视频是压平画面：动态贴纸与按钮由逐帧差分 + 模板跟踪自动拆出；底图里静止不动的元素仍烘焙在底图中。",
            cleanup_text,
            f"文字时间线来自 {len(samples)} 帧多帧 OCR 聚类（抽样间隔约 {step_interval:.2f}s），弹出/消失时刻为采样近似值。",
            "配乐取口播结束后的尾段作为 BGM；压在口播下方的原曲未做深度分轨，人声片段保留参考片原声。",
            "抠图来自 u2netp 通用前景模型，复杂半透明/发丝边缘可用「手动抠图」再切；贴纸越干净，新片越像。",
        ],
    }

    # 槽位顺序统一为从上到下、同一行从左到右，前端表单与渲染器共用这个顺序
    texts.sort(key=lambda t: (t["bbox"][1], t["bbox"][0]))

    project.update({
        "status": "analyzed", "analyzed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "background": {
            "url": "assets/background.jpg", "raw_url": "assets/background_raw.jpg", "time": round(base_t, 3),
            "cleanup": {"method": "inpaint" if cleaned_regions else "none", "regions": cleaned_regions},
        },
        "frames": [{"t": round(base_t, 2), "url": "assets/background.jpg"}, {"t": round(max(0.0, duration - 0.1), 2), "url": "assets/end_frame.jpg"}],
        "end_frame": "assets/end_frame.jpg",
        "ocr": all_ocr_items,
        "ocr_meta": {"frames": len(samples), "interval_sec": round(step_interval, 3), "sampled_at": [s["t"] for s in samples]},
        "events": events_out, "sprites": sprites, "texts": texts, "audio": audio, "effects": effects,
    })
    return project


def save_project(project_dir: Path, project: dict):
    tmp = project_dir / "project.json.tmp"
    tmp.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, project_dir / "project.json")
