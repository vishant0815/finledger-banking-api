"""Account lifecycle: open, view, freeze, unfreeze, close.

Lifecycle (closed is final):

    active --freeze (admin)--> frozen --unfreeze (admin)--> active
    active --close (owner/admin, zero balance)--> closed
    frozen --close (admin only, zero balance)--> closed
"""

import enum
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from http import HTTPStatus

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.logging import get_logger
from app.models.account import (
    Account,
    AccountEvent,
    AccountEventType,
    AccountStatus,
    AccountType,
)
from app.models.user import User, UserRole
from app.repositories.accounts import AccountRepository
from app.schemas.accounts import AccountCreate

logger = get_logger("finledger.accounts")


class AccountNotFoundError(NotFoundError):
    code = "account_not_found"
    message = "Account not found."


class UnsupportedCurrencyError(AppError):
    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    code = "unsupported_currency"
    message = "This currency is not supported."


class InvalidAccountStatusError(ConflictError):
    code = "invalid_account_status"


class AccountBalanceNotZeroError(ConflictError):
    code = "account_balance_not_zero"
    message = "An account can only be closed when its balance is zero."


class AccountAction(enum.StrEnum):
    FREEZE = "freeze"
    UNFREEZE = "unfreeze"
    CLOSE = "close"


@dataclass(frozen=True, slots=True)
class _Transition:
    allowed_from: frozenset[AccountStatus]
    to: AccountStatus
    event: AccountEventType
    admin_only: bool


_TRANSITIONS = {
    AccountAction.FREEZE: _Transition(
        frozenset({AccountStatus.ACTIVE}), AccountStatus.FROZEN, AccountEventType.FROZEN, True
    ),
    AccountAction.UNFREEZE: _Transition(
        frozenset({AccountStatus.FROZEN}), AccountStatus.ACTIVE, AccountEventType.UNFROZEN, True
    ),
    AccountAction.CLOSE: _Transition(
        frozenset({AccountStatus.ACTIVE, AccountStatus.FROZEN}),
        AccountStatus.CLOSED,
        AccountEventType.CLOSED,
        False,
    ),
}


class AccountService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.accounts = AccountRepository(session)

    async def open_account(self, owner: User, data: AccountCreate) -> Account:
        if data.currency not in self.settings.supported_currencies:
            raise UnsupportedCurrencyError(
                details={"supported_currencies": list(self.settings.supported_currencies)}
            )
        account = await self.accounts.add(
            Account(
                owner_id=owner.id,
                type=AccountType.CUSTOMER,
                currency=data.currency,
                name=data.name or f"{data.currency} account",
            )
        )
        self.accounts.add_event(
            AccountEvent(
                account_id=account.id, event_type=AccountEventType.OPENED, actor_id=owner.id
            )
        )
        await self.session.commit()
        await self.session.refresh(account)
        logger.info("account.opened", account_id=str(account.id), currency=account.currency)
        return account

    async def list_accounts(self, owner: User, *, limit: int, offset: int) -> Sequence[Account]:
        return await self.accounts.list_by_owner(owner.id, limit=limit, offset=offset)

    async def get_account(self, account_id: uuid.UUID, user: User) -> Account:
        return self._ensure_visible(await self.accounts.get(account_id), user)

    async def list_events(self, account_id: uuid.UUID, user: User) -> Sequence[AccountEvent]:
        await self.get_account(account_id, user)
        return await self.accounts.list_events(account_id)

    async def change_status(
        self,
        account_id: uuid.UUID,
        actor: User,
        action: AccountAction,
        reason: str | None = None,
    ) -> Account:
        # Row lock: a concurrent freeze/close/posting on this account waits for us.
        account = self._ensure_visible(await self.accounts.get_for_update(account_id), actor)
        transition = _TRANSITIONS[action]
        is_admin = actor.role is UserRole.ADMIN

        if transition.admin_only and not is_admin:
            raise PermissionDeniedError()
        if account.status not in transition.allowed_from:
            raise InvalidAccountStatusError(
                f"Cannot {action.value} an account that is {account.status.value}."
            )
        if action is AccountAction.CLOSE:
            if account.status is AccountStatus.FROZEN and not is_admin:
                raise PermissionDeniedError(
                    "A frozen account can only be closed by an administrator."
                )
            if account.balance != Decimal(0):
                raise AccountBalanceNotZeroError()

        previous = account.status
        account.status = transition.to
        self.accounts.add_event(
            AccountEvent(
                account_id=account.id,
                event_type=transition.event,
                actor_id=actor.id,
                reason=reason,
            )
        )
        await self.session.commit()
        await self.session.refresh(account)
        logger.info(
            "account.status_changed",
            account_id=str(account.id),
            from_status=previous.value,
            to_status=account.status.value,
            actor_id=str(actor.id),
        )
        return account

    @staticmethod
    def _ensure_visible(account: Account | None, user: User) -> Account:
        # Someone else's account looks exactly like a missing one (404, not 403),
        # so account IDs can't be probed for existence.
        if account is None or (user.role is not UserRole.ADMIN and account.owner_id != user.id):
            raise AccountNotFoundError()
        return account
