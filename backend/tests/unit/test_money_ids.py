from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerlens.core.ids import id_timestamp_ms, new_id, parse_id
from ledgerlens.core.money import Money, MoneyError

amounts = st.decimals(
    min_value=Decimal("-1000000000"), max_value=Decimal("1000000000"), places=4, allow_nan=False
)


def test_money_quantizes_to_four_places_and_serialises_as_string() -> None:
    money = Money("12.5", "eur")
    assert money.amount == Decimal("12.5000")
    assert money.currency == "EUR"
    assert money.to_json() == {"amount": "12.5000", "currency": "EUR"}
    assert Money.from_json({"amount": "12.5000", "currency": "EUR"}) == money


def test_money_rejects_floats_bad_currency_and_overflow() -> None:
    with pytest.raises(MoneyError):
        Money(1.5, "EUR")  # type: ignore[arg-type]
    with pytest.raises(MoneyError):
        Money("1", "EURO")
    with pytest.raises(MoneyError):
        Money("1000000000000000", "EUR")
    with pytest.raises(MoneyError):
        Money.from_json({"amount": 1.5, "currency": "EUR"})
    with pytest.raises(MoneyError):
        Money.from_json({"amount": "1", "currency": "EUR", "extra": 1})


def test_money_refuses_mixed_currencies() -> None:
    with pytest.raises(MoneyError):
        _ = Money("1", "EUR") + Money("1", "USD")


@given(amounts, amounts)
def test_money_addition_is_exact(a: Decimal, b: Decimal) -> None:
    total = Money(a, "EUR") + Money(b, "EUR")
    assert total.amount == a + b
    assert (total - Money(b, "EUR")).amount == a


@given(amounts, st.lists(st.integers(min_value=0, max_value=50), min_size=1, max_size=6))
def test_allocate_preserves_total(amount: Decimal, ratios: list[int]) -> None:
    if sum(ratios) == 0:
        ratios = [*ratios[:-1], 1]
    money = Money(amount, "EUR")
    parts = money.allocate(ratios)
    assert sum((p.amount for p in parts), Decimal(0)) == money.amount
    assert len(parts) == len(ratios)


def test_uuid7_ids_are_time_ordered() -> None:
    ids = [new_id() for _ in range(200)]
    assert all(i.version == 7 for i in ids)
    assert ids == sorted(ids)
    assert id_timestamp_ms(ids[0]) <= id_timestamp_ms(ids[-1])
    assert parse_id(str(ids[0])) == ids[0]
    with pytest.raises(ValueError, match="badly formed"):
        parse_id("not-a-uuid")
