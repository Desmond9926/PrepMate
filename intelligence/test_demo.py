import io
import json
import os
import sqlite3

import pytest
from docx import Document
from fastapi.testclient import TestClient

import app_config
import auth
import db as dbmod
import model_config
import search_config
import server
from intake import parse


@pytest.fixture(autouse=True)
def isolated_model_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(model_config, "CONFIG_FILE", tmp_path / "config" / "model.dat")
    monkeypatch.setattr(
        search_config, "CONFIG_FILE", tmp_path / "config" / "search.dat"
    )
    for name in list(os.environ):
        if name == "PREPMATE_MODEL" or name.startswith("PREPMATE_MODEL_"):
            monkeypatch.delenv(name)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "only-test.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    with TestClient(server.app) as c:
        # 认证收口后：旧版接口一律要求登录。
        # admin1 = 管理员（公共资料维护 + 模型/搜索配置）；user1 = 普通用户。
        for name in ("admin1", "user1"):
            c.post(
                "/v1/auth/register",
                json={"username": name, "password": "password123"},
            )
        with dbmod.connect() as con:
            auth.promote_admin(con, "admin1")
        admin_token = c.post(
            "/v1/auth/login", json={"username": "admin1", "password": "password123"}
        ).json()["token"]
        user_token = c.post(
            "/v1/auth/login", json={"username": "user1", "password": "password123"}
        ).json()["token"]
        c.admin = {"Authorization": "Bearer " + admin_token}
        c.user = {"Authorization": "Bearer " + user_token}
        yield c


def intake(
    c, text="示例：请携带证件。\n不相关段落。", date="2025-04-02", kind="policy"
):
    meta = {
        "kind": kind,
        "filename": "虚拟示例",
        "url": "https://example.org/sample",
        "published_at": date,
    }
    if kind == "policy":
        meta["scope"] = {
            "school": "测试大学",
            "college": "测试学院",
            "admission_year": 2026,
            "stage": "预报名",
        }
    else:
        meta.update(
            mentor_id="test:one",
            author="示例作者",
            profile_url="https://example.org/author",
        )
    return c.post(
        "/v1/imports",
        data={"metadata": json.dumps(meta), "text": text},
        headers=getattr(c, "admin", {}),
    )


def publish(c, key, state="必做", index=0, value="携带证件"):
    item = {"index": index, "topic": "报到材料", "value": value, "state": state}
    return c.post(
        f"/v1/imports/{key}/publish",
        json={"items": [item]},
        headers=getattr(c, "admin", {}),
    )


def test_manual_flow_sqlite_and_history(client):
    c = client
    first = intake(c).json()
    key = first["id"]
    assert first["version"] == 1 and len(first["blocks"]) == 2
    assert intake(c).json()["duplicate"]
    assert c.post("/v1/sources/search", json={}, headers=c.user).json()["sources"] == []
    assert publish(c, key, index=2).status_code == 422
    assert c.post(f"/v1/imports/{key}/suggest", headers=c.admin).status_code == 409
    a = publish(c, key).json()["sources"][0]
    assert a["text"] == "示例：请携带证件。"
    assert publish(c, key).status_code == 409
    assert c.delete(f"/v1/imports/{key}", headers=c.admin).status_code == 409
    assert c.post("/v1/sources/search", json={"query": "证件"}, headers=c.user).json()["sources"] == [a]
    assert (
        c.post(
            "/v1/sources/search",
            json={"filters": {"admission_year": 2025}},
            headers=c.user,
        ).json()["sources"]
        == []
    )
    assert c.put(f"/v1/checklist/{a['source_id']}?done=true", headers=c.user).status_code == 200
    second = intake(c, "材料调整为申请表。", date="2025-04-09").json()
    assert c.get("/v1/library", headers=c.user).json()["sources"] == [a]
    b = publish(c, second["id"], value="申请表").json()["sources"][0]
    assert (
        b["version"] == 2
        and b["document_id"] == a["document_id"]
        and b["source_id"] != a["source_id"]
    )
    assert c.post("/v1/sources/search", json={"query": "证件"}, headers=c.user).json()["sources"] == []
    assert c.post(
        "/v1/sources/search",
        json={"filters": {"as_of": "2025-04-03"}},
        headers=c.user,
    ).json()["sources"] == [a]
    old = c.post(
        "/v1/sources/resolve",
        json={"source_ids": [a["source_id"], "missing"]},
        headers=c.user,
    ).json()
    assert old == {"sources": [a], "missing_ids": ["missing"]}
    with TestClient(server.app) as reopened:
        reopened.post(
            "/v1/auth/register",
            json={"username": "user1", "password": "password123"},
        )
        token = reopened.post(
            "/v1/auth/login",
            json={"username": "user1", "password": "password123"},
        ).json()["token"]
        headers = {"Authorization": "Bearer " + token}
        data = reopened.get("/v1/library", headers=headers).json()
        assert data["sources"] == [b] and data["done"] == [a["source_id"]]
    with sqlite3.connect(server.DB) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_examples_isolated(client):
    samples = json.loads(
        (server.ROOT.parent / "docs" / "01_sources_search.examples.json").read_text(
            encoding="utf-8-sig"
        )
    )
    assert len(samples["cases"]) == 7
    for case in samples["cases"]:
        data = client.post(
            "/v1/sources/search?demo=true", json=case["request"], headers=client.user
        ).json()["sources"]
        expected = case["response"]["sources"]
        assert [s["source_id"] for s in data] == [s["source_id"] for s in expected], (
            case["id"]
        )
        for actual, ref in zip(data, expected):
            assert all(actual[k] == v for k, v in ref.items())
        assert not client.post(
            "/v1/sources/search", json=case["request"], headers=client.user
        ).json()["sources"]


