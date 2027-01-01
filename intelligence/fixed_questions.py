import random
import re
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Question:
    point_id: str
    dimension: str
    question: str
    criteria: tuple[str, ...]
    followups: tuple[str, str, str]
    pressure_followups: tuple[str, str, str]
    difficulty: int = 3
    question_type: str | None = None
    support_zh: str | None = None

    @property
    def followup(self) -> str:
        return self.followups[0]


BANKS = {
    "专业知识": (
        Question(
            "ml-overfit", "原理",
            "训练集准确率持续上升，验证集准确率却开始下降。你会怎样解释这个现象，并选择一种缓解方法？",
            ("识别过拟合", "解释泛化误差", "说明所选方法为何有效"),
            ('你刚才判断这是过拟合，请结合训练集和验证集曲线指出判断依据。', '基于你刚才选择的缓解方法，你会怎样设置对照实验？', '沿用这个实验，如果验证集继续下降，你会如何判断原因并调整方案？'),
            ('你刚才把问题归因于过拟合，请先排除训练集和验证集分布不一致的可能。', '针对你刚才选择的缓解方法，请给出一个可能失败的情况和验证办法。', '如果你反复使用验证集调参，刚才的判断还可靠吗？你会怎样补救？'),
        ),
        Question(
            "ml-gradient", "正确性",
            "在神经网络的一次训练迭代中，反向传播和优化器分别做什么？请用一个权重的更新过程说明。",
            ("链式法则计算梯度", "根据梯度和学习率更新权重", "区分梯度计算与参数更新"),
            ('你刚才区分了反向传播和优化器，请沿着同一个权重写出梯度如何传到更新这一步。', '基于你刚才的更新过程，如果学习率缩小十倍，哪一项会改变？', '沿用这个权重的例子，梯度裁剪会在哪一步生效，可能带来什么后果？'),
            ('请按你刚才的权重例子写出完整链式法则路径，不能只描述概念。', '如果你刚才算出的更新方向与损失下降方向相反，你先核查哪一项实现？', '请用数值梯度检查验证你刚才的反向传播结果，并说明误差阈值。'),
        ),
        Question(
            "ml-metrics", "迁移",
            "在阳性样本只占 1% 的筛查任务中，为什么 99% 的准确率可能没有意义？你会怎样评价模型？",
            ("给出全判阴性的反例", "解释召回率与精确率", "结合漏检和误报的代价选择指标"),
            ('你刚才选择了评价指标，请结合 1% 阳性率说明阈值应该怎样设置。', '沿用你刚才的阈值选择，漏检和误报会怎样变化？', '如果阳性率从 1% 变成 5%，你刚才的指标和阈值结论需要怎样调整？'),
            ('你刚才提到要降低漏检，请给出漏检和误报成本后再确定阈值。', '如果你刚才选择的指标在新地区失效，你怎样判断是基线变化还是模型退化？', '请为刚才的指标提升给出置信区间或显著性判断。'),
        ),
    ),
    "英语面试": (
        Question(
            "en-interest", "内容",
            "Which problem in artificial intelligence would you like to study in graduate school, and why?",
            ("说明具体研究问题", "结合经历说明动机", "清楚表达研究目标"),
            ('You just named a research problem. What experiment would directly test your explanation of that problem?', 'Based on that experiment, what result would support your hypothesis and what result would reject it?', 'If the result rejects your hypothesis, how would you revise the research question?'),
            ('Please turn the interest you just described into one falsifiable hypothesis.', 'What would you do if the first experiment contradicted the hypothesis you just stated?', 'With four weeks and limited computing resources, which part of that hypothesis would you test first?'),
            support_zh="说明你在研究生阶段想研究的人工智能问题及原因。",
        ),
        Question(
            "en-contribution", "语法词汇",
            "Tell me about a project you worked on. What was your personal contribution, and how did you know it helped?",
            ("简述项目目标", "区分个人与团队贡献", "用证据说明效果"),
            ('You just described your contribution. Which specific change did you make, and what evidence connects it to the result?', "Based on that evidence, how would you separate your contribution from the team's other changes?", 'If you repeated the project, which part of your contribution would you change and why?'),
            ('Please quantify the result you just attributed to your work.', 'If a teammate challenged that attribution, what evidence would you use to answer them?', 'What controlled comparison would support the causal claim you just made?'),
            support_zh="介绍一个项目、你的个人贡献及判断成效的依据。",
        ),
        Question(
            "en-generalization", "专业术语",
            "How would you explain overfitting to someone who has never studied machine learning?",
            ("准确描述泛化问题", "使用易懂的类比", "解释术语而非堆砌术语"),
            ('You just explained overfitting with an analogy. Which part of the analogy corresponds to memorizing the training examples?', 'Using the same analogy, how would you explain a model that performs well on new examples?', 'What limitation does your analogy have when applied to a real machine learning model?'),
            ('Please explain the distinction you just made without using the words overfitting, training set, or validation set.', 'Which part of that explanation could mislead a beginner, and how would you correct it?', 'Give a counterexample that challenges the explanation you just gave.'),
            support_zh="向没有机器学习背景的人解释过拟合。",
        ),
    ),
    "科研项目": (
        Question(
            "prepmate-scope", "贡献与创新",
            "在 PrepMate 智面的专业知识库中，你把 11 个模块拆成 124 个知识点、538 条细分内容。请举例说明你如何划分跨课程重复概念的考查范围。",
            ("给出具体概念", "说明个人划分依据", "区分不同课程的考查深度"),
            ('你刚才提到跨课程重复概念，请用反向传播这个例子说明两门课程的问题层次如何不同。', '沿用刚才的划分，你依据哪些课程目标或教材章节确定边界？', '针对这个例子，你怎样抽样核验划分没有遗漏前置知识？'),
            ('你刚才提出了划分规则，请给出一个能推翻该规则的跨课程反例。', '如果教材边界与你刚才的划分冲突，你会保留哪一层，依据是什么？', '请设计一次抽样复核，证明你刚才的划分在不同知识点上稳定。'),
        ),
        Question(
            "prepmate-retrieval", "选型",
            "在 PrepMate 中，你为什么把公式和变量说明放在同一个检索单元？请用一个具体公式说明拆开存放可能造成的误判。",
            ("说明公式与变量的依赖", "描述检索上下文缺失的后果", "解释单元粒度的取舍"),
            ('你刚才说明了公式和变量要放在一起，请用一个具体公式说明拆开后会怎样误判。', '沿用这个公式，如果同一符号在另一门课中含义不同，你会怎样利用单元 ID 区分？', '针对你刚才的单元设计，你会用什么错误案例验证粒度合适？'),
            ('请把你刚才的公式拆开存放，具体演示检索会在哪一步产生误判。', '如果单元 ID 在刚才的场景中指向错误模块，你怎样发现并修复引用？', '请给出一个对照实验，证明你刚才选择的粒度优于另一种粒度。'),
        ),
        Question(
            "prepmate-evidence", "实验设计",
            "你为 PrepMate 整理了 107 条来源记录。如果教材和论文对同一方法的适用条件表述不同，你会怎样核验并决定面试系统可以引用哪条？",
            ("核对版本与章节", "比较假设和适用条件", "标注核验状态并处理未决冲突"),
            ('你刚才选择了来源核验方法，请以一条教材和论文冲突为例说明核验步骤。', '沿用这个冲突案例，你会记录哪些版本、章节和适用条件，方便别人复查？', '如果这条来源仍无法核实，你会怎样标记并阻止它影响回答判断？'),
            ('你刚才说要核验来源，请给出从版本定位到结论判断的完整证据链。', '如果两个来源都可靠但结论冲突，你会怎样保留冲突而不是强行选一条？', '请给出一个明确的“可引用”判据，并说明它如何约束刚才的发布决定。'),
        ),
    ),
    "专业素养": (
        Question(
            "mcm-team", "团队协作与角色认知",
            "从你的简历中我看到你曾在美赛中获得 M 奖。在美国大学生数学建模竞赛（美赛）中，你具体负责哪部分工作？请举例说明你的工作怎样影响了队友的下一步决策。",
            ("说明个人职责", "描述一次具体协作", "说明协作结果"),
            ('你刚才说明了自己的分工，请具体说出一次你的工作如何改变了队友的决策。', '沿用这个协作例子，如果队友质疑你的结论，你会提供哪些证据让他复核？', '如果复核后你的方案被否决，你会怎样继续推进团队目标？'),
            ('你刚才提到个人职责，请给出一个可核验的产出和它对决策的直接影响。', '如果队友不接受你的结论，你如何在有限时间内用证据而不是立场回应？', '当你的个人判断与团队截止时间冲突时，你会怎样承担并处理后果？'),
            question_type="behavioral",
        ),
        Question(
            "mcm-decision", "逻辑思辨与问题解决",
            "从你的简历中我看到你曾在美赛中获得 M 奖。假设美赛距离提交只剩四小时，队友想换成拟合更好但还没验证的新模型。你会怎样组织团队做出决定？",
            ("权衡拟合与可靠性", "提出限时验证方案", "协调分工并保留交付方案"),
            ('你刚才选择了是否换模型的判断方法，请明确最后一次验证要看哪项指标。', '沿用这个指标，你会设定什么停止条件，避免团队继续争论？', '如果验证结果仍不明确，你怎样保留刚才的原方案并完成提交？'),
            ('你刚才主张限时验证，请给出四小时内的步骤、阈值和最终换模规则。', '如果新模型的指标优于旧模型但解释性更差，你会怎样按刚才的目标取舍？', '如果队友拒绝执行验证，你如何在截止前完成你刚才承诺的交付？'),
            question_type="situational",
        ),
        Question(
            "mcm-review", "自我认知与反思成长",
            "从你的简历中我看到你曾在美赛中获得 M 奖。回顾这次美赛经历，如果能重新参赛，你最想改变自己的哪一个做法？请结合当时的具体情况说明原因。",
            ("描述真实情境和个人行动", "分析影响与不足", "提出可执行的改进措施"),
            ('你刚才提出了一个想改变的做法，请说明当时的具体情境和这个做法造成的影响。', '沿用这个改进方案，你会用什么可观察信号判断它在下一次比赛中有效？', '如果队友不同意这个改进，你会怎样设计一次小范围验证？'),
            ('你刚才说要改进，请把它写成一个有时间和指标的行动目标。', '如果同样情境在第一小时再次出现，你会执行哪个不同动作？', '你如何证明改进效果来自你刚才的行动，而不是题目或队友变化？'),
            question_type="behavioral",
        ),
    ),
}


