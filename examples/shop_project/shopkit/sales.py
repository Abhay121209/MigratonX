import numpy as np


def growth_curve(rates):
    """Compound growth factors, e.g. [1.5, 2.0] -> [1.5, 3.0]."""
    return [round(x, 6) for x in np.cumprod(rates).tolist()]


def total(sales):
    return float(np.sum(sales))
