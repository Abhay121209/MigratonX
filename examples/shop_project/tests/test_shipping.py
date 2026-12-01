from shopkit.shipping import shipping_cost


def test_minimum_charge():
    assert shipping_cost(0.5) == 5.0


def test_per_kg_rate():
    assert shipping_cost(10) == 45.0
