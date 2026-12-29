"""Desktop storage and batch-export UI with simulated native bridge/HTTP."""
import copy
import json
from test_desktop_ui import browser, page_fixture, BASE, OUT

TEMPLATE_START = r"D:\PianForge 数据"
CUSTOM = r"E:\用户素材库"
EXPORT = r"E:\用户成片"
OUT2 = "/workshop_media/jobs/j_two/video.mp4"

def fixture(browser, desktop=True):
    ctx,page,_=page_fixture(browser,desktop)
    state={
        "storage":{"template_dir":TEMPLATE_START,"output_dir":"","default_template_dir":TEMPLATE_START,
                   "default_output_dir":"","template_custom":False,"output_custom":False,
                   "template_free_bytes":320*1024**3,"output_free_bytes":320*1024**3},
        "outputs":[
            {"job_id":"j_example","idx":0,"template_name":"参考1","background_name":"背景1",
             "output_url":OUT,"download_url":OUT,"download_name":"成片1.mp4"},
            {"job_id":"j_two","idx":2,"template_name":"参考2","background_name":"背景2",
             "output_url":OUT2,"download_url":OUT2,"download_name":"成片2.mp4"}
        ],
        "posts":[], "puts":[], "export":None, "cancel_calls":0,"retry_calls":0
    }
    def answer(r,data):
        r.fulfill(status=200,content_type="application/json",body=json.dumps(data,ensure_ascii=False))
    def storage(r):
        if r.request.method=="PUT":
            payload=r.request.post_data_json
            state["puts"].append(payload)
            for kind in ("template","output"):
                key=kind+"_dir"
                if key in payload:
                    state["storage"][key]=payload[key] or state["storage"]["default_"+key]
                    state["storage"][kind+"_custom"]=bool(payload[key])
        answer(r,state["storage"])
    def results(r): answer(r,{"items":state["outputs"]})
    def exports(r):
        path=r.request.url.split("?")[0]
        request=r.request
        if request.method=="POST" and path.endswith("/exports"):
            payload=request.post_data_json
            state["posts"].append(payload)
            state["export"]={"id":"ex1","directory":payload["directory"],"status":"running","total":2,
                "done":1,"failed":0,"cancelled":0,"queued":0,"running":1,"progress":75,
                "items":[{"job_id":"j_example","idx":0,"name":"成片1.mp4","status":"done","progress":100,"output_name":"成片1.mp4","bytes":123},
                         {"job_id":"j_two","idx":2,"name":"成片2.mp4","status":"running","progress":50,"output_name":None,"bytes":0}]}
        elif request.method=="POST" and path.endswith("/cancel"):
            state["cancel_calls"]+=1
            state["export"].update(status="cancelled",cancelled=1,running=0,progress=100)
            state["export"]["items"][1].update(status="cancelled",error="已取消")
        elif request.method=="POST" and path.endswith("/retry"):
            state["retry_calls"]+=1
            state["export"].update(status="completed",done=2,failed=0,cancelled=0,running=0,progress=100)
            state["export"]["items"][1].update(status="done",error="",output_name="成片2.mp4",progress=100)
        answer(r,state["export"])
    page.route("**/api/workshop/storage",storage)
    page.route("**/api/workshop/outputs?*",results)
    page.route("**/api/workshop/exports**",exports)
    page.add_init_script("""window.pickedFolders = [];
      window.pickFolderResult = '';
      document.addEventListener('DOMContentLoaded',()=>{
          if (!window.pianforgeDesktop) return;
          const old=window.pianforgeDesktop.request;
          window.pianforgeDesktop.request=async (act,payload)=>{
            if (act!=='pickStorageFolder') return await old(act,payload);
            window.pickedFolders.push(payload);
            return window.pickFolderResult?{path:window.pickFolderResult}:{};
          };
      });
    """)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#wsImportPath")
    return ctx,page,state

def test_storage_choose_reset_and_empty_output(browser):
    ctx,page,state=fixture(browser)
    try:
        page.locator("#wsTemplateDir").get_by_text(TEMPLATE_START,exact=False).wait_for(timeout=3000)
        page.evaluate("(p)=>{window.pickFolderResult=p}",CUSTOM)
        with page.expect_response(lambda r:r.url.endswith("/api/workshop/storage") and r.request.method=="PUT"):
            page.locator("#wsChooseTemplateDir").click()
        assert state["puts"][-1]=={"template_dir":CUSTOM}
        page.locator("#wsTemplateDir").get_by_text(CUSTOM,exact=False).wait_for()
        with page.expect_response(lambda r:r.url.endswith("/api/workshop/storage") and r.request.method=="PUT"):
            page.locator("#wsResetTemplateDir").click()
        assert state["puts"][-1].get("template_dir") in ("",None)
        page.locator('[data-ws-tab="generate"]').click()
        page.locator("#wsOutputDirGenerate").get_by_text("仅保存在内部成片库",exact=False).wait_for()
        page.evaluate("(p)=>{window.pickFolderResult=p}",EXPORT)
        with page.expect_response(lambda r:r.url.endswith("/api/workshop/storage") and r.request.method=="PUT"):
            page.locator("#wsChooseOutputDirGenerate").click()
        assert state["puts"][-1]=={"output_dir":EXPORT}
        page.locator('[data-ws-tab="outputs"]').click()
        page.locator("#wsOutputDirOutputs").get_by_text(EXPORT,exact=False).wait_for()
    finally: ctx.close()

