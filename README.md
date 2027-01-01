# PrepMate

PrepMate 是一个面向高校学生的智能模拟面试与个人能力成长系统，围绕升学面试准备场景，提供科研项目深度追问、专业知识面试、专业素养面试、英语面试、语音交互及成长训练等能力。

> 当前仓库面向课程项目 Demo 与团队协作开发。部分功能依赖外部模型或语音服务，需由使用者在本机单独配置。

## 主要功能

主问题从[面试题](intelligence/fixed_questions.py)随机抽取且场内不重复。追问由文本模型结合当前问题、作答和面试模式动态生成。可跳过当前题组，面试结束后可使用文本模型生成报告。

- **专业知识**：过拟合、反向传播与优化器、类别不平衡下的评价指标。
- **专业素养**：美国大学生数学建模竞赛中的团队协作、限时决策与赛后反思。
- **英语面试**：研究兴趣、项目贡献、英文解释专业概念。
- **科研经历**：PrepMate 智面知识库的知识点划分、检索单元设计与来源核验。需上传含该项目的简历并确认项目内容。
- **语音交互**：支持录音上传、语音识别、转写确认、语音回答提交及问题语音播报。
- **个人成长中心**：结合训练表现形成能力诊断与后续训练安排。
- **用户认证与数据隔离**：支持注册、登录及用户数据归属校验。
- **资料与题库**：支持项目资料、面试材料及题库相关功能。导入题库不会替换面试主问题。

## 技术栈

- **后端**：Python >=3.11、FastAPI、Pydantic、SQLite、Uvicorn、PyJWT
- **前端**：Vue 3、TypeScript、Vite、Element Plus
- **文本模型**：DeepSeek（通过本机模型设置配置）
- **语音识别**：阿里云百炼 Qwen-Audio-4-ASR 实时识别或 SiliconFlow SenseVoice 提交后识别
- **语音合成**：edge-tts

## 项目结构

```text
PrepMate/
├── docs/                         # 信息检索示例数据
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

登录后打开「语音设置」。选择「阿里云百炼 · 实时识别（北京）」，填入业务空间 ID 和同地域 API Key，保存后即可边录边转写中英文。实时模式从录音开始就发送音频。也可选择 SiliconFlow，在提交后转写。API Key 仅在本机配置，不应写入源码、文档或 Git 提交。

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

## 免责声明

本项目为课程与团队开发 Demo。外部模型、语音服务的可用性、调用额度、数据处理方式及服务条款以对应服务提供方为准。请勿上传未经授权的个人信息或敏感材料。
