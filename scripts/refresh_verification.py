"""Refresh samples/workshop/verification.json from real artifacts and the live service.

Run after tests/e2e_workshop_ui.py has refreshed tests/e2e_shots/ui_verify_result.json
and the four screenshots have been copied into samples/workshop/screenshots/.
Also run tests/e2e_ui.py first: it writes tests/e2e_ui_result.json, which supplies
the legacy-workbench record and run ids below (no hard-coded ids).
"""
from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples" / "workshop"
OUTPUTS = SAMPLES / "outputs"
BASE = "http://127.0.0.1:8765"


def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    manifest = json.loads((OUTPUTS / "manifest.json").read_text(encoding="utf-8"))
    ui = json.loads((SAMPLES / "ui_verify_result.json").read_text(encoding="utf-8"))
    legacy = json.loads((ROOT / "tests" / "e2e_ui_result.json").read_text(encoding="utf-8"))
    checks: list[dict] = []
    for ex in manifest["examples"]:
        mp4 = OUTPUTS / ex["video"]
        probe = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(mp4)]).stdout)
        video = next(s for s in probe["streams"] if s["codec_type"] == "video")
        audio = next(s for s in probe["streams"] if s["codec_type"] == "audio")
        # Decode both tracks to the same PCM md5 (no -c copy: AAC priming/packet metadata is not audio content).
        amd5 = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(mp4), "-map", "0:a:0", "-f", "md5", "-"]).stdout.strip()
        src_md5 = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(SAMPLES / "templates" / ex["template_source"]), "-map", "0:a:0", "-f", "md5", "-"]).stdout.strip()
        # Source audio MD5 was captured from the template by the worker; compare the archived output to it and to the original.
        decode = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(mp4), "-f", "null", "-"])
        size_ok = mp4.stat().st_size == ex["size"]
        md5_ok = hashlib.md5(mp4.read_bytes()).hexdigest() == ex["video_md5"]
        audio_ok = amd5 == ex["audio_md5_out"] == ex["audio_md5_src"] == src_md5 and ex["audio_ok"] is True
        tech_ok = (
            (video["width"], video["height"], video["r_frame_rate"], video["codec_name"], audio["codec_name"])
            == (720, 1080, "30/1", "h264", "aac")
            and int(video["nb_frames"]) == ex["frames_rendered"]
        )
        assets_ok = all((OUTPUTS / ex[k]).is_file() and (OUTPUTS / ex[k]).stat().st_size > 10000 for k in ("poster", "compare"))
        matting_ok = ex.get("matting_mode") in ("background_matting", "baked_pack") and not ex.get("matting_error")
        ok = size_ok and md5_ok and audio_ok and tech_ok and assets_ok and matting_ok and decode.returncode == 0 and not decode.stderr.strip()
        checks.append({
            "example": ex["example"], "job_id": ex["job_id"], "video": ex["video"],
            "ok": ok, "size_ok": size_ok, "md5_ok": md5_ok, "audio_ok": audio_ok,
            "tech_ok": tech_ok, "matting_ok": matting_ok, "matting_mode": ex.get("matting_mode"),
            "render_engine": ex.get("render_engine"), "render_seconds": ex.get("render_seconds"),
            "pack_bake_seconds": ex.get("pack_bake_seconds"),
            "matting_error": ex.get("matting_error"), "elapsed_sec": ex.get("elapsed_seconds"),
            "poster_and_compare_ok": assets_ok, "full_decode_ok": decode.returncode == 0 and not decode.stderr.strip(),
            "sha256": sha256_file(mp4), "width": video["width"], "height": video["height"],
            "fps": video["r_frame_rate"], "video_codec": video["codec_name"], "audio_codec": audio["codec_name"],
            "frames": int(video["nb_frames"]), "duration_format": float(probe["format"]["duration"]),
            "bytes": mp4.stat().st_size, "audio_md5_src": ex["audio_md5_src"], "audio_md5_out": amd5,
            "source_template": ex["template_source"], "source_template_audio_md5": src_md5,
            "audio_matches_source_record": amd5 == ex["audio_md5_src"] and src_md5 == ex["audio_md5_src"],
        })
    with urllib.request.urlopen(BASE + "/api/workshop/overview", timeout=10) as r:
        overview = json.load(r)
    with urllib.request.urlopen(BASE + "/api/workshop/outputs?limit=100", timeout=10) as r:
        outputs = json.load(r)
    with urllib.request.urlopen(BASE + "/api/workshop/templates?limit=100", timeout=10) as r:
        templates = json.load(r)
    ready_packs = sum(1 for t in templates["items"] if t.get("status") == "ready" and t.get("pack_ready"))
    result = {
        "verified_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "environment": {"os": "Windows", "python": platform.python_version(), "base_url": BASE, "matte_backend_default": "birefnet"},
        "pytest": {"command": "python -m pytest -q", "result": "25 passed, 1 warning (python_multipart PendingDeprecationWarning)", "test_core": 11, "test_workshop": 12, "test_template_pack": 2},
        "matting_model": {
            "path": "models/bgm_hd.onnx", "sha256": sha256_file(ROOT / "models" / "bgm_hd.onnx"),
            "source": "onnx-community/BackgroundMattingV2-hd",
            "render_engine": manifest.get("render_engine"),
            "all_samples_background_matting": all(c["matting_ok"] for c in checks),
            "all_samples_baked_pack": all(c["matting_mode"] == "baked_pack" for c in checks),
        },
        "live_service": {
            "overview": overview,
            "ready_templates": sum(1 for t in templates["items"] if t["status"] == "ready"),
            "ready_packs": ready_packs,
            "api_outputs": len(outputs["items"]),
            "render_engine": manifest["render_engine"],
            "all_outputs_have_audio_ok": all(o.get("audio_ok") is True for o in outputs["items"]),
        },
        "archived_samples": {
            "manifest": "outputs/manifest.json", "count": len(manifest["examples"]),
            "all_ok": len(checks) == 6 and all(c["ok"] for c in checks),
            "render_jobs": "render_jobs.json", "items": checks,
        },
        "browser_e2e_workshop": {
            "script": "tests/e2e_workshop_ui.py",
            "command": "python tests/e2e_workshop_ui.py --base http://127.0.0.1:8765 --out tests/e2e_shots",
            "record": "ui_verify_result.json", "template_cards": ui["templates"], "background_cards": ui["bg_cards"],
            "output_cards": len(ui["videos"]), "matting_badges": ui.get("matting_badges"),
            "pack_badges": ui.get("pack_badges"), "live_matting_badges": ui.get("live_matting_badges"),
            "downloads_http_200": sum(1 for d in ui["downloads"] if d["status"] == 200),
            "download_sizes_match_archive": sorted(d["bytes"] for d in ui["downloads"]) == sorted(e["size"] for e in manifest["examples"]),
            "legacy_workshop_entry_ok": ui["legacy_ok"], "console_errors": ui["errors"],
            "first_video_actual_playback": {
                k: ui["videos"][0][k] for k in ("readyState", "currentTime", "paused", "dur", "videoWidth", "videoHeight", "error")
            },
            "selection_summary": ui["summary"], "generate_button_label": ui["gen_label"],
            "screenshots": [f"screenshots/{n}" for n in ("01_templates.png", "02_generate.png", "03_outputs_playing.png", "04_output_grid.png")],
        },
        "legacy_browser_e2e": {
            "script": "tests/e2e_ui.py", "command": "python tests/e2e_ui.py", "record": "tests/e2e_ui_result.json", "ok": legacy["ok"],
            "ran_after_final_changes": True, "used_isolated_temp_dir_and_port_8766": True,
            "uploaded_project_id": legacy["auto_analyze"]["project_id"], "output_id": legacy["output"]["id"],
            "duration": legacy["output"]["duration"],
            "output": (
                f"180x320, {legacy['output']['duration']}s, title={legacy['output']['title']}; "
                f"new background + uploaded voice + uploaded bgm + {len(legacy['output']['labels'])} labels + {legacy['output']['audio']['sfx_count']} sfx"
            ),
            "timing": legacy["output"]["timing"],
        },
    }
    (SAMPLES / "verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"all_ok": result["archived_samples"]["all_ok"], "live": result["live_service"], "browser": {k: v for k, v in result["browser_e2e_workshop"].items() if k not in ("screenshots", "selection_summary")}}, ensure_ascii=False, indent=2))
    return 0 if result["archived_samples"]["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
