import numpy as np


def all_in_stock(counts):
    return bool(np.all(np.asarray(counts) > 0))


def any_returns(amounts):
    return bool(np.any(np.asarray(amounts) < 0))
