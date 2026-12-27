from uuid import uuid4

import psycopg

from authentication import (
    create_access_token,
    hashing_password,
    password_hasher,
    verify_decode_token,
    UserIn,
)


def test_argon2_and_jwt_helpers_work_without_database():
    password = "test-password-123"
    user = hashing_password(UserIn(username="unit-test", password=password))
    token = create_access_token(user_id=42)

    assert password_hasher.verify(password, user.hashed_password)
    assert verify_decode_token(token) == 42


def create_account(client, username):
    response = client.post(
        "/auth/signup",
        json={"username": username, "password": "test-password-123"},
    )
    assert response.status_code == 201
    return response


def login(client, username):
    response = client.post(
        "/auth/login",
        json={"username": username, "password": "test-password-123"},
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def test_signup_and_login_preserve_auth_contract(client, migrated_test_database):
    username = f"user-{uuid4().hex[:12]}"

    signup = create_account(client, username)
    assert signup.json() == {"username": username}

    token = login(client, username)
    assert token

    with psycopg.connect(migrated_test_database) as connection:
        row = connection.execute(
            "SELECT hashed_password FROM public.users WHERE username = %s",
            (username,),
        ).fetchone()
    assert row[0].startswith("$argon2")


def test_duplicate_signup_and_invalid_login_keep_status_codes(client):
    username = f"user-{uuid4().hex[:12]}"
    create_account(client, username)

    duplicate = client.post(
        "/auth/signup",
        json={"username": username, "password": "test-password-123"},
    )
    invalid_login = client.post(
        "/auth/login",
        json={"username": username, "password": "wrong-password"},
    )

    assert duplicate.status_code == 400
    assert duplicate.json()["detail"] == "Username taken. "
    assert invalid_login.status_code == 401
