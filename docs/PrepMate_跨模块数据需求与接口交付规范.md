# PrepMate 智面｜跨模块数据需求与接口交付规范

配套《科研追问与个人能力成长中心设计及 Prompt》 · v1.0 联调建议稿

适用范围为 AI 专业保研模拟面试。沿用原稿 P01～P09 和第 4.1 节字段。接口路径、角色分配和枚举值供小组开发前确认，未对接实际后端。按功能列出责任，同一位同学可以兼任多个角色。

## 1. 组员先看这里

**首轮联调目标**是让一名学生完成一组主问和追问，查看一条有原话依据的诊断，领取任务并接受一道新题复测。每位同学先交脱敏 JSON 样例，其他模块就能并行开发。

| 功能负责人 | 需要交付给科研与成长中心的内容 | 交付时机 | 第一批样例 |
|---|---|---|---|
| 01 信息情报 | 目标信息、政策、教材、导师论文的检索片段及出处 | 确定目标后、出题前、生成训练计划前 | 一条专业知识片段、一条导师论文片段、一次空检索 |
| 个人档案与材料解析 | 用户标识、项目归属、按页或段落拆分的材料原文、版本、个人确认内容 | 上传、纠错或补交材料后 | 同一项目新旧两版报告，另附一份简历 |
| 02 公共面试流程 | 场次、题号、追问关系、模式、剩余时间、是否提示或跳过、完成信号 | 每轮提交后及整场结束时 | 一道主问和两道追问，含一次跳过 |
| 02 专业知识 | 题干、考点、意图、难度、评分要点、依据和学生原话 | 出题时保存题目，作答后补回答 | 一组完整答案和一组部分正确答案 |
| 02 英语面试 | 英文原题、英文原始转写、修订记录、可用的音频分析 | 作答后，异步音频分析完成时更新 | 一条有音频证据、一条纯文本 |
| 02 压力面试 | 原业务模块、质疑对象、触发追问的题号、是否提示 | 每轮追问后 | 一条被质疑后主动纠错的记录 |
| 公共后端与前端 | 用户隔离、数据存取、目标日期和时间预算表单、按 ID 回查、复测入口 | 建档、面试结束、打开报告及复测时 | 两个测试账户，至少一个有历史场次 |
| 02 科研＋03（本部分） | P01～P04 项目画像、追问决策，P05～P09 评分、诊断、历史、计划和复测 | 依次消费上游数据，向 02 返回专项任务 | 一条从项目材料到独立复测的完整记录 |

**交接边界。** 其他出题同学负责提供“问了什么、为什么问、什么回答可以接受、学生实际说了什么”。03 统一计算分数和更新状态。个人档案同学提供脱敏原文及定位，科研负责人完成项目语义分析。由公共后端分配持久 ID，模型返回的临时编号须映射后再入库。

## 2. 数据怎样传递

| 顺序 | 调用方 → 提供方 | 建议服务接口 | 返回结果与用途 |
|---|---|---|---|
| 1 | 02/03 → 档案 | GET /v1/me/profile | 目标、日期、预算、项目和已确认事实 |
| 2 | 02/03 → 01 或材料服务 | POST /v1/sources/search | 指定项目、版本、资料类型和查询内容，返回片段 |
| 3 | 02 → 后端 | POST /v1/sessions | 创建场次，返回 session_id |
| 4 | 02 → 后端 | PUT /v1/sessions/{session_id}/turns/{question_id} | 首次保存题目，提交时更新同一条记录 |
| 5 | 02 → 03 | POST /v1/sessions/{session_id}/complete | 提交最终版本和预期题数，触发统一评价 |
| 6 | 03 → 后端 | GET /v1/sessions/{session_id}/turns | 返回完整有序问答及评分依据，仅服务端可读 |
| 7 | 前端 → 03 | GET /v1/sessions/{session_id}/report | 返回生成状态、可公开的评分、依据、薄弱点和任务 |
| 8 | 02 → 03 | GET /v1/training/tasks/{task_id} | 加载专项训练目标、历史考点和复测要求 |
| 9 | 02 → 03 | POST /v1/training/tasks/{task_id}/retests | generate 创建新题，evaluate 提交作答并更新档案 |

