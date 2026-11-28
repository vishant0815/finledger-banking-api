import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._types import created_at, currency_check, currency_code, str_enum, uuid_pk


class AccountType(enum.StrEnum):
    CUSTOMER = "customer"  # owned by a user; balance may never go below zero
    SYSTEM = "system"  # internal, e.g. external settlement; no owner; may go negative


class AccountStatus(enum.StrEnum):
    ACTIVE = "active"
    FROZEN = "frozen"  # set by an admin; no money in or out (enforced by transfers)
    CLOSED = "closed"  # final; balance must be zero and stays zero


class Account(Base):
    """A ledger account holding a single currency.

    `balance` is a cached running total of the account's postings. It is maintained
    exclusively by a database trigger when postings are inserted and cannot be written
    directly, so it can never drift from the ledger.
    """

    __tablename__ = "accounts"
    __table_args__ = (
        currency_check(),
        CheckConstraint("type = 'system' OR balance >= 0", name="customer_balance_non_negative"),
        CheckConstraint("(type = 'customer') = (owner_id IS NOT NULL)", name="owner_matches_type"),
        # A closed account holds no money and, because every posting changes the
        # balance, can never receive or send any again.
        CheckConstraint("status <> 'closed' OR balance = 0", name="closed_with_zero_balance"),
        # Target of the composite FK from postings: guarantees posting currency
        # always equals the account's currency.
        UniqueConstraint("id", "currency"),
        Index(None, "owner_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(100))
    type: Mapped[AccountType] = mapped_column(str_enum(AccountType, "account_type"))
    status: Mapped[AccountStatus] = mapped_column(
        str_enum(AccountStatus, "account_status"),
        default=AccountStatus.ACTIVE,
        server_default=AccountStatus.ACTIVE.value,
    )
    currency: Mapped[str] = currency_code()
    balance: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default="0")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class AccountEventType(enum.StrEnum):
    OPENED = "opened"
    FROZEN = "frozen"
    UNFROZEN = "unfrozen"
    CLOSED = "closed"


class AccountEvent(Base):
    """Append-only audit trail of account lifecycle changes: who, what, when, why."""

    __tablename__ = "account_events"
    __table_args__ = (Index(None, "account_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"))
    event_type: Mapped[AccountEventType] = mapped_column(
        str_enum(AccountEventType, "account_event_type")
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = created_at()
