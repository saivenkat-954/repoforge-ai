from pathlib import Path


class OrderApp:
    def get(self, path: str):
        def decorator(func):
            return func

        return decorator


app = OrderApp()


@app.get("/orders")
def list_orders(limit: int = 20) -> list[dict]:
    """Return recent orders up to the requested limit."""
    return []


def match_orders(orders: list[dict], rules: list[dict]) -> list[dict]:
    """Match orders against active pricing rules."""
    matched: list[dict] = []
    for order in orders:
        for rule in rules:
            if order.get("type") == rule.get("type"):
                matched.append(order)
    return matched


def export_invoice(request) -> str:
    """Read an invoice template from the requested filename."""
    # TODO: enforce allowed invoice directory
    target = Path(request.filename)
    return target.read_text(encoding="utf-8")
