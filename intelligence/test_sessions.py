"""Session/Turns 服务测试：建场、主问/追问链、回答更新、修订快照、结束校验、归属隔离。"""

import pytest
from fastapi.testclient import TestClient

import app_config
import server


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "sessions.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    with TestClient(server.app) as c:
        yield c


def make_user(client, name="alice"):
    client.post("/v1/auth/register", json={"username": name, "password": "password123"})
    token = client.post(
        "/v1/auth/login", json={"username": name, "password": "password123"}
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def make_project(client, headers, name="测试项目"):
    r = client.post("/v1/projects", json={"name": name}, headers=headers)
    assert r.status_code == 201
    return r.json()["public_id"]


MAIN_TURN = {
    "chain_id": "C01",
    "parent_id": None,
    "point_id": "K01",
    "dimension": "实验设计",
    "difficulty": 4,
    "question": "你怎样判断提升来自解耦模块？",
    "intent": "考查实验归因",
    "criteria": ["隔离目标变量"],
    "source_ids": ["D01"],
}


def test_research_session_requires_owned_project(client):
    headers = make_user(client)
    r = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准"},
        headers=headers,
    )
    assert r.status_code == 422
    r = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": "P-not-exist"},
        headers=headers,
    )
    assert r.status_code == 404  # 不泄露他人/不存在项目
    project_id = make_project(client, headers)
    r = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    )
    assert r.status_code == 201
    data = r.json()
    assert data["module"] == "科研项目" and data["status"] == "active"
    assert data["public_id"].startswith("S")


def test_save_main_question_and_answer_update(client):
    headers = make_user(client)
    project_id = make_project(client, headers)
    session = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id, "expected_questions": 1},
        headers=headers,
    ).json()["public_id"]

    # 首次保存题目（revision=1）
    r = client.put(f"/v1/sessions/{session}/turns/Q01", json=MAIN_TURN, headers=headers)
    assert r.status_code == 200
    turn = r.json()
    assert turn["answer_status"] == "pending" and turn["revision"] == 1
    assert turn["followup_depth"] == 0

    # 提交回答：更新同一条记录，revision 递增
    update = {**MAIN_TURN, "answer_status": "answered", "answer": "跨域 EER 降了 1.66 个百分点。", "revision": 1}
    r = client.put(f"/v1/sessions/{session}/turns/Q01", json=update, headers=headers)
    assert r.status_code == 200
    turn = r.json()
    assert turn["answer_status"] == "answered" and turn["revision"] == 2
    assert turn["answer"].startswith("跨域 EER")

    # 旧修订号重复提交 → 409
    r = client.put(f"/v1/sessions/{session}/turns/Q01", json=update, headers=headers)
    assert r.status_code == 409

    # 内容冲突 → 409
    r = client.put(
        f"/v1/sessions/{session}/turns/Q01",
        json={**MAIN_TURN, "question": "改过的题目", "revision": 2},
        headers=headers,
    )
    assert r.status_code == 409

    # 修订快照保留
    import db as dbmod

    with dbmod.connect() as con:
        row = con.execute(
            "SELECT t.id FROM session_turns t JOIN sessions s ON s.id=t.session_id "
            "WHERE s.public_id=? AND t.question_id='Q01'",
            (session,),
        ).fetchone()
        snaps = con.execute(
            "SELECT revision FROM turn_revisions WHERE turn_id=?", (row["id"],)
        ).fetchall()
        assert [s["revision"] for s in snaps] == [1]

    # 结束：已作答且满足预期题数 → 成功
    r = client.post(f"/v1/sessions/{session}/complete", json={}, headers=headers)
    assert r.status_code == 200 and r.json()["status"] == "completed"
    # 幂等
    r = client.post(f"/v1/sessions/{session}/complete", json={}, headers=headers)
    assert r.status_code == 200 and r.json()["idempotent"] is True
    # 结束后不能再保存
    r = client.put(
        f"/v1/sessions/{session}/turns/Q02", json={**MAIN_TURN, "chain_id": "C02"}, headers=headers
    )
    assert r.status_code == 409


