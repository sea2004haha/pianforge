"""可选的真实浏览器端到端验收（Playwright Chromium，headless）。

运行：python tests/e2e_ui.py
脚本会在临时数据目录 + 本地 8766 端口启动独立服务，不碰 data/projects；
用合成的 180×320 测试片走完「上传底图 → 切换上传配音 → 上传配乐 → 改文案 → 生成」，
并验证「导入参考片后自动发起拆解」。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))
from test_core import _make_project, _solid_png, _tone  # noqa: E402
from engine import FFMPEG  # noqa: E402

PORT = int(os.environ.get("PIANFORGE_E2E_PORT", "8766"))
BASE = f"http://127.0.0.1:{PORT}"
PID = "p_12345678"


def _get_json(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    tmp = TESTS / "_e2e_data"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    shots = TESTS / "e2e_shots"
    shots.mkdir(exist_ok=True)
    _make_project(tmp, PID)
    bg = tmp / "新蓝底.png"
    _solid_png(bg, (180, 320), (24, 92, 228))
    voice = tmp / "我的配音.wav"
    _tone(voice, 1.9, 330.0)
    bgm = tmp / "我的配乐.wav"
    _tone(bgm, 1.4, 520.0, 0.22)
    auto_ref = tmp / "自动拆解样片.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0x274b96:s=180x320:d=1.2:r=24",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(auto_ref)],
        check=True, timeout=30,
    )
    env = dict(os.environ, PIANFORGE_DATA=str(tmp), PIANFORGE_PORT=str(PORT), PYTHONIOENCODING="utf-8")
    log = (ROOT / "tests" / "_e2e_server.log").open("w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
    page_errors: list[str] = []
    try:
        for _ in range(80):
            try:
                if _get_json("/api/health").get("ok"):
                    break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("E2E 测试服务未启动")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(f"{BASE}/?p={PID}", wait_until="networkidle")
            page.wait_for_selector("#hookInput", timeout=15000)
            page.wait_for_timeout(500)
            # 工作台会为新项目预填一句可改的口播钩子（starterHook），不是错误状态
            assert page.input_value("#hookInput") != ""
            # 1) 上传新底图（选上传面板 → 文件输入）
            page.click('[data-action="bg-tab"][data-mode="upload"]')
            page.set_input_files("#bgFile", str(bg))
            page.wait_for_function("document.body.innerText.includes('新蓝底.png')", timeout=15000)
            # 2) 切到上传配音，再上传本地 WAV
            page.check('input[name="voiceProvider"][value="upload"]')
            page.wait_for_selector("#voiceFile", state="attached", timeout=5000)
            page.set_input_files("#voiceFile", str(voice))
            page.wait_for_function("document.body.innerText.includes('我的配音.wav')", timeout=15000)
            # 3) 新配乐
            page.click('[data-action="bgm-mode"][data-mode="asset"]')
            page.wait_for_selector("#bgmFile", state="attached", timeout=5000)
            page.set_input_files("#bgmFile", str(bgm))
            page.wait_for_function("document.body.innerText.includes('我的配乐.wav')", timeout=15000)
            # 4) 新文案：原两个槽位 + 一条额外标签；源槽位/颜色/时长都从界面改
            labels = page.locator(".label-input")
            labels.nth(0).fill("新蓝底第一句")
            labels.nth(1).fill("新弹第二句")
            page.click('[data-action="label-add"]')
            page.wait_for_function("document.querySelectorAll('.label-input').length === 3")
            page.locator(".label-input").nth(2).fill("额外第三句")
            page.fill("#hookInput", "上传我的配音，也能重排新片")
            page.fill("#titleInput", "浏览器上传重排")
            page.fill("#durationInput", "2.4")
            page.wait_for_timeout(300)
            page.screenshot(path=str(shots / "ui_upload_ready.png"))
            page.click("#btnGenerate")
            page.wait_for_function("document.querySelectorAll('.out-card').length >= 1", timeout=60000)
            page.wait_for_timeout(800)
            info = page.evaluate(
                """() => {
                  const card = document.querySelector('.out-card');
                  const v = card.querySelector('.out-video video');
                  return {cards: document.querySelectorAll('.out-card').length,
                          text: card.innerText, videoSrc: v.getAttribute('src'),
                          poster: v.getAttribute('poster'), fit: getComputedStyle(v).objectFit,
                          toast: document.querySelector('.toast')?.textContent || '',
                          btnDisabled: document.querySelector('#btnGenerate')?.disabled};
                }"""
            )
            assert info["cards"] == 1 and "浏览器上传重排" in info["text"], info
            assert info["fit"] == "contain" and not info["btnDisabled"], info
            for u in (info["videoSrc"], info["poster"]):
                r = page.request.get(BASE + u)
                assert r.status == 200, (u, r.status)
            page.locator(".out-card").first.scroll_into_view_if_needed()
            page.wait_for_timeout(500)
            page.screenshot(path=str(shots / "ui_upload_generated.png"))
            # 5) 导入参考片后不再需要手点拆解：拦截拆解接口，验证 POST /analyze 被自动发出且任务条出现
            auto = {"url": "", "job": None}

            def handle_analyze(route):
                auto["url"] = route.request.url
                pid2 = route.request.url.split("/api/projects/")[1].split("/")[0]
                auto["job"] = {"id": "job_fake_auto", "project_id": pid2, "kind": "analyze", "status": "running",
                               "pct": 4, "stage": "正在自动拆解参考片", "message": "已收到导入"}
                route.fulfill(status=200, content_type="application/json", body=json.dumps(auto["job"], ensure_ascii=False))

            def handle_fake_job(route):
                route.fulfill(status=200, content_type="application/json", body=json.dumps(auto["job"], ensure_ascii=False))

            page.route("**/api/projects/*/analyze", handle_analyze)
            page.route("**/api/jobs/job_fake_auto", handle_fake_job)
            page.set_input_files("#fileRef", str(auto_ref))
            page.wait_for_function("Boolean(document.querySelector('#analyzeJob')) && document.body.innerText.includes('正在自动拆解参考片')", timeout=20000)
            assert auto["url"].endswith("/analyze") and auto["job"]["project_id"] != PID, auto
            uploaded_pid = auto["job"]["project_id"]
            assert _get_json(f"/api/projects/{uploaded_pid}")["status"] == "imported"
            browser.close()
        fresh = _get_json(f"/api/projects/{PID}")
        assert len(fresh["outputs"]) == 1
        out = fresh["outputs"][0]
        assert out["width"] == 180 and out["height"] == 320 and out["labels"] == ["新蓝底第一句", "新弹第二句", "额外第三句"]
        spec = out["spec"]
        assert spec["background"]["kind"] == "asset" and spec["voice"]["name"] == "我的配音.wav"
        assert spec["bgm"]["source"] == "asset" and spec["bgm"]["name"] == "我的配乐.wav"
        assert spec["labels"][0] == "新蓝底第一句" and len(spec["labels"]) == 3
        assert out["timing"]["mode"] == "voice" and out["audio"]["voice"] and out["audio"]["bgm"]
        assert not page_errors, page_errors
        result = {"ok": True, "auto_analyze": {"project_id": uploaded_pid, "analyze_url": auto["url"]},
                  "output": {k: out[k] for k in ("id", "title", "duration", "labels", "text_count", "sprite_count", "timing", "audio")},
                  "ui": info}
        # Keep a machine-readable record so the verification refresh does not hard-code run ids.
        (TESTS / "e2e_ui_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        log.close()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
