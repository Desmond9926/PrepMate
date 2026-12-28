"""科研项目面试核心闭环端到端测试。

使用真实上传的科研材料（伪造语音检测项目文本）走完整链路：
上传材料 → P01 档案 → 确认 → P02 追问点 → P03 首问 → P04 连续追问（≥3 轮）→ 完整 Session/Turns。
Prompt 调用以脚本化模拟（离线可测），编排、落库、追问链、归属校验均为真实路径。
"""

import json

import pytest
from fastapi.testclient import TestClient

import app_config
import prompts
import server

MATERIAL_TEXT = (
    "项目背景：针对伪造语音检测模型的跨域泛化问题开展研究。\n"
    "研究目标：通过特征解耦提高检测模型的跨域泛化能力。\n"
    "技术路线：使用域对抗训练与重构学习（RDL）对特征进行解耦。\n"
    "本人职责：负责数据处理与实验训练，实现 RDL 损失函数。\n"
    "数据集：ASVspoof 2019 与自采数据集。\n"
    "对照组：Baseline（未加解耦）。\n"
    "评价指标：EER 与 t-DCF。\n"
    "实验结果：跨域 EER 从 Baseline 的 25.18% 降到 RDL 的 23.52%，下降 1.66 个百分点。\n"
    "局限：未做消融实验，无法证明提升来自解耦模块。\n"
)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "loop.sqlite3"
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


