"""Small helpers for building ledger data in integration tests."""

import uuid
from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import (
    Account,
    AccountType,
    JournalEntry,
    JournalEntryType,
    Posting,
    User,
    UserRole,
)

SessionFactory = async_sessionmaker[AsyncSession]


async def create_user(
    session_factory: SessionFactory, email: str | None = None, role: UserRole = UserRole.CUSTOMER
) -> User:
    async with session_factory() as session:
        user = User(
            email=email or f"user-{uuid.uuid4().hex[:8]}@example.com",
            full_name="Test User",
            password_hash="not-a-real-hash",
            role=role,
        )
        session.add(user)
        await session.commit()
        return user


async def open_account(
    session_factory: SessionFactory,
    name: str,
    *,
    account_type: AccountType = AccountType.CUSTOMER,
    currency: str = "GBP",
    owner: User | None = None,
) -> Account:
    """Customer accounts get a fresh owner unless one is given; system accounts none."""
    if account_type is AccountType.CUSTOMER and owner is None:
        owner = await create_user(session_factory)
    async with session_factory() as session:
        account = Account(
            name=name,
            type=account_type,
            currency=currency,
            owner_id=owner.id if owner else None,
        )
        session.add(account)
        await session.commit()
        return account


def journal_entry(
    legs: Sequence[tuple[Account, str]],
    *,
    entry_type: JournalEntryType = JournalEntryType.TRANSFER,
    currency: str = "GBP",
    posting_currency: str | None = None,
) -> JournalEntry:
    """Build an entry from (account, amount) legs. Amounts are strings: never floats."""
    entry = JournalEntry(entry_type=entry_type, currency=currency)
    entry.postings = [
        Posting(
            account_id=account.id, currency=posting_currency or currency, amount=Decimal(amount)
        )
        for account, amount in legs
    ]
    return entry


async def post(session_factory: SessionFactory, entry: JournalEntry) -> None:
    async with session_factory() as session:
        session.add(entry)
        await session.commit()


async def balance_of(session_factory: SessionFactory, account: Account) -> Decimal:
    async with session_factory() as session:
        balance = await session.scalar(select(Account.balance).where(Account.id == account.id))
        assert balance is not None
        return balance


async def fund(session_factory: SessionFactory, account_id: uuid.UUID | str, amount: str) -> None:
    """Deposit money into an account from a fresh system settlement account."""
    async with session_factory() as session:
        account = await session.get(Account, uuid.UUID(str(account_id)))
        assert account is not None
    settlement = await open_account(
        session_factory,
        f"{account.currency} settlement",
        account_type=AccountType.SYSTEM,
        currency=account.currency,
    )
    await post(
        session_factory,
        journal_entry(
            [(settlement, f"-{amount}"), (account, amount)],
            entry_type=JournalEntryType.DEPOSIT,
            currency=account.currency,
        ),
    )
