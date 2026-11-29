from src.orders import list_orders


def test_list_orders_returns_list():
    assert list_orders(limit=5) == []
