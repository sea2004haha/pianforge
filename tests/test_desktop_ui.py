"""Actual front-end bridge integration, using in-memory endpoint fixtures (no user data)."""
from pathlib import Path
import json

import pytest
sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

STATIC = Path(__file__).resolve().parents[1] / "static"
BASE = "http://pianforge-ui.test"
SAMPLE_VIDEO = r"D:\素材\我的片.mp4"
SAMPLE_FOLDER = r"D:\素材\参考视频"
BG = r"D:\素材\背景.jpg"
OUT = "/workshop_media/jobs/j_example/video.mp4"


@pytest.fixture
def browser():
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception as exc:
            pytest.skip(f"Playwright Chromium unavailable: {exc}")
        yield browser
        browser.close()


def page_fixture(browser, desktop=True):
    context = browser.new_context(viewport={"width": 1450, "height": 960})
    page = context.new_page()
    posts = []
    if desktop:
        page.add_init_script("""
          window.desktopCalls = [];
          window.cancelNext = false;
          window.pianforgeDesktop = { request: async (action,payload) => {
            window.desktopCalls.push({action,payload});
            if (window.cancelNext) { window.cancelNext=false; return {}; }
            if (action === 'pickFolder') return {path: %s};
            if (action === 'pickFiles') return {paths:[payload.kind==='background'? %s : %s]};
            if (action === 'saveOutput') return {saved:true,path:'D:/Saved/video.mp4'};
            throw new Error('Unexpected '+action);
          }};
        """ % (json.dumps(SAMPLE_FOLDER), json.dumps(BG), json.dumps(SAMPLE_VIDEO)))

    def route(r):
        from urllib.parse import urlsplit
        path = urlsplit(r.request.url).path
        if path == "/" or path.startswith("/static/"):
            target = STATIC / ("index.html" if path == "/" else path.rsplit("/",1)[-1])
            if not target.is_file(): return r.fulfill(status=404, body="")
            mime = {".html":"text/html",".js":"text/javascript",".css":"text/css"}[target.suffix]
            return r.fulfill(status=200, content_type=mime+"; charset=utf-8", body=target.read_text(encoding="utf-8"))
        if r.request.method == "POST":
            body = r.request.post_data_json
            posts.append((path,body))
            data = {"added":1,"skipped":0,"scanned":1}
        else:
            data = {
              "/api/health":{"ok":True},
              "/api/voices":{"voices":[]},
              "/api/projects":{"projects":[]},
              "/api/environment":{"ready":True,"ok":True,"items":[],"groups":[],"summary":{"total":0,"missing":0}},
              "/api/workshop/overview":{"templates":0,"templates_by_status":{},"outputs":1},
              "/api/workshop/templates":{"items":[],"total":0},
              "/api/workshop/backgrounds":{"items":[]},
              "/api/workshop/jobs":{"items":[]},
              "/api/workshop/outputs":{"items":[{"id":"o1","template_name":"参考模板","background_name":"背景","output_url":OUT,"download_url":OUT,"download_name":"成片.mp4","duration":3,"width":720,"height":1080}]},
            }.get(path)
            if data is None:
                return r.fulfill(status=404, body="")
        return r.fulfill(status=200,content_type="application/json",body=json.dumps(data,ensure_ascii=False))
    page.route(BASE+"/**", route)
    page.goto(BASE+"/?workshop=1",wait_until="domcontentloaded")
    page.wait_for_selector("#wsImportPath")
    return context,page,posts


