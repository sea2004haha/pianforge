"""MCP bridge regression tests with no real user data."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
MODERN={"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}
def rpc(i,method,params=None):
    return {"jsonrpc":"2.0","id":i,"method":method,"params":params or {}}

def test_stdio_modern_and_legacy_protocol(tmp_path):
    root=tmp_path/"installed"
    root.mkdir()
    (root/".pianforge-install").write_text("PianForge.Desktop.Install.v1")
    messages=[rpc(1,"server/discover",{"_meta":MODERN}),
              rpc(2,"tools/list",{"_meta":MODERN}),
              rpc(3,"tools/call",{"_meta":MODERN,"name":"render","arguments":{"template_ids":["../etc"],"background_ids":["b_123"]}}),
              rpc(4,"tools/call",{"_meta":MODERN,"name":"health"}),
              rpc(5,"initialize",{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"test","version":"1"}}),
              {"jsonrpc":"2.0","method":"notifications/initialized"},
              rpc(6,"ping"),rpc(7,"tools/list")]
    env={k:v for k,v in os.environ.items() if not any(t in k.upper() for t in ("API_KEY","SECRET","TOKEN","PASSWORD"))}
    env["LOCALAPPDATA"]=str(tmp_path/"local")
    p=subprocess.run([sys.executable,"-B",str(ROOT/"scripts/mcp_server.py"),"--install-root",str(root)],
                     input="".join(json.dumps(m)+"\n" for m in messages),capture_output=True,text=True,
                     encoding="utf8",env=env,timeout=20)
    assert p.returncode==0
    replies={r["id"]:r for r in map(json.loads,p.stdout.splitlines())}
    assert len(replies)==7
    assert "2026-07-28" in replies[1]["result"]["supportedVersions"]
    assert replies[2]["result"]["resultType"]=="complete"
    assert replies[3]["error"]["code"]==-32602
    assert replies[4]["result"]["isError"]
    assert replies[5]["result"]["protocolVersion"]=="2025-11-25"
    assert "result" in replies[6] and "tools" in replies[7]["result"]

def test_real_loopback_token_scope_and_sdk(tmp_path):
    import asyncio
    import hashlib
    import http.client
    import importlib.util
    import socket
    import time
    import pytest
    root=tmp_path/"installed";root.mkdir()
    (root/".pianforge-install").write_text("PianForge.Desktop.Install.v1")
    work=tmp_path/"workshop";work.mkdir()
    # Registered records may contain private source paths. Only public fields may leave MCP.
    (work/"templates.json").write_text(json.dumps([
        {"id":"t_11111111","name":"Template","status":"ready","source_path":"C:/private/file.mp4"},
        {"id":"t_22222222","name":"Trash","status":"ready","source_path":"C:/private/trash.mp4"}]))
    env={k:v for k,v in os.environ.items() if not any(t in k.upper() for t in ("API_KEY","SECRET","TOKEN","PASSWORD"))}
    desktop="d"*64; token="m"*64
    with socket.socket() as s:
        s.bind(("127.0.0.1",0));port=s.getsockname()[1]
    env.update(PIANFORGE_DESKTOP="1",PIANFORGE_DESKTOP_TOKEN=desktop,PIANFORGE_MCP_TOKEN=token,
               PIANFORGE_PORT=str(port),PIANFORGE_DATA=str(tmp_path/"data"),PIANFORGE_WORKSHOP=str(work),
               PIANFORGE_NO_SEED="1",PIANFORGE_SEED_BACKGROUNDS="0",PIANFORGE_AUTO_PREPARE_DEMO="0",
               LOCALAPPDATA=str(tmp_path/"local"),PYTHONDONTWRITEBYTECODE="1")
    child=subprocess.Popen([sys.executable,"-B",str(ROOT/"server.py")],cwd=ROOT,env=env,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def req(method,path,body=None,headers=None):
        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=6)
        try:
            headers={"Content-Type":"application/json",**(headers or {})}
            conn.request(method,path,None if body is None else json.dumps(body),headers)
            r=conn.getresponse()
            return r.status,json.loads(r.read())
        finally: conn.close()
    dhead={"X-PianForge-Desktop":desktop}; mhead={"X-PianForge-MCP":token}
    body={"name":"list_templates","arguments":{}}
    try:
        for _ in range(100):
            if child.poll() is not None: pytest.fail("isolated backend exited")
            try:
                if req("GET","/api/mcp/status",headers=dhead)==(200,{"enabled":False}):break
            except OSError:time.sleep(.1)
        else:pytest.fail("isolated backend startup timed out")
        assert req("POST","/api/mcp/tool",body,mhead)[0]==403
        assert req("POST","/api/mcp/control",{"enabled":True},mhead)[0]==403
        assert req("POST","/api/mcp/control",{"enabled":True},dhead)==(200,{"enabled":True})
        for path in ("/api/projects","/api/mcp/status","/api/workshop/templates"):
            assert req("GET",path,headers=mhead)[0]==403
        assert req("POST","/api/mcp/tool",body,{"X-PianForge-MCP":"wrong"})[0]==403
        assert req("POST","/api/mcp/tool",body,{**mhead,"Host":"wrong.local"})[0]==403
        assert req("POST","/api/mcp/tool",body,{**mhead,"Origin":"https://foreign.example"})[0]==403
        assert req("POST","/api/mcp/tool",{"name":"export_outputs","arguments":{"items":[{"job_id":"j_11111111","idx":1}],"directory":"C:/private"}},mhead)[0]==400
        status,result=req("POST","/api/mcp/tool",body,mhead)
        assert status==200 and len(result["result"]["items"])==2
        assert "C:/private" not in json.dumps(result)
        assert req("POST","/api/mcp/tool",{"name":"export_outputs","arguments":{"items":[{"job_id":"j_11111111","idx":1}]}},mhead)[0]==409
        # A real descriptor and subprocess (no mock transport).
        path=Path(env["LOCALAPPDATA"])/"PianForgeMcpSessions"/(hashlib.sha256(os.path.normpath(str(root.resolve())).upper().encode("utf8")).hexdigest()[:24]+".json")
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"port":port,"token":token,"pid":child.pid,"install_root":str(root)}))
        messages=[rpc(1,"tools/call",{"_meta":MODERN,"name":"list_templates","arguments":{}})]
        p=subprocess.run([sys.executable,"-B",str(ROOT/"scripts/mcp_server.py"),"--install-root",str(root)],
                         input=json.dumps(messages[0])+"\n",capture_output=True,text=True,encoding="utf8",env=env,timeout=15)
        assert p.returncode==0
        assert len(json.loads(p.stdout)["result"]["structuredContent"]["items"])==2
        assert token not in p.stdout and token not in p.stderr
        # Desktop may tombstone existing records. They disappear from MCP.
        assert req("POST","/api/workshop/trash",{"items":[{"kind":"template","id":"t_22222222"}]},dhead)[0]==200
        assert [i["id"] for i in req("POST","/api/mcp/tool",body,mhead)[1]["result"]["items"]]==["t_11111111"]
        assert req("POST","/api/mcp/tool",{"name":"prepare_templates","arguments":{"template_ids":["t_22222222"]}},mhead)[0]==404
        if importlib.util.find_spec("mcp"):
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
            async def sdk():
                params=StdioServerParameters(command=sys.executable,args=["-B",str(ROOT/"scripts/mcp_server.py"),"--install-root",str(root)],env=env)
                async with stdio_client(params) as (reader,writer):
                    async with ClientSession(reader,writer) as session:
                        init=await session.initialize()
                        assert init.serverInfo.name=="pianforge"
                        tools=await session.list_tools()
                        assert "render" in {t.name for t in tools.tools}
                        result=await session.call_tool("health",{})
                        assert not result.isError
                        assert result.structuredContent["ok"] is True
            asyncio.run(sdk())
        assert req("POST","/api/mcp/control",{"enabled":False},dhead)==(200,{"enabled":False})
        assert req("POST","/api/mcp/tool",body,mhead)[0]==403
    finally:
        child.terminate()
        child.wait(timeout=15)


def test_missing_localappdata_uses_windows_known_folder(monkeypatch,tmp_path):
    import pytest
    if os.name!="nt": pytest.skip("Windows known-folder fallback")
    from scripts import mcp_server
    monkeypatch.delenv("LOCALAPPDATA",raising=False)
    folder=mcp_server.descriptor_path(tmp_path)
    assert folder.parent.name=="PianForgeMcpSessions"
    assert folder.parent.parent.is_absolute()


def test_session_fallback_and_newer_descriptor(tmp_path,monkeypatch):
    import time
    from scripts import mcp_server as m
    root=tmp_path/"installed"
    root.mkdir()
    (root/".pianforge-install").write_text("PianForge.Desktop.Install.v1")
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    primary=m.descriptor_path(root)
    fallback=root/"runtime"/"PianForgeMcpSessions"/primary.name
    fallback.parent.mkdir(parents=True)
    desc={"port":21002,"token":"b"*64,"pid":os.getpid(),"install_root":str(root)}
    fallback.write_text(json.dumps(desc))
    assert m.read_session(root)==(21002,"b"*64)
    primary.parent.mkdir(parents=True)
    primary.write_text(json.dumps(dict(desc,port=21001,token="a"*64)))
    old=time.time()-300
    os.utime(primary,(old,old))
    assert m.read_session(root)==(21002,"b"*64)
    # A newer malformed descriptor must not displace the valid private one.
    primary.write_text(json.dumps(dict(desc,install_root=str(tmp_path/"other"))))
    assert m.read_session(root)==(21002,"b"*64)
    # A newer valid primary is preferred when both are present.
    primary.write_text(json.dumps(dict(desc,port=21003,token="c"*64)))
    newer=time.time()+3
    os.utime(primary,(newer,newer))
    assert m.read_session(root)==(21003,"c"*64)
    # No known-folder resolution is needed if there is a valid fallback.
    def unavailable(root):
        raise m.BridgeError("no primary")
    monkeypatch.setattr(m,"descriptor_path",unavailable)
    assert m.read_session(root)==(21002,"b"*64)


def test_descriptor_reparse_ancestor_rejected(tmp_path,monkeypatch):
    import pytest
    from scripts import mcp_server as m
    root=tmp_path/"installed";root.mkdir()
    (root/".pianforge-install").write_text("PianForge.Desktop.Install.v1")
    actual=tmp_path/"actual";actual.mkdir()
    link=tmp_path/"linked"
    if os.name=="nt":
        made=subprocess.run(["cmd.exe","/c","mklink","/J",str(link),str(actual)],capture_output=True)
        if made.returncode: pytest.skip("junction creation unavailable")
    else:
        link.symlink_to(actual,target_is_directory=True)
    monkeypatch.setenv("LOCALAPPDATA",str(link))
    candidate=m.descriptor_path(root)
    candidate.parent.mkdir()
    candidate.write_text(json.dumps({"port":21002,"token":"b"*64,"pid":os.getpid(),"install_root":str(root)}))
    with pytest.raises(m.BridgeError): m.read_session(root)
