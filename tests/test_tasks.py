from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4


def test_frontend_route_methods_remain_compatible():
    from backend import app

    paths = app.openapi()["paths"]
    expected = {
        "/auth/signup": {"post"},
        "/auth/login": {"post"},
        "/add": {"post"},
        "/tasks": {"get"},
        "/complete/{task_id}": {"put"},
        "/delete/{task_id}": {"delete"},
    }

    for path, methods in expected.items():
        assert methods <= set(paths[path])


def create_authenticated_user(client):
    username = f"user-{uuid4().hex[:12]}"
    signup = client.post(
        "/auth/signup",
        json={"username": username, "password": "test-password-123"},
    )
    assert signup.status_code == 201
    login = client.post(
        "/auth/login",
        json={"username": username, "password": "test-password-123"},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def add_task(client, headers, title):
    return client.post(
        "/add",
        data={"Title": title, "Completed": "false"},
        headers=headers,
    )


def test_task_routes_preserve_frontend_contract_and_compact_numbers(client):
    headers = create_authenticated_user(client)

    for title in ("first", "second", "third"):
        response = add_task(client, headers, title)
        assert response.status_code == 200
        assert "message" in response.json()

    tasks = client.get("/tasks", headers=headers)
    assert tasks.status_code == 200
    assert [task["UserTaskNumber"] for task in tasks.json()] == [1, 2, 3]
    assert set(tasks.json()[0]) == {
        "id",
        "UserTaskNumber",
        "user_id",
        "Title",
        "Completed",
    }

    task_to_delete = tasks.json()[1]
    deleted = client.delete(f"/delete/{task_to_delete['id']}", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json() == {
        "message": "Deleted",
        "id": task_to_delete["id"],
    }

    remaining = client.get("/tasks", headers=headers).json()
    assert [task["UserTaskNumber"] for task in remaining] == [1, 2]

    added_again = add_task(client, headers, "fourth")
    assert added_again.status_code == 200
    final_tasks = client.get("/tasks", headers=headers).json()
    assert [task["UserTaskNumber"] for task in final_tasks] == [1, 2, 3]


def test_task_operations_are_isolated_by_user(client):
    owner_headers = create_authenticated_user(client)
    other_headers = create_authenticated_user(client)
    created = add_task(client, owner_headers, "private task")
    assert created.status_code == 200
    task_id = client.get("/tasks", headers=owner_headers).json()[0]["id"]

    assert client.get("/tasks", headers=other_headers).json() == []
    assert client.put(
        f"/complete/{task_id}",
        headers=other_headers,
    ).status_code == 404
    assert client.delete(
        f"/delete/{task_id}",
        headers=other_headers,
    ).status_code == 404


def test_concurrent_task_creation_gets_consecutive_numbers(client):
    headers = create_authenticated_user(client)

    with ThreadPoolExecutor(max_workers=5) as executor:
        responses = list(
            executor.map(
                lambda index: add_task(client, headers, f"task-{index}"),
                range(5),
            )
        )

    assert all(response.status_code == 200 for response in responses)
    tasks = client.get("/tasks", headers=headers).json()
    assert [task["UserTaskNumber"] for task in tasks] == [1, 2, 3, 4, 5]
