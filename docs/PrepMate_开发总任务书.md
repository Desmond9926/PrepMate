# PrepMate 开发总任务书（v2.0 · 后端先行版 · 含三项产品决策）

制定时间：2026-12-28。依据：docs 全部设计文档（3 份 Markdown + 2 份 DOCX + 1 份 JSON）+ 三项正式产品决策（多用户 / 语音交互 / 双部署）+ 《08 现有后端代码审计》。**本文件为新增文件，不覆盖任何原始资料。** 配套：《PrepMate_原始资料完整性审计报告》（冲突清单）、《specs/08_现有后端代码审计.md》（差距分析）。

## 0. 定位、角色与铁律

- 项目：面向人工智能专业本科生的保研模拟面试系统。后端唯一负责人：用户本人；Claude Code 为后端开发代理。
- 技术栈锁定：FastAPI + SQLite（本地）/ PostgreSQL（线上）+ Vue 3，不更换技术栈。
- 铁律：① 不修改 `intelligence/web`；② 不重写 `server.py`（只增量插入）；③ 不删除现有 API；④ 不引入独立向量数据库；⑤ 不用模拟数据冒充真实功能；⑥ 不覆盖原始题库与设计文档；⑦ 未确认前不修改数据库；⑧ 不动现有大模型配置与 API Key；⑨ 保留 01 全部现有功能；⑩ 每阶段完成先汇报、等确认再进入下一阶段；⑪ **线上密钥一律环境变量，开发配置不得覆盖生产配置**；⑫ **未经选型实测验证，不得宣称实时语音/打断/低延迟能力**。
- 完成后端全部模块与测试后，只读审查现有前端并输出《前端缺口清单》（含登录页等新增项），之后才开展前端补充与联调。**不因前端缺页面而省略后端功能。**

## 1. 总体架构（v2，含三项决策）

```
┌─ 客户端（现有 Vue3 前端 / 未来线上前端）──────────────┐
└──────────────┬──────────────────────────────────────┘
        HTTP(S) + Bearer JWT   （音频：文件上传模式 v1）
┌─ FastAPI 应用 ─────────────────────────────────────┐
│ 认证层   users / JWT / 角色 / 归属校验（GET 越权404，写删越权403）
│ 业务层   01 情报 | 02 面试(科研/专业知识/英语/综合素质×正常/压力) | 03 成长
│         Prompt 注册表 P01～P20（独立文件+版本+输入输出校验+重试转人工）
│         评分量表 5 套（rubrics.py，程序侧计分）
│ 抽象层   db.py（sqlite3/psycopg 双驱动）  storage.py（本地/对象存储）
│         audio.py（ASR/TTS Provider 抽象）  config（APP_ENV 三级配置）
│ 基础层   schema.py 迁移机制 | errors/日志 | sessions/materials 服务 | llm.py(现有)
└──────┬───────────────────────┬──────────────────┘
  SQLite（本地，默认）      PostgreSQL（线上，DB_URL 切换）
  本地文件 data/{user_id}/   S3 兼容对象存储（线上）
```

- **多用户**：注册/登录/JWT/角色；全部个人数据表带 `user_id` 且后端强制归属校验；存量 5 表经迁移补列（遗留数据处置见决策 D6）。
- **语音**：v1 = 录音文件上传 → ASR 转写 → 学生确认/修订 → 问答；WebSocket 流式为 v2 评估项（需实测）；WebRTC 不做。未配置 ASR/TTS 时文本模式降级（量表规则已支持）。
- **双部署**：统一业务代码；`APP_ENV` 显式环境声明 + 生产启动校验（缺 JWT_SECRET/DB_URL 拒绝启动）；本地 SQLite 保留、线上 PostgreSQL；本地文件存储与对象存储可替换；`docs/部署指南.md` 随阶段 8 交付。

## 2. 模块全景（最终交付范围）

