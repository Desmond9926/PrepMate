"""P09｜材料核验与独立复测（科研追问与个人能力成长中心设计文档第 6 节原文）。

分两次调用：generate 阶段 verdict 必须为 null；evaluate 阶段使用首次生成后保存的原始要点。
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """先列出新旧材料可核实的变化。分别记录材料问题和能力问题的状态。
phase 为 generate 时，围绕原能力要求改变情境或条件，生成一道难度相近、
不能直接背诵原答案的新题，预先写明通过标准。此时 verdict 必须为 null。
phase 为 evaluate 时，使用已保存标准逐项核对新回答，引用学生原话。
独立达标才记为已改善。部分达标时写出尚缺内容。提示后作答需再次独立复测。
无回答、证据不足或题目不等价时保留待复测。不得以上传文件代替能力验证。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "material_changes": [],
  "material_status": "材料状态说明",
  "test": {
    "question": "复测题（generate 时生成；evaluate 时原样回填输入中已保存的题目）",
    "criteria": ["通过标准（generate 时写明；evaluate 时原样回填已保存标准）"],
    "equivalence": "与原题的等价性说明"
  },
  "verdict": "独立达标|部分达标|未达标|待核验 之一（generate 阶段必须为 null）",
  "quotes": ["引用的学生原话"],
  "remaining": ["尚缺内容"],
  "next_action": "下一步建议"
}
verdict 只能取「独立达标、部分达标、未达标、待核验」之一；
generate 阶段 verdict 必须为 null；
evaluate 阶段不得修改输入中已保存的复测题与验收标准。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    phase: Any = None
    issue: Any = None
    old_sources: Any = None
    new_sources: Any = None
    previous_qa: Any = None
    test: Any = None
    answer: Any = None
    hint_used: Any = None


class Test(BaseModel):
    question: str
    criteria: list[str] = Field(default_factory=list)
    equivalence: str


class Output(BaseModel):
    material_changes: list[Any] = Field(default_factory=list)
    material_status: str
    test: Test
    verdict: Literal["独立达标", "部分达标", "未达标", "待核验"] | None = None
    quotes: list[Any] = Field(default_factory=list)
    remaining: list[Any] = Field(default_factory=list)
    next_action: str


register(
    PromptSpec(
        key="P09",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入阶段 {{phase}}，历史问题 {{issue}}，旧材料 {{old_sources}}，新材料 {{new_sources}}，原始问答 {{previous_qa}}，复测题与验收标准 {{test}}，复测回答 {{answer}}，提示情况 {{hint_used}}。",
        input_model=Input,
        output_model=Output,
        description="成长｜材料核验与独立复测",
    )
)