def canonical_direction(name: str) -> str:
    """旧版场次和评分量表沿用数据库里的综合素质标识。"""
    return "专业素养" if name in ("综合素质", "综合素养", "综合") else name


def resume_project(text: str) -> str:
    text = re.sub(r"[^\S\n]+", " ", text)
    section = re.split(r"(?:项目经历|科研经历|项目经验|科研项目|项目实践)\s*(?:PROJECT EXPERIENCE)?", text, maxsplit=1, flags=re.I)
    body = re.split(r"赛事经历|竞赛经历|获奖经历|教育经历|技能特长|自我评价", section[-1] if len(section) > 1 else "", maxsplit=1)[0]
    if not body and re.search(r"PrepMate", text, re.I):
        body = re.split(r"赛事经历|竞赛经历|获奖经历", text[re.search(r"PrepMate", text, re.I).start():])[0]
    body = body.strip(" ：:\n")
    return body[:4000] if len(body) >= 15 else ""


def research_item(item, excerpt):
    compact = re.sub(r"\s+", "", excerpt).lower()
    required = {
        "prepmate-scope": ("11个模块", "124个知识点", "538条"),
        "prepmate-retrieval": ("公式", "变量", "单元"),
        "prepmate-evidence": ("107条", "来源"),
    }
    if "prepmate" in compact and all(token in compact for token in required[item.point_id]):
        return item
    topic = excerpt.splitlines()[0][:45]
    question, followups, pressure, criteria = {
        "prepmate-scope": ("你在这个项目中独立完成了哪一部分？", ("你怎样区分自己的贡献和团队其他成员的贡献？", "你的划分依据如何被其他人复核？", "如果复核发现遗漏，你如何修正？"), ("请给出可核验的个人产出。", "如果团队否定你的划分，你用什么证据回应？", "你怎样承担划分错误造成的后果？"), ("明确职责", "举例说明贡献")),
        "prepmate-retrieval": ("请选一个关键技术决策，说明你为什么采用当时的方案。", ("如果计算资源减半，你会怎样调整这个方案？", "你用什么实验比较过替代方案？", "这个方案的边界条件是什么？"), ("请给出可复现的比较结果。", "如果结果与预期相反，你如何解释？", "你如何证明这个决策确实由你完成？"), ("解释技术选择", "比较替代方案")),
        "prepmate-evidence": ("你是怎样验证项目结果的？", ("哪一个对照最能排除其他因素的影响？", "你保留了哪些复核记录？", "如果证据冲突，你如何处理？"), ("请给出一个可审计的验证链条。", "如果关键证据缺失，你是否仍会发布？为什么？", "你如何承担错误引用的风险？"), ("明确验证方法", "指出局限")),
    }[item.point_id]
    return replace(item, question=f"简历中提到「{topic}」。{question}", criteria=criteria, followups=followups, pressure_followups=pressure)


def next_item(direction, used):
    remaining = [item for item in BANKS[direction] if item.point_id not in used]
    return random.choice(remaining) if remaining else None