| 业务域 | 内容 | 设计依据 |
|---|---|---|
| 1 信息情报中心 | 现有实现验证 + 缺口补齐 + 用户归属迁移 | 01 方案 + 现有代码 |
| 2 科研项目面试 | P01 档案、P02 追问点、P03 首问、P04 动态追问；材料/简历解析支撑 | 科研文档 + 跨模块规范 |
| 3 专业知识面试 | 知识点体系、三级难度、个性化出题、回答分析（P15/P16） | `02（2）(1).docx` 五 |
| 4 英语面试 | P11 出题、P12 分析追问、语音证据可空处理 | `02promt(1).docx` 三 |
| 5 综合素质面试 | P13 行为/情境出题、P14 STAR+反思分析追问 | `02promt(1).docx` 四 |
| 6 正常与压力面试 | 跨模块策略层：P17/P18 追问策略、P19 历史关联、随机压力事件、时间管理、停止机制 | `02（2）(1).docx` 六 |
| 7 个人能力成长中心 | P05 统一评分、P06 诊断、P07 历史、P08 任务、P09 复测、P10 训练闭环 | 科研文档 + `02promt` 二 |
| 8 个性化训练和独立复测 | 状态机：待确认→已确认→待复测→已改善；材料状态独立；criteria 冻结 | 科研文档 3.2 + P09/P10 |
| 支撑层 | 多源资料管理与 RAG 知识库、简历/个人画像解析（P20） | `02（2）(1).docx` 三/四 |
| 交互层 | 文字全流程；语音（文件上传模式 v1：ASR/TTS 抽象、转写修订、语速参数） | `02（2）(1).docx` 七 + 产品决策二 |

## 3. 统一 Prompt 注册表（P01～P20）

编号冲突按审计报告 C1 统一。每个 Prompt 独立文件、带版本、Pydantic 输入输出校验、失败重试一次后转人工（needs_review），**绝不静默写库**；状态更新/ID 分配/接口调用一律后端执行（P10 明文规定）。

| 编号 | 模块 | 职责 | 主要输入 | 主要输出 | 定义来源 | 状态 |
|---|---|---|---|---|---|---|
| P01 | 科研 | 建立项目档案 | sources, confirmed_facts, old_profile | projects[]{facts/results/conflicts/confirm_questions} | 科研文档 | 已定义 |
| P02 | 科研 | 挖掘追问点 | project, sources, weaknesses, target, limit | points[]{dimension/type/claim/source_ids/reason/intent/priority/uncertainty} | 科研文档 | 已定义 |
| P03 | 科研 | 生成面试首问 | project, points, references, mentor_sources, asked, mode | question/intent/criteria/alternatives/difficulty/source_ids | 科研文档 | 已定义 |
| P04 | 科研 | 回答分析与下一问 | point, chain, sources, used, max_followups, seconds_left, mode, skip | covered/missing/errors/uncertain/evidence_ids/action/reason/next_question | 科研文档 | 已定义 |
| P05 | 统一评分 | 多维面试评分（4 模块量表 + 压力表现） | module, rubric, chains, sources, audio_evidence | items[]{chain_id/dimension/level/quotes/met/missing/hint_used/reason/null_reason}, unassessed | 科研文档 + 02promt 4.5 | 已定义 |
| P06 | 成长 | 区分材料问题与能力薄弱点 | profile, items, chains, previous_issues | issues[]{weakness_id/category/status/question_ids/quote/reason/priority/task/pass_criteria}, clarified_points | 科研文档 | 已定义 |
| P07 | 成长 | 历史成长记录 | history, current, retests | baseline_only/changes/not_comparable/next_step | 科研文档 | 已定义 |
| P08 | 成长 | 个性化训练任务 | issues, target, daily_budget, days, resources, completed | tasks[]{day/weakness_id/module/minutes/action/deliverable/resource_ids/pass_criteria/retest_method}, backlog | 科研文档 | 已定义 |
| P09 | 成长 | 材料核验与独立复测（generate/evaluate） | phase, issue, old/new_sources, previous_qa, test, answer, hint_used | material_changes/material_status/test/verdict/quotes/remaining/next_action | 科研文档 | 已定义 |
| P10 | 训练闭环 | 循环训练调度（只出建议与文案） | report, issues, tasks, material_changes, retest_result, current_status, user_goal | next_action(8 枚举)/weakness_id/task_id/module/material_status/user_message/required_deliverables/call_module/ability_status_unchanged/reason | 02promt 2.3 | 已定义 |
| P11 | 英语 | 面试问题生成 | target, profile, projects, sources, asked, mode, difficulty, seconds_left | module/point_key/dimension/question/intent/source_ids/criteria/alternatives/difficulty/support_zh | 02promt 3.2 | 已定义 |
| P12 | 英语 | 回答分析与动态追问 | question, criteria, chain, transcript_original, answer, audio_evidence, hint_used, seconds_left, mode, skip | covered/missing/errors/uncertain/evidence_ids/language_feedback{5 项}/suggested_revision/action/reason/next_question | 02promt 3.3 | 已定义 |
| P13 | 综合素质 | 问题生成（行为型/情境型） | profile, confirmed_facts, target, sources, asked, mode, difficulty | module/point_key/dimension/question_type/question/intent/source_ids/criteria/alternatives/difficulty | 02promt 4.3 | 已定义 |
| P14 | 综合素质 | 回答分析与追问（STAR+反思） | question, question_type, dimension, criteria, chain, sources, answer, mode, seconds_left, hint_used, skip | covered/missing/errors/uncertain/behavior_evidence{6 项}/evidence_ids/action/reason/next_question | 02promt 4.4 | 已定义 |
| P15 | 专业知识 | 出题（知识点+画像+RAG 依据） | 画像, 知识点, 难度, RAG 结果, 来源, 历史 | question_id/module/point_id/difficulty/intent/criteria/source_ids/expected_knowledge/estimated_time | 任务书八-P01（映射） | 待确认编号 |
| P16 | 专业知识 | 回答分析（正确性/完整性/逻辑/深度/证据/表达） | question, criteria, chain, answer, hint_used | 回答质量/错误类型/薄弱知识点/建议追问方向 | 任务书八-P02（映射） | 待确认编号 |
| P17 | 策略层 | 正常模式追问策略（跨模块） | 模块分析结果, chain, used, 上限, 停止条件 | 是否追问/追问什么/是否结束（含结束原因） | 任务书八-P03（映射） | 待确认编号 |
| P18 | 策略层 | 压力模式追问策略（跨模块） | 同上 + 压力行为类型 | 同 P17（压力行为、挑战理由） | 任务书八-P04（映射） | 待确认编号 |
| P19 | 策略层 | 历史回答关联（矛盾/观点变化检测，须带历史证据） | 当前链 + 全场历史问答 | 观点变化/自相矛盾/概念不一致/证据 | 任务书八-P05（映射） | 待确认编号 |
| P20 | 画像 | 简历与个人画像解析 | 简历文本, 已有画像, 项目资料 | 画像结构化字段 + 待确认标记 + 证据关联 | 任务书八-P07（映射） | 待确认编号 |
| — | 后端服务 | 面试状态管理（题状态/追问次数/停止原因/剩余时间/随机压力事件调度） | — | — | 任务书八-P06 | 纯后端，不设 Prompt |
| — | 后端服务 | 多资料联合检索组织（禁止简单拼接） | — | — | 任务书八-P08 | 后端装配为主 |

