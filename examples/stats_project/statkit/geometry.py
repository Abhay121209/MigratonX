import numpy as np
from numpy import row_stack


def area_under(y, x=None):
    return float(np.trapz(y, x=x))


def stack_rows(*rows):
    return row_stack(rows).tolist()


def sort_columns(matrix):
    return np.msort(np.asarray(matrix)).tolist()
