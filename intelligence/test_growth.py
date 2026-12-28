"""成长中心 P05～P10 测试：全链路、数据关系、隔离、异常与状态钳制。

Prompt 输出为脚本化测试替身（离线）；评分计算、落库、状态机、归属校验均为真实路径。
"""

import json

import pytest
from fastapi.testclient import TestClient

import app_config
import db as dbmod
import prompts
import server

MATERIAL_TEXT = (
    "项目背景：针对伪造语音检测模型的跨域泛化问题开展研究。\n"
    "研究目标：通过特征解耦提高检测模型的跨域泛化能力。\n"
    "本人职责：负责数据处理与实验训练。\n"
    "实验结果：跨域 EER 从 Baseline 的 25.18% 降到 RDL 的 23.52%。\n"
)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "growth.sqlite3"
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


def make_project(client, headers, name="语音伪造检测"):
    return client.post("/v1/projects", json={"name": name}, headers=headers).json()["public_id"]


def setup_project(client, headers):
    project_id = make_project(client, headers)
    client.post(
        f"/v1/projects/{project_id}/materials",
        data={
            "metadata": json.dumps(
                {"kind": "report", "filename": "实验报告.txt", "url": "https://example.org/r"}
            ),
            "text": MATERIAL_TEXT,
        },
        headers=headers,
    )
    return project_id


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
        "answer_status": "answered",
        "answer": answer,
        "revision": turn["revision"],
    }
    r = client.put(f"/v1/sessions/{session_id}/turns/{question_id}", json=body, headers=headers)
    assert r.status_code == 200, r.text


class ResearchFake:
    """科研闭环脚本：1 主问 + 1 追问 + 切换考点 1 主问 → 结束。"""

    def __init__(self):
        self.calls = []

    async def __call__(self, key, variables, **kwargs):
        self.calls.append({"key": key, "variables": variables})
        return getattr(self, key)(variables)

    def P01(self, variables):
        sid = variables["sources"][0]["source_id"]
        return outcome(
            "P01",
            {
                "projects": [
                    {
                        "project_id": "tmp", "name": "语音伪造检测",
                        "facts": [{"field": "本人职责", "value": "实验训练", "source_id": sid, "quote": "负责数据处理与实验训练"}],
                        "results": [],
                        "conflicts": [],
                        "confirm_questions": [],
                    }
                ]
            },
        )

    def P02(self, variables):
        return outcome(
            "P02",
            {
                "points": [
                    {"point_id": "t1", "dimension": "实验设计", "type": "能力待验证", "claim": "解耦提升泛化",
                     "source_ids": [], "reason": "缺对照", "intent": "实验归因", "priority": 3, "uncertainty": None},
                    {"point_id": "t2", "dimension": "结果分析", "type": "材料缺失", "claim": "EER 下降",
                     "source_ids": [], "reason": "缺解读", "intent": "指标解读", "priority": 2, "uncertainty": None},
                ]
            },
        )

    def P03(self, variables):
        if not (variables.get("asked") or []):
            question = "你怎样判断提升来自解耦模块？"
            dimension = "实验设计"
        else:
            question = "EER 下降 1.66 个百分点意味着什么？"
            dimension = "结果分析"
        return outcome(
            "P03",
            {
                "point_id": "t1", "dimension": dimension, "question": question,
                "intent": "考查归因", "source_ids": [], "criteria": ["说明对照"], "alternatives": [],
                "difficulty": 3,
            },
        )

    def P04(self, variables):
        p04_count = sum(1 for c in self.calls if c["key"] == "P04")
        if p04_count == 2:
            # 第一考点已有一轮追问 → 切换考点
            return outcome(
                "P04",
                {
                    "covered": [], "missing": [], "errors": [], "uncertain": [], "evidence_ids": [],
                    "action": "switch", "reason": "切换考点", "next_question": None,
                },
            )
        if p04_count >= 3:
            # 第二考点作答后 → 结束
            return outcome(
                "P04",
                {
                    "covered": ["已说明指标变化"], "missing": [], "errors": [], "uncertain": [],
                    "evidence_ids": [], "action": "end", "reason": "考点均已考查", "next_question": None,
                },
            )
        return outcome(
            "P04",
            {
                "covered": [], "missing": ["缺对照"], "errors": [], "uncertain": [], "evidence_ids": [],
                "action": "followup", "reason": "追问对照", "next_question": "你如何设置对照实验？",
            },
        )