def test_native_import_uses_paths_not_upload(browser):
    ctx,page,posts=page_fixture(browser)
    try:
        with page.expect_response(lambda r: r.url.endswith("/api/workshop/templates/import_path") and r.status == 200):
            page.locator("#wsPickTemplateFiles").click(timeout=2500)
        page.wait_for_function("window.desktopCalls.length === 1")
        assert ("/api/workshop/templates/import_path",{"path":SAMPLE_VIDEO,"recursive":True,"auto_prepare":True}) in posts
        with page.expect_response(lambda r: r.url.endswith("/api/workshop/templates/import_path") and r.status == 200):
            page.locator("#wsPickTemplateFolder").click()
        page.wait_for_function("window.desktopCalls.length === 2")
        assert ("/api/workshop/templates/import_path",{"path":SAMPLE_FOLDER,"recursive":True,"auto_prepare":True}) in posts
        page.locator('[data-ws-tab="generate"]').click()
        with page.expect_response(lambda r: r.url.endswith("/api/workshop/backgrounds/import_path") and r.status == 200):
            page.locator("#wsPickBgFiles").click()
        page.wait_for_function("window.desktopCalls.length === 3")
        assert ("/api/workshop/backgrounds/import_path",{"path":BG}) in posts
        assert not any("upload" in path for path,_ in posts)
    finally: ctx.close()


def test_cancel_and_export_stay_in_desktop(browser):
    ctx,page,posts=page_fixture(browser)
    try:
        page.evaluate("window.cancelNext=true")
        page.locator("#wsPickTemplateFolder").click(timeout=2500)
        page.wait_for_function("window.desktopCalls.length===1")
        assert not posts
        page.locator('[data-ws-tab="outputs"]').click()
        link=page.locator("#wsOutputsGrid a[download]").first
        link.click()
        page.wait_for_function("window.desktopCalls.some(c=>c.action==='saveOutput')")
        calls=page.evaluate("window.desktopCalls")
        assert calls[-1] == {"action":"saveOutput","payload":{"url":OUT,"name":"成片.mp4"}}
        assert page.url==BASE+"/?workshop=1"
        assert len(ctx.pages)==1
    finally: ctx.close()


def test_browser_fallback_keeps_manual_and_download(browser):
    ctx,page,posts=page_fixture(browser,desktop=False)
    try:
        assert page.locator("#wsPickTemplateFiles").is_hidden()
        assert page.locator("#wsScanBtn").is_visible()
        page.locator("#wsImportPath").fill(SAMPLE_VIDEO)
        with page.expect_response(lambda r: r.url.endswith("/api/workshop/templates/import_path") and r.status == 200):
            page.locator("#wsScanBtn").click()
        assert ("/api/workshop/templates/import_path",{"path":SAMPLE_VIDEO,"recursive":True,"auto_prepare":True}) in posts
        page.locator('[data-ws-tab="outputs"]').click()
        assert page.locator("#wsOutputsGrid a[download]").first.get_attribute("href")==OUT
    finally: ctx.close()

def test_native_legacy_import_and_retry(browser):
    ctx,page,posts=page_fixture(browser)
    try:
        page.evaluate("""() => {
          const original=window.pianforgeDesktop.request;
          window.pianforgeDesktop.request=async (a,p)=>{
            window.pianforgeDesktop.request=original;
            throw new Error('test native dialog failure');
          };
        }""")
        page.locator("#wsPickTemplateFiles").click(timeout=2500)
        page.locator("#toasts").get_by_text("test native dialog failure",exact=False).wait_for()
        assert not posts
        with page.expect_response(lambda r: r.url.endswith("/api/workshop/templates/import_path") and r.status == 200):
            page.locator("#wsPickTemplateFiles").click()
        with page.expect_response(lambda r: r.url.endswith("/api/projects/import") and r.status == 200):
            page.locator("#btnPick").click()
        page.wait_for_function("document.querySelector('#busyVeil').classList.contains('hidden')")
        assert ("/api/projects/import",{"path":SAMPLE_VIDEO}) in posts
        with page.expect_response(lambda r: r.url.endswith("/api/projects/import-folder") and r.status == 200):
            page.locator("#btnPickNativeFolder").click()
        assert ("/api/projects/import-folder",{"path":SAMPLE_FOLDER}) in posts
    finally: ctx.close()
