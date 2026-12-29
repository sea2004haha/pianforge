"""Verified official PP-OCRv5 mobile CPU inference resources.

Only these six Apache-2.0 model files are eligible for offline packaging.
Direct model repair uses the published Paddle BOS archives first and then
the PaddlePaddle Hugging Face repos. All bytes independently authenticated.
No user cache is overwritten, and archive extraction never trusts member paths.
"""
from __future__ import annotations
import functools
import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath

RELEASES = {
    "PP-OCRv5_mobile_det": {
        "archive_size": 4935680,
        "archive_sha256": "50446e5d01ac2a73d5319c89513281f6578414c888c602f9af13f93feefffc58",
        "hf_revision": "0d63e78e2b680928f6b1747d76a08db6e645efb7",
        "files": {
            "inference.json": (229777, "05feef1acb00aa4cd7362b15f7f501fc4f99d7b1fa73c1c871e0c7b1504b0f5c"),
            "inference.pdiparams": (4692937, "afa1820cb16c1fd0dad589d0f8b389139061c1ef6d68019685fd07be997dda5b"),
            "inference.yml": (903, "98069072e1b6b37d727fd9d9f11725faa46d6ea0de012f2ed26caea011c37699"),
        },
    },
    "PP-OCRv5_mobile_rec": {
        "archive_size": 16834560,
        "archive_sha256": "566b9512b34e34a9f0db54d87b51fa5a0b9ed2cf1ab7e49728cc0b8b5a64f414",
        "hf_revision": "682f20538d8c086cb2128e5cfac775e6c4904e85",
        "files": {
            "inference.json": (217724, "24587345250c7332d0fc6f9a44e794d078cdaeb64c302fef906f325619de2569"),
            "inference.pdiparams": (16458665, "2460da90875937c94db97eba74ae3d9e5d4c4c57c42f1f41531c09a26bcc771a"),
            "inference.yml": (148345, "5dfeb2777f6d0db8177d8128a8acfcf6e6276dc4ac73ea3bf0dc06d6a5e85d8e"),
        },
    },
}
BOS = "https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/"
LICENSE_URL = "https://www.apache.org/licenses/LICENSE-2.0.txt"
NOTICE = """# Bundled OCR model attribution

PaddlePaddle / PaddleOCR authors: PP-OCRv5_mobile_det and PP-OCRv5_mobile_rec,
Paddle 3.0.0 official inference model archives. License: Apache License 2.0.
The six model inference files are unmodified; only their package directory
was normalized for local offline installation. No publisher endorsement is implied.

Official documentation:
https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/inference_deployment/local_inference/cpp/OCR.en.md

Official model repositories and license declarations:
https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_det
https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_rec

Original archives:
https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv5_mobile_det_infer.tar
SHA256: 50446e5d01ac2a73d5319c89513281f6578414c888c602f9af13f93feefffc58
https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv5_mobile_rec_infer.tar
SHA256: 566b9512b34e34a9f0db54d87b51fa5a0b9ed2cf1ab7e49728cc0b8b5a64f414

See OCR-models-LICENSE.txt for applicable Apache License 2.0 text.
"""


def sha256(path: Path) -> str:
    digest=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(512*1024),b""):
            digest.update(chunk)
    return digest.hexdigest()


@functools.lru_cache(maxsize=36)
def _hash_cached(path: str, size: int, mtime: int, ctime: int) -> str:
    return sha256(Path(path))


def _matches(p: Path, size: int, digest: str) -> bool:
    try:
        st=p.stat()
        return p.is_file() and st.st_size==size and _hash_cached(str(p.resolve()),st.st_size,
                                                                st.st_mtime_ns,st.st_ctime_ns)==digest
    except (OSError,ValueError):
        return False


def verified_model(name: str, path: Path) -> bool:
    return all(_matches(path/fn,size,digest) for fn,(size,digest) in RELEASES[name]["files"].items())


def _download(url: str, path: Path, expected_size: int, expected_sha: str):
    request=urllib.request.Request(url,headers={"User-Agent":"PianForge/OCR-installer-1","Accept":"*/*"})
    n=0
    digest=hashlib.sha256()
    with urllib.request.urlopen(request,timeout=25) as src,path.open("xb") as out:
        while True:
            block=src.read(512*1024)
            if not block:break
            n+=len(block)
            if n>expected_size:
                raise RuntimeError("文件长度超过官方固定值")
            digest.update(block)
            out.write(block)
    if n!=expected_size or digest.hexdigest()!=expected_sha:
        raise RuntimeError("文件长度或 SHA-256 与固定官源版本不符")


