"""P02｜挖掘值得追问的内容（科研追问与个人能力成长中心设计文档第 5 节原文）。"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """逐项检查个人贡献、关键技术、方法选择、实验对照、结果解释和结论范围。
优先选择能影响核心结论、与学生实际职责有关或多次未解决的考点。
区分材料矛盾、材料缺失、能力待验证和研究拓展。只有相同条件下无法同时成立的陈述才算矛盾。
结果差异本身不能证明因果或统计显著性。
每个考点说明值得追问的原因、希望通过回答确认的内容和来源。
合并同一意图的候选，按优先程度排序，证据不足时允许少于上限。

输出只返回一个 JSON 对象，结构如下（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "points": [
    {
      "point_id": "考点临时编号",
      "dimension": "动机|原理|选型|实验设计|结果分析|贡献与创新|拓展 之一",
      "type": "材料矛盾|材料缺失|能力待验证|研究拓展 之一",
      "claim": "该考点指向的事实或能力主张",
      "source_ids": ["引用的来源 ID，无则空数组"],
      "reason": "值得追问的原因",
      "intent": "希望通过回答确认的内容",
      "priority": 1,
      "uncertainty": "不确定之处，没有则 null"
    }
  ]
}
dimension 只能取「动机、原理、选型、实验设计、结果分析、贡献与创新、拓展」之一；
type 只能取「材料矛盾、材料缺失、能力待验证、研究拓展」之一；
priority 为整数，数值越大优先级越高，没有则 null；候选数不超过输入给定的 limit。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    project: Any = None
    sources: Any = None
    weaknesses: Any = None
    target: Any = None
    limit: Any = None


class Point(BaseModel):
    point_id: str
    dimension: str
    type: Literal["材料矛盾", "材料缺失", "能力待验证", "研究拓展"]
    claim: str
    source_ids: list[str] = Field(default_factory=list)
    reason: str
    intent: str
    priority: int | None = None
    uncertainty: str | None = None


class Output(BaseModel):
    points: list[Point]


register(
    PromptSpec(
        key="P02",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入单个项目 {{project}}，检索片段 {{sources}}，历史薄弱点 {{weaknesses}}，目标方向 {{target}}，候选数上限 {{limit}}。",
        input_model=Input,
        output_model=Output,
        description="科研｜挖掘追问点",
    )
)
