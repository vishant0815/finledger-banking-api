"""HTTP helpers shared by API integration tests."""

from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.user import User, UserRole

PASSWORD = "correct-horse-battery-staple"


async def register(
    client: AsyncClient, email: str = "alice@example.com", password: str = PASSWORD
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": "Alice Smith"},
    )
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


async def login(
    client: AsyncClient, email: str = "alice@example.com", password: str = PASSWORD
) -> str:
    response = await client.post(
        "/api/v1/auth/login", data={"username": email, "password": password}
    )
    assert response.status_code == 200, response.text
    token: str = response.json()["access_token"]
    return token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def set_user(
    session_factory: async_sessionmaker[AsyncSession], email: str, **values: object
) -> None:
    async with session_factory() as session:
        await session.execute(update(User).where(User.email == email).values(**values))
        await session.commit()


async def signed_in(
    client: AsyncClient,
    email: str,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    role: UserRole = UserRole.CUSTOMER,
) -> str:
    """Register a user (optionally with a role) and return a bearer token."""
    await register(client, email=email)
    if role is not UserRole.CUSTOMER:
        assert session_factory is not None, "session_factory is needed to set a role"
        await set_user(session_factory, email, role=role)
    return await login(client, email=email)
