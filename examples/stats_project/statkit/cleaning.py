import numpy as np


def to_float_array(values):
    return np.asarray(values, dtype=np.float_)


def mask_sentinel(values, sentinel=-1):
    arr = to_float_array(values)
    arr[arr == sentinel] = np.NaN
    return arr


def round_to(values, decimals=2):
    return np.round_(to_float_array(values), decimals)


def is_member(values, allowed):
    return np.in1d(values, allowed).tolist()