def make_project(client, headers, name="语音伪造检测"):
    r = client.post("/v1/projects", json={"name": name}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["public_id"]


def upload_material(client, headers, project_id, text=MATERIAL_TEXT):
    r = client.post(
        f"/v1/projects/{project_id}/materials",
        data={
            "metadata": json.dumps(
                {"kind": "report", "filename": "项目实验报告.txt", "url": "https://example.org/report"}
            ),
            "text": text,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


def outcome(key, payload):
    return prompts.Outcome(
        data=prompts.get(key).output_model.model_validate(payload), version="v1"
    )


def answer_turn(client, headers, session_id, question_id, answer, status="answered"):
    """按 PUT 语义回填回答：读取题面字段后原样携带并更新回答。"""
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
        "answer_status": status,
        "answer": answer if status == "answered" else None,
        "revision": turn["revision"],
    }
    r = client.put(
        f"/v1/sessions/{session_id}/turns/{question_id}", json=body, headers=headers
    )
    assert r.status_code == 200, r.text
    return r.json()


class ScriptedPrompts:
    """按 Prompt 编号脚本化返回，并记录每次调用的输入变量用于断言。"""

    def __init__(self):
        self.calls = []

    async def __call__(self, key, variables, **kwargs):
        self.calls.append({"key": key, "variables": variables})
        return getattr(self, key)(variables)

    def P01(self, variables):
        sources = variables["sources"]
        assert sources and any("伪造语音" in s["text"] for s in sources), "P01 应收到真实材料片段"
        sid = sources[0]["source_id"]
        return outcome(
            "P01",
            {
                "projects": [
                    {
                        "project_id": "tmp1",
                        "name": "语音伪造检测",
                        "facts": [
                            {"field": "本人职责", "value": "数据处理与实验训练", "source_id": sid, "quote": "负责数据处理与实验训练"},
                            {"field": "研究目标", "value": "特征解耦提升跨域泛化", "source_id": sid, "quote": "通过特征解耦提高"},
                        ],
                        "results": [
                            {
                                "method": "RDL", "dataset": "ASVspoof 2019", "metric": "EER",
                                "direction": "下降", "value": 23.52, "unit": "%",
                                "conditions": "跨域测试", "source_id": sid,
                            }
                        ],
                        "conflicts": [],
                        "confirm_questions": ["请确认本人职责是否包含损失函数实现"],
                    }
                ]
            },
        )

    def P02(self, variables):
        assert variables["project"]["projects"], "P02 应收到已确认档案"
        assert variables["limit"] == app_config.POINTS_LIMIT
        return outcome(
            "P02",
            {
                "points": [
                    {
                        "point_id": "t1",
                        "dimension": "实验设计",
                        "type": "能力待验证",
                        "claim": "解耦模块提升跨域泛化",
                        "source_ids": [s["source_id"] for s in variables["sources"][:1]],
                        "reason": "结论缺乏消融支撑",
                        "intent": "实验归因",
                        "priority": 3,
                        "uncertainty": None,
                    },
                    {
                        "point_id": "t2",
                        "dimension": "结果分析",
                        "type": "材料缺失",
                        "claim": "EER 下降 1.66 个百分点",
                        "source_ids": [],
                        "reason": "缺对照与置信说明",
                        "intent": "指标解读",
                        "priority": 2,
                        "uncertainty": None,
                    },
                ]
            },
        )

    def P03(self, variables):
        asked = variables.get("asked") or []
        if not asked:
            return outcome(
                "P03",
                {
                    "point_id": "t1",
                    "dimension": "实验设计",
                    "question": "你说解耦模块提高了跨域泛化能力，现有结果怎样支持这个判断？",
                    "intent": "考查实验归因",
                    "source_ids": [s["source_id"] for s in variables.get("sources", [])][:1]
                    if variables.get("sources")
                    else [],
                    "criteria": ["说明对照条件", "解释归因依据"],
                    "alternatives": [],
                    "difficulty": 3,
                },
            )
        return outcome(
            "P03",
            {
                "point_id": "t2",
                "dimension": "结果分析",
                "question": "EER 下降 1.66 个百分点，这个变化幅度在你们的数据集上意味着什么？",
                "intent": "考查指标解读",
                "source_ids": [],
                "criteria": ["结合指标解释", "说明结论边界"],
                "alternatives": [],
                "difficulty": 2,
            },
        )

    def P04(self, variables):
        chain = variables["chain"]
        last_answer = chain[-1]["answer"] or ""
        if last_answer.startswith("我们做了消融实验"):
            return outcome(
                "P04",
                {
                    "covered": ["说明了消融实验"],
                    "missing": [],
                    "errors": [],
                    "uncertain": [],
                    "evidence_ids": [],
                    "action": "end",
                    "reason": "已解释清楚",
                    "next_question": None,
                },
            )
        if "消融" in last_answer:
            return outcome(
                "P04",
                {
                    "covered": [],
                    "missing": ["未说明实验细节"],
                    "errors": [],
                    "uncertain": [],
                    "evidence_ids": [],
                    "action": "followup",
                    "reason": "继续追问消融细节",
                    "next_question": f"你提到“{last_answer[:18]}”，消融实验具体控制了哪些变量？",
                },
            )
        if "对照" in last_answer:
            return outcome(
                "P04",
                {
                    "covered": [],
                    "missing": ["尚未说明结论边界"],
                    "errors": [],
                    "uncertain": [],
                    "evidence_ids": [],
                    "action": "followup",
                    "reason": "继续追问结论边界",
                    "next_question": f"你提到“{last_answer[:18]}”，这一结论能推广到什么范围？",
                },
            )
        # 默认：基于上一回答继续追问（问题文本引用学生原话，验证追问关联性）
        return outcome(
            "P04",
            {
                "covered": [],
                "missing": ["缺少归因说明"],
                "errors": [],
                "uncertain": [],
                "evidence_ids": [],
                "action": "followup",
                "reason": "只陈述了结果",
                "next_question": f"你刚才说“{last_answer[:18]}”，如何设置对照实验确认变化来自你的改动？",
            },
        )


def test_end_to_end_research_loop_with_three_followups(client, monkeypatch):
    fake = ScriptedPrompts()
    monkeypatch.setattr(prompts, "call", fake)

    headers = make_user(client, "alice")
    project_id = make_project(client, headers)
    material = upload_material(client, headers, project_id)

    # P01：建立档案（材料来源真实上传）
    r = client.post(f"/v1/projects/{project_id}/profile", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["confirm_questions"] == ["请确认本人职责是否包含损失函数实现"]
    assert body["prompt_version"] == "v1"
    detail = client.get(f"/v1/projects/{project_id}", headers=headers).json()
    assert detail["profile"]["projects"][0]["results"][0]["value"] == 23.52

    # 未确认项目时 P02 → 409
    assert client.post(f"/v1/projects/{project_id}/points", headers=headers).status_code == 409
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)

    # P02：挖掘追问点（模型临时 ID 替换为后端持久 ID）
    r = client.post(f"/v1/projects/{project_id}/points", headers=headers)
    assert r.status_code == 200, r.text
    points = r.json()["points"]
    assert len(points) == 2 and all(p["point_id"].startswith("K") for p in points)

    # 建场（压力模式：追问上限 4，可支撑 3 轮追问）
    r = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "压力", "project_id": project_id, "expected_questions": 1},
        headers=headers,
    )
    session_id = r.json()["public_id"]

    # P03：首问
    r = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["action"] == "first_question" and first["chain_id"] == "C01"
    assert "解耦模块" in first["question"]
    assert "intent" not in first and "criteria" not in first  # 学生端不泄露内部要点

    # 三轮连续追问（P04），每轮回答后继续
    answers = [
        "跨域 EER 降低了 1.66 个百分点。",
        "我们设置了没有解耦模块的对照实验，其他条件相同。",
        "我还补充了消融实验。",
    ]
    current_qid = first["question_id"]
    followups = 0
    while followups < len(answers):
        answer_turn(client, headers, session_id, current_qid, answers[followups])
        r = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
        assert r.status_code == 200, r.text
        step = r.json()
        assert step["action"] == "followup", step
        # 追问必须引用学生上一轮回答（关联性）
        snippet = answers[followups][:18]
        assert snippet in step["question"], (snippet, step["question"])
        assert step["chain_id"] == "C01"
        current_qid = step["question_id"]
        followups += 1

    # 第四次回答后 → P04 判定已解释清楚 → 结束
    answer_turn(client, headers, session_id, current_qid, "我们做了消融实验。")
    r = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert r.status_code == 200 and r.json()["action"] == "end"

    # 完整 Session/Turns 保存：1 主问 + 3 追问，同链父子正确
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    assert len(turns) == 4
    assert all(t["chain_id"] == "C01" for t in turns)
    assert [t["parent_id"] for t in turns] == [None, "Q001", "Q002", "Q003"]
    assert [t["followup_depth"] for t in turns] == [0, 1, 2, 3]
    assert all(t["answer_status"] == "answered" for t in turns)
    assert turns[1]["answer"] == answers[1]
    assert turns[2]["answer"] == answers[2]
    assert turns[3]["answer"] == "我们做了消融实验。"

    # P04 每轮都收到了完整追问链（历史回答可读）
    p04_calls = [c for c in fake.calls if c["key"] == "P04"]
    assert len(p04_calls) == 4
    for i, call in enumerate(p04_calls):
        chain = call["variables"]["chain"]
        assert chain[-1]["question_id"] == turns[i]["question_id"]
        assert chain[-1]["answer"] == turns[i]["answer"]
        assert call["variables"]["max_followups"] == 4  # 压力模式
        assert call["variables"]["used"] == i  # 已用追问次数
    # P03 收到真实材料与项目档案
    p03_call = next(c for c in fake.calls if c["key"] == "P03")
    assert p03_call["variables"]["project"]["projects"][0]["name"] == "语音伪造检测"

    # 结束后可正常完成场次
    r = client.post(f"/v1/sessions/{session_id}/complete", json={"end_reason": "考点已考查完"}, headers=headers)
    assert r.status_code == 200 and r.json()["status"] == "completed"


