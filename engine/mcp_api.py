"""Restricted MCP facade: no raw media, paths or arbitrary workshop routes."""
from __future__ import annotations
import hmac
import os
from pathlib import Path
import threading
from fastapi import APIRouter, HTTPException, Request
from scripts.mcp_server import VERSION, valid_args
from . import workshop_api

router=APIRouter(prefix="/api/mcp")
_state_lock=threading.RLock()
_enabled=False

def is_enabled():
    with _state_lock:
        return _enabled

def token_matches(request):
    expected=os.environ.get("PIANFORGE_MCP_TOKEN","")
    supplied=request.headers.get("X-PianForge-MCP","")
    return bool(expected) and hmac.compare_digest(expected.encode("utf8"),supplied.encode("utf8"))

def _desktop(request):
    expected=os.environ.get("PIANFORGE_DESKTOP_TOKEN","")
    supplied=request.headers.get("X-PianForge-Desktop","")
    if (os.environ.get("PIANFORGE_DESKTOP")!="1" or not expected
            or not hmac.compare_digest(expected.encode("utf8"),supplied.encode("utf8"))):
        raise HTTPException(403,"Desktop access required")

async def _body(request):
    try:
        raw=await request.body()
        if len(raw)>65536: raise ValueError
        import json
        val=json.loads(raw)
        if not isinstance(val,dict): raise ValueError
        return val
    except Exception:
        raise HTTPException(400,"Invalid request body") from None

@router.post("/control")
async def control(request:Request):
    global _enabled
    _desktop(request)
    body=await _body(request)
    if set(body)!={"enabled"} or type(body["enabled"]) is not bool:
        raise HTTPException(400,"Expected enabled boolean")
    if body["enabled"] and not os.environ.get("PIANFORGE_MCP_TOKEN"):
        raise HTTPException(409,"MCP token unavailable; restart desktop")
    with _state_lock:
        _enabled=body["enabled"]
        return {"enabled":_enabled}

@router.get("/status")
def status(request:Request):
    _desktop(request)
    return {"enabled":is_enabled()}

def _name(value):
    if not isinstance(value,str): return ""
    # Names may have been imported from external metadata. Do not leak paths.
    if "/" in value or "\\" in value or ":" in value:
        return "[name omitted]"
    return "".join(c for c in value if c.isprintable())[:120]

def _fields(rec,keys):
    out={}
    for key in keys:
        value=rec.get(key)
        if key.endswith("name") or key=="title" or key=="job_title":
            out[key]=_name(value)
        elif type(value) in (bool,int,float) or value is None:
            out[key]=value
        elif isinstance(value,str) and len(value)<=64 and all(c.isalnum() or c in "_-. " for c in value):
            out[key]=value
    return out

TEMPLATE=("id","name","status","ready","progress","duration","asset_exists","source_exists","pack_ready")
BACKGROUND=("id","name","exists","builtin","width","height")
ITEM=("idx","job_id","template_id","template_name","background_id","background_name","status","progress","export_status","duration","width","height","output_size")
JOB=("id","title","status","total","done","failed","pending","running","progress")
EXPORT=("id","status","total","done","failed","cancelled","queued","running","progress")

def _job(rec,items=False):
    out=_fields(rec,JOB)
    if items: out["items"]=[_fields(i,ITEM) for i in rec.get("items",[])]
    return out

def _export(rec,svc):
    out=_fields(rec,EXPORT)
    out["items"]=[_fields(i,("job_id","idx","name","status","progress","output_name","bytes","bytes_copied","total_bytes"))
                  for i in rec.get("items",[]) if not svc._hidden("output",i["job_id"],i["idx"])]
    return out

def _page(rows,args,transform):
    offset=args.get("offset",0); limit=args.get("limit",50)
    return {"items":[transform(r) for r in rows[offset:offset+limit]],
            "next_offset":offset+limit if offset+limit<len(rows) else None}

def invoke(name,args,svc):
    if not valid_args(name,args):
        raise HTTPException(400,"Unknown tool or invalid arguments")
    with svc.lock:
        if name=="health":
            return {"ok":True,"version":VERSION,"output_folder_configured":bool(svc.storage_settings.get("output_dir"))}
        if name=="list_templates":
            return _page(svc.templates_view(),args,lambda r:_fields(r,TEMPLATE))
        if name=="list_backgrounds":
            return _page(svc.backgrounds_view(),args,lambda r:_fields(r,BACKGROUND))
        if name=="list_jobs":
            return _page(svc.jobs_view(args.get("offset",0)+args.get("limit",50)+1),args,lambda r:_job(r))
        if name=="list_outputs":
            return _page(svc.outputs_view(args.get("offset",0)+args.get("limit",50)+1),args,lambda r:_fields(r,ITEM))
        if name=="prepare_templates":
            ids=args["template_ids"]
            if any(svc._find_template(i) is None for i in ids):
                raise HTTPException(404,"Active template not found")
            return {"items":[{"id":i,"queued":svc.enqueue_prepare(i)} for i in ids]}
        if name=="render":
            return _job(svc.create_job(args["template_ids"],args["background_ids"],motion=args.get("motion")),True)
        if name=="job_status":
            return _job(svc.job_view(args["job_id"]),True)
        if name in ("export_outputs","retry_export"):
            dest=svc.storage_settings.get("output_dir")
            if not dest:
                raise HTTPException(409,"Configure an output folder in desktop settings first")
            if name=="export_outputs":
                return _export(svc.start_export(args["items"],dest),svc)
            record=svc.export_get(args["export_id"])
            if os.path.normcase(os.path.normpath(record["directory"]))!=os.path.normcase(os.path.normpath(dest)):
                raise HTTPException(409,"Export destination no longer matches configured folder")
            return _export(svc.export_retry(args["export_id"]),svc)
        if name=="export_status":
            return _export(svc.export_get(args["export_id"]),svc)
    raise HTTPException(400,"Unknown tool")

@router.post("/tool")
async def call(request:Request):
    if os.environ.get("PIANFORGE_DESKTOP")!="1" or not token_matches(request):
        raise HTTPException(403,"MCP access denied")
    data=await _body(request)
    if set(data)!={"name","arguments"} or not valid_args(data["name"],data["arguments"]):
        raise HTTPException(400,"Unknown tool or invalid arguments")
    with _state_lock:
        if not _enabled:
            raise HTTPException(403,"MCP disabled")
        try:
            return {"result":invoke(data["name"],data["arguments"],workshop_api.service)}
        except HTTPException as exc:
            safe={400:"Invalid request or unavailable resource",404:"Active item not found",409:"Item not ready or output folder not configured",507:"Insufficient disk space"}
            raise HTTPException(exc.status_code,safe.get(exc.status_code,"Local operation failed")) from None
        except Exception:
            raise HTTPException(500,"Local operation failed; inspect desktop job status") from None
