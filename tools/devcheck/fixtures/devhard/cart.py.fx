from prices import to_cents


def total_cents(items):
    """items: list of (unit price in dollars, quantity)."""
    return sum(to_cents(price) * qty for price, qty in items)


def discounted(total, pct):
    return total - total * pct // 100
