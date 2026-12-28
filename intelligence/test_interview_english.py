"""英语面试模块测试：P11 出题（support_zh 持久化）→ P12 分析追问（反馈与语音证据约束）。"""

import json

import pytest
from fastapi.testclient import TestClient

import app_config
import prompts
import server


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "english.sqlite3"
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
        "/v1/sessions", json={"module": "英语面试", "mode": mode}, headers=headers
    ).json()["public_id"]


def answer_turn(client, headers, session_id, question_id, answer, **extra):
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
        **extra,
    }
    r = client.put(f"/v1/sessions/{session_id}/turns/{question_id}", json=body, headers=headers)
    assert r.status_code == 200, r.text


class EnglishFake:
    def __init__(self, end_after=None):
        self.calls = []
        self.end_after = end_after

    async def __call__(self, key, variables, **kwargs):
        self.calls.append({"key": key, "variables": variables})
        return getattr(self, key)(variables)

    def P11(self, variables):
        asked = variables.get("asked") or []
        if asked:
            return outcome(
                "P11",
                {
                    "module": "英语面试",
                    "point_key": "research_interests",
                    "dimension": "内容",
                    "question": "What are your research interests for graduate study?",
                    "intent": "考查研究兴趣表达",
                    "source_ids": [],
                    "criteria": ["说明方向", "说明动机"],
                    "alternatives": [],
                    "difficulty": 2,
                    "support_zh": "你研究生阶段的研究兴趣是什么？",
                },
            )
        return outcome(
            "P11",
            {
                "module": "英语面试",
                "point_key": "research_project_description",
                "dimension": "内容",
                "question": "Could you briefly introduce your research project and explain your main contribution to it?",
                "intent": "考查项目介绍与个人贡献",
                "source_ids": [],
                "criteria": ["说明研究目标", "介绍研究方法", "明确本人负责的工作"],
                "alternatives": ["允许使用合理的不同项目介绍结构"],
                "difficulty": 2,
                "support_zh": "请介绍你的科研项目，并说明自己在项目中的主要贡献。",
            },
        )

    def P12(self, variables):
        count = sum(1 for c in self.calls if c["key"] == "P12")
        if self.end_after and count >= self.end_after:
            return outcome(
                "P12",
                {
                    "covered": ["明确说明了研究项目的目标"],
                    "missing": [],
                    "errors": [],
                    "uncertain": [],
                    "evidence_ids": [],
                    "language_feedback": {
                        "grammar": [], "vocabulary": [], "terminology": [],
                        "fluency": None, "pronunciation": None,
                    },
                    "suggested_revision": "表达已清晰。",
                    "action": "end",
                    "reason": "回答充分",
                    "next_question": None,
                },
            )
        return outcome(
            "P12",
            {
                "covered": ["明确说明了研究项目的目标"],
                "missing": ["没有具体解释本人采用的研究方法"],
                "errors": [],
                "uncertain": [],
                "evidence_ids": [],
                "language_feedback": {
                    "grammar": ["主语与动词不一致（示例）"],
                    "vocabulary": [], "terminology": [],
                    "fluency": None, "pronunciation": None,
                },
                "suggested_revision": "I mainly worked on data preprocessing, including ...",
                "action": "followup",
                "reason": "学生介绍了研究目标，但没有说明具体研究方法。",
                "next_question": "What specific method did you use in your research, and why did you choose it?",
            },
        )


