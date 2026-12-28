"""配置基础设施测试：开发默认值、生产强制校验、JWT 密钥持久化、追问上限。"""

import pytest

import app_config


def test_dev_defaults(monkeypatch, tmp_path):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("PREPMATE_DB", raising=False)
    assert app_config.app_env() == "development"
    assert app_config.db_path().name == "prepmate.sqlite3"


def test_app_env_validation(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    with pytest.raises(app_config.ConfigError):
        app_config.app_env()


def test_dev_jwt_secret_persists_per_machine(monkeypatch, tmp_path):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    monkeypatch.setattr(app_config, "_jwt_cache", None)
    first = app_config.jwt_secret()
    assert len(first) == 64  # 32 字节 hex
    second = app_config.jwt_secret()
    assert first == second
    assert (tmp_path / "jwt.dat").read_text(encoding="utf-8") == first


def test_production_requires_env_secret(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("PREPMATE_JWT_SECRET", raising=False)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    monkeypatch.setattr(app_config, "_jwt_cache", None)
    with pytest.raises(app_config.ConfigError):
        app_config.jwt_secret()
    monkeypatch.setenv("PREPMATE_JWT_SECRET", "x" * 20)  # 过短
    with pytest.raises(app_config.ConfigError):
        app_config.jwt_secret()
    monkeypatch.setenv("PREPMATE_JWT_SECRET", "s" * 48)
    assert app_config.jwt_secret() == "s" * 48
    app_config.validate_production()  # 不抛错


def test_token_ttl_clamped(monkeypatch):
    monkeypatch.delenv("PREPMATE_TOKEN_TTL_HOURS", raising=False)
    assert app_config.token_ttl_hours() == 24.0
    monkeypatch.setenv("PREPMATE_TOKEN_TTL_HOURS", "0.01")
    assert app_config.token_ttl_hours() == 0.25
    monkeypatch.setenv("PREPMATE_TOKEN_TTL_HOURS", "99999")
    assert app_config.token_ttl_hours() == 720.0
    monkeypatch.setenv("PREPMATE_TOKEN_TTL_HOURS", "abc")
    assert app_config.token_ttl_hours() == 24.0


def test_followup_limits():
    assert app_config.followup_limit("科研项目", "标准") == 2
    assert app_config.followup_limit("科研项目", "压力") == 4
    assert app_config.followup_limit("专业知识", "标准") == 3
    assert app_config.followup_limit("英语面试", "压力") == 4
    assert app_config.followup_limit("综合素质", "深度") == 3
