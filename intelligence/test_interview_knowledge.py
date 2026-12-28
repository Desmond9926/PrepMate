"""专业知识面试模块测试：P15 出题（题库检索+知识点范围）→ P16 分析 → P19 历史关联 → P17/P18 策略。"""

import json

import pytest
from fastapi.testclient import TestClient

import app_config
import db as dbmod
import interview_knowledge
import prompts
import server


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "knowledge.sqlite3"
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


def make_session(client, headers, module="专业知识", mode="标准"):
    r = client.post("/v1/sessions", json={"module": module, "mode": mode}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["public_id"]


def seed_bank(client, headers, module="专业知识"):
    r = client.post(
        "/v1/banks", json={"name": f"测试样例-{module}", "module": module}, headers=headers
    )
    assert r.status_code == 201, r.text
    bank = r.json()["public_id"]
    questions = [
        {
            "category": "机器学习",
            "question": "测试样例：请解释过拟合与欠拟合的区别。",
            "difficulty": 1,
            "intent": "考查概念理解",
            "criteria": ["说明定义", "给出缓解方法"],
            "point_key": "overfitting",
            "dimension": "正确性",
        },
        {
            "category": "深度学习",
            "question": "测试样例：Transformer 的自注意力机制如何工作？",
            "difficulty": 3,
            "intent": "考查原理",
            "criteria": ["说明 Q/K/V", "说明缩放与 softmax"],
            "point_key": "transformer_attention",
            "dimension": "原理",
        },
    ]
    client.post(f"/v1/banks/{bank}/import", json={"questions": questions}, headers=headers)
    return bank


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


class KnowledgeFake:
    def __init__(self, followups=("追问复杂度是多少？",), end_after=None):
        self.calls = []
        self.followups = list(followups)
        self.end_after = end_after  # 第 N 次策略调用后强制 end

    async def __call__(self, key, variables, **kwargs):
        self.calls.append({"key": key, "variables": variables})
        return getattr(self, key)(variables)

    def P15(self, variables):
        bank_text = variables["sources"][0]["text"] if variables["sources"] else None
        return outcome(
            "P15",
            {
                "point_id": "k1",
                "dimension": "原理",
                "question": bank_text or "请解释过拟合与欠拟合的区别。",
                "intent": "考查概念理解",
                "source_ids": [variables["sources"][0]["source_id"]] if variables["sources"] else [],
                "expected_knowledge": "定义与缓解方法",
                "estimated_time": 3,
                "difficulty": 2,
            },
        )

    def P16(self, variables):
        return outcome(
            "P16",
            {
                "quality": "部分",
                "covered": ["说明了现象"],
                "errors": [],
                "weak_points": ["未说明复杂度"],
                "followup_direction": "追问复杂度",
            },
        )

    def P19(self, variables):
        findings = []
        history = variables.get("history") or []
        if history:
            findings = [
                {
                    "type": "解释不同",
                    "current_question_id": variables["current_chain"][-1]["question_id"],
                    "history_question_id": history[-1]["question_id"],
                    "evidence": "两次解释不一致（测试样例）",
                }
            ]
        return outcome("P19", {"findings": findings})

    def P17(self, variables):
        strategy_count = sum(1 for c in self.calls if c["key"] in ("P17", "P18"))
        if self.end_after and strategy_count >= self.end_after:
            return outcome(
                "P17", {"action": "end", "next_question": None, "reason": "考察目标已达成", "end_reason": "考察目标已达成"}
            )
        if self.followups:
            q = self.followups.pop(0)
            return outcome("P17", {"action": "followup", "next_question": q, "reason": "缺关键依据", "end_reason": None})
        return outcome("P17", {"action": "switch", "next_question": None, "reason": "切换考点", "end_reason": None})

    def P18(self, variables):
        count = sum(1 for c in self.calls if c["key"] in ("P17", "P18"))
        if self.end_after and count >= self.end_after:
            return outcome(
                "P18", {"action": "end", "next_question": None, "reason": "时间耗尽", "challenge_reason": None, "end_reason": "达到上限"}
            )
        return outcome(
            "P18",
            {
                "action": "followup",
                "next_question": "你的依据是什么？",
                "reason": "质疑结论",
                "challenge_reason": "只给出了结论，没有解释依据",
                "end_reason": None,
            },
        )


def test_standard_mode_full_loop_with_bank_sources(client, monkeypatch):
    fake = KnowledgeFake(followups=["追问复杂度是多少？", "换个角度再解释一遍。"])
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    seed_bank(client, headers)
    session_id = make_session(client, headers)

    # P15 首问：收到题库检索结果（source_id 带 bank: 前缀）与知识点范围
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["action"] == "first_question"
    assert first.json()["estimated_time"] == 3
    p15_call = next(c for c in fake.calls if c["key"] == "P15")
    assert any(s["source_id"].startswith("bank:") for s in p15_call["variables"]["sources"])
    assert p15_call["variables"]["knowledge_scope"] == app_config.KNOWLEDGE_SCOPE
    assert "测试样例" in first.json()["question"]

    # 作答 → P16 分析 + P19 历史关联 + P17 追问
    answer_turn(client, headers, session_id, first.json()["question_id"], "过拟合就是训练集效果好。")
    step = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert step.status_code == 200, step.text
    assert step.json()["action"] == "followup"
    assert step.json()["question"] == "追问复杂度是多少？"
    # P17 收到 P16 分析与 P19 关联结果
    p17_call = next(c for c in fake.calls if c["key"] == "P17")
    assert p17_call["variables"]["analysis"]["quality"] == "部分"
    assert p17_call["variables"]["history_association"]["findings"] == []  # 首轮无历史
    assert p17_call["variables"]["used"] == 0
    # P19 收到历史（首轮无历史 → findings 为空也可）
    p19_calls = [c for c in fake.calls if c["key"] == "P19"]
    assert p19_calls[0]["variables"]["history"] == []

    # 第二轮追问 + 作答
    answer_turn(client, headers, session_id, step.json()["question_id"], "时间复杂度是 O(n^2)。")
    step2 = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert step2.json()["action"] == "followup"
    # P19 第二轮收到历史（包含第一轮问答）
    p19_calls = [c for c in fake.calls if c["key"] == "P19"]
    assert len(p19_calls) >= 2 and p19_calls[1]["variables"]["history"], "第二轮应有历史"
    # 分析落库
    with dbmod.connect() as con:
        row = con.execute(
            "SELECT analysis FROM session_turns t JOIN sessions s ON s.id=t.session_id "
            "WHERE s.public_id=? AND t.question_id='Q001'",
            (session_id,),
        ).fetchone()
        stored = json.loads(row["analysis"])
        assert stored["quality"] == "部分" and "history_findings" in stored

    # 第三轮 → 追问用完 → switch（新主问）
    answer_turn(client, headers, session_id, step2.json()["question_id"], "回答。")
    third = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert third.json()["action"] == "switch" and third.json()["chain_id"] == "C02"
    # switch 时 P15 收到已问主问题列表
    p15_calls = [c for c in fake.calls if c["key"] == "P15"]
    assert p15_calls[-1]["variables"]["asked"]

    # 新主问作答后结束
    answer_turn(client, headers, session_id, third.json()["question_id"], "最终回答。")
    fake.end_after = 1  # 下一次策略调用即结束
    end = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert end.json()["action"] == "end" and end.json()["end_reason"]
    # 完整链保存
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    assert len(turns) == 4
    assert turns[0]["chain_id"] == "C01" and turns[3]["chain_id"] == "C02"
    assert [t["parent_id"] for t in turns] == [None, "Q001", "Q002", None]


def test_pressure_mode_uses_p18_and_pressure_event(client, monkeypatch):
    fake = KnowledgeFake()
    monkeypatch.setattr(prompts, "call", fake)
    monkeypatch.setattr(
        interview_knowledge, "_roll_pressure_event", lambda con, session, chain_id: "interrupt"
    )
    headers = make_user(client, "alice")
    session_id = make_session(client, headers, mode="压力")
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    answer_turn(client, headers, session_id, first["question_id"], "只给了结论。")
    step = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert step["action"] == "followup"
    # 压力模式调用 P18，且收到随机压力事件
    p18_call = next(c for c in fake.calls if c["key"] == "P18")
    assert p18_call["variables"]["pressure_event"] == "interrupt"
    assert p18_call["variables"]["max_followups"] == 4  # 压力上限
    assert step["challenge_reason"] is not None


def test_empty_bank_generates_from_scope_without_fabrication(client, monkeypatch):
    fake = KnowledgeFake()
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    session_id = make_session(client, headers)
    r = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert r.status_code == 200, r.text
    p15_call = next(c for c in fake.calls if c["key"] == "P15")
    assert p15_call["variables"]["sources"] == []  # 题库未导入：不编造
    assert len(p15_call["variables"]["knowledge_scope"]) == 10  # 按任务书考察范围出题


def test_guards_and_isolation(client, monkeypatch):
    fake = KnowledgeFake()
    monkeypatch.setattr(prompts, "call", fake)
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    session_id = make_session(client, alice)
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=alice).json()
    # 未作答 → 409
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=alice).status_code == 409
    # B 无法编排 A 的场次
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=bob).status_code == 404
    assert client.get(f"/v1/sessions/{session_id}/turns", headers=bob).status_code == 404
    # 未登录 401
    assert client.post(f"/v1/sessions/{session_id}/next", json={}).status_code == 401
    # 结束后不可再编排
    answer_turn(client, alice, session_id, first["question_id"], "回答。")
    client.post(f"/v1/sessions/{session_id}/complete", json={}, headers=alice)
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=alice).status_code == 409