def test_switch_to_next_point_in_standard_mode(client, monkeypatch):
    calls = []

    async def fake_call(key, variables, **kwargs):
        calls.append({"key": key, "variables": variables})
        if key == "P01":
            return ScriptedPrompts().P01(variables)
        if key == "P02":
            return ScriptedPrompts().P02(variables)
        if key == "P03":
            return ScriptedPrompts().P03(variables)
        if key == "P04":
            chain = variables["chain"]
            if chain[-1]["answer"] and chain[-1]["answer"].startswith("我们用了对照实验"):
                return outcome(
                    "P04",
                    {
                        "covered": [], "missing": [], "errors": [], "uncertain": [],
                        "evidence_ids": [], "action": "switch", "reason": "该考点已充分",
                        "next_question": None,
                    },
                )
            return outcome(
                "P04",
                {
                    "covered": [], "missing": [], "errors": [], "uncertain": [],
                    "evidence_ids": [],
                    "action": "followup", "reason": "追问", "next_question": "如何设置对照？",
                },
            )
        raise AssertionError(key)

    monkeypatch.setattr(prompts, "call", fake_call)
    headers = make_user(client, "alice")
    project_id = make_project(client, headers)
    upload_material(client, headers, project_id)
    client.post(f"/v1/projects/{project_id}/profile", headers=headers)
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
    client.post(f"/v1/projects/{project_id}/points", headers=headers)
    session_id = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]

    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert first["question_id"] == "Q001"
    answer_turn(client, headers, session_id, "Q001", "我们设置了对照实验。")
    step = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert step["action"] == "followup" and step["question"] == "如何设置对照？"
    answer_turn(client, headers, session_id, step["question_id"], "我们用了对照实验，其他条件相同。")
    switched = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert switched["action"] == "switch" and switched["chain_id"] == "C02"
    # 切换后 P03 的 asked 包含第一问（历史问题已问）
    p03_calls = [c for c in calls if c["key"] == "P03"]
    assert len(p03_calls) == 2
    assert p03_calls[1]["variables"]["asked"] == [first["question"]]
    # 标准模式追问上限 = 2 已传给 P04
    p04_calls = [c for c in calls if c["key"] == "P04"]
    assert all(c["variables"]["max_followups"] == 2 for c in p04_calls)
    # 新主问归属第二个考点
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    main_points = {t["point_id"] for t in turns if t["parent_id"] is None}
    assert len(main_points) == 2


