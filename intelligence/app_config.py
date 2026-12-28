"""应用配置：代码默认值 < 环境变量（开发默认生成本机密钥；生产强制环境变量）。

原则：开发环境配置不得覆盖生产环境；生产缺失必要配置时拒绝启动。
"""

import os
import secrets
from pathlib import Path


class ConfigError(RuntimeError):
    """配置缺失或不合法。"""


ROOT = Path(__file__).resolve().parent


def app_env() -> str:
    value = os.getenv("APP_ENV", "development").strip().lower()
    if value not in ("development", "production"):
        raise ConfigError("APP_ENV 只能是 development 或 production")
    return value


def db_path() -> Path:
    return Path(os.getenv("PREPMATE_DB") or ROOT / "prepmate.sqlite3")


# 开发环境的本机持久 JWT 密钥（按操作系统用户目录隔离，仅本地演示用）；
# 生产环境必须改用 PREPMATE_JWT_SECRET 环境变量，绝不回落到开发默认值。
JWT_FILE = (
    Path(os.getenv("LOCALAPPDATA") or Path.home() / ".config") / "PrepMate" / "jwt.dat"
)
_jwt_cache: str | None = None


def jwt_secret() -> str:
    global _jwt_cache
    if app_env() == "production":
        value = os.getenv("PREPMATE_JWT_SECRET", "")
        if len(value) < 32:
            raise ConfigError(
                "生产环境必须设置 PREPMATE_JWT_SECRET（至少 32 字符），拒绝使用开发默认密钥"
            )
        return value
    if _jwt_cache is None:
        try:
            data = JWT_FILE.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            JWT_FILE.parent.mkdir(parents=True, exist_ok=True)
            data = secrets.token_hex(32)
            JWT_FILE.write_text(data, encoding="utf-8")
        if len(data) < 32:
            raise ConfigError("本机 JWT 密钥文件异常，请删除后重试")
        _jwt_cache = data
    return _jwt_cache


def token_ttl_hours() -> float:
    try:
        return max(0.25, min(float(os.getenv("PREPMATE_TOKEN_TTL_HOURS", "24")), 720.0))
    except ValueError:
        return 24.0


# 密码哈希参数（hashlib.scrypt）
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1

# 追问上限默认值：科研项目 2（设计文档）、压力模式 4、其余标准 3（02（2）任务书）
def followup_limit(module: str, mode: str) -> int:
    if mode == "压力":
        return 4
    if module == "科研项目":
        return 2
    return 3


# P02 追问点候选数上限（由配置提供，设计文档输入 limit）
POINTS_LIMIT = 6

# 专业知识考察范围（《02（2）(1).docx》第 5.1 节）
KNOWLEDGE_SCOPE = [
    "人工智能基础",
    "机器学习",
    "深度学习",
    "CNN、RNN、LSTM",
    "Attention、Transformer",
    "BERT、GPT",
    "自然语言处理",
    "计算机网络",
    "数据结构与算法",
    "数学基础",
]

# 压力模式随机事件（打断/沉默）概率，任务书建议 10%–15%
PRESSURE_EVENT_PROBABILITY = 0.12

# 每道主问题随机压力事件次数上限（任务书 6.2：每道主问题设置随机事件次数上限）
PRESSURE_EVENTS_PER_QUESTION_MAX = 2

# 面试默认总时长（分钟）：未显式设置时长时使用（任务书 7.1 可选面试时长）
DEFAULT_INTERVIEW_MINUTES = 30

# 知识库切片参数（任务书 3.2E：参数可配置，通过检索实验确定，不写死为最优值）
KNOWLEDGE_CHUNK_SIZE = 800
KNOWLEDGE_CHUNK_OVERLAP = 100
KNOWLEDGE_SEARCH_LIMIT = 8


def validate_production() -> None:
    """生产环境启动前校验必要配置，缺失即抛 ConfigError。"""
    if app_env() == "production":
        jwt_secret()