def test_batch_select_cancel_retry_and_browser_download_unchanged(browser):
    ctx,page,state=fixture(browser)
    try:
        page.locator('[data-ws-tab="outputs"]').click()
        page.locator("#wsExportSelectAll").click(timeout=3000)
        assert page.locator("#wsOutputsGrid input[data-export-key]:checked").count()==2
        page.evaluate("(p)=>{window.pickFolderResult=p}",EXPORT)
        with page.expect_response(lambda r:r.url.endswith("/api/workshop/exports") and r.request.method=="POST"):
            page.locator("#wsBatchExportBtn").click()
        assert state["posts"][-1]=={"directory":EXPORT,"items":[{"job_id":"j_example","idx":0},{"job_id":"j_two","idx":2}]}
        page.locator("#wsExportCancelBtn").click()
        page.locator("#wsExportRetryBtn").wait_for(state="visible")
        assert state["cancel_calls"]==1
        page.locator("#wsExportRetryBtn").click()
        page.locator("#wsExportProgressText").get_by_text("2 / 2",exact=False).wait_for()
        assert state["retry_calls"]==1
        assert page.locator("#wsOutputsGrid a[download]").count()==2
    finally: ctx.close()

def test_export_metadata_does_not_replace_preview_and_web_hidden(browser):
    ctx,page,state=fixture(browser)
    try:
        page.locator('[data-ws-tab="outputs"]').click()
        page.wait_for_selector("#wsOutputsGrid video")
        page.evaluate("document.querySelector('#wsOutputsGrid video').testSentinel=123")
        state["outputs"][0].update(export_status="failed",export_error="磁盘空间不足")
        with page.expect_response(lambda r:"/api/workshop/outputs?" in r.url):
            page.locator("#wsRefreshBtn").click()
        page.get_by_text("磁盘空间不足",exact=False).wait_for(timeout=3000)
        assert page.evaluate("document.querySelector('#wsOutputsGrid video').testSentinel")==123
    finally: ctx.close()
    web,page,_=fixture(browser,False)
    try:
        page.locator('[data-ws-tab="outputs"]').click()
        assert page.locator("#wsBatchExportBtn").is_hidden()
        assert page.locator("#wsOutputsGrid a[download]").count()==2
    finally: web.close()

def test_stale_export_poll_does_not_undo_cancel(browser):
    ctx,page,state=fixture(browser)
    try:
        page.locator('[data-ws-tab="outputs"]').click()
        page.locator("#wsExportSelectAll").click()
        page.evaluate("""(p)=>{
          window.pickFolderResult=p;
          const orig=window.fetch;
          let held=false;
          window.fetch=async (url,init)=>{
            const response=await orig(url,init);
            if(!held && String(url).endsWith('/exports/ex1') && (!init || init.method==='GET')) {
              held=true;
              // Delay an already-read running snapshot until cancel returns.
              const body=await response.text();
              window.stalePollCaptured=true;
              await new Promise(r=>setTimeout(r,1800));
              window.stalePollDelivered=true;
              return new Response(body,{status:200});
            }
            return response;
          };
        }""",EXPORT)
        with page.expect_response(lambda r:r.url.endswith("/api/workshop/exports") and r.request.method=="POST"):
            page.locator("#wsBatchExportBtn").click()
        page.wait_for_function("window.stalePollCaptured")
        with page.expect_response(lambda r:r.url.endswith("/exports/ex1/cancel")):
            page.locator("#wsExportCancelBtn").click()
        page.locator("#wsExportRetryBtn").wait_for(state="visible")
        page.wait_for_function("window.stalePollDelivered")
        page.wait_for_timeout(150)
        assert page.locator("#wsExportRetryBtn").is_visible()
        assert page.locator("#wsExportCancelBtn").is_hidden()
    finally: ctx.close()

def test_current_list_exposes_at_least_120_completed_outputs(browser):
    ctx,page,state=fixture(browser)
    try:
        state["outputs"]=[
            {"job_id":"j_bulk","idx":idx,"template_name":"参考","background_name":str(idx),
             "output_url":"/workshop_media/jobs/j_bulk/out%d.mp4"%idx,
             "download_name":"成片%d.mp4"%idx} for idx in range(125)
        ]
        page.locator('[data-ws-tab="outputs"]').click()
        with page.expect_response(lambda r:"/api/workshop/outputs?" in r.url) as info:
            page.locator("#wsRefreshBtn").click()
        assert "limit=600" in info.value.url
        page.wait_for_function("document.querySelectorAll('#wsOutputsGrid input[data-export-key]').length === 125")
        page.locator("#wsExportSelectAll").click()
        assert page.locator("#wsOutputsGrid input[data-export-key]:checked").count()==125
        assert "当前列表" in page.locator("#wsOutputsCount").inner_text()
    finally: ctx.close()
