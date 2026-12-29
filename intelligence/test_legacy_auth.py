"""认证收口 JWT 测试矩阵：全部旧版接口的 401/403、权限分级、写入归属、跨用户隔离与公共共享。

覆盖决策：
- 未登录访问旧版接口一律 401（未登录只能访问 /v1/auth/register 与 /v1/auth/login）；
- 公共资料（editions 已发布）所有登录用户只读共享；导入/发布/丢弃/建议仅限管理员；
- 模型/搜索/语音配置：读取任意登录用户，写入/清除/连接测试仅限管理员；
- 旧对话/情报/勾选为个人数据，严格按用户隔离；旧版 local 遗留行保留且不可见；
- 管理员不通过注册产生，只能经 auth.promote_admin（运维脚本同一入口）。
"""

import json

import pytest
from fastapi.testclient import TestClient

import app_config
import auth
import db as dbmod
import model_config
import search_config
import server
import voice_config

# 26 个旧版接口 + 3 个语音设置接口：未登录必须全部 401
NO_TOKEN_CASES = [
    ("post", "/v1/imports", {"data": {"metadata": "{}", "text": "x"}}),
    ("get", "/v1/imports/any", {}),
    ("delete", "/v1/imports/any", {}),
    ("post", "/v1/imports/any/publish", {"json": {"items": [{"index": 0, "topic": "t", "value": "v"}]}}),
    ("post", "/v1/imports/any/suggest", {}),
    ("post", "/v1/sources/search", {"json": {}}),
    ("post", "/v1/sources/resolve", {"json": {"source_ids": ["x"]}}),
    ("get", "/v1/library", {}),
    ("get", "/v1/studio", {}),
    ("put", "/v1/checklist/src?done=true", {}),
    ("get", "/v1/model/settings", {}),
    ("put", "/v1/model/settings", {"json": {}}),
    ("delete", "/v1/model/settings", {}),
    ("post", "/v1/model/test", {"json": {}}),
    ("get", "/v1/search/settings", {}),
    ("put", "/v1/search/settings", {"json": {}}),
    ("delete", "/v1/search/settings", {}),
    ("post", "/v1/search/test", {"json": {}}),
    ("get", "/v1/intel", {}),
    ("get", "/v1/intel/1", {}),
    ("put", "/v1/intel/1/favorite?value=true", {}),
    ("delete", "/v1/intel/1", {}),
    ("get", "/v1/chats", {}),
    ("get", "/v1/chats/x", {}),
    ("delete", "/v1/chats/x", {}),
    ("post", "/v1/chat", {"json": {"center": "intel", "message": "你好"}}),
    ("get", "/v1/voice/settings", {}),
    ("put", "/v1/voice/settings", {"json": {}}),
    ("delete", "/v1/voice/settings", {}),
]

# 仅管理员可写/可测的接口：学生令牌必须 403（且不触碰配置）
ADMIN_ONLY_CASES = [
    ("post", "/v1/imports", {"data": {"metadata": "{}", "text": "x"}}),
    ("get", "/v1/imports/any", {}),
    ("delete", "/v1/imports/any", {}),
    ("post", "/v1/imports/any/publish", {"json": {"items": [{"index": 0, "topic": "t", "value": "v"}]}}),
    ("post", "/v1/imports/any/suggest", {}),
]

