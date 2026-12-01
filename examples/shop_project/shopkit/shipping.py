import numpy as np


def shipping_cost(weight_kg, rate_per_kg=4.5, minimum=5.0):
    return float(np.maximum(weight_kg * rate_per_kg, minimum))