def test_mentor_is_not_policy(client):
    key = intake(client, kind="mentor_paper").json()["id"]
    assert publish(client, key).status_code == 422
    assert publish(client, key, state="参考").status_code == 200
    assert not client.post(
        "/v1/sources/search",
        json={"kinds": ["mentor_paper"], "filters": {"mentor_id": "other"}},
        headers=client.user,
    ).json()["sources"]


def test_manual_only(client):
    assert (
        client.post(
            "/v1/imports",
            data={"metadata": "{}", "text": "bad"},
            headers=client.admin,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/v1/sources/search",
            json={"kinds": ["unknown"]},
            headers=client.user,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/v1/sources/search", headers={"origin": "https://example.org"}, json={}
        ).status_code
        == 403
    )
    key = intake(client).json()["id"]
    assert client.delete(f"/v1/imports/{key}", headers=client.admin).status_code == 200
    assert client.get("/v1/library", headers=client.user).json()["drafts"] == []


def test_docx_and_empty_files():
    out = io.BytesIO()
    doc = Document()
    doc.add_paragraph("第一段")
    t = doc.add_table(rows=1, cols=2)
    t.cell(0, 0).text = "日期"
    t.cell(0, 1).text = "待定"
    doc.save(out)
    parts = parse("example.docx", out.getvalue())
    assert parts[1]["text"] == "日期 | 待定" and "表格行" in parts[1]["locator"]
    for name, raw in [
        ("a.txt", b"  "),
        ("unknown.html", b"html"),
        ("bad.pdf", b"wrong"),
    ]:
        with pytest.raises(ValueError):
            parse(name, raw)


def test_model_requires_manual_publication(client, monkeypatch):
    import httpx

    key = intake(client).json()["id"]
    monkeypatch.setenv("PREPMATE_MODEL_URL", "https://example.org/mock")
    monkeypatch.setenv("PREPMATE_MODEL_KEY", "dummy")
    monkeypatch.setenv("PREPMATE_MODEL", "mock")

    def fake(url, **kwargs):
        assert url == "https://example.org/mock"
        annotation = {"index": 0, "topic": "测试", "value": "请核对原文。"}
        message = json.dumps({"items": [annotation]})
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": message}}]},
        )

    monkeypatch.setattr(httpx, "post", fake)
    response = client.post(f"/v1/imports/{key}/suggest", headers=client.admin)
    assert response.json()["items"][0]["index"] == 0
    assert client.get("/v1/library", headers=client.user).json()["sources"] == []


