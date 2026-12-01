"""Uses pricing and sales, so its tests are affected by changes to either."""
from .pricing import with_tax
from .sales import growth_curve, total


def summary(sales, rates, tax_rate):
    return {"total": with_tax(total(sales), tax_rate), "growth": growth_curve(rates)[-1]}
