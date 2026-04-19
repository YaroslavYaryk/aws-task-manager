import pytest

PROJECT = {"name": "My Project", "description": "A description"}

OTHER_USER = {
    "email": "other@example.com",
    "username": "otheruser",
    "password": "otherpass1",
}


async def _other_headers(client) -> dict:
    """Register a second user and return their auth headers."""
    await client.post("/api/v1/auth/register", json=OTHER_USER)
    login = await client.post(
        "/api/v1/auth/login",
        data={"username": OTHER_USER["email"], "password": OTHER_USER["password"]},
    )
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


# ── CRUD ──────────────────────────────────────────────────────────────────────

async def test_create_project(client, auth_headers):
    resp = await client.post("/api/v1/projects/", json=PROJECT, headers=auth_headers)
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == PROJECT["name"]
    assert data["description"] == PROJECT["description"]
    # Creator is automatically added as owner
    assert any(m["role"] == "owner" for m in data["members"])


async def test_create_project_unauthenticated(client):
    resp = await client.post("/api/v1/projects/", json=PROJECT)
    assert resp.status_code == 401


async def test_list_projects(client, auth_headers, project):
    resp = await client.get("/api/v1/projects/", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["items"][0]["id"] == project["id"]


async def test_list_projects_empty(client, auth_headers):
    resp = await client.get("/api/v1/projects/", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


async def test_get_project(client, auth_headers, project):
    resp = await client.get(f"/api/v1/projects/{project['id']}", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["id"] == project["id"]


async def test_get_project_not_found(client, auth_headers):
    resp = await client.get(
        "/api/v1/projects/00000000-0000-0000-0000-000000000000",
        headers=auth_headers,
    )
    assert resp.status_code == 404


async def test_update_project(client, auth_headers, project):
    resp = await client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"name": "Updated Name"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["name"] == "Updated Name"


async def test_delete_project(client, auth_headers, project):
    resp = await client.delete(f"/api/v1/projects/{project['id']}", headers=auth_headers)
    assert resp.status_code == 204

    resp = await client.get(f"/api/v1/projects/{project['id']}", headers=auth_headers)
    assert resp.status_code == 404


# ── Authorization ─────────────────────────────────────────────────────────────

async def test_get_project_non_member_forbidden(client, auth_headers, project):
    other = await _other_headers(client)
    resp = await client.get(f"/api/v1/projects/{project['id']}", headers=other)
    assert resp.status_code == 403


async def test_update_project_member_forbidden(client, auth_headers, project):
    """Regular members cannot update — admin/owner only."""
    other_reg = await client.post("/api/v1/auth/register", json=OTHER_USER)
    other_id = other_reg.json()["id"]

    await client.post(
        f"/api/v1/projects/{project['id']}/members",
        json={"user_id": other_id, "role": "member"},
        headers=auth_headers,
    )
    other = await _other_headers(client)
    resp = await client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"name": "Hack"},
        headers=other,
    )
    assert resp.status_code == 403


async def test_delete_project_non_owner_forbidden(client, auth_headers, project):
    other_reg = await client.post("/api/v1/auth/register", json=OTHER_USER)
    other_id = other_reg.json()["id"]

    await client.post(
        f"/api/v1/projects/{project['id']}/members",
        json={"user_id": other_id, "role": "admin"},
        headers=auth_headers,
    )
    other = await _other_headers(client)
    resp = await client.delete(f"/api/v1/projects/{project['id']}", headers=other)
    assert resp.status_code == 403


# ── Membership ────────────────────────────────────────────────────────────────

async def test_add_member(client, auth_headers, project):
    other_reg = await client.post("/api/v1/auth/register", json=OTHER_USER)
    other_id = other_reg.json()["id"]

    resp = await client.post(
        f"/api/v1/projects/{project['id']}/members",
        json={"user_id": other_id, "role": "member"},
        headers=auth_headers,
    )
    assert resp.status_code == 201
    assert resp.json()["role"] == "member"


async def test_add_duplicate_member(client, auth_headers, project):
    other_reg = await client.post("/api/v1/auth/register", json=OTHER_USER)
    other_id = other_reg.json()["id"]

    await client.post(
        f"/api/v1/projects/{project['id']}/members",
        json={"user_id": other_id, "role": "member"},
        headers=auth_headers,
    )
    resp = await client.post(
        f"/api/v1/projects/{project['id']}/members",
        json={"user_id": other_id, "role": "member"},
        headers=auth_headers,
    )
    assert resp.status_code == 409


async def test_remove_member(client, auth_headers, project):
    other_reg = await client.post("/api/v1/auth/register", json=OTHER_USER)
    other_id = other_reg.json()["id"]

    await client.post(
        f"/api/v1/projects/{project['id']}/members",
        json={"user_id": other_id, "role": "member"},
        headers=auth_headers,
    )
    resp = await client.delete(
        f"/api/v1/projects/{project['id']}/members/{other_id}",
        headers=auth_headers,
    )
    assert resp.status_code == 204