def ask(client, message, chat_id=None, center="intel", online=True):
    r = client.post(
        "/v1/chat",
        json={
            "center": center,
            "message": message,
            "chat_id": chat_id,
            "online": online,
        },
        headers=getattr(client, "user", {}),
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_dialogue_missing_school_compares_after_clarification(client, monkeypatch):
    import live

    calls = []

    async def online(ctx):
        calls.append(ctx)
        return [], "empty"

    monkeypatch.setattr(live, "online", online)
    assert client.get("/v1/chats", headers=client.user).json() == []
    assert "sources" not in client.get("/v1/studio", headers=client.user).json()
    first = ask(client, "帮我对比两届推免政策")
    key = first["chat_id"]
    assert "哪所" in first["reply"]["answer"] and not first["reply"]["results"]
    second = ask(client, "南京大学人工智能学院", key)
    assert "入学年份" in second["reply"]["answer"] and not calls
    last = ask(client, "2027级硕士的推荐信", key)
    assert calls[0]["years"] == [2027, 2026]
    assert calls[0]["college"] == "人工智能学院" and calls[0]["topic"] == "推荐信"
    assert not last["reply"]["results"] and "未找到" in last["reply"]["answer"]
    assert len(client.get("/v1/chats/" + key, headers=client.user).json()["turns"]) == 3
    assert client.get("/v1/chats", headers=client.user).json()[0]["center"] == "intel"
    assert (
        client.post(
            "/v1/chat",
            json={"center": "growth", "message": "复盘", "chat_id": key},
            headers=client.user,
        ).status_code
        == 409
    )
    assert client.delete("/v1/chats/" + key, headers=client.user).status_code == 200
    assert client.get("/v1/chats/" + key, headers=client.user).status_code == 404
    with sqlite3.connect(server.DB) as con:
        assert con.execute("select count(*) from turns").fetchone()[0] == 0
    assert client.post("/v1/chat", json={"message": "    "}, headers=client.user).status_code == 422


def test_live_pages_reloaded_history_is_snapshot(client, monkeypatch):
    import live

    base = "https://admission.example.edu.cn/news/"
    monkeypatch.setitem(live.INDEXES, "示范大学数据学院", [base])
    counter = []

    async def fetch(_client, url, _base):
        if url == base:
            counter.append(url)
            doc = """<a href="scope">示范大学数据学院2027年接收推荐免试研究生办法</a>
                   <a href="prior">示范大学数据学院2026年接收推荐免试研究生办法</a>
                   <a href="list">示范大学2027年接收推荐免试研究生拟录取名单公示</a>
                   <a href="https://others.edu.cn/news">示范大学2027年推免通知</a>"""
        else:
            assert url in [base + "scope", base + "prior"]
            count = 5 if url.endswith("prior") else len(counter)
            doc = (
                "<article>申请直博者须提交三封专家推荐信。申请硕士者须提交"
                + str(count)
                + "份推荐信。"
                + "请申请者阅读原通知。" * 4
                + "</article>"
            )
        return live.Page(url, doc.encode())

    monkeypatch.setattr(live, "fetch", fetch)
    first = ask(client, "我想了解示范大学数据学院2027年推免硕士，需要推荐信吗？")
    key = first["chat_id"]
    assert (
        "1份推荐信" in first["reply"]["answer"]
        and "直博" not in first["reply"]["answer"]
    )
    assert (
        len(first["reply"]["results"]) == 1
        and first["reply"]["results"][0]["url"] == base + "scope"
    )
    assert "2份推荐信" in ask(client, "再查一次", key)["reply"]["answer"]
    third = ask(client, "上一届呢？", key)["reply"]
    assert third["context"]["years"] == [2026] and "5份推荐信" in third["answer"]
    assert len(counter) == 3
    assert (
        "1份推荐信"
        in client.get("/v1/chats/" + key, headers=client.user).json()["turns"][0]["reply"]["answer"]
    )
    assert len(counter) == 3
    assert not client.get("/v1/library", headers=client.user).json()["sources"]


def test_intel_archive_auto_saves_only_grounded_answers_and_survives_chat_delete(
    client, monkeypatch
):
    import live

    source = {
        "origin": "official",
        "title": "测试大学 2027 年推免通知",
        "url": "https://admission.example.edu.cn/notice",
        "year": 2027,
        "pdf_url": "https://admission.example.edu.cn/notice.pdf",
        "passages": [{"locator": "第 2 页", "text": "报名截止时间为 7 月 15 日。"}],
    }
    calls = []

    async def online(ctx):
        calls.append(ctx)
        return [source], "ok"

    monkeypatch.setattr(live, "online", online)
    first = ask(client, "测试大学2027年推免报名截止时间")
    item_id = first["intel_id"]
    assert item_id and first["favorite"] is False
    item = client.get(f"/v1/intel/{item_id}", headers=client.user).json()
    assert item["reply"]["results"][0]["passages"] == source["passages"]
    assert item["school"] == "测试大学" and item["years"] == [2027]

    assert client.put(
        f"/v1/intel/{item_id}/favorite?value=true", headers=client.user
    ).json() == {
        "id": item_id,
        "favorite": True,
    }
    repeated = ask(client, "测试大学2027年推免报名截止时间")
    assert repeated["intel_id"] == item_id and repeated["favorite"] is True
    assert len(client.get("/v1/intel", headers=client.user).json()) == 1
    assert len(client.get("/v1/intel", params={"q": "截止 7月15日"}, headers=client.user).json()) == 1
    assert client.get("/v1/intel", params={"q": "不存在的关键词"}, headers=client.user).json() == []

    # Details and keyword search use only the saved JSON, not external retrieval.
    detail = client.get(f"/v1/intel/{item_id}", headers=client.user).json()
    assert detail["reply"]["answer"] == first["reply"]["answer"]
    assert len(calls) == 2
    assert client.delete("/v1/chats/" + first["chat_id"], headers=client.user).status_code == 200
    assert client.get(f"/v1/intel/{item_id}", headers=client.user).json()["favorite"] is True


def test_intel_archive_skips_ungrounded_results_and_deletion_stays_separate(
    client, monkeypatch
):
    import live

    async def empty(_ctx):
        return [
            {
                "origin": "official",
                "title": "空片段",
                "url": "https://example.org",
                "year": 2027,
                "passages": [],
            }
        ], "empty"

    monkeypatch.setattr(live, "online", empty)
    turn = ask(client, "测试大学2027推免政策")
    assert turn["intel_id"] is None
    assert client.get("/v1/intel", headers=client.user).json() == []
    assert client.get("/v1/intel/999", headers=client.user).status_code == 404
    assert client.put("/v1/intel/999/favorite?value=true", headers=client.user).status_code == 404
    assert client.delete("/v1/intel/999", headers=client.user).status_code == 404


def test_intel_archive_upgrade_backfill_is_idempotent_and_does_not_resurrect_deleted(
    tmp_path,
):
    import archive

    path = tmp_path / "legacy.sqlite3"
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE chats(id TEXT PRIMARY KEY, center TEXT, title TEXT, updated TEXT,
            user_id TEXT NOT NULL DEFAULT 'local');
        CREATE TABLE turns(id INTEGER PRIMARY KEY, chat_id TEXT, message TEXT, reply TEXT, created TEXT,
            user_id TEXT NOT NULL DEFAULT 'local');
        INSERT INTO chats VALUES ('intel', 'intel', 'question', '2026-01-01', 'local');
        INSERT INTO chats VALUES ('interview', 'interview', 'question', '2026-01-01', 'local');
    """)
    grounded_reply = {
        "answer": "原文确认了报名时间 [1]。",
        "context": {"school": "测试大学", "topic": "时间", "years": [2027]},
        "results": [
            {
                "origin": "official",
                "title": "通知",
                "url": "https://example.org/notice",
                "passages": [{"locator": "第 1 页", "text": "截止 7 月 15 日"}],
            }
        ],
    }
    empty_reply = {"answer": "没有依据。", "context": {}, "results": []}
    con.execute(
        "INSERT INTO turns VALUES (1,'intel','问题',?,'2026-01-01','local')",
        (json.dumps(grounded_reply),),
    )
    con.execute(
        "INSERT INTO turns VALUES (2,'intel','没有命中',?,'2026-01-02','local')",
        (json.dumps(empty_reply),),
    )
    con.execute(
        "INSERT INTO turns VALUES (3,'interview','面试回答',?,'2026-01-03','local')",
        (json.dumps(grounded_reply),),
    )
    con.commit()
    archive.initialize(con)
    items = archive.listing(con, "")
    assert len(items) == 1 and items[0]["message"] == "问题"
    assert (
        con.execute("SELECT intel_id FROM turns WHERE id=1").fetchone()[0]
        == items[0]["id"]
    )
    con.execute("DELETE FROM intel_items WHERE id=?", (items[0]["id"],))
    con.commit()
    archive.initialize(con)
    assert archive.listing(con, "") == []
    con.close()


def test_offline_reviewed_only_and_failed_fetch(client, monkeypatch):
    import live

    attempts = []

    async def fail(ctx):
        attempts.append(ctx)
        raise TimeoutError

    monkeypatch.setattr(live, "online", fail)
    q = "测试大学测试学院2026级的材料清单"
    draft = intake(client).json()
    assert not ask(client, q, online=False)["reply"]["results"]
    publish(client, draft["id"])
    offline = ask(client, q, online=False)["reply"]
    assert not attempts and offline["status"] == "off"
    assert (
        offline["results"][0]["origin"] == "local" and "携带证件" in offline["answer"]
    )
    unavailable = ask(client, q)["reply"]
    assert unavailable["status"] == "unavailable" and len(attempts) == 1
    assert (
        unavailable["results"][0]["origin"] == "local"
        and "未能读取官网" in unavailable["answer"]
    )
    assert not ask(client, "2028年呢？", online=False)["reply"]["results"]
    assert not ask(client, "测试大学其他学院2026级推免政策", online=False)["reply"][
        "results"
    ]
    assert not ask(client, "南京大学人工智能学院2027推免政策", online=False)["reply"][
        "results"
    ]


def test_center_training_real_answers_only(client):
    assert "没有" in ask(client, "我的表现", center="growth")["reply"]["answer"]
    start = ask(client, "我想练习科研面试", center="interview")
    key = start["chat_id"]
    assert "没有" in ask(client, "回顾", center="growth")["reply"]["answer"]
    text = "我实现了对照实验，准确率提升了两点。"
    follow = ask(client, text, key, "interview")
    assert "对照实验" in follow["reply"]["answer"]
    assert text in ask(client, "回顾科研练习", center="growth")["reply"]["answer"]
    end = ask(client, "控制数据划分和训练轮数", key, "interview")
    assert end["reply"]["finished"]
    assert (
        "控制数据划分"
        in ask(client, "最近一次作答", center="growth")["reply"]["answer"]
    )
    client.delete("/v1/chats/" + key, headers=client.user)
    assert "没有" in ask(client, "我的表现", center="growth")["reply"]["answer"]


def test_scope_and_evidence_boundaries():
    import chat
    import live

    ctx = chat.understand("南大AI学院2027年硕士推荐信", {}, [])
    assert ctx["school"] == "南京大学" and ctx["college"] == "人工智能学院"
    assert chat.understand("换成北大呢", ctx, [])["college"] == ""
    assert chat.understand("与2026年相比呢", ctx, [])["years"] == [2027, 2026]
    assert chat.understand("最新一届呢", ctx, [])["years"] == []
    assert chat.understand("上一届呢", ctx, [])["years"] == [2026]
    for title in [
        "2027年优秀大学生夏令营通知",
        "2026年推免生接收办法",
        "2027年推免拟录取名单",
        "2027年推免专项计划报名",
    ]:
        assert live.rank_title(title, ctx) < 0
    blocks = [
        ("PDF 第 1 页", "接收细则。申请直博者须提交"),
        ("PDF 第 2 页", "两封专家推荐信。申请硕士无需提交推荐信。"),
    ]
    assert live.excerpt(blocks, ctx) == [("PDF 第 2 页", "申请硕士无需提交推荐信。")]
    assert "申请直博" in live.excerpt(blocks, {**ctx, "degree": "直博"})[0][1]
    assert not live.allowed("http://university.edu.cn/article")
    assert not live.allowed("https://university.edu.cn.example.org/article")
    assert not live.same_site(
        "https://a.example.edu.cn/news", "https://university.edu.cn"
    )
    assert live.same_site("https://b.example.edu.cn/news", "https://a.example.edu.cn/")


def test_search_provider_only_gets_structured_query(monkeypatch):
    import asyncio

    import chat
    import live

    ctx = chat.understand(
        "帮我查示范大学2027级硕士推荐信，个人陈述内容不应发送", {}, []
    )
    monkeypatch.delenv("PREPMATE_SEARCH_KEY", raising=False)

    class FakeSearch:
        async def get(self, url, params):
            assert url == "https://www.bing.com/search"
            assert "个人陈述" not in params["q"] and "示范大学" in params["q"]
            return self

        def raise_for_status(self):
            pass

        content = """<rss><channel>
        <item><title>示范大学2027年推免接收工作办法</title><link>https://a.example.edu.cn/news</link></item>
        <item><title>示范大学2027年推免接收工作办法</title><link>https://ad.example.org/news</link></item>
        <item><title>示范大学2026年推免接收工作办法</title><link>https://a.example.edu.cn/old</link></item>
        </channel></rss>""".encode()

    assert asyncio.run(live.discovery(FakeSearch(), ctx, 2027)) == [
        ("示范大学2027年推免接收工作办法", "https://a.example.edu.cn/news")
    ]


def test_openai_compatible_client_payload(monkeypatch):
    import httpx

    import llm

    monkeypatch.delenv("PREPMATE_MODEL_URL", raising=False)
    monkeypatch.setenv("PREPMATE_MODEL_BASE_URL", "https://model.example/v1/")
    monkeypatch.setenv("PREPMATE_MODEL", "demo-chat")
    monkeypatch.setenv("PREPMATE_MODEL_KEY", "secret-for-test")
    seen = {}

    def fake(url, **kwargs):
        seen.update(url=url, **kwargs)
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": '{"answer":"ok"}'}}]},
        )

    monkeypatch.setattr(httpx, "post", fake)
    assert llm.json_sync([{"role": "user", "content": "hello"}]) == {"answer": "ok"}
    assert seen["url"] == "https://model.example/v1/chat/completions"
    assert seen["headers"]["authorization"] == "Bearer secret-for-test"
    assert seen["json"]["model"] == "demo-chat"
    assert seen["json"]["response_format"] == {"type": "json_object"}


def test_sync_client_retries_without_response_format(monkeypatch):
    import httpx

    import llm

    monkeypatch.setenv(
        "PREPMATE_MODEL_URL", "https://model.example/v1/chat/completions"
    )
    monkeypatch.setenv("PREPMATE_MODEL", "demo-chat")
    responses = [
        httpx.Response(
            400,
            request=httpx.Request("POST", "https://model.example/v1/chat/completions"),
            json={"error": {"message": "response_format is unsupported"}},
        ),
        httpx.Response(
            200,
            request=httpx.Request("POST", "https://model.example/v1/chat/completions"),
            json={"choices": [{"message": {"content": '{"answer":"ok"}'}}]},
        ),
    ]
    payloads = []

    def fake(url, **kwargs):
        payloads.append(kwargs["json"])
        return responses.pop(0)

    monkeypatch.setattr(httpx, "post", fake)
    assert llm.json_sync([{"role": "user", "content": "hello"}]) == {"answer": "ok"}
    assert len(payloads) == 2
    assert payloads[0]["response_format"] == {"type": "json_object"}
    assert "response_format" not in payloads[1]


def test_configured_model_enhances_grounded_intelligence(client, monkeypatch):
    import chat

    draft = intake(client, "材料清单：须提交本科成绩单。", date="2026-06-01").json()
    source = publish(client, draft["id"], value="须提交本科成绩单").json()["sources"][0]
    calls = []

    async def fake_json(messages, timeout=None):
        calls.append((messages, timeout))
        if "意图抽取器" in messages[0]["content"]:
            return {
                "school": "测试大学",
                "college": "测试学院",
                "years": [2026],
                "degree": "硕士",
                "topic": "材料",
                "compare": False,
            }
        assert (
            source["filename"] in messages[1]["content"]
            or "本科成绩单" in messages[1]["content"]
        )
        return {"answer": "申请材料中需要提交本科成绩单。[1]"}

    monkeypatch.setattr(chat.llm, "configured", lambda: True)
    monkeypatch.setattr(chat.llm, "json_async", fake_json)
    result = ask(client, "帮我看看这个学校的材料要求", online=False)["reply"]
    assert result["answer"] == "申请材料中需要提交本科成绩单。[1]"
    assert result["answer_mode"] == "model"
    assert result["context"]["school"] == "测试大学"
    assert len(calls) == 2


def test_configured_model_failure_falls_back_to_rules(client, monkeypatch):
    import chat
    import llm

    draft = intake(client, "申请材料：须提交本科成绩单。", date="2026-06-02").json()
    publish(client, draft["id"], value="须提交本科成绩单")

    async def fail(*args, **kwargs):
        raise llm.ModelError("simulated outage")

    monkeypatch.setattr(chat.llm, "configured", lambda: True)
    monkeypatch.setattr(chat.llm, "json_async", fail)
    result = ask(client, "测试大学测试学院2026级材料清单", online=False)["reply"]
    assert "本科成绩单" in result["answer"]
    assert result["answer_mode"] == "rules"


SETTINGS = "/v1/model/settings"
TEST_MODEL = "/v1/model/test"


def test_saved_model_settings_take_effect_without_exposing_key(client, monkeypatch):
    import httpx

    assert client.get(SETTINGS, headers=client.user).json()["source"] == "none"
    key = "demo-only-example-secret"
    form = {"endpoint": "https://models.example/v1/", "model": "demo", "api_key": key}
    response = client.put(SETTINGS, json=form, headers=client.admin)
    assert (
        response.status_code == 200 and response.headers["cache-control"] == "no-store"
    )
    assert (
        response.json()
        == client.get(SETTINGS, headers=client.user).json()
        == {
            "source": "local",
            "enabled": True,
            "endpoint": "https://models.example/v1/chat/completions",
            "model": "demo",
            "timeout": 30,
            "temperature": 0.2,
            "has_key": True,
        }
    )
    assert key not in response.text and key not in repr(server.llm.settings())
    assert key.encode() not in server.DB.read_bytes()
    if os.name == "nt":
        assert key.encode() not in model_config.CONFIG_FILE.read_bytes()
    else:
        assert model_config.CONFIG_FILE.stat().st_mode & 0o077 == 0
    assert client.get("/v1/studio", headers=client.user).json()["model_enabled"]

    form.update(
        endpoint="https://models.example",
        model="other",
        api_key="",
        timeout=9,
        temperature=0,
    )
    assert client.put(SETTINGS, json=form, headers=client.admin).json()["has_key"]

    def fake(url, **kwargs):
        assert url == "https://models.example/v1/chat/completions"
        assert kwargs["headers"]["authorization"] == "Bearer " + key
        assert kwargs["timeout"] == 9 and kwargs["json"]["temperature"] == 0
        assert kwargs["json"]["model"] == "other"
        item = {"index": 0, "topic": "报到", "value": "携带证件"}
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": json.dumps({"items": [item]})}}]},
        )

    monkeypatch.setattr(httpx, "post", fake)
    draft_id = intake(client).json()["id"]
    assert (
        client.post(
            f"/v1/imports/{draft_id}/suggest", headers=client.admin
        ).json()["items"][0]["topic"]
        == "报到"
    )
    assert (
        client.put(
            SETTINGS, json={**form, "api_key": "replacement"}, headers=client.admin
        ).status_code
        == 200
    )
    assert server.llm.settings().key == "replacement"
    assert client.delete(SETTINGS, headers=client.admin).json()["source"] == "none"
    assert (
        not model_config.CONFIG_FILE.exists()
        and not client.get("/v1/studio", headers=client.user).json()["model_enabled"]
    )


def test_model_keys_are_bound_to_the_service_address(client):
    form = {"endpoint": "https://a.example", "model": "one", "api_key": "private-value"}
    assert client.put(SETTINGS, json=form, headers=client.admin).status_code == 200
    changed = {"endpoint": "https://b.example", "model": "two", "api_key": ""}
    assert client.put(SETTINGS, json=changed, headers=client.admin).status_code == 422
    assert client.post(TEST_MODEL, json=changed, headers=client.admin).status_code == 422
    assert (
        client.put(
            SETTINGS,
            json={**changed, "endpoint": "https://a.example/other"},
            headers=client.admin,
        ).status_code
        == 422
    )
    assert server.llm.settings().key == "private-value"
    local = client.put(
        SETTINGS,
        json={**changed, "endpoint": "http://127.0.0.1:11434"},
        headers=client.admin,
    ).json()
    assert local["enabled"] and not local["has_key"] and not server.llm.settings().key
    assert local["endpoint"] == "http://127.0.0.1:11434/v1/chat/completions"


def test_connection_test_is_isolated_and_redacts_failures(client, monkeypatch):
    import httpx

    ask(client, "不要发送本段对话", online=False)
    original = {"endpoint": "http://localhost:11434", "model": "active"}
    before = client.put(SETTINGS, json=original, headers=client.admin).json()
    candidate = {
        "endpoint": "https://b.example/v4",
        "model": "candidate",
        "api_key": "test-secret",
        "timeout": 7,
    }
    calls = []

    async def fake(self, url, *, headers, json, timeout=None):
        assert url == "https://b.example/v4/chat/completions" and timeout == 7
        assert headers["authorization"] == "Bearer test-secret"
        assert json["model"] == "candidate" and len(json["messages"]) == 1
        assert "不要发送本段对话" not in str(json) and "test-secret" not in str(json)
        calls.append(json)
        request = httpx.Request("POST", url)
        if len(calls) == 1:
            return httpx.Response(401, request=request, text="invalid key: test-secret")
        if len(calls) == 2:
            raise httpx.ReadTimeout("test-secret")
        text = (
            '{"unexpected":"test-secret"}'
            if len(calls) == 3
            else '{"ok":true,"data":"test-secret"}'
        )
        return httpx.Response(
            200, request=request, json={"choices": [{"message": {"content": text}}]}
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake)
    for hint in ("认证失败", "超时", "JSON"):
        r = client.post(TEST_MODEL, json=candidate, headers=client.admin)
        assert r.status_code == 502 and hint in r.text and "test-secret" not in r.text
    assert client.post(TEST_MODEL, json=candidate, headers=client.admin).json() == {"ok": True}
    assert (
        client.get(SETTINGS, headers=client.user).json() == before
        and len(client.get("/v1/chats", headers=client.user).json()) == 1
    )


def test_model_settings_validation_does_not_echo_input(client):
    form = {
        "endpoint": "https://a.example",
        "api_key": "private-value",
        "model": "demo",
    }
    for invalid in (
        {"model": " "},
        {"api_key": ["private-value"]},
        {"timeout": 0},
        {"temperature": 2},
        {"endpoint": "https://a.example:77777"},
        {"endpoint": "http://a.example"},
        {"endpoint": "https://a.example?key=private-value"},
        {"endpoint": "https://private-value@a.example"},
        {"api_key": "Bearer private-value"},
        {"extra": "private-value"},
    ):
        response = client.put(SETTINGS, json={**form, **invalid}, headers=client.admin)
        assert response.status_code == 422 and "private-value" not in response.text
        assert response.headers["cache-control"] == "no-store"
    for origin in ["https://elsewhere.example", "http://localhost:9000"]:
        assert (
            client.put(
                SETTINGS, json=form, headers={**client.admin, "origin": origin}
            ).status_code
            == 403
        )
    assert not model_config.CONFIG_FILE.exists()


def test_clear_restores_environment_and_invalid_file_fails_closed(client, monkeypatch):
    monkeypatch.setenv("PREPMATE_MODEL_BASE_URL", "https://a.example")
    monkeypatch.setenv("PREPMATE_MODEL_KEY", "environment-secret")
    monkeypatch.setenv("PREPMATE_MODEL", "env-model")
    original = client.get(SETTINGS, headers=client.user).json()
    assert original["source"] == "env" and original["has_key"]
    assert "environment-secret" not in str(original)
    update = {"endpoint": original["endpoint"], "model": "local-model"}
    assert client.put(SETTINGS, json=update, headers=client.admin).json()["source"] == "local"
    assert server.llm.settings().key == "environment-secret"
    assert server.llm.settings().api_key is None
    monkeypatch.setenv("PREPMATE_MODEL_KEY", "rotated")
    assert server.llm.settings().key == "rotated"
    model_config.CONFIG_FILE.write_bytes(b"invalid data")
    assert client.get(SETTINGS, headers=client.user).json()["source"] == "invalid"
    assert not server.llm.configured()
    assert client.delete(SETTINGS, headers=client.admin).json() == original
    assert server.llm.settings().model == "env-model"


SEARCH_SETTINGS = "/v1/search/settings"
SEARCH_TEST = "/v1/search/test"


def test_search_key_ui_api_is_separate_encrypted_and_takes_effect(client, monkeypatch):
    import httpx

    import live

    assert client.get(SEARCH_SETTINGS, headers=client.user).json() == {
        "source": "none",
        "enabled": False,
        "has_key": False,
        "provider": "Bing RSS",
    }
    key = "search-demo-secret"
    form = {"api_key": key}
    response = client.put(SEARCH_SETTINGS, json=form, headers=client.admin)
    assert (
        response.status_code == 200 and response.headers["cache-control"] == "no-store"
    )
    assert response.json() == {
        "source": "local",
        "enabled": True,
        "has_key": True,
        "provider": "Tavily",
    }
    assert key not in response.text and key not in str(
        client.get(SEARCH_SETTINGS, headers=client.user).json()
    )
    if os.name == "nt":
        assert key.encode() not in search_config.CONFIG_FILE.read_bytes()
    else:
        assert search_config.CONFIG_FILE.stat().st_mode & 0o077 == 0

    calls = []

    async def fake_post(self, url, *, headers, json):
        calls.append((url, headers, json))
        request = httpx.Request("POST", url)
        if len(calls) == 1:
            return httpx.Response(401, request=request, text="search-demo-secret")
        return httpx.Response(200, request=request, json={"results": []})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    test_form = {"api_key": "candidate-key"}
    failed = client.post(SEARCH_TEST, json=test_form, headers=client.admin)
    assert failed.status_code == 502 and "candidate-key" not in failed.text
    assert "search-demo-secret" not in failed.text and search_config.current()[0] == key
    assert client.post(SEARCH_TEST, json=test_form, headers=client.admin).json() == {"ok": True}
    assert calls[0][0] == "https://api.tavily.com/search"
    assert calls[0][1]["Authorization"] == "Bearer candidate-key"
    assert calls[0][2] == {
        "query": "Tavily API connection test site:edu.cn",
        "max_results": 1,
        "search_depth": "basic",
        "include_answer": False,
    }
    assert search_config.current()[0] == key

    async def fake_discovery(self, url, *, headers, json):
        assert url == "https://api.tavily.com/search"
        assert headers["Authorization"] == "Bearer " + key
        assert (
            json["query"] == "南京大学 人工智能学院 2027 接收推荐免试研究生 site:edu.cn"
        )
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "results": [
                    {
                        "title": "南京大学人工智能学院2027年接收推荐免试研究生办法",
                        "url": "https://ai.nju.edu.cn/yjszs/2027tuimian.htm",
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_discovery)
    import asyncio

    async def discover():
        async with httpx.AsyncClient() as async_client:
            return await live.discovery(
                async_client,
                {
                    "school": "南京大学",
                    "college": "人工智能学院",
                    "stage": "",
                    "special": False,
                    "years": [2027],
                    "degree": "",
                    "topic": "政策",
                },
                2027,
            )

    found = asyncio.run(discover())
    assert found == [
        (
            "南京大学人工智能学院2027年接收推荐免试研究生办法",
            "https://ai.nju.edu.cn/yjszs/2027tuimian.htm",
        )
    ]

    assert client.delete(SEARCH_SETTINGS, headers=client.admin).json()["provider"] == "Bing RSS"
    assert not search_config.CONFIG_FILE.exists()


def test_search_key_environment_fallback_and_redacted_validation(client, monkeypatch):
    monkeypatch.setenv("PREPMATE_SEARCH_KEY", "environment-search-key")
    status = client.get(SEARCH_SETTINGS, headers=client.user)
    assert status.json() == {
        "source": "env",
        "enabled": True,
        "has_key": True,
        "provider": "Tavily",
    }
    assert "environment-search-key" not in status.text
    assert (
        client.put(SEARCH_SETTINGS, json={"api_key": ""}, headers=client.admin).json()
        == status.json()
    )
    invalid = client.put(
        SEARCH_SETTINGS,
        json={"api_key": "Bearer environment-search-key"},
        headers=client.admin,
    )
    assert invalid.status_code == 422 and "environment-search-key" not in invalid.text
    assert invalid.headers["cache-control"] == "no-store"
    assert (
        client.put(
            SEARCH_SETTINGS,
            json={"api_key": ["environment-search-key"]},
            headers=client.admin,
        ).status_code
        == 422
    )
    assert (
        "environment-search-key"
        not in client.put(
            SEARCH_SETTINGS,
            json={"api_key": ["environment-search-key"]},
            headers=client.admin,
        ).text
    )
    assert client.delete(SEARCH_SETTINGS, headers=client.admin).json()["source"] == "env"