def test_guardrails(client, monkeypatch):
    fake = ScriptedPrompts()
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    project_id = make_project(client, headers)
    upload_material(client, headers, project_id)

    session_id = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]
    # 未建档案/未确认/未分析考点 → 409
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).status_code == 409
    client.post(f"/v1/projects/{project_id}/profile", headers=headers)
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).status_code == 409
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).status_code == 409
    client.post(f"/v1/projects/{project_id}/points", headers=headers)
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    # 未提交回答 → 409
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).status_code == 409
    # 英语/综合素质/专业知识模块已实现（守卫移除），各自测试见 test_interview_*.py
    # 结束后的场次 → 409
    answer_turn(client, headers, session_id, first["question_id"], "我们做了消融实验。")
    client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)  # end
    client.post(f"/v1/sessions/{session_id}/complete", json={}, headers=headers)
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).status_code == 409


def test_model_failure_and_unknown_point_id(client, monkeypatch):
    headers = make_user(client, "alice")
    project_id = make_project(client, headers)
    upload_material(client, headers, project_id)

    # 模型失败 → 502（不落任何半成品）
    async def failing(key, variables, **kwargs):
        raise prompts.PromptError("模型调用失败", retried=True)

    monkeypatch.setattr(prompts, "call", failing)
    assert client.post(f"/v1/projects/{project_id}/profile", headers=headers).status_code == 502

    # P03 返回未知 point_id → 后端回落到选定考点
    async def fake_call(key, variables, **kwargs):
        if key == "P01":
            return ScriptedPrompts().P01(variables)
        if key == "P02":
            return ScriptedPrompts().P02(variables)
        if key == "P03":
            data = ScriptedPrompts().P03(variables).data.model_dump(mode="json")
            data["point_id"] = "garbage"
            return outcome("P03", data)
        raise AssertionError(key)

    monkeypatch.setattr(prompts, "call", fake_call)
    client.post(f"/v1/projects/{project_id}/profile", headers=headers)
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
    points = client.post(f"/v1/projects/{project_id}/points", headers=headers).json()["points"]
    session_id = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]
    step = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    assert turns[0]["point_id"] == points[0]["point_id"]  # 后端选定，不信任模型 ID


