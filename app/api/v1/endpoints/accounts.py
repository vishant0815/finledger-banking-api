import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, status

from app.api.deps import AccountServiceDep, AdminUser, CurrentUser
from app.schemas.accounts import (
    AccountCreate,
    AccountEventRead,
    AccountRead,
    AccountStatusChange,
    CloseAccountRequest,
)
from app.schemas.errors import ErrorResponse
from app.services.accounts import AccountAction

router = APIRouter(
    prefix="/accounts",
    tags=["accounts"],
    responses={status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse}},
)

ErrorResponses = dict[int | str, dict[str, Any]]
NOT_FOUND: ErrorResponses = {status.HTTP_404_NOT_FOUND: {"model": ErrorResponse}}
STATUS_CHANGE_ERRORS: ErrorResponses = {
    **NOT_FOUND,
    status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
    status.HTTP_409_CONFLICT: {"model": ErrorResponse},
}


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Open an account in a supported currency",
    responses={status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse}},
)
async def open_account(
    body: AccountCreate, user: CurrentUser, accounts: AccountServiceDep
) -> AccountRead:
    return AccountRead.model_validate(await accounts.open_account(user, body))


@router.get("", summary="List your accounts")
async def list_accounts(
    user: CurrentUser,
    accounts: AccountServiceDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AccountRead]:
    found = await accounts.list_accounts(user, limit=limit, offset=offset)
    return [AccountRead.model_validate(account) for account in found]


@router.get(
    "/{account_id}",
    summary="Get an account and its balance",
    description="Owners see their own accounts; admins see any. Others get 404.",
    responses=NOT_FOUND,
)
async def get_account(
    account_id: uuid.UUID, user: CurrentUser, accounts: AccountServiceDep
) -> AccountRead:
    return AccountRead.model_validate(await accounts.get_account(account_id, user))


@router.get(
    "/{account_id}/events",
    summary="Audit trail of the account's lifecycle",
    responses=NOT_FOUND,
)
async def list_account_events(
    account_id: uuid.UUID, user: CurrentUser, accounts: AccountServiceDep
) -> list[AccountEventRead]:
    events = await accounts.list_events(account_id, user)
    return [AccountEventRead.model_validate(event) for event in events]


@router.post(
    "/{account_id}/freeze",
    summary="Freeze an account (admin only)",
    responses=STATUS_CHANGE_ERRORS,
)
async def freeze_account(
    account_id: uuid.UUID, body: AccountStatusChange, admin: AdminUser, accounts: AccountServiceDep
) -> AccountRead:
    account = await accounts.change_status(account_id, admin, AccountAction.FREEZE, body.reason)
    return AccountRead.model_validate(account)


@router.post(
    "/{account_id}/unfreeze",
    summary="Unfreeze an account (admin only)",
    responses=STATUS_CHANGE_ERRORS,
)
async def unfreeze_account(
    account_id: uuid.UUID, body: AccountStatusChange, admin: AdminUser, accounts: AccountServiceDep
) -> AccountRead:
    account = await accounts.change_status(account_id, admin, AccountAction.UNFREEZE, body.reason)
    return AccountRead.model_validate(account)


@router.post(
    "/{account_id}/close",
    summary="Close an account (balance must be zero; closing is final)",
    responses=STATUS_CHANGE_ERRORS,
)
async def close_account(
    account_id: uuid.UUID,
    user: CurrentUser,
    accounts: AccountServiceDep,
    body: CloseAccountRequest | None = None,
) -> AccountRead:
    reason = body.reason if body else None
    account = await accounts.change_status(account_id, user, AccountAction.CLOSE, reason)
    return AccountRead.model_validate(account)
