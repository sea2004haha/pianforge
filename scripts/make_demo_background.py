"""生成演示样例用的原创竖版新背景（纯本地 Pillow + NumPy，无外部素材/无版权问题）。

画面：深青色热带夜色 + 光环 + 手绘感金芒果与叶片，720×1080。
运行：python scripts/make_demo_background.py [输出路径]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "samples" / "inputs" / "new_background.png"
S = 2
W, H = 720, 1080
w, h = W * S, H * S


def _gradient_background() -> Image.Image:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    yn = yy / (h - 1)
    stops = [(0.0, (4, 18, 30)), (0.34, (7, 44, 57)), (0.68, (7, 58, 60)), (1.0, (3, 26, 31))]
    img = np.zeros((h, w, 3), dtype=np.float32)
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        m = ((yn >= t0) & (yn <= t1)).astype(np.float32)
        f = np.clip((yn - t0) / (t1 - t0), 0, 1)[..., None]
        seg = np.array(c0, dtype=np.float32) * (1 - f) + np.array(c1, dtype=np.float32) * f
        img += seg * m[..., None]
    # 芒果背后的暖色光晕
    gx, gy = w * 0.46, h * 0.60
    d = np.sqrt((xx - gx) ** 2 + (yy - gy) ** 2) / (w * 0.62)
    glow = np.clip(1 - d, 0, 1) ** 2.4
    img += glow[..., None] * np.array((92, 52, 10), dtype=np.float32)
    # 左上的冷青氛围光
    d2 = np.sqrt((xx - w * 0.08) ** 2 + (yy - h * 0.14) ** 2) / (w * 0.9)
    glow2 = np.clip(1 - d2, 0, 1) ** 2.0
    img += glow2[..., None] * np.array((0, 24, 30), dtype=np.float32)
    # 轻微胶片颗粒，避免渐变色带
    rng = np.random.default_rng(20261229)
    img += rng.normal(0, 1.35, size=(h, w, 1)).astype(np.float32)
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB").convert("RGBA")


def _leaf_points(cx: float, cy: float, length: float, width: float, angle_deg: float,
                 bend: float = 0.0, steps: int = 48) -> list[tuple[float, float]]:
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    top, bottom = [], []
    for i in range(steps + 1):
        t = i / steps
        u = t * length
        half = width * 0.5 * (math.sin(math.pi * t) ** 0.72) * (1 - 0.16 * t)
        mid = bend * math.sin(math.pi * t)
        for sign, bucket in ((1, top), (-1, bottom)):
            v = mid + sign * half
            bucket.append((cx + u * ca - v * sa, cy + u * sa + v * ca))
    return top + bottom[::-1]


def _draw_leaf(layer: Image.Image, cx: float, cy: float, length: float, width: float,
               angle: float, color: tuple[int, int, int, int], bend: float = 0.0) -> None:
    d = ImageDraw.Draw(layer)
    pts = _leaf_points(cx, cy, length, width, angle, bend)
    d.polygon(pts, fill=color)
    # 主叶脉与侧脉
    a = math.radians(angle)
    ca, sa = math.cos(a), math.sin(a)
    vein = []
    for i in range(24):
        t = i / 23
        u = t * length
        v = bend * math.sin(math.pi * t)
        vein.append((cx + u * ca - v * sa, cy + u * sa + v * ca))
    d.line(vein, fill=(min(255, color[0] + 34), min(255, color[1] + 42), min(255, color[2] + 32), 150), width=2 * S)
    for i in range(3, 21, 4):
        t = i / 23
        u = t * length
        half = width * 0.5 * (math.sin(math.pi * t) ** 0.72) * 0.82
        mid = bend * math.sin(math.pi * t)
        base = (cx + u * ca - mid * sa, cy + u * sa + mid * ca)
        for sign in (1, -1):
            t2 = t + 0.10
            u2 = t2 * length
            v2 = mid + sign * half
            tip = (cx + u2 * ca - v2 * sa, cy + u2 * sa + v2 * ca)
            d.line([base, tip], fill=(min(255, color[0] + 24), min(255, color[1] + 34), min(255, color[2] + 26), 95), width=S)


def _mango_mask(cx: float, cy: float, width: float, height: float, tilt_deg: float = 16) -> tuple[Image.Image, tuple[int, int, int, int]]:
    a = math.radians(tilt_deg)
    ca, sa = math.cos(a), math.sin(a)
    pts = []
    steps = 96
    for i in range(steps + 1):
        t = -1 + 2 * i / steps
        u = t * height * 0.5
        half = width * 0.5 * (max(0.0, 1 - t * t) ** 0.56) * (1 - 0.20 * t)  # 顶部收窄、底部饱满
        v = half
        pts.append((cx + v * ca - u * sa, cy + v * sa + u * ca))
    for i in range(steps + 1):
        t = 1 - 2 * i / steps
        u = t * height * 0.5
        half = width * 0.5 * (max(0.0, 1 - t * t) ** 0.56) * (1 - 0.20 * t)
        v = -half
        pts.append((cx + v * ca - u * sa, cy + v * sa + u * ca))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).polygon(pts, fill=255)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return mask, (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys)))


def _draw_mango(layer: Image.Image, cx: float, cy: float) -> None:
    mw, mh = 326 * S, 392 * S
    # 1) 地面/空气投影
    mask, bbox = _mango_mask(cx, cy, mw, mh)
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 150), (int(16 * S), int(26 * S)), mask)
    shadow = shadow.filter(ImageFilter.GaussianBlur(26 * S))
    layer.alpha_composite(shadow)
    # 2) 金橙渐变果身（沿 y 轴）
    x0, y0, x1, y1 = bbox
    grad = np.zeros((h, w, 4), dtype=np.uint8)
    stops = [(0.0, (255, 232, 112)), (0.42, (255, 178, 40)), (0.78, (246, 118, 22)), (1.0, (190, 70, 18))]
    ys = np.clip((np.arange(y0, y1 + 1) - y0) / max(1, y1 - y0), 0, 1)
    colors = np.zeros((len(ys), 3), dtype=np.float32)
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        m = ((ys >= t0) & (ys <= t1))
        f = ((ys - t0) / (t1 - t0))[:, None]
        colors[m] = np.array(c0) * (1 - f[m]) + np.array(c1) * f[m]
    grad[y0:y1 + 1, :, :] = np.concatenate([np.repeat(colors[:, None, :3].astype(np.uint8), w, axis=1),
                                            np.full((len(ys), w, 1), 255, dtype=np.uint8)], axis=2)
    body = Image.fromarray(grad, "RGBA")
    # 3) 左上方柔和高光 & 右下方暗部
    hi = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hi)
    hd.ellipse((cx - 108 * S, cy - 138 * S, cx - 8 * S, cy + 16 * S), fill=(255, 249, 205, 150))
    hi = hi.filter(ImageFilter.GaussianBlur(24 * S))
    body.alpha_composite(hi)
    lo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lo)
    ld.ellipse((cx + 22 * S, cy + 30 * S, cx + 178 * S, cy + 218 * S), fill=(110, 35, 8, 135))
    lo = lo.filter(ImageFilter.GaussianBlur(36 * S))
    body.alpha_composite(lo)
    # 4) 细窄亮边（轮廓光）
    edge = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(edge).ellipse((x0 + 12 * S, y0 + 8 * S, x1 - 8 * S, y1 - 10 * S), outline=(255, 229, 140, 42), width=2 * S)
    edge = edge.filter(ImageFilter.GaussianBlur(2 * S))
    body.alpha_composite(edge)
    layer.alpha_composite(Image.composite(body, Image.new("RGBA", (w, h), (0, 0, 0, 0)), mask))
    # 5) 果柄 + 一片叶子（在果顶）
    a = math.radians(16)
    top_u = -mh * 0.5
    # top of mask in local coords: u=-mh/2, v=0
    sx = cx - top_u * math.sin(a)
    sy = cy + top_u * math.cos(a)
    stem = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stem)
    sd.line([(sx + 2 * S, sy + 8 * S), (sx + 14 * S, sy - 26 * S), (sx + 22 * S, sy - 40 * S)], fill=(63, 58, 30, 255), width=8 * S)
    sd.line([(sx + 4 * S, sy + 6 * S), (sx + 15 * S, sy - 25 * S)], fill=(124, 109, 52, 220), width=3 * S)
    layer.alpha_composite(stem)
    leaf_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _draw_leaf(leaf_layer, sx + 14 * S, sy - 22 * S, 146 * S, 50 * S, -26, (38, 137, 91, 255), bend=-8 * S)
    _draw_leaf(leaf_layer, sx + 14 * S, sy - 22 * S, 92 * S, 32 * S, 12, (70, 167, 102, 235), bend=5 * S)
    layer.alpha_composite(leaf_layer)


def _sparkles(layer: Image.Image, cx: float, cy: float) -> None:
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    pts = [(cx + 214 * S, cy - 128 * S, 18), (cx - 192 * S, cy - 62 * S, 10), (cx + 160 * S, cy + 118 * S, 12),
           (cx - 156 * S, cy + 144 * S, 7), (cx + 228 * S, cy + 10 * S, 8), (cx - 198 * S, cy - 174 * S, 6)]
    for x, y, r in pts:
        gd.ellipse((x - r * 2.3 * S, y - r * 2.3 * S, x + r * 2.3 * S, y + r * 2.3 * S), fill=(255, 216, 112, 95))
    glow = glow.filter(ImageFilter.GaussianBlur(9 * S))
    layer.alpha_composite(glow)
    d = ImageDraw.Draw(layer)
    for x, y, r in pts:
        rr = r * S
        d.polygon([(x, y - rr), (x + rr * 0.24, y - rr * 0.24), (x + rr, y), (x + rr * 0.24, y + rr * 0.24),
                   (x, y + rr), (x - rr * 0.24, y + rr * 0.24), (x - rr, y), (x - rr * 0.24, y - rr * 0.24)], fill=(255, 236, 178, 225))
        d.ellipse((x - rr * 0.22, y - rr * 0.22, x + rr * 0.22, y + rr * 0.22), fill=(255, 250, 224, 240))


def main() -> None:
    img = _gradient_background()
    # 虚化光斑
    bokeh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bokeh)
    for x, y, r, c in [(w * 0.75, h * 0.17, 70 * S, (255, 178, 74, 36)), (w * 0.88, h * 0.31, 32 * S, (255, 225, 135, 28)),
                       (w * 0.15, h * 0.77, 86 * S, (41, 177, 156, 36)), (w * 0.22, h * 0.36, 26 * S, (255, 211, 120, 26)),
                       (w * 0.82, h * 0.83, 44 * S, (255, 163, 70, 22))]:
        bd.ellipse((x - r, y - r, x + r, y + r), fill=c)
    bokeh = bokeh.filter(ImageFilter.GaussianBlur(7 * S))
    img.alpha_composite(bokeh)
    # 光环背景装饰
    rings = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rings)
    mcx, mcy = w * 0.465, h * 0.615
    for rad, alpha, width in ((252 * S, 62, 2 * S), (278 * S, 34, 1 * S), (316 * S, 20, 1 * S)):
        rd.ellipse((mcx - rad, mcy - rad, mcx + rad, mcy + rad), outline=(255, 206, 116, alpha), width=width)
    img.alpha_composite(rings)
    # 热带叶片（画在果实背后）
    leaves = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _draw_leaf(leaves, -24 * S, 24 * S, 460 * S, 178 * S, 30, (16, 93, 82, 220), bend=34 * S)
    _draw_leaf(leaves, -30 * S, 195 * S, 420 * S, 150 * S, 8, (9, 68, 75, 215), bend=-28 * S)
    _draw_leaf(leaves, w + 24 * S, 12 * S, 395 * S, 156 * S, 148, (13, 86, 86, 215), bend=-30 * S)
    _draw_leaf(leaves, w + 34 * S, 454 * S, 330 * S, 128 * S, 172, (8, 71, 74, 225), bend=24 * S)
    _draw_leaf(leaves, -10 * S, h + 10 * S, 390 * S, 160 * S, -54, (10, 76, 68, 220), bend=-26 * S)
    _draw_leaf(leaves, w + 12 * S, h + 26 * S, 405 * S, 166 * S, -130, (9, 67, 67, 235), bend=22 * S)
    _draw_leaf(leaves, w * 0.28, h + 30 * S, 300 * S, 108 * S, -92, (14, 92, 79, 195), bend=16 * S)
    img.alpha_composite(leaves)
    # 中央芒果 + 星屑
    _draw_mango(img, mcx, mcy)
    _sparkles(img, mcx, mcy)
    # 四周暗角
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dx = (xx - w / 2 + 0.5) / (w / 2)
    dy = (yy - h / 2 + 0.5) / (h / 2)
    vig = np.clip((dx * dx + dy * dy - 0.78) * 0.34, 0, 0.42)
    arr = np.asarray(img.convert("RGB")).astype(np.float32)
    arr *= (1 - vig[..., None])
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB").resize((W, H), Image.LANCZOS)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.suffix.lower() in (".jpg", ".jpeg"):
        img.save(OUT, quality=95, subsampling=0)
    else:
        img.save(OUT)
    print(f"background -> {OUT} ({OUT.stat().st_size} bytes, {W}x{H})")


if __name__ == "__main__":
    main()
