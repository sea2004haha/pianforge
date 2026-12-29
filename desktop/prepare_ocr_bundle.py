"""Build-only official OCR resource preparation; never scan user caches."""
from __future__ import annotations
import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import ocr_resources as ocr

MANIFEST_SHA = "4833fdefc614293d8e6b241a67076bab61d343c0a592094616e4513a515e0922"


def prepare(output: Path, archives: Path | None = None):
    manifest = ROOT / "desktop" / "OCRBundleManifest.json"
    if ocr.sha256(manifest) != MANIFEST_SHA:
        raise RuntimeError("Pinned OCR release manifest differs")
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    expected = spec["files"]

    def verified(root):
        if not root.is_dir() or not ocr._plain_path(root):
            return False
        paths = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}
        return set(paths) == set(expected) and all(
            ocr._plain_path(p) and p.stat().st_size == expected[n]["size"]
            and ocr.sha256(p) == expected[n]["sha256"] for n, p in paths.items()
        )

    if output.exists():
        if not verified(output):
            raise RuntimeError("Existing OCR bundle is not the approved bundle; choose a new output path")
        print("Verified existing OCR resources:", output)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    if not ocr._plain_path(output):
        raise RuntimeError("Refusing a reparse-point output")
    with tempfile.TemporaryDirectory(prefix="ocr-resource-stage-", dir=output.parent) as temp:
        candidate = Path(temp) / "bundle"
        candidate.mkdir()
        for name in ocr.RELEASES:
            archive = archives / (name + ".tar") if archives else None
            ocr.obtain_model(name, candidate / name, archive=archive if archive and archive.is_file() else None)
        license_spec = expected["OCR-models-LICENSE.txt"]
        ocr._download(ocr.LICENSE_URL, candidate / "OCR-models-LICENSE.txt",
                      license_spec["size"], license_spec["sha256"])
        (candidate / "OCR-models-NOTICE.md").write_text(ocr.NOTICE, encoding="utf-8", newline="\n")
        if not verified(candidate):
            raise RuntimeError("Exact official archive, license or notice verification failed")
        if output.exists():
            raise RuntimeError("Bundle output appeared during preparation; not overwriting")
        candidate.rename(output)
    if not verified(output):
        raise RuntimeError("Published OCR bundle verification failed")
    print("Verified and prepared approved official OCR resources:", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "desktop" / "obj" / "ocr-offline-resources")
    parser.add_argument("--archives-dir", type=Path, default=ROOT / "desktop" / "obj" / "ocr-offline-archives")
    args = parser.parse_args()
    prepare(args.output.resolve(), args.archives_dir.resolve())
