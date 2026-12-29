"""片炉 PianForge · 重排渲染引擎

把「参考片配方」重组成一条新片：
  新口播(TTS/上传) + 新大字标签 + 可选新背景(图/视频) + 复用提取的贴纸(弹出/漂移) + 配乐 + 合成音效
逐帧用 PIL 合成，经管道喂给 ffmpeg 编码 H.264 + AAC。
"""
from __future__ import annotations

import json
import math
import os
import random
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import FFMPEG, fit_cover_pil, probe, read_wav, save_frame, to_wav44, write_wav, rms_db
from .tts import generate_sfx, make_voice_wav, wav_duration

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf", r"C:\Windows\Fonts\simsun.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "/System/Library/Fonts/PingFang.ttc",
]
_FONT_PATH = None


def font_path():
    global _FONT_PATH
    if _FONT_PATH is None:
        for p in FONT_CANDIDATES:
            if os.path.exists(p):
                _FONT_PATH = p
                break
    return _FONT_PATH


def get_font(size):
    path = font_path()
    if not path:
        raise RuntimeError("未找到中文字体，请安装微软雅黑/思源黑体")
    return ImageFont.truetype(path, size)


def ease_out_back(p: float, overshoot: float = 1.55) -> float:
    p = max(0.0, min(1.0, p))
    p1 = p - 1.0
    return 1.0 + (overshoot + 1.0) * p1 ** 3 + overshoot * p1 ** 2


def pop_state(e: float, dur: float = 0.34):
    """返回 (scale, opacity)。e = t - t_start。"""
    if e < 0:
        return 0.0, 0.0
    if e < dur:
        p = e / dur
        return max(0.001, ease_out_back(p)), min(1.0, 0.15 + p * 2.6)
    return 1.0, 1.0


def pick_poster_time(dur: float, text_elems: list[dict], sprite_elems: list[dict], settle: float = 0.24) -> float:
    """为预览封面挑选信息量最大的时刻。

    文字（权重 3）和贴纸（权重 1）各有自己的弹出/消失窗口；先找同时在场的元素
    最多的时刻，再在并列时取离全片 45% 位置最近的时刻。候选点落在各元素完全
    弹出的位置（弹出后 settle 秒），避开开场空底图 / 弹出中间态。
    """
    dur = max(0.1, float(dur))
    intervals: list[tuple[float, float, float]] = []
    for te in text_elems or []:
        t = max(0.0, float(te.get("t", 0.0)))
        raw_end = te.get("t_end")
        end = dur if raw_end is None else min(dur, float(raw_end))
        if end - t >= 0.04:
            intervals.append((t, end, 3.0))
    for se in sprite_elems or []:
        t = max(0.0, float(se.get("t", 0.0)))
        if dur - t >= 0.04:
            intervals.append((t, dur, 1.0))
    if not intervals:
        return round(min(2.2, max(0.2, dur * 0.38)), 3)
    target = dur * 0.45
    candidates = {max(0.0, min(dur - 0.03, target))}
    for s, e, _w in intervals:
        settled = min(max(s, e - 0.04), s + settle)
        candidates.add(max(0.0, min(dur - 0.03, settled)))
        candidates.add(max(0.0, min(dur - 0.03, (settled + e) * 0.5)))

    def score(t: float) -> float:
        return sum(w for s, e, w in intervals if s - 1e-6 <= t <= e + 1e-6)

    best = max(candidates, key=lambda t: (round(score(t), 4), -abs(t - target), -t))
    return round(best, 3)


def paste_rgba(canvas: Image.Image, im: Image.Image, cx: float, cy: float, opacity: float = 1.0):
    if im.width <= 0 or im.height <= 0:
        return
    if opacity < 0.995:
        im = im.copy()
        a = im.getchannel("A").point(lambda v: int(v * opacity))
        im.putalpha(a)
    left = int(round(cx - im.width / 2.0))
    top = int(round(cy - im.height / 2.0))
    sx = max(0, -left); sy = max(0, -top)
    dx = max(0, left); dy = max(0, top)
    w = min(im.width - sx, canvas.width - dx)
    h = min(im.height - sy, canvas.height - dy)
    if w <= 0 or h <= 0:
        return
    canvas.alpha_composite(im.crop((sx, sy, sx + w, sy + h)), dest=(dx, dy))