def extract_archive(name: str, archive: Path, dest: Path):
    """Verify archive and exact members before creating files. Never extractall."""
    release=RELEASES[name]
    if not _matches(archive,release["archive_size"],release["archive_sha256"]):
        raise RuntimeError("官方 OCR tar 的长度或 SHA-256 不符")
    required=release["files"]
    selected={}
    with tarfile.open(archive,"r:*") as tf:
        for member in tf:
            p=PurePosixPath(member.name)
            if p.is_absolute() or ".." in p.parts or member.issym() or member.islnk():
                raise RuntimeError("拒绝不安全 OCR 压缩包成员")
            if p.name not in required:
                continue
            if p.parts!=(name+"_infer",p.name) or not member.isfile() or p.name in selected:
                raise RuntimeError("OCR 压缩包成员路径或类型异常")
            size,digest=required[p.name]
            if member.size!=size:
                raise RuntimeError("OCR 模型成员长度不符")
            data=tf.extractfile(member).read(size+1)
            if len(data)!=size or hashlib.sha256(data).hexdigest()!=digest:
                raise RuntimeError("OCR 模型成员完整性不符")
            selected[p.name]=data
    if set(selected)!=set(required):
        raise RuntimeError("OCR 官方压缩包缺少必要推理文件")
    dest.mkdir(parents=True,exist_ok=False)
    for fn,data in selected.items():
        (dest/fn).write_bytes(data)
    if not verified_model(name,dest):
        raise RuntimeError("OCR 推理文件写入核验失败")


def obtain_model(name: str, dest: Path, log=print, archive: Path|None=None):
    """Create a new verified directory from explicit official archive or two
    bounded official HTTPS sources. Existing valid output is reused."""
    if verified_model(name,dest):
        return
    if dest.exists():
        raise RuntimeError("目标 OCR 模型目录已有内容；为保护文件，不覆盖")
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ocr-stage-",dir=dest.parent) as stage_s:
        stage=Path(stage_s)
        candidate=stage/"candidate"
        if archive is not None:
            extract_archive(name,archive,candidate)
        else:
            archive_path=stage/(name+".tar")
            release=RELEASES[name]
            url=BOS+name+"_infer.tar"
            try:
                log(f"正在从 Paddle 官方 BOS 下载 {name} …")
                _download(url,archive_path,release["archive_size"],release["archive_sha256"])
                extract_archive(name,archive_path,candidate)
            except Exception as first:
                log(f"[warn] Paddle 官方 BOS 获取失败 ({type(first).__name__}): {first}；改试官方 PaddlePaddle Hugging Face")
                candidate=stage/"hf-candidate"
                candidate.mkdir()
                try:
                    for fn,(size,digest) in release["files"].items():
                        url=f"https://huggingface.co/PaddlePaddle/{name}/resolve/{release['hf_revision']}/{fn}"
                        _download(url,candidate/fn,size,digest)
                except Exception as second:
                    raise RuntimeError(f"两个 Paddle 官源均未成功；BOS: {type(first).__name__}; HF: {type(second).__name__}: {second}") from second
        if not verified_model(name,candidate):
            raise RuntimeError("OCR 官方模型校验未通过")
        # Atomic publication of a genuinely new directory. Never remove
        # another process's directory or overwrite a user's existing cache.
        if dest.exists():
            if verified_model(name,dest):
                return
            raise RuntimeError("OCR 目标目录在下载期间已出现，不覆盖")
        os.replace(candidate,dest)
    log(f"[ok] {name} 的三个推理文件通过 SHA-256 校验")


def _plain_path(path: Path) -> bool:
    """Do not create/cache through symlinks, junctions, or reparse points."""
    try:
        for p in [*reversed(path.parents),path]:
            try:
                st=p.lstat()
            except FileNotFoundError:
                continue
            if p.is_symlink() or getattr(st,"st_file_attributes",0)&0x400:
                return False
        return True
    except OSError:
        return False


def _safe_model_dir(name: str, path: Path) -> bool:
    return (_plain_path(path) and all(_plain_path(path/fn) for fn in RELEASES[name]["files"])
            and verified_model(name,path))


