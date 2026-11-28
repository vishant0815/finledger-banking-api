from decimal import Decimal

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.core.money import to_minor_units_precision


@pytest.mark.parametrize(
    ("amount", "currency", "expected"),
    [
        ("12.5", "GBP", "12.50"),
        ("0", "EUR", "0.00"),
        ("1200.0000", "JPY", "1200"),
        ("1.2345", "XXX", "1.2345"),  # unknown currency: full storage precision
    ],
)
def test_amounts_are_shown_in_minor_units(amount: str, currency: str, expected: str) -> None:
    assert str(to_minor_units_precision(Decimal(amount), currency)) == expected


def _settings(**overrides: object) -> Settings:
    return Settings.model_validate(
        {
            "postgres_password": SecretStr("x"),
            "jwt_secret_key": SecretStr("k" * 32),
            **overrides,
        }
    )


def test_supported_currencies_are_normalised() -> None:
    assert _settings(supported_currencies=["gbp", "jpy"]).supported_currencies == ("GBP", "JPY")


@pytest.mark.parametrize("currencies", [["GBP", "ABC"], []])
def test_unknown_or_empty_currency_config_is_rejected(currencies: list[str]) -> None:
    with pytest.raises(ValidationError, match="supported_currencies"):
        _settings(supported_currencies=currencies)