具体采用函数调用或 HTTP 均可。身份由后端登录态确定，后端核验资料、项目、场次与任务均属于当前用户。不得仅凭请求传入的 user_id 授权。客户端不直接调用含内部评分标准的接口。

## 3. 上游字段字典

约定“必填”表示缺失时不能完成该步，“条件”表示满足对应条件才需要，“可选”表示缺失时有明确降级方式。未知值用 null，已查询但没有结果用 []，不得用 0 代表未知。时间戳采用带时区的 ISO 8601，时长字段注明单位。

### 3.1 档案和资料

| 字段 | 类型 | 要求 | 谁提供、如何处理 |
|---|---|---|---|
| user_id | string | 必填 | 后端从登录态注入，用于历史归属 |
| target | object | 可选 | 档案提供 school、college、major、direction、mentor；缺失时按 AI 通用保研训练 |
| interview_date | string | 条件 | 学生填写 YYYY-MM-DD，缺失时只列待办，不虚构倒计时 |
| daily_budget | integer | 条件 | 学生填写每日可用分钟，0 表示当天不安排；未知时暂不排期 |
| project_id | string | 条件 | 科研场次必填；多个项目先让学生选择或确认 |
| confirmed_facts | array | 可选 | 学生确认的职责或修订内容，保留确认时间与原字段 |
| source_id | string | 必填 | 检索服务分配的片段 ID，新版本用新 ID，旧引用仍可回查 |
| document_id / version | string / integer | 必填 | 上传或收录服务提供，同一文档版本递增 |
| kind | string | 必填 | resume、report、paper、mentor_paper、textbook、policy、note |
| filename / locator / text | string | 必填 | 文件名或网页标题、页码或段落、片段原文，表格保留表头和单位 |
| url / published_at | string | 可选 | 01 提供公开资料链接和发布日期；年份未知时不得认定为当年政策 |
| source.project_id | string 或 null | 条件 | 个人项目材料须明确归属，公共教材或论文可为空 |

检索请求字段为 project_id、query、kinds、version、limit。查询当前版时 version 可为空，实际返回版本不得为空。按 source_ids 回查原文时必须命中原版本。资料为空可请求学生口述项目并确认，标记为个人自述。

### 3.2 02 所有面试模块共用记录

| 字段 | 类型 | 要求 | 产生者与规则 |
|---|---|---|---|
| session_id / question_id | string | 必填 | 后端分配，联合唯一 |
| module / mode | string | 必填 | 02 传专业知识、科研项目或英语面试；模式为标准、深度、压力、专项或复测 |
| chain_id / parent_id | string / string 或 null | 必填 | 主问 parent_id=null，追问引用同场同链上一题，链号不变 |
| point_id / dimension | string | 必填 | 出题模块提供稳定考点编号与原稿量表维度，改写题沿用考点编号 |
| question / intent | string | 必填 | 原题和考查意图，内部意图不展示给学生 |
| difficulty | integer | 必填 | 建议 1 基础、2 理解、3 应用、4 分析、5 迁移，历史比较使用同一尺度 |
| criteria / alternatives | string[] | 必填 / 可选 | 出题方给可核验的关键要点及等价表述，开放题列评价条件 |
| source_ids | string[] | 必填 | 来源片段 ID，可为空并说明依据缺失，不得伪造出处 |
| answer_status / answer | string / string 或 null | 必填 | pending、answered、skipped、unusable；已回答须含原话，跳过及不可用不按答错处理 |
| hint_used | boolean | 必填 | 是否已提供实质性提示，单纯要求澄清不算提示 |
| timestamp / response_duration | string / number | 必填 / 可选 | 记录更新时间、作答秒数，缺失时不推断流利度 |
| rubric_version / revision | string / integer | 必填 | 量表版本和本轮记录修订号；纠正转写后保留旧值并递增修订号 |
| audio_evidence | object 或 null | 条件 | 英语模块可传分析来源、有效时长、停顿及发音证据；只有文本时传 null |
| transcript_original | string | 条件 | 语音题保留原始转写，answer 使用学生确认文本 |
| challenge_reason | string | 条件 | 压力模式说明质疑哪一项说法，关联 parent_id |

