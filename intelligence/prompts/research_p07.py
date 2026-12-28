"""P07｜生成历史成长记录（科研追问与个人能力成长中心设计文档第 6 节原文）。"""

from typing import Any

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """按项目、考点、量表版本、难度和提示条件匹配。条件不一致时说明限制。
使用程序提供的分数和覆盖率，不补造缺失场次。比较具体回答中新增或仍缺的依据。
区分反复出现、新发现、复测已改善和本轮未考查。只有一次记录就建立基线。
每条变化指向相应场次与题号。输出一句学生能够直接执行的下一步建议。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "baseline_only": false,
  "changes": [
    {
      "point_id": "考点 ID",
      "before_ids": ["之前的场次 ID"],
      "after_ids": ["之后的场次 ID"],
      "status": "反复出现|新发现|复测已改善|本轮未考查 之一",
      "evidence": "指向相应场次与题号的证据",
      "limitation": "条件不一致时的限制说明"
    }
  ],
  "not_comparable": [],
  "next_step": "一句学生能够直接执行的下一步建议"
}
status 只能取「反复出现、新发现、复测已改善、本轮未考查」之一；
只有一次记录时 baseline_only 为 true 且 changes 为空数组。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    history: Any = None
    current: Any = None
    retests: Any = None


class Change(BaseModel):
    point_id: str
    before_ids: list[str] = Field(default_factory=list)
    after_ids: list[str] = Field(default_factory=list)
    status: str
    evidence: str
    limitation: str


class Output(BaseModel):
    baseline_only: bool = False
    changes: list[Change] = Field(default_factory=list)
    not_comparable: list[Any] = Field(default_factory=list)
    next_step: str


register(
    PromptSpec(
        key="P07",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入历史记录 {{history}}，当前记录 {{current}}，复测结果 {{retests}}。",
        input_model=Input,
        output_model=Output,
        description="成长｜历史成长记录",
    )
)