def test_followup_chain_validation(client):
    headers = make_user(client)
    project_id = make_project(client, headers)
    session = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]
    other = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]

    # 跨场次引用父题 → 409
    r = client.put(
        f"/v1/sessions/{session}/turns/Q01", json={**MAIN_TURN, "parent_id": "Q99"}, headers=headers
    )
    assert r.status_code == 409

    # 正常保存主问
    assert client.put(f"/v1/sessions/{session}/turns/Q01", json=MAIN_TURN, headers=headers).status_code == 200

    # 主问复用已有链 → 409
    r = client.put(
        f"/v1/sessions/{session}/turns/Q02",
        json={**MAIN_TURN, "question": "另一个主问", "chain_id": "C01"},
        headers=headers,
    )
    assert r.status_code == 409

    # 追问链号与父题不一致 → 409
    r = client.put(
        f"/v1/sessions/{session}/turns/Q02",
        json={**MAIN_TURN, "chain_id": "C02", "parent_id": "Q01"},
        headers=headers,
    )
    assert r.status_code == 409

    # 正确追问：父题 Q01、链 C01 → depth=1
    r = client.put(
        f"/v1/sessions/{session}/turns/Q02",
        json={
            **MAIN_TURN,
            "chain_id": "C01",
            "parent_id": "Q01",
            "question": "如果训练策略也改了，你如何区分两项改动的作用？",
        },
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["followup_depth"] == 1 and r.json()["parent_id"] == "Q01"

    # 跨场次：在 other 场次引用 session 的 Q01 → 409
    r = client.put(
        f"/v1/sessions/{other}/turns/Q01",
        json={**MAIN_TURN, "chain_id": "C01", "parent_id": "Q01"},
        headers=headers,
    )
    assert r.status_code == 409

    # 跳到另一条链开新主问：链号未出现 → 允许，depth=0
    r = client.put(
        f"/v1/sessions/{session}/turns/Q03",
        json={**MAIN_TURN, "chain_id": "C03", "question": "新考点主问"},
        headers=headers,
    )
    assert r.status_code == 200 and r.json()["followup_depth"] == 0


def test_skip_and_complete_pending_guard(client):
    headers = make_user(client)
    project_id = make_project(client, headers)
    session = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id, "expected_questions": 1},
        headers=headers,
    ).json()["public_id"]
    client.put(f"/v1/sessions/{session}/turns/Q01", json=MAIN_TURN, headers=headers)
    # 有 pending → 409 等待补齐
    r = client.post(f"/v1/sessions/{session}/complete", json={}, headers=headers)
    assert r.status_code == 409
    # 学生明确跳过 → 视为已处理，可结束
    r = client.put(
        f"/v1/sessions/{session}/turns/Q01",
        json={**MAIN_TURN, "answer_status": "skipped", "revision": 1},
        headers=headers,
    )
    assert r.status_code == 200
    r = client.post(
        f"/v1/sessions/{session}/complete",
        json={"end_reason": "达到追问上限"},
        headers=headers,
    )
    assert r.status_code == 200 and r.json()["end_reason"] == "达到追问上限"


def test_ownership_isolation(client):
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    project_id = make_project(client, alice)
    session = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=alice,
    ).json()["public_id"]
    client.put(f"/v1/sessions/{session}/turns/Q01", json=MAIN_TURN, headers=alice)
    # B 读取 A 的场次 → 404（不泄露存在性）
    assert client.get(f"/v1/sessions/{session}", headers=bob).status_code == 404
    assert client.get(f"/v1/sessions/{session}/turns", headers=bob).status_code == 404
    # B 向 A 的场次写题 → 404
    assert client.put(f"/v1/sessions/{session}/turns/Q09", json=MAIN_TURN, headers=bob).status_code == 404
    assert client.post(f"/v1/sessions/{session}/complete", json={}, headers=bob).status_code == 404
    # B 的场次列表不含 A 的场次
    assert client.get("/v1/sessions", headers=bob).json() == []
    assert len(client.get("/v1/sessions", headers=alice).json()) == 1
    # 未登录 → 401
    assert client.get("/v1/sessions").status_code == 401


def test_invalid_enums_and_question_id(client):
    headers = make_user(client)
    assert (
        client.post("/v1/sessions", json={"module": "未知模块"}, headers=headers).status_code
        == 422
    )
    assert (
        client.post(
            "/v1/sessions", json={"module": "英语面试", "mode": "奇怪"}, headers=headers
        ).status_code
        == 422
    )
    r = client.post("/v1/sessions", json={"module": "英语面试", "mode": "标准"}, headers=headers)
    session = r.json()["public_id"]
    bad = client.put(
        f"/v1/sessions/{session}/turns/bad id!",
        json={**MAIN_TURN, "chain_id": "C01"},
        headers=headers,
    )
    assert bad.status_code == 422
