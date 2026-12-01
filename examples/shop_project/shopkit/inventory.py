import numpy as np


def pack_volume(dims):
    """Volume of a box from its side lengths."""
    return float(np.prod(dims))


def total_units(stock):
    return int(np.sum(list(stock.values())))
