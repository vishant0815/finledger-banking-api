import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

from app.core.money import to_minor_units_precision
from app.models.account import AccountEventType, AccountStatus, AccountType


class AccountCreate(BaseModel):
    currency: str = Field(pattern=r"^[A-Za-z]{3}$", examples=["GBP"])
    name: str | None = Field(default=None, max_length=100, examples=["Everyday spending"])

    @field_validator("currency")
    @classmethod
    def uppercase_currency(cls, value: str) -> str:
        return value.upper()

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class AccountRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID | None
    name: str
    type: AccountType
    status: AccountStatus
    currency: str
    balance: Decimal = Field(
        description="Exact decimal string in the currency's minor units, e.g. '12.50'.",
        examples=["12.50"],
    )
    created_at: datetime
    updated_at: datetime

    @field_serializer("balance")
    def serialize_balance(self, balance: Decimal) -> str:
        # A string, never a JSON number: clients must not parse money into floats.
        return str(to_minor_units_precision(balance, self.currency))


class AccountStatusChange(BaseModel):
    reason: str = Field(
        min_length=3, max_length=255, examples=["Suspicious activity reported by customer"]
    )


class CloseAccountRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=255, examples=["No longer needed"])


class AccountEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    account_id: uuid.UUID
    event_type: AccountEventType
    actor_id: uuid.UUID | None
    reason: str | None
    created_at: datetime
