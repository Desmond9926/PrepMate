"""P19｜历史回答关联（依据《02（2）(1).docx》任务书第八节 P05 原文要求）。"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """你是 PrepMate 智面系统中的历史回答关联助手。

比较当前问答与整场面试中的历史问答，识别：
观点变化、自相矛盾、概念使用不一致、对同一问题的不同解释。

必须提供历史证据：每一项发现都要给出当前题号、历史题号和对应原话，
不能仅凭语义相似就认定矛盾。发现前后矛盾时仅标记为待澄清，
不得直接判定学生说谎。
只返回一个合法 JSON 对象，不带 Markdown。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    current_chain: Any = None
    history: Any = None


class Finding(BaseModel):
    type: Literal["观点变化", "自相矛盾", "概念使用不一致", "解释不同"]
    current_question_id: str
    history_question_id: str
    evidence: str


class Output(BaseModel):
    findings: list[Finding] = Field(default_factory=list)


register(
    PromptSpec(
        key="P19",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入当前问答链 {{current_chain}}，整场历史问答 {{history}}。",
        input_model=Input,
        output_model=Output,
        description="策略层｜历史回答关联（矛盾/观点变化，须带历史证据）",
    )
)
