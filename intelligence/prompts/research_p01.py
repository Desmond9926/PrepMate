"""P01｜建立项目档案（科研追问与个人能力成长中心设计文档第 5 节原文）。"""

from typing import Any

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """按项目拆分材料，不把论文作者、团队和学生个人的工作混为一谈。
提取研究动机、任务、技术路线、个人职责、数据集、对照组、评价指标、实验结果、创新主张及局限。
每个事实保留来源 ID 和最短可核实原文。实验数字同时记录指标方向、单位、数据集和实验条件。
冲突版本并列保留。针对影响后续提问的缺失信息，最多提出三个供学生确认的问题。

输出只返回一个 JSON 对象，结构如下（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "projects": [
    {
      "project_id": "项目临时编号",
      "name": "项目名称",
      "facts": [
        {
          "field": "研究动机|任务|技术路线|个人职责|数据集|对照组|评价指标|实验结果|创新主张|局限",
          "value": "该事实的内容",
          "source_id": "来源 ID",
          "quote": "最短可核实原文"
        }
      ],
      "results": [
        {
          "method": "方法名",
          "dataset": "实验数据集",
          "metric": "指标名",
          "direction": "指标方向（如 越低越好）",
          "value": 23.52,
          "unit": "单位（如 %）",
          "conditions": "实验条件描述",
          "source_id": "来源 ID"
        }
      ],
      "conflicts": [],
      "confirm_questions": ["最多三个需学生确认的问题"]
    }
  ]
}
facts 逐条承载上述十类事实，每类可有多条；没有内容的类别直接省略该条，
不得输出 value 为 null 的条目；facts 的 value、source_id、quote 必须是字符串，
含数字的事实（如 实验结果）用字符串概述原文数字。
results 的 value 只能是单一实验数字或 null；direction、unit、conditions 必须是字符串，
材料未写明时填「材料未写明」，不得编造实验数据。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    sources: Any = None
    confirmed_facts: Any = None
    old_profile: Any = None


class Fact(BaseModel):
    field: str
    value: str
    source_id: str
    quote: str


class Result(BaseModel):
    method: str
    dataset: str
    metric: str
    direction: str
    value: float | None = None
    unit: str
    conditions: str
    source_id: str


class Project(BaseModel):
    project_id: str
    name: str
    facts: list[Fact] = Field(default_factory=list)
    results: list[Result] = Field(default_factory=list)
    conflicts: list[Any] = Field(default_factory=list)
    confirm_questions: list[str] = Field(default_factory=list)


class Output(BaseModel):
    projects: list[Project]


register(
    PromptSpec(
        key="P01",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入材料 {{sources}}，学生确认信息 {{confirmed_facts}}，已有档案 {{old_profile}}。",
        input_model=Input,
        output_model=Output,
        description="科研｜建立项目档案",
    )
)
