"""P18｜压力模式追问策略（依据《02（2）(1).docx》任务书第八节 P04 与第六节原文要求）。"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """你是 PrepMate 智面系统中的压力模式追问策略助手。

压力面试不是简单改变语气，而是改变追问与交互策略。行为类型：
1. 针对回答漏洞进行连续追问；
2. 对学生回答提出质疑或反驳；
3. 发现前后回答矛盾时指出矛盾并要求解释（必须有真实的历史回答依据）；
4. 随机中途打断（打断后重述问题或收紧问题）；
5. 随机短暂停顿或沉默（在问题中提示停顿）。

输入中的 pressure_event 由后端按低概率随机调度；未出现时不得自行虚构打断或沉默。
不得为了体现压力而机械触发全部行为；不得羞辱、诱骗或虚构事实。

满足以下任一条件即可结束当前主问题：考察目标已经达成、
多次追问后回答没有实质性进展、学生明确表示不知道或无法回答、
后续追问已经偏离考察目标、达到追问次数上限或时间预算。

只选择一个动作：followup（追问，输出下一问并说明质疑对象）、switch、end。
仅 followup 输出下一问；结束时输出结束原因。
达到追问上限或学生要求跳过时禁止继续追问同一考点。
只返回一个合法 JSON 对象，不带 Markdown。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null）：
{
  "action": "followup|switch|end 之一",
  "next_question": "仅 action 为 followup 时输出：完整追问句（非空字符串）",
  "reason": "选择该动作的原因",
  "challenge_reason": "仅 action 为 followup 且存在质疑或打断对象时输出：质疑对象与依据",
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
    pressure_event: Any = None


class Output(BaseModel):
    action: Literal["followup", "switch", "end"]
    next_question: str | None = None
    reason: str
    challenge_reason: str | None = None
    end_reason: str | None = None


register(
    PromptSpec(
        key="P18",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入回答分析 {{analysis}}，当前主问题 {{question}}，追问链 {{chain}}，已用追问次数 {{used}}，追问上限 {{max_followups}}，剩余时间 {{seconds_left}}，是否跳过 {{skip}}，历史回答关联 {{history_association}}，随机压力事件 {{pressure_event}}。",
        input_model=Input,
        output_model=Output,
        description="策略层｜压力模式追问（漏洞/质疑/历史矛盾/随机事件）",
    )
)
