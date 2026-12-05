from app.domain.pricing import QuoteLine, compute_quote


def test_single_line() -> None:
    q = compute_quote([QuoteLine(unit_price_cents=4900, quantity=1)])
    assert (q.subtotal_cents, q.delivery_cents, q.time_fee_cents, q.total_cents) == (
        4900,
        0,
        0,
        4900,
    )


def test_addons_times_quantity() -> None:
    q = compute_quote(
        [QuoteLine(unit_price_cents=4900, quantity=2, addon_prices_cents=[1800, 0])]
    )
    assert q.subtotal_cents == (4900 + 1800) * 2


def test_shift_price_and_midnight_fee_add_to_total() -> None:
    line = [QuoteLine(unit_price_cents=4900, quantity=1)]
    q = compute_quote(line, delivery_cents=300)
    assert (q.delivery_cents, q.total_cents) == (300, 5200)
    q = compute_quote(line, time_fee_cents=900)
    assert (q.time_fee_cents, q.total_cents) == (900, 5800)


def test_empty_cart() -> None:
    assert compute_quote([]).total_cents == 0
