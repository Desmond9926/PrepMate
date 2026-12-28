"""五套评分量表（严格按设计文档维度与权重，不自行增删维度）。

来源：《科研追问与个人能力成长中心设计及Prompt》第 3.1 节 +《02promt(1).docx》第 3.4/4.2/4.5 节。
计分（程序侧计算，模型不生成综合分）：
    模块分 = 25 × Σ(有效维度权重 × 维度均值) ÷ Σ有效维度权重
    覆盖率 = Σ有效维度权重 ÷ Σ全部维度权重
有效维度 = level 非 null 的维度；null 表示未考查/转写不清/证据不足（需 null_reason），不记零分。
英语纯文本（无 audio_evidence）时，流利度与发音不可评，强制排除出有效维度（最高覆盖率 65%）。
"""

from __future__ import annotations

# 等级描述（0～4，文档原文）
LEVEL_RULES = {
    0: "核心回答错误，或明确无法回答",
    1: "仅涉及问题主题，缺少具体行为或分析",
    2: "部分合理，但缺少关键行动、理由或依据",
    3: "回答满足本题要求，能够提供具体说明",
    4: "能进一步分析问题边界、风险、替代方案或反思改进",
}

# 量表：模块 -> {维度: 权重}，权重之和恒为 1.0（文档约定 100%）
RUBRICS: dict[str, dict[str, float]] = {
    "专业知识": {
        "正确性": 0.35,
        "原理": 0.25,
        "完整性": 0.15,
        "迁移": 0.15,
        "表达": 0.10,
    },
    "科研项目": {
        "动机": 0.10,
        "原理": 0.20,
        "选型": 0.15,
        "实验设计": 0.20,
        "结果分析": 0.15,
        "贡献与创新": 0.10,
        "拓展": 0.10,
    },
    "英语面试": {
        "内容": 0.25,
        "语法词汇": 0.20,
        "专业术语": 0.20,
        "流利度": 0.20,
        "发音可理解性": 0.15,
    },
    "综合素质": {
        "逻辑思辨与问题解决": 0.25,
        "沟通表达": 0.20,
        "团队协作与角色认知": 0.20,
        "自我认知与反思成长": 0.20,
        "责任意识与学术诚信": 0.15,
    },
    "压力表现": {
        "逻辑一致": 0.25,
        "回应质疑": 0.25,
        "证据使用": 0.20,
        "纠错调整": 0.15,
        "表达清晰": 0.15,
    },
}

# 纯文本英语回答时不可评价的维度（文档：只有文本时不评发音与口语流利度）
AUDIO_ONLY_DIMENSIONS = {"流利度", "发音可理解性"}


def rubric(module: str) -> dict[str, float]:
    if module not in RUBRICS:
        raise ValueError(f"未知量表模块：{module}")
    return RUBRICS[module]


def dimension_weight(module: str, dimension: str) -> float | None:
    return RUBRICS[module].get(dimension)


def effective_levels(
    module: str,
    levels: dict[str, int | float | None],
    *,
    audio_evidence: object = None,
) -> dict[str, float]:
    """返回有效维度 {维度: 等级均值}；null 与不可评维度一律排除。

    等级允许整数或浮点（文档约定：同维度不同追问链取等级均值，均值可为小数）。
    """
    weights = rubric(module)
    effective: dict[str, float] = {}
    for dimension, weight in weights.items():
        if audio_evidence is None and dimension in AUDIO_ONLY_DIMENSIONS:
            continue
        level = levels.get(dimension)
        if level is None:
            continue
        if not isinstance(level, (int, float)) or isinstance(level, bool) or not 0 <= level <= 4:
            raise ValueError(f"维度 {dimension} 等级必须是 0–4 的整数或 null")
        effective[dimension] = float(level)
    return effective


def score(
    module: str,
    levels: dict[str, int | float | None],
    *,
    audio_evidence: object = None,
) -> dict:
    """返回 {score, coverage, effective}。score 为 null 表示待评估（无有效项）。"""
    weights = rubric(module)
    effective = effective_levels(module, levels, audio_evidence=audio_evidence)
    valid_weight = sum(weights[d] for d in effective)
    total_weight = sum(weights.values())
    if valid_weight <= 0:
        return {"score": None, "coverage": 0.0, "effective": effective}
    weighted = sum(weights[d] * level for d, level in effective.items())
    module_score = 25 * weighted / valid_weight
    coverage = valid_weight / total_weight
    return {
        "score": round(module_score, 1),
        "coverage": round(coverage, 4),
        "effective": effective,
    }
