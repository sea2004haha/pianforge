"""换背景工坊（Workshop）自动化回归。

覆盖：
  - transfer_overlays / composite_residual：整帧换底（原片主体/旧背景一起替换）、不透明贴纸保色补洞、
    半透明层仿射迁移、薄条/镂空条迁移、压缩级噪声不把旧主体带回来；
  - render_replaced 真实 FFmpeg 全流程（整帧换底 + 原片主体消失 + 保留后加贴纸 + 原音轨 PCM MD5 不变）；
  - WorkshopService 的背景/模板导入去重、未就绪拦截、笛卡尔积任务与批量上限。

全部离线运行，不下载模型、不调用网络、不需要真实素材库。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi import HTTPException
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import FFMPEG, probe, write_wav, imread_unicode, imwrite_unicode  # noqa: E402
from engine import workshop_api  # noqa: E402
from engine import template as template_module  # noqa: E402
from engine.template import BGM_PATH, audio_md5, composite_matted, composite_residual, render_replaced  # noqa: E402
from engine.workshop_api import WorkshopService  # noqa: E402


# ---------------------------------------------------------------------- 合成算法
def _textured(h: int, w: int, seed: int = 7) -> np.ndarray:
    """有结构、有明暗变化的旧背景（让局部相关性有区分度）。"""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    base = 70 + 55 * np.sin(xx / 7.0) * np.cos(yy / 9.0)
    noise = rng.normal(0, 10, (h, w)).astype(np.float32)
    g = np.clip(base + noise, 0, 255).astype(np.uint8)
    return np.dstack([g, np.clip(g.astype(np.int16) + 18, 0, 255).astype(np.uint8), g])


def _new_base(h: int = 160, w: int = 120) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    b = np.zeros((h, w, 3), np.uint8)
    b[..., 0] = np.clip(190 + 30 * xx / w, 0, 255).astype(np.uint8)      # 蓝
    b[..., 1] = np.clip(55 + 30 * yy / h, 0, 255).astype(np.uint8)       # 绿
    b[..., 2] = np.clip(25 + 20 * xx / w, 0, 255).astype(np.uint8)       # 红
    return b


def test_unchanged_and_tiny_noise_keep_new_base():
    clean = _textured(160, 120)
    new = _new_base()
    assert np.array_equal(composite_residual(new, clean, clean.copy()), new)
    # 亚阈值扰动（|Δ|≤2）：不触发叠加层迁移，保持严格的新底图
    rng = np.random.default_rng(1)
    noisy = np.clip(clean.astype(np.int16) + rng.integers(-2, 3, clean.shape), 0, 255).astype(np.uint8)
    out = composite_residual(new, clean, noisy, noise_floor=6.5)
    assert np.array_equal(out, new)


def test_old_subject_and_background_are_replaced_even_with_compression_noise():
    """原片里的圆形主体是旧背景的一部分：新帧只带压缩级噪声时也必须整片换掉。"""
    clean = _textured(160, 120, seed=13)
    cv2.circle(clean, (60, 84), 34, (245, 245, 245), thickness=cv2.FILLED)   # 旧片里的「主体」
    new = _new_base()
    rng = np.random.default_rng(21)
    noisy = np.clip(clean.astype(np.int16) + rng.integers(-5, 6, clean.shape), 0, 255).astype(np.uint8)
    out = composite_residual(new, clean, noisy)
    # 旧主体/旧底不能以任何整块形态留下：输出与纯新底非常接近（回归把噪声级差异压回去）
    err = np.abs(out.astype(np.int16) - new.astype(np.int16))
    assert float(err.mean()) < 2.0
    assert float(err[50:118, 26:94].mean()) < 2.5
    # 旧圆主体中心不再是白色
    assert int(out[84, 60].astype(np.int16).min()) < 120


def test_opaque_sticker_keeps_original_pixels_and_fills_same_color_hole():
    clean = _textured(160, 120)
    new = _new_base()
    frame = clean.copy()
    # 不透明贴纸：洋红外圈 + 与新底图同色的内洞（旧实现会把内洞抠穿/漏出蓝洞）
    cv2.circle(frame, (58, 82), 34, (210, 30, 235), thickness=cv2.FILLED)
    cv2.circle(frame, (58, 82), 13, (205, 60, 34), thickness=cv2.FILLED)
    frame[58:66, 44:56] = (240, 240, 240)   # 贴纸内部白色高光（与 clean 无关）
    frame[66:72, 48:56] = (245, 245, 245)   # 同色小碎块
    out = composite_residual(new, clean, frame)
    # 不透明贴纸本体：100% 原帧像素，内部同色洞/高光/碎块都在
    for x, y in [(58, 82), (58, 73), (48, 60), (52, 69), (38, 82)]:
        assert np.array_equal(out[y, x], frame[y, x]), (x, y, out[y, x], frame[y, x])
    # 贴纸外（远离边缘）严格是新底图
    assert np.array_equal(out[140:155, 5:20], new[140:155, 5:20])
    assert np.array_equal(out[5:20, 95:115], new[5:20, 95:115])
    # 不把旧背景主体纹理整块搬过来：贴纸外的底图来自 new
    changed_on_new = np.any(out != new, axis=2)
    assert changed_on_new.mean() < 0.22


def test_translucent_overlay_is_transferred_onto_new_base_not_kept_as_old_pixels():
    clean = _textured(160, 120, seed=11)
    new = _new_base()
    frame = clean.copy()
    x0, y0, x1, y1 = 16, 24, 96, 64
    # 半透明白色板：F = 0.68*C + 0.32*245；迁到新底应输出 0.68*B + 0.32*245，而不是保留旧底
    overlay = (0.68 * clean.astype(np.float32) + 0.32 * 245.0)
    frame[y0:y1, x0:x1] = np.clip(overlay[y0:y1, x0:x1], 0, 255).astype(np.uint8)
    out = composite_residual(new, clean, frame)
    expect = np.clip(0.68 * new.astype(np.float32) + 0.32 * 245.0, 0, 255)
    got = out[y0 + 6:y1 - 6, x0 + 6:x1 - 6].astype(np.float32)
    assert float(np.abs(got - expect[y0 + 6:y1 - 6, x0 + 6:x1 - 6]).mean()) < 6.0
    # 与「直接保留原帧」明显不同，证明确实换到了新底
    assert float(np.abs(got - frame[y0 + 6:y1 - 6, x0 + 6:x1 - 6]).mean()) > 15.0
    assert np.array_equal(out[100:, :], new[100:, :])


def test_wide_perforated_film_strip_is_transferred_with_holes_showing_new_base():
    clean = _textured(160, 120, seed=3)
    new = _new_base()
    frame = clean.copy()
    # 横贯全幅的镂空装饰条：上下两条轨 + 竖向齿桥，面积低于包围盒 70%，宽高比 > 5.5
    for yy in (40, 41, 42, 43, 50, 51, 52, 53):
        frame[yy, :] = (235, 235, 235)
    for xx in range(6, 120, 16):
        frame[40:54, xx:xx + 3] = (235, 235, 235)
    out = composite_residual(new, clean, frame)
    # 实心轨与竖桥是后加的界面条：亮色保留（细轨边界可走仿射模型，容差 10）；
    # 镂空孔里是新底，不带走旧场景
    for x, y in [(10, 41), (60, 42), (100, 52), (118, 40)]:
        assert int(np.abs(out[y, x].astype(np.int16) - frame[y, x].astype(np.int16)).max()) <= 10, (x, y)
    assert np.array_equal(out[47, 8], frame[47, 8])
    assert np.array_equal(out[47, 38], frame[47, 38])
    assert np.array_equal(out[47, 10], new[47, 10])
    assert np.array_equal(out[46, 20], new[46, 20])
    assert np.array_equal(out[80:, :], new[80:, :])


def test_light_glow_transfers_on_new_base():
    clean = _textured(160, 120, seed=5)
    new = _new_base()
    frame = clean.astype(np.int16) + 1
    # 一片轻微变亮的区域（区域 |Δ|=5：>noise_floor=2.5 但 <overlay_floor=6）：走残差转移
    frame[100:112, 30:60] += 4
    frame = np.clip(frame, 0, 255).astype(np.uint8)
    out = composite_residual(new, clean, frame, noise_floor=2.5, overlay_floor=6.0)
    diff = out.astype(np.int16) - new.astype(np.int16)
    # 在区域内：out = new + (frame - clean)，且没有被饱和到 255 的通道上应等于该残差
    region_new = new[100:112, 30:60].astype(np.int16)
    region_d = frame[100:112, 30:60].astype(np.int16) - clean[100:112, 30:60].astype(np.int16)
    expect = np.clip(region_new + region_d, 0, 255)
    assert np.array_equal(out[100:112, 30:60], expect.astype(np.uint8))
    assert np.array_equal(out[0:30, 0:20], new[0:30, 0:20])


# ---------------------------------------------------------------------- 真实 FFmpeg 全流程
def _make_template_clip(tmp_path: Path):
    """180x320@10fps 1.2s：纯绿旧底 + 白色圆形主体；第 3~8 帧左上角弹红色贴纸，带 AAC 原音轨。"""
    tdir = tmp_path / "template"
    tdir.mkdir()
    W, H, FPS, N = 180, 320, 10.0, 12
    clean = np.full((H, W, 3), (28, 140, 36), np.uint8)
    cv2.circle(clean, (W // 2, H // 2 + 10), 46, (245, 245, 245), thickness=cv2.FILLED)
    matte = np.zeros((H, W), np.uint8)
    cv2.circle(matte, (W // 2, H // 2 + 10), 46, 255, thickness=cv2.FILLED)
    assert imwrite_unicode(tdir / "clean.jpg", clean)
    assert imwrite_unicode(tdir / "matte.png", matte)
    raw = tmp_path / "raw.mp4"
    vw = cv2.VideoWriter(str(raw), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    for i in range(N):
        fr = clean.copy()
        if 3 <= i <= 8:
            cv2.rectangle(fr, (6, 6), (64, 64), (20, 24, 235), thickness=cv2.FILLED)   # 亮红贴纸
            cv2.rectangle(fr, (24, 24), (36, 36), (230, 230, 230), thickness=cv2.FILLED)  # 贴纸内部同色高频小块
        vw.write(fr)
    vw.release()
    wav = tmp_path / "tone.wav"
    t = np.arange(int(44100 * (N / FPS)), dtype=np.float32) / 44100.0
    write_wav(wav, 0.25 * np.sin(2 * np.pi * 330.0 * t), 44100)
    src = tmp_path / "source.mp4"
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(raw), "-i", str(wav), "-c:v", "copy",
           "-c:a", "aac", "-b:a", "128k", "-shortest", str(src)]
    subprocess.run(cmd, check=True, timeout=60)
    newbg = tmp_path / "new_bg.png"
    Image.new("RGB", (W, H), (215, 70, 30)).save(newbg)   # RGB：暖红新背景
    return tdir, src, newbg


def test_render_replaced_full_ffmpeg_keeps_sticker_and_audio(tmp_path):
    tdir, src, newbg = _make_template_clip(tmp_path)
    src_meta = probe(src)
    assert src_meta.get("has_audio")
    out = tmp_path / "out.mp4"
    notes = []
    meta = render_replaced(tdir, src, newbg, out, src_meta=src_meta, motion=0.0, preset="ultrafast", crf=20,
                           progress=lambda p, s: notes.append((round(float(p), 2), s)))
    assert out.exists() and out.stat().st_size > 3000
    assert (meta["width"], meta["height"]) == (180, 320)
    assert meta["frames_rendered"] == 12
    assert meta["has_audio"] and meta["audio_codec"] == "aac"
    assert audio_md5(out) == audio_md5(src)              # 原音轨逐样本一致（直接 copy）
    out_meta = probe(out)
    assert out_meta["has_audio"] and abs(float(out_meta["duration"]) - float(src_meta["duration"])) < 0.15
    assert notes and notes[-1][0] == 1.0
    cap = cv2.VideoCapture(str(out))
    assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 12
    frames = []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        frames.append(fr)
    cap.release()
    assert len(frames) == 12
    f0 = frames[0].astype(np.int16)
    # 底帧：原片白色圆形主体不保留，整帧为新暖红背景（RGB 215,70,30 → BGR 30,70,215）
    c = f0[170, 90]
    corner = f0[295:315, 145:170].reshape(-1, 3).mean(axis=0)
    assert abs(corner[0] - 30) < 22 and abs(corner[1] - 70) < 22 and abs(corner[2] - 215) < 22
    # 第 0 帧没有贴纸，左上角应是新背景
    tl0 = f0[15:40, 15:40].reshape(-1, 3).mean(axis=0)
    assert tl0[0] < 80 and tl0[2] > 150
    # 首帧的白色圆形主体是原片旧景，必须和新背景一起被换掉（中心为暖红新底）
    assert abs(float(c[0]) - 30) < 22 and abs(float(c[1]) - 70) < 22 and abs(float(c[2]) - 215) < 22
    # 第 6 帧：红色贴纸 + 其内部白色块都保留
    f6 = frames[6]
    red = f6[8:20, 40:60].reshape(-1, 3).mean(axis=0)
    white = f6[26:34, 26:34].reshape(-1, 3).mean(axis=0)
    assert red[2] > 185 and red[0] < 80 and red[1] < 80
    assert white[0] > 180 and white[1] > 180 and white[2] > 180
    # 第 11 帧贴纸结束消失，左上角回到新背景
    f11 = frames[11].astype(np.int16)
    tl11 = f11[15:40, 15:40].reshape(-1, 3).mean(axis=0)
    assert tl11[0] < 80 and tl11[2] > 150


@pytest.mark.skipif(not BGM_PATH.exists(), reason="需要本地 models/bgm_hd.onnx")
def test_composite_matted_restores_missed_sticker_and_replaces_old_subject(tmp_path):
    tdir, src, newbg = _make_template_clip(tmp_path)
    cap = cv2.VideoCapture(str(src))
    for i in range(7):
        ok, frame = cap.read()
        if i == 0:
            clean = frame.copy()
    cap.release()
    base = imread_unicode(newbg)
    session = template_module._bgm_session()
    out = composite_matted(base, clean, frame, session)
    # 白色圆形是首帧里的旧主体：第 0 帧参考之外的帧也不能把它抠回来
    old_center = out[170, 90]
    assert abs(int(old_center[0]) - 30) < 22 and abs(int(old_center[2]) - 215) < 22
    # 贴纸红块与内部浅色小块：模型漏检时由经典组件回贴，逐像素保持原帧
    assert np.array_equal(out[8:20, 40:60], frame[8:20, 40:60])
    assert np.array_equal(out[26:34, 26:34], frame[26:34, 26:34])
    # 未变化区域严格等于新底图，模型残差不渗入
    assert np.array_equal(out[280:, :], base[280:, :])


def test_render_replaced_falls_back_when_matting_model_missing(tmp_path, monkeypatch):
    tdir, src, newbg = _make_template_clip(tmp_path)
    monkeypatch.setattr(template_module, "BGM_PATH", tmp_path / "missing_bgm.onnx")
    out = tmp_path / "fallback.mp4"
    meta = render_replaced(tdir, src, newbg, out, src_meta=probe(src), motion=0.0,
                           preset="ultrafast", crf=20)
    assert out.exists() and out.stat().st_size > 3000
    assert meta["matting_mode"] == "classic_fallback"
    assert meta["matting_error"]
    assert meta["frames_rendered"] == 12


# ---------------------------------------------------------------------- WorkshopService
class _DummyPool:
    def __init__(self):
        self.calls = []

    def submit(self, fn, *args, **kwargs):
        self.calls.append((fn, args, kwargs))
        return None

    def shutdown(self, wait=False, cancel_futures=False):
        return None


@pytest.fixture
def svc(tmp_path, monkeypatch):
    monkeypatch.setenv("PIANFORGE_NO_SEED", "1")
    monkeypatch.setenv("PIANFORGE_SEED_BACKGROUNDS", "0")
    monkeypatch.setenv("PIANFORGE_AUTO_PREPARE_DEMO", "0")
    s = WorkshopService(tmp_path / "ws", seed=False)
    yield s
    s.gen_pool.shutdown(wait=False, cancel_futures=True)
    s.prep_pool.shutdown(wait=False, cancel_futures=True)


def _fake_video(path: Path, size: int = 2048) -> Path:
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * size)
    return path


def test_service_background_import_and_delete(svc, tmp_path):
    img = tmp_path / "海边日落.png"
    Image.new("RGB", (180, 320), (30, 90, 160)).save(img)
    res = svc.import_backgrounds_path(str(img))
    assert res["added"] == 1
    b = res["items"][0]
    assert b["name"] == "海边日落" and b["kind"] == "image" and b["builtin"] is False
    assert Path(b["path"]).exists() and Path(b["path"]).resolve() != img.resolve()   # 已复制进库
    thumb = svc.root / "backgrounds" / "thumbs" / f"{b['id']}.jpg"
    assert thumb.exists() and thumb.stat().st_size > 100
    view = svc.backgrounds_view()
    assert len(view) == 1 and view[0]["exists"] is True
    assert view[0]["thumb_url"].startswith("/workshop_media/backgrounds/thumbs/")
    # 同名再导入不冲突
    r2 = svc.import_backgrounds_path(str(img))
    assert r2["items"][0]["name"] != b["name"]
    # 删除只影响该条
    out = svc.delete_background(b["id"])
    assert out["deleted"] == b["id"]
    assert len(svc.backgrounds_view()) == 1 and svc.backgrounds_view()[0]["id"] == r2["items"][0]["id"]
    assert len(svc.backgrounds) == 2 and Path(b["path"]).exists() and thumb.exists()
    with pytest.raises(HTTPException) as ei:
        svc.delete_background("b_00000000")
    assert ei.value.status_code == 404


def test_service_template_import_dedupes_by_path(svc, tmp_path):
    vid = _fake_video(tmp_path / "一条参考片.mp4")
    r1 = svc.import_templates_path(str(vid), auto_prepare=False)
    assert (r1["added"], r1["skipped"], r1["queued"]) == (1, 0, 0)
    rec = svc._find_template(r1["added_ids"][0])
    assert rec["name"] == "一条参考片" and rec["status"] == "pending"
    r2 = svc.import_templates_path(str(tmp_path), recursive=True, auto_prepare=False)
    assert r2["added"] == 0 and r2["skipped"] == 1
    assert len(svc.templates) == 1
    with pytest.raises(HTTPException) as ei:
        svc.import_templates_path(str(tmp_path / "none.mp4"), auto_prepare=False)
    assert ei.value.status_code == 400


def test_service_job_validation_cartesian_and_batch_cap(svc, tmp_path, monkeypatch):
    bg1 = tmp_path / "bg1.jpg"; Image.new("RGB", (180, 320), (30, 90, 160)).save(bg1)
    bg2 = tmp_path / "bg2.jpg"; Image.new("RGB", (180, 320), (160, 120, 40)).save(bg2)
    b1 = svc.add_background_file(bg1, name="背景一", copy_into_store=True)
    b2 = svc.add_background_file(bg2, name="背景二", copy_into_store=True)
    v1 = _fake_video(tmp_path / "模板一.mp4")
    v2 = _fake_video(tmp_path / "模板二.mp4")
    t1 = svc._register_template_path(v1, name="模板一")
    t2 = svc._register_template_path(v2, name="模板二")
    # 未准备完成的模板不能生成；不存在的 id 404
    with pytest.raises(HTTPException) as ei:
        svc.create_job([t1["id"]], [b1["id"]])
    assert ei.value.status_code == 409
    with pytest.raises(HTTPException) as ei:
        svc.create_job(["t_missing"], [b1["id"]])
    assert ei.value.status_code == 404
    t1["status"] = "ready"
    with pytest.raises(HTTPException) as ei:
        svc.create_job([t1["id"]], ["b_missing"])
    assert ei.value.status_code == 404
    t1["status"] = "pending"
    with pytest.raises(HTTPException) as ei:
        svc.create_job([], [b1["id"]])
    assert ei.value.status_code == 400
    for t in (t1, t2):
        t["status"] = "ready"
    dummy = _DummyPool()
    svc.gen_pool = dummy
    # 1 模板 × 2 背景 = 2 条；每个 item 都提交给线程池
    job = svc.create_job([t1["id"]], [b1["id"], b2["id"]], motion=0.05, title="单模板双背景")
    assert job["status"] == "queued" and job["total"] == 2 and len(job["items"]) == 2
    assert [it["background_name"] for it in job["items"]] == ["背景一", "背景二"]
    assert job["motion"] == 0.05 and len(dummy.calls) == 2
    assert [c[1] for c in dummy.calls] == [(job["id"], 1), (job["id"], 2)]
    # 超批量上限直接 400（不产生半截任务）
    monkeypatch.setattr(workshop_api, "MAX_BATCH_ITEMS", 3)
    before = len(svc.jobs)
    with pytest.raises(HTTPException) as ei:
        svc.create_job([t1["id"], t2["id"]], [b1["id"], b2["id"]])
    assert ei.value.status_code == 400
    assert len(svc.jobs) == before
    # 正在排队的任务不可删除；完成后可删除并清理目录
    with pytest.raises(HTTPException) as ei:
        svc.delete_job(job["id"])
    assert ei.value.status_code == 409
    svc._find_job(job["id"])["status"] = "done"
    for it in svc._find_job(job["id"])["items"]:
        it["status"] = "done"
    svc._gen_running.clear()
    svc.jobs_dir.joinpath(job["id"]).mkdir(parents=True, exist_ok=True)
    (svc.jobs_dir / job["id"] / "job.json").write_text("{}", encoding="utf-8")
    assert svc.delete_job(job["id"])["deleted"] == job["id"]
    assert (svc.jobs_dir / job["id"]).exists()
    assert not svc.jobs_view()
    assert svc.trash_view()["total"] == 1
    # 背景源文件丢失时创建任务被拦截
    Path(b1["path"]).unlink()
    with pytest.raises(HTTPException) as ei:
        svc.create_job([t1["id"]], [b1["id"]])
    assert ei.value.status_code == 409
