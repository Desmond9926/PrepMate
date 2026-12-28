"""策略层测试（阶段 6）：面试时间管理 + 压力事件状态管理。

时间管理：SessionCreate 时长字段、开始时间落库、seconds_left 递减、时间耗尽硬停止、
真实 seconds_left 传入 P04/P17/P18/P12/P14。
压力事件：后端调度、连续抑制、每道主问题次数上限、状态持久化与多轮传递。
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import app_config
import db as dbmod
import pressure
import prompts
import server
import sessions


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "strategy.sqlite3"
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


# ---------------------------------------------------------------- 时间计算单元测试

def test_seconds_left_computation():
    base = {
        "duration_minutes": None,
        "started_at": (datetime.now(UTC) - timedelta(minutes=10)).isoformat(),
    }
    # 未设置时长 → 配置默认 30 分钟 → 剩约 20 分钟（允许微秒截断 ±2s）
    assert 1198 <= sessions.seconds_left(base) <= 1200
    # 显式时长
    row = {**base, "duration_minutes": 30, "started_at": (datetime.now(UTC) - timedelta(minutes=29)).isoformat()}
    assert 58 <= sessions.seconds_left(row) <= 60
    # 已超时 → 0（不为负）
    row = {**base, "duration_minutes": 5, "started_at": (datetime.now(UTC) - timedelta(minutes=6)).isoformat()}
    assert sessions.seconds_left(row) == 0
    # 无时区字符串兼容
    row = {"duration_minutes": 30, "started_at": datetime.now(UTC).replace(tzinfo=None).isoformat()}
    assert 1798 <= sessions.seconds_left(row) <= 1800
    # 非法时间 → 0
    assert sessions.seconds_left({"duration_minutes": 30, "started_at": "bad"}) == 0


def test_session_create_stores_duration_and_started_at(client):
    headers = make_user(client, "alice")
    r = client.post(
        "/v1/sessions",
        json={"module": "专业知识", "mode": "标准", "duration_minutes": 15},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["duration_minutes"] == 15 and data["started_at"]
    # 未显式设置 → 落库为 null，运行时按配置默认
    r = client.post(
        "/v1/sessions", json={"module": "英语面试", "mode": "标准"}, headers=headers
    )
    assert r.json()["duration_minutes"] is None
    # 非法时长 → 422
    assert client.post(
        "/v1/sessions",
        json={"module": "英语面试", "mode": "标准", "duration_minutes": 2},
        headers=headers,
    ).status_code == 422


# ---------------------------------------------------------------- seconds_left 传入四个模块

class AnyFake:
    """按 key 分发到各模块测试替身，并记录 variables。"""

    def __init__(self):
        self.calls = []

    async def __call__(self, key, variables, **kwargs):
        self.calls.append({"key": key, "variables": variables})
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
                    "question_type": "behavioral",
                    "question": "请结合一次团队经历谈谈你的角色。", "intent": "考查协作",
                    "source_ids": [], "criteria": ["说明角色"], "alternatives": [],
                    "difficulty": 2,
                },
            )
        if key in ("P16", "P19"):
            if key == "P16":
                return outcome(
                    "P16",
                    {
                        "quality": "部分", "covered": [], "errors": [], "weak_points": [],
                        "followup_direction": "追问",
                    },
                )
            return outcome("P19", {"findings": []})
        if key == "P17":
            return outcome(
                "P17", {"action": "followup", "next_question": "追问？", "reason": "缺依据", "end_reason": None}
            )
        if key == "P18":
            return outcome(
                "P18",
                {
                    "action": "followup", "next_question": "你的依据是什么？",
                    "reason": "质疑", "challenge_reason": "缺依据", "end_reason": None,
                },
            )
        if key == "P12":
            return outcome(
                "P12",
                {
                    "covered": [], "missing": ["缺细节"], "errors": [], "uncertain": [],
                    "evidence_ids": [],
                    "language_feedback": {"grammar": [], "vocabulary": [], "terminology": [], "fluency": None, "pronunciation": None},
                    "suggested_revision": "", "action": "followup",
                    "reason": "追问细节", "next_question": "Could you elaborate?",
                },
            )
        if key == "P14":
            return outcome(
                "P14",
                {
                    "covered": [], "missing": ["缺行动"], "errors": [], "uncertain": [],
                    "behavior_evidence": {"situation": "", "personal_role": "", "actions": [], "result": None, "reflection": None, "evidence_quality": "不足"},
                    "evidence_ids": [], "action": "followup", "reason": "追问行动",
                    "next_question": "你具体做了什么？",
                },
            )
        raise AssertionError(key)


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


def test_seconds_left_passed_to_all_modules(client, monkeypatch):
    fake = AnyFake()
    monkeypatch.setattr(prompts, "call", fake)
    monkeypatch.setattr(sessions, "seconds_left", lambda session: 777)
    headers = make_user(client, "alice")

    # 专业知识 P17
    s = client.post(
        "/v1/sessions", json={"module": "专业知识", "mode": "标准"}, headers=headers
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
    answer_turn(client, headers, s, first["question_id"], "回答。")
    client.post(f"/v1/sessions/{s}/next", json={}, headers=headers)
    p17 = next(c for c in fake.calls if c["key"] == "P17")
    assert p17["variables"]["seconds_left"] == 777

    # 专业知识 P18（压力）
    s = client.post(
        "/v1/sessions", json={"module": "专业知识", "mode": "压力"}, headers=headers
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
    answer_turn(client, headers, s, first["question_id"], "回答。")
    client.post(f"/v1/sessions/{s}/next", json={}, headers=headers)
    p18 = next(c for c in fake.calls if c["key"] == "P18")
    assert p18["variables"]["seconds_left"] == 777

    # 英语 P12
    s = client.post(
        "/v1/sessions", json={"module": "英语面试", "mode": "标准"}, headers=headers
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
    answer_turn(client, headers, s, first["question_id"], "Hello.")
    client.post(f"/v1/sessions/{s}/next", json={}, headers=headers)
    p12 = next(c for c in fake.calls if c["key"] == "P12")
    assert p12["variables"]["seconds_left"] == 777

    # 综合素质 P14
    s = client.post(
        "/v1/sessions", json={"module": "综合素质", "mode": "标准"}, headers=headers
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
    answer_turn(client, headers, s, first["question_id"], "我们完成了任务。")
    client.post(f"/v1/sessions/{s}/next", json={}, headers=headers)
    p14 = next(c for c in fake.calls if c["key"] == "P14")
    assert p14["variables"]["seconds_left"] == 777


def test_time_exhaustion_forces_end_in_all_modules(client, monkeypatch):
    """时间耗尽 → 直接结束，不调用模型、不返回固定 null。"""
    fake = AnyFake()
    monkeypatch.setattr(prompts, "call", fake)
    monkeypatch.setattr(sessions, "seconds_left", lambda session: 0)
    headers = make_user(client, "alice")
    for module in ("专业知识", "英语面试", "综合素质"):
        s = client.post(
            "/v1/sessions", json={"module": module, "mode": "标准"}, headers=headers
        ).json()["public_id"]
        first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
        answer_turn(client, headers, s, first["question_id"], "回答。")
        r = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["action"] == "end" and body["end_reason"] == "时间耗尽", module
    # 科研模块同样强制结束
    monkeypatch.setattr(sessions, "seconds_left", lambda session: 300)
    project_id = client.post(
        "/v1/projects", json={"name": "时间测试项目"}, headers=headers
    ).json()["public_id"]
    client.post(
        f"/v1/projects/{project_id}/materials",
        data={"metadata": json.dumps({"kind": "report", "filename": "r"}), "text": "材料内容。"},
        headers=headers,
    )
    research_fake_calls = []

    async def research_prompts(key, variables, **kwargs):
        research_fake_calls.append(key)
        if key == "P01":
            return outcome(
                "P01",
                {
                    "projects": [
                        {"project_id": "t", "name": "时间测试项目", "facts": [], "results": [],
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
        raise AssertionError(key)

    monkeypatch.setattr(prompts, "call", research_prompts)
    client.post(f"/v1/projects/{project_id}/profile", headers=headers)
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
    client.post(f"/v1/projects/{project_id}/points", headers=headers)
    s = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()
    answer_turn(client, headers, s, first["question_id"], "回答。")
    monkeypatch.setattr(sessions, "seconds_left", lambda session: 0)
    r = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers)
    assert r.json()["action"] == "end" and r.json()["end_reason"] == "时间耗尽"
    assert "P04" not in research_fake_calls  # 时间耗尽不调用模型


# ---------------------------------------------------------------- 压力事件状态管理

def test_pressure_event_state_machine(client, monkeypatch):
    """连续抑制、每道主问题次数上限、状态持久化与多轮传递。"""
    fake = AnyFake()
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    s = client.post(
        "/v1/sessions", json={"module": "专业知识", "mode": "压力"}, headers=headers
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()

    # 始终掷中事件（random.random 恒 < 概率，choice 恒 interrupt）
    monkeypatch.setattr(pressure.random, "random", lambda: 0.0)
    monkeypatch.setattr(pressure.random, "choice", lambda seq: "interrupt")

    def answer_and_next(answer):
        answer_turn(client, headers, s, last_qid[0], answer)
        return client.post(f"/v1/sessions/{s}/next", json={}, headers=headers).json()

    last_qid = [first["question_id"]]
    # 第 1 轮：触发 interrupt
    step1 = answer_and_next("回答一。")
    assert step1["challenge_reason"] == "interrupt"
    last_qid[0] = step1["question_id"]
    # 第 2 轮：连续抑制（上一轮已触发）→ 无事件，challenge_reason 为模型质疑理由
    step2 = answer_and_next("回答二。")
    assert step2["challenge_reason"] == "缺依据"
    last_qid[0] = step2["question_id"]
    # 第 3 轮：可再次触发（上限 2 内）
    step3 = answer_and_next("回答三。")
    assert step3["challenge_reason"] == "interrupt"
    last_qid[0] = step3["question_id"]
    # 第 4 轮：连续抑制
    step4 = answer_and_next("回答四。")
    assert step4["challenge_reason"] == "缺依据"
    last_qid[0] = step4["question_id"]
    # 第 5 轮：本链事件已达上限（2 次）且追问次数达到压力上限（4）→ 后端强制切换考点
    step5 = answer_and_next("回答五。")
    assert step5["action"] == "switch" and step5["chain_id"] == "C02"
    last_qid[0] = step5["question_id"]
    # 状态持久化
    with dbmod.connect() as con:
        row = con.execute(
            "SELECT pressure_events_json FROM sessions WHERE public_id=?", (s,)
        ).fetchone()
        state = json.loads(row["pressure_events_json"])
        assert state["per_chain"]["C01"] == 2
        assert state["last_event_on_prev"] is False

    # 切换考点（新链）→ 新主问题的事件计数独立，可再次触发
    step6 = answer_and_next("回答六。")
    assert step6["challenge_reason"] == "interrupt"  # 新主问题（C02）计数从 0 开始
    with dbmod.connect() as con:
        row = con.execute(
            "SELECT pressure_events_json FROM sessions WHERE public_id=?", (s,)
        ).fetchone()
        state = json.loads(row["pressure_events_json"])
        assert state["per_chain"] == {"C01": 2, "C02": 1}


def test_pressure_state_isolated_between_users(client, monkeypatch):
    fake = AnyFake()
    monkeypatch.setattr(prompts, "call", fake)
    monkeypatch.setattr(pressure.random, "random", lambda: 0.0)
    monkeypatch.setattr(pressure.random, "choice", lambda seq: "interrupt")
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
    # B 无法读取/影响 A 的场次状态
    assert client.get(f"/v1/sessions/{s_alice}/turns", headers=bob).status_code == 404
