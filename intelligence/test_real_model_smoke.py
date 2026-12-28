"""真实 LLM 冒烟测试：验证 P01～P04（科研）、P05～P10（成长）、P15～P19（专业知识）与真实模型的兼容性。

运行条件（两个都满足才执行，避免意外消耗 API 额度）：
1. 已配置模型（页面「模型设置」或环境变量 PREPMATE_MODEL_URL/BASE_URL）；
2. 显式设置环境变量 PREPMATE_RUN_SMOKE=1。

不满足条件时本文件全部跳过；脚本化测试（test_prompts/test_research_loop 等）不等同于本测试。
若真实模型输出与 Prompt 结构不兼容，测试失败并给出校验错误，据此修复。
"""

import json
import os

import pytest
from fastapi.testclient import TestClient

import app_config
import llm
import server

pytestmark = pytest.mark.skipif(
    not llm.configured() or os.getenv("PREPMATE_RUN_SMOKE") != "1",
    reason="真实模型冒烟测试需配置模型并设置 PREPMATE_RUN_SMOKE=1",
)

MATERIAL_TEXT = (
    "项目背景：针对伪造语音检测模型的跨域泛化问题开展研究。\n"
    "研究目标：通过特征解耦提高检测模型的跨域泛化能力。\n"
    "技术路线：使用域对抗训练与重构学习（RDL）对特征进行解耦。\n"
    "本人职责：负责数据处理与实验训练，实现 RDL 损失函数。\n"
    "数据集：ASVspoof 2019 与自采数据集。\n"
    "对照组：Baseline（未加解耦）。\n"
    "评价指标：EER 与 t-DCF。\n"
    "实验结果：跨域 EER 从 Baseline 的 25.18% 降到 RDL 的 23.52%。\n"
    "局限：未做消融实验。\n"
)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "smoke.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    with TestClient(server.app) as c:
        yield c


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


def test_real_model_p01_to_p04_loop(client):
    """真实模型跑通 P01→P02→P03→P04 一轮问答。"""
    client.post("/v1/auth/register", json={"username": "smoker", "password": "password123"})
    token = client.post(
        "/v1/auth/login", json={"username": "smoker", "password": "password123"}
    ).json()["token"]
    headers = {"Authorization": "Bearer " + token}

    project_id = client.post(
        "/v1/projects", json={"name": "语音伪造检测"}, headers=headers
    ).json()["public_id"]
    client.post(
        f"/v1/projects/{project_id}/materials",
        data={
            "metadata": json.dumps(
                {"kind": "report", "filename": "实验报告.txt", "url": "https://example.org/report"}
            ),
            "text": MATERIAL_TEXT,
        },
        headers=headers,
    )

    # P01 真实调用：档案结构必须通过校验
    profile = client.post(f"/v1/projects/{project_id}/profile", headers=headers)
    assert profile.status_code == 200, profile.text
    assert profile.json()["profile"]["projects"], "P01 未产出项目档案"

    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)

    # P02 真实调用：产出合法维度与类型的考点
    points = client.post(f"/v1/projects/{project_id}/points", headers=headers)
    assert points.status_code == 200, points.text
    assert points.json()["points"], "P02 未产出追问点"

    # P03 真实调用：首问
    session_id = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["question"].strip(), "P03 未产出问题"

    # P04 真实调用：回答后决策动作合法
    answer_turn(client, headers, session_id, first.json()["question_id"], "跨域 EER 降低了 1.66 个百分点。")
    step = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert step.status_code == 200, step.text
    body = step.json()
    assert body["action"] in ("followup", "switch", "end")
    if body["action"] == "followup":
        assert body["question"].strip(), "followup 动作缺少下一问"

    # 完整问答已落库（P04 允许合法追问：追问会新建待回答的 turn，断言已回答 turn 的判断已落库）
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    answered = [t for t in turns if t["answer_status"] == "answered"]
    assert answered, "应存在已作答 turn"
    assert answered[-1]["analysis"], "P04 判断应落库"


