import numpy as np


def sort_by_column(table):
    """Sort each column of a 2-D table independently, ascending."""
    return np.sort(np.asarray(table), axis=0).tolist()
