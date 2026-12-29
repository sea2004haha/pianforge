"""Recovery-bound deletion and explicit MCP opt-in DOM workflows; no user files."""
import json
from test_desktop_ui import browser, BASE
from test_desktop_storage_ui import fixture

def manage_fixture(browser, desktop=True, active=False):
    ctx,page,state=fixture(browser,desktop)
    state["trash"]=[]
    state["trash_calls"]=[]
    state["restore_calls"]=[]
    state["templates"]=[{"id":"t1","name":"模板甲","status":"ready","source_exists":True},
                        {"id":"t2","name":"模板乙","status":"ready","source_exists":True}]
    state["bgs"]=[{"id":"b1","name":"背景甲","exists":True},{"id":"b2","name":"背景乙","exists":True}]
    def answer(r,data):
        r.fulfill(status=200,content_type="application/json",body=json.dumps(data,ensure_ascii=False))
    def lists(r):
        path=r.request.url.split("?")[0]
        if path.endswith("/overview"):
            return answer(r,{"templates":len(state["templates"]),"templates_by_status":{"ready":len(state["templates"])},
                             "running_jobs":int(active),"outputs":len(state["outputs"])})
        if path.endswith("/templates"):
            return answer(r,{"items":state["templates"],"total":len(state["templates"])})
        if path.endswith("/backgrounds"):
            return answer(r,{"items":state["bgs"]})
    def trash(r):
        if r.request.method=="GET": return answer(r,{"items":state["trash"],"total":len(state["trash"]),"space_freed_bytes":0})
        data=r.request.post_data_json
        refs=data["items"]
        restore=r.request.url.endswith("/restore")
        state["restore_calls" if restore else "trash_calls"].append(refs)
        result=[]
        for ref in refs:
            # One some failed result in the first batch; all other items succeed.
            if not restore and ref.get("job_id")=="j_two":
                result.append({**ref,"status":"failed","message":"成片暂时被占用"})
                continue
            if restore:
                state["trash"]=[x for x in state["trash"] if not all(x.get(k)==v for k,v in ref.items())]
            else:
                kind=ref["kind"]
                key={"template":"templates","background":"bgs","output":"outputs"}[kind]
                match=lambda x: (x.get("job_id")==ref.get("job_id") and x.get("idx")==ref.get("idx")) if kind=="output" else x.get("id")==ref.get("id")
                removed=next(x for x in state[key] if match(x))
                state[key]=[x for x in state[key] if not match(x)]
                state["trash"].append({**ref,"name":removed.get("download_name") or removed.get("name"),
                                       "original_path":"D:/素材/original.mp4","deleted_at":1700000000})
            result.append({**ref,"status":"done","message":"已恢复" if restore else "已移入回收站"})
        answer(r,{"items":result,"done":sum(i["status"]=="done" for i in result),
                  "failed":sum(i["status"]=="failed" for i in result),"space_freed_bytes":0})
    page.route("**/api/workshop/overview",lists)
    page.route("**/api/workshop/templates?*",lists)
    page.route("**/api/workshop/backgrounds",lists)
    page.route("**/api/workshop/trash**",trash)
    page.add_init_script("""document.addEventListener('DOMContentLoaded',()=>{
        if (!window.pianforgeDesktop) return;
        const old=window.pianforgeDesktop.request;
        window.mcpCalls=[]; window.mcpEnabled=false;
        window.pianforgeDesktop.request=async (action,payload)=>{
          if (!action.startsWith('mcp')) return await old(action,payload);
          window.mcpCalls.push(action);
          if(action==='mcpEnable') window.mcpEnabled=true;
          if(action==='mcpDisable') window.mcpEnabled=false;
          if(action==='mcpCopyConfig') return {copied:true};
          return {enabled:window.mcpEnabled,config:JSON.stringify({mcpServers:{pianforge:{command:'C:/PianForge/python/python.exe',args:['-u','C:/PianForge/app/scripts/mcp_server.py']}}})};
        };
    });""")
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#wsImportPath")
    return ctx,page,state

