"""迁移机制测试：全新库建表、旧库数据保留与归属、幂等、备份时机。"""

import sqlite3

import pytest

import app_config
import schema

EXPECTED_TABLES = {
    "chats", "turns", "editions", "progress", "intel_items",
    "schema_migrations", "users", "profiles", "projects", "project_materials",
    "points", "sessions", "session_turns", "turn_revisions",
    "scores", "weaknesses", "training_tasks", "retests",
    "question_banks", "bank_questions",
}


def connect(path):
    con = sqlite3.connect(path, timeout=5)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def make_legacy_db(path):
    """模拟旧版代码启动后留下的数据库（5 张表 + 数据，无 user_id、无迁移记录）。"""
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE chats(id TEXT PRIMARY KEY, center TEXT NOT NULL, title TEXT NOT NULL, updated TEXT NOT NULL);
        CREATE TABLE turns(id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
            message TEXT NOT NULL, reply TEXT NOT NULL, created TEXT NOT NULL);
        CREATE INDEX turns_by_chat ON turns(chat_id,id);
        CREATE TABLE editions(id TEXT PRIMARY KEY, doc TEXT NOT NULL, version INTEGER NOT NULL,
            fingerprint TEXT NOT NULL, meta TEXT NOT NULL, blocks TEXT NOT NULL,
            reviews TEXT, created_at TEXT NOT NULL, reviewed_at TEXT, UNIQUE(doc,version));
        CREATE TABLE progress(source_id TEXT PRIMARY KEY, done INTEGER NOT NULL CHECK(done IN (0,1)));
        CREATE TABLE intel_items(id INTEGER PRIMARY KEY AUTOINCREMENT,
            fingerprint TEXT NOT NULL UNIQUE, message TEXT NOT NULL, reply TEXT NOT NULL,
            created TEXT NOT NULL, favorite INTEGER NOT NULL DEFAULT 0 CHECK(favorite IN (0,1)));
        """
    )
    con.execute("INSERT INTO chats VALUES ('c1','intel','旧对话','2026-01-01T00:00:00+00:00')")
    con.execute("INSERT INTO turns VALUES (1,'c1','旧问题','{}','2026-01-01T00:00:00+00:00')")
    con.execute("INSERT INTO editions VALUES ('e1','doc1',1,'fp','{}','[]',NULL,'2026-01-01T00:00:00+00:00',NULL)")
    con.execute("INSERT INTO progress VALUES ('src:1',1)")
    con.execute("INSERT INTO intel_items(fingerprint,message,reply,created,favorite) "
                "VALUES ('ifp','旧情报','{}','2026-01-01T00:00:00+00:00',1)")
    con.commit()
    con.close()


def test_fresh_database_creates_all_tables_and_system_account(tmp_path):
    db_path = tmp_path / "fresh.sqlite3"
    con = connect(db_path)
    applied = schema.migrate(con)
    assert applied == [v for v, _, _ in schema.MIGRATIONS]
    tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert EXPECTED_TABLES <= tables
    user = con.execute("SELECT * FROM users WHERE id='local'").fetchone()
    assert user["role"] == "system" and user["password_hash"] is None
    assert con.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == len(schema.MIGRATIONS)
    con.close()


def test_legacy_data_preserved_and_owned_by_local(tmp_path):
    db_path = tmp_path / "legacy.sqlite3"
    make_legacy_db(db_path)
    con = connect(db_path)
    applied = schema.migrate(con, db_path=db_path)
    assert applied
    # 数据逐条保留
    assert con.execute("SELECT title FROM chats WHERE id='c1'").fetchone()["title"] == "旧对话"
    assert con.execute("SELECT message FROM turns WHERE id=1").fetchone()["message"] == "旧问题"
    assert con.execute("SELECT fingerprint FROM editions WHERE id='e1'").fetchone()["fingerprint"] == "fp"
    assert con.execute("SELECT done FROM progress WHERE source_id='src:1'").fetchone()["done"] == 1
    assert con.execute("SELECT favorite FROM intel_items WHERE fingerprint='ifp'").fetchone()["favorite"] == 1
    # 归属补到系统账号
    for table in ("chats", "turns", "editions", "progress", "intel_items"):
        assert con.execute(f"SELECT user_id FROM {table} LIMIT 1").fetchone()[0] == "local"
    # 执行前已自动备份
    assert len(list(tmp_path.glob("legacy.sqlite3.*.bak"))) == 1
    con.close()


def test_migrate_is_idempotent_and_no_redundant_backup(tmp_path):
    db_path = tmp_path / "idem.sqlite3"
    con = connect(db_path)
    assert schema.migrate(con, db_path=db_path)
    assert schema.migrate(con, db_path=db_path) == []
    assert len(list(tmp_path.glob("idem.sqlite3.*.bak"))) == 1
    con.close()


def test_no_backup_when_db_file_missing(tmp_path):
    """全新数据库（迁移前文件不存在或无历史数据）不做备份。"""
    db_path = tmp_path / "missing.sqlite3"
    con = connect(db_path)
    assert schema.migrate(con)  # 未传 db_path = 全新库，不备份
    assert list(tmp_path.glob("missing.sqlite3.*.bak")) == []
    con.close()


def test_migration_failure_rolls_back_and_retryable(tmp_path):
    db_path = tmp_path / "rollback.sqlite3"
    con = connect(db_path)
    # 预置缺 user_id 列的 projects 表，使 M002 的索引创建失败
    con.execute("CREATE TABLE projects(id INTEGER PRIMARY KEY, public_id TEXT)")
    con.commit()
    with pytest.raises(sqlite3.OperationalError):
        schema.migrate(con, db_path=db_path)
    applied = {row[0] for row in con.execute("SELECT version FROM schema_migrations")}
    assert "M000" in applied and "M001" in applied
    assert "M002" not in applied  # 失败迁移整体回滚，未留下半成品记录
    # 可重复执行（幂等重试），仍失败在同一处
    with pytest.raises(sqlite3.OperationalError):
        schema.migrate(con, db_path=db_path)
    con.close()