02 运行时另传 seconds_left、skip。used 从同链已完成追问数计算，max_followups 由配置提供，默认 2。followup_depth 从主问 0 开始计算。压力面试如有独立入口，也保留原业务模块，压力分单列。

## 4. 九组 Prompt 的变量由谁填

下表按原模板的变量名列出。后端负责组装对象，组员只需提供自己维护的数据。模型输出按原稿第 5、6 节解析。

| 编号 | 从其他模块读取 | 科研与成长中心内部生成或装配 |
|---|---|---|
| P01 项目解析 | sources、confirmed_facts | old_profile 首次为空，后续读取上一版 |
| P02 追问点 | sources、target | project 取 P01 确认档案，weaknesses 取历史 P06，limit 由配置提供 |
| P03 主问 | references 取专业资料，mentor_sources 取导师资料，mode 取场次 | project、points 取 P01/P02，asked 取当前场次已问列表 |
| P04 动态追问 | chain、sources、seconds_left、mode、skip | point 合并考点与本题标准，used、max_followups 按同链记录及配置计算 |
| P05 评分 | module、chains、sources、audio_evidence | rubric 按模块和量表版本加载，压力模式额外调用一次 |
| P06 诊断 | chains | profile 取已确认档案，items 取 P05，previous_issues 取历史问题 |
| P07 历史 | 后端提供已授权的场次与复测记录 | history 不含本场，current 取本场评价，retests 取已完成 P09 |
| P08 计划 | target、daily_budget、resources、completed | issues 取 P06，days 按目标日期与学生当地日期计算，日期已过则暂停排期 |
| P09 复测 | old_sources、new_sources、answer、hint_used | phase、issue、previous_qa、test 由任务服务提供。generate 阶段 test 和 answer 为空，evaluate 读取冻结的 test |

## 5. 03 需要回传什么

| 对象和接收方 | 必填字段及类型 | 时机与限制 |
|---|---|---|
| 评分报告 → 前端 | session_id、status 字符串，score 数值或 null，coverage 数值 0～1，items、unassessed 数组 | 结束后返回 processing、ready 或 needs_review；单项附等级、题号和原话 |
| 薄弱点 → 02 与前端 | weakness_id、point_id、category、status、priority、reason 字符串，question_ids、pass_criteria 数组 | 对应项目另附 project_id。状态采用待确认、已确认、待复测、已改善。材料任务单列 |
| 历史变化 → 前端 | baseline_only 布尔值，changes、not_comparable 数组 | 首次仅建立基线，后续变化引用前后场次和题号 |
| 训练任务 → 02 | task_id、weakness_id、module、action、deliverable 字符串，minutes 整数，pass_criteria 数组 | 任务保存后返回。跨模块训练保留原弱项 ID，另记目标模块 |
| 复测 → 02 与档案 | test_id、task_id、question 字符串，hint_used 布尔值，verdict 字符串或 null | 出题阶段 verdict 为空；判定后区分独立达标、部分达标、未达标、待核验 |

**评分与状态约束。** 按原稿量表对同链同维度只计一次。跳过、转写不可用、缺少必要依据时标为未评价。有效覆盖率为已评价项权重占比。无有效项时 score=null。上传新材料只改变材料状态。完成练习后进入待复测，独立回答等价新题且达标才更新为已改善。前端面试期间只获取当前题目与必要标识，不传内部评分要点。

## 6. 可复制的联调样例

以下为同一名模拟学生的一条完整记录。示例省略登录凭证，来源与问答仅供联调。对象按所属服务分别传递，不要求客户端一次提交全部内容。

### A. 材料服务返回

```json
{"user_id":"U01","project_id":"A01","target":{"major":"人工智能"},"daily_budget":30,"sources":[{"source_id":"D01","document_id":"R01","version":1,"project_id":"A01","kind":"report","filename":"模拟研究报告","locator":"第3页表1","text":"跨域 EER（%）为 Baseline 25.18，RDL 23.52。"}]}
```