def test_batch_trash_partial_and_restore(browser):
    ctx,page,state=manage_fixture(browser)
    try:
        dialogs=[]
        def accept(dialog): dialogs.append(dialog.message); dialog.accept()
        page.on("dialog",accept)
        page.locator('[data-ws-tab="outputs"]').click()
        page.locator("#wsExportSelectAll").click()
        page.locator("#wsTrashOutputs").click(timeout=3000)
        page.get_by_text("成片暂时被占用",exact=False).wait_for()
        assert state["trash_calls"]==[[{"kind":"output","job_id":"j_example","idx":0},{"kind":"output","job_id":"j_two","idx":2}]]
        assert "2" in dialogs[0] and "回收站" in dialogs[0]
        page.locator("#wsTrashActionResult").get_by_text("成功 1",exact=False).wait_for()
        page.locator('[data-ws-tab="trash"]').click()
        page.locator("#wsTrashList").get_by_text("成片1.mp4",exact=False).wait_for()
        page.locator("#wsTrashList [data-action='restore-trash-one']").first.click()
        page.locator("#wsTrashEmpty").wait_for(state="visible")
        assert state["restore_calls"]==[[{"kind":"output","job_id":"j_example","idx":0}]]
    finally: ctx.close()

def test_template_and_background_batch_and_active_guard(browser):
    ctx,page,state=manage_fixture(browser)
    try:
        page.on("dialog",lambda d:d.accept())
        page.locator("#wsSelectReadyBtn").click()
        page.locator("#wsTrashTemplates").click(timeout=3000)
        page.wait_for_function("document.querySelectorAll('#wsTemplateGrid .ws-template-card').length===0")
        assert state["trash_calls"][0]==[{"kind":"template","id":"t1"},{"kind":"template","id":"t2"}]
        page.locator('[data-ws-tab="generate"]').click()
        page.locator("#wsBgGrid .ws-bg-card").first.click()
        page.locator("#wsBgGrid .ws-bg-card").last.click()
        page.locator("#wsTrashBackgrounds").click()
        page.wait_for_function("document.querySelectorAll('#wsBgGrid .ws-bg-card').length===0")
        assert state["trash_calls"][1]==[{"kind":"background","id":"b1"},{"kind":"background","id":"b2"}]
    finally: ctx.close()
    ctx,page,state=manage_fixture(browser,active=True)
    try:
        page.locator('[data-ws-tab="outputs"]').click()
        page.locator("#wsExportSelectAll").click()
        assert page.locator("#wsTrashOutputs").is_disabled()
        assert page.locator("#wsOutputsGrid [data-action='trash-output']").first.is_disabled()
        assert not state["trash_calls"]
    finally: ctx.close()

def test_mcp_default_off_optin_copy_and_disable(browser):
    ctx,page,state=manage_fixture(browser)
    try:
        page.locator('[data-ws-tab="mcp"]').click(timeout=3000)
        page.locator("#wsMcpStatus").get_by_text("未启用",exact=False).wait_for()
        page.locator("#wsMcpEnable").click()
        page.locator("#wsMcpStatus").get_by_text("已启用",exact=False).wait_for()
        assert "mcp_server.py" in page.locator("#wsMcpConfig").inner_text()
        assert "token" not in page.locator("#wsMcpConfig").inner_text().lower()
        page.locator("#wsMcpCopy").click()
        page.wait_for_function("window.mcpCalls.includes('mcpCopyConfig')")
        page.locator("#wsMcpDisable").click()
        page.locator("#wsMcpStatus").get_by_text("未启用",exact=False).wait_for()
    finally: ctx.close()
    ctx,page,_=manage_fixture(browser,desktop=False)
    try:
        assert page.locator('[data-ws-tab="trash"]').is_hidden()
        assert page.locator('[data-ws-tab="mcp"]').is_hidden()
    finally: ctx.close()

