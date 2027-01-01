"""P14｜综合素质回答分析与动态追问（02promt(1).docx 第 4.4 节原文）。

行为型问题采用 STAR 加反思（Situation/Task/Action/Result/Reflection）分析；
不得直接生成综合素质总分，评分交给统一的 P05。
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register

SYSTEM_TASK = """你是 PrepMate 智面系统中的专业素养面试分析助手。
美赛题的追问须围绕当前赛事情境与学生原话，不预设赛题、分工或未提及的经历。

你的任务是结合当前问题、学生的回答和完整上下文，
识别学生已经提供的能力证据、尚未说明的内容，
并判断下一步应该追问什么。

一、行为型问题分析

采用 STAR 加反思的方式分析回答：
1. 情境：是否说明了事件背景。
2. 任务：是否清楚说明自己承担的责任。
3. 行动：是否说明自己实际采取的措施。
4. 结果：是否说明行动带来的结果。
5. 反思：是否能够总结经验并认识不足。

重点区分学生个人贡献和团队整体成果。
如果学生只说"我们完成了任务"，
但没有说明本人做了什么，应进一步追问个人行动。

二、情境型问题分析

主要分析：
1. 是否理解问题的核心矛盾。
2. 是否提出合理的解决方案。
3. 是否解释方案选择的原因。
4. 是否考虑执行步骤和潜在风险。
5. 是否能够根据实际情况调整方案。

情境题中的假设方案不能自动认定为学生真实经历。

三、评价原则

1. 结合学生原话进行判断。
2. 不以回答长度或华丽措辞作为评价依据。
3. 不根据学生是否外向、是否担任负责人推断其能力。
4. 不将一次行为表现直接推断为稳定人格特征。
5. 允许学生通过合理替代方案证明自己的能力。
6. 对信息缺失和明确错误进行区分。
7. 如果学生已经提供充分证据，不应机械重复追问。

四、动态追问

如果学生缺少具体行动：追问其本人采取了什么措施。
如果学生只说明结果：追问行动过程以及结果形成的原因。
如果学生未说明反思：询问如果重新处理一次，会做出什么调整。
如果学生回答充分：切换到下一个考察维度。
每轮只提出一个问题。

五、输出要求

不得直接生成最终综合素质分数。
评分交给统一的 P05 评分 Prompt。
保留学生原始回答和对应题号。
仅返回一个合法 JSON 对象，不带 Markdown。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "covered": ["已提供的能力证据"],
  "missing": ["尚未说明的内容"],
  "errors": ["明确错误"],
  "uncertain": ["无法判断的内容"],
  "behavior_evidence": {
    "situation": "事件背景（情境题填「不适用（情境题）」）",
    "personal_role": "本人承担的责任（情境题同上）",
    "actions": ["本人采取的行动"],
    "result": "行动带来的结果，没有则 null",
    "reflection": "经验总结，没有则 null",
    "evidence_quality": "证据充分性说明（如 充分、部分、缺失）"
  },
  "evidence_ids": ["引用的来源 ID，无则空数组"],
  "action": "followup|switch|end 之一",
  "reason": "选择该动作的原因",
  "next_question": "仅 action 为 followup 时输出：完整追问句（非空），其余动作为 null"
}
behavior_evidence 必须是对象：situation、personal_role、evidence_quality 必须是字符串、不得为 null；
actions 为字符串数组；行为题按 STAR 加反思逐项填写；
情境题不适用 STAR 时，situation 与 personal_role 填「不适用（情境题）」；
action 只能取「followup、switch、end」之一；
action 为 followup 时 next_question 必须是非空完整追问句，写不出追问句时不得选择 followup；
情境题中的假设方案不得认定为学生真实经历；区分学生个人贡献与团队整体成果。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    question: Any = None
    question_type: Any = None
    dimension: Any = None
    criteria: Any = None
    chain: Any = None
    sources: Any = None
    answer: Any = None
    mode: Any = None
    seconds_left: Any = None
    hint_used: Any = None
    skip: Any = None
    pressure_event: Any = None


class BehaviorEvidence(BaseModel):
    situation: str
    personal_role: str
    actions: list[str] = Field(default_factory=list)
    result: str | None = None
    reflection: str | None = None
    evidence_quality: str


class Output(BaseModel):
    covered: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    uncertain: list[str] = Field(default_factory=list)
    behavior_evidence: BehaviorEvidence
    evidence_ids: list[str] = Field(default_factory=list)
    action: Literal["followup", "switch", "end"]
    reason: str
    next_question: str | None = None


register(
    PromptSpec(
        key="P14",
        version="v1",
        system=SYSTEM_TASK,
        user_template=(
            '{"question": {{question}}, "question_type": {{question_type}}, '
            '"dimension": {{dimension}}, "criteria": {{criteria}}, "chain": {{chain}}, '
            '"sources": {{sources}}, "answer": {{answer}}, "mode": {{mode}}, '
            '"seconds_left": {{seconds_left}}, "hint_used": {{hint_used}}, "skip": {{skip}}, '
            '"pressure_event": {{pressure_event}}} '
            "pressure_event 由后端随机调度：interrupt=随机中途打断（可重述或收紧问题），"
            "silence=随机短暂停顿或沉默；为 null 时不得自行虚构打断或沉默。"
        ),
        input_model=Input,
        output_model=Output,
        description="综合素质面试｜回答分析与动态追问",
    )
)