# 任意登录用户可读的接口：学生令牌必须 200
USER_READ_CASES = [
    ("get", "/v1/library", {}),
    ("get", "/v1/studio", {}),
    ("post", "/v1/sources/search", {"json": {}}),
    ("post", "/v1/sources/resolve", {"json": {"source_ids": ["x"]}}),
    ("get", "/v1/model/settings", {}),
    ("get", "/v1/search/settings", {}),
    ("get", "/v1/voice/settings", {}),
    ("get", "/v1/intel", {}),
    ("get", "/v1/chats", {}),
]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "legacy_auth.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    monkeypatch.setattr(model_config, "CONFIG_FILE", tmp_path / "config" / "model.dat")
    monkeypatch.setattr(
        search_config, "CONFIG_FILE", tmp_path / "config" / "search.dat"
    )
    monkeypatch.setattr(voice_config, "CONFIG_FILE", tmp_path / "config" / "voice.dat")
    with TestClient(server.app) as c:
        for name in ("student_a", "student_b", "admin_x"):
            c.post(
                "/v1/auth/register",
                json={"username": name, "password": "password123"},
            )
        with dbmod.connect() as con:
            auth.promote_admin(con, "admin_x")

        def login(name):
            token = c.post(
                "/v1/auth/login",
                json={"username": name, "password": "password123"},
            ).json()["token"]
            return {"Authorization": "Bearer " + token}

        c.a = login("student_a")
        c.b = login("student_b")
        c.adm = login("admin_x")
        yield c


def import_policy(c, headers, text="示例：请携带证件。"):
    meta = {
        "kind": "policy",
        "filename": "虚拟示例",
        "url": "https://example.org/sample",
        "published_at": "2025-04-02",
        "scope": {
            "school": "测试大学",
            "college": "测试学院",
            "admission_year": 2026,
            "stage": "预报名",
        },
    }
    return c.post(
        "/v1/imports",
        data={"metadata": json.dumps(meta), "text": text},
        headers=headers,
    )


@pytest.mark.parametrize("method,path,kwargs", NO_TOKEN_CASES)
def test_matrix_no_token_is_401(client, method, path, kwargs):
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code == 401, (method, path, response.status_code)


@pytest.mark.parametrize("method,path,kwargs", ADMIN_ONLY_CASES)
def test_matrix_admin_only_rejects_student(client, method, path, kwargs):
    response = getattr(client, method)(path, headers=client.a, **kwargs)
    assert response.status_code == 403, (method, path, response.status_code)
    assert "管理员" in response.json()["detail"]
    # 学生被拒时不得产生任何配置写入
    assert not model_config.CONFIG_FILE.exists()
    assert not search_config.CONFIG_FILE.exists()
    assert not voice_config.CONFIG_FILE.exists()


@pytest.mark.parametrize("method,path,kwargs", USER_READ_CASES)
def test_matrix_user_read_allowed(client, method, path, kwargs):
    response = getattr(client, method)(path, headers=client.a, **kwargs)
    assert response.status_code == 200, (method, path, response.status_code)


def test_admin_imports_publish_and_everyone_reads_public(client):
    draft = import_policy(client, client.adm).json()
    # 草稿只对管理员可见，普通用户看不到也读不到
    assert len(client.get("/v1/studio", headers=client.adm).json()["drafts"]) == 1
    assert client.get("/v1/studio", headers=client.a).json()["drafts"] == []
    assert client.get(f"/v1/imports/{draft['id']}", headers=client.a).status_code == 403
    # 发布后：两个学生账号都能检索到同一公共资料
    item = {"index": 0, "topic": "报到材料", "value": "携带证件", "state": "必做"}
    published = client.post(
        f"/v1/imports/{draft['id']}/publish", json={"items": [item]}, headers=client.adm
    ).json()["sources"]
    assert published
    for h in (client.a, client.b):
        assert len(client.get("/v1/library", headers=h).json()["sources"]) == 1
        found = client.post(
            "/v1/sources/search", json={"query": "证件"}, headers=h
        ).json()["sources"]
        assert [s["source_id"] for s in found] == [published[0]["source_id"]]


