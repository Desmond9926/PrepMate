"""数据库迁移机制：增量迁移 + 执行前自动备份。仅 SQLite（PostgreSQL 适配在阶段 8）。

约定：
- M000 为现有五张表 DDL 基线（原样收编，幂等，不重建、不动数据）；
- 每个迁移在独立事务中执行，与记录写入 schema_migrations 同事务，失败自动回滚；
- 存在待执行迁移且数据库文件已存在时，先自动备份（prepmate.sqlite3.<时间戳>.bak）；
- 只增不改，不做 down 迁移。
"""

import shutil
from datetime import UTC, datetime
from pathlib import Path

MIGRATIONS = []


def now():
    return datetime.now(UTC).isoformat()


def migration(version, description):
    def register(fn):
        MIGRATIONS.append((version, description, fn))
        return fn

    return register


def _has_column(con, table, column):
    return any(row[1] == column for row in con.execute(f"PRAGMA table_info({table})"))


@migration("M000", "基线：现有五张表（chats/turns/editions/progress/intel_items）原样收编")
def m000_baseline(con):
    con.execute(
        """CREATE TABLE IF NOT EXISTS chats (
            id TEXT PRIMARY KEY, center TEXT NOT NULL, title TEXT NOT NULL, updated TEXT NOT NULL
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS turns (
            id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
            message TEXT NOT NULL, reply TEXT NOT NULL, created TEXT NOT NULL
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS turns_by_chat ON turns(chat_id,id)")
    con.execute(
        """CREATE TABLE IF NOT EXISTS editions (
            id TEXT PRIMARY KEY, doc TEXT NOT NULL, version INTEGER NOT NULL,
            fingerprint TEXT NOT NULL, meta TEXT NOT NULL, blocks TEXT NOT NULL,
            reviews TEXT, created_at TEXT NOT NULL, reviewed_at TEXT,
            UNIQUE(doc,version)
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS progress (
            source_id TEXT PRIMARY KEY, done INTEGER NOT NULL CHECK(done IN (0,1))
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS intel_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fingerprint TEXT NOT NULL UNIQUE,
            message TEXT NOT NULL, reply TEXT NOT NULL, created TEXT NOT NULL,
            favorite INTEGER NOT NULL DEFAULT 0 CHECK(favorite IN (0,1))
        )"""
    )


@migration("M001", "用户体系：users 表、系统账号 local、存量五表 user_id 归属")
def m001_users(con):
    con.execute(
        """CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT,
            role TEXT NOT NULL DEFAULT 'student' CHECK(role IN ('system','student','admin')),
            created_at TEXT NOT NULL
        )"""
    )
    con.execute(
        "INSERT OR IGNORE INTO users(id, username, password_hash, role, created_at) "
        "VALUES ('local','local',NULL,'system',?)",
        (now(),),
    )
    for table in ("chats", "turns", "editions", "progress", "intel_items"):
        if not _has_column(con, table, "user_id"):
            con.execute(
                f"ALTER TABLE {table} ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local'"
            )
    for table in ("chats", "turns", "editions", "intel_items"):
        con.execute(
            f"CREATE INDEX IF NOT EXISTS {table}_by_user ON {table}(user_id)"
        )


@migration("M002", "个人档案与项目：profiles / projects / project_materials")
def m002_projects(con):
    con.execute(
        """CREATE TABLE IF NOT EXISTS profiles (
            user_id TEXT PRIMARY KEY REFERENCES users(id),
            target TEXT,
            interview_date TEXT,
            daily_budget INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','confirmed','archived')),
            profile TEXT,
            confirmed_facts TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS projects_by_user ON projects(user_id)")
    con.execute(
        """CREATE TABLE IF NOT EXISTS project_materials (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL REFERENCES users(id),
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            document_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('resume','report','paper','note')),
            filename TEXT NOT NULL,
            url TEXT,
            published_at TEXT,
            blocks TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(document_id, version)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS materials_by_project ON project_materials(project_id)"
    )


@migration("M003", "考点与面试场次：points / sessions / session_turns / turn_revisions")
def m003_sessions(con):
    con.execute(
        """CREATE TABLE IF NOT EXISTS points (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            dimension TEXT NOT NULL,
            type TEXT NOT NULL CHECK(type IN ('材料矛盾','材料缺失','能力待验证','研究拓展')),
            claim TEXT NOT NULL,
            source_ids TEXT,
            reason TEXT,
            intent TEXT,
            priority INTEGER,
            uncertainty TEXT,
            prompt_version TEXT,
            created_at TEXT NOT NULL
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS points_by_project ON points(project_id)")
    con.execute(
        """CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            module TEXT NOT NULL CHECK(module IN ('专业知识','科研项目','英语面试','综合素质')),
            mode TEXT NOT NULL DEFAULT '标准' CHECK(mode IN ('标准','深度','压力','专项','复测')),
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            rubric_version TEXT NOT NULL DEFAULT 'v1',
            status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','awaiting_completion','completed')),
            expected_questions INTEGER,
            end_reason TEXT,
            started_at TEXT NOT NULL,
            completed_at TEXT,
            created_at TEXT NOT NULL
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS sessions_by_user ON sessions(user_id)")
    con.execute(
        """CREATE TABLE IF NOT EXISTS session_turns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL REFERENCES users(id),
            session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            question_id TEXT NOT NULL,
            chain_id TEXT NOT NULL,
            parent_id TEXT,
            point_id TEXT,
            dimension TEXT,
            difficulty INTEGER CHECK(difficulty BETWEEN 1 AND 5),
            question TEXT NOT NULL,
            intent TEXT,
            criteria TEXT,
            alternatives TEXT,
            source_ids TEXT,
            answer_status TEXT NOT NULL DEFAULT 'pending' CHECK(answer_status IN ('pending','answered','skipped','unusable')),
            answer TEXT,
            transcript_original TEXT,
            hint_used INTEGER NOT NULL DEFAULT 0 CHECK(hint_used IN (0,1)),
            challenge_reason TEXT,
            audio_evidence TEXT,
            response_duration REAL,
            followup_depth INTEGER NOT NULL DEFAULT 0,
            interaction_type TEXT NOT NULL DEFAULT '文字' CHECK(interaction_type IN ('文字','语音')),
            prompt_version TEXT,
            rubric_version TEXT,
            revision INTEGER NOT NULL DEFAULT 1,
            timestamp TEXT,
            updated_at TEXT,
            UNIQUE(session_id, question_id)
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS turns_by_session ON session_turns(session_id)")
    con.execute(
        """CREATE TABLE IF NOT EXISTS turn_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            turn_id INTEGER NOT NULL REFERENCES session_turns(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,
            snapshot TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(turn_id, revision)
        )"""
    )


@migration("M004", "成长中心：scores / weaknesses / training_tasks / retests")
def m004_growth(con):
    con.execute(
        """CREATE TABLE IF NOT EXISTS scores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            chain_id TEXT NOT NULL,
            dimension TEXT NOT NULL,
            level INTEGER CHECK(level BETWEEN 0 AND 4),
            quotes TEXT,
            met TEXT,
            missing TEXT,
            hint_used INTEGER NOT NULL DEFAULT 0 CHECK(hint_used IN (0,1)),
            reason TEXT,
            null_reason TEXT,
            rubric_version TEXT NOT NULL DEFAULT 'v1',
            prompt_version TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(session_id, chain_id, dimension, rubric_version)
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS weaknesses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            point_id TEXT,
            category TEXT NOT NULL CHECK(category IN ('材料','知识理解','实验设计','结果解释','表达','迁移应用')),
            status TEXT NOT NULL DEFAULT '待确认' CHECK(status IN ('待确认','已确认','待复测','已改善')),
            question_ids TEXT,
            quote TEXT,
            reason TEXT,
            priority TEXT CHECK(priority IN ('高','中','低')),
            task TEXT,
            pass_criteria TEXT,
            next_action TEXT,
            prompt_version TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS weaknesses_by_user ON weaknesses(user_id)")
    con.execute(
        """CREATE TABLE IF NOT EXISTS training_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            weakness_id INTEGER NOT NULL REFERENCES weaknesses(id) ON DELETE CASCADE,
            module TEXT,
            day INTEGER,
            minutes INTEGER CHECK(minutes IS NULL OR minutes >= 0),
            action TEXT,
            deliverable TEXT,
            resource_ids TEXT,
            pass_criteria TEXT,
            retest_method TEXT,
            status TEXT NOT NULL DEFAULT 'todo' CHECK(status IN ('todo','done','backlog')),
            prompt_version TEXT,
            created_at TEXT NOT NULL,
            completed_at TEXT
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS tasks_by_weakness ON training_tasks(weakness_id)")
    con.execute(
        """CREATE TABLE IF NOT EXISTS retests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            task_id INTEGER REFERENCES training_tasks(id) ON DELETE SET NULL,
            weakness_id INTEGER NOT NULL REFERENCES weaknesses(id) ON DELETE CASCADE,
            phase TEXT NOT NULL CHECK(phase IN ('generate','evaluate')),
            question TEXT,
            criteria TEXT,
            equivalence TEXT,
            answer TEXT,
            hint_used INTEGER NOT NULL DEFAULT 0 CHECK(hint_used IN (0,1)),
            verdict TEXT CHECK(verdict IN ('独立达标','部分达标','未达标','待核验')),
            quotes TEXT,
            remaining TEXT,
            next_action TEXT,
            material_changes TEXT,
            material_status TEXT,
            prompt_version TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )


@migration("M005", "题库：question_banks / bank_questions")
def m005_banks(con):
    con.execute(
        """CREATE TABLE IF NOT EXISTS question_banks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            name TEXT NOT NULL,
            module TEXT NOT NULL CHECK(module IN ('专业知识','英语面试','综合素质')),
            description TEXT,
            version INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, module, name)
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS banks_by_user ON question_banks(user_id)")
    con.execute(
        """CREATE TABLE IF NOT EXISTS bank_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            bank_id INTEGER NOT NULL REFERENCES question_banks(id) ON DELETE CASCADE,
            bank_version INTEGER NOT NULL,
            module TEXT NOT NULL CHECK(module IN ('专业知识','英语面试','综合素质')),
            category TEXT,
            topic TEXT,
            question TEXT NOT NULL,
            point_key TEXT,
            dimension TEXT,
            difficulty INTEGER CHECK(difficulty BETWEEN 1 AND 5),
            intent TEXT,
            criteria TEXT,
            alternatives TEXT,
            source_ids TEXT,
            expected_knowledge TEXT,
            estimated_time INTEGER,
            tags TEXT,
            active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
            fingerprint TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(bank_id, bank_version, fingerprint)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS questions_by_bank ON bank_questions(bank_id, active)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS questions_by_module_diff ON bank_questions(module, difficulty)"
    )


@migration("M006", "成长中心：turns 分析结果、sessions 报告快照、retests 旧材料快照")
def m006_growth(con):
    if not _has_column(con, "session_turns", "analysis"):
        con.execute("ALTER TABLE session_turns ADD COLUMN analysis TEXT")
    if not _has_column(con, "sessions", "report_json"):
        con.execute("ALTER TABLE sessions ADD COLUMN report_json TEXT")
    if not _has_column(con, "sessions", "report_status"):
        con.execute("ALTER TABLE sessions ADD COLUMN report_status TEXT")
    if not _has_column(con, "retests", "old_sources"):
        con.execute("ALTER TABLE retests ADD COLUMN old_sources TEXT")


@migration("M007", "英语/综合素质扩展字段：support_zh、question_type")
def m007_module_fields(con):
    if not _has_column(con, "session_turns", "support_zh"):
        con.execute("ALTER TABLE session_turns ADD COLUMN support_zh TEXT")
    if not _has_column(con, "session_turns", "question_type"):
        con.execute("ALTER TABLE session_turns ADD COLUMN question_type TEXT")


@migration("M008", "个人画像与知识库：profiles 简历画像、knowledge_sets/documents/chunks")
def m008_resume_and_knowledge(con):
    for column, ddl in [
        ("resume_profile", "TEXT"),
        ("resume_version", "INTEGER NOT NULL DEFAULT 0"),
        ("resume_history", "TEXT"),
    ]:
        if not _has_column(con, "profiles", column):
            con.execute(f"ALTER TABLE profiles ADD COLUMN {column} {ddl}")
    con.execute(
        """CREATE TABLE IF NOT EXISTS knowledge_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            name TEXT NOT NULL,
            description TEXT,
            is_public INTEGER NOT NULL DEFAULT 0 CHECK(is_public IN (0,1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, name)
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS knowledge_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            set_id INTEGER NOT NULL REFERENCES knowledge_sets(id) ON DELETE CASCADE,
            document_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('textbook','course','paper','research','competition','policy','personal')),
            filename TEXT NOT NULL,
            url TEXT,
            published_at TEXT,
            blocks TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(document_id, version)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS knowledge_docs_by_set ON knowledge_documents(set_id)"
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS knowledge_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_row_id INTEGER NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
            version INTEGER NOT NULL,
            chunk_index INTEGER NOT NULL,
            section_path TEXT,
            page TEXT,
            slide TEXT,
            text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(document_row_id, chunk_index)
        )"""
    )


@migration("M009", "策略层：sessions 面试时长与压力事件状态")
def m009_strategy(con):
    if not _has_column(con, "sessions", "duration_minutes"):
        con.execute("ALTER TABLE sessions ADD COLUMN duration_minutes INTEGER")
    if not _has_column(con, "sessions", "pressure_events_json"):
        con.execute("ALTER TABLE sessions ADD COLUMN pressure_events_json TEXT")


@migration("M010", "语音记录：audio_records（录音上传/转写/确认，user 归属，原始转写与修正文本分别保存）")
def m010_audio(con):
    con.execute(
        """CREATE TABLE IF NOT EXISTS audio_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            session_id INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
            turn_id INTEGER REFERENCES session_turns(id) ON DELETE SET NULL,
            kind TEXT NOT NULL CHECK(kind IN ('answer','question_tts')),
            filename TEXT NOT NULL,
            mime TEXT NOT NULL,
            size_bytes INTEGER NOT NULL CHECK(size_bytes > 0),
            duration_s REAL,
            original_text TEXT,
            corrected_text TEXT,
            provider TEXT NOT NULL,
            provider_model TEXT,
            storage_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','transcribed','confirmed','failed')),
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS audio_by_user ON audio_records(user_id)")
    con.execute("CREATE INDEX IF NOT EXISTS audio_by_turn ON audio_records(turn_id)")


@migration("M011", "语音记录：TTS 生成成功状态 ready（question_tts 即用即播）")
def m011_audio_ready(con):
    con.execute("ALTER TABLE audio_records RENAME TO audio_records_old")
    con.execute(
        """CREATE TABLE audio_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id),
            session_id INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
            turn_id INTEGER REFERENCES session_turns(id) ON DELETE SET NULL,
            kind TEXT NOT NULL CHECK(kind IN ('answer','question_tts')),
            filename TEXT NOT NULL,
            mime TEXT NOT NULL,
            size_bytes INTEGER NOT NULL CHECK(size_bytes > 0),
            duration_s REAL,
            original_text TEXT,
            corrected_text TEXT,
            provider TEXT NOT NULL,
            provider_model TEXT,
            storage_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','transcribed','confirmed','failed','ready')),
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    con.execute(
        "INSERT INTO audio_records SELECT * FROM audio_records_old"
    )
    con.execute("DROP TABLE audio_records_old")
    con.execute("CREATE INDEX IF NOT EXISTS audio_by_user ON audio_records(user_id)")
    con.execute("CREATE INDEX IF NOT EXISTS audio_by_turn ON audio_records(turn_id)")


@migration("M012", "语音记录：转写失败重试链（retried_in 指向重试产生的新记录，原失败记录保留）")
def m012_audio_retry(con):
    if not _has_column(con, "audio_records", "retried_in"):
        con.execute("ALTER TABLE audio_records ADD COLUMN retried_in TEXT")


@migration("M013", "认证收口：progress 按用户复合主键；intel_items 指纹唯一改为按用户（表重建，数据逐行保留）")
def m013_legacy_per_user(con):
    # progress：同一公开资料来源可被不同用户各自勾选，主键改为 (user_id, source_id)。
    con.execute(
        """CREATE TABLE progress_new (
            user_id TEXT NOT NULL REFERENCES users(id),
            source_id TEXT NOT NULL,
            done INTEGER NOT NULL CHECK(done IN (0,1)),
            PRIMARY KEY (user_id, source_id)
        )"""
    )
    con.execute(
        "INSERT INTO progress_new(user_id, source_id, done) "
        "SELECT user_id, source_id, done FROM progress"
    )
    con.execute("DROP TABLE progress")
    con.execute("ALTER TABLE progress_new RENAME TO progress")
    con.execute("CREATE INDEX IF NOT EXISTS progress_by_user ON progress(user_id)")
    # intel_items：情报快照是个人数据，指纹唯一性按用户隔离；既有行保留原 id 与归属。
    con.execute(
        """CREATE TABLE intel_items_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL REFERENCES users(id),
            fingerprint TEXT NOT NULL,
            message TEXT NOT NULL, reply TEXT NOT NULL, created TEXT NOT NULL,
            favorite INTEGER NOT NULL DEFAULT 0 CHECK(favorite IN (0,1)),
            UNIQUE(user_id, fingerprint)
        )"""
    )
    con.execute(
        "INSERT INTO intel_items_new(id, user_id, fingerprint, message, reply, created, favorite) "
        "SELECT id, user_id, fingerprint, message, reply, created, favorite FROM intel_items"
    )
    con.execute("DROP TABLE intel_items")
    con.execute("ALTER TABLE intel_items_new RENAME TO intel_items")
    # AUTOINCREMENT 序列与显式复制的 id 对齐，避免后续插入复用已占用 id。
    con.execute(
        "INSERT OR REPLACE INTO sqlite_sequence(name, seq) "
        "SELECT 'intel_items', COALESCE(MAX(id), 0) FROM intel_items"
    )
    con.execute("CREATE INDEX IF NOT EXISTS intel_items_by_user ON intel_items(user_id)")


@migration("M014", "记录面试题库方向，专业素养与综合素质共用评分量表")
def m014_question_bank(con):
    if not _has_column(con, "sessions", "question_bank"):
        con.execute("ALTER TABLE sessions ADD COLUMN question_bank TEXT")


def backup_database(db_path):
    """把现有数据库复制为带时间戳的 .bak 文件，返回备份路径。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = Path(db_path).with_name(f"{Path(db_path).name}.{stamp}.bak")
    shutil.copy2(db_path, target)
    return target


def migrate(con, db_path=None):
    """执行未应用的迁移。有待执行迁移且数据库文件已存在时，先自动备份。"""
    con.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )"""
    )
    applied = {row[0] for row in con.execute("SELECT version FROM schema_migrations")}
    pending = [(v, d, fn) for v, d, fn in MIGRATIONS if v not in applied]
    if not pending:
        return []
    backup = None
    if db_path is not None and Path(db_path).exists():
        backup = backup_database(db_path)
    done = []
    for version, description, fn in pending:
        con.execute("BEGIN IMMEDIATE")
        try:
            fn(con)
            con.execute(
                "INSERT INTO schema_migrations(version, description, applied_at) VALUES (?,?,?)",
                (version, description, now()),
            )
            con.commit()
        except Exception:
            con.rollback()
            raise
        done.append(version)
    return done
