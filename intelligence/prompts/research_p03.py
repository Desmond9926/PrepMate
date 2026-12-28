"""P03｜生成面试首问（科研追问与个人能力成长中心设计文档第 5 节原文）。"""

from typing import Any

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """选择一个尚未覆盖且优先级高的考点，生成一句适合口头面试的主问题。
题干包含一个项目细节，避免同时问多个问题。不要暗示正确答案。
如果使用导师资料，明确是拓展情境，不能暗示学生已经做过该实验。
在内部列出可接受要点和其他合理解释。开放问题允许多条回答路径。
没有充分项目依据时先请学生澄清，不要假设其使用了某种方法。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "point_id": "所选考点的 ID（必须从输入 points 中已有的 point_id 中选择）",
  "dimension": "所选考点的维度",
  "question": "主问题（完整的一句口头问题）",
  "intent": "考查意图",
  "source_ids": ["引用的来源 ID，无则空数组"],
  "criteria": ["可接受要点和其他合理解释"],
  "alternatives": ["其他合理回答路径"],
  "difficulty": 2
}
point_id 必须从输入 points 中已有的 point_id 中选择；
difficulty 为整数，没有则 null。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    project: Any = None
    points: Any = None
    references: Any = None
    mentor_sources: Any = None
    asked: Any = None
    mode: Any = None


class Output(BaseModel):
    point_id: str
    dimension: str
    question: str
    intent: str
    source_ids: list[str] = Field(default_factory=list)
    criteria: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    difficulty: int | None = None


register(
    PromptSpec(
        key="P03",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入项目 {{project}}，候选考点 {{points}}，专业依据 {{references}}，目标导师资料 {{mentor_sources}}，已问问题 {{asked}}，模式 {{mode}}。",
        input_model=Input,
        output_model=Output,
        description="科研｜生成面试首问",
    )
)
