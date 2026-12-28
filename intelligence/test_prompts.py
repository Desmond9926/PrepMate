"""Prompt 注册表测试：注册完整性、原文保留、输出模型与文档示例一致、调用管道重试。"""

import asyncio

import pytest

import llm
import prompts
from prompts import PromptError


def test_registry_complete_and_status():
    ready = [s.key for s in prompts._REGISTRY.values() if s.ready()]
    pending = [s.key for s in prompts._REGISTRY.values() if not s.ready()]
    assert sorted(ready) == sorted([f"P{i:02d}" for i in range(1, 21)])
    assert pending == []


@pytest.mark.parametrize("key", [f"P{i:02d}" for i in range(1, 21)])
def test_ready_prompts_have_original_body_and_schema(key):
    spec = prompts.get(key)
    assert spec.ready() and spec.version == "v1"
    assert spec.system.strip() and spec.user_template.strip()
    assert spec.input_model is not None and spec.output_model is not None
    assert "{{" in spec.user_template  # 输入变量模板保留


def test_original_phrases_preserved():
    # 公共指令与各 Prompt 原文的关键约束逐字保留
    assert "不得虚构实验、个人贡献、导师偏好" in prompts.common.SYSTEM
    assert "循环训练协调助手" in prompts.get("P10").system
    assert "人工智能专业英语面试官" in prompts.get("P11").system
    assert "研究生综合素质面试官" in prompts.get("P13").system
    assert "真正的状态更新、ID 分配和接口调用由后端完成" in prompts.get("P10").system
    assert "不以材料缺失判定学生不会" in prompts.get("P05").system
    assert "材料缺失单独生成材料任务，不下个人能力结论" in prompts.get("P06").system


def test_output_models_accept_document_examples():
    # 文档示例输出必须能通过各自输出模型（逐字保留输出结构）
    prompts.get("P04").output_model.model_validate(
        {
            "covered": ["说明了现象"],
            "missing": ["尚未说明归因"],
            "errors": [],
            "uncertain": [],
            "evidence_ids": [],
            "action": "followup",
            "reason": "只陈述了结果",
            "next_question": "如何分辨是哪项改动起作用？",
        }
    )
    prompts.get("P05").output_model.model_validate(
        {
            "items": [
                {
                    "chain_id": "C01",
                    "dimension": "实验设计",
                    "level": 1,
                    "quotes": [{"question_id": "Q02", "text": "两个模型的结果比一下就行。"}],
                    "met": [],
                    "missing": ["未说明如何隔离目标变量"],
                    "hint_used": False,
                    "reason": "经澄清后仍未说明区分方法。",
                    "null_reason": None,
                }
            ],
            "unassessed": ["动机", "原理", "选型", "结果分析", "贡献与创新", "拓展"],
        }
    )
    prompts.get("P10").output_model.model_validate(
        {
            "next_action": "supplement_material",
            "weakness_id": "W001",
            "task_id": None,
            "module": "科研项目",
            "material_status": "尚未补充",
            "user_message": "目前缺少能够证明实验变量受到控制的对照实验设计，请补充实验方案或相关记录。",
            "required_deliverables": ["对照实验设计表", "固定变量与变化变量说明"],
            "call_module": "P08",
            "ability_status_unchanged": True,
            "reason": "当前问题涉及证据缺失，尚不能认定为能力改善。",
        }
    )
    prompts.get("P11").output_model.model_validate(
        {
            "module": "英语面试",
            "point_key": "research_project_description",
            "dimension": "内容",
            "question": "Could you briefly introduce your research project and explain your main contribution to it?",
            "intent": "考查学生能否用英语准确介绍科研项目及个人贡献。",
            "source_ids": [],
            "criteria": ["说明研究目标", "介绍主要研究方法", "明确本人负责的工作", "表达清晰且内容连贯"],
            "alternatives": ["允许使用合理的不同项目介绍结构"],
            "difficulty": 2,
            "support_zh": "请介绍你的科研项目，并说明自己在项目中的主要贡献。",
        }
    )
    prompts.get("P12").output_model.model_validate(
        {
            "covered": ["明确说明了研究项目的目标"],
            "missing": ["没有具体解释本人采用的研究方法"],
            "errors": [],
            "uncertain": [],
            "evidence_ids": [],
            "language_feedback": {
                "grammar": [],
                "vocabulary": [],
                "terminology": [],
                "fluency": None,
                "pronunciation": None,
            },
            "suggested_revision": "可在此提供保留原意的表达优化版本。",
            "action": "followup",
            "reason": "学生介绍了研究目标，但没有说明具体研究方法。",
            "next_question": "What specific method did you use in your research, and why did you choose it?",
        }
    )
    prompts.get("P13").output_model.model_validate(
        {
            "module": "综合素质",
            "point_key": "teamwork",
            "dimension": "团队协作与角色认知",
            "question_type": "behavioral",
            "question": "请结合一次真实的小组项目经历，谈谈你在团队出现意见分歧时承担了什么角色，以及你具体采取了哪些行动。",
            "intent": "考查学生的沟通、协作和冲突处理能力。",
            "source_ids": [],
            "criteria": ["说明具体的团队情境", "明确个人承担的任务", "说明实际采取的行动", "解释行动背后的原因", "能够总结经验或反思不足"],
            "alternatives": ["接受不同的合理沟通方式和团队协作方案"],
            "difficulty": 3,
        }
    )
    prompts.get("P14").output_model.model_validate(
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
        }
    )


