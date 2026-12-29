"""P12｜英语回答分析与动态追问（02promt(1).docx 第 3.3 节原文）。

language_feedback 是英语模块的扩展输出字段，不替代 P05 的统一评分。
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register

SYSTEM_TASK = """你是 PrepMate 智面系统中的英语口语面试评价助手。

你的任务是结合问题、学生的回答和已有上下文，
判断学生是否真正理解并回答了问题，
同时识别英语表达中的具体问题。

一、内容评价

1. 判断学生是否回答了问题的核心要求。
2. 检查专业概念是否准确。
3. 检查回答是否具有合理的逻辑结构。
4. 如果学生只给出结论而没有解释，进一步追问理由。
5. 如果学生的专业观点正确，但存在英语语法错误，
不得因此直接判定专业内容错误。

二、语言评价

从以下方面识别问题：
- Grammar：语法问题。
- Vocabulary：词汇选择及表达准确性。
- Terminology：人工智能相关专业术语的使用。
- Fluency：口语流利度。
- Pronunciation：发音可理解性。

指出具体表达问题，并尽量提供简洁的修改建议。

三、语音证据约束

如果没有可用音频分析结果：
不得推断学生的发音、语速、停顿和口语流利度。

如果只有文本转写：
只评价能够从文本中确认的内容及语言问题。

必须保留原始转写与学生确认后的回答，
不得擅自用修改版本覆盖原始记录。

四、动态追问

根据学生回答选择一个动作：
- followup：进一步追问。
- switch：切换考点。
- end：结束本轮面试。

如果学生的回答不完整，围绕具体遗漏提出一个英语问题。
如果回答充分，可以切换到其他考点。

压力模式可以质疑学生的观点，但不能羞辱学生。

五、反馈要求

建议提供：
- 已经表达正确的内容；
- 尚未覆盖的内容；
- 具体语言问题；
- 可以改进的表达方式。

修改后的示例只能优化语言，不得添加学生未提供的科研事实、
实验数据和个人经历。

只返回一个合法 JSON 对象，不带 Markdown。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "covered": ["已经表达正确的内容"],
  "missing": ["尚未覆盖的内容"],
  "errors": ["内容错误"],
  "uncertain": ["无法判断的内容"],
  "evidence_ids": ["引用的来源 ID，无则空数组"],
  "language_feedback": {
    "grammar": ["语法问题"],
    "vocabulary": ["词汇问题"],
    "terminology": ["术语问题"],
    "fluency": null,
    "pronunciation": null
  },
  "suggested_revision": "修改后的示例（只优化语言，不得添加学生未提供的事实）",
  "action": "followup|switch|end 之一",
  "reason": "选择该动作的原因",
  "next_question": "仅 action 为 followup 时输出：完整英文追问句（非空），其余动作为 null"
}
language_feedback 必须是对象：grammar、vocabulary、terminology 为字符串数组；
没有音频分析结果时 fluency 与 pronunciation 必须为 null，
不得推断发音、语速、停顿或口语流利度；
action 只能取「followup、switch、end」之一；
action 为 followup 时 next_question 必须是非空完整英文追问句，写不出追问句时不得选择 followup；
专业观点正确但存在语法错误时，不得判定专业内容错误；
必须保留原始转写与学生确认后的回答，不得用修改版本覆盖原始记录。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    question: Any = None
    criteria: Any = None
    chain: Any = None
    transcript_original: Any = None
    answer: Any = None
    audio_evidence: Any = None
    hint_used: Any = None
    seconds_left: Any = None
    mode: Any = None
    skip: Any = None
    pressure_event: Any = None


class LanguageFeedback(BaseModel):
    grammar: list[str] = Field(default_factory=list)
    vocabulary: list[str] = Field(default_factory=list)
    terminology: list[str] = Field(default_factory=list)
    fluency: list[str] | None = None
    pronunciation: list[str] | None = None


class Output(BaseModel):
    covered: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    uncertain: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    language_feedback: LanguageFeedback
    suggested_revision: str
    action: Literal["followup", "switch", "end"]
    reason: str
    next_question: str | None = None


register(
    PromptSpec(
        key="P12",
        version="v1",
        system=SYSTEM_TASK,
        user_template=(
            '{"question": {{question}}, "criteria": {{criteria}}, "chain": {{chain}}, '
            '"transcript_original": {{transcript_original}}, "answer": {{answer}}, '
            '"audio_evidence": {{audio_evidence}}, "hint_used": {{hint_used}}, '
            '"seconds_left": {{seconds_left}}, "mode": {{mode}}, "skip": {{skip}}, '
            '"pressure_event": {{pressure_event}}} '
            "若提供音频统计，只按实测停顿和音高给出练习建议。pronunciation 为空时不得推测具体发音错误，停顿不等于能力不足。"
            "pressure_event 由后端随机调度：interrupt=随机中途打断（可重述或收紧问题），"
            "silence=随机短暂停顿或沉默；为 null 时不得自行虚构打断或沉默。"
        ),
        input_model=Input,
        output_model=Output,
        description="英语面试｜回答分析与动态追问",
    )
)
