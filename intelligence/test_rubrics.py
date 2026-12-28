"""量表测试：权重忠实于文档、计分公式与文档示例一致、纯文本英语排除语音维度。"""

import pytest

import rubrics


def test_weights_sum_to_one():
    for module, weights in rubrics.RUBRICS.items():
        assert abs(sum(weights.values()) - 1.0) < 1e-9, module


def test_dimensions_match_documents():
    assert list(rubrics.RUBRICS["专业知识"]) == ["正确性", "原理", "完整性", "迁移", "表达"]
    assert list(rubrics.RUBRICS["科研项目"]) == [
        "动机", "原理", "选型", "实验设计", "结果分析", "贡献与创新", "拓展",
    ]
    assert list(rubrics.RUBRICS["英语面试"]) == [
        "内容", "语法词汇", "专业术语", "流利度", "发音可理解性",
    ]
    assert list(rubrics.RUBRICS["综合素质"]) == [
        "逻辑思辨与问题解决", "沟通表达", "团队协作与角色认知",
        "自我认知与反思成长", "责任意识与学术诚信",
    ]
    assert list(rubrics.RUBRICS["压力表现"]) == [
        "逻辑一致", "回应质疑", "证据使用", "纠错调整", "表达清晰",
    ]
    assert rubrics.RUBRICS["综合素质"]["逻辑思辨与问题解决"] == 0.25
    assert rubrics.RUBRICS["英语面试"]["内容"] == 0.25
    assert rubrics.RUBRICS["科研项目"]["实验设计"] == 0.20


def test_document_example_score():
    """文档示例：只考查实验设计和结果分析，分别 2、3 级 → 60.7 分，覆盖率 35%。"""
    result = rubrics.score("科研项目", {"实验设计": 2, "结果分析": 3})
    assert result["score"] == 60.7
    assert abs(result["coverage"] - 0.35) < 1e-9
    assert result["effective"] == {"实验设计": 2.0, "结果分析": 3.0}


def test_no_valid_dimensions_means_pending():
    result = rubrics.score("科研项目", {})
    assert result["score"] is None and result["coverage"] == 0.0


def test_null_levels_excluded_and_not_zero():
    result = rubrics.score(
        "专业知识", {"正确性": None, "原理": 3, "完整性": 2, "迁移": None, "表达": 4}
    )
    assert result["effective"] == {"原理": 3.0, "完整性": 2.0, "表达": 4.0}
    valid_weight = 0.25 + 0.15 + 0.10
    expected = round(25 * (0.25 * 3 + 0.15 * 2 + 0.10 * 4) / valid_weight, 1)
    assert result["score"] == expected
    assert abs(result["coverage"] - valid_weight) < 1e-9


def test_english_text_only_excludes_audio_dimensions():
    # 纯文本：流利度与发音即使被传入也必须排除（不评）
    levels = {"内容": 3, "语法词汇": 2, "专业术语": 2, "流利度": 4, "发音可理解性": 4}
    result = rubrics.score("英语面试", levels, audio_evidence=None)
    assert result["effective"] == {"内容": 3.0, "语法词汇": 2.0, "专业术语": 2.0}
    assert abs(result["coverage"] - 0.65) < 1e-9
    # 有音频证据时全部可评
    with_audio = rubrics.score("英语面试", levels, audio_evidence={"duration": 10})
    assert abs(with_audio["coverage"] - 1.0) < 1e-9


def test_invalid_inputs():
    with pytest.raises(ValueError):
        rubrics.rubric("不存在模块")
    with pytest.raises(ValueError):
        rubrics.score("科研项目", {"实验设计": 5})
    with pytest.raises(ValueError):
        rubrics.score("科研项目", {"实验设计": "好"})
    # 未定义的维度不参与计分
    assert rubrics.score("科研项目", {"不存在的维度": 3})["score"] is None


def test_pressure_rubric_separate():
    result = rubrics.score("压力表现", {"逻辑一致": 2, "回应质疑": 4})
    valid_weight = 0.25 + 0.25
    assert result["score"] == round(25 * (0.25 * 2 + 0.25 * 4) / valid_weight, 1)