def ascii_compatible_model(name: str, source: Path, install_root: Path,
                           extra_ascii_sources=(), log=print) -> Path:
    """Paddle Windows PIR C++ file-open fails for some Unicode paths.
    Reuse an exact ASCII copy if one exists, otherwise create a model-only
    compatibility cache in a private app-specific ASCII path, with no writes
    to the original source or shared model cache.
    """
    if not verified_model(name,source):
        raise RuntimeError("原OCR模型完整性不符，无法创建兼容路径")
    if os.name!="nt" or str(source).isascii():
        return source
    explicit=os.environ.get("PIANFORGE_OCR_ASCII_CACHE")
    if not explicit:
        for item in extra_ascii_sources:
            p=Path(item)
            if str(p).isascii() and _safe_model_dir(name,p):
                return p
    identity=hashlib.sha256((str(Path.home())+"|"+str(install_root.resolve())+"|"+
                            "|".join(r["archive_sha256"] for r in RELEASES.values())).encode("utf8")).hexdigest()[:24]
    if explicit:
        bases=[Path(explicit)]
    else:
        # Prefer the normal user-writable private folders, then the nearest
        # ASCII parent of the chosen application model directory.
        bases=[Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else Path.home()/"AppData"/"Local",
               Path(tempfile.gettempdir()), *install_root.parents]
    errors=[]
    seen=set()
    for base in bases:
        if not base.is_absolute() or not str(base).isascii() or base in seen:
            continue
        seen.add(base)
        cache=base/"PianForgeOCRCache"/identity
        if not _plain_path(cache):
            errors.append("存在重解析点")
            continue
        try:
            cache.mkdir(parents=True,exist_ok=True)
            if not _plain_path(cache):
                raise RuntimeError("缓存路径存在重解析点")
            # Never replace an invalid existing directory. The deterministic
            # alternate allows one safe repair while preserving prior bytes.
            token=RELEASES[name]["archive_sha256"][:12]
            for dest in (cache/name,cache/(name+"-"+token)):
                if _safe_model_dir(name,dest):
                    return dest
                if dest.exists() or dest.is_symlink() or not _plain_path(dest):
                    continue
                with tempfile.TemporaryDirectory(prefix="stage-",dir=cache) as stage:
                    candidate=Path(stage)/"model"
                    candidate.mkdir()
                    for fn in RELEASES[name]["files"]:
                        shutil.copyfile(source/fn,candidate/fn)
                    if not _safe_model_dir(name,candidate):
                        raise RuntimeError("OCR兼容路径校验失败")
                    if dest.exists() or not _plain_path(dest):
                        if _safe_model_dir(name,dest):
                            return dest
                        continue
                    os.replace(candidate,dest)
                if not _safe_model_dir(name,dest):
                    raise RuntimeError("OCR兼容路径发布校验失败")
                log(f"[ok] {name} 中文路径兼容缓存已校验：{dest}")
                return dest
        except (OSError,RuntimeError) as exc:
            errors.append(type(exc).__name__)
            continue
    raise RuntimeError("PaddleOCR 在 Windows 需要可读取的英文路径；未能创建安全的私有兼容缓存。"
                       "请在安装器选择可写的英文路径后修复组件。")


def build_bundle(out: Path, archives_dir: Path, manifest_path: Path):
    # Build only explicit resource output; no scanning of user caches.
    if out.exists():
        raise RuntimeError("资源目录已存在；为保护既有文件，请使用新的输出目录")
    out.mkdir(parents=True)
    for name in RELEASES:
        # The independent probe names archives '<name>.tar'.
        obtain_model(name,out/name,archive=archives_dir/(name+".tar"))
    lic=out/"OCR-models-LICENSE.txt"
    with urllib.request.urlopen(LICENSE_URL,timeout=25) as src:
        text=src.read(24*1024)
    if not (b"Apache License" in text and b"Version 2.0" in text and b"END OF TERMS AND CONDITIONS" in text):
        raise RuntimeError("Apache 官方许可证正文获取失败")
    lic.write_bytes(text)
    (out/"OCR-models-NOTICE.md").write_text(NOTICE,encoding="utf8",newline="\n")
    files={}
    for p in sorted(out.rglob("*")):
        if p.is_file():
            files[p.relative_to(out).as_posix()]={"bytes":p.stat().st_size,"size":p.stat().st_size,"sha256":sha256(p)}
    assert len(files)==8
    payload={"schema":1,"license":"Apache-2.0","license_url":LICENSE_URL,"model_source":"PaddlePaddle official",
             "release":"paddle3.0.0","files":files,
             "archives":{name:{"size":r["archive_size"],"sha256":r["archive_sha256"],
                               "url":BOS+name+"_infer.tar","hf_revision":r["hf_revision"]}
                         for name,r in RELEASES.items()}}
    if manifest_path.exists():
        raise RuntimeError("已存在 manifest；请勿覆盖")
    manifest_path.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print("BUNDLE READY",out,len(files),sum(v["size"] for v in files.values()))


if __name__=="__main__":
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument("--bundle-out",type=Path,required=True)
    ap.add_argument("--archives-dir",type=Path,required=True)
    ap.add_argument("--manifest",type=Path,required=True)
    args=ap.parse_args()
    build_bundle(args.bundle_out,args.archives_dir,args.manifest)