### B. 02 提交完整问答链

```json
{
  "session_id":"S01","project_id":"A01","module":"科研项目","mode":"压力","rubric_version":"v1",
  "turns":[
    {"question_id":"Q01","chain_id":"C01","parent_id":null,"point_id":"K01","dimension":"实验设计","difficulty":4,"question":"你怎样判断提升来自解耦模块？","intent":"考查实验归因","criteria":["隔离目标变量"],"source_ids":["D01"],"answer_status":"answered","answer":"跨域 EER 降了1.66个百分点。","hint_used":false,"timestamp":"2026-12-24T14:00:00+08:00","revision":1,"challenge_reason":"核查性能提升的原因"},
    {"question_id":"Q02","chain_id":"C01","parent_id":"Q01","point_id":"K01","dimension":"实验设计","difficulty":4,"question":"如果训练策略也改了，如何区分两项改动的作用？","intent":"确认控制变量能力","criteria":["提出单变量对照","说明固定条件"],"source_ids":["D01"],"answer_status":"answered","answer":"两个模型的结果比一下就行。","hint_used":false,"timestamp":"2026-12-24T14:01:00+08:00","revision":1,"challenge_reason":"只说明了结果差异，尚未解释归因"}
  ]
}
```

### C. 03 生成诊断与任务

```json
{
  "session_id":"S01","status":"ready","score":25,"coverage":0.2,
  "items":[{"chain_id":"C01","dimension":"实验设计","level":1,"quotes":[{"question_id":"Q02","text":"两个模型的结果比一下就行。"}]}],
  "unassessed":["动机","原理","选型","结果分析","贡献与创新","拓展"],
  "issue":{"weakness_id":"W01","project_id":"A01","point_id":"K01","category":"实验设计","status":"已确认","priority":"高","question_ids":["Q01","Q02"],"reason":"经澄清后仍未说明如何区分两项改动的作用。","pass_criteria":["指出目标变量","说明保持不变的条件"]},
  "task":{"task_id":"T01","weakness_id":"W01","module":"科研项目","minutes":15,"action":"设计一组只改变解耦模块的对照实验","deliverable":"一张变量对照表","pass_criteria":["指出目标变量","说明保持不变的条件"]}
}
```

这里只评了权重为 20% 的实验设计，1 级换算为 25 分。页面显示“实验设计 25 分，科研量表覆盖 20%”，不能显示“科研综合能力 25 分”。压力量表另行评估。

### D. P09 复测结果示例

```json
{"phase":"evaluate","test_id":"V01","task_id":"T01","weakness_id":"W01","question":"新模型同时更换编码器并增加数据增强，如何单独检验增强效果？","answer":"固定编码器、数据划分和训练预算，只改变是否启用数据增强，使用相同评测方式。","hint_used":false,"verdict":"独立达标","status":"已改善","material_status":"尚未补充原项目实验结果"}
```

## 7. 异常处理与验收

| 联调情形 | 预期结果 |
|---|---|
| 无导师论文或政策年份未知 | 继续以学生项目出题，不声称导师偏好或当年政策 |
| 缺少评分要点或原文无法回查 | 标记受影响项待核验，保留其他可评分项 |
| 父题不存在、跨场次引用或链条循环 | 拒绝该记录，返回错误字段及关联题号 |
| 同一题重复提交 | 同一题号和修订号不重复计数。相同版本内容冲突时要求核对 |
| 结束信号先于最后一题到达 | 对照预期题数和 pending 项，等待补齐后再生成报告 |
| 回答修订或音频分析迟到 | 生成新版评价，保留原记录，避免重复建立任务 |
| 纯文本英语回答 | 发音及流利度不评分，该量表最高覆盖率为 65% |
| 学生跳过、转写失败或主动纠错 | 区分三者，前两者不直接计零，纠错保留前后原话 |
| 上传新文件但没有复测 | 材料状态可变，能力不自动记为已改善 |
| 无历史、无每日预算 | 展示首次基线与任务清单，不生成虚假趋势或排期 |
| 使用另一账户查询 S01 | 不返回题目、资料或评分，日志避免写入完整简历和音频 |