def _text_image(text, font_size, fill, stroke, sw):
    font = get_font(font_size)
    dummy = Image.new("RGBA", (8, 8))
    d = ImageDraw.Draw(dummy)
    bbox = d.textbbox((0, 0), text, font=font, stroke_width=sw)
    pad = 16
    w = bbox[2] - bbox[0] + pad * 2
    h = bbox[3] - bbox[1] + pad * 2
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    # 柔和底影增加可读性
    dr.text((pad - bbox[0] + 2, pad - bbox[1] + 4), text, font=font, fill=(0, 0, 0, 90), stroke_width=sw, stroke_fill=(0, 0, 0, 70))
    dr.text((pad - bbox[0], pad - bbox[1]), text, font=font, fill=fill, stroke_width=sw, stroke_fill=stroke)
    return img


def _font_size_for(text, W, H):
    n = max(len(text), 3)
    return int(max(24, min(W * 0.155, W * 0.88 / n, H * 0.15)))


def _fit_scale(im, max_w, max_h):
    s = min(1.0, max_w / max(1, im.width), max_h / max(1, im.height))
    if s >= 0.999:
        return im
    return im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)


def _prepare_voice(project, project_dir, spec, out_id, dur, progress):
    """返回 (voice_wav_path or None, voice_dur, voice_delay)。"""
    voice_cfg = spec.get("voice") or {}
    provider = voice_cfg.get("provider", "edge")
    text = (spec.get("hook_text") or "").strip()
    voice_delay = 0.24
    user_dir = project_dir / "user"
    user_dir.mkdir(exist_ok=True)
    voice_wav = None
    if provider == "upload":
        vp = spec.get("_voice_path")
        if vp and Path(vp).exists():
            voice_wav = user_dir / f"voice_upload_{out_id}.wav"
            to_wav44(vp, voice_wav)
        else:
            raise RuntimeError("选择了上传配音，但没有收到音频文件")
    elif provider == "edge" and text:
        if progress:
            progress(10, "合成新口播", f"Edge TTS 正在配音（{voice_cfg.get('voice', 'zh-CN-XiaoxiaoNeural')}）…")
        voice_wav = user_dir / f"voice_tts_{out_id}.wav"
        make_voice_wav(text, voice_cfg.get("voice", "zh-CN-XiaoxiaoNeural"), voice_wav,
                       voice_cfg.get("rate", "+8%"), voice_cfg.get("pitch", "+0Hz"), work_dir=user_dir)
    voice_dur = 0.0
    if voice_wav and voice_wav.exists():
        voice_dur = wav_duration(voice_wav)
        if voice_dur < 0.1:
            raise RuntimeError("配音文件为空或过短，无法合成")
        # 口播太长时自动延长成片，至少留 0.9s 的配乐/收尾
        if voice_dur + voice_delay + 0.9 > dur:
            dur = min(80.0, voice_dur + voice_delay + 1.2)
    return voice_wav, voice_dur, voice_delay, dur


