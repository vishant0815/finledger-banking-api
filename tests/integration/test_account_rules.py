"""Account lifecycle rules enforced by PostgreSQL, bypassing the application."""

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.errors import violated_constraint
from app.models import Account, AccountEvent, AccountEventType, AccountStatus, AccountType
from tests.integration.factories import create_user, fund, open_account

pytestmark = pytest.mark.integration

SessionFactory = async_sessionmaker[AsyncSession]


async def _set(session_factory: SessionFactory, account: Account, **values: object) -> None:
    async with session_factory() as session:
        await session.execute(update(Account).where(Account.id == account.id).values(**values))
        await session.commit()


async def test_customer_account_must_have_an_owner(session_factory: SessionFactory) -> None:
    async with session_factory() as session:
        session.add(Account(name="Orphan", type=AccountType.CUSTOMER, currency="GBP"))
        with pytest.raises(IntegrityError) as exc:
            await session.commit()

    assert violated_constraint(exc.value) == "ck_accounts_owner_matches_type"


async def test_system_account_cannot_have_an_owner(session_factory: SessionFactory) -> None:
    user = await create_user(session_factory)

    async with session_factory() as session:
        session.add(Account(name="Odd", type=AccountType.SYSTEM, currency="GBP", owner_id=user.id))
        with pytest.raises(IntegrityError) as exc:
            await session.commit()

    assert violated_constraint(exc.value) == "ck_accounts_owner_matches_type"


async def test_account_with_money_cannot_be_closed(session_factory: SessionFactory) -> None:
    account = await open_account(session_factory, "Alice")
    await fund(session_factory, account.id, "5")

    with pytest.raises(IntegrityError) as exc:
        await _set(session_factory, account, status=AccountStatus.CLOSED)

    assert violated_constraint(exc.value) == "ck_accounts_closed_with_zero_balance"


async def test_closed_account_can_never_receive_money(session_factory: SessionFactory) -> None:
    account = await open_account(session_factory, "Alice")
    await _set(session_factory, account, status=AccountStatus.CLOSED)

    with pytest.raises(IntegrityError) as exc:
        await fund(session_factory, account.id, "5")

    assert violated_constraint(exc.value) == "ck_accounts_closed_with_zero_balance"


@pytest.mark.parametrize("new_status", [AccountStatus.ACTIVE, AccountStatus.FROZEN])
async def test_closing_is_final(session_factory: SessionFactory, new_status: AccountStatus) -> None:
    account = await open_account(session_factory, "Alice")
    await _set(session_factory, account, status=AccountStatus.CLOSED)

    with pytest.raises(IntegrityError) as exc:
        await _set(session_factory, account, status=new_status)

    assert violated_constraint(exc.value) == "account_closed_is_final"


@pytest.mark.parametrize(
    "change",
    [{"currency": "EUR"}, {"type": AccountType.SYSTEM, "owner_id": None}, {"owner_id": "new"}],
    ids=["currency", "type", "owner"],
)
async def test_type_currency_and_owner_are_immutable(
    session_factory: SessionFactory, change: dict[str, object]
) -> None:
    account = await open_account(session_factory, "Alice")
    if change.get("owner_id") == "new":
        change = {"owner_id": (await create_user(session_factory)).id}

    with pytest.raises(IntegrityError) as exc:
        await _set(session_factory, account, **change)

    assert violated_constraint(exc.value) == "account_immutable_fields"


async def test_audit_events_are_append_only(session_factory: SessionFactory) -> None:
    account = await open_account(session_factory, "Alice")
    async with session_factory() as session:
        session.add(AccountEvent(account_id=account.id, event_type=AccountEventType.OPENED))
        await session.commit()

    async with session_factory() as session:
        with pytest.raises(IntegrityError) as exc:
            await session.execute(update(AccountEvent).values(reason="rewritten history"))
    assert violated_constraint(exc.value) == "audit_log_append_only"