def purge_fixture(browser,active=False):
    ctx,page,state=manage_fixture(browser,active=active)
    state["trash"]=[
        {"kind":"template","id":"t1","name":"模板甲","deleted_at":1700000000},
        {"kind":"output","job_id":"j_example","idx":0,"name":"成片甲","deleted_at":1700000001}
    ]
    state["purge_previews"]=[]
    state["purge_calls"]=[]
    def answer(r,data):
        r.fulfill(status=200,content_type="application/json",body=json.dumps(data,ensure_ascii=False))
    def clean(it):
        return {"kind":it["kind"],"job_id":it["job_id"],"idx":it["idx"]} if it["kind"]=="output" else {"kind":it["kind"],"id":it["id"]}
    def preview(r):
        payload=r.request.post_data_json
        state["purge_previews"].append(payload)
        refs=[clean(it) for it in state["trash"]] if payload.get("all") else payload["items"]
        answer(r,{"items":refs,"count":len(refs),"estimated_bytes":2048,"protected":1,
                  "retained":[{"kind":"template","id":"t1","reason":"外置源文件保护","path":"E:/原始视频.mp4"}],
                  "preview_token":"preview-exact-1"})
    def purge(r):
        payload=r.request.post_data_json
        state["purge_calls"].append(payload)
        assert payload.get("confirm") is True
        removed=[it for it in payload["items"] if it["kind"]=="template"]
        failed=[{**it,"message":"成片文件暂时被占用"} for it in payload["items"] if it["kind"]!="template"]
        state["trash"]=[it for it in state["trash"] if clean(it) not in removed]
        answer(r,{"removed":removed,"failed":failed,"released_bytes":1024,"space_freed_bytes":1024,
                  "retained":[{"kind":"template","id":"t1","reason":"外置源文件保护","path":"E:/原始视频.mp4"}]})
    page.route("**/api/workshop/trash/purge-preview",preview)
    page.route("**/api/workshop/trash/purge",purge)
    page.locator('[data-ws-tab="trash"]').click()
    page.locator("#wsTrashList").get_by_text("模板甲",exact=False).wait_for()
    return ctx,page,state

def test_purge_single_cancel_and_selected_partial_with_exact_token(browser):
    ctx,page,state=purge_fixture(browser)
    try:
        page.locator("#wsTrashList [data-action='purge-trash-one']").first.click(timeout=3000)
        page.locator("#wsPurgePreviewSummary").get_by_text("1 条",exact=False).wait_for()
        assert state["purge_previews"]==[{"items":[{"kind":"template","id":"t1"}],"all":False}]
        assert not state["purge_calls"]
        page.locator("#wsPurgeCancel").click()
        assert not state["purge_calls"]
        page.locator("#wsTrashSelectAll").click()
        page.locator("#wsPurgeSelected").click()
        page.locator("#wsPurgePreviewSummary").get_by_text("2 条",exact=False).wait_for()
        assert "2.0 KB" in page.locator("#wsPurgePreviewSummary").inner_text()
        assert "不可撤销" in page.locator("#wsPurgePreview").inner_text()
        assert "外置源文件保护" in page.locator("#wsPurgePreview").inner_text()
        assert not state["purge_calls"]
        page.locator("#wsPurgeConfirm").click()
        page.locator("#wsTrashActionResult").get_by_text("成片文件暂时被占用",exact=False).wait_for()
        assert state["purge_calls"]==[{"items":[{"kind":"template","id":"t1"},{"kind":"output","job_id":"j_example","idx":0}],
                                      "confirm":True,"preview_token":"preview-exact-1"}]
        assert "1.0 KB" in page.locator("#wsTrashActionResult").inner_text()
        assert page.locator("#wsTrashList input[data-trash-key]:checked").count()==1
    finally: ctx.close()

def test_purge_all_snapshot_and_generation_guard(browser):
    ctx,page,state=purge_fixture(browser)
    try:
        page.locator("#wsPurgeAll").click(timeout=3000)
        page.locator("#wsPurgePreviewSummary").get_by_text("2 条",exact=False).wait_for()
        assert state["purge_previews"][-1].get("all") is True
        # New trash entry appears after preview; final must not include it.
        state["trash"].append({"kind":"background","id":"b_new","name":"后来删除的背景","deleted_at":1700000002})
        page.locator("#wsPurgeConfirm").click()
        page.locator("#wsTrashActionResult").get_by_text("成功 1",exact=False).wait_for()
        assert state["purge_calls"][-1]["items"] == [{"kind":"template","id":"t1"},{"kind":"output","job_id":"j_example","idx":0}]
        page.locator("#wsTrashList").get_by_text("后来删除的背景",exact=False).wait_for()
    finally: ctx.close()
    ctx,page,state=purge_fixture(browser,active=True)
    try:
        assert page.locator("#wsPurgeAll").is_disabled()
        assert page.locator("#wsTrashList [data-action='purge-trash-one']").first.is_disabled()
        assert not state["purge_previews"] and not state["purge_calls"]
    finally: ctx.close()
