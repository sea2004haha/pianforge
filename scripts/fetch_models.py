"""Download and verify the optional local ONNX weights used by PianForge.

The repository does not redistribute model weights. This helper fetches the two
public Hugging Face ONNX files, checks their SHA-256, and writes them under
``models/`` (or ``--models-dir`` / ``PIANFORGE_MODELS``).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

MODELS = {
    "birefnet": {
        "filename": "birefnet_lite.onnx",
        "url": "https://huggingface.co/onnx-community/BiRefNet_lite-ONNX/resolve/main/onnx/model.onnx?download=true",
        "sha256": "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333",
        "size": 224005088,
    },
    "bgm": {
        "filename": "bgm_hd.onnx",
        "url": "https://huggingface.co/onnx-community/BackgroundMattingV2-hd/resolve/main/onnx/model.onnx?download=true",
        "sha256": "6d6c3fbecbc330d070c3d89c7542ef476f849e7d5e7e8c914f85ba5730d744dd",
        "size": 20007646,
    },
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(path: Path, expected: dict) -> tuple[bool, str]:
    if not path.exists():
        return False, "missing"
    actual_size = path.stat().st_size
    if actual_size != expected["size"]:
        return False, f"size {actual_size} != {expected['size']}"
    actual_sha = sha256_file(path)
    if actual_sha != expected["sha256"]:
        return False, f"sha256 {actual_sha} != {expected['sha256']}"
    return True, actual_sha


def download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "PianForge-model-fetch/1.0"})
    print(f"downloading {url}")
    with urllib.request.urlopen(request, timeout=120) as response, part.open("wb") as out:
        shutil.copyfileobj(response, out, length=1024 * 1024)
    part.replace(target)


def main() -> int:
    parser = argparse.ArgumentParser(description="Download PianForge ONNX model weights")
    parser.add_argument("--check", action="store_true", help="only verify existing files; do not download")
    parser.add_argument("--force", action="store_true", help="re-download even if a valid file already exists")
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=Path(os.environ.get("PIANFORGE_MODELS", str(ROOT / "models"))),
        help="destination directory (default: models/)",
    )
    parser.add_argument("--only", choices=sorted(MODELS), action="append", help="fetch/check only this model (repeatable)")
    args = parser.parse_args()

    failed = False
    names = args.only or list(MODELS)
    for name in names:
        expected = MODELS[name]
        target = args.models_dir / expected["filename"]
        ok, info = verify(target, expected)
        if ok and not args.force:
            print(f"[ok] {name}: {target} ({info})")
            continue
        if args.check:
            print(f"[FAIL] {name}: {target} ({info})", file=sys.stderr)
            failed = True
            continue
        try:
            download(expected["url"], target)
        except Exception as exc:  # network/proxy/TLS errors should be readable
            print(f"[FAIL] {name}: download failed: {exc}", file=sys.stderr)
            failed = True
            continue
        ok, info = verify(target, expected)
        if ok:
            print(f"[ok] {name}: {target} ({info})")
        else:
            print(f"[FAIL] {name}: verification failed after download ({info})", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