def run_research_session(client, headers, project_id, monkeypatch, p04_end_at=None):
    """跑完一场科研面试（2 主问 + 1 追问），返回 session_id 与 turns。"""
    fake = ResearchFake()
    monkeypatch.setattr(prompts, "call", fake)
    client.post(f"/v1/projects/{project_id}/profile", headers=headers)
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
    client.post(f"/v1/projects/{project_id}/points", headers=headers)
    session_id = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id, "expected_questions": 2},
        headers=headers,
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    answer_turn(client, headers, session_id, first["question_id"], "跨域 EER 降了。")
    second = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert second["action"] == "followup"
    answer_turn(client, headers, session_id, second["question_id"], "我们设置了对照实验。")
    third = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert third["action"] == "switch"
    answer_turn(client, headers, session_id, third["question_id"], "EER 从 25.18% 降到 23.52%。")
    final = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers).json()
    assert final["action"] == "end"
    r = client.post(f"/v1/sessions/{session_id}/complete", json={}, headers=headers)
    assert r.status_code == 200
    return session_id, fake


class GrowthFake:
    """成长中心脚本：P05 按链给维度等级（C01=实验设计2，C02=结果分析3）。"""

    def __init__(self, p06_status="待确认", p06_weakness_id=None, p09_verdict=None,
                 p08_minutes=30, p10_action="assign_training"):
        self.calls = []
        self.p06_status = p06_status
        self.p06_weakness_id = p06_weakness_id
        self.p09_verdict = p09_verdict
        self.p08_minutes = p08_minutes
        self.p10_action = p10_action

    async def __call__(self, key, variables, **kwargs):
        self.calls.append({"key": key, "variables": variables})
        return getattr(self, key)(variables)

    def P05(self, variables):
        chains = {}
        for t in variables["chains"]:
            chains.setdefault(t["chain_id"], []).append(t)
        items = []
        for i, chain_id in enumerate(sorted(chains)):
            dimension = "实验设计" if i == 0 else "结果分析"
            level = 2 if i == 0 else 3
            items.append(
                {
                    "chain_id": chain_id, "dimension": dimension, "level": level,
                    "quotes": [{"question_id": chains[chain_id][-1]["question_id"],
                                "text": chains[chain_id][-1]["answer"][:20]}],
                    "met": [], "missing": ["缺依据"], "hint_used": False,
                    "reason": "部分正确", "null_reason": None,
                }
            )
        return outcome("P05", {"items": items, "unassessed": ["动机", "原理", "选型", "贡献与创新", "拓展"]})

    def P06(self, variables):
        issue = {
            "weakness_id": self.p06_weakness_id,
            "project_id": "x", "point_id": "x", "category": "实验设计",
            "status": self.p06_status, "question_ids": [],
            "quote": "跨域 EER 降了。", "reason": "只陈述结果", "priority": "高",
            "task": "设计对照实验", "pass_criteria": ["说明对照"],
        }
        return outcome("P06", {"issues": [issue], "clarified_points": []})

    def P07(self, variables):
        return outcome(
            "P07",
            {
                "baseline_only": True, "changes": [], "not_comparable": [], "next_step": "先补充对照实验说明",
            },
        )

    def P08(self, variables):
        weakness_id = variables["issues"][0]["weakness_id"]
        return outcome(
            "P08",
            {
                "tasks": [
                    {
                        "day": 1, "weakness_id": weakness_id, "module": "科研项目",
                        "minutes": self.p08_minutes, "action": "设计一组只改变解耦模块的对照实验",
                        "deliverable": "一张变量对照表", "resource_ids": [],
                        "pass_criteria": ["指出目标变量", "说明保持不变的条件"], "retest_method": "新题独立复测",
                    }
                ],
                "backlog": [],
            },
        )

    def P09(self, variables):
        if variables["phase"] == "generate":
            return outcome(
                "P09",
                {
                    "material_changes": [], "material_status": "尚未补充",
                    "test": {"question": "另一个项目同时更换了编码器并加入数据增强，准确率提高了。怎样单独检验数据增强的作用？",
                             "criteria": ["说明目标变量", "说明固定条件"], "equivalence": "难度相近，改变情境"},
                    "verdict": None, "quotes": [], "remaining": [], "next_action": "",
                },
            )
        return outcome(
            "P09",
            {
                "material_changes": [], "material_status": "尚未补充",
                "test": variables["test"], "verdict": self.p09_verdict,
                "quotes": [{"question_id": "V1", "text": variables["answer"][:30]}],
                "remaining": [], "next_action": "更新能力档案",
            },
        )

    def P10(self, variables):
        return outcome(
            "P10",
            {
                "next_action": self.p10_action,
                "weakness_id": variables["issues"][0]["weakness_id"],
                "task_id": None, "module": "科研项目", "material_status": "尚未补充",
                "user_message": "请先完成对照实验设计训练。",
                "required_deliverables": ["变量对照表"], "call_module": "P08",
                "ability_status_unchanged": True, "reason": "能力问题已确认，需要专项训练",
            },
        )