def test_legacy_chat_writes_are_user_owned(client):
    r = client.post(
        "/v1/chat",
        json={"center": "interview", "message": "我想练习科研面试"},
        headers=client.a,
    )
    assert r.status_code == 200, r.text
    key = r.json()["chat_id"]
    import sqlite3

    with sqlite3.connect(server.DB) as con:
        con.row_factory = sqlite3.Row
        chat = con.execute("SELECT user_id FROM chats WHERE id=?", (key,)).fetchone()
        turn = con.execute(
            "SELECT user_id FROM turns WHERE chat_id=?", (key,)
        ).fetchone()
    with dbmod.connect() as con:
        a_id = con.execute(
            "SELECT id FROM users WHERE username='student_a'"
        ).fetchone()[0]
    assert chat["user_id"] == a_id and turn["user_id"] == a_id
    # 学生 B：列表空、读/删 404
    assert client.get("/v1/chats", headers=client.b).json() == []
    assert client.get(f"/v1/chats/{key}", headers=client.b).status_code == 404
    assert client.delete(f"/v1/chats/{key}", headers=client.b).status_code == 404
    # 本人可见可删
    assert len(client.get("/v1/chats", headers=client.a).json()) == 1
    assert client.delete(f"/v1/chats/{key}", headers=client.a).status_code == 200


def test_intel_items_owned_and_isolated(client, monkeypatch):
    import live

    source = {
        "origin": "official",
        "title": "测试大学 2027 年推免通知",
        "url": "https://admission.example.edu.cn/notice",
        "year": 2027,
        "passages": [{"locator": "第 2 页", "text": "报名截止时间为 7 月 15 日。"}],
    }

    async def online(ctx):
        return [source], "ok"

    monkeypatch.setattr(live, "online", online)
    r = client.post(
        "/v1/chat",
        json={"center": "intel", "message": "测试大学2027年推免报名截止时间"},
        headers=client.a,
    )
    item_id = r.json()["intel_id"]
    assert item_id
    with dbmod.connect() as con:
        a_id = con.execute(
            "SELECT id FROM users WHERE username='student_a'"
        ).fetchone()[0]
        row = con.execute(
            "SELECT user_id FROM intel_items WHERE id=?", (item_id,)
        ).fetchone()
    assert row["user_id"] == a_id
    # 学生 B 完全不可见
    assert client.get("/v1/intel", headers=client.b).json() == []
    assert client.get(f"/v1/intel/{item_id}", headers=client.b).status_code == 404
    assert (
        client.put(f"/v1/intel/{item_id}/favorite?value=true", headers=client.b).status_code
        == 404
    )
    assert client.delete(f"/v1/intel/{item_id}", headers=client.b).status_code == 404
    # 本人可用
    assert len(client.get("/v1/intel", headers=client.a).json()) == 1


def test_checklist_progress_per_user(client):
    draft = import_policy(client, client.adm).json()
    source = client.post(
        f"/v1/imports/{draft['id']}/publish",
        json={"items": [{"index": 0, "topic": "报到材料", "value": "携带证件", "state": "必做"}]},
        headers=client.adm,
    ).json()["sources"][0]
    sid = source["source_id"]
    # 两个用户各自勾选同一公共事项：互不覆盖
    assert client.put(f"/v1/checklist/{sid}?done=true", headers=client.a).status_code == 200
    assert client.put(f"/v1/checklist/{sid}?done=true", headers=client.b).status_code == 200
    import sqlite3

    with sqlite3.connect(server.DB) as con:
        rows = con.execute(
            "SELECT user_id, done FROM progress WHERE source_id=?", (sid,)
        ).fetchall()
    assert len(rows) == 2 and all(r[1] == 1 for r in rows)
    assert client.get("/v1/studio", headers=client.a).json()["done"] == [sid]
    assert client.get("/v1/studio", headers=client.b).json()["done"] == [sid]


def test_legacy_local_rows_preserved_and_invisible(client):
    """旧版 local 归属行：保留原样、不被任何登录用户看到或删除。"""
    import sqlite3

    with sqlite3.connect(server.DB) as con:
        con.execute(
            "INSERT INTO chats(id, center, title, updated, user_id) VALUES ('old1','intel','旧对话','2026-01-01T00:00:00+00:00','local')"
        )
        con.commit()
    assert client.get("/v1/chats", headers=client.a).json() == []
    assert client.get("/v1/chats/old1", headers=client.a).status_code == 404
    assert client.delete("/v1/chats/old1", headers=client.a).status_code == 404
    # 管理员可读（跨用户读取为既有约定），但旧版 local 数据不可修改或删除
    assert client.get("/v1/chats/old1", headers=client.adm).status_code == 200
    assert client.delete("/v1/chats/old1", headers=client.adm).status_code == 403
    with sqlite3.connect(server.DB) as con:
        row = con.execute("SELECT user_id FROM chats WHERE id='old1'").fetchone()
    assert row and row[0] == "local"