def render_video(project: dict, project_dir: Path, spec: dict, out_id: str, progress=None) -> dict:
    def step(pct, stage, msg=""):
        if progress:
            try:
                progress(pct, stage, msg)
            except Exception:
                pass

    project_dir = Path(project_dir)
    meta = project["meta"]
    refW, refH = int(meta["width"]), int(meta["height"])
    W, H = refW, refH
    fps = 30.0
    ref_dur = float(meta["duration"])
    dur = float(spec.get("duration") or ref_dur)
    dur = max(1.0, min(80.0, dur))
    seed = spec.get("seed")
    try:
        seed = int(seed) if seed not in (None, "") else int(time.time() * 1000) % 100000
    except Exception:
        seed = 12345
    rng = random.Random(seed)
    scale_canvas = W / float(refW)
    out_dir = project_dir / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    user_dir = project_dir / "user"
    user_dir.mkdir(parents=True, exist_ok=True)

    # ---------- 1. 背景 ----------
    step(4, "准备新片底图", "正在载入背景素材…")
    bg_cfg = spec.get("background") or {}
    bg_path = None
    if bg_cfg.get("kind") in ("asset", "upload") and spec.get("_bg_path"):
        bg_path = Path(spec["_bg_path"])
    if bg_path is None or not bg_path.exists():
        bg_path = project_dir / project["background"]["url"]
    if not bg_path.exists():
        raise RuntimeError("底图不存在，请重新拆解参考片或上传底图")
    bg_img = None
    bg_video = None
    bg_fps = 30.0
    video_exts = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
    if bg_path.suffix.lower() in video_exts:
        bg_video = cv2.VideoCapture(str(bg_path))
        if not bg_video.isOpened():
            raise RuntimeError("无法打开上传的背景视频")
        bg_fps = bg_video.get(cv2.CAP_PROP_FPS) or 30.0
    else:
        try:
            bg_img = fit_cover_pil(Image.open(bg_path).convert("RGB"), W, H).convert("RGBA")
        except Exception as e:
            raise RuntimeError(f"读取底图失败：{e}")

    def bg_frame(t):
        if bg_img is not None:
            return bg_img.copy()
        nonlocal bg_video
        ok, fr = bg_video.read()
        if not ok:
            bg_video.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, fr = bg_video.read()
        if not ok:
            return Image.new("RGBA", (W, H), (19, 22, 30, 255))
        fr = cv2.resize(fr, (W, H), interpolation=cv2.INTER_AREA)
        return Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)).convert("RGBA")

    # ---------- 2. 音频：口播 / 配乐 / 音效 ----------
    step(7, "准备音轨", "口播配音与配乐准备中…")
    voice_wav, voice_dur, voice_delay, dur = _prepare_voice(project, project_dir, spec, out_id, dur, progress)
    nframes = max(1, int(round(dur * fps)))

    # 新口播与原片口播等长锚定：跟随新配音时长伸缩文字/贴纸的弹出节奏，
    # 尾段事件（原片口播结束之后）只随新的口播终点平移，不被过度拉长。
    old_speech = float((project.get("effects") or {}).get("speech_end_sec")
                       or (project.get("audio") or {}).get("speech_end") or 0.0)
    new_voice_end = (voice_delay + voice_dur) if voice_wav is not None else 0.0
    sync_timing = bool(spec.get("sync_timing", True))
    timing_active = sync_timing and voice_wav is not None and old_speech >= 0.5 and voice_dur >= 0.25
    timing_scale = max(0.25, min(6.0, new_voice_end / old_speech)) if timing_active else 1.0

    def map_ref_time(t, is_base=False):
        """把参考片上的时间映射到新片时间轴。"""
        t = float(t or 0.0)
        if not timing_active:
            return t
        if is_base:
            return voice_delay + max(0.0, t) * timing_scale
        if t <= old_speech:
            return voice_delay + t * timing_scale
        return new_voice_end + (t - old_speech)

    timing_info = {
        "mode": "voice" if timing_active else "reference",
        "scale": round(timing_scale, 4),
        "old_speech": round(old_speech, 3),
        "new_voice_end": round(new_voice_end, 3),
        "voice_delay": round(voice_delay, 3),
    }

    bgm_cfg = spec.get("bgm") or {}
    bgm_source = bgm_cfg.get("source", "ref")
    bgm_wav = None
    bgm_mode = "after_voice"
    bgm_vol = 0.85
    if bgm_source == "ref":
        clip = (project.get("audio") or {}).get("bgm_clip")
        if clip and clip.get("url"):
            p = project_dir / clip["url"]
            if p.exists():
                bgm_wav = p
                bgm_mode = "after_voice"
                bgm_vol = 0.88
    elif bgm_source == "asset":
        bp = spec.get("_bgm_path")
        if bp and Path(bp).exists():
            bgm_wav = user_dir / f"bgm_upload_{out_id}.wav"
            to_wav44(bp, bgm_wav)
            bgm_mode = "from_start"
            bgm_vol = 0.52
    bgm_delay = 0.0
    if bgm_wav is not None:
        if bgm_mode == "after_voice":
            if voice_wav is not None:
                bgm_delay = max(0.0, voice_delay + voice_dur - 0.12)
            else:
                bgm_delay = 0.25
            # 口播超长自动延长后，bgm 至少要能听到 0.7s；若不够则成片再延长一点
            if dur - bgm_delay < 0.7:
                dur = min(80.0, bgm_delay + 1.0)
                nframes = max(1, int(round(dur * fps)))
        else:
            bgm_delay = 0.0

    step(16, "准备贴纸与文字图层", "正在装配可复用图层…")
    # ---------- 3. 文字标签 ----------
    labels = spec.get("labels") or []
    if isinstance(labels, str):
        labels = labels.splitlines()
    # 保留前 N 个槽位里的空串占位：清空某个原槽位后，后面的标签不会错位跑到别的槽位上。
    raw_labels = [str(x if x is not None else "").strip() for x in labels][:12]
    used_labels = [x for x in raw_labels if x]
    # 文字槽统一按画面位置从上到下排序（与前端展示顺序一致）；新文案按这个顺序填入
    slot_list = sorted(project.get("texts", []), key=lambda t: (t["bbox"][1], t["bbox"][0]))
    fill_override = (spec.get("fill") or "").strip() or None
    stroke_override = (spec.get("stroke") or "").strip() or None
    size_scale = float(spec.get("text_size_scale") or 1.0)
    text_elems = []
    n_extra = sum(1 for i, x in enumerate(raw_labels) if x and i >= len(slot_list))
    auto_idx = 0
    for i, label in enumerate(raw_labels):
        if not label:
            continue
        if i < len(slot_list):
            slot = slot_list[i]
            st = slot.get("style") or {}
            fill = fill_override or st.get("fill") or "#FFD84A"
            stroke = stroke_override or st.get("stroke") or "#231735"
            fs = int(round(float(st.get("font_size") or 64) * size_scale))
            fs = int(max(22, min(fs, W * 0.3)))
            cx, cy = slot["cx"] * W, slot["cy"] * H
            is_base = slot.get("source") == "base"
            if is_base:
                t_start = max(0.38, voice_delay + 0.08) if timing_active else 0.52
            else:
                t_start = map_ref_time(float(slot["t_start"]))
            # 消失时间（None=保持到片尾）；底图旧字在原时间轴上从 0 开始，因此按 base 映射
            t_end = None
            raw_end = slot.get("t_end")
            if raw_end is not None:
                try:
                    t_end = map_ref_time(float(raw_end), is_base=is_base)
                except Exception:
                    t_end = None
            t_start = max(0.1, min(t_start, max(0.2, dur - 0.9)))
            if t_end is not None:
                t_end = max(t_start + 0.28, t_end)
                if t_end >= dur - 0.06:
                    t_end = None
        else:
            fill = fill_override or "#FFD84A"
            stroke = stroke_override or "#231735"
            fs = int(_font_size_for(label, W, H) * size_scale)
            k = auto_idx
            # 没有参考槽位时，自动排布在画面上中下：一/两条居中错落，多条按 20% 间距循环
            if n_extra <= 1:
                top = 0.44
            elif n_extra == 2:
                top = 0.24 + 0.38 * k
            else:
                top = 0.16 + 0.2 * (k % 4)
            cx = W * (0.5 + (0.08 if k % 2 else -0.05) if k > 0 else 0.5)
            cy = H * max(0.14, min(0.78, top))
            if timing_active:
                # 新写的额外标签按新口播时长均匀铺开，避免长口播时开头一闪而过
                a0 = voice_delay + 0.18
                a1 = max(a0 + 0.25, new_voice_end - 0.45)
                t_start = a0 + (a1 - a0) * (k / max(1, n_extra))
            else:
                t_start = max(0.2, 0.62 + k * 0.26)
                if t_start > dur - 0.7:
                    t_start = max(0.2, dur * 0.35 + k * 0.12)
            t_end = None
            auto_idx += 1
        sw = max(2, int(round(fs * 0.09)))
        img = _text_image(label, fs, fill, stroke, sw)
        # 槽位靠近画面边缘时，按剩余横向空间等比缩小，避免新文案更长时被裁掉
        avail_w = min(W * 0.95, 2 * (cx - 8), 2 * (W - cx - 8))
        img = _fit_scale(img, max(48.0, avail_w), H * 0.34)
        text_elems.append({"kind": "text", "label": label, "img": img, "cx": cx, "cy": cy, "t": float(t_start), "t_end": t_end, "phase": rng.uniform(0, 6.28)})

    # ---------- 4. 贴纸 ----------
    selected_ids = spec.get("sprite_ids")
    if selected_ids is None:
        selected_ids = [s["id"] for s in project.get("sprites", []) if s.get("kind") == "auto"]
    selected = set(selected_ids)
    sprite_elems = []
    for sp in project.get("sprites", []):
        if sp["id"] not in selected:
            continue
        p = project_dir / sp["url"]
        if not p.exists():
            continue
        try:
            img = Image.open(p).convert("RGBA")
        except Exception:
            continue
        # 限制单张图过大（手动大区域抠图会缩到画面内合理比例）
        max_side = max(W, H) * 0.7
        if max(img.size) > max_side:
            ratio = max_side / max(img.size)
            img = img.resize((int(img.width * ratio), int(img.height * ratio)), Image.LANCZOS)
        raw_t0 = float(sp.get("t_start", 0.7))
        if sp.get("kind") == "manual":
            # 手动从底图抠的图层：从 0.45s 起出现；若太靠近片尾，提前
            t_start = max(0.35, min(raw_t0, max(0.5, dur - 0.8)))
        else:
            t_start = map_ref_time(raw_t0)
            t_start = max(0.3, min(t_start + rng.uniform(-0.02, 0.02), max(0.4, dur - 0.7)))
        raw_track = sp.get("track") or []
        if raw_track and timing_active:
            mapped_track = [{**p, "t": map_ref_time(p.get("t", 0.0))} for p in raw_track]
        else:
            mapped_track = raw_track
        sprite_elems.append({
            "kind": "sprite", "id": sp["id"], "img": img, "t": t_start, "moving": bool(sp.get("moving")) and bool(sp.get("track")),
            "track": mapped_track, "bbox": sp.get("bbox"), "w": sp.get("w", img.width), "h": sp.get("h", img.height),
            "orig_bbox": sp.get("orig_bbox") or sp.get("bbox"), "phase": rng.uniform(0, 6.28),
            "jitter": (rng.uniform(-0.014, 0.014), rng.uniform(-0.012, 0.012)),
        })
    # 按弹出时间排序渲染（稳定叠放顺序）
    sprite_elems.sort(key=lambda s: (s["t"], s["id"]))
    pop_times = sorted([e["t"] for e in text_elems] + [s["t"] for s in sprite_elems])

    sfx_wav = None
    if spec.get("sfx", True) and pop_times:
        sfx_wav = user_dir / f"sfx_{out_id}.wav"
        sfx_lvl = generate_sfx(pop_times, dur, sfx_wav)

    # ---------- 5. 混音 ----------
    step(20, "合成音轨", "正在混合口播、配乐与弹出音效…")
    mix_wav = user_dir / f"mix_{out_id}.wav"
    vdelay_ms = int(round(voice_delay * 1000))
    bgm_delay_ms = int(round(bgm_delay * 1000))
    inputs = []
    parts = []
    ai = 0
    if voice_wav is not None and voice_wav.exists():
        inputs += ["-i", str(voice_wav)]
        parts.append(f"[{ai}:a]volume=1.35,adelay={vdelay_ms}|{vdelay_ms},afade=t=in:st=0:d=0.04[voice]")
        ai += 1
    if bgm_wav is not None and bgm_wav.exists():
        inputs += ["-stream_loop", "-1", "-i", str(bgm_wav)]
        fade_start = max(0.0, dur - 0.55)
        parts.append(f"[{ai}:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,volume={bgm_vol},afade=t=in:st=0:d=0.08,afade=t=out:st={fade_start:.3f}:d=0.55,adelay={bgm_delay_ms}|{bgm_delay_ms}[bgm]")
        ai += 1
    if sfx_wav is not None and sfx_wav.exists():
        inputs += ["-i", str(sfx_wav)]
        parts.append(f"[{ai}:a]volume=0.78[sfx]")
        ai += 1
    mix_info = {"voice": voice_wav is not None, "voice_dur": round(voice_dur, 2), "bgm": bgm_wav is not None, "bgm_mode": bgm_mode,
                "bgm_vol": bgm_vol, "bgm_delay": round(bgm_delay, 2), "sfx_count": len(pop_times) if sfx_wav else 0}
    if parts:
        cmd = [FFMPEG, "-y", "-v", "error"] + inputs
        names = []
        if voice_wav is not None and voice_wav.exists(): names.append("[voice]")
        if bgm_wav is not None and bgm_wav.exists(): names.append("[bgm]")
        if sfx_wav is not None and sfx_wav.exists(): names.append("[sfx]")
        fc = ";".join(parts) + f";{''.join(names)}amix=inputs={len(names)}:normalize=0:duration=longest,atrim=0:{dur:.3f},alimiter=limit=0.95[aout]"
        cmd += ["-filter_complex", fc, "-map", "[aout]", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(mix_wav)]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if proc.returncode != 0:
            raise RuntimeError("混音失败：" + proc.stderr.decode("utf-8", "replace")[-500:])
    else:
        write_wav(mix_wav, np.zeros((int(dur * 44100), 2), dtype=np.float32))
        mix_info["silent"] = True

    # ---------- 6. 逐帧合成 ----------
    step(24, "逐帧合成画面", "正在按新的节拍重排贴纸与大字…")
    out_path = out_dir / f"new_{out_id}.mp4"
    cmd = [FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", f"{fps}", "-i", "-",
           "-i", str(mix_wav), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(out_path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    write_err = None
    last_pct = 24
    try:
        for fi in range(nframes):
            t = fi / fps
            canvas = bg_frame(t)
            # 贴纸
            for sp in sprite_elems:
                e = t - sp["t"]
                if e < 0:
                    continue
                pop_scale, opacity = pop_state(e)
                img = sp["img"]
                if sp["moving"] and sp["track"]:
                    pts = sorted(sp["track"], key=lambda p: p["t"])
                    # 在归一化轨迹间线性插值；结束时落定并轻微回弹
                    tt = [p["t"] for p in pts]
                    if t <= tt[0]:
                        cx, cy, ww, hh = pts[0]["cx"] * W, pts[0]["cy"] * H, pts[0]["w"] * W, pts[0]["h"] * H
                    elif t >= tt[-1]:
                        p = pts[-1]
                        cx, cy, ww, hh = p["cx"] * W, p["cy"] * H + math.sin((t - tt[-1]) * 2 * math.pi * 2.2) * 3.5, p["w"] * W, p["h"] * H
                    else:
                        j = 0
                        while j < len(pts) - 2 and tt[j + 1] < t:
                            j += 1
                        p0, p1 = pts[j], pts[j + 1]
                        f = (t - p0["t"]) / max(1e-6, p1["t"] - p0["t"])
                        f = max(0.0, min(1.0, f))
                        cx = (p0["cx"] + (p1["cx"] - p0["cx"]) * f) * W
                        cy = (p0["cy"] + (p1["cy"] - p0["cy"]) * f) * H
                        ww = (p0["w"] + (p1["w"] - p0["w"]) * f) * W
                        hh = (p0["h"] + (p1["h"] - p0["h"]) * f) * H
                    # 以轨迹框宽度为准缩放透明贴纸
                    ratio = ww / max(1.0, img.width)
                    nw, nh = max(1, int(round(img.width * ratio))), max(1, int(round(img.height * ratio)))
                    # 旋转仅在弹出时轻微摆正，落定后不晃
                    angle = -math.sin(e * 9.0) * max(0.0, 1.0 - e / 0.5) * 5.0 if e < 0.5 else 0.0
                    nw = max(1, int(round(nw * pop_scale)))
                    nh = max(1, int(round(nh * pop_scale)))
                    new_img = img.resize((nw, nh), Image.LANCZOS) if (nw, nh) != img.size else img
                    if abs(angle) > 0.05:
                        new_img = new_img.rotate(angle, resample=Image.BICUBIC, expand=True)
                    # 贴纸的轨迹中心是检测框中心；用裁剪偏移修正到实际贴纸中心
                    ob = sp["orig_bbox"] or sp["bbox"] or [0, 0, sp["w"], sp["h"]]
                    bx0, by0, bw0, bh0 = sp["bbox"] or ob
                    off_x = (bx0 + bw0 / 2.0) - (ob[0] + ob[2] / 2.0)
                    off_y = (by0 + bh0 / 2.0) - (ob[1] + ob[3] / 2.0)
                    cx += off_x * ratio * pop_scale
                    cy += off_y * ratio * pop_scale
                    paste_rgba(canvas, new_img, cx, cy, opacity)
                else:
                    bx, by, bw, bh = sp["bbox"] or sp["orig_bbox"]
                    cx = (bx + bw / 2.0) * scale_canvas + sp["jitter"][0] * W + math.sin(t * 2 * math.pi * 0.62 + sp["phase"]) * 2.6
                    cy = (by + bh / 2.0) * scale_canvas + sp["jitter"][1] * H + math.sin(t * 2 * math.pi * 0.83 + sp["phase"] + 0.7) * 3.4
                    # 落定后轻微呼吸浮动
                    if e < 0.34:
                        angle = math.sin(e * 22.0 + sp["phase"]) * 7.0 * (1.0 - e / 0.34)
                    else:
                        angle = math.sin(t * 2 * math.pi * 0.35 + sp["phase"]) * 1.3
                    ratio = scale_canvas
                    tw = max(1, int(round(img.width * ratio * pop_scale)))
                    th = max(1, int(round(img.height * ratio * pop_scale)))
                    if tw != img.width or th != img.height:
                        new_img = img.resize((tw, th), Image.LANCZOS)
                    else:
                        new_img = img
                    if abs(angle) > 0.08:
                        new_img = new_img.rotate(angle, resample=Image.BICUBIC, expand=True)
                    paste_rgba(canvas, new_img, cx, cy, opacity)
            # 文字
            for te in text_elems:
                e = t - te["t"]
                if e < 0:
                    continue
                if te.get("t_end") is not None and t >= te["t_end"]:
                    continue
                pop_scale, opacity = pop_state(e)
                img = te["img"]
                tw = max(1, int(round(img.width * pop_scale)))
                th = max(1, int(round(img.height * pop_scale)))
                new_img = img.resize((tw, th), Image.LANCZOS) if (tw, th) != img.size else img
                # 落定后极轻微的上下呼吸
                bob = 0.0 if e < 0.34 else math.sin(t * 2 * math.pi * 1.15 + te["phase"]) * 2.2
                paste_rgba(canvas, new_img, te["cx"], te["cy"] + bob, opacity)
            rgb = canvas.convert("RGB")
            try:
                proc.stdin.write(rgb.tobytes())
            except (BrokenPipeError, OSError) as ex:
                write_err = ex
                break
            pct = 24 + int(58 * (fi + 1) / nframes)
            if pct != last_pct and (fi % 12 == 0 or fi == nframes - 1):
                last_pct = pct
                step(pct, "逐帧合成画面", f"第 {fi + 1}/{nframes} 帧 · {t:.1f}/{dur:.1f}s")
    finally:
        if proc.stdin:
            try:
                proc.stdin.close()
            except Exception:
                pass
        stderr = proc.stderr.read() if proc.stderr else b""
        rc = proc.wait()
    if bg_video is not None:
        bg_video.release()
    if rc != 0 or write_err is not None:
        msg = stderr.decode("utf-8", "replace")[-700:]
        raise RuntimeError(f"渲染编码失败：{msg or write_err}")

    step(88, "封装音视频", "正在写入 MP4 并生成预览封面…")
    poster_path = out_dir / f"new_{out_id}_poster.jpg"
    try:
        poster_t = pick_poster_time(dur, text_elems, sprite_elems)
        save_frame(out_path, poster_t, poster_path, quality=92)
    except Exception:
        poster_path = None
    out_meta = probe(out_path)
    result = {
        "id": out_id, "url": f"outputs/{out_path.name}", "poster": f"outputs/{poster_path.name}" if poster_path else None,
        "title": (spec.get("title") or "").strip() or (used_labels[0] if used_labels else (spec.get("hook_text") or "新片").strip()[:16]),
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "duration": out_meta["duration"], "width": out_meta["width"], "height": out_meta["height"],
        "size": out_meta["size"], "audio": mix_info, "labels": used_labels, "text_count": len(text_elems), "sprite_count": len(sprite_elems),
        "hook_text": (spec.get("hook_text") or "").strip(), "bg": bg_cfg.get("kind", "reference"), "bg_name": bg_cfg.get("name", ""),
        "seed": seed, "pop_times": [round(x, 2) for x in pop_times], "timing": timing_info,
        "text_windows": [{"label": te["label"], "start": round(te["t"], 3), "end": round(te["t_end"], 3) if te.get("t_end") is not None else None} for te in text_elems],
    }
    step(100, "完成", "新片已合成，可预览或下载")
    return result
