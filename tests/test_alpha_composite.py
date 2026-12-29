"""Exact straight-alpha compositing regression tests (no media or network)."""
import numpy as np
import pytest

from engine.composite import blend_rgba_u8


def _legacy_blend(base, layer):
    alpha = layer[..., 3].astype(np.float32)[..., None] * (1.0 / 255.0)
    return (alpha * layer[..., :3].astype(np.float32) +
            (1.0 - alpha) * base.astype(np.float32) + 0.5).astype(np.uint8)


@pytest.mark.parametrize("coverage", ["zero", "sparse", "spread", "dense", "opaque"])
def test_blend_matches_original_and_does_not_mutate_inputs(coverage):
    rng = np.random.default_rng(121)
    base = rng.integers(0, 256, (111, 171, 3), dtype=np.uint8)
    layer = rng.integers(0, 256, (111, 171, 4), dtype=np.uint8)
    if coverage == "zero":
        layer[..., 3] = 0
    elif coverage == "sparse":
        layer[..., 3] = 0
        layer[14:33, 22:57, 3] = 151
    elif coverage == "spread":
        layer[..., 3] = 0
        layer[0:10, 0:20, 3] = 255
        layer[-10:, -20:, 3] = 77
    elif coverage == "opaque":
        layer[..., 3] = 255
    before = base.copy()
    before_layer = layer.copy()
    expected = _legacy_blend(base, layer)

    actual = blend_rgba_u8(base, layer)

    assert np.array_equal(actual, expected)
    assert np.array_equal(base, before)
    assert np.array_equal(layer, before_layer)
    assert not np.shares_memory(base, actual)
    assert not np.shares_memory(layer, actual)
    assert actual.flags.c_contiguous
    assert actual.dtype == np.uint8


def test_all_possible_channel_and_alpha_combinations():
    """Exhaustively compare the exact integer blend to the original float path."""
    bg_values = np.broadcast_to(np.arange(256, dtype=np.uint8)[:, None], (256, 256))
    fg_values = np.broadcast_to(np.arange(256, dtype=np.uint8)[None, :], (256, 256))
    base = np.repeat(bg_values[..., None], 3, axis=2)
    layer = np.empty((256, 256, 4), dtype=np.uint8)
    layer[..., :3] = fg_values[..., None]
    for alpha in range(256):
        layer[..., 3] = alpha
        np.testing.assert_array_equal(blend_rgba_u8(base, layer), _legacy_blend(base, layer))


def test_noncontiguous_readonly_views_match_original():
    rng = np.random.default_rng(122)
    base = rng.integers(0, 256, (24, 36, 3), dtype=np.uint8)[::-2, ::-2]
    layer = rng.integers(0, 256, (24, 36, 4), dtype=np.uint8)[::-2, ::-2]
    base.setflags(write=False)
    layer.setflags(write=False)
    result = blend_rgba_u8(base, layer)
    np.testing.assert_array_equal(result, _legacy_blend(base, layer))
    assert result.flags.c_contiguous
    assert not np.shares_memory(result, base)


def test_empty_dimensions_return_independent_copy():
    for shape in [(0, 9), (5, 0)]:
        base = np.empty((*shape, 3), dtype=np.uint8)
        layer = np.empty((*shape, 4), dtype=np.uint8)
        actual = blend_rgba_u8(base, layer)
        assert actual.shape == base.shape
        assert actual.dtype == base.dtype
        assert actual is not base


def test_invalid_type_and_shape_raise_clear_errors():
    base = np.zeros((4, 5, 3), dtype=np.uint8)
    layer = np.zeros((4, 5, 4), dtype=np.uint8)
    with pytest.raises(ValueError, match="shape"):
        blend_rgba_u8(base, layer[..., :3])
    with pytest.raises(TypeError, match="uint8"):
        blend_rgba_u8(base.astype(np.float32), layer)
