"""Money value object: Decimal amount with four decimal places and an ISO 4217 currency.

Stored as numeric(19,4) plus char(3); serialised as {"amount": "1234.5000", "currency": "EUR"}.
Floats are rejected everywhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any

SCALE = Decimal("0.0001")
# numeric(19,4): 15 digits before the decimal point.
MAX_ABS = Decimal("999999999999999.9999")
_CURRENCY = re.compile(r"^[A-Z]{3}$")


class MoneyError(ValueError):
    pass


def _to_decimal(value: Decimal | int | str) -> Decimal:
    if isinstance(value, bool | float):
        raise MoneyError("money amounts must not be floats")
    try:
        dec = Decimal(value)
    except (InvalidOperation, TypeError) as exc:
        raise MoneyError(f"invalid amount: {value!r}") from exc
    if not dec.is_finite():
        raise MoneyError("amount must be finite")
    return dec


@dataclass(frozen=True, slots=True, init=False)
class Money:
    amount: Decimal
    currency: str

    def __init__(self, amount: Decimal | int | str, currency: str) -> None:
        dec = _to_decimal(amount).quantize(SCALE, rounding=ROUND_HALF_EVEN)
        if abs(dec) > MAX_ABS:
            raise MoneyError("amount exceeds numeric(19,4)")
        cur = currency.upper() if isinstance(currency, str) else currency
        if not isinstance(cur, str) or not _CURRENCY.match(cur):
            raise MoneyError(f"invalid currency: {currency!r}")
        object.__setattr__(self, "amount", dec)
        object.__setattr__(self, "currency", cur)

    @classmethod
    def zero(cls, currency: str) -> Money:
        return cls(Decimal(0), currency)

    @classmethod
    def from_json(cls, data: Any) -> Money:
        if not isinstance(data, dict) or set(data) != {"amount", "currency"}:
            raise MoneyError("money must be an object with amount and currency")
        amount = data["amount"]
        if not isinstance(amount, str):
            raise MoneyError("amount must be a decimal string")
        return cls(amount, data["currency"])

    def to_json(self) -> dict[str, str]:
        return {"amount": f"{self.amount:.4f}", "currency": self.currency}

    def _check(self, other: Money) -> None:
        if not isinstance(other, Money):
            raise TypeError("can only combine Money with Money")
        if other.currency != self.currency:
            raise MoneyError(f"currency mismatch: {self.currency} vs {other.currency}")

    def __add__(self, other: Money) -> Money:
        self._check(other)
        return Money(self.amount + other.amount, self.currency)

    def __sub__(self, other: Money) -> Money:
        self._check(other)
        return Money(self.amount - other.amount, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.amount, self.currency)

    def __mul__(self, factor: Decimal | int) -> Money:
        return Money(self.amount * _to_decimal(factor), self.currency)

    def __lt__(self, other: Money) -> bool:
        self._check(other)
        return self.amount < other.amount

    def __le__(self, other: Money) -> bool:
        self._check(other)
        return self.amount <= other.amount

    def __gt__(self, other: Money) -> bool:
        self._check(other)
        return self.amount > other.amount

    def __ge__(self, other: Money) -> bool:
        self._check(other)
        return self.amount >= other.amount

    def allocate(self, ratios: list[int]) -> list[Money]:
        """Split into parts proportional to integer ratios; remainders go to the first parts."""
        if not ratios or any(r < 0 for r in ratios) or sum(ratios) == 0:
            raise MoneyError("ratios must be non-negative with a positive sum")
        units = int(self.amount / SCALE)
        total = sum(ratios)
        parts = [units * r // total for r in ratios]
        remainder = units - sum(parts)
        for i in range(abs(remainder)):
            parts[i % len(parts)] += 1 if remainder > 0 else -1
        return [Money(Decimal(p) * SCALE, self.currency) for p in parts]

    def __str__(self) -> str:
        return f"{self.amount:.4f} {self.currency}"
