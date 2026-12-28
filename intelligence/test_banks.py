"""题库管理测试：CRUD、JSON/CSV 批量导入、重复题检测、检索接口、归属隔离、软删除。

仅使用明确标记的测试样例（"测试样例-"前缀），不编造正式题库数据。
"""

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

import app_config
import server


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "banks.sqlite3"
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


def make_bank(client, headers, name="测试样例-机器学习", module="专业知识"):
    r = client.post("/v1/banks", json={"name": name, "module": module}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["public_id"]


SAMPLE_QUESTIONS = [
    {
        "category": "机器学习",
        "question": "测试样例：请解释过拟合与欠拟合的区别。",
        "difficulty": 1,
        "intent": "考查概念理解",
        "criteria": ["说明两者定义", "给出缓解方法"],
        "tags": ["基础"],
    },
    {
        "category": "机器学习",
        "question": "测试样例：什么是交叉验证？",
        "difficulty": 2,
        "intent": "考查实验设计理解",
        "criteria": ["说明划分方式", "说明用途"],
    },
    {
        "category": "深度学习",
        "question": "测试样例：Transformer 的自注意力机制如何工作？",
        "difficulty": 3,
        "intent": "考查原理",
        "criteria": ["说明 Q/K/V", "说明缩放与 softmax"],
        "point_key": "transformer_attention",
        "dimension": "原理",
    },
]


def test_bank_crud_and_ownership(client):
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    bank = make_bank(client, alice)
    # 列表与详情
    assert client.get("/v1/banks", headers=alice).json()[0]["public_id"] == bank
    assert client.get(f"/v1/banks/{bank}", headers=alice).status_code == 200
    # B 看不到 A 的题库
    assert client.get(f"/v1/banks/{bank}", headers=bob).status_code == 404
    assert client.get("/v1/banks", headers=bob).json() == []
    # 更新与归档（软删除）
    r = client.put(f"/v1/banks/{bank}", json={"description": "测试样例库"}, headers=alice)
    assert r.status_code == 200 and r.json()["description"] == "测试样例库"
    r = client.delete(f"/v1/banks/{bank}", headers=alice)
    assert r.status_code == 200 and r.json()["archived"] is True
    assert client.get(f"/v1/banks/{bank}", headers=alice).json()["status"] == "archived"
    # 同名同模块重复 → 409（归档库的同名也保留，保证历史可追溯）
    assert client.post(
        "/v1/banks", json={"name": "测试样例-机器学习", "module": "专业知识"}, headers=alice
    ).status_code == 409
    # 非法模块 422
    assert client.post(
        "/v1/banks", json={"name": "x", "module": "科研项目"}, headers=alice
    ).status_code == 422


def test_json_import_dedup_and_version(client):
    headers = make_user(client, "alice")
    bank = make_bank(client, headers)
    r = client.post(
        f"/v1/banks/{bank}/import",
        json={"questions": SAMPLE_QUESTIONS},
        headers=headers,
    )
    assert r.status_code == 200
    result = r.json()
    assert result["added"] == 3 and result["duplicates"] == 0
    assert result["bank_version"] == 2
    # 重复导入同一批 → 全部重复，版本不递增
    r = client.post(
        f"/v1/banks/{bank}/import",
        json={"questions": SAMPLE_QUESTIONS},
        headers=headers,
    )
    result = r.json()
    assert result["added"] == 0 and result["duplicates"] == 3
    assert result["bank_version"] == 2
    # 混合批次：1 新 + 2 重复
    r = client.post(
        f"/v1/banks/{bank}/import",
        json={
            "questions": SAMPLE_QUESTIONS[:2]
            + [{"question": "测试样例：什么是梯度消失？", "difficulty": 2}]
        },
        headers=headers,
    )
    result = r.json()
    assert result["added"] == 1 and result["duplicates"] == 2
    assert result["bank_version"] == 3


def test_csv_import(client):
    headers = make_user(client, "alice")
    bank = make_bank(client, headers)
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=[
            "category", "question", "difficulty", "intent", "criteria",
            "alternatives", "source_ids", "point_key", "dimension", "tags",
        ],
    )
    writer.writeheader()
    writer.writerow(
        {
            "category": "数据结构",
            "question": "测试样例：堆排序的时间复杂度是多少？",
            "difficulty": "2",
            "intent": "考查算法复杂度",
            "criteria": "说明最好最坏情况；说明稳定性",
            "alternatives": '["接受不同表述"]',
            "source_ids": "[]",
            "point_key": "heap_sort",
            "dimension": "正确性",
            "tags": "基础；算法",
        }
    )
    writer.writerow(
        {
            "category": "数据结构",
            "question": "测试样例：堆排序的时间复杂度是多少？",  # 与上一行重复
            "difficulty": "1",
            "intent": "",
            "criteria": "",
        }
    )
    r = client.post(
        f"/v1/banks/{bank}/import",
        files={"file": ("题库样例.csv", buf.getvalue().encode("utf-8-sig"), "text/csv")},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["added"] == 1 and result["duplicates"] == 1
    # CSV 解析出分号分隔的 criteria 与 tags
    questions = client.get(f"/v1/banks/{bank}/questions", headers=headers).json()
    q = next(x for x in questions if x["point_key"] == "heap_sort")
    assert q["criteria"] == ["说明最好最坏情况", "说明稳定性"]
    assert q["tags"] == ["基础", "算法"]
    # 非 UTF-8 编码拒绝
    r = client.post(
        f"/v1/banks/{bank}/import",
        files={"file": ("bad.csv", b"\xff\xfe\x00bad", "text/csv")},
        headers=headers,
    )
    assert r.status_code == 422


def test_question_add_edit_search_and_soft_delete(client):
    headers = make_user(client, "alice")
    bank = make_bank(client, headers)
    client.post(f"/v1/banks/{bank}/import", json={"questions": SAMPLE_QUESTIONS}, headers=headers)
    # 单题新增
    r = client.post(
        f"/v1/banks/{bank}/questions",
        json={"question": "测试样例：什么是正则化？", "difficulty": 2},
        headers=headers,
    )
    assert r.status_code == 201
    qid = r.json()["public_id"]
    # 重复新增 → 409
    assert client.post(
        f"/v1/banks/{bank}/questions",
        json={"question": "测试样例：什么是正则化？"},
        headers=headers,
    ).status_code == 409
    # 编辑：内容变化 + 与已有题冲突 → 409
    r = client.put(
        f"/v1/banks/{bank}/questions/{qid}",
        json={"question": "测试样例：请解释过拟合与欠拟合的区别。", "difficulty": 1},
        headers=headers,
    )
    assert r.status_code == 409
    r = client.put(
        f"/v1/banks/{bank}/questions/{qid}",
        json={"question": "测试样例：L1 与 L2 正则化的区别？", "difficulty": 2},
        headers=headers,
    )
    assert r.status_code == 200 and r.json()["difficulty"] == 2
    # 过滤查询
    easy = client.get(f"/v1/banks/{bank}/questions?difficulty=1", headers=headers).json()
    assert all(x["difficulty"] == 1 for x in easy)
    hit = client.get(f"/v1/banks/{bank}/questions?q=Transformer", headers=headers).json()
    assert len(hit) == 1 and "Transformer" in hit[0]["question"]
    # 软删除后默认查询不可见
    assert client.delete(f"/v1/banks/{bank}/questions/{qid}", headers=headers).status_code == 200
    assert all(x["public_id"] != qid for x in client.get(f"/v1/banks/{bank}/questions", headers=headers).json())
    with_inactive = client.get(
        f"/v1/banks/{bank}/questions?include_inactive=true", headers=headers
    ).json()
    assert any(x["public_id"] == qid and x["active"] is False for x in with_inactive)


def test_cross_bank_search_interface(client):
    headers = make_user(client, "alice")
    ml_bank = make_bank(client, headers, "测试样例-机器学习", "专业知识")
    en_bank = make_bank(client, headers, "测试样例-英语", "英语面试")
    client.post(
        f"/v1/banks/{ml_bank}/import", json={"questions": SAMPLE_QUESTIONS}, headers=headers
    )
    client.post(
        f"/v1/banks/{en_bank}/import",
        json={
            "questions": [
                {
                    "question": "Test sample: Introduce your research project.",
                    "difficulty": 2,
                    "intent": "考查项目介绍",
                    "criteria": ["说明目标", "说明方法"],
                }
            ]
        },
        headers=headers,
    )
    # 出题模块统一入口：按模块/难度过滤，跨题库检索
    result = client.get(
        "/v1/banks/questions/search?module=专业知识&difficulty=2", headers=headers
    ).json()
    assert all(x["module"] == "专业知识" and x["difficulty"] == 2 for x in result)
    english = client.get("/v1/banks/questions/search?module=英语面试", headers=headers).json()
    assert len(english) == 1 and "research project" in english[0]["question"]
    keyword = client.get("/v1/banks/questions/search?q=交叉验证", headers=headers).json()
    assert len(keyword) == 1 and keyword[0]["bank_name"] == "测试样例-机器学习"
    # 非法模块 422
    assert client.get(
        "/v1/banks/questions/search?module=科研项目", headers=headers
    ).status_code == 422


def test_bank_ownership_and_auth(client):
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    bank = make_bank(client, alice)
    # B 不能导入/编辑/删除 A 的题库
    assert client.post(
        f"/v1/banks/{bank}/import", json={"questions": SAMPLE_QUESTIONS}, headers=bob
    ).status_code == 404
    assert client.delete(f"/v1/banks/{bank}", headers=bob).status_code == 404
    assert client.get(f"/v1/banks/{bank}/questions", headers=bob).status_code == 404
    # 未登录 401
    assert client.get("/v1/banks").status_code == 401


def test_archived_bank_rejects_writes(client):
    headers = make_user(client, "alice")
    bank = make_bank(client, headers)
    client.delete(f"/v1/banks/{bank}", headers=headers)
    assert client.post(
        f"/v1/banks/{bank}/import", json={"questions": SAMPLE_QUESTIONS}, headers=headers
    ).status_code == 409
    assert client.post(
        f"/v1/banks/{bank}/questions", json={"question": "测试样例：新题"}, headers=headers
    ).status_code == 409
