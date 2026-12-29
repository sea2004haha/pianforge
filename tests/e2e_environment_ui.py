"""片炉 PianForge · 运行组件自检/自安装 UI 验收（Playwright，真实页面）。

两段验收：
1. 连接正在运行的服务，侧栏应显示「全部就绪」，弹窗列出 16 个真实条目。
2. 在浏览器里拦截 /api/environment*，模拟「缺 2 项 → 一键安装 → 进度轮询 → 全部就绪」，
   校验缺失自动弹窗、安装按钮、进度日志与完成态（不真正执行 pip/下载）。

用法：
    python tests/e2e_environment_ui.py --base http://127.0.0.1:8765 --out tests/e2e_shots
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def _fake_missing(report: dict) -> dict:
    missing = copy.deepcopy(report)
    missing_ids = {"pkg:rembg", "model:bgm"}
    for it in list(missing["items"]) + [it for g in missing["groups"] for it in g["items"]]:
        if it["id"] in missing_ids:
            it["ok"] = False
            it["version"] = ""
            it["path"] = ""
            it["error"] = "测试模拟缺失"
    for g in missing["groups"]:
        g["missing"] = sum(1 for it in g["items"] if not it["ok"])
        g["ok"] = g["missing"] == 0
    s = missing["summary"]
    s["missing"] = len(missing_ids)
    s["ok"] = s["total"] - s["missing"]
    s["required_missing"] = 0
    missing["ready"] = False
    missing["ok"] = False
    missing["launch_ready"] = True
    missing["active_job"] = None
    for it in list(missing["items"]) + [it for g in missing["groups"] for it in g["items"]]:
        if it["id"] in missing_ids:
            it["installable"] = True
    return missing


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--out", default="tests/e2e_shots")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    results: dict = {}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)

        # ---------- 1) 真实服务：全部就绪 ----------
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"live console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"live pageerror: {e}"))
        resp = page.goto(base + "/?workshop=1", wait_until="networkidle")
        assert resp and resp.ok, resp.status if resp else "no response"
        page.wait_for_function("document.querySelector('#envBadgeText')?.textContent === '全部就绪'", timeout=15000)
        assert page.locator("#envModal").evaluate("el => el.classList.contains('hidden')")
        live_badge = page.locator("#envBadgeText").inner_text()
        page.locator("#btnEnvironment").click()
        page.wait_for_selector("#envModal:not(.hidden) .env-item")
        assert page.locator("#envGroups .env-item").count() == 16
        assert page.locator("#envGroups .env-item[data-env-ok='0']").count() == 0
        assert not page.locator("#envInstallBtn").is_enabled()
        assert "全部组件已就绪" in page.locator("#envInstallBtn").inner_text()
        summary = page.locator("#envSummary").inner_text()
        assert "16/16" in summary and "缺失 0 项" in summary
        page.wait_for_timeout(250)
        page.screenshot(path=str(out / "10_env_ready.png"))
        page.keyboard.press("Escape")
        page.wait_for_function("document.querySelector('#envModal').classList.contains('hidden')")
        results["live"] = {
            "badge": live_badge, "items": 16, "ready": True,
            "groups": page.locator("#envGroups .env-group").count(),
        }
        ctx.close()

        # ---------- 2) 拦截接口：模拟缺失 → 一键安装 → 轮询完成 ----------
        # page 已关闭，用新 context 的 request 重新读取真实报告作为模板。
        ctx2 = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
        page2 = ctx2.new_page()
        page2.on("console", lambda m: errors.append(f"mock console.{m.type}: {m.text}") if m.type == "error" else None)
        page2.on("pageerror", lambda e: errors.append(f"mock pageerror: {e}"))
        base_report = json.loads(page2.request.get(base + "/api/environment").text())
        missing = _fake_missing(base_report)
        ready_report = copy.deepcopy(base_report)
        ready_report["active_job"] = None
        state = {"installed": False, "polls": 0, "install_calls": 0}
        job_id = "env_mock123456"
        running_job = {
            "id": job_id, "kind": "environment", "status": "running", "stage": "安装 Python 组件（1/2）", "pct": 35,
            "logs": ["开始自动安装缺失组件：rembg 通用抠图、BackgroundMattingV2-HD 抠像",
                     "—— 安装 Python 组件（1/2）——", "$ python -m pip install rembg==2.0.83\n", "Collecting rembg..."],
            "plan": [{"id": "pkg:rembg"}, {"id": "model:bgm"}], "error": None, "result": None,
        }
        done_job = {
            **running_job, "status": "done", "stage": "全部组件就绪", "pct": 100, "error": None,
            "logs": running_job["logs"] + ["[ok] Python 组件安装完成", "[ok] 环境复检通过，全部组件已就绪。"],
            "result": {"report": ready_report, "before_missing": 2},
        }

        def on_env(route):
            if route.request.method != "GET":
                route.continue_()
                return
            rep = ready_report if state["installed"] else missing
            active = None
            if state["install_calls"] and not state["installed"]:
                active = dict(running_job) if state["polls"] < 2 else dict(done_job)
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({**rep, "active_job": active}, ensure_ascii=False))

        def on_install(route):
            state["install_calls"] += 1
            state["polls"] = 0
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"job": running_job, "started": True}, ensure_ascii=False))

        def on_job(route):
            if "/api/environment/jobs/" not in route.request.url:
                route.continue_()
                return
            state["polls"] += 1
            if state["polls"] >= 2:
                state["installed"] = True
                job = done_job
            else:
                job = {**running_job, "pct": 35 if state["polls"] == 0 else 75}
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"job": job}, ensure_ascii=False))

        page2.route("**/api/environment", on_env)
        page2.route("**/api/environment/install", on_install)
        page2.route("**/api/environment/jobs/*", on_job)
        resp = page2.goto(base + "/?workshop=1", wait_until="networkidle")
        assert resp and resp.ok
        page2.wait_for_selector("#envModal:not(.hidden) .env-item", timeout=15000)
        assert page2.locator("#envBadgeText").inner_text() == "缺 2 项"
        assert page2.locator("#envGroups .env-item[data-env-ok='0']").count() == 2
        assert page2.locator("#envSummary").inner_text().find("14/16") >= 0
        assert page2.locator("#envInstallBtn").is_enabled()
        install_label = page2.locator("#envInstallBtn").inner_text()
        assert "一键安装缺失组件" in install_label and "2" in install_label
        page2.wait_for_timeout(250)
        page2.screenshot(path=str(out / "11_env_missing.png"))

        page2.locator("#envInstallBtn").click()
        page2.wait_for_selector("#envJobBox:not(.hidden)")
        page2.wait_for_function("document.querySelector('#envBadgeText').textContent.includes('安装中')", timeout=5000)
        page2.screenshot(path=str(out / "12_env_installing.png"))
        page2.wait_for_selector("#envJobBox.done", timeout=15000)
        page2.wait_for_function("document.querySelector('#envBadgeText')?.textContent === '全部就绪'", timeout=8000)
        assert not page2.locator("#envInstallBtn").is_enabled()
        assert page2.locator("#envGroups .env-item[data-env-ok='0']").count() == 0
        log_text = page2.locator("#envLog").inner_text()
        assert "Collecting rembg" in log_text and "环境复检通过" in log_text
        summary_text = page2.locator("#envJobStage").inner_text()
        assert "全部组件就绪" in summary_text
        page2.wait_for_timeout(250)
        page2.screenshot(path=str(out / "13_env_installed.png"))
        results["mock"] = {
            "install_calls": state["install_calls"], "polls": state["polls"], "installed": state["installed"],
            "badge_after": page2.locator("#envBadgeText").inner_text(),
            "job_box_classes": page2.locator("#envJobBox").get_attribute("class"),
        }
        assert state["install_calls"] == 1 and state["installed"] and state["polls"] >= 2
        ctx2.close()
        browser.close()

    result = {"ok": not errors, "errors": errors, **results}
    (out / "env_ui_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