def test_pending_prompts_cannot_be_called():
    with pytest.raises(PromptError):
        asyncio.run(prompts.call("P15", {}))


def test_missing_variable_raises():
    with pytest.raises(PromptError):
        asyncio.run(prompts.call("P01", {}))  # 缺少 sources/confirmed_facts/old_profile


class FakeAsync:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def __call__(self, messages, timeout=None):
        self.calls.append(messages)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_call_pipeline_success(monkeypatch):
    fake = FakeAsync(
        [
            {
                "covered": ["已说明现象"],
                "missing": [],
                "errors": [],
                "uncertain": [],
                "evidence_ids": [],
                "action": "switch",
                "reason": "已解释清楚",
                "next_question": None,
            }
        ]
    )
    monkeypatch.setattr(llm, "json_async", fake)
    outcome = asyncio.run(
        prompts.call(
            "P04",
            {
                "point": {"point_id": "K01"},
                "chain": [],
                "sources": [],
                "used": 1,
                "max_followups": 2,
                "seconds_left": 300,
                "mode": "标准",
                "skip": False,
                "pressure_event": None,
            },
        )
    )
    assert outcome.version == "v1" and outcome.retried is False
    assert outcome.data.action == "switch"
    assert len(fake.calls) == 1


def test_call_pipeline_retries_once_then_succeeds(monkeypatch):
    fake = FakeAsync(
        [
            {"action": "invalid_action", "reason": ""},  # 首次输出校验失败
            {
                "covered": [],
                "missing": [],
                "errors": [],
                "uncertain": [],
                "evidence_ids": [],
                "action": "end",
                "reason": "时间耗尽",
                "next_question": None,
            },
        ]
    )
    monkeypatch.setattr(llm, "json_async", fake)
    outcome = asyncio.run(
        prompts.call(
            "P04",
            {
                "point": {},
                "chain": [],
                "sources": [],
                "used": 0,
                "max_followups": 2,
                "seconds_left": 0,
                "mode": "标准",
                "skip": False,
                "pressure_event": None,
            },
        )
    )
    assert outcome.retried is True and outcome.data.action == "end"
    assert len(fake.calls) == 2
    # 重试消息携带纠错说明
    assert "结构校验" in fake.calls[1][-1]["content"]


