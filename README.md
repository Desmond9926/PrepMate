# PrepMate

PrepMate 是一个面向高校学生的智能模拟面试与个人能力成长系统，围绕升学面试准备场景，提供科研项目深度追问、专业知识面试、综合素质面试、英语面试、语音交互及成长训练等能力。

> 当前仓库面向课程项目 Demo 与团队协作开发。部分功能依赖外部模型或语音服务，需由使用者在本机单独配置。

## 主要功能

- **科研项目面试**：导入个人科研项目材料，生成相关问题并开展多轮深度追问。
- **专业知识面试**：围绕专业知识进行问答、分析与后续追问。
- **综合素质面试**：支持行为类与情境类问题，并对回答进行结构化分析。
- **英语面试**：支持英文问题、英文回答分析及语言反馈。
- **语音交互**：支持录音上传、语音识别、转写确认、语音回答提交及问题语音播报。
- **个人成长中心**：结合训练表现形成能力诊断与后续训练安排。
- **用户认证与数据隔离**：支持注册、登录及用户数据归属校验。
- **资料与题库**：支持项目资料、面试材料及题库相关功能。公共资料与个人材料的最终产品交互以项目后续开发任务书为准。

## 技术栈

- **后端**：Python >=3.11、FastAPI、Pydantic、SQLite、Uvicorn、PyJWT
- **前端**：Vue 3、TypeScript、Vite、Element Plus
- **文本模型**：DeepSeek（通过本机模型设置配置）
- **语音识别**：SiliconFlow SenseVoice（通过本机语音设置配置）
- **语音合成**：edge-tts

## 项目结构

```text
PrepMate/
├── docs/                         # 项目方案、需求、架构与开发规范
├── intelligence/
│   ├── prompts/                  # 面试与分析 Prompt
│   ├── web/                      # Vue 前端
│   │   └── src/
│   ├── server.py                 # FastAPI 应用入口
│   ├── schema.py                 # SQLite 数据结构与迁移
│   ├── auth.py                   # 用户认证
│   ├── voice.py                  # ASR/TTS 与音频接口
│   ├── voice_config.py           # 语音服务配置
│   ├── start.ps1                 # 本地启动脚本
│   └── test_*.py                 # 自动化测试
└── README.md
```

## 环境要求

- Windows 10/11（当前启动脚本使用 PowerShell）
- Python 3.11 或更高版本
- Node.js 与 npm
- Git
- `uv`（按 `uv.lock` 安装 Python 依赖）

检查环境：

```powershell
python --version
node --version
npm --version
uv --version
```

## 获取项目

```powershell
git clone <仓库地址>
cd PrepMate
```

将 `<仓库地址>` 替换为项目维护者提供的 GitHub 仓库地址。

## 安装依赖

### 1. Python 依赖

```powershell
cd intelligence
uv sync --frozen --no-dev --link-mode copy
```

如需运行测试，再安装开发依赖：

```powershell
uv sync --frozen --link-mode copy
```

### 2. 前端依赖与构建

```powershell
cd web
npm ci
npm run build
```

`npm run build` 会先执行 TypeScript 类型检查，再由 Vite 构建前端静态文件。

## 启动项目

完成依赖安装与前端构建后，在 `intelligence` 目录执行：

```powershell
cd ..
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

启动成功后访问：

<http://127.0.0.1:8765/>

按 `Ctrl+C` 停止服务。

首次部署应先按上文安装依赖并构建前端。如果虚拟环境不存在，`start.ps1` 会尝试使用 `uv sync --frozen --no-dev --link-mode copy` 创建运行环境。

## 首次使用与服务配置

### 账号

1. 打开本地页面。
2. 注册账号并登录。
3. 使用个人账号进行面试训练和个人资料相关操作。

管理员权限应由项目维护者按项目约定授予，不要在代码中硬编码管理员身份或密码。

### 文本模型

在应用的模型设置中配置文本模型服务地址、模型名称及 API Key。具体参数以应用当前设置页面和后端配置校验为准。

### 语音识别（ASR）

在应用的语音设置中配置 SiliconFlow 服务。API Key 仅在本机配置，不应写入源码、文档或 Git 提交。

### 语音合成（TTS）

当前默认使用 `edge-tts` 在线音色合成。该服务依赖网络连接；网络不可用时，语音合成可能失败。

## 运行测试

在 `intelligence` 目录执行：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

也可以使用：

```powershell
uv run pytest -q
```

真实服务测试由环境变量显式控制，默认不会全部执行，以避免意外调用外部 API 或消耗额度。运行前请先阅读对应测试文件中的启用条件，并确认本机服务配置有效。

前端构建检查：

```powershell
cd web
npm run build
```

## 数据、密钥与安全注意事项

**严禁将 API Key、JWT 密钥、用户数据库、个人简历、录音文件或本机配置文件提交到 GitHub。**

- 不要把 API Key 写入 Python、Vue、Markdown、JSON 示例或测试代码。
- 不要把 `.env`、`*.dat`、SQLite 数据库、音频文件及本机数据目录加入提交。
- 不要提交 `.venv/`、`node_modules/`、前端构建产物 `dist/` 和缓存目录。
- 模型与语音服务的密钥应通过应用设置或本机环境配置提供。
- 分享日志或截图前，检查是否包含 Authorization 请求头、Token、API Key、个人资料或本机路径。
- 如果密钥曾经被提交、公开或发送给不应接触的人，应立即在对应服务平台撤销并重新生成；仅从当前文件删除并不能清除 Git 历史中的泄漏。

`.gitignore` 只能帮助排除常见本机数据和密钥文件，并不是安全边界。每次提交前仍应检查暂存区：

```powershell
git status --short
git diff --cached --check
git diff --cached --name-only
```

## 团队协作建议

1. 克隆仓库后先阅读 `docs/PrepMate_开发总任务书.md`。
2. 阅读 `docs/specs/` 中与当前开发阶段相关的设计和审计文档。
3. 每位成员从最新团队开发分支创建自己的功能分支。
4. 一个分支尽量只处理一个明确功能，完成后通过 Pull Request 合并。
5. 不要提交个人数据库、密钥、录音、简历或其他用户数据。
6. 合并前运行相关自动化测试与前端构建检查。

## 文档入口

建议优先阅读：

- `docs/PrepMate_开发总任务书.md`
- `docs/PrepMate_01信息情报中心实施方案.md`
- `docs/PrepMate_科研追问与个人能力成长中心设计及Prompt (1).md`
- `docs/PrepMate_跨模块数据需求与接口交付规范.md`
- `docs/specs/08_现有后端代码审计.md`
- `docs/specs/10_第三阶段前端改造方案.md`

## 免责声明

本项目为课程与团队开发 Demo。外部模型、语音服务的可用性、调用额度、数据处理方式及服务条款以对应服务提供方为准。请勿上传未经授权的个人信息或敏感材料。
