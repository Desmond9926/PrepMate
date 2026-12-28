"""四模块统一压力事件接入测试。

覆盖：四个模块压力模式均可触发事件；正常模式均不触发；连续抑制与单主问题上限
（统一规则，见 test_strategy 状态机）；切换考点计数独立；状态持久化；用户隔离；
各模块原有 Prompt 与追问逻辑不受破坏（原模块测试全绿即回归证明）。
"""

import json

import pytest
from fastapi.testclient import TestClient

import app_config
import db as dbmod
import pressure
import prompts
import server


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "pressure_shared.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    with TestClient(server.app) as c:
        yield c


def make_user(client, name):
    client.post("/v1/auth/register", json={"username": name, "password": "password123"})
    token = client.post(
        "/v1/auth/login", json={"username": name, "password": "password123"}
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def outcome(key, payload):
    return prompts.Outcome(
        data=prompts.get(key).output_model.model_validate(payload), version="v1"
    )


def answer_turn(client, headers, session_id, question_id, answer):
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    turn = next(t for t in turns if t["question_id"] == question_id)
    body = {
        "chain_id": turn["chain_id"],
        "parent_id": turn["parent_id"],
        "point_id": turn["point_id"],
        "dimension": turn["dimension"],
        "difficulty": turn["difficulty"],
        "question": turn["question"],
        "intent": turn["intent"],
        "criteria": turn["criteria"],
        "alternatives": turn["alternatives"],
        "source_ids": turn["source_ids"],
        "support_zh": turn.get("support_zh"),
        "question_type": turn.get("question_type"),
        "answer_status": "answered",
        "answer": answer,
        "revision": turn["revision"],
    }
    r = client.put(f"/v1/sessions/{session_id}/turns/{question_id}", json=body, headers=headers)
    assert r.status_code == 200, r.text


def force_event(monkeypatch, always=True):
    monkeypatch.setattr(pressure.random, "random", lambda: 0.0 if always else 1.0)
    monkeypatch.setattr(pressure.random, "choice", lambda seq: "interrupt")


class ModuleFake:
    """按 key 提供各模块出题/追问替身，并记录 variables。"""

    def __init__(self):
        self.calls = []

    async def __call__(self, key, variables, **kwargs):
        self.calls.append({"key": key, "variables": variables})
        if key == "P01":
            return outcome(
                "P01",
                {
                    "projects": [
                        {"project_id": "t", "name": "压力测试项目", "facts": [], "results": [],
                         "conflicts": [], "confirm_questions": []}
                    ]
                },
            )
        if key == "P02":
            return outcome(
                "P02",
                {
                    "points": [
                        {"point_id": "t1", "dimension": "实验设计", "type": "能力待验证",
                         "claim": "x", "source_ids": [], "reason": "r", "intent": "i",
                         "priority": 1, "uncertainty": None}
                    ]
                },
            )
        if key == "P03":
            return outcome(
                "P03",
                {
                    "point_id": "t1", "dimension": "实验设计", "question": "首问？",
                    "intent": "i", "source_ids": [], "criteria": [], "alternatives": [],
                    "difficulty": 2,
                },
            )
        if key == "P04":
            return outcome(
                "P04",
                {
                    "covered": [], "missing": [], "errors": [], "uncertain": [],
                    "evidence_ids": [], "action": "followup", "reason": "追问",
                    "next_question": "如何设置对照实验？",
                },
            )
        if key == "P15":
            return outcome(
                "P15",
                {
                    "point_id": "k1", "dimension": "原理", "question": "自注意力如何工作？",
                    "intent": "考查原理", "source_ids": [], "expected_knowledge": "QKV",
                    "estimated_time": 3, "difficulty": 2,
                },
            )
        if key == "P11":
            return outcome(
                "P11",
                {
                    "module": "英语面试", "point_key": "intro", "dimension": "内容",
                    "question": "Please introduce yourself.", "intent": "考查自我介绍",
                    "source_ids": [], "criteria": ["说明背景"], "alternatives": [],
                    "difficulty": 1, "support_zh": "请做自我介绍。",
                },
            )
        if key == "P13":
            return outcome(
                "P13",
                {
                    "module": "综合素质", "point_key": "teamwork", "dimension": "团队协作与角色认知",
                    "question_type": "behavioral", "question": "请谈谈你的团队角色。",
                    "intent": "考查协作", "source_ids": [], "criteria": ["说明角色"],
                    "alternatives": [], "difficulty": 2,
                },
            )
        if key == "P12":
            return outcome(
                "P12",
                {
                    "covered": [], "missing": [], "errors": [], "uncertain": [],
                    "evidence_ids": [],
                    "language_feedback": {"grammar": [], "vocabulary": [], "terminology": [], "fluency": None, "pronunciation": None},
                    "suggested_revision": "", "action": "followup", "reason": "追问",
                    "next_question": "Could you elaborate?",
                },
            )
        if key == "P14":
            return outcome(
                "P14",
                {
                    "covered": [], "missing": [], "errors": [], "uncertain": [],
                    "behavior_evidence": {"situation": "", "personal_role": "", "actions": [], "result": None, "reflection": None, "evidence_quality": "不足"},
                    "evidence_ids": [], "action": "followup", "reason": "追问",
                    "next_question": "你具体做了什么？",
                },
            )
        if key == "P16":
            return outcome(
                "P16", {"quality": "部分", "covered": [], "errors": [], "weak_points": [], "followup_direction": "追问"}
            )
        if key == "P19":
            return outcome("P19", {"findings": []})
        if key in ("P17", "P18"):
            payload = {
                "action": "followup", "next_question": "你的依据是什么？", "reason": "质疑",
                "end_reason": None,
            }
            if key == "P18":
                payload["challenge_reason"] = "缺依据"
            return outcome(key, payload)
        raise AssertionError(key)


def setup_research(client, headers):
    project_id = client.post(
        "/v1/projects", json={"name": "压力测试项目"}, headers=headers
    ).json()["public_id"]
    client.post(
        f"/v1/projects/{project_id}/materials",
        data={"metadata": json.dumps({"kind": "report", "filename": "r"}), "text": "材料内容。"},
        headers=headers,
    )
    return project_id


@pytest.mark.parametrize(
    "module,fake_key",
    [("科研项目", "P04"), ("专业知识", "P18"), ("英语面试", "P12"), ("综合素质", "P14")],
)
def test_pressure_mode_triggers_event_in_all_modules(client, monkeypatch, module, fake_key):
    fake = ModuleFake()
    monkeypatch.setattr(prompts, "call", fake)
    force_event(monkeypatch, always=True)
    headers = make_user(client, "alice")
    if module == "科研项目":
        project_id = setup_research(client, headers)
        client.post(f"/v1/projects/{project_id}/profile", headers=headers)
        client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
        client.post(f"/v1/projects/{project_id}/points", headers=headers)
        s = client.post(
            "/v1/sessions",
            json={"module": module, "mode": "压力", "project_id": project_id},
            headers=headers,
        ).json()["public_id"]
    else:
        s = client.post(
            "/v1/sessions", json={"module": module, "mode": "压力"}, headers=headers
        ).json()["public_id"]
    first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
    answer_turn(client, headers, s, first["question_id"], "回答。")
    step = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
    assert step["action"] == "followup", step
    # 追问轮记录了事件
    assert step["challenge_reason"] == "interrupt", module
    # 事件已传入对应 Prompt（P04/P18/P12/P14）
    call = next(c for c in fake.calls if c["key"] == fake_key)
    assert call["variables"]["pressure_event"] == "interrupt", module


@pytest.mark.parametrize(
    "module,fake_key",
    [("科研项目", "P04"), ("专业知识", "P17"), ("英语面试", "P12"), ("综合素质", "P14")],
)
def test_normal_mode_never_triggers_event(client, monkeypatch, module, fake_key):
    fake = ModuleFake()
    monkeypatch.setattr(prompts, "call", fake)
    force_event(monkeypatch, always=True)  # 即使掷中，正常模式也绝不触发
    headers = make_user(client, "alice")
    if module == "科研项目":
        project_id = setup_research(client, headers)
        client.post(f"/v1/projects/{project_id}/profile", headers=headers)
        client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
        client.post(f"/v1/projects/{project_id}/points", headers=headers)
        s = client.post(
            "/v1/sessions",
            json={"module": module, "mode": "标准", "project_id": project_id},
            headers=headers,
        ).json()["public_id"]
    else:
        s = client.post(
            "/v1/sessions", json={"module": module, "mode": "标准"}, headers=headers
        ).json()["public_id"]
    first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
    answer_turn(client, headers, s, first["question_id"], "回答。")
    step = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
    assert step["action"] == "followup"
    call = next(c for c in fake.calls if c["key"] == fake_key)
    assert call["variables"]["pressure_event"] is None, module
    # 状态未被正常模式污染
    with dbmod.connect() as con:
        row = con.execute(
            "SELECT pressure_events_json FROM sessions WHERE public_id=?", (s,)
        ).fetchone()
        if row["pressure_events_json"]:
            state = json.loads(row["pressure_events_json"])
            assert state["per_chain"] == {}, module


def test_shared_scheduler_state_isolation_across_sessions_and_users(client, monkeypatch):
    """不同 Session/用户/主问题之间的事件计数相互隔离（统一调度器单例逻辑）。"""
    fake = ModuleFake()
    monkeypatch.setattr(prompts, "call", fake)
    force_event(monkeypatch, always=True)
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    s_alice = client.post(
        "/v1/sessions", json={"module": "专业知识", "mode": "压力"}, headers=alice
    ).json()["public_id"]
    s_bob = client.post(
        "/v1/sessions", json={"module": "专业知识", "mode": "压力"}, headers=bob
    ).json()["public_id"]
    for headers, s in ((alice, s_alice), (bob, s_bob)):
        first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
        answer_turn(client, headers, s, first["question_id"], "回答。")
        step = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
        assert step["challenge_reason"] == "interrupt"
        # 第二问：连续抑制（各自会话内）
        answer_turn(client, headers, s, step["question_id"], "再答。")
        step2 = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
        assert step2["challenge_reason"] == "缺依据"  # 事件被抑制，仅模型质疑
    with dbmod.connect() as con:
        for s in (s_alice, s_bob):
            row = con.execute(
                "SELECT pressure_events_json FROM sessions WHERE public_id=?", (s,)
            ).fetchone()
            state = json.loads(row["pressure_events_json"])
            assert state["per_chain"] == {"C01": 1}  # 各会话独立计数
    # B 不能读取 A 的场次状态
    assert client.get(f"/v1/sessions/{s_alice}/turns", headers=bob).status_code == 404
