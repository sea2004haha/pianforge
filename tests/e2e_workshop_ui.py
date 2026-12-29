"""片炉 PianForge · 模板换背景工坊的真实浏览器验收脚本。

对一个已经载入演示数据（6 个就绪模板、6 个背景、6 条新引擎成片）的运行中服务做
只读验收：逐页截图、校验选择/摘要交互、真实加载并播放第一条成片、
下载全部 6 条 MP4、再确认旧的拆解重炼工作台入口仍能打开。

用法：
    python tests/e2e_workshop_ui.py --base http://127.0.0.1:8765 --out tests/e2e_shots
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--out", default="tests/e2e_shots")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        resp = page.goto(base + "/?workshop=1", wait_until="networkidle")
        assert resp and resp.ok, resp.status if resp else "no response"
        page.wait_for_function("document.querySelectorAll('#wsTemplateGrid .ws-template-card').length >= 6")
        page.wait_for_function("!document.querySelector('#wsTabCountTemplates').textContent.includes('—')")
        page.locator('[data-ws-tab="templates"]').click()
        page.wait_for_selector("#wsTemplateGrid .ws-template-card:visible")
        page.wait_for_timeout(500)
        templates = page.locator("#wsTemplateGrid .ws-template-card")
        tcount = templates.count()
        overview = page.locator("#wsOverviewStats").inner_text()
        template_names = [templates.nth(i).locator("h4").first.inner_text() for i in range(tcount)]
        page.screenshot(path=str(out / "01_templates.png"))

        # 交互：先选一张模板，再切到生成页选一张新背景；只校验摘要，不提交任务。
        templates.first.click(position={"x": 100, "y": 380}, timeout=8000)
        page.wait_for_function("document.querySelector('#wsTemplateGrid .ws-template-card input[data-action=\"select\"]').checked")
        page.locator('[data-ws-tab="generate"]').click()
        page.wait_for_selector("#wsBgGrid .ws-bg-card")
        bg_count = page.locator("#wsBgGrid .ws-bg-card").count()
        assert bg_count == 6, bg_count
        page.locator("#wsBgGrid .ws-bg-card[aria-checked]:not([aria-checked='true'])").first.click()
        page.wait_for_function("!document.querySelector('#wsGenerateBtn').disabled")
        summary = page.locator("#wsGenSummary").inner_text()
        gen_label = page.locator("#wsGenerateBtn").inner_text()
        page.screenshot(path=str(out / "02_generate.png"))

        page.locator('[data-ws-tab="outputs"]').click()
        page.wait_for_selector("#wsOutputsGrid .ws-output-card")
        page.wait_for_function("document.querySelectorAll('#wsOutputsGrid .ws-output-card').length === 6")
        outs = page.locator("#wsOutputsGrid .ws-output-card")
        output_texts = [outs.nth(i).inner_text().replace("\n", " | ")[:300] for i in range(outs.count())]
        videos = page.locator("#wsOutputsGrid video")
        page.locator("#wsOutputsGrid").scroll_into_view_if_needed()
        first = videos.first
        play_error = None
        try:
            first.evaluate("""async (v) => {
                v.muted = true;
                await v.play();
            }""", timeout=15000)
            page.wait_for_function("document.querySelector('#wsOutputsGrid video').currentTime > 0.5", timeout=15000)
        except Exception as exc:  # 失败会记入结果，稍后断言
            play_error = str(exc)
        vids = []
        for i in range(videos.count()):
            vids.append(videos.nth(i).evaluate(
                "v => ({src: v.currentSrc || v.src, poster: v.poster, readyState: v.readyState, "
                "error: v.error ? v.error.code : null, dur: v.duration, currentTime: v.currentTime, "
                "paused: v.paused, videoWidth: v.videoWidth, videoHeight: v.videoHeight})"
            ))
        page.wait_for_timeout(700)
        first.evaluate("v => v.pause()")
        page.screenshot(path=str(out / "03_outputs_playing.png"))
        page.locator("#wsOutputsGrid").screenshot(path=str(out / "04_output_grid.png"))

        download_checks = []
        for i in range(outs.count()):
            href = outs.nth(i).locator("a[download]").first.get_attribute("href")
            r = page.request.get(base + href)
            download_checks.append({"href": href, "status": r.status, "bytes": len(r.body()),
                                    "content_type": r.headers.get("content-type")})

        # 旧工作台入口回归：点击素材库第一条参考片后仍能进入原有的拆解/重炼界面。
        page.locator(".proj-item").first.click()
        page.wait_for_selector(".tab-btn:visible", timeout=8000)
        page.wait_for_timeout(500)
        legacy_ok = page.locator("#btnWorkshop").is_visible()
        legacy_title = page.locator("body").inner_text()[:160].replace("\n", " | ")
        result = {
            "url": base, "templates": tcount, "overview": overview.replace("\n", " | "),
            "template_names": template_names, "bg_cards": bg_count,
            "summary": summary.replace("\n", " | "), "gen_label": gen_label,
            "video_play_error": play_error, "videos": vids, "downloads": download_checks,
            "output_texts": output_texts,
            "matting_badges": sum(1 for t in output_texts if ("预制快渲" in t or "智能抠像" in t)),
            "pack_badges": sum(1 for t in output_texts if "预制快渲" in t),
            "live_matting_badges": sum(1 for t in output_texts if "智能抠像" in t),
            "legacy_ok": legacy_ok, "legacy_title": legacy_title,
            "errors": errors,
        }
        (out / "ui_verify_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        browser.close()

    assert not errors, errors
    assert not play_error, play_error
    assert tcount == 6 and bg_count == 6 and legacy_ok
    assert len(vids) == 6 and all(x["status"] == 200 and x["bytes"] > 100000 for x in download_checks)
    assert result["matting_badges"] == 6, result["matting_badges"]
    first_v = vids[0]
    assert first_v["readyState"] >= 2 and first_v["currentTime"] > 0.5 and not first_v["error"], first_v
    assert first_v["videoWidth"] == 720 and first_v["videoHeight"] == 1080, first_v
    print(json.dumps({"ok": True, "templates": tcount, "backgrounds": bg_count, "outputs": len(vids),
                      "first_video": first_v, "legacy_ok": legacy_ok, "screenshots": str(out),
                      "errors": errors}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