def test_english_loop_with_feedback_and_persistence(client, monkeypatch):
    fake = EnglishFake()
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    session_id = make_session(client, headers)

    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["action"] == "first_question"
    assert "research project" in first.json()["question"]
    assert "科研项目" in first.json()["support_zh"]
    # support_zh 持久化
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    assert "科研项目" in turns[0]["support_zh"]

    # 作答（纯文本，无音频证据）→ P12 反馈 + 追问
    answer_turn(client, headers, session_id, first.json()["question_id"], "Our project is about speech deepfake detection. I mainly participated in data preprocessing.")
    step = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert step.status_code == 200, step.text
    body = step.json()
    assert body["action"] == "followup"
    assert "What specific method" in body["question"]
    # P12 反馈要求：covered/missing/language_feedback/suggested_revision
    assert body["feedback"]["covered"] == ["明确说明了研究项目的目标"]
    assert body["feedback"]["language_feedback"]["fluency"] is None  # 纯文本不评流利度
    assert "data preprocessing" in body["feedback"]["suggested_revision"]
    # P12 收到 transcript/audio 为空、answer 为学生原话
    p12_call = next(c for c in fake.calls if c["key"] == "P12")
    assert p12_call["variables"]["audio_evidence"] is None
    assert p12_call["variables"]["answer"].startswith("Our project")
    assert p12_call["variables"]["mode"] == "标准"

    # 再答一轮 → 结束
    answer_turn(client, headers, session_id, body["question_id"], "I used data augmentation methods.")
    fake.end_after = 2  # 第二次 P12 调用即结束
    end = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert end.json()["action"] == "end"
    assert end.json()["feedback"]["suggested_revision"]
    # 分析落库（含 language_feedback）
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    analysis = json.loads(turns[0]["analysis"])
    assert analysis["language_feedback"]["grammar"]


def test_english_audio_evidence_passed_through(client, monkeypatch):
    fake = EnglishFake(end_after=1)
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    session_id = make_session(client, headers)
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    answer_turn(
        client,
        headers,
        session_id,
        first["question_id"],
        "I worked on data preprocessing.",
        transcript_original="I worked on data pre-processing. [修正前转写]",
        audio_evidence={"duration": 12.5, "fluency_score": 0.9},
        interaction_type="语音",
    )
    r = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert r.status_code == 200
    p12_call = next(c for c in fake.calls if c["key"] == "P12")
    assert p12_call["variables"]["audio_evidence"]["duration"] == 12.5
    assert p12_call["variables"]["transcript_original"].startswith("I worked")
    # 原始转写与学生确认文本并存
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    assert turns[0]["transcript_original"] != turns[0]["answer"]


def test_english_bank_questions_as_sources_and_isolation(client, monkeypatch):
    fake = EnglishFake()
    monkeypatch.setattr(prompts, "call", fake)
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    # 英语题库导入机制（70 道正式题库预留；此处为明确标记的测试样例）
    bank = client.post(
        "/v1/banks", json={"name": "测试样例-英语题库", "module": "英语面试"}, headers=alice
    ).json()["public_id"]
    client.post(
        f"/v1/banks/{bank}/import",
        json={
            "questions": [
                {
                    "question": "Test sample: Introduce your favorite machine learning algorithm.",
                    "difficulty": 2,
                    "intent": "考查专业表达",
                    "criteria": ["说明原理", "说明适用场景"],
                }
            ]
        },
        headers=alice,
    )
    session_id = make_session(client, alice)
    r = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=alice)
    assert r.status_code == 200, r.text
    p11_call = next(c for c in fake.calls if c["key"] == "P11")
    assert any(s["source_id"].startswith("bank:") for s in p11_call["variables"]["sources"])
    assert "Test sample" in p11_call["variables"]["sources"][0]["text"]
    # 隔离
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=bob).status_code == 404
    assert client.get(f"/v1/sessions/{session_id}/turns", headers=bob).status_code == 404
    assert client.post(f"/v1/sessions/{session_id}/next", json={}).status_code == 401


def test_english_pending_guard_and_switch(client, monkeypatch):
    fake = EnglishFake()
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    session_id = make_session(client, headers)
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).status_code == 409
    # P12 switch → P11 收到已问问题列表（含追问），开新链
    async def switching(key, variables, **kwargs):
        if key == "P11":
            return EnglishFake().P11(variables)
        return outcome(
            "P12",
            {
                "covered": [], "missing": [], "errors": [], "uncertain": [], "evidence_ids": [],
                "language_feedback": {"grammar": [], "vocabulary": [], "terminology": [], "fluency": None, "pronunciation": None},
                "suggested_revision": "",
                "action": "switch", "reason": "已充分考查", "next_question": None,
            },
        )

    monkeypatch.setattr(prompts, "call", switching)
    answer_turn(client, headers, session_id, first["question_id"], "I will introduce my project.")
    switched = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert switched["action"] == "switch" and switched["chain_id"] == "C02"
    assert "research interests" in switched["question"]
