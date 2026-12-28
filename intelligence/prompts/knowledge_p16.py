"""P16｜专业知识回答分析（依据《02（2）(1).docx》任务书第八节 P02 原文要求）。"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """你是 PrepMate 智面系统中的专业知识回答分析助手。

结合题目、评分要点和学生的回答，判断回答质量。
从正确性、完整性、逻辑性、专业深度、证据充分性、表达清晰度六个方面分析。
区分明确错误、概念混淆、论证不足与信息缺失。
列出已覆盖的内容、具体错误、薄弱知识点，并给出建议追问方向。
不得根据回答长度或术语数量推断水平。
只返回一个合法 JSON 对象，不带 Markdown。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "quality": "充分|部分|不足|错误 之一",
  "covered": ["已覆盖的内容"],
  "errors": ["具体错误"],
  "weak_points": ["薄弱知识点"],
  "followup_direction": "建议追问方向（单个字符串）"
}
quality 只能取「充分、部分、不足、错误」之一，是结合六方面分析给出的总体质量判定；
covered、errors、weak_points 为字符串数组；followup_direction 必须是单个字符串。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    question: Any = None
    criteria: Any = None
    chain: Any = None
    answer: Any = None
    hint_used: Any = None


class Output(BaseModel):
    quality: Literal["充分", "部分", "不足", "错误"]
    covered: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    weak_points: list[str] = Field(default_factory=list)
    followup_direction: str


register(
    PromptSpec(
        key="P16",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入当前问题 {{question}}，评分要点 {{criteria}}，追问链 {{chain}}，学生回答 {{answer}}，提示情况 {{hint_used}}。",
        input_model=Input,
        output_model=Output,
        description="专业知识｜回答分析（六方面质量判断）",
    )
)
