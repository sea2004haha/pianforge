"""片炉 PianForge · 模板准备 / 换背景渲染子进程入口。

由 server 的 WorkshopService 以独立 Python 子进程调用，隔离 CPU 密集任务，
并通过 progress JSON 把进度回传给服务端；服务端轮询进度文件更新 UI。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import imwrite_unicode, probe  # noqa: E402
from engine.template import (  # noqa: E402
    BGM_PATH,
    audio_md5,
    extract_template_assets,
    render_replaced,
)
from engine.template_pack import (  # noqa: E402
    bake_pack,
    load_pack,
    pack_dir_for,
    render_pack,
)


def _atomic_json(path: str | Path, data: dict):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    # 服务端每 0.3 秒读取一次进度文件；Windows 上读取瞬间 os.replace 可能报
    # PermissionError，重试即可，不能因此丢掉整条模板的准备结果。
    for attempt in range(40):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            if attempt == 39:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass
                raise
            time.sleep(0.03)


def _progress_writer(progress_path: str | Path):
    last = {"t": 0.0}

    def cb(pct: float, stage: str):
        now = time.time()
        if now - last["t"] < 0.25 and pct < 1.0:
            return
        last["t"] = now
        _atomic_json(progress_path, {"pct": round(float(pct) * 100.0, 1), "stage": stage, "ts": now})

    return cb


def _make_poster(video: str | Path, out_path: str | Path, quality: int = 92) -> bool:
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(video))
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total > 1:
            cap.set(cv2.CAP_PROP_POS_FRAMES, min(total - 1, int(total * 0.52)))
        ok, frame = cap.read()
        if not ok and total > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
        if not ok:
            return False
        return bool(imwrite_unicode(p, frame, [cv2.IMWRITE_JPEG_QUALITY, quality]))
    finally:
        cap.release()


def run_extract(args) -> dict:
    tdir = Path(args.template_dir)
    tdir.mkdir(parents=True, exist_ok=True)
    video = Path(args.video)
    progress = _progress_writer(args.progress)
    progress(0.01, "检查源视频…")
    src_meta = probe(video)
    progress(0.03, "读取干净底帧…")
    info = extract_template_assets(
        video, tdir, backend=os.environ.get("PIANFORGE_MATTE_BACKEND", "auto"),
        clean_plate=0.0, progress=progress, force=True,
    )
    progress(0.94, "核对音轨与源数据…")
    info = dict(info)
    info.update({
        "source_width": int(src_meta.get("width") or info.get("width") or 0),
        "source_height": int(src_meta.get("height") or info.get("height") or 0),
        "source_size": int(video.stat().st_size) if video.exists() else 0,
        "has_audio": bool(src_meta.get("has_audio")),
        "audio_codec": src_meta.get("audio_codec"),
        "audio_md5_src": audio_md5(video) if src_meta.get("has_audio") else "",
        "source_video": str(video),
        "prepared_at": time.time(),
        "pack_ready": False, "pack_error": "",
    })
    # 模板只做一次重活：首帧分析完成后顺手把整条透明叠加层烘成预制快渲包。
    # 失败不影响模板可用（生成时会自动回退实时 BGM）；需要快速准备可设 PIANFORGE_PACK_BAKE=0。
    if os.environ.get("PIANFORGE_PACK_BAKE", "1") != "0":
        if BGM_PATH.exists():
            progress(0.30, "预制快渲层 · 开始一次性烘焙…")
            try:
                pack = bake_pack(
                    tdir, video, src_meta=src_meta,
                    progress=lambda p, s: progress(0.30 + 0.66 * float(p), s),
                )
                info.update({
                    "pack_ready": True, "pack_error": "", "pack_bake_seconds": pack.get("bake_seconds"),
                    "pack_bytes": int(pack.get("foreground_bytes") or 0), "render_mode": "pack",
                })
            except Exception as e:
                info.update({"pack_ready": False, "pack_error": ("预制快渲层失败：" + str(e))[:240], "render_mode": "live"})
        else:
            info.update({"pack_error": "未找到 BGM HD 模型，未烘焙快渲层", "render_mode": "live"})
    _atomic_json(tdir / "matte_meta.json", info)
    progress(1.0, "模板准备完成")
    return {"ok": True, "meta": info}


def audio_validation(src_meta: dict, audio_ref: Path, output_path: Path) -> dict:
    """Distinguish a deliberately trackless video from failed audio verification."""
    if not src_meta.get("has_audio"):
        unexpected_audio = bool(probe(output_path).get("has_audio"))
        return {"audio_ok": False if unexpected_audio else None,
                "audio_status": "mismatch" if unexpected_audio else "no_audio",
                "audio_md5_src": "", "audio_md5_out": ""}
    src_md5 = audio_md5(audio_ref)
    out_md5 = audio_md5(output_path)
    matched = bool(src_md5) and src_md5 == out_md5
    return {"audio_ok": matched, "audio_status": "matched" if matched else "mismatch",
            "audio_md5_src": src_md5, "audio_md5_out": out_md5}


def run_render(args) -> dict:
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    progress = _progress_writer(args.progress)
    t0 = time.time()
    progress(0.01, "启动换背景渲染…")
    template_dir = Path(spec["template_dir"])
    source_video = Path(spec["source_video"])
    output_path = Path(spec["output_path"])
    poster_path = Path(spec["poster_path"])
    bg_path = Path(spec["background_path"])
    info_path = template_dir / "matte_meta.json"
    src_meta = {}
    if info_path.exists():
        try:
            src_meta = json.loads(info_path.read_text(encoding="utf-8"))
        except Exception:
            src_meta = {}
    if not src_meta.get("width") or not src_meta.get("height"):
        src_meta = probe(source_video)
    motion = float(spec.get("motion", 0.035))
    crf = int(spec.get("crf", 20))
    pack = load_pack(template_dir)
    audio_ref = source_video
    if pack and (not src_meta.get("width") or not src_meta.get("height")):
        src_meta.update({"width": pack.get("width"), "height": pack.get("height"),
                         "fps": pack.get("fps"), "duration": pack.get("duration")})
    if pack:
        progress(0.02, "快渲 · 命中预制透明层，跳过逐帧抠像…")
        meta = render_pack(template_dir, bg_path, output_path, motion=motion, crf=crf,
                           preset="veryfast", progress=progress)
        if pack.get("has_audio") and pack.get("audio_file"):
            audio_ref = pack_dir_for(template_dir) / str(pack["audio_file"])
    else:
        progress(0.02, "未找到预制快渲层，使用实时抠像渲染…")
        meta = render_replaced(
            template_dir, source_video, bg_path, output_path,
            src_meta=src_meta, motion=motion, crf=crf, preset="veryfast", progress=progress,
        )
    progress(0.97, "校验音轨并生成封面…")
    poster_ok = _make_poster(output_path, poster_path)
    audio = audio_validation(src_meta, audio_ref, output_path)
    result = {
        "ok": True,
        "meta": meta,
        "elapsed": round(time.time() - t0, 2),
        **audio,
        "poster_ok": poster_ok,
        "motion": motion,
        "noise_floor": 2.5,
        "crf": crf,
    }
    progress(1.0, "成片完成")
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PianForge workshop worker")
    ap.add_argument("--mode", choices=["extract", "render"], required=True)
    ap.add_argument("--progress", required=True)
    ap.add_argument("--result", required=True)
    ap.add_argument("--template-dir")
    ap.add_argument("--video")
    ap.add_argument("--spec")
    args = ap.parse_args(argv)
    try:
        if args.mode == "extract":
            out = run_extract(args)
        else:
            out = run_render(args)
        _atomic_json(args.result, out)
        return 0
    except Exception as e:
        _atomic_json(args.result, {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-4000:]})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
