"""statkit: a tiny stats helper library written against NumPy 1.x."""

from .aggregate import all_positive, any_negative, running_product, total_product
from .cleaning import is_member, mask_sentinel, round_to, to_float_array
from .geometry import area_under, sort_columns, stack_rows

__all__ = [
    # aggregate
    "total_product",
    "running_product",
    "all_positive",
    "any_negative",
    # cleaning
    "to_float_array",
    "mask_sentinel",
    "round_to",
    "is_member",
    # geometry
    "area_under",
    "stack_rows",
    "sort_columns",
]
