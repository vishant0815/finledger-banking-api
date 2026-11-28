"""Account management over HTTP against a real PostgreSQL."""

import asyncio
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import AccountEvent, AccountEventType, UserRole
from tests.integration.api_helpers import bearer, signed_in
from tests.integration.factories import fund

pytestmark = pytest.mark.integration

SessionFactory = async_sessionmaker[AsyncSession]


@pytest.fixture
async def alice(api_client: AsyncClient) -> str:
    return await signed_in(api_client, "alice@example.com")


@pytest.fixture
async def bob(api_client: AsyncClient) -> str:
    return await signed_in(api_client, "bob@example.com")


@pytest.fixture
async def admin(api_client: AsyncClient, session_factory: SessionFactory) -> str:
    return await signed_in(
        api_client, "admin@example.com", session_factory=session_factory, role=UserRole.ADMIN
    )


async def open_account(
    client: AsyncClient, token: str, currency: str = "GBP", **fields: str
) -> dict[str, str]:
    response = await client.post(
        "/api/v1/accounts", json={"currency": currency, **fields}, headers=bearer(token)
    )
    assert response.status_code == 201, response.text
    body: dict[str, str] = response.json()
    return body


async def act(
    client: AsyncClient, token: str, account_id: str, action: str, reason: str = ""
) -> int:
    body = {"reason": reason or f"test {action}"}
    response = await client.post(
        f"/api/v1/accounts/{account_id}/{action}", json=body, headers=bearer(token)
    )
    return response.status_code


# ------------------------------------------------------------------ opening


async def test_open_account(api_client: AsyncClient, alice: str) -> None:
    me = (await api_client.get("/api/v1/users/me", headers=bearer(alice))).json()

    account = await open_account(api_client, alice, currency="gbp", name="  Savings  ")

    assert account["currency"] == "GBP"
    assert account["name"] == "Savings"
    assert account["balance"] == "0.00"  # string, in the currency's minor units
    assert account["status"] == "active"
    assert account["type"] == "customer"
    assert account["owner_id"] == me["id"]


async def test_account_gets_default_name(api_client: AsyncClient, alice: str) -> None:
    account = await open_account(api_client, alice, currency="EUR")

    assert account["name"] == "EUR account"


