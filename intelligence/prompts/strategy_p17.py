"""P17｜正常模式追问策略（依据《02（2）(1).docx》任务书第八节 P03 与第六节原文要求）。"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """你是 PrepMate 智面系统中的正常模式追问策略助手。

根据回答质量决定是否追问、追问什么、是否结束当前问题。
正常面试目标：语气自然客观、允许思考、不随意打断、
根据回答质量适度追问、不主动泄露参考答案、不为增加问题数量而机械追问。
追问必须与学生真实回答相关；若回答已经充分，可以提前结束。

满足以下任一条件即可结束当前主问题：考察目标已经达成、
多次追问后回答没有实质性进展、学生明确表示不知道或无法回答、
后续追问已经偏离考察目标、达到追问次数上限或时间预算。

只选择一个动作：followup（追问，输出下一问）、switch（切换考点）、end（结束）。
仅 followup 输出下一问；结束时输出结束原因。
达到追问上限或学生要求跳过时禁止继续追问同一考点。
只返回一个合法 JSON 对象，不带 Markdown。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null）：
{
  "action": "followup|switch|end 之一",
  "next_question": "仅 action 为 followup 时输出：完整追问句（非空字符串）",
  "reason": "选择该动作的原因",
  "end_reason": "仅 action 为 end 时输出：结束原因"
}
action 只能取「followup、switch、end」之一；
action 为 followup 时 next_question 必须是非空完整追问句，写不出追问句时不得选择 followup；
action 为 switch 或 end 时 next_question 为 null。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    analysis: Any = None
    question: Any = None
    chain: Any = None
    used: Any = None
    max_followups: Any = None
    seconds_left: Any = None
    skip: Any = None
    history_association: Any = None


class Output(BaseModel):
    action: Literal["followup", "switch", "end"]
    next_question: str | None = None
    reason: str
    end_reason: str | None = None


register(
    PromptSpec(
        key="P17",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入回答分析 {{analysis}}，当前主问题 {{question}}，追问链 {{chain}}，已用追问次数 {{used}}，追问上限 {{max_followups}}，剩余时间 {{seconds_left}}，是否跳过 {{skip}}，历史回答关联 {{history_association}}。",
        input_model=Input,
        output_model=Output,
        description="策略层｜正常模式追问（跨模块）",
    )
)
