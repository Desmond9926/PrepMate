"""P04｜分析本轮回答并决定下一问（科研追问与个人能力成长中心设计文档第 5 节原文）。"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """结合上下文核对回答，逐项标出已解释、未说明、明确错误和无法判断的内容。
若学生只陈述结果，追问证据。若前后矛盾，引用其原话请求澄清。
若回答充分且值得深入，可改变一个条件考查迁移。学生明确说明没做过实验时，允许其提出验证方案。
压力模式可要求辩护，禁止羞辱、诱骗或虚构事实施压。
只选择一个动作。追问用 followup，切换考点用 switch，结束用 end。
时间耗尽直接结束。要求跳过或达到追问上限时禁止继续追问同一考点。
仅 followup 输出下一问，其余动作 next_question 为 null。
前端仅显示下一问。此处的判断是暂时记录，不直接更新长期能力。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "covered": ["已解释的内容"],
  "missing": ["未说明的内容"],
  "errors": ["明确错误"],
  "uncertain": ["无法判断的内容"],
  "evidence_ids": ["引用的来源 ID，无则空数组"],
  "action": "followup|switch|end 之一",
  "reason": "选择该动作的原因",
  "next_question": "仅 action 为 followup 时输出：完整追问句（非空字符串），其余动作为 null"
}
action 只能取「followup、switch、end」之一；
action 为 followup 时 next_question 必须是非空完整追问句，写不出追问句时不得选择 followup；
action 为 switch 或 end 时 next_question 为 null。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    point: Any = None
    chain: Any = None
    sources: Any = None
    used: Any = None
    max_followups: Any = None
    seconds_left: Any = None
    mode: Any = None
    skip: Any = None
    pressure_event: Any = None


class Output(BaseModel):
    covered: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    uncertain: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    action: Literal["followup", "switch", "end"]
    reason: str
    next_question: str | None = None


register(
    PromptSpec(
        key="P04",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template=(
            "输入当前考点 {{point}}，完整追问链 {{chain}}，依据 {{sources}}，已用追问次数 {{used}}，"
            "追问上限 {{max_followups}}，剩余时间 {{seconds_left}}，面试模式 {{mode}}，"
            "学生是否要求跳过 {{skip}}。"
            "本轮压力事件（由后端随机调度）：{{pressure_event}}。"
            "interrupt 表示随机中途打断（可重述或收紧问题），silence 表示随机短暂停顿或沉默；"
            "为 null 时不得自行虚构打断或沉默。"
        ),
        input_model=Input,
        output_model=Output,
        description="科研｜回答分析与动态追问",
    )
)