@pytest.mark.parametrize("currency", ["JPY", "XYZ"])
async def test_unsupported_currency_is_rejected(
    api_client: AsyncClient, alice: str, currency: str
) -> None:
    response = await api_client.post(
        "/api/v1/accounts", json={"currency": currency}, headers=bearer(alice)
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "unsupported_currency"
    assert error["details"]["supported_currencies"] == ["GBP", "EUR", "USD"]


async def test_malformed_currency_is_a_validation_error(
    api_client: AsyncClient, alice: str
) -> None:
    response = await api_client.post(
        "/api/v1/accounts", json={"currency": "GBPX"}, headers=bearer(alice)
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_opening_is_recorded_in_the_audit_trail(api_client: AsyncClient, alice: str) -> None:
    account = await open_account(api_client, alice)

    events = (
        await api_client.get(f"/api/v1/accounts/{account['id']}/events", headers=bearer(alice))
    ).json()

    assert [event["event_type"] for event in events] == ["opened"]
    assert events[0]["actor_id"] == account["owner_id"]


# --------------------------------------------------------- viewing & privacy


async def test_list_shows_only_your_own_accounts(
    api_client: AsyncClient, alice: str, bob: str
) -> None:
    await open_account(api_client, alice, "GBP")
    await open_account(api_client, alice, "EUR")
    bobs = await open_account(api_client, bob, "USD")

    alices = (await api_client.get("/api/v1/accounts", headers=bearer(alice))).json()

    assert sorted(a["currency"] for a in alices) == ["EUR", "GBP"]
    assert bobs["id"] not in {a["id"] for a in alices}


@pytest.mark.parametrize("path", ["", "/events"])
async def test_other_users_accounts_look_like_they_do_not_exist(
    api_client: AsyncClient, alice: str, bob: str, path: str
) -> None:
    account = await open_account(api_client, alice)

    someone_elses = await api_client.get(
        f"/api/v1/accounts/{account['id']}{path}", headers=bearer(bob)
    )
    nonexistent = await api_client.get(
        f"/api/v1/accounts/{uuid.uuid4()}{path}", headers=bearer(bob)
    )

    # Identical responses: an attacker can't tell "not yours" from "doesn't exist".
    assert someone_elses.status_code == nonexistent.status_code == 404
    assert someone_elses.json()["error"]["code"] == nonexistent.json()["error"]["code"]


async def test_admin_can_view_any_account(api_client: AsyncClient, alice: str, admin: str) -> None:
    account = await open_account(api_client, alice)

    response = await api_client.get(f"/api/v1/accounts/{account['id']}", headers=bearer(admin))

    assert response.status_code == 200


async def test_accounts_require_authentication(api_client: AsyncClient) -> None:
    assert (await api_client.get("/api/v1/accounts")).status_code == 401
    assert (await api_client.post("/api/v1/accounts", json={"currency": "GBP"})).status_code == 401


async def test_balance_comes_from_the_ledger(
    api_client: AsyncClient, alice: str, session_factory: SessionFactory
) -> None:
    account = await open_account(api_client, alice)
    await fund(session_factory, account["id"], "12.5")

    response = await api_client.get(f"/api/v1/accounts/{account['id']}", headers=bearer(alice))

    assert response.json()["balance"] == "12.50"


# ----------------------------------------------------------- freeze/unfreeze


async def test_admin_freezes_and_unfreezes_with_audit_trail(
    api_client: AsyncClient, alice: str, admin: str
) -> None:
    account = await open_account(api_client, alice)
    admin_id = (await api_client.get("/api/v1/users/me", headers=bearer(admin))).json()["id"]

    assert await act(api_client, admin, account["id"], "freeze", "Fraud report #123") == 200
    frozen = await api_client.get(f"/api/v1/accounts/{account['id']}", headers=bearer(alice))
    assert frozen.json()["status"] == "frozen"

    assert await act(api_client, admin, account["id"], "unfreeze", "Investigation cleared") == 200

    events = (
        await api_client.get(f"/api/v1/accounts/{account['id']}/events", headers=bearer(alice))
    ).json()
    assert [(e["event_type"], e["reason"]) for e in events] == [
        ("opened", None),
        ("frozen", "Fraud report #123"),
        ("unfrozen", "Investigation cleared"),
    ]
    assert events[1]["actor_id"] == admin_id


async def test_customer_cannot_freeze_even_their_own_account(
    api_client: AsyncClient, alice: str
) -> None:
    account = await open_account(api_client, alice)

    assert await act(api_client, alice, account["id"], "freeze") == 403


async def test_freezing_requires_a_reason(api_client: AsyncClient, alice: str, admin: str) -> None:
    account = await open_account(api_client, alice)

    response = await api_client.post(
        f"/api/v1/accounts/{account['id']}/freeze", json={}, headers=bearer(admin)
    )

    assert response.status_code == 422


async def test_invalid_transitions_are_rejected(
    api_client: AsyncClient, alice: str, admin: str
) -> None:
    account = await open_account(api_client, alice)

    response = await api_client.post(
        f"/api/v1/accounts/{account['id']}/unfreeze",
        json={"reason": "not frozen"},
        headers=bearer(admin),
    )
    assert response.status_code == 409
    assert response.json()["error"] == {
        "code": "invalid_account_status",
        "message": "Cannot unfreeze an account that is active.",
        "request_id": response.headers["X-Request-ID"],
    }

    assert await act(api_client, admin, account["id"], "freeze") == 200
    assert await act(api_client, admin, account["id"], "freeze") == 409


# ------------------------------------------------------------------ closing


async def test_owner_closes_empty_account_and_closing_is_final(
    api_client: AsyncClient, alice: str, admin: str
) -> None:
    account = await open_account(api_client, alice)

    response = await api_client.post(
        f"/api/v1/accounts/{account['id']}/close",
        json={"reason": "Moving banks"},
        headers=bearer(alice),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "closed"
    for action in ("close", "freeze", "unfreeze"):
        assert await act(api_client, admin, account["id"], action) == 409


async def test_close_body_is_optional(api_client: AsyncClient, alice: str) -> None:
    account = await open_account(api_client, alice)

    response = await api_client.post(
        f"/api/v1/accounts/{account['id']}/close", headers=bearer(alice)
    )

    assert response.status_code == 200


async def test_account_with_money_cannot_be_closed(
    api_client: AsyncClient, alice: str, session_factory: SessionFactory
) -> None:
    account = await open_account(api_client, alice)
    await fund(session_factory, account["id"], "0.01")

    response = await api_client.post(
        f"/api/v1/accounts/{account['id']}/close", headers=bearer(alice)
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "account_balance_not_zero"
    current = await api_client.get(f"/api/v1/accounts/{account['id']}", headers=bearer(alice))
    assert current.json()["status"] == "active"


async def test_only_admin_can_close_a_frozen_account(
    api_client: AsyncClient, alice: str, admin: str
) -> None:
    account = await open_account(api_client, alice)
    await act(api_client, admin, account["id"], "freeze")

    assert await act(api_client, alice, account["id"], "close") == 403
    assert await act(api_client, admin, account["id"], "close") == 200


async def test_concurrent_close_requests_close_exactly_once(
    api_client: AsyncClient, alice: str, session_factory: SessionFactory
) -> None:
    account = await open_account(api_client, alice)

    statuses = await asyncio.gather(
        *(act(api_client, alice, account["id"], "close") for _ in range(5))
    )

    assert sorted(statuses) == [200, 409, 409, 409, 409]
    async with session_factory() as session:
        closed_events = await session.scalar(
            select(func.count())
            .select_from(AccountEvent)
            .where(
                AccountEvent.account_id == uuid.UUID(account["id"]),
                AccountEvent.event_type == AccountEventType.CLOSED,
            )
        )
    assert closed_events == 1