def test_admin_promotion_guards_and_no_auto_admin(client):
    # 注册永远得到 student
    assert (
        client.post(
            "/v1/auth/register",
            json={"username": "fresh", "password": "password123"},
        ).json()["role"]
        == "student"
    )
    # 提升不存在账号 → NotFound；系统账号 → Forbidden
    from errors import AppError

    with dbmod.connect() as con:
        with pytest.raises(AppError):
            auth.promote_admin(con, "nobody")
        with pytest.raises(AppError):
            auth.promote_admin(con, "local")
        # 提升已注册账号成功且幂等
        assert auth.promote_admin(con, "fresh")["role"] == "admin"
        assert auth.promote_admin(con, "fresh")["role"] == "admin"
    # 提升后该账号具备管理员写权限（以模型设置为代表）
    token = client.post(
        "/v1/auth/login", json={"username": "fresh", "password": "password123"}
    ).json()["token"]
    headers = {"Authorization": "Bearer " + token}
    assert (
        client.put(
            "/v1/model/settings",
            json={"endpoint": "http://127.0.0.1:11434", "model": "demo"},
            headers=headers,
        ).status_code
        == 200
    )


@pytest.mark.parametrize("kind,form", [
    ("model", {"endpoint": "https://x.example", "model": "demo"}),
    ("voice", {"endpoint": "https://x.example/transcriptions", "model": "asr"}),
    ("search", {}),
])
def test_student_personal_settings(client, kind, form, monkeypatch):
    for name in ("PREPMATE_MODEL", "PREPMATE_SEARCH_KEY", "PREPMATE_ASR_KEY"):
        monkeypatch.delenv(name, raising=False)
    path = f"/v1/{kind}/settings"
    before = client.get(path, headers=client.b).json()
    r = client.put(path, json={**form, "api_key": "private-test-key"}, headers=client.a)
    assert r.status_code == 200 and r.json()["has_key"]
    assert "private-test-key" not in r.text
    assert client.get(path, headers=client.a).json() == r.json()
    assert client.get(path, headers=client.b).json() == before
    assert client.delete(path, headers=client.b).status_code == 200
    assert client.get(path, headers=client.a).json()["has_key"]
    assert client.delete(path, headers=client.a).json() == before


@pytest.mark.parametrize("kind", ["model", "search"])
def test_student_connection_test(client, kind, monkeypatch):
    import httpx

    async def post(self, url, **kwargs):
        return httpx.Response(200, request=httpx.Request("POST", url),
            json={"results": [], "choices": [{"message": {"content": '{"ok":true}'}}]})

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    body = {"api_key": "test-key"}
    if kind == "model":
        body.update(model="demo", endpoint="https://x.example")
    r = client.post(f"/v1/{kind}/test", json=body, headers=client.a)
    assert r.status_code == 200, r.text


def test_personal_asr_used_by_transcription(client, monkeypatch):
    import httpx
    from test_voice import make_wav

    def post(url, **kwargs):
        assert url == "https://asr.example/transcriptions"
        token = kwargs["headers"]["authorization"]
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"text": "甲" if token == "Bearer key-a" else "乙"})

    monkeypatch.setattr(httpx, "post", post)
    for headers, key in ((client.a, "key-a"), (client.b, "key-b")):
        r = client.put("/v1/voice/settings", headers=headers,
                       json={"endpoint": "https://asr.example/transcriptions", "api_key": key})
        assert r.status_code == 200
    for headers, expected in ((client.a, "甲"), (client.b, "乙")):
        r = client.post("/v1/voice/transcribe", headers=headers, files={"file": ("a.wav", make_wav())})
        assert r.json() == {"original_text": expected}
