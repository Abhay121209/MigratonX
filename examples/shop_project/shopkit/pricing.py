import numpy as np


def round_price(value, decimals=2):
    return float(np.round(value, decimals))


def with_tax(price, rate):
    return round_price(price * (1 + rate))