## 4. 评分量表体系（5 套，`rubrics.py`）

等级标准（0～4）：0 核心错误或明确不会；1 仅触及主题；2 部分正确缺关键依据；3 满足本题要求；4 能解释依据、边界或替代方案。未考查/转写不清/证据不足 → null 并记 `null_reason`。

| 量表 | 维度与权重 | 特殊规则 |
|---|---|---|
| 专业知识 | 正确性 35 / 原理 25 / 完整性 15 / 迁移 15 / 表达 10 | 简单定义题不强求拓展 |
| 科研项目 | 动机 10 / 原理 20 / 选型 15 / 实验设计 20 / 结果分析 15 / 贡献与创新 10 / 拓展 10 | 同一链同维度只计一次 |
| 英语面试 | 内容 25 / 语法词汇 20 / 专业术语 20 / 流利度 20 / 发音可理解性 15 | 纯文本不评流利度/发音（最高覆盖率 65%）；语法错误不反推专业错误 |
| 综合素质 | 逻辑思辨与问题解决 25 / 沟通表达 20 / 团队协作与角色认知 20 / 自我认知与反思成长 20 / 责任意识与学术诚信 15 | 沟通表达不计英语语法发音；不按角色判断协作；不做人格推断 |
| 压力表现 | 逻辑一致 25 / 回应质疑 25 / 证据使用 20 / 纠错调整 15 / 表达清晰 15 | 压力分单列，不并入原模块总分；压力模式额外调用一次 P05 |

计分（程序侧）：`模块分 = 25 × Σ(有效维度权重×维度均值) ÷ Σ有效维度权重`；`覆盖率 = Σ有效权重 ÷ Σ全部权重`；无有效项 score=null 显示"待评估"。

## 5. 数据模型要点

