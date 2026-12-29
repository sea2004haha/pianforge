"""Exact fast paths must not drop frames, alter visible pixels, or drift audio."""

from __future__ import annotations

import gc
import subprocess
import weakref

import cv2
import numpy as np
import pytest
from PIL import Image

from engine import imwrite_unicode, probe
from engine.template import FFMPEG, audio_md5, cover_image
import engine.template_pack as tp


def _source(path):
    w, h, fps = 180, 240, 10
    bare = np.full((h, w, 3), 64, dtype=np.uint8)
    sticker = bare.copy()
    # Textured opaque sticker creates real foreground detail, not stock media.
    sticker[50:170, 35:145] = (10, 40, 235)
    sticker[80:83, 45:135] = (30, 230, 180)
    changed_one = sticker.copy()
    changed_one[100, 90] = (235, 25, 10)
    frames = [bare, bare, bare, sticker, sticker, changed_one, changed_one, bare]
    # FFV1+BGR0 preserves literal frame equality and the one-pixel difference.
    # Silent AAC tests actual audio copy without external music.
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
         "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-f", "lavfi",
         "-i", "anullsrc=r=44100:cl=stereo", "-t", "0.8", "-c:v", "ffv1",
         "-pix_fmt", "bgr0", "-c:a", "aac", "-shortest", str(path)],
        input=b"".join(f.tobytes() for f in frames), check=True, timeout=60,
    )
    decoded = _decode(path)
    assert len(decoded) == len(frames)
    for got, want in zip(decoded, frames):
        np.testing.assert_array_equal(got, want)
    return bare


def _decode(path):
    cap = cv2.VideoCapture(str(path))
    assert cap.isOpened()
    frames = []
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            frames.append(frame)
    finally:
        cap.release()
    return frames


def _raw_pack(tdir, meta):
    decoder = ["-c:v", "libvpx-vp9"] if meta["foreground_codec"] == "vp9_alpha" else []
    data = subprocess.check_output(
        [FFMPEG, "-v", "error", *decoder, "-i", str(tdir / "pack" / meta["foreground"]),
         "-f", "rawvideo", "-pix_fmt", "bgra", "-"], timeout=60,
    )
    return np.frombuffer(data, np.uint8).reshape(meta["frames"], meta["height"], meta["width"], 4)


@pytest.mark.parametrize("codec, expected_calls, expected_empty", [("ffv1", 2, 2), ("vp9", 4, 0)])
def test_exact_pack_fast_paths_preserve_video_and_audio(tmp_path, monkeypatch, codec, expected_calls, expected_empty):
    src, bg = tmp_path / "静音合成参考.mkv", tmp_path / "新背景.png"
    bare = _source(src)
    Image.new("RGB", (180, 240), (45, 130, 205)).save(bg)
    meta = probe(src)
    calls, sessions = [], []

    def fake_session():
        sessions.append(True)
        return object()

    def fake_matte(_session, frame, clean):
        calls.append(frame.copy())
        delta = cv2.absdiff(frame, clean).max(axis=2)
        # Include partial alpha to exercise exact output blending and nonzero,
        # irrelevant hidden RGB values when the change mask is entirely empty.
        alpha = np.where(delta > 3, 0.71, 0.11).astype(np.float32)
        return alpha, frame.astype(np.float32)

    monkeypatch.setattr(tp, "_bgm_session", fake_session)
    monkeypatch.setattr(tp, "_bgm_matte", fake_matte)
    monkeypatch.setattr(tp, "salvage_overlay_mask", lambda f, c, a: np.zeros(a.shape, dtype=bool))
    monkeypatch.setenv("PIANFORGE_PACK_CODEC", codec)

    old, new = tmp_path / "baseline", tmp_path / "optimized"
    old.mkdir()
    new.mkdir()
    for folder in (old, new):
        assert imwrite_unicode(folder / "clean.jpg", bare)
    monkeypatch.setenv("PIANFORGE_PACK_EXACT_REUSE", "0")
    before = tp.bake_pack(old, src, src_meta=meta)
    assert len(calls) == 7
    calls.clear()
    monkeypatch.setenv("PIANFORGE_PACK_EXACT_REUSE", "1")
    after = tp.bake_pack(new, src, src_meta=meta)
    assert len(sessions) == 2
    assert len(calls) == expected_calls
    assert after["inference_calls"] == expected_calls
    assert after["exact_reused_frames"] == 3
    assert after["empty_skipped_frames"] == expected_empty
    assert after["inference_calls"] + after["exact_reused_frames"] + after["empty_skipped_frames"] == 7
    assert before["frames"] == after["frames"] == 8
    assert before["fps"] == after["fps"] == meta["fps"]

    a, b = _raw_pack(old, before), _raw_pack(new, after)
    np.testing.assert_array_equal(a[..., 3], b[..., 3])
    visible = a[..., 3] != 0
    np.testing.assert_array_equal(a[..., :3][visible], b[..., :3][visible])
    # VP9 must not change even hidden RGB before lossy compression.
    if codec == "vp9":
        np.testing.assert_array_equal(a, b)

    out_a, out_b = tmp_path / "before.mp4", tmp_path / "after.mp4"
    r_a = tp.render_pack(old, bg, out_a, motion=.09, crf=16)
    r_b = tp.render_pack(new, bg, out_b, motion=.09, crf=16)
    assert r_a["frames_rendered"] == r_b["frames_rendered"] == 8
    assert audio_md5(out_a) == audio_md5(out_b) == audio_md5(src)
    before_frames, after_frames = _decode(out_a), _decode(out_b)
    assert len(before_frames) == len(after_frames) == 8
    for fa, fb in zip(before_frames, after_frames):
        np.testing.assert_array_equal(fa, fb)


