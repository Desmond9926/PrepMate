"""材料服务测试：上传/解析（含 PPTX）、指纹去重、版本、归属隔离、01 接口不受影响。"""

import io
import json

import pytest
from fastapi.testclient import TestClient
from pptx import Presentation
from pptx.util import Inches

import app_config
import intake
import server


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "materials.sqlite3"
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


def make_project(client, headers, name="测试项目"):
    return client.post("/v1/projects", json={"name": name}, headers=headers).json()["public_id"]


def upload(client, headers, project_id, text, kind="report", filename="测试报告.txt"):
    meta = {"kind": kind, "filename": filename, "url": "https://example.org/report", "published_at": None}
    return client.post(
        f"/v1/projects/{project_id}/materials",
        data={"metadata": json.dumps(meta), "text": text},
        headers=headers,
    )


def test_upload_version_and_duplicate(client):
    headers = make_user(client, "alice")
    project_id = make_project(client, headers)
    first = upload(client, headers, project_id, "第一版内容：做了消融实验。\n第二段。")
    assert first.status_code == 201
    data = first.json()
    assert data["version"] == 1 and data["kind"] == "report"
    assert "duplicate" not in data
    assert len(data["blocks"]) == 2
    assert data["sources"][0]["source_id"] == f"{data['id']}:0"
    assert "消融实验" in data["sources"][0]["text"]

    # 相同内容重复上传 → duplicate
    dup = upload(client, headers, project_id, "第一版内容：做了消融实验。\n第二段。")
    assert dup.status_code == 200 and dup.json()["duplicate"] is True
    assert dup.json()["version"] == 1

    # 内容变化 → 新版本
    v2 = upload(client, headers, project_id, "第二版内容：补充了对照实验。")
    assert v2.status_code == 201
    assert v2.json()["version"] == 2
    assert v2.json()["document_id"] == data["document_id"]

    # 列表含版本数与片段数
    listing = client.get(f"/v1/projects/{project_id}/materials", headers=headers)
    assert listing.status_code == 200
    row = listing.json()[0]
    assert row["doc_versions"] == 2 and row["block_count"] == 1


def test_material_detail_and_delete(client):
    headers = make_user(client, "alice")
    project_id = make_project(client, headers)
    material = upload(client, headers, project_id, "内容甲。").json()
    detail = client.get(f"/v1/materials/{material['id']}", headers=headers)
    assert detail.status_code == 200 and detail.json()["filename"] == "测试报告.txt"
    assert client.delete(f"/v1/materials/{material['id']}", headers=headers).status_code == 200
    assert client.get(f"/v1/materials/{material['id']}", headers=headers).status_code == 404


def test_ownership_isolation(client):
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    project_id = make_project(client, alice)
    # B 不能向 A 的项目上传
    r = client.post(
        f"/v1/projects/{project_id}/materials",
        data={"metadata": json.dumps({"kind": "note", "filename": "x"}), "text": "内容"},
        headers=bob,
    )
    assert r.status_code == 404
    material = upload(client, alice, project_id, "A 的材料。").json()
    # B 看不到/删不掉 A 的材料
    assert client.get(f"/v1/materials/{material['id']}", headers=bob).status_code == 404
    assert client.delete(f"/v1/materials/{material['id']}", headers=bob).status_code == 404
    # 未登录 401
    assert client.get(f"/v1/materials/{material['id']}").status_code == 401


def test_invalid_kind_and_duplicate_input(client):
    headers = make_user(client, "alice")
    project_id = make_project(client, headers)
    r = client.post(
        f"/v1/projects/{project_id}/materials",
        data={"metadata": json.dumps({"kind": "policy", "filename": "x"}), "text": "内容"},
        headers=headers,
    )
    assert r.status_code == 422
    # 同时给文件和文本 → 422
    r = client.post(
        f"/v1/projects/{project_id}/materials",
        data={
            "metadata": json.dumps({"kind": "note", "filename": "x"}),
            "text": "内容",
        },
        files={"file": ("a.txt", b"content", "text/plain")},
        headers=headers,
    )
    assert r.status_code == 422


def test_pptx_parse_via_intake():
    prs = Presentation()
    slide1 = prs.slides.add_slide(prs.slide_layouts[5])
    slide1.shapes.title.text = "Transformer 简介"
    box = slide1.shapes.add_textbox(Inches(1), Inches(1.5), Inches(8), Inches(1))
    box.text_frame.text = "自注意力机制"
    table_shape = slide1.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(6), Inches(1.5))
    table_shape.table.cell(0, 0).text = "层数"
    table_shape.table.cell(0, 1).text = "参数量"
    slide1.notes_slide.notes_text_frame.text = "讲解重点"
    slide2 = prs.slides.add_slide(prs.slide_layouts[5])
    slide2.shapes.title.text = "注意力公式"
    out = io.BytesIO()
    prs.save(out)
    blocks = intake.parse("slides.pptx", out.getvalue())
    page1 = [b["text"] for b in blocks if b["locator"].startswith("PPTX 第 1 页")]
    assert page1
    text_all = " ".join(page1)
    assert "Transformer 简介" in text_all
    assert "自注意力机制" in text_all
    assert "层数" in text_all and "参数量" in text_all
    assert "讲解重点" in text_all
    assert any("PPTX 第 2 页" in b["locator"] for b in blocks)


def test_pptx_upload_end_to_end(client):
    headers = make_user(client, "alice")
    project_id = make_project(client, headers)
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "项目汇报"
    out = io.BytesIO()
    prs.save(out)
    r = client.post(
        f"/v1/projects/{project_id}/materials",
        data={"metadata": json.dumps({"kind": "report", "filename": "汇报.pptx"})},
        files={"file": ("汇报.pptx", out.getvalue(), "application/vnd.openxmlformats-officedocument.presentationml.presentation")},
        headers=headers,
    )
    assert r.status_code == 201
    assert r.json()["blocks"][0]["locator"] == "PPTX 第 1 页 · 片段 1"


def test_legacy_imports_still_reject_material_kinds(client):
    """01 的 /v1/imports 行为不变：不接受 resume/report/paper/note（管理员身份提交）。"""
    import auth
    import db

    client.post("/v1/auth/register", json={"username": "boss", "password": "password123"})
    with db.connect() as con:
        auth.promote_admin(con, "boss")
    token = client.post(
        "/v1/auth/login", json={"username": "boss", "password": "password123"}
    ).json()["token"]
    r = client.post(
        "/v1/imports",
        data={
            "metadata": json.dumps(
                {"kind": "resume", "filename": "简历", "url": "https://example.org/cv"}
            ),
            "text": "内容",
        },
        headers={"Authorization": "Bearer " + token},
    )
    assert r.status_code == 422
