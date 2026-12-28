"""Prompt 统一注册表与调用管道。

- 每个 Prompt 一个文件，保留原始正文、输入变量、输出结构（Pydantic 校验）与版本；
- P01～P14 为完整注册；P15～P20 仅建立注册结构与待实现状态，不补写原文未提供的内容；
- 调用管道：输入校验 → 渲染模板 → llm.json_async → 输出校验 → 失败重试一次 → needs_review；
- 每次成功调用返回所用版本，调用方可写入 prompt_version 以便回查。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError

import llm
from prompts import common

_REGISTRY: dict[str, "PromptSpec"] = {}
_TEMPLATE_PATTERN = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class PromptError(RuntimeError):
    """Prompt 不可用、输入不合法或模型未能返回通过校验的结果。"""

    def __init__(self, message: str, *, retried: bool = False):
        super().__init__(message)
        self.retried = retried


class EmptyInput(BaseModel):
    model_config = {"extra": "allow"}


class EmptyOutput(BaseModel):
    model_config = {"extra": "allow"}


@dataclass(frozen=True)
class PromptSpec:
    key: str
    version: str
    system: str
    user_template: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    status: str = "ready"  # ready / pending
    description: str = ""

    def ready(self) -> bool:
        return self.status == "ready"


@dataclass(frozen=True)
class Outcome:
    data: BaseModel
    version: str
    retried: bool = False


def register(spec: PromptSpec) -> None:
    _REGISTRY[spec.key] = spec


def get(key: str, version: str | None = None) -> PromptSpec:
    spec = _REGISTRY.get(key)
    if spec is None:
        raise PromptError(f"Prompt {key} 未注册")
    if version is not None and version != spec.version:
        raise PromptError(f"Prompt {key} 版本 {version} 不存在，当前版本为 {spec.version}")
    return spec


def listing() -> list[dict]:
    return [
        {
            "key": s.key,
            "version": s.version,
            "status": s.status,
            "description": s.description,
        }
        for s in sorted(_REGISTRY.values(), key=lambda s: s.key)
    ]


def render(template: str, variables: dict[str, Any]) -> str:
    def replace(match):
        name = match.group(1)
        if name not in variables:
            raise PromptError(f"缺少变量 {name}")
        return json.dumps(variables[name], ensure_ascii=False)

    return _TEMPLATE_PATTERN.sub(replace, template)


async def call(key: str, variables: dict[str, Any], *, version: str | None = None, timeout: float | None = None) -> Outcome:
    spec = get(key, version)
    if not spec.ready():
        raise PromptError(f"Prompt {key} 尚未实现（待实现状态），不能调用")
    try:
        checked = spec.input_model.model_validate(variables)
    except ValidationError as err:
        raise PromptError(f"Prompt {key} 输入校验失败：{err.errors()[:3]}") from None
    user = render(spec.user_template, variables)
    messages = [
        {"role": "system", "content": spec.system},
        {"role": "user", "content": user},
    ]
    try:
        raw = await llm.json_async(messages, timeout)
    except llm.ModelError as err:
        raise PromptError(f"模型调用失败：{err.connection_hint()}") from None
    parsed = _parse_json(raw)
    try:
        data = spec.output_model.model_validate(parsed)
    except ValidationError as first_error:
        # 校验失败重试一次（设计文档：校验失败可重试一次，仍失败转人工核对）
        messages.append(
            {
                "role": "user",
                "content": (
                    "上次输出未通过结构校验，请修正后仅返回一个合法 JSON 对象。"
                    f"校验信息：{first_error.errors()[:3]}"
                ),
            }
        )
        try:
            raw = await llm.json_async(messages, timeout)
        except llm.ModelError as err:
            raise PromptError(f"模型调用失败：{err.connection_hint()}", retried=True) from None
        parsed = _parse_json(raw)
        try:
            data = spec.output_model.model_validate(parsed)
        except ValidationError as err:
            raise PromptError(
                f"Prompt {key} 重试后输出仍未通过校验，转人工核对", retried=True
            ) from None
        return Outcome(data=data, version=spec.version, retried=True)
    return Outcome(data=data, version=spec.version)


def _parse_json(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PromptError("模型输出不是 JSON 对象")
    return raw


def system_with_task(task_text: str) -> str:
    """公共指令 + 任务指令拼接为系统消息（设计文档 4.2 的约定）。"""
    return common.SYSTEM + "\n\n" + task_text


# 导入各 Prompt 规格文件以完成注册（P01～P14 完整，P15～P20 待实现骨架）
from prompts import (  # noqa: E402,F401
    english_p11,
    english_p12,
    general_p13,
    general_p14,
    knowledge_p15,
    knowledge_p16,
    research_p01,
    research_p02,
    research_p03,
    research_p04,
    research_p05,
    research_p06,
    research_p07,
    research_p08,
    research_p09,
    resume_p20,
    strategy_p17,
    strategy_p18,
    strategy_p19,
    training_p10,
)