- **迁移机制**：`schema.py` + `schema_migrations` 表；M000 = 现有 5 表 DDL 基线（幂等收编，不重建）；M001+ 增量。启动时执行。
- **用户体系（新增）**：`users(id, username UNIQUE, password_hash, role('student'/'admin'), created_at)`；存量 5 表迁移补 `user_id TEXT NOT NULL DEFAULT 'local'`；全部新表 `user_id NOT NULL REFERENCES users` + 复合索引；认证与归属校验见第 1 节。
- 新增业务表：`profiles`、`projects`、`project_materials`、`points`、`sessions`、`session_turns`、`turn_revisions`、`scores`、`weaknesses`、`training_tasks`、`retests`；阶段 5 增知识库表（documents/chunks/banks）。
- 枚举最终值：`module = 专业知识|科研项目|英语面试|综合素质`；`mode = 标准|深度|压力|专项|复测`（任务书"正常"=标准）。
- `session_turns` 增 `interaction_type`（文字/语音）、`followup_count`；`sessions` 增 `end_reason`；`weaknesses` 增 `next_action`。
- 追问上限默认：科研 2、标准 3、压力 4（`app_config.py` 按 (module, mode) 配置）；压力随机事件 10%～15%、单主问次数上限、不连续触发。
- 未知 null、无结果 []、时间 ISO 8601 带时区；学生端接口过滤 intent/criteria/内部评分。

## 6. API 面（总地图）

- **认证**：`POST /v1/auth/register`、`POST /v1/auth/login`（返回 JWT）；除 `/v1/auth/*` 与 `/v1/health` 外，个人数据接口一律要求 `Authorization: Bearer`。
- 阶段 0：`/v1/health`、`/v1/me/profile`、`/v1/projects*`、`/v1/projects/{id}/materials*`、`/v1/materials/{id}`、`/v1/sessions*`、`/v1/sessions/{id}/turns/{qid}`、`/v1/sessions/{id}/complete`。
- 后续阶段：`/v1/points*`、`/v1/sessions/{id}/next`、`/v1/sessions/{id}/report`（processing/ready/needs_review）、`/v1/training/tasks*` 与 `/v1/training/tasks/{id}/retests`、`/v1/training/cycle`、`/v1/knowledge/*` 与 `/v1/knowledge/sets*`、`/v1/banks/*`、`/v1/audio/uploads|/v1/audio/{id}|/v1/audio/tts`。
- 现有 `/v1/*`（chat/intel/imports/sources/library/studio/checklist/model/settings/search/settings 等）全部保留，外加认证与归属校验。
- 全部接口写入 `docs/后端API参考.md`（请求参数/响应结构/错误处理/调用示例四要素）；错误体 `{"detail": ...}`；越权 GET→404、写删→403。

## 7. 分阶段开发总计划

每阶段：实现 → 测试 → 汇报 → 等待确认 → 下一阶段。

