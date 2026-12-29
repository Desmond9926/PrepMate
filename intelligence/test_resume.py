"""P20 简历与个人画像解析测试：提取、存储、版本历史、修改、面试模块调用、隔离。"""

import json

import pytest
from fastapi.testclient import TestClient

import app_config
import prompts
import server

RESUME_TEXT = (
    "教育背景：某大学 计算机科学与技术专业。\n"
    "研究兴趣：语音伪造检测、迁移学习。\n"
    "编程语言：Python、C++。\n"
    "专业课程：机器学习、深度学习、数据结构。\n"
    "科研经历：语音伪造检测项目，本人负责数据处理与实验训练。\n"
    "竞赛：数学建模竞赛，负责建模。\n"
    "英语能力：CET-6。\n"
)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "resume.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    with TestClient(server.app) as c:
        yield c


def outcome(key, payload):
    return prompts.Outcome(
        data=prompts.get(key).output_model.model_validate(payload), version="v1"
    )


def make_user(client, name):
    client.post("/v1/auth/register", json={"username": name, "password": "password123"})
    token = client.post(
        "/v1/auth/login", json={"username": name, "password": "password123"}
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def upload_resume(client, headers, text=RESUME_TEXT):
    project_id = client.post(
        "/v1/projects", json={"name": "简历归档"}, headers=headers
    ).json()["public_id"]
    r = client.post(
        f"/v1/projects/{project_id}/materials",
        data={
            "metadata": json.dumps(
                {"kind": "resume", "filename": "简历.txt", "url": "https://example.org/cv"}
            ),
            "text": text,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return project_id


class ResumeFake:
    def __init__(self):
        self.calls = []

    async def __call__(self, key, variables, **kwargs):
        self.calls.append({"key": key, "variables": variables})
        assert key == "P20"
        return outcome(
            "P20",
            {
                "profile": {
                    "direction": "机器学习",
                    "education": ["某大学 计算机科学与技术"],
                    "research_interests": ["语音伪造检测", "迁移学习"],
                    "languages": ["Python", "C++"],
                    "courses": ["机器学习", "深度学习", "数据结构"],
                    "research": [
                        {
                            "project_name": "语音伪造检测",
                            "personal_tasks": "数据处理与实验训练",
                            "evidence_source_ids": [],
                        }
                    ],
                    "english": "CET-6",
                },
                "uncertain": [
                    {
                        "field": "竞赛获奖情况",
                        "value": "数学建模竞赛",
                        "reason": "简历未写明获奖等级（测试样例）",
                    }
                ],
                "questions": ["请确认竞赛获奖情况"],
            },
        )


def test_resume_profile_build_store_edit_history(client, monkeypatch):
    fake = ResumeFake()
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    upload_resume(client, headers)

    # 未上传简历 → 422
    empty_user = make_user(client, "noresume")
    assert client.post("/v1/me/profile/resume", headers=empty_user).status_code == 422

    # P20 建立画像
    r = client.post("/v1/me/profile/resume", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == 1
    assert body["profile"]["direction"] == "机器学习"
    assert body["uncertain"][0]["field"] == "竞赛获奖情况"
    assert body["prompt_version"] == "v1"
    # P20 收到简历文本与已有画像/项目资料
    p20_call = fake.calls[0]
    assert "教育背景" in p20_call["variables"]["resume_text"]
    assert p20_call["variables"]["old_profile"] is None

    # 存储可查
    profile = client.get("/v1/me/profile", headers=headers).json()
    assert profile["resume_version"] == 1
    assert profile["resume_profile"]["profile"]["direction"] == "机器学习"

    # 用户修改画像 → 版本 +1，历史保留
    assert client.post("/v1/me/profile/resume", headers=headers).json()["version"] == 1
    edited = profile["resume_profile"]
    edited["profile"]["direction"] = "计算机视觉"
    r = client.put("/v1/me/profile", json={"resume_profile": edited}, headers=headers)
    assert r.status_code == 200
    assert r.json()["resume_version"] == 2
    assert r.json()["resume_profile"]["profile"]["direction"] == "计算机视觉"
    import db as dbmod

    with dbmod.connect() as con:
        row = con.execute(
            "SELECT resume_history FROM profiles WHERE user_id="
            "(SELECT id FROM users WHERE username='alice')"
        ).fetchone()
        history = json.loads(row["resume_history"])
        assert len(history) == 2 and history[0]["version"] == 1

    # 再次解析：old_profile 传入已有画像（避免覆盖已确认信息）
    client.post("/v1/me/profile/resume", headers=headers)
    assert fake.calls[-1]["variables"]["old_profile"]["profile"]["direction"] == "计算机视觉"


def test_resume_profile_feeds_interview_modules(client, monkeypatch):
    fake = ResumeFake()
    monkeypatch.setattr(prompts, "call", fake)
    headers = make_user(client, "alice")
    upload_resume(client, headers)
    client.post("/v1/me/profile/resume", headers=headers)

    # 专业知识 P15 收到 resume 画像
    class KnowledgeFake:
        async def __call__(self, key, variables, **kwargs):
            assert key == "P15"
            assert variables["profile"]["resume"]["profile"]["direction"] == "机器学习"
            return outcome(
                "P15",
                {
                    "point_id": "k1", "dimension": "原理",
                    "question": "迁移学习为什么有效？", "intent": "考查原理",
                    "source_ids": [], "expected_knowledge": "域适应", "estimated_time": 3,
                    "difficulty": 2,
                },
            )

    monkeypatch.setattr(prompts, "call", KnowledgeFake())
    session_id = client.post(
        "/v1/sessions", json={"module": "专业知识", "mode": "标准"}, headers=headers
    ).json()["public_id"]
    r = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert r.status_code == 200, r.text


def test_resume_profile_isolation(client, monkeypatch):
    fake = ResumeFake()
    monkeypatch.setattr(prompts, "call", fake)
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    upload_resume(client, alice)
    client.post("/v1/me/profile/resume", headers=alice)
    # B 用自己的 token 只能看到自己的档案（空），看不到 A 的画像
    bob_profile = client.get("/v1/me/profile", headers=bob).json()
    assert bob_profile["resume_profile"] is None
    alice_profile = client.get("/v1/me/profile", headers=alice).json()
    assert alice_profile["resume_version"] == 1
    # 未登录 401
    assert client.get("/v1/me/profile").status_code == 401
    assert client.post("/v1/me/profile/resume").status_code == 401
