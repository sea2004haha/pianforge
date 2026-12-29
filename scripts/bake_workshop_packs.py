"""为工坊模板批量烘焙「预制快渲层」（可重复执行；已有有效 pack 默认跳过）。

用法：
    python scripts/bake_workshop_packs.py                 # 烘焙所有缺少 pack 的模板
    python scripts/bake_workshop_packs.py --force         # 全部重烘
    python scripts/bake_workshop_packs.py --only t_xxx    # 只烘指定模板
    python scripts/bake_workshop_packs.py --concurrency 3
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.template_pack import load_pack  # noqa: E402


def bake_one(rec: dict, templates_dir: Path, force: bool) -> dict:
    tid = rec["id"]
    tdir = templates_dir / tid
    if not force:
        old = load_pack(tdir)
        if old:
            return {"id": tid, "name": rec.get("name"), "skipped": True, "bake_seconds": old.get("bake_seconds")}
    t0 = time.time()
    progress = tdir / "_bake_progress.json"
    cmd = [sys.executable, "-m", "engine.template_pack", "bake", "--template-dir", str(tdir),
           "--source", rec["source_path"], "--progress-json", str(progress)]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    cp = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    ok = cp.returncode == 0 and load_pack(tdir) is not None
    return {"id": tid, "name": rec.get("name"), "ok": ok, "elapsed": round(time.time() - t0, 1),
            "stderr": cp.stderr.decode("utf-8", "replace")[-600:] if not ok else ""}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workshop-dir", default=str(ROOT / "data" / "workshop"))
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--concurrency", type=int, default=2)
    a = ap.parse_args(argv)
    wdir = Path(a.workshop_dir)
    tpls = json.loads((wdir / "templates.json").read_text(encoding="utf-8"))
    if a.only:
        tpls = [t for t in tpls if t["id"] in set(a.only)]
    todo = [t for t in tpls if t.get("status") == "ready" and Path(t.get("source_path", "")).exists()]
    print(f"templates ready={len(todo)} concurrency={max(1, a.concurrency)}", flush=True)
    failures = []
    with ThreadPoolExecutor(max_workers=max(1, a.concurrency)) as pool:
        futs = {pool.submit(bake_one, t, wdir / "templates", a.force): t for t in todo}
        for fut in as_completed(futs):
            res = fut.result()
            print(json.dumps(res, ensure_ascii=False), flush=True)
            if res.get("ok") is False:
                failures.append(res)
    print(f"done ok={len(todo) - len(failures)} failed={len(failures)}", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