def test_first_frame_is_never_used_as_reusable_layer(tmp_path, monkeypatch):
    src = tmp_path / "subject.mkv"
    bare = _source(src)
    tdir = tmp_path / "first_frame"
    tdir.mkdir()
    # Deliberately differ from decoded first frame: its forced-transparent
    # result cannot be reused for the otherwise byte-identical next frame.
    wrong_clean = np.full_like(bare, 55)
    assert imwrite_unicode(tdir / "clean.jpg", wrong_clean)
    calls = []
    monkeypatch.setattr(tp, "_bgm_session", lambda: object())
    def matte(_session, frame, clean):
        calls.append(frame.copy())
        return np.ones(frame.shape[:2], np.float32), frame.astype(np.float32)
    monkeypatch.setattr(tp, "_bgm_matte", matte)
    monkeypatch.setattr(tp, "salvage_overlay_mask", lambda f, c, a: np.zeros(a.shape, bool))
    monkeypatch.setenv("PIANFORGE_PACK_CODEC", "ffv1")
    monkeypatch.setenv("PIANFORGE_PACK_EXACT_REUSE", "1")
    result = tp.bake_pack(tdir, src, src_meta=probe(src))
    packed = _raw_pack(tdir, result)
    assert not packed[0, ..., 3].any()
    assert packed[1, ..., 3].min() == 255
    assert len(calls) == 4


def test_motion_cache_exact_scales_and_releases_previous_bucket():
    from engine.template import _MotionBackground

    rng = np.random.default_rng(123)
    bg = rng.integers(0, 256, (40, 28, 3), dtype=np.uint8)
    cache = _MotionBackground(bg, 28, 40, 120, .15)
    assert cache.for_idx(0) is bg
    assert cache.for_idx(5) is bg
    first = cache.for_idx(6)
    np.testing.assert_array_equal(first, cover_image(bg, 28, 40, scale=1+.15*6/120))
    assert cache.for_idx(11) is first
    previous = weakref.ref(first)
    del first
    current = cache.for_idx(12)
    np.testing.assert_array_equal(current, cover_image(bg, 28, 40, scale=1+.15*12/120))
    gc.collect()
    assert previous() is None
    still = _MotionBackground(bg, 28, 40, 120, 0)
    assert still.for_idx(0) is still.for_idx(119) is bg