def test_call_pipeline_gives_up_after_retry(monkeypatch):
    fake = FakeAsync(
        [
            {"action": "invalid_action", "reason": ""},
            {"action": "still_invalid", "reason": ""},
        ]
    )
    monkeypatch.setattr(llm, "json_async", fake)
    with pytest.raises(PromptError) as err:
        asyncio.run(
            prompts.call(
                "P04",
                {
                    "point": {},
                    "chain": [],
                    "sources": [],
                    "used": 0,
                    "max_followups": 2,
                    "seconds_left": 0,
                    "mode": "标准",
                    "skip": False,
                "pressure_event": None,
                },
            )
        )
    assert err.value.retried is True and "人工核对" in str(err.value)


def test_call_pipeline_model_error(monkeypatch):
    async def fail(messages, timeout=None):
        raise llm.ModelError("model request failed")

    monkeypatch.setattr(llm, "json_async", fail)
    with pytest.raises(PromptError):
        asyncio.run(
            prompts.call(
                "P04",
                {
                    "point": {},
                    "chain": [],
                    "sources": [],
                    "used": 0,
                    "max_followups": 2,
                    "seconds_left": 0,
                    "mode": "标准",
                    "skip": False,
                "pressure_event": None,
                },
            )
        )


def test_listing_returns_all_specs():
    items = prompts.listing()
    assert len(items) == 20
    assert all(i["status"] == "ready" and i["version"] == "v1" for i in items)


def test_knowledge_and_strategy_prompts_follow_task_book():
    # P15～P19 依据《02（2）(1).docx》任务书第八节实现：关键规则逐字保留
    assert "不直接给出参考答案" in prompts.get("P15").system
    assert "正确性、完整性、逻辑性、专业深度、证据充分性、表达清晰度" in prompts.get("P16").system
    assert "不主动泄露参考答案" in prompts.get("P17").system
    assert "pressure_event 由后端按低概率随机调度" in prompts.get("P18").system
    assert "不能仅凭语义相似就认定矛盾" in prompts.get("P19").system
    prompts.get("P15").output_model.model_validate(
        {
            "point_id": "k1", "dimension": "原理",
            "question": "Transformer 的自注意力机制如何工作？",
            "intent": "考查原理", "source_ids": [],
            "expected_knowledge": "Q/K/V 与缩放点积", "estimated_time": 3, "difficulty": 2,
        }
    )
    prompts.get("P16").output_model.model_validate(
        {"quality": "部分", "covered": ["说明了定义"], "errors": [], "weak_points": ["未说明复杂度"], "followup_direction": "追问复杂度"}
    )
    prompts.get("P17").output_model.model_validate(
        {"action": "followup", "next_question": "复杂度是多少？", "reason": "缺关键依据", "end_reason": None}
    )
    prompts.get("P18").output_model.model_validate(
        {"action": "followup", "next_question": "你的依据是什么？", "reason": "质疑结论", "challenge_reason": "只给了结论", "end_reason": None}
    )
    prompts.get("P19").output_model.model_validate(
        {"findings": [{"type": "自相矛盾", "current_question_id": "Q002", "history_question_id": "Q001", "evidence": "两次说法不一致"}]}
    )
    # P20 依据任务书第八节 P07 与第四节原文要求
    assert "不得将简历中未出现的信息擅自补充到个人画像中" in prompts.get("P20").system
    assert "不能因为某项技术出现在项目材料中就认定学生本人掌握该技术" in prompts.get("P20").system
    prompts.get("P20").output_model.model_validate(
        {
            "profile": {
                "direction": "机器学习",
                "education": ["某大学 计算机科学与技术"],
                "research_interests": ["语音伪造检测"],
                "languages": ["Python"],
                "research": [
                    {
                        "project_name": "语音伪造检测",
                        "personal_tasks": "数据处理与实验训练",
                        "evidence_source_ids": ["mat:0"],
                    }
                ],
                "english": "CET-6",
            },
            "uncertain": [{"field": "实验结果", "value": "EER 下降", "reason": "项目资料中未见对应表格"}],
            "questions": ["请确认个人分工"],
        }
    )
