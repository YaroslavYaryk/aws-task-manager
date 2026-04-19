from unittest.mock import AsyncMock, patch

TASK = {"title": "Test Task", "description": "A test task"}

OTHER_USER = {
    "email": "other@example.com",
    "username": "otheruser",
    "password": "otherpass1",
}


async def _create_task(client, auth_headers, project):
    resp = await client.post(
        f"/api/v1/projects/{project['id']}/tasks",
        json=TASK,
        headers=auth_headers,
    )
    assert resp.status_code == 201
    return resp.json()


async def _register_and_add_member(client, auth_headers, project, role="member"):
    """Register a second user, add them to the project, return (user_id, headers)."""
    reg = await client.post("/api/v1/auth/register", json=OTHER_USER)
    user_id = reg.json()["id"]
    await client.post(
        f"/api/v1/projects/{project['id']}/members",
        json={"user_id": user_id, "role": role},
        headers=auth_headers,
    )
    login = await client.post(
        "/api/v1/auth/login",
        data={"username": OTHER_USER["email"], "password": OTHER_USER["password"]},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    return user_id, headers


# ── CRUD ──────────────────────────────────────────────────────────────────────

async def test_create_task(client, auth_headers, project):
    resp = await client.post(
        f"/api/v1/projects/{project['id']}/tasks",
        json=TASK,
        headers=auth_headers,
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["title"] == TASK["title"]
    assert data["status"] == "todo"
    assert data["priority"] == "medium"
    assert data["assignee"] is None


async def test_list_tasks(client, auth_headers, project):
    await _create_task(client, auth_headers, project)
    await _create_task(client, auth_headers, project)

    resp = await client.get(
        f"/api/v1/projects/{project['id']}/tasks",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["total"] == 2


async def test_list_tasks_empty(client, auth_headers, project):
    resp = await client.get(
        f"/api/v1/projects/{project['id']}/tasks",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


async def test_get_task(client, auth_headers, project):
    task = await _create_task(client, auth_headers, project)
    resp = await client.get(f"/api/v1/tasks/{task['id']}", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["id"] == task["id"]


async def test_get_task_not_found(client, auth_headers):
    resp = await client.get(
        "/api/v1/tasks/00000000-0000-0000-0000-000000000000",
        headers=auth_headers,
    )
    assert resp.status_code == 404


async def test_update_task_status(client, auth_headers, project):
    task = await _create_task(client, auth_headers, project)
    resp = await client.patch(
        f"/api/v1/tasks/{task['id']}",
        json={"status": "in_progress"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "in_progress"


async def test_update_task_title(client, auth_headers, project):
    task = await _create_task(client, auth_headers, project)
    resp = await client.patch(
        f"/api/v1/tasks/{task['id']}",
        json={"title": "Updated Title"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["title"] == "Updated Title"


async def test_delete_task(client, auth_headers, project):
    task = await _create_task(client, auth_headers, project)
    resp = await client.delete(f"/api/v1/tasks/{task['id']}", headers=auth_headers)
    assert resp.status_code == 204

    resp = await client.get(f"/api/v1/tasks/{task['id']}", headers=auth_headers)
    assert resp.status_code == 404


# ── Authorization ─────────────────────────────────────────────────────────────

async def test_create_task_non_member_forbidden(client, auth_headers, project):
    await client.post("/api/v1/auth/register", json=OTHER_USER)
    login = await client.post(
        "/api/v1/auth/login",
        data={"username": OTHER_USER["email"], "password": OTHER_USER["password"]},
    )
    other_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    resp = await client.post(
        f"/api/v1/projects/{project['id']}/tasks",
        json=TASK,
        headers=other_headers,
    )
    assert resp.status_code == 403


async def test_delete_task_non_creator_member_forbidden(client, auth_headers, project):
    """Members who didn't create the task and aren't admin cannot delete it."""
    task = await _create_task(client, auth_headers, project)
    _, other_headers = await _register_and_add_member(client, auth_headers, project, role="member")

    resp = await client.delete(f"/api/v1/tasks/{task['id']}", headers=other_headers)
    assert resp.status_code == 403


# ── Assignment and SQS ────────────────────────────────────────────────────────

async def test_assign_task(client, auth_headers, project, registered_user):
    assignee_id, _ = await _register_and_add_member(client, auth_headers, project)
    task = await _create_task(client, auth_headers, project)

    with patch("app.services.sqs.publish_task_assigned", new_callable=AsyncMock):
        resp = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": assignee_id},
            headers=auth_headers,
        )

    assert resp.status_code == 200
    assert resp.json()["assignee"]["id"] == assignee_id


async def test_assign_task_publishes_sqs_notification(client, auth_headers, project, registered_user):
    assignee_id, _ = await _register_and_add_member(client, auth_headers, project)
    task = await _create_task(client, auth_headers, project)

    with patch("app.services.sqs.publish_task_assigned", new_callable=AsyncMock) as mock_sqs:
        await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": assignee_id},
            headers=auth_headers,
        )
        mock_sqs.assert_called_once()


async def test_reassign_to_same_user_no_sqs(client, auth_headers, project, registered_user):
    """Re-assigning to the same user should NOT publish a duplicate notification."""
    assignee_id, _ = await _register_and_add_member(client, auth_headers, project)
    task = await _create_task(client, auth_headers, project)

    with patch("app.services.sqs.publish_task_assigned", new_callable=AsyncMock) as mock_sqs:
        # First assignment
        await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": assignee_id},
            headers=auth_headers,
        )
        # Second assignment to the same user
        await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": assignee_id},
            headers=auth_headers,
        )
        # SQS should only be called once
        assert mock_sqs.call_count == 1


async def test_assign_non_member_bad_request(client, auth_headers, project):
    """Assigning a task to someone not in the project should fail."""
    task = await _create_task(client, auth_headers, project)

    # Register a user but don't add them to the project
    reg = await client.post("/api/v1/auth/register", json=OTHER_USER)
    outsider_id = reg.json()["id"]

    resp = await client.patch(
        f"/api/v1/tasks/{task['id']}",
        json={"assignee_id": outsider_id},
        headers=auth_headers,
    )
    assert resp.status_code == 400
