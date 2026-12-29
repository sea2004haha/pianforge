"""Regression: Windows Chinese usernames/folders must not lose reference images."""
import subprocess
from pathlib import Path
from PIL import Image
from engine import FFMPEG, probe
from engine import analyze

def test_analyze_saves_images_in_unicode_project(tmp_path,monkeypatch):
    p=tmp_path/"片炉 中文项目";p.mkdir()
    ref=p/"参考.mp4"
    subprocess.run([FFMPEG,"-v","error","-y","-f","lavfi","-i","color=c=red:s=96x128:r=8:d=1.4","-an","-c:v","libx264","-pix_fmt","yuv420p",str(ref)],check=True)
    monkeypatch.setattr(analyze,"_detect_ocr",lambda frame:[])
    project={"id":"test","title":"unicode","meta":probe(ref),"reference":{"file":ref.name}}
    analyze.analyze_video(project,p)
    for name in ("background.jpg","background_raw.jpg","end_frame.jpg"):
        pic=p/"assets"/name
        assert pic.exists() and pic.stat().st_size>0, name
        with Image.open(pic) as im: assert im.size==(96,128)
