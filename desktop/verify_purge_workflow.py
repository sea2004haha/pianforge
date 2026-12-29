"""Installed permanent-purge acceptance with only an isolated synthetic workshop.

Invoke with the dedicated installer test target (never a customer's installation):
    python desktop/verify_purge_workflow.py --target <install-test-v035>
The fresh sibling directory and proof.json are kept as test evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path
from urllib import error, parse, request


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def ident(ref):
    if ref["kind"] == "output":
        return (ref["kind"], ref["job_id"], ref["idx"])
    return (ref["kind"], ref["id"])


def snapshot(roots):
    """Only files inside the explicitly isolated fixture roots."""
    return {str(p.resolve()): {"size": p.stat().st_size, "sha256": sha(p)}
            for root in roots for p in root.rglob("*") if p.is_file()}


def unchanged(files):
    for path, info in files.items():
        p = Path(path)
        assert p.is_file(), f"Protected file disappeared: {path}"
        assert p.stat().st_size == info["size"] and sha(p) == info["sha256"], f"Protected file changed: {path}"


def main(root):
    root = root.resolve()
    if "install-test-" not in root.name.lower() or "pianforge" not in str(root).lower():
        raise ValueError("Use a dedicated PianForge installer test target, not a customer install")
    assert (root / ".pianforge-install").is_file()
    app = root / "app"
    assert (app / "server.py").is_file()
    py = Path((root / "runtime/python-path.txt").read_text(encoding="utf-8-sig").strip())
    assert py.is_absolute() and py.is_file()
    run = root.parent / (root.name + "-purge-e2e-" + uuid.uuid4().hex[:8])
    run.mkdir(exist_ok=False)
    run = run.resolve()
    print("ISOLATED_PURGE", run, flush=True)

    inp, assets, outs, manual = (run / n for n in ("测试输入", "抠像素材", "自动成片", "独立导出"))
    work, projects = run / "internal/workshop", run / "internal/projects"
    local, tmp = run / "private", run / "tmp"
    for p in (inp, assets, outs, manual, work, projects, local, tmp):
        p.mkdir(parents=True)
        assert p.resolve().is_relative_to(run)

    # Never inherit arbitrary production data, job paths or API credentials.
    env = {
        k: v for k, v in os.environ.items()
        if not k.upper().startswith("PIANFORGE_")
        and not re.search(r"api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd|credential|bearer|token$", k, re.I)
    }
    for k, v in {
        "PIANFORGE_DATA": projects, "PIANFORGE_WORKSHOP": work,
        "PIANFORGE_MODELS": root / "models", "PIANFORGE_TOOLS": root / "tools",
        "HF_HOME": root / "cache/huggingface", "PADDLE_PDX_CACHE_HOME": root / "cache/paddle",
        "U2NET_HOME": root / "cache/u2net", "PIANFORGE_PRIVATE_U2NET_HOME": root / "cache/u2net",
        "PIP_CACHE_DIR": root / "cache/pip", "TEMP": tmp, "TMP": tmp,
        "NUMBA_CACHE_DIR": root / "cache/numba", "TORCH_HOME": root / "cache/torch",
        "XDG_CACHE_HOME": root / "cache/xdg", "LOCALAPPDATA": local,
    }.items():
        env[k] = str(v)
    allow = {"PIANFORGE_BIREFNET_PATH", "PIANFORGE_BGM_PATH", "PIANFORGE_OCR_DET_DIR",
             "PIANFORGE_OCR_REC_DIR", "PIANFORGE_ASR_MODEL", "U2NET_HOME",
             "PIANFORGE_FFMPEG", "PIANFORGE_FFPROBE"}
    reuse = root / "runtime/reuse.json"
    if reuse.is_file():
        for k, v in json.loads(reuse.read_text(encoding="utf-8-sig"))["environment"].items():
            if k in allow and isinstance(v, str) and Path(v).is_absolute() and Path(v).exists():
                env[k] = v
    env.update(PIANFORGE_DESKTOP="1", HF_HUB_OFFLINE="1", PIANFORGE_NO_SEED="1",
               PIANFORGE_SEED_BACKGROUNDS="0", PIANFORGE_AUTO_PREPARE_DEMO="0",
               PIANFORGE_PREP_CONCURRENCY="1", PIANFORGE_GEN_CONCURRENCY="1",
               PIANFORGE_BGM_THREADS="3", PYTHONIOENCODING="utf8", PYTHONDONTWRITEBYTECODE="1")
    opener = request.build_opener(request.ProxyHandler({}))
    proc = log = None
    base = desk = mcp = ""
    proof = {"run": str(run), "checks": []}

    def api(path, method="GET", body=None, auth="desktop", expect=None):
        key, value = ("X-PianForge-Desktop", desk) if auth == "desktop" else ("X-PianForge-MCP", mcp)
        headers = {key: value}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = request.Request(base + path, headers=headers, method=method,
                              data=None if body is None else json.dumps(body).encode("utf8"))
        try:
            with opener.open(req, timeout=45) as r:
                if expect is not None:
                    assert r.status in expect, f"{path}: unexpected successful status {r.status}"
                return json.loads(r.read())
        except error.HTTPError as exc:
            if expect is not None and exc.code in expect:
                return exc.code
            raise RuntimeError(f"{method} {path}: HTTP {exc.code}, {exc.read().decode('utf8','replace')}") from exc

    def start(phase):
        nonlocal proc, log, base, desk, mcp
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        desk, mcp = secrets.token_hex(32), secrets.token_hex(32)
        env.update(PIANFORGE_PORT=str(port), PIANFORGE_DESKTOP_TOKEN=desk, PIANFORGE_MCP_TOKEN=mcp)
        log = (run / f"server-{phase}.log").open("wb")
        proc = subprocess.Popen([str(py), "-u", "server.py"], cwd=app, env=env,
                                stdout=log, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        until = time.monotonic() + 120
        while time.monotonic() < until:
            if proc.poll() is not None:
                raise RuntimeError("Installed service exited")
            try:
                return api("/api/health")
            except OSError:
                time.sleep(.4)
        raise TimeoutError("Installed service startup timed out")

    def stop():
        nonlocal proc, log
        if proc and proc.poll() is None:
            if os.name == "nt":
                # Only the child PID launched by this test.
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                proc.terminate()
            proc.wait(timeout=15)
        proc = None
        if log:
            log.close()
            log = None

    def poll(fn, timeout=240):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            value = fn()
            if value:
                return value
            if proc.poll() is not None:
                raise RuntimeError("Installed service stopped while polling")
            time.sleep(.65)
        raise TimeoutError("Actual workshop operation timed out")

    def internal(url):
        prefix = "/workshop_media/"
        path = parse.unquote(parse.urlsplit(url).path)
        assert path.startswith(prefix), url
        p = (work / path[len(prefix):]).resolve()
        assert p.is_relative_to(work.resolve()), p
        return p

    def trash_ids():
        return {ident(x) for x in api("/api/workshop/trash")["items"]}

    def active_ids(kind):
        return {x["id"] for x in api("/api/workshop/" + kind)["items"]}

    def active_outputs():
        return {(x["job_id"], x["idx"]) for x in api("/api/workshop/outputs")["items"]}

    def preview(items, all_items=False):
        return api("/api/workshop/trash/purge-preview", "POST", {"items": items, "all": all_items})

    def purge_body(snap, confirm=True):
        return {"items": snap["items"], "preview_token": snap["preview_token"], "confirm": confirm}

    try:
        health = start("initial")
        assert health["ok"] and health["version"] == "0.3.5", health
        assert api("/api/workshop/trash")["items"] == []
        assert not active_ids("templates") and not active_ids("backgrounds") and not active_outputs()

        ff = health["ffmpeg"]
        source = inp / "自制无音轨视频.mp4"
        second_source = inp / "保留的另一个模板.mp4"
        subprocess.run([ff, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=0x324739:s=180x320:r=12:d=1",
                        "-vf", "drawbox=x=48:y=95:w=84:h=50:color=yellow:t=fill:enable='gte(t,0.4)'",
                        "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(source)],
                       check=True, env=env)
        shutil.copyfile(source, second_source)
        source_bgs = []
        for name, color in (("浅蓝背景", (65, 110, 205)), ("暖橙背景", (220, 140, 76))):
            p = inp / (name + ".png")
            subprocess.run([str(py), "-c",
                            f"from PIL import Image;import sys;Image.new('RGB',(180,320),{color}).save(sys.argv[1])",
                            str(p)], check=True, env=env)
            source_bgs.append(p)

        api("/api/workshop/storage", "PUT", {"template_dir": str(assets), "output_dir": str(outs)})
        tid = api("/api/workshop/templates/import_path", "POST",
                  {"path": str(source), "auto_prepare": False})["added_ids"][0]
        keep_tid = api("/api/workshop/templates/import_path", "POST",
                       {"path": str(second_source), "auto_prepare": False})["added_ids"][0]
        assert keep_tid != tid
        backgrounds = [api("/api/workshop/backgrounds/import_path", "POST", {"path": str(p)})["items"][0]
                       for p in source_bgs]
        bid = [b["id"] for b in backgrounds]
        assert len(set(bid)) == 2
        prepared = api("/api/workshop/templates/" + tid + "/prepare", "POST")
        assert prepared["queued"]

        def ready():
            r = next(t for t in api("/api/workshop/templates")["items"] if t["id"] == tid)
            assert r["status"] != "failed", r
            return r if r["status"] == "ready" else None

        t = poll(ready)
        pack = assets / tid / "pack/pack.json"
        assert t["pack_ready"] and pack.is_file()
        unknown = assets / tid / "用户自己放的笔记.txt"
        unknown.write_bytes(b"not an application-owned cache leaf")
        print("Prepared actual silent template; unrelated pending template preserved", flush=True)

        jid = api("/api/workshop/generate", "POST", {"template_ids": [tid],
                                                     "background_ids": bid, "motion": 0})["job_id"]

        def complete():
            j = api("/api/workshop/jobs/" + jid)
            assert not j["failed"], j
            return j if j["done"] == 2 and all(i["export_status"] == "completed" for i in j["items"]) else None

        job = poll(complete)
        selected, kept = job["items"]
        selected_idx, keep_idx = selected["idx"], kept["idx"]
        selected_bid, keep_bid = selected["background_id"], kept["background_id"]
        original = {i["idx"]: internal(i["output_url"]) for i in job["items"]}
        hashes = {i: sha(p) for i, p in original.items()}
        for i in job["items"]:
            p = Path(i["export_path"]).resolve()
            assert p.parent == outs.resolve() and sha(p) == hashes[i["idx"]]
        ext = api("/api/workshop/exports", "POST",
                  {"items": [{"job_id": jid, "idx": selected_idx}], "directory": str(manual)})

        def exported():
            rec = api("/api/workshop/exports/" + ext["id"])
            assert not rec["failed"], rec
            return rec if rec["done"] == 1 and rec["status"] == "completed" else None

        copy = poll(exported)
        manual_copy = manual / copy["items"][0]["output_name"]
        assert manual_copy.is_file() and sha(manual_copy) == hashes[selected_idx]
        proof["rendered"] = 2
        proof["independent_export_sha256"] = sha(manual_copy)

        selected_bg = next(b for b in backgrounds if b["id"] == selected_bid)
        kept_bg = next(b for b in backgrounds if b["id"] == keep_bid)
        selected_bg_file = Path(selected_bg["path"]).resolve()
        kept_bg_file = Path(kept_bg["path"]).resolve()
        selected_thumb = work / selected_bg["thumb"]
        kept_thumb = work / kept_bg["thumb"]
        for p in (selected_bg_file, kept_bg_file, selected_thumb, kept_thumb):
            assert p.is_file() and p.resolve().is_relative_to(work.resolve())
        protected = snapshot([inp, outs, manual])
        for p in (unknown, original[keep_idx], internal(kept["poster_url"]), kept_bg_file, kept_thumb):
            protected[str(p.resolve())] = {"size": p.stat().st_size, "sha256": sha(p)}

        targets = [
            {"kind": "template", "id": tid},
            {"kind": "background", "id": selected_bid},
            {"kind": "output", "job_id": jid, "idx": selected_idx},
        ]
        expected = {ident(x) for x in targets}
        moved = api("/api/workshop/trash", "POST", {"items": targets})
        assert moved["done"] == 3 and moved["failed"] == 0 and moved["space_freed_bytes"] == 0, moved
        assert trash_ids() == expected
        assert active_ids("templates") == {keep_tid}
        assert active_ids("backgrounds") == {keep_bid}
        assert active_outputs() == {(jid, keep_idx)}
        assert pack.is_file() and original[selected_idx].is_file() and selected_bg_file.is_file()
        unchanged(protected)

        snap = preview(targets)
        assert snap["count"] == 3 and {ident(x) for x in snap["items"]} == expected, snap
        # The server binds deleted_at and file identities to the opaque preview token.
        assert snap["estimated_bytes"] > 0 and snap["preview_token"], snap
        # No valid desktop confirmation means no destructive operation.
        assert api("/api/workshop/trash/purge", "POST", purge_body(snap, False),
                   expect={400, 403, 409, 422}) in (400, 403, 409, 422)
        assert trash_ids() == expected and pack.is_file() and original[selected_idx].is_file()

        # An enabled MCP session may render/export, but never purge.
        api("/api/mcp/control", "POST", {"enabled": True})
        snap = preview(targets)
        assert api("/api/workshop/trash/purge-preview", "POST", {"items": targets}, auth="mcp", expect={403}) == 403
        assert api("/api/workshop/trash/purge", "POST", purge_body(snap), auth="mcp", expect={403}) == 403
        assert api("/api/mcp/tool", "POST", {"name": "purge_trash", "arguments": {}},
                   auth="mcp", expect={400}) == 400
        api("/api/mcp/control", "POST", {"enabled": False})

        # A changed deletion snapshot cannot reuse the old preview token.
        stale = preview(targets)
        only_bg = [targets[1]]
        assert api("/api/workshop/trash/restore", "POST", {"items": only_bg})["done"] == 1
        time.sleep(.03)
        assert api("/api/workshop/trash", "POST", {"items": only_bg})["done"] == 1
        assert api("/api/workshop/trash/purge", "POST", purge_body(stale),
                   expect={400, 403, 409, 422}) in (400, 403, 409, 422)
        assert trash_ids() == expected and pack.is_file() and original[selected_idx].is_file()
        unchanged(protected)

        # Snapshot file counts/actual sizes immediately before the explicit
        # destructive confirmation; only this fresh isolated fixture is in scope.
        snap = preview([], all_items=True)
        assert snap["count"] == 3 and {ident(x) for x in snap["items"]} == expected
        before = snapshot([work, assets])
        final_body = purge_body(snap)
        result = api("/api/workshop/trash/purge", "POST", final_body)
        assert {ident(x) for x in result["removed"]} == expected and not result["failed"], result
        after = snapshot([work, assets])
        removed = set(before) - set(after)
        actual_bytes = sum(before[p]["size"] for p in removed)
        assert removed and actual_bytes > 0
        assert actual_bytes == result["released_bytes"] == result["space_freed_bytes"], result
        assert actual_bytes == snap["estimated_bytes"], (actual_bytes, snap)
        expected_removed = {str(p.resolve()) for p in (pack, original[selected_idx], selected_bg_file, selected_thumb)}
        assert expected_removed <= removed, (expected_removed, removed)
        assert not trash_ids()
        unchanged(protected)
        assert active_ids("templates") == {keep_tid}
        assert active_ids("backgrounds") == {keep_bid}
        assert active_outputs() == {(jid, keep_idx)}
        assert (assets / tid).is_dir() and unknown.is_file()
        assert result["retained"], "the external source/exported copies and unmanaged file must be retained"

        # Replay and restore cannot resurrect permanently purged records.
        assert api("/api/workshop/trash/purge", "POST", final_body,
                   expect={400, 403, 409, 422}) in (400, 403, 409, 422)
        restored = api("/api/workshop/trash/restore", "POST", {"items": targets})
        assert restored["done"] == 0 and restored["failed"] == 3, restored
        assert not trash_ids()
        unchanged(protected)

        proof.update(trash_moves=3, purged=3, files_removed=len(removed), actual_removed_bytes=actual_bytes,
                     preview_estimated_bytes=snap["estimated_bytes"], exact_released_bytes=result["released_bytes"],
                     protected_files=len(protected), external_and_active_unchanged=True,
                     mcp_preview_denied=403, mcp_purge_denied=403, mcp_tool_unavailable=400,
                     stale_preview_denied=True, unconfirmed_denied=True, replay_denied=True, restored=0,
                     retained_entries=len(result["retained"]),
                     removed_relative_paths=sorted(str(Path(p).relative_to(run)) for p in removed))
        stop()
        assert start("restart")["version"] == "0.3.5"
        assert not trash_ids()
        assert active_ids("templates") == {keep_tid}
        assert active_ids("backgrounds") == {keep_bid}
        assert active_outputs() == {(jid, keep_idx)}
        assert not pack.exists() and not original[selected_idx].exists()
        unchanged(protected)
        proof.update(restart_persistence=True, ok=True)
        print("Permanent purge checked:", json.dumps(proof, ensure_ascii=False), flush=True)
    except BaseException as exc:
        proof.update(ok=False, error_type=type(exc).__name__)
        raise
    finally:
        stop()
        (run / "proof.json").write_text(json.dumps(proof, indent=2, ensure_ascii=False), encoding="utf8")
        print("PROOF", run / "proof.json", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=Path, required=True)
    main(parser.parse_args().target)
