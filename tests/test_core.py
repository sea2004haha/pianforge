"""片炉 PianForge 自动化回归：拆解算法辅助函数、重排渲染、上传与生成接口。

全部用例离线运行：上传配音用本地合成 WAV，不依赖 Edge TTS 网络。
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import FFMPEG, probe, read_wav, save_frame, write_wav  # noqa: E402
from engine.analyze import (  # noqa: E402
    _build_text_tracks,
    _is_noise_track,
    _ocr_sample_indices,
    _same_text_region,
    _text_similarity,
)
from engine.render import ease_out_back, pick_poster_time, pop_state, render_video  # noqa: E402


def _tone(path: Path, dur: float, freq: float = 330.0, amp: float = 0.28):
    sr = 44100
    t = np.arange(int(sr * dur), dtype=np.float32) / sr
    x = amp * np.sin(2 * np.pi * freq * t) * np.minimum(1.0, t / 0.02)
    write_wav(path, x, sr)


def _solid_png(path: Path, size, rgb):
    Image.new("RGB", size, rgb).save(path)


def _sprite(path: Path, size=(24, 28)):
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((1, 1, size[0] - 2, size[1] - 2), fill=(255, 80, 80, 255), outline=(255, 255, 255, 255))
    im.save(path)


def _make_project(root: Path, pid: str = "p_12345678") -> tuple[dict, Path]:
    d = root / pid
    for sub in ("assets/sprites", "assets/audio", "user", "outputs"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    _solid_png(d / "assets/background.jpg", (180, 320), (235, 130, 25))
    _sprite(d / "assets/sprites/s01.png")
    _tone(d / "assets/audio/bgm_tail.wav", 2.0, 220.0, 0.2)
    project = {
        "id": pid, "title": "回归测试参考片", "status": "analyzed",
        "meta": {"width": 180, "height": 320, "duration": 2.2, "fps": 30.0},
        "reference": {"file": "reference.mp4"},
        "background": {"url": "assets/background.jpg"},
        "effects": {"speech_end_sec": 1.1},
        "audio": {"speech_end": 1.1, "bgm_clip": {"url": "assets/audio/bgm_tail.wav"}},
        "texts": [
            {"id": "t01", "text": "旧底字", "source": "base", "t_start": 0.0, "t_end": 0.8,
             "bbox": [20, 20, 140, 34], "cx": 0.5, "cy": 0.12,
             "style": {"fill": "#FFD84A", "stroke": "#231735", "font_size": 30}},
            {"id": "t02", "text": "旧弹字", "source": "event", "t_start": 0.5, "t_end": 1.3,
             "bbox": [30, 145, 120, 34], "cx": 0.5, "cy": 0.48,
             "style": {"fill": "#FFFFFF", "stroke": "#A81818", "font_size": 30}},
        ],
        "sprites": [
            {"id": "s01", "kind": "auto", "url": "assets/sprites/s01.png", "t_start": 0.5,
             "bbox": [130, 30, 24, 28], "orig_bbox": [130, 30, 24, 28], "w": 24, "h": 28,
             "moving": False, "track": [], "event_id": "e01"},
        ],
        "outputs": [], "user_assets": [],
    }
    (d / "project.json").write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
    return project, d


# ---------------------------------------------------------------------------
# 纯函数：文字槽时间线、采样点、噪声过滤、弹出曲线
# ---------------------------------------------------------------------------

def test_ocr_samples_are_aligned_sorted_and_bounded():
    idxs = _ocr_sample_indices(30.0, 8.433, 0, max_frames=16)
    assert idxs[0] == 0 and idxs[-1] == 251
    assert idxs == sorted(set(idxs)) and 12 <= len(idxs) <= 16
    assert all(b > a for a, b in zip(idxs, idxs[1:]))
    idxs2 = _ocr_sample_indices(30.0, 8.433, 7, max_frames=16)
    assert idxs2[0] == 7 and idxs2 == sorted(set(idxs2))
    assert _ocr_sample_indices(30.0, 0.1, 5) == [5]


def test_text_tracks_separate_base_and_event_and_compute_end():
    base_box = [10, 20, 90, 26]
    event_box = [40, 120, 100, 30]
    tail_box = [30, 220, 70, 26]
    samples = [
        {"t": 0.0, "items": [{"text": "开头就有", "score": 0.99, "box": base_box}]},
        {"t": 0.5, "items": [{"text": "开头就有", "score": 0.99, "box": base_box},
                             {"text": "后来弹出", "score": 0.98, "box": event_box}]},
        {"t": 1.0, "items": [{"text": "后来弹出", "score": 0.98, "box": event_box}]},
        {"t": 1.5, "items": []},
        {"t": 2.0, "items": [{"text": "片尾字幕", "score": 0.97, "box": tail_box}]},
    ]
    tracks = _build_text_tracks(samples, duration=2.4, step=0.5)
    by_text = {t["text"]: t for t in tracks}
    assert set(by_text) == {"开头就有", "后来弹出", "片尾字幕"}
    base = by_text["开头就有"]
    assert base["source"] == "base" and base["t_start"] == 0.0
    assert math.isclose(base["t_end"], 0.775, abs_tol=0.002)
    ev = by_text["后来弹出"]
    assert ev["source"] == "event" and ev["t_start"] == 0.5
    assert math.isclose(ev["t_end"], 1.275, abs_tol=0.002)
    tail = by_text["片尾字幕"]
    assert tail["source"] == "event" and tail["t_start"] == 2.0 and tail["t_end"] is None
    # 输出按画面位置 y 从上到下
    assert [t["text"] for t in tracks] == ["开头就有", "后来弹出", "片尾字幕"]


def test_text_similarity_region_and_noise_filter():
    samples = [{"t": 0.0, "items": []}]
    assert samples  # 文档化输入形状
    assert _same_text_region([10, 20, 80, 24], [12, 22, 80, 24])
    assert not _same_text_region([10, 20, 80, 24], [10, 200, 80, 24])
    assert _text_similarity("答案就在下一秒", "答案就在下一秒") == 1.0
    assert _text_similarity("67823天", "67823天") > 0.95
    assert _text_similarity("答案", "完全不同") < 0.6
    assert _is_noise_track({"text": "环", "box": [10, 10, 30, 40], "hits": 1, "score": 0.6, "source": "event"}, 10)
    assert not _is_noise_track({"text": "答案就在下一秒", "box": [30, 100, 240, 50], "hits": 4, "score": 0.99, "source": "event"}, 16)


def test_pop_curve_and_opacity():
    assert pop_state(-0.1) == (0.0, 0.0)
    scale0, opacity0 = pop_state(0.0)
    assert scale0 <= 0.01 and 0 < opacity0 < 0.2
    scale_mid, opacity_mid = pop_state(0.17)
    assert scale_mid > 1.0 and opacity_mid > 0.5
    assert pop_state(0.34) == (1.0, 1.0)
    assert ease_out_back(0.0) == pytest.approx(0.0, abs=1e-12)
    assert ease_out_back(1.0) == pytest.approx(1.0) and ease_out_back(1.5) == 1.0


def test_poster_time_waits_for_delayed_labels_and_all_stickers():
    # 与演示样例相同的形态：大字 4.58s 才弹出并持续到片尾，贴纸在 3.39s / 5.79s 陆续到场
    texts = [{"t": 4.579, "t_end": 10.1}] * 3
    sprites = [{"t": 3.388}, {"t": 5.789}, {"t": 5.789}]
    t = pick_poster_time(10.1, texts, sprites)
    assert t == pytest.approx(6.029, abs=0.02)
    assert t > 5.789 + 0.2, "封面必须等最后一枚贴纸弹稳后再截"
    # 无任何元素时沿用 38% 处的原兜底逻辑
    assert pick_poster_time(8.0, [], []) == pytest.approx(2.2)
    # 有早期底字但 1.6s 后消失：封面不能等到文字结束后的空窗
    early = pick_poster_time(4.0, [{"t": 0.0, "t_end": 1.0}], [])
    assert 0.2 <= early <= 0.98


# ---------------------------------------------------------------------------
# 重排渲染：上传口播 + 同步伸缩 + 槽位/空占位/额外标签/消失窗口
# ---------------------------------------------------------------------------

def test_render_upload_voice_timing_mapping_and_assets(tmp_path):
    project, d = _make_project(tmp_path)
    voice = tmp_path / "voice_upload.wav"
    _tone(voice, 1.6, 330.0)
    new_bg = tmp_path / "new_bg.png"
    _solid_png(new_bg, (180, 320), (25, 95, 230))
    spec = {
        "background": {"kind": "asset", "name": "新背景"}, "_bg_path": str(new_bg),
        "voice": {"provider": "upload", "name": "新配音"}, "_voice_path": str(voice),
        "bgm": {"source": "ref"},
        "labels": ["新开头", "新第二", "额外甲", "额外乙"],
        "sprite_ids": ["s01"], "sync_timing": True, "sfx": True, "duration": 2.2,
        "title": "重排回归", "seed": 7,
    }
    res = render_video(project, d, spec, "test01")
    assert res["id"] == "test01" and res["title"] == "重排回归" and res["seed"] == 7
    assert res["labels"] == ["新开头", "新第二", "额外甲", "额外乙"]
    assert res["text_count"] == 4 and res["sprite_count"] == 1
    # 新口播 1.6s：新收尾=0.24+1.6=1.84；缩放=1.84/1.1≈1.6727
    timing = res["timing"]
    assert timing["mode"] == "voice" and timing["old_speech"] == 1.1
    assert timing["new_voice_end"] == 1.84 and math.isclose(timing["scale"], 1.6727, abs_tol=1e-3)
    scale = timing["scale"]
    w = {x["label"]: x for x in res["text_windows"]}
    assert math.isclose(w["新开头"]["start"], 0.38, abs_tol=0.002)  # base 槽固定在新片头
    assert math.isclose(w["新开头"]["end"], 0.24 + 0.8 * scale, abs_tol=0.004)
    assert math.isclose(w["新第二"]["start"], 0.24 + 0.5 * scale, abs_tol=0.004)
    # 原口播（1.1s）之后结束的事件只随新口播终点平移：1.84 + (1.3 - 1.1)
    assert math.isclose(w["新第二"]["end"], 2.04, abs_tol=0.004)
    # 两条额外文案在口播窗口内均匀铺开
    a0, a1 = 0.24 + 0.18, 1.84 - 0.45
    assert math.isclose(w["额外甲"]["start"], a0, abs_tol=0.004)
    assert math.isclose(w["额外乙"]["start"], a0 + (a1 - a0) * 0.5, abs_tol=0.004)
    assert w["额外甲"]["end"] is None and w["额外乙"]["end"] is None
    # 弹点 = 4 条文字 + 1 个贴纸；配乐在口播结束后接入，余量不足 0.7s 自动延长成片
    assert len(res["pop_times"]) == 5
    assert res["pop_times"] == sorted(res["pop_times"])
    audio = res["audio"]
    assert audio["voice"] is True and audio["bgm"] is True and audio["sfx_count"] == 5
    assert audio["bgm_mode"] == "after_voice" and audio["bgm_vol"] == 0.88
    assert math.isclose(audio["bgm_delay"], 1.72, abs_tol=0.02)
    assert math.isclose(audio["voice_dur"], 1.6, abs_tol=0.03)
    # 口播 1.6s + 0.24 延迟 + 0.9 收尾余量 > 2.2s → 自动延长到 1.6 + 0.24 + 1.2 = 3.04s
    assert res["duration"] == pytest.approx(3.04, abs=0.12)
    assert res["bg"] == "asset" and res["bg_name"] == "新背景"
    out = d / res["url"]
    assert out.exists() and (d / res["poster"]).exists()
    meta = probe(out)
    assert meta["width"] == 180 and meta["height"] == 320 and meta["has_audio"]
    assert abs(meta["fps"] - 30.0) < 0.2 and meta["video_codec"] == "h264" and meta["pix_fmt"] == "yuv420p"
    assert meta["audio_codec"] == "aac" and meta["sample_rate"] == 44100 and meta["channels"] == 2
    assert meta["duration"] == pytest.approx(res["duration"], abs=0.12)
    # 新背景确实生效（t=0.1 尚无文字弹出，取帧以新蓝色为主）
    frame = save_frame(out, 0.1, tmp_path / "check_early.jpg")
    blue = frame[:, :, 0].astype(float).mean()
    red = frame[:, :, 2].astype(float).mean()
    assert blue > red + 40
    # 底槽文字真实出现并在 t_end 后消失：比较同一区域在 0.15s / 1.0s / 1.9s 的像素差
    f_before = save_frame(out, 0.15, tmp_path / "c0.jpg")[18:56, 20:118].astype(np.float32)
    f_during = save_frame(out, 1.0, tmp_path / "c1.jpg")[18:56, 20:118].astype(np.float32)
    f_after = save_frame(out, 1.9, tmp_path / "c2.jpg")[18:56, 20:118].astype(np.float32)
    diff_during = float(np.abs(f_during - f_before).mean())
    diff_after = float(np.abs(f_after - f_before).mean())
    assert diff_during > 6.0 and diff_after < diff_during * 0.45


def test_render_no_voice_keeps_empty_slot_caps_labels_and_silent_mix(tmp_path):
    project, d = _make_project(tmp_path)
    labels = ["只写底槽", ""] + [f"加{i}" for i in range(1, 11)] + ["超限甲", "超限乙"]
    spec = {
        "background": {"kind": "reference"}, "voice": {"provider": "none"},
        "bgm": {"source": "none"}, "labels": labels, "sprite_ids": [],
        "sync_timing": True, "sfx": False, "duration": 2.4, "seed": 11,
    }
    res = render_video(project, d, spec, "test02")
    assert res["timing"]["mode"] == "reference" and res["timing"]["scale"] == 1.0
    assert res["text_count"] == 11 and res["sprite_count"] == 0
    assert res["labels"] == ["只写底槽"] + [f"加{i}" for i in range(1, 11)]
    assert "超限甲" not in res["labels"] and "超限乙" not in res["labels"]
    w = res["text_windows"]
    # 槽 1 保留为空占位：后续额外的“加1”没有被塞进槽 1，而是自动排布
    assert w[0]["label"] == "只写底槽" and math.isclose(w[0]["start"], 0.52, abs_tol=0.002)
    assert math.isclose(w[0]["end"], 0.8, abs_tol=0.002)
    assert w[1]["label"] == "加1" and math.isclose(w[1]["start"], 0.62, abs_tol=0.002)
    assert w[1]["end"] is None and len(w) == 11
    assert all(x["start"] < 2.4 for x in w)
    assert len(res["pop_times"]) == 11
    audio = res["audio"]
    assert audio == {"voice": False, "voice_dur": 0.0, "bgm": False, "bgm_mode": "after_voice",
                     "bgm_vol": 0.85, "bgm_delay": 0.0, "sfx_count": 0, "silent": True}
    out = d / res["url"]
    assert out.exists()
    meta = probe(out)
    assert meta["has_audio"] and meta["audio_codec"] == "aac" and meta["duration"] == pytest.approx(2.4, abs=0.1)
    # 静音轨仍是合法 AAC（可正常被播放器装载）
    sr_check, _ = read_wav(d / "user" / "mix_test02.wav", mono=False)
    assert sr_check.shape[0] == int(2.4 * 44100) and float(np.abs(sr_check).max()) == 0.0


# ---------------------------------------------------------------------------
# Web API：素材上传、参数校验、生成落库
# ---------------------------------------------------------------------------

@pytest.fixture()
def api(tmp_path, monkeypatch):
    import server
    monkeypatch.setattr(server, "DATA_DIR", tmp_path)
    with server.PROJECT_LOCK:
        server.JOBS.clear()
    with TestClient(server.app) as client:
        yield client, server, tmp_path
    with server.PROJECT_LOCK:
        server.JOBS.clear()


def _wait_job(client, jid, timeout=45.0):
    end = time.time() + timeout
    while time.time() < end:
        r = client.get(f"/api/jobs/{jid}")
        assert r.status_code == 200
        j = r.json()
        if j["status"] in ("done", "error"):
            return j
        time.sleep(0.15)
    raise AssertionError(f"任务 {jid} 在 {timeout}s 内未结束")


def test_api_upload_asset_and_generate_end_to_end(api):
    client, server, tmp = api
    pid = "p_12345678"
    project, d = _make_project(tmp, pid)
    bg = tmp / "upload_bg.png"
    _solid_png(bg, (180, 320), (25, 95, 230))
    voice = tmp / "upload_voice.wav"
    _tone(voice, 1.6, 330.0)
    bgm = tmp / "upload_bgm.wav"
    _tone(bgm, 1.5, 520.0, 0.22)
    a_bg = client.post(f"/api/projects/{pid}/assets?kind=bg",
                       files={"file": ("新蓝底.png", bg.read_bytes(), "image/png")})
    a_voice = client.post(f"/api/projects/{pid}/assets?kind=voice",
                          files={"file": ("我的配音.wav", voice.read_bytes(), "audio/wav")})
    a_bgm = client.post(f"/api/projects/{pid}/assets?kind=bgm",
                        files={"file": ("我的配乐.wav", bgm.read_bytes(), "audio/wav")})
    for r, kind in ((a_bg, "bg"), (a_voice, "voice"), (a_bgm, "bgm")):
        assert r.status_code == 200, r.text
        a = r.json()
        assert a["id"].startswith("a_") and a["kind"] == kind and a["size"] > 100
        assert (d / a["url"]).exists()
    bg_id, voice_id, bgm_id = a_bg.json()["id"], a_voice.json()["id"], a_bgm.json()["id"]
    # 错误的素材类型、扩展名和参数都在入队前被拒
    bad = client.post(f"/api/projects/{pid}/assets?kind=voice",
                      files={"file": ("不是音频.png", bg.read_bytes(), "image/png")})
    assert bad.status_code == 400 and "不支持的文件格式" in bad.json()["detail"]
    bad = client.post(f"/api/projects/{pid}/assets?kind=bg",
                      files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert bad.status_code == 400
    bad = client.post(f"/api/projects/{pid}/generate",
                      json={"background": {"asset_id": voice_id}, "voice": {"provider": "none"}})
    assert bad.status_code == 400 and "背景素材不存在" in bad.json()["detail"]
    bad = client.post(f"/api/projects/{pid}/generate",
                      json={"voice": {"provider": "upload", "asset_id": bg_id}})
    assert bad.status_code == 400 and "配音音频不存在" in bad.json()["detail"]
    bad = client.post(f"/api/projects/{pid}/generate", json={"fill": "red"})
    assert bad.status_code == 400 and "#RRGGBB" in bad.json()["detail"]
    # 未拆解项目禁止生成
    p2d = tmp / "p_87654321"
    p2d.mkdir()
    (p2d / "project.json").write_text(json.dumps({"id": "p_87654321", "status": "imported"}), encoding="utf-8")
    r = client.post("/api/projects/p_87654321/generate", json={})
    assert r.status_code == 400 and "请先拆解" in r.json()["detail"]
    # 正常提交：新背景 + 上传配音 + 新配乐 + 新文案
    payload = {
        "background": {"kind": "asset", "asset_id": bg_id},
        "voice": {"provider": "upload", "asset_id": voice_id},
        "bgm": {"source": "asset", "asset_id": bgm_id},
        "labels": ["新蓝底第一句", "", "第三条", 4][:4],
        "sprite_ids": ["s01", "不存在"], "hook_text": "", "title": "接口新片",
        "sfx": True, "sync_timing": True, "duration": 2.2, "seed": 42,
        "text_size_scale": 9, "fill": "#112233", "stroke": "#ffffff",
        "_internal": "不能进入公开配方",
    }
    r = client.post(f"/api/projects/{pid}/generate", json=payload)
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["kind"] == "generate" and job["project_id"] == pid and job["id"].startswith("j_")
    # 运行中的项目再提交生成 → 409
    conflict = client.post(f"/api/projects/{pid}/generate", json=payload)
    assert conflict.status_code == 409 and "生成任务" in conflict.json()["detail"]
    done = _wait_job(client, job["id"])
    assert done["status"] == "done", done.get("error")
    assert done["pct"] == 100
    res = done["result"]
    assert res["title"] == "接口新片" and res["seed"] == 42
    assert res["width"] == 180 and res["height"] == 320
    assert res["text_count"] == 3 and res["sprite_count"] == 1
    assert res["labels"] == ["新蓝底第一句", "第三条", "4"]
    assert res["timing"]["mode"] == "voice"
    assert res["audio"]["voice"] and res["audio"]["bgm"] and res["audio"]["sfx_count"] == len(res["pop_times"])
    assert res["bg"] == "asset" and res["bg_name"] == "新蓝底.png"
    assert res["audio"]["bgm_mode"] == "from_start" and res["audio"]["bgm_vol"] == 0.52
    assert (d / res["url"]).exists() and (d / res["poster"]).exists()
    assert probe(d / res["url"])["has_audio"] and probe(d / res["url"])["width"] == 180
    spec = res["spec"]
    assert not any(k.startswith("_") for k in spec)
    assert spec["background"]["kind"] == "asset" and "asset_id" not in spec["background"]
    assert spec["voice"]["name"] == "我的配音.wav" and "asset_id" not in spec["voice"]
    assert spec["bgm"]["source"] == "asset" and spec["bgm"]["name"] == "我的配乐.wav"
    assert spec["sprite_ids"] == ["s01"] and spec["text_size_scale"] == 1.8
    # 两次请求只成功一次：项目上只多出一条成片
    fresh = json.loads((d / "project.json").read_text(encoding="utf-8"))
    assert len(fresh["outputs"]) == 1 and fresh["outputs"][0]["id"] == res["id"]
    summary = client.get(f"/api/projects/{pid}").json()
    assert len(summary["outputs"]) == 1 and summary["status"] == "analyzed"
    listed = next(x for x in client.get("/api/projects").json()["projects"] if x["id"] == pid)
    assert listed["first_output"]["id"] == res["id"] and listed["output_count"] == 1
    # 所有公开 spec 字段都是合法 JSON（落盘可回读）
    assert json.loads(json.dumps(fresh, ensure_ascii=False))["outputs"][0]["spec"]["title"] == "接口新片"


def test_api_upload_empty_and_unknown_project(api):
    client, server, tmp = api
    pid = "p_12345678"
    _make_project(tmp, pid)
    r = client.post(f"/api/projects/{pid}/assets?kind=bg",
                    files={"file": ("空.png", b"", "image/png")})
    assert r.status_code == 400 and "空的" in r.json()["detail"]
    r = client.post("/api/projects/p_deadbeef/assets?kind=bg",
                    files={"file": ("a.png", b"\x89PNG", "image/png")})
    assert r.status_code == 404
    r = client.post("/api/projects/p_12345678/generate", json={"duration": "很长"})
    assert r.status_code == 400 and "duration" in r.json()["detail"]
    r = client.post("/api/projects/p_12345678/generate", json={"labels": "不是数组"})
    assert r.status_code == 400 and "数组" in r.json()["detail"]


def test_api_import_folder_reports_new_ids_and_skips_duplicates(api):
    client, server, tmp = api
    folder = tmp / "vids"
    folder.mkdir()
    first = folder / "a.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0x204060:s=180x320:d=0.8:r=24",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(first)],
        check=True, timeout=30,
    )
    shutil.copyfile(first, folder / "b.mp4")
    r = client.post("/api/projects/import-folder", json={"path": str(folder)})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["count"] == 2 and len(data["new_ids"]) == 2 and len(set(data["new_ids"])) == 2
    assert len(data["projects"]) == 2 and all(p["status"] == "imported" for p in data["projects"])
    project_dirs = [d for d in tmp.iterdir() if d.is_dir() and d.name.startswith("p_")]
    assert len(project_dirs) == 2
    # 再导入同一文件夹：项目仍在列表里，但没有新项目，界面不会重复触发自动拆解
    r2 = client.post("/api/projects/import-folder", json={"path": str(folder)})
    data2 = r2.json()
    assert r2.status_code == 200 and data2["count"] == 2 and data2["new_ids"] == []
    assert len([d for d in tmp.iterdir() if d.is_dir() and d.name.startswith("p_")]) == 2


def test_api_analyze_jobs_are_serialized(api, monkeypatch):
    client, server, tmp = api
    pids = ["p_aaaaaaaa", "p_bbbbbbbb"]
    for pid in pids:
        _make_project(tmp, pid)
    release = threading.Event()
    started = threading.Event()
    state = {"active": 0, "max": 0}
    guard = threading.Lock()

    def fake_analyze(project, project_dir, progress=None):
        with guard:
            state["active"] += 1
            state["max"] = max(state["max"], state["active"])
            started.set()
        try:
            assert release.wait(timeout=8), "测试未释放 analyze 阻塞"
            project["status"] = "analyzed"
            return project
        finally:
            with guard:
                state["active"] -= 1

    monkeypatch.setattr(server, "analyze_video", fake_analyze)
    j1 = client.post(f"/api/projects/{pids[0]}/analyze").json()
    assert started.wait(timeout=3), "第一条拆解任务未开始"
    j2 = client.post(f"/api/projects/{pids[1]}/analyze").json()
    # 第二条必须等第一条释放引擎锁：处于排队状态，active 仍为 1
    queued = None
    for _ in range(120):
        cur = client.get(f"/api/jobs/{j2['id']}").json()
        if cur.get("stage") == "排队等待":
            queued = cur
            break
        time.sleep(0.05)
    assert queued is not None, "第二条分析任务没有进入排队状态"
    assert state["active"] == 1 and state["max"] == 1
    release.set()
    try:
        r1 = _wait_job(client, j1["id"], timeout=15)
        r2 = _wait_job(client, j2["id"], timeout=15)
    finally:
        release.set()
    assert r1["status"] == "done" and r2["status"] == "done", (r1, r2)
    assert state["max"] == 1, "拆解任务并发进入引擎，应串行执行"
    for pid in pids:
        assert client.get(f"/api/projects/{pid}").json()["status"] == "analyzed"