def test_full_chain_score_diagnose_tasks_retest_cycle_history(client, monkeypatch):
    """面试记录 → P05 评分 → P06 诊断 → P08 任务 → P09 复测 → P10 调度 → P07 历史查询。"""
    headers = make_user(client, "alice")
    project_id = setup_project(client, headers)
    client.put(
        "/v1/me/profile",
        json={"target": {"school": "测试大学"}, "interview_date": "2027-09-01", "daily_budget": 60},
        headers=headers,
    )

    session_id, research_fake = run_research_session(client, headers, project_id, monkeypatch)

    # P04 暂时判断已落库
    with dbmod.connect() as con:
        row = con.execute(
            "SELECT analysis FROM session_turns t JOIN sessions s ON s.id=t.session_id "
            "WHERE s.public_id=? AND t.analysis IS NOT NULL",
            (session_id,),
        ).fetchone()
        assert row and json.loads(row["analysis"])["action"] in ("followup", "switch", "end")

    fake = GrowthFake()
    monkeypatch.setattr(prompts, "call", fake)

    # P05 + P06 + P07：生成报告
    r = client.post(f"/v1/sessions/{session_id}/report", headers=headers)
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["status"] == "ready"
    assert report["score"] == 60.7 and abs(report["coverage"] - 0.35) < 1e-9  # 文档示例公式
    assert len(report["items"]) == 2
    assert report["history"]["baseline_only"] is True
    assert len(report["weaknesses"]) == 1
    weakness_id = report["weaknesses"][0]["weakness_id"]
    assert weakness_id.startswith("W")
    # P05 调用收到 P04 分析
    p05_call = next(c for c in fake.calls if c["key"] == "P05")
    assert any(t.get("analysis") for t in p05_call["variables"]["chains"])
    # GET 报告快照一致
    saved = client.get(f"/v1/sessions/{session_id}/report", headers=headers).json()
    assert saved["score"] == 60.7 and saved["weaknesses"][0]["weakness_id"] == weakness_id

    # P08：训练任务关联薄弱点
    r = client.post("/v1/training/tasks", json={"project_id": project_id}, headers=headers)
    assert r.status_code == 200, r.text
    task = r.json()["tasks"][0]
    assert task["weakness_id"] == weakness_id and task["minutes"] == 30
    task_id = task["task_id"]
    with dbmod.connect() as con:
        row = con.execute(
            "SELECT t.*, w.public_id AS weakness_public_id FROM training_tasks t "
            "JOIN weaknesses w ON w.id=t.weakness_id WHERE t.public_id=?", (task_id,)
        ).fetchone()
        assert row["weakness_public_id"] == weakness_id

    # P09：generate 冻结标准 → evaluate 独立达标 → 薄弱点已改善
    r = client.post(f"/v1/training/tasks/{task_id}/retests", json={"phase": "generate"}, headers=headers)
    assert r.status_code == 201, r.text
    retest = r.json()
    assert retest["verdict"] is None and retest["phase"] == "generate"
    # 重复 generate 返回已冻结题目
    r2 = client.post(f"/v1/training/tasks/{task_id}/retests", json={"phase": "generate"}, headers=headers)
    assert r2.status_code == 200 and r2.json()["retest_id"] == retest["retest_id"]
    with dbmod.connect() as con:
        frozen = con.execute(
            "SELECT criteria FROM retests WHERE public_id=?", (retest["retest_id"],)
        ).fetchone()
        assert "说明目标变量" in frozen["criteria"]
    fake.p09_verdict = "独立达标"
    r = client.post(
        f"/v1/training/tasks/{task_id}/retests",
        json={"phase": "evaluate", "answer": "使用同一编码器，固定数据划分与训练预算，只改变是否启用数据增强。", "hint_used": False},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    evaluated = r.json()
    assert evaluated["verdict"] == "独立达标" and evaluated["weakness_status"] == "已改善"
    # P09 evaluate 收到冻结标准与新旧材料
    p09_eval = next(
        c for c in fake.calls if c["key"] == "P09" and c["variables"]["phase"] == "evaluate"
    )
    assert p09_eval["variables"]["test"]["criteria"] == ["说明目标变量", "说明固定条件"]
    assert p09_eval["variables"]["test"]["question"].startswith("另一个项目")

    # P10：已改善项不再进入循环（本场只有 1 个薄弱点 → 409）
    r = client.post("/v1/growth/cycle", json={"project_id": project_id}, headers=headers)
    assert r.status_code == 409

    # P07 历史查询：评分/薄弱点/任务/复测齐全
    history = client.get(f"/v1/growth/history?project_id={project_id}", headers=headers).json()
    assert len(history["sessions"]) == 1 and history["sessions"][0]["score"] == 60.7
    assert history["weaknesses"][0]["weakness_id"] == weakness_id
    assert history["tasks"][0]["task_id"] == task_id
    assert history["retests"][0]["verdict"] == "独立达标"


def test_p10_cycle_suggestion_stored(client, monkeypatch):
    headers = make_user(client, "alice")
    project_id = setup_project(client, headers)
    session_id, _ = run_research_session(client, headers, project_id, monkeypatch)
    fake = GrowthFake(p10_action="supplement_material")
    monkeypatch.setattr(prompts, "call", fake)
    client.post(f"/v1/sessions/{session_id}/report", headers=headers)
    r = client.post("/v1/growth/cycle", json={"project_id": project_id}, headers=headers)
    assert r.status_code == 200, r.text
    cycle = r.json()["cycle"]
    assert cycle[0]["next_action"] == "supplement_material"
    assert "对照实验" in cycle[0]["user_message"]
    with dbmod.connect() as con:
        weakness = con.execute(
            "SELECT next_action FROM weaknesses WHERE project_id="
            "(SELECT id FROM projects WHERE public_id=?)",
            (project_id,),
        ).fetchone()
        assert weakness["next_action"] == "supplement_material"


def test_report_regeneration_upserts_without_duplicates(client, monkeypatch):
    headers = make_user(client, "alice")
    project_id = setup_project(client, headers)
    session_id, _ = run_research_session(client, headers, project_id, monkeypatch)
    fake = GrowthFake()
    monkeypatch.setattr(prompts, "call", fake)
    assert client.post(f"/v1/sessions/{session_id}/report", headers=headers).status_code == 200
    assert client.post(f"/v1/sessions/{session_id}/report", headers=headers).status_code == 200
    with dbmod.connect() as con:
        sid = con.execute(
            "SELECT id FROM sessions WHERE public_id=?", (session_id,)
        ).fetchone()["id"]
        assert con.execute("SELECT count(*) FROM scores WHERE session_id=?", (sid,)).fetchone()[0] == 2
        pid = con.execute(
            "SELECT project_id FROM sessions WHERE id=?", (sid,)
        ).fetchone()["project_id"]
        assert con.execute("SELECT count(*) FROM weaknesses WHERE project_id=?", (pid,)).fetchone()[0] == 1


def test_p06_clamps_improved_status(client, monkeypatch):
    headers = make_user(client, "alice")
    project_id = setup_project(client, headers)
    session_id, _ = run_research_session(client, headers, project_id, monkeypatch)
    fake = GrowthFake(p06_status="已改善")  # 模型违规宣布改善
    monkeypatch.setattr(prompts, "call", fake)
    report = client.post(f"/v1/sessions/{session_id}/report", headers=headers).json()
    # 后端钳制：P06 不得凭本次训练宣布"已改善"
    assert report["weaknesses"][0]["status"] == "待复测"


def test_report_needs_review_and_guards(client, monkeypatch):
    headers = make_user(client, "alice")
    project_id = setup_project(client, headers)
    session_id, _ = run_research_session(client, headers, project_id, monkeypatch)

    # 未完成的场次不能生成报告
    other = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]
    assert client.post(f"/v1/sessions/{other}/report", headers=headers).status_code == 409
    # 未生成报告时 GET → 404
    assert client.get(f"/v1/sessions/{session_id}/report", headers=headers).status_code == 404

    # P06 失败 → 502 + report_status=needs_review（P05 已落库）
    async def p06_fails(key, variables, **kwargs):
        if key == "P05":
            return GrowthFake().P05(variables)
        if key == "P06":
            raise prompts.PromptError("模型调用失败", retried=True)
        raise AssertionError(key)

    monkeypatch.setattr(prompts, "call", p06_fails)
    r = client.post(f"/v1/sessions/{session_id}/report", headers=headers)
    assert r.status_code == 502 and "评分已生成" in r.json()["detail"]
    with dbmod.connect() as con:
        row = con.execute(
            "SELECT report_status FROM sessions WHERE public_id=?", (session_id,)
        ).fetchone()
        assert row["report_status"] == "needs_review"
        sid = con.execute("SELECT id FROM sessions WHERE public_id=?", (session_id,)).fetchone()["id"]
        assert con.execute("SELECT count(*) FROM scores WHERE session_id=?", (sid,)).fetchone()[0] == 2