def _make_headers(client, name="smoker"):
    client.post("/v1/auth/register", json={"username": name, "password": "password123"})
    token = client.post(
        "/v1/auth/login", json={"username": name, "password": "password123"}
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def _setup_research_session(client, headers):
    """真实 P01→P02 建档，返回 (project_id, session_id, first_question)。"""
    project_id = client.post(
        "/v1/projects", json={"name": "语音伪造检测"}, headers=headers
    ).json()["public_id"]
    client.post(
        f"/v1/projects/{project_id}/materials",
        data={
            "metadata": json.dumps(
                {"kind": "report", "filename": "实验报告.txt", "url": "https://example.org/report"}
            ),
            "text": MATERIAL_TEXT,
        },
        headers=headers,
    )
    profile = client.post(f"/v1/projects/{project_id}/profile", headers=headers)
    assert profile.status_code == 200, profile.text
    assert profile.json()["profile"]["projects"], "P01 未产出项目档案"
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
    points = client.post(f"/v1/projects/{project_id}/points", headers=headers)
    assert points.status_code == 200, points.text
    assert points.json()["points"], "P02 未产出追问点"
    session_id = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id, "expected_questions": 1},
        headers=headers,
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert first.status_code == 200, first.text
    return project_id, session_id, first.json()


def test_real_model_p01_to_p04_loop(client):
    """真实模型跑通 P01→P02→P03→P04 一轮问答。"""
    headers = _make_headers(client)
    project_id, session_id, first = _setup_research_session(client, headers)
    assert first["question"].strip(), "P03 未产出问题"

    # P04 真实调用：回答后决策动作合法
    answer_turn(client, headers, session_id, first["question_id"], "跨域 EER 降低了 1.66 个百分点。")
    step = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert step.status_code == 200, step.text
    body = step.json()
    assert body["action"] in ("followup", "switch", "end")
    if body["action"] == "followup":
        assert body["question"].strip(), "followup 动作缺少下一问"

    # 完整问答已落库（P04 允许合法追问：追问会新建待回答的 turn，断言已回答 turn 的判断已落库）
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    answered = [t for t in turns if t["answer_status"] == "answered"]
    assert answered, "应存在已作答 turn"
    assert answered[-1]["analysis"], "P04 判断应落库"


