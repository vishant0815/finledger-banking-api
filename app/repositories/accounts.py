"""Data access for accounts and their audit events."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountEvent


class AccountRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, account_id: uuid.UUID) -> Account | None:
        return await self.session.get(Account, account_id)

    async def get_for_update(self, account_id: uuid.UUID) -> Account | None:
        """Load and row-lock an account (SELECT ... FOR UPDATE) until commit/rollback.

        Concurrent status changes or postings on the same account wait for the lock,
        so decisions are made on the latest state. `populate_existing` refreshes an
        instance that is already in the session instead of reusing stale values.
        """
        return await self.session.scalar(
            select(Account)
            .where(Account.id == account_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def list_by_owner(
        self, owner_id: uuid.UUID, *, limit: int, offset: int
    ) -> Sequence[Account]:
        result = await self.session.scalars(
            select(Account)
            .where(Account.owner_id == owner_id)
            .order_by(Account.created_at, Account.id)
            .limit(limit)
            .offset(offset)
        )
        return result.all()

    async def add(self, account: Account) -> Account:
        self.session.add(account)
        await self.session.flush()
        return account

    def add_event(self, event: AccountEvent) -> None:
        self.session.add(event)

    async def list_events(self, account_id: uuid.UUID) -> Sequence[AccountEvent]:
        result = await self.session.scalars(
            select(AccountEvent)
            .where(AccountEvent.account_id == account_id)
            .order_by(AccountEvent.created_at, AccountEvent.id)
        )
        return result.all()
