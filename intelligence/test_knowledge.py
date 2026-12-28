"""知识库（阶段 5）测试：集合/文档/切片/版本/检索溯源/公共共享/隔离/接入专业知识出题。"""

import json

import pytest
from fastapi.testclient import TestClient

import app_config
import db as dbmod
import prompts
import server

TEXTBOOK_TEXT = "第一章 机器学习基础。\n监督学习需要标注数据，模型从输入输出对中学习映射关系。\n" + "过拟合是指模型在训练集上表现好，但在测试集上泛化能力差。\n" * 10


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "knowledge.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    with TestClient(server.app) as c:
        yield c


def make_user(client, name):
    client.post("/v1/auth/register", json={"username": name, "password": "password123"})
    token = client.post(
        "/v1/auth/login", json={"username": name, "password": "password123"}
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def make_set(client, headers, name="测试样例-AI专业知识库", is_public=False):
    r = client.post(
        "/v1/knowledge/sets", json={"name": name, "is_public": is_public}, headers=headers
    )
    assert r.status_code == 201, r.text
    return r.json()["public_id"]


def upload_doc(client, headers, set_id, text, kind="textbook", filename="机器学习教材.txt"):
    r = client.post(
        f"/v1/knowledge/sets/{set_id}/documents",
        data={
            "metadata": json.dumps(
                {"kind": kind, "filename": filename, "url": "https://example.org/book"}
            ),
            "text": text,
        },
        headers=headers,
    )
    assert r.status_code in (200, 201), r.text  # 新上传 201，重复上传 200
    return r.json()


def test_set_document_chunk_and_version_flow(client):
    headers = make_user(client, "alice")
    set_id = make_set(client, headers)
    # 上传文档 → 解析 + 切片（长文本切成多块，保留来源元数据）
    doc = upload_doc(client, headers, set_id, TEXTBOOK_TEXT)
    assert doc["kind"] == "textbook" and doc["version"] == 1
    assert doc["chunk_count"] >= 3  # 超过 chunk_size 的文本被切片
    # 相同内容重复上传 → duplicate（200，与材料服务语义一致）
    dup = upload_doc(client, headers, set_id, TEXTBOOK_TEXT)
    assert dup["duplicate"] is True and dup["version"] == 1
    # 内容变化 → 新版本
    v2 = upload_doc(client, headers, set_id, TEXTBOOK_TEXT + "\n新增内容。")
    assert v2["version"] == 2
    # 列表显示版本与切片数
    listing = client.get(f"/v1/knowledge/sets/{set_id}/documents", headers=headers).json()
    assert listing[0]["version"] == 2 and listing[0]["chunk_count"] >= 3
    # 删除文档 → 同步删除索引
    assert client.delete(f"/v1/knowledge/documents/{doc['public_id']}", headers=headers).status_code == 200
    with dbmod.connect() as con:
        row = con.execute(
            "SELECT count(*) FROM knowledge_chunks WHERE document_row_id="
            "(SELECT id FROM knowledge_documents WHERE public_id=?)",
            (doc["public_id"],),
        ).fetchone()
        assert row[0] == 0


def test_search_traceability_and_latest_version_only(client):
    headers = make_user(client, "alice")
    set_id = make_set(client, headers)
    upload_doc(client, headers, set_id, TEXTBOOK_TEXT)
    r = client.post(
        "/v1/knowledge/search", json={"query": "过拟合", "limit": 5}, headers=headers
    )
    assert r.status_code == 200, r.text
    sources = r.json()["sources"]
    assert sources, "应命中含过拟合的切片"
    top = sources[0]
    # 溯源字段齐全
    assert top["source_id"].startswith("kdoc:")
    assert top["document_id"] and top["version"] == 1
    assert top["kind"] == "textbook" and top["filename"]
    assert "过拟合" in top["text"]
    assert top["set_name"] == "测试样例-AI专业知识库"
    assert top["relevance_score"] > 0
    # 新版本上传后：旧版本内容不参与检索（避免重复命中）
    upload_doc(client, headers, set_id, "全新内容，不包含旧关键词。" * 20)
    r = client.post(
        "/v1/knowledge/search", json={"query": "过拟合", "limit": 10}, headers=headers
    )
    assert r.json()["sources"] == [] or all(s["version"] == 2 for s in r.json()["sources"])
    assert r.json()["sources"] == []
    # 无结果明确标注（不伪造引用）：英文词与内容无任何重叠
    r = client.post(
        "/v1/knowledge/search", json={"query": "quantum chromodynamics", "limit": 5}, headers=headers
    )
    assert r.json()["empty"] is True


def test_public_sets_shared_and_private_isolated(client):
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    public_set = make_set(client, alice, "测试样例-公开教材库", is_public=True)
    private_set = make_set(client, alice, "测试样例-私人资料库", is_public=False)
    upload_doc(client, alice, public_set, "公开内容：Transformer 的自注意力机制。" * 20)
    upload_doc(client, alice, private_set, "私人内容：我的实验记录。" * 20)
    # B 能看到 A 的公开集合与内容
    r = client.post(
        "/v1/knowledge/search", json={"query": "Transformer", "limit": 5}, headers=bob
    )
    assert any(s["set_name"] == "测试样例-公开教材库" for s in r.json()["sources"])
    # B 搜不到 A 的私人集合
    r = client.post(
        "/v1/knowledge/search", json={"query": "实验记录", "limit": 10}, headers=bob
    )
    assert not any(s["set_name"] == "测试样例-私人资料库" for s in r.json()["sources"])
    # B 不能修改/删除 A 的集合与文档（即使公开）
    assert client.put(
        f"/v1/knowledge/sets/{public_set}", json={"name": "改"}, headers=bob
    ).status_code == 404
    assert client.delete(f"/v1/knowledge/sets/{private_set}", headers=bob).status_code == 404
    # B 不能向 A 的集合上传
    r = client.post(
        f"/v1/knowledge/sets/{public_set}/documents",
        data={"metadata": json.dumps({"kind": "textbook", "filename": "x"}), "text": "内容"},
        headers=bob,
    )
    assert r.status_code == 404
    # 未登录 401
    assert client.post("/v1/knowledge/search", json={}).status_code == 401


def test_knowledge_sources_feed_knowledge_interview(client, monkeypatch):
    headers = make_user(client, "alice")
    set_id = make_set(client, headers)
    upload_doc(client, headers, set_id, "Transformer 的自注意力机制使用 Q、K、V 计算注意力。" * 30)
    # 设置画像方向，用于首问检索词
    client.put(
        "/v1/me/profile",
        json={"target": {"major": "人工智能"}, "daily_budget": 30},
        headers=headers,
    )

    captured = {}

    async def fake_p15(key, variables, **kwargs):
        assert key == "P15"
        captured["sources"] = variables["sources"]
        return prompts.Outcome(
            data=prompts.get("P15").output_model.model_validate(
                {
                    "point_id": "k1", "dimension": "原理",
                    "question": "自注意力机制如何工作？", "intent": "考查原理",
                    "source_ids": [s["source_id"] for s in variables["sources"][:1]],
                    "expected_knowledge": "Q/K/V", "estimated_time": 3, "difficulty": 2,
                }
            ),
            version="v1",
        )

    monkeypatch.setattr(prompts, "call", fake_p15)
    session_id = client.post(
        "/v1/sessions", json={"module": "专业知识", "mode": "标准"}, headers=headers
    ).json()["public_id"]
    r = client.post(f"/v1/sessions/{session_id}/next", json={}, headers=headers)
    assert r.status_code == 200, r.text
    # P15 收到知识库切片（可溯源）
    knowledge_sources = [s for s in captured["sources"] if s["kind"] == "knowledge_chunk"]
    assert knowledge_sources, "P15 应收到知识库检索结果"
    assert "自注意力" in knowledge_sources[0]["text"]
    # 引用只允许真实存在的来源 ID
    turns = client.get(f"/v1/sessions/{session_id}/turns", headers=headers).json()
    assert turns[0]["source_ids"]
    assert turns[0]["source_ids"][0].startswith("kdoc:")
