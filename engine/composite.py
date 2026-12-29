"""Pixel-exact straight-alpha compositing for an 8-bit video frame."""
from __future__ import annotations

import cv2
import numpy as np


def _mix(base: np.ndarray, layer: np.ndarray) -> np.ndarray:
    # The weighted sum fits uint16: 255 * 255 + 127 < 65536.
    # Division by 255 with 127 rounding is exactly equivalent to the legacy
    # float32 blend followed by adding 0.5 and truncating.
    alpha = layer[..., 3, None].astype(np.uint16)
    mixed = (
        layer[..., :3].astype(np.uint16) * alpha
        + base.astype(np.uint16) * (255 - alpha)
        + 127
    ) // 255
    return np.ascontiguousarray(mixed, dtype=np.uint8)


def blend_rgba_u8(base: np.ndarray, layer: np.ndarray) -> np.ndarray:
    """Blend matching uint8 BGR and straight-alpha BGRA arrays.

    Return an independent, contiguous BGR frame. Transparent pixels retain
    their precise background values; neither input is modified. Arithmetic
    is restricted to the nonzero-alpha bounding rectangle when possible.
    """
    if base.dtype != np.uint8 or layer.dtype != np.uint8:
        raise TypeError("base and layer must have dtype uint8")
    if base.ndim != 3 or base.shape[2] != 3 or layer.shape != (*base.shape[:2], 4):
        raise ValueError("base shape must be HxWx3 and layer shape HxWx4")
    height, width = base.shape[:2]
    if not height or not width:
        return base.copy(order="C")

    x, y, rw, rh = cv2.boundingRect(layer[..., 3])
    if not rw or not rh:
        return base.copy(order="C")
    if rw == width and rh == height:
        return _mix(base, layer)

    out = base.copy(order="C")
    roi = np.s_[y:y + rh, x:x + rw]
    out[roi] = _mix(base[roi], layer[roi])
    return out
