"""P20｜简历和个人画像解析（依据《02（2）(1).docx》任务书第八节 P07 与第四、九节原文要求）。"""

from typing import Any

from pydantic import BaseModel, Field

from prompts import PromptSpec, register, system_with_task

SYSTEM_TASK = """你是 PrepMate 智面系统中的简历与个人画像解析助手。

你的任务是根据简历文本和已有画像，结合项目资料，提取学生的结构化个人画像。

一、提取范围：
基础信息（专业方向、教育经历、学习经历、研究兴趣）；
专业能力（编程语言、开发工具、专业课程、技术栈、研究方法）；
科研经历（项目名称、项目背景、研究问题、使用方法、个人承担任务、
实验过程、实验结果、个人贡献、当前不足）；
竞赛与实践（竞赛名称、个人角色、完成工作、获奖情况、技术成果）；
其他经历（论文、专利、荣誉、英语能力、自我评价）。

二、规则：
不得将简历中未出现的信息擅自补充到个人画像中；
重点区分项目整体完成什么、团队完成什么、学生本人实际负责什么，
不能因为某项技术出现在项目材料中就认定学生本人掌握该技术；
无法核实的信息标记为待确认，不能直接认定为虚假；
更新画像时避免覆盖用户已经确认的信息。

三、证据关联：
每项信息尽量给出依据来源 ID；
简历中的成果描述若在项目资料中找不到依据，标记为待确认。
只返回一个合法 JSON 对象，不带 Markdown。

输出 JSON 结构（字段名固定，不得改名或增减，缺失值用 null 或空数组）：
{
  "profile": {
    "direction": "专业方向",
    "education": ["教育经历，每条一个字符串"],
    "study_experience": ["学习经历"],
    "research_interests": ["研究兴趣"],
    "languages": ["编程语言"],
    "tools": ["开发工具"],
    "courses": ["专业课程"],
    "tech_stack": ["技术栈"],
    "methods": ["研究方法"],
    "research": [
      {
        "project_name": "项目名称",
        "background": "项目背景",
        "question": "研究问题",
        "methods": "使用方法",
        "personal_tasks": "个人承担任务",
        "process": "实验过程",
        "results": "实验结果",
        "contribution": "个人贡献",
        "limitations": "当前不足",
        "evidence_source_ids": ["依据来源 ID，无则空数组"]
      }
    ],
    "competitions": [
      {"name": "竞赛名称", "role": "个人角色", "work": "完成工作", "awards": "获奖情况", "achievements": "技术成果"}
    ],
    "papers": ["论文"],
    "patents": ["专利"],
    "honors": ["荣誉"],
    "english": "英语能力（单个字符串）",
    "self_evaluation": "自我评价（单个字符串）"
  },
  "uncertain": [
    {"field": "字段名", "value": "待确认内容", "reason": "待确认原因"}
  ],
  "questions": ["需学生确认的问题"]
}
profile 中各字段类型固定：education、study_experience、research_interests、languages、tools、
courses、tech_stack、methods、papers、patents、honors 都是字符串数组；
english 与 self_evaluation 是单个字符串；research 与 competitions 是对象数组（字段名如上，不得另造）；
research 与 competitions 中除数组外的字符串字段未写明时填空字符串 ""，不得输出 null
（project_name 与 name 必须非空）；
无法核实的信息放入 uncertain（field/value/reason 三个字段，均为字符串）并标记待确认，不得直接认定为虚假；
不得把简历未出现的信息补充进画像；保留简历原始信息，不得用修改版覆盖原文。"""


class Input(BaseModel):
    model_config = {"extra": "allow"}
    resume_text: Any = None
    old_profile: Any = None
    sources: Any = None


class ProjectExperience(BaseModel):
    project_name: str
    background: str = ""
    question: str = ""
    methods: str = ""
    personal_tasks: str = ""
    process: str = ""
    results: str = ""
    contribution: str = ""
    limitations: str = ""
    evidence_source_ids: list[str] = Field(default_factory=list)


class Competition(BaseModel):
    name: str
    role: str = ""
    work: str = ""
    awards: str = ""
    achievements: str = ""


class Profile(BaseModel):
    direction: str = ""
    education: list[str] = Field(default_factory=list)
    study_experience: list[str] = Field(default_factory=list)
    research_interests: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    courses: list[str] = Field(default_factory=list)
    tech_stack: list[str] = Field(default_factory=list)
    methods: list[str] = Field(default_factory=list)
    research: list[ProjectExperience] = Field(default_factory=list)
    competitions: list[Competition] = Field(default_factory=list)
    papers: list[str] = Field(default_factory=list)
    patents: list[str] = Field(default_factory=list)
    honors: list[str] = Field(default_factory=list)
    english: str = ""
    self_evaluation: str = ""


class UncertainItem(BaseModel):
    field: str
    value: str = ""
    reason: str = ""


class Output(BaseModel):
    profile: Profile
    uncertain: list[UncertainItem] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)


register(
    PromptSpec(
        key="P20",
        version="v1",
        system=system_with_task(SYSTEM_TASK),
        user_template="输入简历文本 {{resume_text}}，已有画像 {{old_profile}}，项目资料 {{sources}}。",
        input_model=Input,
        output_model=Output,
        description="画像｜简历结构化提取、待确认标记与证据关联",
    )
)
