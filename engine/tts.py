"""片炉 PianForge · 配音与音效合成"""
from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np

from . import read_wav, write_wav, to_wav44, rms_db

VOICES = [
    {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓 · 元气女声"},
    {"id": "zh-CN-XiaoyiNeural", "name": "晓伊 · 甜美女声"},
    {"id": "zh-CN-YunxiNeural", "name": "云希 · 年轻男声"},
    {"id": "zh-CN-YunjianNeural", "name": "云健 · 热血男声"},
    {"id": "zh-CN-YunyangNeural", "name": "云扬 · 沉稳男声"},
    {"id": "zh-CN-YunxiaNeural", "name": "云夏 · 少年音"},
    {"id": "zh-CN-liaoning-XiaobeiNeural", "name": "晓北 · 东北女声"},
    {"id": "zh-CN-shaanxi-XiaoniNeural", "name": "晓妮 · 陕西女声"},
    {"id": "zh-HK-HiuMaanNeural", "name": "晓曼 · 粤语女声"},
]


async def _edge_save(text, voice, rate, pitch, out_path):
    import edge_tts
    kwargs = {}
    if rate:
        kwargs["rate"] = rate if rate.startswith(("+", "-")) else f"+{rate}"
    if pitch:
        kwargs["pitch"] = pitch if pitch.startswith(("+", "-")) else f"+{pitch}"
    comm = edge_tts.Communicate(text, voice=voice, **kwargs)
    await comm.save(str(out_path))


def synthesize(text: str, voice: str, out_mp3: Path, rate: str = "+8%", pitch: str = "+0Hz"):
    text = (text or "").strip()
    if not text:
        raise ValueError("口播文案为空")
    asyncio.run(_edge_save(text, voice, rate, pitch, out_mp3))


def make_voice_wav(text: str, voice: str, out_wav: Path, rate="+8%", pitch="+0Hz", work_dir: Path | None = None):
    work_dir = work_dir or out_wav.parent
    mp3 = out_wav.with_suffix(".mp3")
    synthesize(text, voice, mp3, rate, pitch)
    to_wav44(mp3, out_wav)
    try:
        mp3.unlink(missing_ok=True)
    except Exception:
        pass
    return wav_duration(out_wav)


def wav_duration(path: str | Path) -> float:
    x, sr = read_wav(path)
    return len(x) / float(sr) if sr else 0.0


def generate_sfx(times, duration: float, out_wav: Path, sr=44100):
    """在没有真实音效素材时，按弹出时间点合成轻柔的「啵」声，保证节奏卡点。"""
    n = int(round(duration * sr))
    buf = np.zeros((n, 2), dtype=np.float32)
    for i, t in enumerate(sorted(times)):
        if t < 0 or t >= duration - 0.05:
            continue
        start = int(t * sr)
        dur = 0.085
        m = int(dur * sr)
        tt = np.arange(m) / sr
        # 上滑啵声：700→1350Hz 的正弦，指数衰减 + 一点点气声 click
        f0 = 680 if i % 2 == 0 else 820
        f1 = f0 * 1.75
        phase = 2 * np.pi * (f0 * tt + (f1 - f0) / (2 * dur) * tt * tt)
        env = np.exp(-tt * 46.0) * np.minimum(1.0, tt / 0.0025)
        click = np.exp(-tt * 180.0) * np.sin(2 * np.pi * 2800 * tt) * 0.12
        tone = (np.sin(phase) * 0.82 + click) * env * 0.34
        end = min(n, start + m)
        seg = tone[: end - start]
        buf[start:end, 0] += seg
        buf[start:end, 1] += seg
    # 防止削波
    peak = float(np.max(np.abs(buf))) if n else 0.0
    if peak > 0.95:
        buf *= 0.95 / peak
    write_wav(out_wav, buf, sr)
    return round(float(rms_db(buf[:, 0])), 1)
