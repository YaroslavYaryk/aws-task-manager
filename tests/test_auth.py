import pytest

USER = {
    "email": "auth@example.com",
    "username": "authuser",
    "password": "authpass1",
    "full_name": "Auth User",
}


async def test_register_success(client):
    resp = await client.post("/api/v1/auth/register", json=USER)
    assert resp.status_code == 201
    data = resp.json()
    assert data["email"] == USER["email"]
    assert data["username"] == USER["username"]
    assert "hashed_password" not in data


async def test_register_duplicate_email(client):
    await client.post("/api/v1/auth/register", json=USER)
    resp = await client.post("/api/v1/auth/register", json=USER)
    assert resp.status_code == 400
    assert "email" in resp.json()["detail"].lower()


async def test_register_duplicate_username(client):
    await client.post("/api/v1/auth/register", json=USER)
    other = {**USER, "email": "other@example.com"}
    resp = await client.post("/api/v1/auth/register", json=other)
    assert resp.status_code == 400
    assert "username" in resp.json()["detail"].lower()


async def test_register_weak_password(client):
    weak = {**USER, "password": "nodigits"}
    resp = await client.post("/api/v1/auth/register", json=weak)
    assert resp.status_code == 422


async def test_login_success(client):
    await client.post("/api/v1/auth/register", json=USER)
    resp = await client.post(
        "/api/v1/auth/login",
        data={"username": USER["email"], "password": USER["password"]},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert "refresh_token" in data
    assert data["token_type"] == "bearer"


async def test_login_wrong_password(client):
    await client.post("/api/v1/auth/register", json=USER)
    resp = await client.post(
        "/api/v1/auth/login",
        data={"username": USER["email"], "password": "wrongpassword1"},
    )
    assert resp.status_code == 401


async def test_login_nonexistent_email(client):
    resp = await client.post(
        "/api/v1/auth/login",
        data={"username": "nobody@example.com", "password": "somepass1"},
    )
    assert resp.status_code == 401


async def test_refresh_token(client):
    await client.post("/api/v1/auth/register", json=USER)
    login = await client.post(
        "/api/v1/auth/login",
        data={"username": USER["email"], "password": USER["password"]},
    )
    refresh_token = login.json()["refresh_token"]

    resp = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert "refresh_token" in data
    # Token rotation — new refresh token must differ from the old one
    assert data["refresh_token"] != refresh_token


async def test_refresh_token_invalid(client):
    resp = await client.post("/api/v1/auth/refresh", json={"refresh_token": "garbage"})
    assert resp.status_code == 401


async def test_logout_invalidates_refresh_token(client):
    await client.post("/api/v1/auth/register", json=USER)
    login = await client.post(
        "/api/v1/auth/login",
        data={"username": USER["email"], "password": USER["password"]},
    )
    refresh_token = login.json()["refresh_token"]

    resp = await client.post("/api/v1/auth/logout", json={"refresh_token": refresh_token})
    assert resp.status_code == 204

    # The revoked token must no longer work
    resp = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert resp.status_code == 401


async def test_protected_route_without_token(client):
    resp = await client.get("/api/v1/projects/")
    assert resp.status_code == 401