def test_training_guards_and_budget_validation(client, monkeypatch):
    headers = make_user(client, "alice")
    project_id = setup_project(client, headers)
    session_id, _ = run_research_session(client, headers, project_id, monkeypatch)
    fake = GrowthFake()
    monkeypatch.setattr(prompts, "call", fake)
    client.post(f"/v1/sessions/{session_id}/report", headers=headers)
    # 未设置每日预算 → 422
    assert client.post(
        "/v1/training/tasks", json={"project_id": project_id}, headers=headers
    ).status_code == 422
    client.put("/v1/me/profile", json={"daily_budget": 60}, headers=headers)
    # 预算超限 → 502
    fake.p08_minutes = 90
    r = client.post("/v1/training/tasks", json={"project_id": project_id}, headers=headers)
    assert r.status_code == 502 and "超过预算" in r.json()["detail"]
    # 正常生成后重复生成不重复累积（todo 被替换）
    fake.p08_minutes = 30
    assert client.post(
        "/v1/training/tasks", json={"project_id": project_id}, headers=headers
    ).status_code == 200
    assert client.post(
        "/v1/training/tasks", json={"project_id": project_id}, headers=headers
    ).status_code == 200
    tasks = client.get("/v1/training/tasks", headers=headers).json()
    assert len([t for t in tasks if t["status"] == "todo"]) == 1
    # 标记完成 → 保留历史
    task_id = tasks[0]["task_id"]
    r = client.put(f"/v1/training/tasks/{task_id}", json={"status": "done"}, headers=headers)
    assert r.status_code == 200 and r.json()["completed_at"]
    assert client.post(
        "/v1/training/tasks", json={"project_id": project_id}, headers=headers
    ).status_code == 200
    tasks = client.get("/v1/training/tasks", headers=headers).json()
    assert len([t for t in tasks if t["status"] == "done"]) == 1
    assert len([t for t in tasks if t["status"] == "todo"]) == 1


