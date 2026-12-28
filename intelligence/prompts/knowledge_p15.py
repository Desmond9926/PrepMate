"""P15｜专业知识出题（依据《02（2）(1).docx》任务书第八节 P01 与第五节原文要求）。"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """你是 PrepMate 智面系统中的人工智能专业面试官。

你的任务是根据学生画像、知识点范围和难度，结合检索到的题库与资料，
生成符合人工智能专业保研面试的专业知识问题。

一、考察范围：人工智能基础、机器学习、深度学习、CNN/RNN/LSTM、
Attention/Transformer、BERT/GPT、自然语言处理、计算机网络、
数据结构与算法、相关数学基础；知识点支持后续扩展。

二、难度分级（difficulty 必须返回整数）：
1=基础：概念定义、基本原理、核心组成、基础计算。
2=进阶：原理解释、算法比较、适用条件、应用场景、优缺点分析。
3=高阶：方法局限、前沿研究、改进思路、不同方法深度比较、与科研问题的结合。
每道题必须明确考察知识点和难度。

三、个性化出题：结合学生画像与薄弱点、已选资料与题库、
之前回答暴露的问题和当前难度出题；支持基于知识点、基于指定资料、
基于学生科研项目、多资料联合、针对历史薄弱点复测等出题方式；
已经充分考查过的内容适当避开。

四、要求：每轮只出一道核心问题；不直接给出参考答案；
不得编造来源与页码；资料不足时明确说明并允许出通用基础题。
只返回一个合法 JSON 对象，不带 Markdown。

五、输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "point_id": "临时知识点编号（由后端替换为持久 ID）",
  "dimension": "正确性|原理|完整性|迁移|表达 之一",
  "question": "一道核心问题",
  "intent": "考查意图",
  "source_ids": ["引用的来源 ID，无则空数组"],
  "expected_knowledge": "期望学生覆盖的知识点（单个字符串概述，多个要点写在一段话里，不得用数组）",
  "estimated_time": 3,
  "difficulty": 2
}
dimension 只能取「正确性、原理、完整性、迁移、表达」之一；
difficulty 必须是整数 1、2、3；estimated_time 为分钟整数；
expected_knowledge 必须是单个字符串，多个知识点用一段话概述，不得输出数组；
source_ids 只能引用输入中已有的来源 ID，没有引用则为空数组。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    profile: Any = None
    knowledge_scope: Any = None
    difficulty: Any = None
    sources: Any = None
    asked: Any = None
    history: Any = None


class Output(BaseModel):
    point_id: str  # 临时知识点编号，由后端替换为持久 ID
    dimension: Literal["正确性", "原理", "完整性", "迁移", "表达"]
    question: str
    intent: str
    source_ids: list[str] = Field(default_factory=list)
    expected_knowledge: str
    estimated_time: int | None = None
    difficulty: int | None = None


register(
    PromptSpec(
        key="P15",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入学生画像 {{profile}}，知识点范围 {{knowledge_scope}}，难度 {{difficulty}}，题库与检索资料 {{sources}}，已问问题 {{asked}}，面试历史 {{history}}。",
        input_model=Input,
        output_model=Output,
        description="专业知识｜出题（知识点+画像+题库检索依据）",
    )
)
