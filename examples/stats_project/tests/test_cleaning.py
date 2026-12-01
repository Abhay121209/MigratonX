import math

import numpy as np

from statkit.cleaning import is_member, mask_sentinel, round_to, to_float_array


def test_to_float_array():
    assert to_float_array([1, 2]).dtype == np.float64


def test_mask_sentinel():
    out = mask_sentinel([1, -1, 3])
    assert out[0] == 1.0
    assert math.isnan(out[1])
    assert out[2] == 3.0


def test_round_to():
    assert round_to([1.234, 5.678], 1).tolist() == [1.2, 5.7]


def test_is_member():
    assert is_member([1, 2, 3], [2, 3]) == [False, True, True]
