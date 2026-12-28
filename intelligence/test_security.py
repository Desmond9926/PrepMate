"""安全加固测试：旧版个人数据接口仅允许本机回环客户端访问。"""

import pytest
from fastapi.testclient import TestClient

import app_config
import server


@pytest.fixture()
def patched(tmp_path, monkeypatch):
    db_path = tmp_path / "security.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    return db_path


def test_legacy_endpoints_reject_remote_clients(patched):
    """非本机 IP 的请求即使不携带 Origin 头也必须被拒绝。"""
    with TestClient(server.app, client=("203.0.113.9", 40000)) as c:
        for method, path, kwargs in [
            ("get", "/v1/chats", {}),
            ("get", "/v1/intel", {}),
            ("get", "/v1/studio", {}),
            ("post", "/v1/chat", {"json": {"center": "intel", "message": "你好"}}),
            ("post", "/v1/sources/search", {"json": {}}),
        ]:
            response = getattr(c, method)(path, **kwargs)
            assert response.status_code == 403, (method, path, response.status_code)
            assert "本机" in response.json()["detail"]


def test_loopback_clients_reach_jwt_gate(patched):
    """本机客户端（含测试客户端）不受 IP 限制；认证收口后未登录一律 401（而非 403）。"""
    with TestClient(server.app) as c:
        assert c.get("/v1/studio").status_code == 401
        assert c.get("/v1/chats").status_code == 401


def test_auth_endpoints_reachable_from_any_host(patched):
    """认证接口不设本机限制（线上部署需要）；新业务接口走 JWT。"""
    with TestClient(server.app, client=("203.0.113.9", 40000)) as c:
        r = c.post(
            "/v1/auth/register",
            json={"username": "remote_user", "password": "password123"},
        )
        assert r.status_code == 201


def test_is_loopback_client_helper():
    from types import SimpleNamespace

    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    assert server._is_loopback_client(request)
    request = SimpleNamespace(client=SimpleNamespace(host="203.0.113.9"))
    assert not server._is_loopback_client(request)
    request = SimpleNamespace(client=None)
    assert not server._is_loopback_client(request)