def test_retest_guards_and_status_transitions(client, monkeypatch):
    headers = make_user(client, "alice")
    project_id = setup_project(client, headers)
    session_id, _ = run_research_session(client, headers, project_id, monkeypatch)
    fake = GrowthFake()
    monkeypatch.setattr(prompts, "call", fake)
    client.post(f"/v1/sessions/{session_id}/report", headers=headers)
    client.put("/v1/me/profile", json={"daily_budget": 60}, headers=headers)
    task_id = client.post(
        "/v1/training/tasks", json={"project_id": project_id}, headers=headers
    ).json()["tasks"][0]["task_id"]
    # 未生成复测题就 evaluate → 409
    assert client.post(
        f"/v1/training/tasks/{task_id}/retests",
        json={"phase": "evaluate", "answer": "答案"},
        headers=headers,
    ).status_code == 409
    # 未达标 → 薄弱点回到待复测
    fake.p09_verdict = "未达标"
    client.post(f"/v1/training/tasks/{task_id}/retests", json={"phase": "generate"}, headers=headers)
    r = client.post(
        f"/v1/training/tasks/{task_id}/retests",
        json={"phase": "evaluate", "answer": "答得不好。"},
        headers=headers,
    )
    assert r.json()["weakness_status"] == "待复测"
    # 同一任务已完成复测 → 再次 evaluate 409
    assert client.post(
        f"/v1/training/tasks/{task_id}/retests",
        json={"phase": "evaluate", "answer": "再答一次"},
        headers=headers,
    ).status_code == 409
    # 提示后作答不达标 → 仍待复测
    fake.p09_verdict = "待核验"
    task2 = client.post(
        "/v1/training/tasks", json={"project_id": project_id}, headers=headers
    ).json()["tasks"][0]["task_id"]
    client.post(f"/v1/training/tasks/{task2}/retests", json={"phase": "generate"}, headers=headers)
    r = client.post(
        f"/v1/training/tasks/{task2}/retests",
        json={"phase": "evaluate", "answer": "提示后的回答", "hint_used": True},
        headers=headers,
    )
    assert r.json()["weakness_status"] == "待复测"


