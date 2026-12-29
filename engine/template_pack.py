"""片炉 PianForge · 预制快渲层（Template Pack）

参考片只需做一次重活：背景引导抠像（BGM HD）把每一帧的「后加叠加层」烘成
带透明度的 RGBA 前景视频（默认 foreground.mkv，FFV1 无损；可选紧凑的
foreground.webm，VP9 alpha），连同原音轨一起存进模板目录的 ``pack/``。
之后换任意背景不再逐帧跑模型，只做透明合成：

    out = background * (1 - alpha) + foreground * alpha

对 720x1080·30fps·约 8 秒的模板，出片从「每换一个背景重抠 2~3 分钟」降到
「几秒钟」，而且同一模板的输出保持一致（不会这次抠得好、下次抠得差）。

CLI::

    python -m engine.template_pack bake   --template-dir <dir> --source <mp4>
    python -m engine.template_pack render --template-dir <dir> --background <img|mp4> --output <mp4>
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from .composite import blend_rgba_u8
from .template import (
    FFMPEG,
    _MotionBackground,
    _bgm_matte,
    _bgm_session,
    _emit,
    _ffmpeg_audio_args,
    probe,
    read_background,
    salvage_overlay_mask,
)

PACK_SCHEMA = 1


def pack_dir_for(template_dir: str | Path) -> Path:
    return Path(template_dir) / "pack"


def load_pack(template_dir: str | Path) -> dict | None:
    """Read only canonical, regular pack files; invalid external packs fall
    back to live rendering rather than handing metadata paths to FFmpeg."""
    from .workshop_paths import check_path_components

    def safe_media(folder: Path, filename: str) -> Path:
        path = check_path_components(folder / filename)
        info = path.lstat()
        if path.parent != folder or not path.is_file() or info.st_nlink > 1:
            raise ValueError("pack file must be a regular, unlinked child")
        return path

    try:
        # Preserve prior relative CLI/template paths while refusing reparse
        # points and non-local physical path escapes before reading metadata.
        pdir = check_path_components(pack_dir_for(template_dir).absolute())
        if not pdir.is_dir():
            return None
        meta_path = safe_media(pdir, "pack.json")
        if meta_path.stat().st_size > 64 * 1024:
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            return None
        fg_name = meta.get("foreground") or "foreground.mkv"
        # Historical FFV1/mkv and VP9-alpha/webm names are the only files
        # bake_pack ever publishes; reject absolute paths and ../ in metadata.
        if fg_name not in {"foreground.mkv", "foreground.webm"}:
            return None
        fg = safe_media(pdir, fg_name)
        if fg.stat().st_size < 1024:
            return None
        audio_name = meta.get("audio_file")
        if audio_name not in (None, "", "audio.m4a", "audio.mp3"):
            return None
        if meta.get("has_audio"):
            if not audio_name or safe_media(pdir, audio_name).stat().st_size <= 0:
                return None
        # Normalize older pack JSONs omitting the original default filename.
        meta["foreground"] = fg_name
        if int(meta.get("frames") or 0) <= 0:
            return None
        meta["_dir"] = str(pdir)
        return meta
    except Exception:
        return None


def _atomic_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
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


def _read_exact(stream, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def _extract_audio(source_video: Path, pdir: Path, has_audio: bool, codec: str | None) -> tuple[str | None, str | None]:
    """把模板音轨独立存进 pack，出片时不再依赖原视频文件路径。"""
    if not has_audio:
        return None, None
    codec = str(codec or "").lower()
    if codec == "mp3":
        name, acodec, copy_args = "audio.mp3", "mp3", ["-c:a", "copy"]
    elif codec == "aac":
        name, acodec, copy_args = "audio.m4a", "aac", ["-c:a", "copy"]
    else:
        name, acodec, copy_args = "audio.m4a", "aac", ["-c:a", "aac", "-b:a", "192k"]
    final = pdir / name
    tmp = pdir / (name + ".tmp" + Path(name).suffix)
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(source_video), "-vn", "-map", "0:a:0", *copy_args,
           "-f", "mp4" if name.endswith(".m4a") else "mp3", str(tmp)]
    # 用 mp4/m4a 容器包 AAC、mp3 容器包 MP3；copy 原流不重编码。
    cp = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if cp.returncode != 0 or not tmp.exists():
        raise RuntimeError("提取模板音轨失败：" + cp.stderr.decode("utf-8", "replace")[-400:])
    os.replace(tmp, final)
    return name, acodec


def bake_pack(template_dir: str | Path, source_video: str | Path, *, src_meta: dict | None = None,
              clean_path: str | Path | None = None, progress=None) -> dict:
    """一次性把整条模板烘成 RGBA 透明前景层 + 音轨。

    烘层沿用与实时渲染完全相同的 BGM HD + 清晰叠加层回贴逻辑；首帧 alpha=0，
    未变化像素 alpha=0（改背景时严格输出新底图），被回贴的清晰字幕/贴纸 alpha=1。
    默认写 FFV1 无损层；设 ``PIANFORGE_PACK_CODEC=vp9`` 改用 VP9 alpha 压缩，
    体积约为 FFV1 的 5%，适合批量常驻的模板库（``PIANFORGE_PACK_CRF`` 默认 16）。
    """
    template_dir = Path(template_dir); source_video = Path(source_video)
    clean_path = Path(clean_path) if clean_path else template_dir / "clean.jpg"
    if not clean_path.exists():
        raise RuntimeError("模板缺少 clean.jpg，请先完成首帧分析")
    if src_meta is None:
        src_meta = probe(source_video)
    W, H = int(src_meta["width"]), int(src_meta["height"])
    fps = float(src_meta.get("fps") or 30.0)
    duration = float(src_meta.get("duration") or 0.0)
    pdir = pack_dir_for(template_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    _emit(progress, 0.01, "预制快渲层 · 加载抠像模型…")
    clean = cv2.imdecode(np.fromfile(str(clean_path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if clean is None:
        raise RuntimeError("clean.jpg 无法读取")
    if clean.shape[1] != W or clean.shape[0] != H:
        clean = cv2.resize(clean, (W, H), interpolation=cv2.INTER_AREA)

    cap = cv2.VideoCapture(str(source_video))
    if not cap.isOpened():
        raise RuntimeError("无法打开模板源视频")
    total_hint = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    total_est = max(1, total_hint if total_hint > 0 else int(round(duration * fps)))
    compact = str(os.environ.get("PIANFORGE_PACK_CODEC", "")).strip().lower() in ("vp9", "vp9_alpha", "webm")
    if compact:
        fg_name = "foreground.webm"
        fg_codec = "vp9_alpha"
        crf = max(8, min(40, int(os.environ.get("PIANFORGE_PACK_CRF", "16"))))
        cpu_used = max(0, min(8, int(os.environ.get("PIANFORGE_PACK_CPU", "3"))))
        fg_tmp = pdir / ("foreground.tmp." + str(os.getpid()) + ".webm")
        venc = ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", str(crf),
                "-deadline", "good", "-cpu-used", str(cpu_used), "-row-mt", "1", "-auto-alt-ref", "0"]
    else:
        fg_name = "foreground.mkv"
        fg_codec = "ffv1_bgra"
        fg_tmp = pdir / ("foreground.tmp." + str(os.getpid()) + ".mkv")
        venc = ["-c:v", "ffv1", "-level", "3", "-g", "1", "-slices", "4", "-slicecrc", "1", "-pix_fmt", "bgra"]
    fg_final = pdir / fg_name
    cmd = [FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
           "-r", f"{fps:.6f}", "-i", "-", "-map", "0:v:0", *venc, str(fg_tmp)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    encode_note = "压缩封装透明层" if compact else "无损封装透明层"
    frames_done = 0
    layer = np.empty((H, W, 4), dtype=np.uint8)
    # The zero setting is useful for reproducible before/after benchmarking.
    # Never use approximate frame similarity: every changed decoded pixel
    # goes through the original model/mask path.
    exact_reuse = os.environ.get("PIANFORGE_PACK_EXACT_REUSE", "1").strip().lower() not in (
        "0", "false", "off", "no")
    previous_frame: np.ndarray | None = None
    inference_calls = exact_reused_frames = empty_skipped_frames = 0

    def write_layer(idx: int, frame: np.ndarray | None, session):
        nonlocal previous_frame, inference_calls, exact_reused_frames, empty_skipped_frames
        if idx == 0 or frame is None:
            layer.fill(0)
            # The first frame is special: it is forced transparent even when
            # the separately encoded JPEG clean plate differs. It is not a
            # reusable result for the second frame.
        elif exact_reuse and previous_frame is not None and np.array_equal(previous_frame, frame):
            # Reuse the already quantized layer, but still submit every frame
            # to the encoder to maintain the original fps and duration.
            exact_reused_frames += 1
        else:
            changed = cv2.absdiff(frame, clean).max(axis=2) > 3.0
            if exact_reuse and not compact and not changed.any():
                # The original masks alpha to zero everywhere. Writing zero
                # hidden RGB is perceptually identical for straight-alpha FFV1.
                # Do NOT use this shortcut for lossy VP9: hidden RGB affects
                # chroma subsampling/prediction around later visible regions.
                layer.fill(0)
                empty_skipped_frames += 1
            else:
                inference_calls += 1
                alpha, fgr = _bgm_matte(session, frame, clean)
                # 按 composite_matted 的同一规则生成等价 RGBA：
                #   out = base*(1-a) + fgr*a（未变化 -> base；回贴组件 -> 原帧）
                a = np.where(changed, alpha, 0.0)
                rgb = np.clip(fgr, 0, 255)
                chosen = salvage_overlay_mask(frame, clean, alpha)
                if chosen.any():
                    a = np.where(chosen, 1.0, a)
                    rgb = np.where(chosen[..., None], frame.astype(np.float32), rgb)
                layer[..., :3] = np.clip(rgb + 0.5, 0, 255).astype(np.uint8)
                layer[..., 3] = np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8)
            if exact_reuse:
                # Decoder implementations may reuse buffers; own a single
                # copy of the last non-first frame, never an unbounded cache.
                previous_frame = frame.copy()
        try:
            proc.stdin.write(layer.tobytes())
        except (BrokenPipeError, ValueError) as e:
            raise RuntimeError("快渲层编码器提前退出：" + str(e))

    try:
        ok, first = cap.read()
        if not ok or first is None:
            raise RuntimeError("模板视频没有可读画面")
        session = _bgm_session()
        write_layer(0, None, session)
        frames_done = 1
        idx = 1
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if frame.shape[1] != W or frame.shape[0] != H:
                frame = cv2.resize(frame, (W, H), interpolation=cv2.INTER_AREA)
            write_layer(idx, frame, session)
            idx += 1
            frames_done += 1
            if idx % 8 == 0 or idx == total_est:
                _emit(progress, 0.03 + 0.88 * min(1.0, idx / float(total_est)),
                      f"预制快渲层 · 抠像烘焙 {idx}/{total_est} 帧")
    finally:
        cap.release()
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
        rc = proc.wait()
    if rc != 0 or not fg_tmp.exists():
        try: fg_tmp.unlink(missing_ok=True)
        except Exception: pass
        raise RuntimeError("快渲层编码失败：" + err[-700:])
    os.replace(fg_tmp, fg_final)
    _emit(progress, 0.94, f"预制快渲层 · {encode_note}…")
    audio_name, audio_codec = _extract_audio(source_video, pdir, bool(src_meta.get("has_audio")),
                                             src_meta.get("audio_codec"))
    meta = {
        "schema": PACK_SCHEMA,
        "width": W, "height": H, "fps": round(fps, 6), "frames": frames_done,
        "duration": round(duration, 3),
        "foreground": fg_name, "foreground_codec": fg_codec, "foreground_bytes": fg_final.stat().st_size,
        "has_audio": bool(src_meta.get("has_audio")), "audio_file": audio_name, "audio_codec": audio_codec,
        "matting_mode": "background_matting", "source_video": str(source_video),
        "baked_at": time.time(), "bake_seconds": round(time.time() - t0, 2),
        "inference_calls": inference_calls, "exact_reused_frames": exact_reused_frames,
        "empty_skipped_frames": empty_skipped_frames, "exact_reuse_enabled": exact_reuse,
    }
    _atomic_json(pdir / "pack.json", meta)
    _emit(progress, 1.0, f"预制快渲层完成（{frames_done} 帧，{meta['bake_seconds']}s）")
    return meta


def render_pack(template_dir: str | Path, background_path: str | Path, output_path: str | Path, *,
                motion: float = 0.035, crf: int = 20, preset: str = "veryfast", progress=None) -> dict:
    """从预制透明层 + 新背景出片：只做 alpha 合成 + H.264 编码（+ 原音轨直通）。"""
    template_dir = Path(template_dir); output_path = Path(output_path)
    meta = load_pack(template_dir)
    if not meta:
        raise RuntimeError("模板缺少预制快渲层，请先烘焙 template pack")
    pdir = Path(meta["_dir"])
    fg = pdir / str(meta["foreground"])
    W, H = int(meta["width"]), int(meta["height"])
    fps = float(meta.get("fps") or 30.0)
    total = int(meta["frames"])
    duration = float(meta.get("duration") or total / fps)
    has_audio = bool(meta.get("has_audio"))
    audio_codec = meta.get("audio_codec")
    audio_path = pdir / str(meta.get("audio_file") or "")
    if has_audio and not audio_path.exists():
        raise RuntimeError("快渲层缺少音轨文件")
    t0 = time.time()
    _emit(progress, 0.03, "快渲 · 读取透明前景层…")
    bg_orig = read_background(background_path, W, H)
    out_tmp = output_path.with_suffix(".tmp.mp4")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    enc_cmd = [FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
               "-r", f"{fps:.6f}", "-i", "-"]
    if has_audio:
        enc_cmd += ["-i", str(audio_path), "-map", "0:v:0", "-map", "1:a:0?"]
    enc_cmd += ["-c:v", "libx264", "-preset", preset, "-crf", str(int(crf)), "-pix_fmt", "yuv420p",
                "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
    enc_cmd += _ffmpeg_audio_args({"has_audio": has_audio, "audio_codec": audio_codec})
    enc_cmd += ["-movflags", "+faststart", str(out_tmp)]
    enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    # WebM alpha 存在 BlockAdditional 边数据里；必须显式指定 libvpx-vp9 解码器，
    # FFmpeg 自动选的解码器会忽略 alpha（背景被旧画面盖住）。
    dec_codec = ["-c:v", "libvpx-vp9"] if str(meta.get("foreground_codec", "")).startswith("vp9") or fg.suffix.lower() == ".webm" else []
    dec = subprocess.Popen([FFMPEG, "-v", "error", *dec_codec, "-i", str(fg), "-f", "rawvideo", "-pix_fmt", "bgra", "-"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    motion = max(0.0, min(0.2, float(motion or 0.0)))
    frame_bytes = W * H * 4
    motion_bg = _MotionBackground(bg_orig, W, H, total, motion)

    frames_done = 0
    try:
        for idx in range(total):
            raw = _read_exact(dec.stdout, frame_bytes)
            if len(raw) != frame_bytes:
                raise RuntimeError(f"快渲层帧数不足：期望 {total}，读到 {idx}")
            layer = np.frombuffer(raw, dtype=np.uint8).reshape(H, W, 4)
            base = motion_bg.for_idx(idx)
            out = base.copy() if idx == 0 else blend_rgba_u8(base, layer)
            try:
                enc.stdin.write(out.tobytes())
            except (BrokenPipeError, ValueError) as e:
                raise RuntimeError("视频编码器提前退出：" + str(e))
            frames_done += 1
            if (idx + 1) % 15 == 0 or idx + 1 == total:
                _emit(progress, 0.08 + 0.85 * ((idx + 1) / float(total)),
                      f"快渲 · 透明合成 {idx + 1}/{total} 帧")
        if _read_exact(dec.stdout, 1):
            raise RuntimeError("快渲层帧数多于元数据，请重新烘焙")
    finally:
        try:
            dec.stdout.close()
        except Exception:
            pass
        derr = dec.stderr.read().decode("utf-8", "replace") if dec.stderr else ""
        drc = dec.wait()
        try:
            if enc.stdin:
                enc.stdin.close()
        except Exception:
            pass
        eerr = enc.stderr.read().decode("utf-8", "replace") if enc.stderr else ""
        erc = enc.wait()
    if drc != 0:
        try: out_tmp.unlink(missing_ok=True)
        except Exception: pass
        raise RuntimeError("快渲层解码失败：" + derr[-700:])
    if erc != 0 or not out_tmp.exists() or out_tmp.stat().st_size < 1000:
        try: out_tmp.unlink(missing_ok=True)
        except Exception: pass
        raise RuntimeError("快渲编码失败：" + eerr[-700:])
    os.replace(out_tmp, output_path)
    _emit(progress, 0.99, "写入成片…")
    out_meta = {"width": W, "height": H, "fps": round(fps, 3), "frames_rendered": frames_done,
                "duration": round(duration, 3), "has_audio": has_audio,
                "audio_codec": audio_codec if has_audio else None,
                "size": output_path.stat().st_size, "crf": int(crf), "motion": motion,
                "matting_mode": "baked_pack", "matting_error": "",
                "render_engine": "prebaked_rgba_composite",
                "pack_bake_seconds": meta.get("bake_seconds"), "render_seconds": round(time.time() - t0, 2)}
    _emit(progress, 1.0, "完成")
    return out_meta


def _progress_json_writer(path: str | None):
    if not path:
        return None
    last = {"t": 0.0}

    def cb(pct: float, stage: str):
        now = time.time()
        if now - last["t"] < 0.3 and pct < 1.0:
            return
        last["t"] = now
        _atomic_json(Path(path), {"pct": round(float(pct) * 100.0, 1), "stage": stage, "ts": now})
    return cb


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PianForge prebaked template pack")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bake")
    b.add_argument("--template-dir", required=True)
    b.add_argument("--source", required=True)
    b.add_argument("--progress-json")
    r = sub.add_parser("render")
    r.add_argument("--template-dir", required=True)
    r.add_argument("--background", required=True)
    r.add_argument("--output", required=True)
    r.add_argument("--motion", type=float, default=0.035)
    r.add_argument("--crf", type=int, default=20)
    r.add_argument("--progress-json")
    a = ap.parse_args(argv)
    cb = _progress_json_writer(a.progress_json)
    if a.cmd == "bake":
        out = bake_pack(a.template_dir, a.source, progress=cb)
    else:
        out = render_pack(a.template_dir, a.background, a.output, motion=a.motion, crf=a.crf, progress=cb)
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
