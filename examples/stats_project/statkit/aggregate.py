import numpy as np


def total_product(values):
    return float(np.product(values))


def running_product(values):
    return np.cumproduct(values).tolist()


def all_positive(values):
    return bool(np.alltrue(np.asarray(values) > 0))


def any_negative(values):
    return bool(np.sometrue(np.asarray(values) < 0))