def test_generate_phase_verdict_must_be_null(client, monkeypatch):
    headers = make_user(client, "alice")
    project_id = setup_project(client, headers)
    session_id, _ = run_research_session(client, headers, project_id, monkeypatch)
    fake = GrowthFake()
    monkeypatch.setattr(prompts, "call", fake)
    client.post(f"/v1/sessions/{session_id}/report", headers=headers)
    client.put("/v1/me/profile", json={"daily_budget": 60}, headers=headers)
    task_id = client.post(
        "/v1/training/tasks", json={"project_id": project_id}, headers=headers
    ).json()["tasks"][0]["task_id"]

    async def illegal_generate(key, variables, **kwargs):
        if key == "P09" and variables["phase"] == "generate":
            payload = GrowthFake().P09(variables).data.model_dump(mode="json")
            payload["verdict"] = "独立达标"  # 违规
            return outcome("P09", payload)
        return await GrowthFake()(key, variables, **kwargs)

    monkeypatch.setattr(prompts, "call", illegal_generate)
    r = client.post(f"/v1/training/tasks/{task_id}/retests", json={"phase": "generate"}, headers=headers)
    assert r.status_code == 502 and "null" in r.json()["detail"]


def test_isolation_across_users(client, monkeypatch):
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    project_id = setup_project(client, alice)
    session_id, _ = run_research_session(client, alice, project_id, monkeypatch)
    fake = GrowthFake()
    monkeypatch.setattr(prompts, "call", fake)
    client.post(f"/v1/sessions/{session_id}/report", headers=alice)
    # B 不能看/生成 A 的报告、任务、复测、历史
    assert client.get(f"/v1/sessions/{session_id}/report", headers=bob).status_code == 404
    assert client.post(f"/v1/sessions/{session_id}/report", headers=bob).status_code == 404
    assert client.get("/v1/growth/history", headers=bob).json()["sessions"] == []
    assert client.get(f"/v1/growth/history?project_id={project_id}", headers=bob).status_code == 404
    assert client.get("/v1/training/tasks", headers=bob).json() == []
    # 未登录 401
    assert client.get("/v1/growth/history").status_code == 401
    assert client.get(f"/v1/sessions/{session_id}/report").status_code == 401
