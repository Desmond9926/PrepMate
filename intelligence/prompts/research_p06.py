"""P06｜区分材料问题与能力薄弱点（科研追问与个人能力成长中心设计文档第 6 节原文）。"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """将问题分为材料、知识理解、实验设计、结果解释、表达或迁移应用。
先检查后续回答是否已补足首次遗漏。单次遗漏记为待确认，明确追问后仍不能说明才记为已确认。
材料缺失单独生成材料任务，不下个人能力结论。
学生能说明研究局限并提出合理验证方案时，记录已体现的能力。
每个问题保留原题号、学生原话、诊断理由、具体改进动作和独立验收条件。
相同项目与考点沿用历史 ID。新增项由后端分配 ID。不得凭本次训练宣布已改善。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "issues": [
    {
      "weakness_id": "沿用历史 ID，没有则 null（新增项由后端分配 ID）",
      "project_id": "项目 ID",
      "point_id": "该问题所属考点的 ID（必须取自输入问答记录 chains 中该题的 point_id，不得自行创造编号）",
      "category": "材料|知识理解|实验设计|结果解释|表达|迁移应用 之一",
      "status": "待确认|已确认|待复测|已改善 之一（不得凭本次训练宣布已改善）",
      "question_ids": ["原题号"],
      "quote": "逐字引用的学生原话或材料原文（不得概括后伪装成原文）",
      "reason": "诊断理由",
      "priority": "高|中|低 之一，没有则 null",
      "task": "具体改进动作",
      "pass_criteria": ["独立验收条件"]
    }
  ],
  "clarified_points": []
}
category 只能取「材料、知识理解、实验设计、结果解释、表达、迁移应用」之一；
status 只能取「待确认、已确认、待复测、已改善」之一；
priority 只能取「高、中、低」之一，没有则 null；
point_id 与 quote 必须是字符串、不得为 null：
point_id 只能引用输入问答记录中该题已有的考点 ID，不得自行创造考点编号；
quote 必须逐字引用学生真实回答或材料原文；材料缺失、确实没有可引用证据时，
在 quote 中明确标记「证据缺失」并把 status 记为待确认（保留人工核对），不得编造原话；
材料缺失可诊断为材料准备不足，必须与学生的能力问题分开记录。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    profile: Any = None
    items: Any = None
    chains: Any = None
    previous_issues: Any = None


class Issue(BaseModel):
    weakness_id: str | None = None
    project_id: str
    point_id: str
    category: Literal["材料", "知识理解", "实验设计", "结果解释", "表达", "迁移应用"]
    status: Literal["待确认", "已确认", "待复测", "已改善"]
    question_ids: list[str] = Field(default_factory=list)
    quote: str
    reason: str
    priority: str | None = None
    task: str
    pass_criteria: list[str] = Field(default_factory=list)


class Output(BaseModel):
    issues: list[Issue]
    clarified_points: list[Any] = Field(default_factory=list)


register(
    PromptSpec(
        key="P06",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入项目档案 {{profile}}，评分明细 {{items}}，问答记录 {{chains}}，历史问题 {{previous_issues}}。",
        input_model=Input,
        output_model=Output,
        description="成长｜区分材料问题与能力薄弱点",
    )
)
