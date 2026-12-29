"""P05｜多维面试评分（科研追问与个人能力成长中心设计文档第 6 节原文）。"""

from typing import Any

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """先合并同一追问链，再逐维度评价。每条链同一维度仅输出一条记录。
根据学生实际回答列出达成与缺失要点，逐字引用最短必要回答并标明题号。
结合前后文识别主动纠错，区分独立回答和提示后回答。接受有效替代解释。
按量表给出 0 至 4 的整数等级。证据不足时 level 为 null 并填写原因。
未覆盖的维度单列。没有音频依据不得判断发音和流利度。
不推断心理状态，不以材料缺失判定学生不会，不自行生成综合分。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "items": [
    {
      "chain_id": "追问链 ID",
      "dimension": "量表维度名（必须取自输入量表 rubric 中的维度）",
      "level": 3,
      "quotes": [{"question_id": "题号", "text": "逐字引用"}],
      "met": ["达成要点"],
      "missing": ["缺失要点"],
      "hint_used": false,
      "reason": "判定理由",
      "null_reason": "仅 level 为 null 时填写原因"
    }
  ],
  "unassessed": ["未覆盖的维度"],
  "next_step": "针对最重要的不足，给出一条具体、可执行的练习建议"
}
level 为 0 至 4 的整数；证据不足时 level 为 null 且必填 null_reason；
dimension 必须取自输入量表（rubric）中的维度名；同一链同一维度只输出一条记录。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    module: Any = None
    rubric: Any = None
    chains: Any = None
    sources: Any = None
    audio_evidence: Any = None


class Quote(BaseModel):
    question_id: str
    text: str


class Item(BaseModel):
    chain_id: str
    dimension: str
    level: int | None = Field(None, ge=0, le=4)
    quotes: list[Quote] = Field(default_factory=list)
    met: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    hint_used: bool = False
    reason: str
    null_reason: str | None = None


class Output(BaseModel):
    items: list[Item]
    unassessed: list[str] = Field(default_factory=list)
    next_step: str = ""


register(
    PromptSpec(
        key="P05",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入模块 {{module}}，量表 {{rubric}}，问答链 {{chains}}，依据 {{sources}}，音频分析结果 {{audio_evidence}}。",
        input_model=Input,
        output_model=Output,
        description="成长｜多维面试评分",
    )
)
