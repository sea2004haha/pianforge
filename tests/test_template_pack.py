"""预制快渲层（template pack）端到端测试：真实 FFV1 编解码 + 真实 FFmpeg 输出。"""
from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from engine.template import FFMPEG, audio_md5, probe
from engine.template_pack import bake_pack, load_pack, render_pack


def _make_clip(tmp_path: Path) -> tuple[Path, list[np.ndarray]]:
    W, H, FPS, N = 96, 128, 10, 8
    frames: list[np.ndarray] = []
    for i in range(N):
        f = np.full((H, W, 3), (18, 16, 14), dtype=np.uint8)
        if 1 <= i <= 6:
            f[32:96, 24:72] = (20, 30, 230)      # BGR 红块：第 1~6 帧才出现的「后加贴纸」
        frames.append(f)
    raw = b"".join(f.tobytes() for f in frames)
    src = tmp_path / "source.mp4"
    cmd = [FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=0.8",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-shortest", str(src)]
    subprocess.run(cmd, input=raw, check=True, timeout=60)
    return src, frames


def test_bake_and_render_pack_preserves_alpha_and_audio(tmp_path, monkeypatch):
    src, frames = _make_clip(tmp_path)
    tdir = tmp_path / "tpl"
    tdir.mkdir()
    clean_path = tdir / "clean.jpg"
    _cap = cv2.VideoCapture(str(src))
    _ok, _first = _cap.read()
    _cap.release()
    assert _ok and cv2.imwrite(str(clean_path), _first)
    src_meta = probe(src)
    assert src_meta["has_audio"] and src_meta["audio_codec"] == "aac"

    # 用确定性替身替代模型：只把「变化像素」判为完全不透明的红块，未变化区域 alpha=0。
    # 真实算法是 BGM HD + salvage_overlay_mask；这里要验证的是烘焙→RGBA 无损落盘→合成链路。
    monkeypatch.setattr("engine.template_pack._bgm_session", lambda: object())

    def fake_matte(session, frame, clean):
        changed = cv2.absdiff(frame, clean).max(axis=2) > 12.0   # 忽略 H.264 在静态底上的微小量化波动
        return changed.astype(np.float32), frame.astype(np.float32)

    monkeypatch.setattr("engine.template_pack._bgm_matte", fake_matte)
    monkeypatch.setattr("engine.template_pack.salvage_overlay_mask",
                        lambda frame, clean, alpha, **kw: np.zeros(alpha.shape, dtype=bool))
    notes: list[tuple[int, str]] = []
    meta = bake_pack(tdir, src, src_meta=src_meta, progress=lambda p, s: notes.append((round(float(p), 2), s)))
    assert meta["frames"] == 8 and meta["has_audio"] is True
    assert meta["audio_file"] == "audio.m4a" and meta["foreground_bytes"] > 1000
    assert load_pack(tdir)["schema"] == 1
    assert notes and notes[-1][0] == 1.0
    pack_audio = tdir / "pack" / "audio.m4a"
    assert audio_md5(pack_audio) == audio_md5(src)

    bg = tmp_path / "green.png"
    Image.new("RGB", (96, 128), (20, 210, 40)).save(bg)
    out = tmp_path / "out.mp4"
    rm = render_pack(tdir, bg, out, motion=0.0, crf=16)
    assert rm["matting_mode"] == "baked_pack" and rm["render_engine"] == "prebaked_rgba_composite"
    assert rm["frames_rendered"] == 8 and rm["has_audio"]
    out_meta = probe(out)
    assert (out_meta["width"], out_meta["height"]) == (96, 128)
    assert abs(float(out_meta["duration"]) - float(src_meta["duration"])) <= 0.15
    assert audio_md5(out) == audio_md5(pack_audio)        # 预制音轨直通，逐样本一致
    cap = cv2.VideoCapture(str(out))
    got = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        got.append(f)
    cap.release()
    assert len(got) == 8
    # 第 0 帧：透明层不贡献，整帧都是新绿底（旧暖黑底不残留）
    c0 = got[0][:32, :24].reshape(-1, 3).mean(axis=0)
    assert c0[1] > 150 and c0[2] < 90 and c0[0] < 90
    # 第 4 帧：红块区域内是原红块（alpha=1），区域外仍是新绿底（alpha=0）
    f4 = got[4]
    red = f4[45:80, 32:64].reshape(-1, 3).mean(axis=0)
    green = f4[:24, :24].reshape(-1, 3).mean(axis=0)
    assert red[2] > 180 and red[1] < 70 and red[0] < 70
    assert green[1] > 150 and green[2] < 90 and green[0] < 90
    # 红块在第 7 帧消失后，同一区域回到新绿底
    green7 = got[7][45:80, 32:64].reshape(-1, 3).mean(axis=0)
    assert green7[1] > 150 and green7[2] < 90


def test_load_pack_rejects_broken_or_missing(tmp_path):
    tdir = tmp_path / "none"
    tdir.mkdir()
    assert load_pack(tdir) is None
    pdir = tdir / "pack"
    pdir.mkdir()
    (pdir / "pack.json").write_text('{"frames": 3, "foreground": "foreground.mkv"}', encoding="utf-8")
    assert load_pack(tdir) is None