def test_followup_limit_enforced_by_backend(client, monkeypatch):
    async def fake_call(key, variables, **kwargs):
        if key == "P01":
            return ScriptedPrompts().P01(variables)
        if key == "P02":
            return ScriptedPrompts().P02(variables)
        if key == "P03":
            return ScriptedPrompts().P03(variables)
        if key == "P04":
            # 无视上限坚持返回 followup：后端必须强制切换或结束
            return outcome(
                "P04",
                {
                    "covered": [], "missing": [], "errors": [], "uncertain": [],
                    "evidence_ids": [],
                    "action": "followup", "reason": "违规追问",
                    "next_question": "不应出现的追问",
                },
            )
        raise AssertionError(key)

    monkeypatch.setattr(prompts, "call", fake_call)
    headers = make_user(client, "alice")
    project_id = make_project(client, headers)
    upload_material(client, headers, project_id)
    client.post(f"/v1/projects/{project_id}/profile", headers=headers)
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
    client.post(f"/v1/projects/{project_id}/points", headers=headers)
    session_id = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    # 标准模式上限 2：主问 + 2 次追问后仍返回 followup → 后端强制切到考点 2
    answer_turn(client, headers, session_id, first["question_id"], "回答一。")
    f1 = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    answer_turn(client, headers, session_id, f1["question_id"], "回答二。")
    f2 = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert f2["action"] == "followup"  # used=1 < 2，允许
    answer_turn(client, headers, session_id, f2["question_id"], "回答三。")
    forced = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert forced["action"] == "switch" and forced["chain_id"] == "C02"  # 达到上限被后端强制切换
    # 考点 2 也达到上限后 → 后端强制结束
    answer_turn(client, headers, session_id, forced["question_id"], "回答四。")
    g1 = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    answer_turn(client, headers, session_id, g1["question_id"], "回答五。")
    g2 = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    answer_turn(client, headers, session_id, g2["question_id"], "回答六。")
    final = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert final["action"] == "end"


def test_skip_flows_and_ownership(client, monkeypatch):
    fake = ScriptedPrompts()
    monkeypatch.setattr(prompts, "call", fake)
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    project_id = make_project(client, alice)
    upload_material(client, alice, project_id)

    # B 无权访问 A 的资源
    assert client.post(f"/v1/projects/{project_id}/profile", headers=bob).status_code == 404
    assert client.post(f"/v1/projects/{project_id}/points", headers=bob).status_code == 404

    client.post(f"/v1/projects/{project_id}/profile", headers=alice)
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=alice)
    client.post(f"/v1/projects/{project_id}/points", headers=alice)
    session_id = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=alice,
    ).json()["public_id"]
    assert client.post(f"/v1/sessions/{session_id}/next", json={}, headers=bob).status_code == 404

    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=alice).json()
    # 学生明确跳过 → P04 收到 skip=True，且后端禁止继续追问同一考点（无未用考点 → end）
    answer_turn(client, alice, session_id, first["question_id"], None, status="skipped")
    r = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=alice)
    assert r.status_code == 200
    skip_calls = [c for c in fake.calls if c["key"] == "P04"]
    assert skip_calls[-1]["variables"]["skip"] is True
    # 考点 2 存在 → 切换而非追问
    assert r.json()["action"] == "switch"
    # 未登录 401
    assert client.post(f"/v1/sessions/{session_id}/next", json={}).status_code == 401