def test_real_model_growth_chain_p05_to_p10(client):
    """真实模型：P05 评分 → P06 诊断 → P07 历史 → P08 任务 → P09 复测 → P10 调度。"""
    headers = _make_headers(client, "grower")
    client.put(
        "/v1/me/profile",
        json={"target": {"major": "人工智能"}, "interview_date": "2027-09-01", "daily_budget": 60},
        headers=headers,
    )
    project_id, session_id, first = _setup_research_session(client, headers)
    # 答到 P04 决定结束为止（最多 4 轮追问，防止模型无限追问）
    current_qid = first["question_id"]
    answers = ["跨域 EER 降低了 1.66 个百分点。", "我们设置了没有解耦模块的对照实验。", "其余条件保持一致。", "结论限于该数据集。"]
    for i in range(4):
        answer_turn(client, headers, session_id, current_qid, answers[i])
        step = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
        assert step.status_code == 200, step.text
        body = step.json()
        if body["action"] == "followup":
            current_qid = body["question_id"]
            continue
        assert body["action"] in ("switch", "end")
        if body["action"] == "switch":
            answer_turn(client, headers, session_id, body["question_id"], "EER 从 25.18% 降到 23.52%。")
            final = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
            assert final.status_code == 200, final.text
            fbody = final.json()
            assert fbody["action"] in ("followup", "switch", "end")
            if fbody["action"] != "end":
                # P04 可合法追问/切换并产生待作答问题；答完该题再结束，保证 complete 无 pending
                answer_turn(client, headers, session_id, fbody["question_id"], "EER 从 25.18% 降到 23.52%。")
        break
    r = client.post(f"/v1/sessions/{session_id}/complete", json={"end_reason": "冒烟测试"}, headers=headers)
    assert r.status_code == 200, r.text

    # P05+P06+P07：报告生成（真实模型评分/诊断/历史）
    report = client.post(f"/v1/sessions/{session_id}/report", headers=headers)
    assert report.status_code == 200, report.text
    data = report.json()
    assert data["status"] == "ready"
    assert data["score"] is None or 0 <= data["score"] <= 100, "分数应合法或为 null"
    assert 0 <= data["coverage"] <= 1
    assert data["prompt_versions"]["P05"] == "v1"

    # P08：训练任务（需有未改善的薄弱点）
    tasks = client.post("/v1/training/tasks", json={"project_id": project_id}, headers=headers)
    assert tasks.status_code == 200, tasks.text
    task_list = tasks.json()["tasks"]
    assert task_list, "P08 未产出训练任务"
    task_id = task_list[0]["task_id"]

    # P09：generate（verdict 必须 null）→ evaluate（判定合法）
    retest = client.post(f"/v1/training/tasks/{task_id}/retests", json={"phase": "generate"}, headers=headers)
    assert retest.status_code in (200, 201), retest.text
    assert retest.json()["verdict"] is None, "generate 阶段 verdict 必须为 null"
    evaluated = client.post(
        f"/v1/training/tasks/{task_id}/retests",
        json={"phase": "evaluate", "answer": "使用同一编码器，固定数据划分与训练预算，只改变是否加入数据增强，用相同评测方式比较。", "hint_used": False},
        headers=headers,
    )
    assert evaluated.status_code == 200, evaluated.text
    assert evaluated.json()["verdict"] in ("独立达标", "部分达标", "未达标", "待核验", None)

    # P10：训练闭环调度（对未改善薄弱点给出建议）
    cycle = client.post("/v1/growth/cycle", json={"project_id": project_id}, headers=headers)
    assert cycle.status_code in (200, 409), cycle.text  # 无待处理项时 409 属合法


def test_real_model_knowledge_chain_p15_to_p19(client):
    """真实模型：P15 出题 → P16 分析 → P19 历史关联 → P17/P18 策略（标准+压力各一轮）。"""
    headers = _make_headers(client, "knower")
    # 标准模式
    s = client.post(
        "/v1/sessions", json={"module": "专业知识", "mode": "标准"}, headers=headers
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["question"].strip(), "P15 未产出问题"
    assert first.json()["estimated_time"] is None or first.json()["estimated_time"] >= 1
    answer_turn(client, headers, s, first.json()["question_id"], "自注意力通过查询、键和值计算注意力权重。")
    step = client.post(f"/v1/sessions/{s}/next", json={}, headers=headers)
    assert step.status_code == 200, step.text
    body = step.json()
    assert body["action"] in ("followup", "switch", "end")
    turns = client.get(f"/v1/sessions/{s}/turns", headers=headers).json()
    assert turns[0]["analysis"], "P16/P19 判断应落库"
    analysis = json.loads(turns[0]["analysis"])
    assert analysis["quality"] in ("充分", "部分", "不足", "错误")
    assert "history_findings" in analysis
    # 压力模式：P18 策略
    sp = client.post(
        "/v1/sessions", json={"module": "专业知识", "mode": "压力"}, headers=headers
    ).json()["public_id"]
    first_p = client.post(f"/v1/sessions/{sp}/next", json={}, headers=headers).json()
    answer_turn(client, headers, sp, first_p["question_id"], "这个方法的效果更好。")
    step_p = client.post(f"/v1/sessions/{sp}/next", json={}, headers=headers)
    assert step_p.status_code == 200, step_p.text
    assert step_p.json()["action"] in ("followup", "switch", "end")
