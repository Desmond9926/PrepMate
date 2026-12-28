"""P08｜生成个性化训练任务（科研追问与个人能力成长中心设计文档第 6 节原文）。"""

from typing import Any

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """优先处理与目标高度相关、已确认且反复出现的问题。待确认项安排短诊断。
每项任务只解决一个明确问题，写明行动、产出、分钟数、验收条件和复测方式。
原理缺失可转专业知识训练，英文表达困难可转英语训练。
材料任务允许补充现有证据或收窄结论，禁止要求编造未做的实验。
仅引用已有资料 ID。每天总时长不得超过预算。排不下的任务列入待安排。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "tasks": [
    {
      "day": 1,
      "weakness_id": "薄弱点 ID（必须取自输入 issues 中的 weakness_id）",
      "module": "科研项目|专业知识|英语面试|综合素质 之一",
      "minutes": 20,
      "action": "行动内容",
      "deliverable": "产出",
      "resource_ids": ["引用的资料 ID，无则空数组"],
      "pass_criteria": ["验收条件"],
      "retest_method": "复测方式"
    }
  ],
  "backlog": []
}
day 和 minutes 为整数；每天任务总时长不得超过 daily_budget；
排不下的任务列入 backlog；weakness_id 只能引用输入中已有的薄弱点 ID；
resource_ids 只能引用输入 resources 中已有的资料 ID。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    issues: Any = None
    target: Any = None
    daily_budget: Any = None
    days: Any = None
    resources: Any = None
    completed: Any = None


class Task(BaseModel):
    day: int
    weakness_id: str
    module: str
    minutes: int
    action: str
    deliverable: str
    resource_ids: list[str] = Field(default_factory=list)
    pass_criteria: list[str] = Field(default_factory=list)
    retest_method: str


class Output(BaseModel):
    tasks: list[Task]
    backlog: list[Any] = Field(default_factory=list)


register(
    PromptSpec(
        key="P08",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入待处理项 {{issues}}，目标方向 {{target}}，每天可用分钟数 {{daily_budget}}，剩余天数 {{days}}，已有资料 {{resources}}，已完成任务 {{completed}}。",
        input_model=Input,
        output_model=Output,
        description="成长｜个性化训练任务",
    )
)
