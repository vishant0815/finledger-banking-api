"""Currency metadata and money helpers. Amounts are always `Decimal`, never float."""

from decimal import Decimal

# ISO 4217 minor-unit exponents for the currencies FinLedger knows about.
# Which of these are *enabled* is configured by SUPPORTED_CURRENCIES.
CURRENCY_EXPONENTS: dict[str, int] = {
    "GBP": 2,
    "EUR": 2,
    "USD": 2,
    "CHF": 2,
    "INR": 2,
    "JPY": 0,
}

# Database precision (NUMERIC(19,4)); used for any currency not listed above.
STORAGE_EXPONENT = 4


def currency_exponent(currency: str) -> int:
    return CURRENCY_EXPONENTS.get(currency, STORAGE_EXPONENT)


def to_minor_units_precision(amount: Decimal, currency: str) -> Decimal:
    """Express an amount with exactly the currency's decimal places: GBP 12.5 -> 12.50."""
    return amount.quantize(Decimal(1).scaleb(-currency_exponent(currency)))
