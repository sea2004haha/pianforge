"""片炉 PianForge · 媒体基础工具（ffmpeg / ffprobe / OpenCV）"""
from __future__ import annotations

import json
import os
import subprocess
import wave
from pathlib import Path

import cv2
import numpy as np

import pianforge_env as _penv


def refresh_binaries() -> tuple[str, str]:
    """Re-resolve FFmpeg/ffprobe after a runtime self-install."""
    global FFMPEG, FFPROBE
    FFMPEG = _penv.resolve_tool("ffmpeg") or "ffmpeg"
    FFPROBE = _penv.resolve_tool("ffprobe") or "ffprobe"
    return FFMPEG, FFPROBE


FFMPEG, FFPROBE = refresh_binaries()


def run(cmd, timeout=300, check=True):
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if check and proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", "replace")[-600:]
        raise RuntimeError(f"命令执行失败: {cmd[0]} …\n{tail}")
    return proc


def probe(path: str | Path) -> dict:
    cmd = [FFPROBE, "-v", "error", "-show_entries",
           "format=duration,size,bit_rate,format_name:stream=index,codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,sample_rate,channels,bit_rate,pix_fmt,duration",
           "-of", "json", str(path)]
    data = json.loads(run(cmd).stdout.decode("utf-8", "replace"))
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v is None:
        raise ValueError("文件里没有视频画面")
    fr = v.get("avg_frame_rate") or v.get("r_frame_rate") or "30/1"
    try:
        num, den = fr.split("/")
        fps = float(num) / float(den) if float(den) else 30.0
    except Exception:
        fps = 30.0
    return {
        "duration": round(float(fmt.get("duration") or v.get("duration") or 0), 3),
        "size": int(fmt.get("size") or os.path.getsize(path)),
        "bit_rate": int(fmt.get("bit_rate") or 0),
        "format": fmt.get("format_name"),
        "width": int(v["width"]), "height": int(v["height"]), "fps": round(fps, 3),
        "video_codec": v.get("codec_name"), "pix_fmt": v.get("pix_fmt"),
        "has_audio": a is not None,
        "audio_codec": a.get("codec_name") if a else None,
        "sample_rate": int(a["sample_rate"]) if a and a.get("sample_rate") else None,
        "channels": int(a["channels"]) if a and a.get("channels") else None,
    }


def extract_audio(video: str | Path, wav_out: str | Path, sr=44100, channels=2, timeout=180):
    run([FFMPEG, "-v", "error", "-y", "-i", str(video), "-vn", "-ac", str(channels), "-ar", str(sr),
         "-c:a", "pcm_s16le", str(wav_out)], timeout=timeout)


def to_wav_mono16(src: str | Path, wav_out: str | Path, timeout=180):
    run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
         "-c:a", "pcm_s16le", str(wav_out)], timeout=timeout)


def to_wav44(src: str | Path, wav_out: str | Path, timeout=180):
    run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-vn", "-ac", "2", "-ar", "44100",
         "-c:a", "pcm_s16le", str(wav_out)], timeout=timeout)


def cut_audio(src: str | Path, start: float, end: float, out: str | Path, tmp_dir: str | Path | None = None,
              timeout=120):
    """从音频中剪出一段（重编码为 44.1k/立体声 wav），start/end 为秒。"""
    src = Path(src)
    if src.suffix.lower() == ".wav":
        # wav 直接用 ffmpeg 剪，可靠且对齐
        pass
    run([FFMPEG, "-v", "error", "-y", "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.05, end - start):.3f}",
         "-i", str(src), "-vn", "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(out)], timeout=timeout)


def read_wav(path: str | Path, mono=True):
    w = wave.open(str(path), "rb")
    sr = w.getframerate()
    ch = w.getnchannels()
    n = w.getnframes()
    raw = np.frombuffer(w.readframes(n), dtype=np.int16)
    w.close()
    x = raw.astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch)
        if mono:
            x = x.mean(axis=1)
    return x, sr


def write_wav(path: str | Path, data: np.ndarray, sr=44100):
    """data: float [-1,1], shape (n,) or (n,2)"""
    path = Path(path)
    x = np.clip(data, -1, 1)
    if x.ndim == 1:
        x = np.stack([x, x], axis=1)
    pcm = (x * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def rms_db(x: np.ndarray) -> float:
    if len(x) == 0:
        return -120.0
    return float(20 * np.log10(np.sqrt(np.mean(np.square(x))) + 1e-9))


def imread_unicode(path: str | Path, flags=cv2.IMREAD_COLOR):
    """cv2.imread 的 Unicode 路径安全版；失败返回 None。"""
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
        if data.size == 0:
            return None
        return cv2.imdecode(data, flags)
    except Exception:
        return None


def imwrite_unicode(path: str | Path, img: np.ndarray, params=None) -> bool:
    """cv2.imwrite 的 Unicode 路径安全版（Windows 中文路径下 cv2.imwrite 会静默失败）。"""
    ext = Path(path).suffix.lower() or ".jpg"
    ok, buf = cv2.imencode(ext, img, params or [])
    if not ok:
        return False
    buf.tofile(str(path))
    return True


def save_frame(video: str | Path, t: float, out: str | Path, quality=94):
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    idx = max(0, min(total - 1, int(round(t * fps))))
    cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
    ok, frame = cap.read()
    if not ok:
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        ok, frame = cap.read()
    cap.release()
    if not ok:
        raise RuntimeError("无法读取视频帧")
    imwrite_unicode(out, frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return frame


def resize_cover_rgb(img: np.ndarray, W: int, H: int) -> np.ndarray:
    """cv2 BGR/RGB? 输入 RGBA/BGR 统一用 cv2.resize 到 W×H 拉伸；用于背景生成时截成贴满。"""
    return cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA if img.shape[1] > W else cv2.INTER_CUBIC)


def fit_cover_pil(im, W, H):
    from PIL import Image
    sw, sh = im.size
    scale = max(W / sw, H / sh)
    nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
    im2 = im.resize((nw, nh), Image.LANCZOS)
    left = (nw - W) // 2
    top = (nh - H) // 2
    return im2.crop((left, top, left + W, top + H))
