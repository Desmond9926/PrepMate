"""综合素质面试模块测试：P13 行为/情境出题 → P14 STAR+反思分析追问。"""

import json

import pytest
from fastapi.testclient import TestClient

import app_config
import prompts
import server


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "comprehensive.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    with TestClient(server.app) as c:
        yield c


def outcome(key, payload):
    return prompts.Outcome(
        data=prompts.get(key).output_model.model_validate(payload), version="v1"
    )


def make_user(client, name):
    client.post("/v1/auth/register", json={"username": name, "password": "password123"})
    token = client.post(
        "/v1/auth/login", json={"username": name, "password": "password123"}
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def make_session(client, headers, mode="标准"):
    return client.post(
        "/v1/sessions", json={"module": "综合素质", "mode": mode}, headers=headers
    ).json()["public_id"]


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


class ComprehensiveFake:
    def __init__(self, question_type="behavioral", end_after=None):
        self.calls = []
        self.question_type = question_type
        self.end_after = end_after

    async def __call__(self, key, variables, **kwargs):
        self.calls.append({"key": key, "variables": variables})
        return getattr(self, key)(variables)

    def P13(self, variables):
        asked = variables.get("asked") or []
        if asked:
            return outcome(
                "P13",
                {
                    "module": "综合素质",
                    "point_key": "responsibility",
                    "dimension": "责任意识与学术诚信",
                    "question_type": "situational",
                    "question": "如果临近截止时间，项目仍存在关键问题，你会怎样安排任务？（情境题）",
                    "intent": "考查责任意识与决策",
                    "source_ids": [],
                    "criteria": ["分析问题", "给出方案", "考虑风险"],
                    "alternatives": [],
                    "difficulty": 3,
                },
            )
        first_question = (
            "如果临近截止时间，项目仍存在关键问题，你会怎样安排任务？（情境题，假设场景）"
            if self.question_type == "situational"
            else "请结合一次真实的小组项目经历，谈谈你在团队出现意见分歧时承担了什么角色，以及你具体采取了哪些行动。"
        )
        return outcome(
            "P13",
            {
                "module": "综合素质",
                "point_key": "teamwork",
                "dimension": "团队协作与角色认知",
                "question_type": self.question_type,
                "question": first_question,
                "intent": "考查沟通、协作和冲突处理能力",
                "source_ids": [],
                "criteria": ["说明具体的团队情境", "明确个人承担的任务", "说明实际采取的行动", "解释行动背后的原因", "能够总结经验或反思不足"],
                "alternatives": ["接受不同的合理沟通方式和团队协作方案"],
                "difficulty": 3,
            },
        )

    def P14(self, variables):
        count = sum(1 for c in self.calls if c["key"] == "P14")
        if self.end_after and count >= self.end_after:
            return outcome(
                "P14",
                {
                    "covered": ["说明了团队情境", "说明个人角色"],
                    "missing": [],
                    "errors": [],
                    "uncertain": [],
                    "behavior_evidence": {
                        "situation": "团队项目中出现技术路线分歧",
                        "personal_role": "负责协调成员沟通",
                        "actions": ["组织成员分别说明各自方案"],
                        "result": "团队达成一致",
                        "reflection": "下次会提前约定决策机制",
                        "evidence_quality": "充分",
                    },
                    "evidence_ids": [],
                    "action": "end",
                    "reason": "已提供充分的行为依据",
                    "next_question": None,
                },
            )
        return outcome(
            "P14",
            {
                "covered": ["说明了团队成员之间存在意见分歧", "说明自己负责组织沟通"],
                "missing": ["没有具体说明采取了什么沟通方式", "没有说明最后如何解决分歧"],
                "errors": [],
                "uncertain": [],
                "behavior_evidence": {
                    "situation": "团队项目中出现技术路线分歧",
                    "personal_role": "负责协调成员沟通",
                    "actions": ["组织成员分别说明各自方案"],
                    "result": None,
                    "reflection": None,
                    "evidence_quality": "部分充分",
                },
                "evidence_ids": [],
                "action": "followup",
                "reason": "学生说明了个人角色，但尚未提供足够的行动和结果依据。",
                "next_question": "你当时具体采用了什么方式协调双方的意见？最后团队是怎样作出决定的？",
            },
        )


def test_comprehensive_behavioral_loop(client, monkeypatch):
    fake = ComprehensiveFake()
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    session_id = make_session(client, headers)

    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["action"] == "first_question"
    assert first.json()["question_type"] == "behavioral"
    assert "意见分歧" in first.json()["question"]
    # question_type 持久化
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    assert turns[0]["question_type"] == "behavioral"

    # P14 STAR+反思：追问个人行动与结果
    answer_turn(client, headers, session_id, first.json()["question_id"], "我们当时有不同意见，我觉得应该多沟通，最后大家一起完成了任务。")
    step = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert step.status_code == 200, step.text
    assert step.json()["action"] == "followup"
    assert "协调双方的意见" in step.json()["question"]
    # P14 收到 question_type/维度/评分要点
    p14_call = next(c for c in fake.calls if c["key"] == "P14")
    assert p14_call["variables"]["question_type"] == "behavioral"
    assert p14_call["variables"]["dimension"] == "团队协作与角色认知"
    assert p14_call["variables"]["criteria"]
    # behavior_evidence 落库
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    analysis = json.loads(turns[0]["analysis"])
    assert analysis["behavior_evidence"]["evidence_quality"] == "部分充分"

    # 再答一轮（提供行动与结果）→ 结束
    answer_turn(
        client,
        headers,
        session_id,
        step.json()["question_id"],
        "我组织大家各自说明方案并投票，最终采用了多数方案。",
    )
    fake.end_after = 2  # 第二次 P14 调用即结束
    end = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert end.json()["action"] == "end"
    # 链结构完整
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    assert [t["parent_id"] for t in turns] == [None, "Q001"]


def test_comprehensive_situational_switch_and_isolation(client, monkeypatch):
    fake = ComprehensiveFake(question_type="situational")
    monkeypatch.setattr(prompts, "call", fake)
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    session_id = make_session(client, alice)
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=alice).json()
    assert first["question_type"] == "situational"
    assert "情境题" in first["question"]  # 情境题必须明示是假设场景

    # P14 → switch（问完行为维度换情境维度）
    switch_calls = []

    async def switching(key, variables, **kwargs):
        switch_calls.append({"key": key, "variables": variables})
        if key == "P13":
            return ComprehensiveFake().P13(variables)
        return outcome(
            "P14",
            {
                "covered": [], "missing": [], "errors": [], "uncertain": [],
                "behavior_evidence": {
                    "situation": "", "personal_role": "", "actions": [],
                    "result": None, "reflection": None, "evidence_quality": "不足",
                },
                "evidence_ids": [],
                "action": "switch", "reason": "该维度已考查", "next_question": None,
            },
        )

    monkeypatch.setattr(prompts, "call", switching)
    answer_turn(client, alice, session_id, first["question_id"], "我会先分析问题再安排任务。")
    switched = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=alice).json()
    assert switched["action"] == "switch" and switched["chain_id"] == "C02"
    assert switched["question_type"] == "situational"
    # P13 switch 时收到已问问题
    p13_calls = [c for c in switch_calls if c["key"] == "P13"]
    assert p13_calls[-1]["variables"]["asked"]
    # 隔离
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=bob).status_code == 404
    assert client.post(f"/v1/sessions/{session_id}/next", json={}).status_code == 401


def test_comprehensive_no_formal_bank_and_pending_guard(client, monkeypatch):
    fake = ComprehensiveFake()
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    session_id = make_session(client, headers)
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    # 未作答 → 409
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).status_code == 409
    # 综合素质题库未导入：P13 不依赖题库（AI 动态生成，无编造题库数据）
    p13_call = next(c for c in fake.calls if c["key"] == "P13")
    assert "sources" in p13_call["variables"]  # 来源可为空数组（正式题库未补充）
