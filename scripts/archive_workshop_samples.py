"""把一次真实工坊渲染结果归档为测试样例（视频 / 封面 / 三联对照 / manifest.json）。

用法（先启动服务并完成 samples/workshop/render_jobs.json 所列任务）：
    python scripts/archive_workshop_samples.py --base http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import time
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
JOBS = ROOT / "samples" / "workshop" / "render_jobs.json"
OUT = ROOT / "samples" / "workshop" / "outputs"
BACKGROUNDS = ROOT / "samples" / "backgrounds"


def get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def get_bytes(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()


def cover(im: Image.Image, size: tuple[int, int]) -> Image.Image:
    im = im.convert("RGB")
    w, h = im.size
    tw, th = size
    s = max(tw / w, th / h)
    nw, nh = max(tw, int(round(w * s))), max(th, int(round(h * s)))
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    x, y = (nw - tw) // 2, (nh - th) // 2
    return im.crop((x, y, x + tw, y + th))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    jobs = json.loads(JOBS.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)

    examples = []
    for spec in jobs:
        job = get_json(f"{base}/api/workshop/jobs/{spec['job_id']}")
        assert job.get("status") == "done", (spec["example"], job.get("status"))
        assert len(job.get("items", [])) == 1
        item = job["items"][0]
        assert item.get("status") == "done" and item.get("audio_ok") is True, item
        n = int(spec["example"])
        stem = f"example_{n:02d}"
        video_path = OUT / f"{stem}.mp4"
        poster_path = OUT / f"{stem}_poster.jpg"
        compare_path = OUT / f"{stem}_compare.jpg"

        video = get_bytes(base + item["output_url"])
        poster = get_bytes(base + item["poster_url"])
        assert len(video) > 100_000 and len(poster) > 10_000
        video_path.write_bytes(video)
        Image.open(io.BytesIO(poster)).convert("RGB").save(poster_path, quality=92)

        clean_path = ROOT / "data" / "workshop" / "templates" / spec["template_id"] / "clean.jpg"
        bg_path = BACKGROUNDS / spec["background_source"]
        tile = (360, 540)
        a = cover(Image.open(clean_path), tile)
        b = cover(Image.open(io.BytesIO(poster)), tile)
        c = cover(Image.open(bg_path), tile)
        gap = 12
        sheet = Image.new("RGB", (tile[0] * 3 + gap * 2, tile[1]), (245, 245, 245))
        sheet.paste(a, (0, 0)); sheet.paste(b, (tile[0] + gap, 0)); sheet.paste(c, (tile[0] * 2 + gap * 2, 0))
        sheet.save(compare_path, quality=90)

        fps = float(item.get("fps") or 30.0)
        dur = float(item.get("duration") or 0)
        mode = item.get("matting_mode") or ""
        if mode == "baked_pack":
            render_engine = "template_pack.render_pack / prebaked FFV1 RGBA composite + libx264"
        elif mode == "background_matting":
            render_engine = "composite_matted / BGM matte + crisp-overlay salvage"
        else:
            render_engine = "transfer_overlays / classic whole-frame replacement"
        examples.append({
            "example": n, "job_id": job["id"],
            "job_title": f"示例 {n:02d} · {item.get('template_name') or ''} → {item.get('background_name') or ''}",
            "template_id": spec["template_id"], "template_name": item.get("template_name") or "",
            "template_source": spec["template_source"],
            "background_id": spec["background_id"], "background_name": item.get("background_name") or "",
            "background_source": spec["background_source"],
            "video": video_path.name, "poster": poster_path.name, "compare": compare_path.name,
            "width": item.get("width"), "height": item.get("height"), "fps": fps,
            "duration": dur, "frames_rendered": int(item.get("frames") or round(dur * fps)),
            "size": len(video), "motion": float(job.get("motion") if job.get("motion") is not None else item.get("motion") or 0.035),
            "audio_ok": item.get("audio_ok"), "audio_md5_src": item.get("audio_md5_src"),
            "audio_md5_out": item.get("audio_md5_out"), "video_md5": hashlib.md5(video).hexdigest(),
            "elapsed_seconds": item.get("elapsed"),
            "render_seconds": item.get("render_seconds"),
            "pack_bake_seconds": item.get("pack_bake_seconds"),
            "matting_mode": item.get("matting_mode") or "",
            "matting_error": item.get("matting_error") or "",
            "render_engine": render_engine,
        })
        print(f"archived {stem}: {video_path.stat().st_size} bytes, {dur}s, audio_ok={item.get('audio_ok')}")

    engines = {e["render_engine"] for e in examples}
    manifest = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "output_spec": "720x1080 / 30fps / H.264 + AAC / faststart",
        "render_engine": (examples[0]["render_engine"] if len(engines) == 1 else "mixed / see per-example render_engine"),
        "matting_model": "models/bgm_hd.onnx" if any(e["matting_mode"] in ("background_matting", "baked_pack") for e in examples) else "",
        "templates": 6, "backgrounds": 6, "examples": examples,
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"manifest written: {len(examples)} examples")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