| 阶段 | 名称 | 范围与交付物 | 主要验收 |
|---|---|---|---|
| 0 | 后端基础设施与多用户底座 | ① 迁移机制 + 全部新表（含 users、存量表 user_id 迁移）；② 认证：注册/登录/JWT/角色/归属校验中间件；③ 配置体系（APP_ENV 三级 + 生产启动校验）；④ db.py 双驱动抽象（SQLite 现行/PostgreSQL 目标）；⑤ storage.py 抽象（本地/对象存储接口）；⑥ 5 套量表；⑦ Prompt 注册表（P01～P14 全规格 + P15～P20 骨架）；⑧ Session/Turns 服务（追问链校验）；⑨ 材料服务；⑩ 异常/日志/API 规范/测试框架。**实施方案待确认后实施** | 迁移幂等（旧库数据原样带归属）；认证全链路（注册/登录/越权 404/403）；现有 25 测试全绿 + 新增测试全绿；配置分层测试（开发配置无法覆盖生产） |
| 1 | 01 信息情报中心验证 | 现有测试全量回归、01 验收清单逐项确认、缺口补齐；遗留数据归属策略落地 | 01 方案第五节验收清单通过；多用户下 01 数据互不可见 |
| 2 | 科研闭环（02 科研 + 03 成长） | 材料/简历解析（P20）→ P01 档案 → P02 追问点 → P03 首问 → P04 追问 → P05 评分 → P06 诊断 → P07 历史 → P08 任务 → P09 复测 → P10 闭环 | 达成"首轮联调目标"：一条完整可追溯科研问答链 + 诊断 + 任务 + 独立复测；材料/能力问题严格区分 |
| 3 | 英语面试（P11/P12） | P11 出题、P12 分析追问、language_feedback、audio_evidence 可空处理、英语量表入 P05 | 纯文本不评流利度/发音；追问按回答内容生成；转写与确认文本并存 |
| 4 | 综合素质面试（P13/P14） | 行为/情境出题、STAR+反思分析、behavior_evidence、综合素质量表入 P05 | 行为/情境不混淆；不做人格推断；P14 不直接出总分 |
| 5 | 专业知识 + RAG 知识库 | 知识点体系与题库表、多源资料管理（PPTX 决策）、预处理流水线、差异化切片、进程内向量检索（审计 C5）、多集合联合检索、检索溯源、P15/P16 | 教材上传→可检索；联合出题有真实依据；无依据明确标注不编造；RAG 测试通过 |
| 6 | 正常/压力策略层 | P17/P18 追问策略、P19 历史关联、随机压力事件调度、时间管理、停止机制与 end_reason | 压力跨模块且不产生第五模块；矛盾检测带历史证据；停止原因落库 |
| 7 | 语音交互（v1 文件上传模式） | 音频上传/命名空间存储、ASR/TTS Provider 抽象、转写确认与修订、语速参数、audio_evidence 通道；WebSocket 流式评估结论写入文档 | 转写与问答关联；未配置 ASR/TTS 文本降级；能力说明如实（不宣称未验证的实时/打断） |
| 8 | 双部署落地 | PostgreSQL 适配与迁移验证、对象存储接入、部署文档（`docs/部署指南.md`）、生产配置校验联测 | 同一套测试在 SQLite 与 PostgreSQL 双跑通过；本地/线上切换仅靠环境变量 |
| 9 | 联调验收与前端缺口清单 | 全量接口测试、Prompt 测试（正常+异常+事实不足+重试路径）、RAG 测试、语音测试、验收清单（02promt 第七节 11 条 + 跨模块规范第七节）；`docs/后端API参考.md` 完稿；**只读**审查前端输出《前端缺口清单》（含登录/注册页等新增项） | 全部验收清单通过；前端清单交付后等待确认再进入前端阶段 |

## 8. 关键设计决策清单（需用户确认）

- D1 认证实现：JWT 用 `PyJWT`（新增轻依赖）还是 stdlib HMAC 自实现（零依赖）；密码哈希用 stdlib `scrypt`（零依赖，推荐）还是 `argon2-cffi`。
- D2 Prompt 编号：任务书 P01～P08 映射为 P15～P20（见第 3 节），是否采纳。
- D3 向量检索：阶段 5 前出对比方案（SQLite 存向量 BLOB + 进程内余弦 / sqlite-vec 扩展 / 先关键词+规则、Embedding 后置），满足"不引入独立向量数据库"。
- D4 解析范围：是否新增 `python-pptx`；OCR 第一版明确不支持（扫描件提示转文本），是否接受。
- D5 语音：v1 文件上传模式（审计 3.2 评估结论），WebSocket 列为 v2 评估项、WebRTC 不做，是否确认。
- D6 遗留数据归属：存量 5 表数据迁到引导账号 `local`（不可登录）——是否由首个注册用户认领，还是仅作演示数据隔离保留。
- D7 新依赖批准清单（全部为新增、不影响现有锁定版本）：`PyJWT`（或零依赖替代）、`psycopg`（生产可选）、`boto3`（生产可选）、`python-pptx`（若 D4 批准）。

## 9. 测试与验收总则

- 分层：单元（schema/rubrics/prompts/服务校验/认证）→ 接口（TestClient + 临时 SQLite）→ 模块联调 → 全量回归；不依赖外网与真实密钥。
- Prompt 测试：每 Prompt ≥1 正常示例 + ≥1 异常示例 + 事实不足场景 + 输出校验失败重试路径。
- RAG 测试：单/多文件、多集合联合、关键词+语义、无关问题、无依据回答、来源追溯。
- 面试测试：三级难度、正常/压力追问、历史矛盾检测、提前/上限终止、多模块×多模式组合。
- 安全测试：越权 GET=404、写删=403、JWT 过期/篡改拒绝、密码哈希不可逆、日志无密钥无回答正文。
- 双跑测试：同一测试套件在 SQLite 与 PostgreSQL 上通过（阶段 8）。
- 总闸：每次提交 `uv run --frozen pytest -q` 全绿；`git diff` 不含 `web/**`、`llm.py`、`model_config.py`、`search_config.py`、`chat.py`（阶段 9 前）。
