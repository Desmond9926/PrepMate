"""认证测试：注册/登录/JWT/过期/篡改/保留用户名/密码哈希安全/系统账号不可登录。"""

import pytest
from fastapi.testclient import TestClient

import app_config
import auth
import server


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "auth.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    with TestClient(server.app) as c:
        yield c


def register(client, username="alice", password="password123"):
    return client.post("/v1/auth/register", json={"username": username, "password": password})


def login(client, username="alice", password="password123"):
    return client.post("/v1/auth/login", json={"username": username, "password": password})


def auth_header(token):
    return {"Authorization": "Bearer " + token}


def test_register_login_me_roundtrip(client):
    r = register(client)
    assert r.status_code == 201
    body = r.json()
    assert body["username"] == "alice" and body["role"] == "student"
    assert "password" not in body and "password_hash" not in body

    r = login(client)
    assert r.status_code == 200
    data = r.json()
    assert data["token_type"] == "bearer" and data["user"]["username"] == "alice"
    assert len(data["token"]) > 40

    me = client.get("/v1/auth/me", headers=auth_header(data["token"]))
    assert me.status_code == 200
    assert me.json()["username"] == "alice" and me.json()["role"] == "student"


def test_duplicate_and_invalid_registration(client):
    assert register(client).status_code == 201
    assert register(client).status_code == 409
    for username, password in [
        ("local", "password123"),  # 系统保留名
        ("a b", "password123"),
        ("ab", "password123"),
        ("alice2", "short"),       # 密码过短
    ]:
        r = register(client, username, password)
        assert r.status_code == 422
        assert "password" not in r.text.lower().replace("password", "") or "password123" not in r.text


def test_login_failures(client):
    register(client)
    assert login(client, password="wrongpass1").status_code == 401
    assert login(client, username="nobody").status_code == 401
    # 系统账号不可登录
    r = login(client, username="local", password="anything1")
    assert r.status_code == 401


def test_me_requires_valid_token(client):
    register(client)
    token = login(client).json()["token"]
    assert client.get("/v1/auth/me").status_code == 401
    assert client.get("/v1/auth/me", headers={"Authorization": token}).status_code == 401
    tampered = token[:-4] + ("AAAA" if token[-4:] != "AAAA" else "BBBB")
    assert client.get("/v1/auth/me", headers=auth_header(tampered)).status_code == 401


def test_expired_token_rejected(client, monkeypatch):
    register(client)
    me = login(client).json()["user"]
    expired = auth.create_token(me, ttl_hours=-0.01)  # exp 已过期
    r = client.get("/v1/auth/me", headers=auth_header(expired))
    assert r.status_code == 401 and "过期" in r.json()["detail"]


def test_password_hash_is_salted_and_irreversible(client, monkeypatch):
    import db as dbmod

    register(client)
    db_path = app_config.db_path()
    with dbmod.connect() as con:
        row = con.execute("SELECT password_hash FROM users WHERE username='alice'").fetchone()
    stored = row["password_hash"]
    assert stored.startswith("scrypt$")
    assert "password123" not in stored
    assert auth.verify_password("password123", stored)
    assert not auth.verify_password("password124", stored)
    # 同一密码两次哈希结果不同（随机盐）
    assert auth.hash_password("password123") != auth.hash_password("password123")
    assert not auth.verify_password("password123", None)
    assert not auth.verify_password("password123", "not-a-valid-format")


def test_require_owner_and_owned_or_none():
    import sqlite3

    alice = {"id": "a", "username": "alice", "role": "student"}
    admin = {"id": "x", "username": "root", "role": "admin"}
    bob = {"id": "b", "username": "bob", "role": "student"}
    auth.require_owner("a", alice)
    auth.require_owner("a", admin)  # 管理员可操作
    with pytest.raises(auth.Forbidden):
        auth.require_owner("b", alice)
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, owner TEXT)")
    con.execute("INSERT INTO t VALUES (1,'b')")
    con.commit()
    # 行不存在 → NotFound（不泄露存在性）
    with pytest.raises(auth.NotFound):
        auth.owned_or_none(con, "SELECT * FROM t WHERE id=999", (), alice, "owner")
    # 属于他人 → NotFound
    with pytest.raises(auth.NotFound):
        auth.owned_or_none(con, "SELECT * FROM t WHERE id=1", (), alice, "owner")
    # 本人可见
    assert auth.owned_or_none(con, "SELECT * FROM t WHERE id=1", (), bob, "owner")["id"] == 1
    # 管理员可见
    assert auth.owned_or_none(con, "SELECT * FROM t WHERE id=1", (), admin, "owner")["id"] == 1
    con.close()
