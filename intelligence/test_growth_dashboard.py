import asyncio

import pytest

import db
import growth_dashboard as dashboard
import llm
import rubrics
from test_sessions import client, make_user, MAIN_TURN


def complete(client, headers, module, answer="我负责数据处理。"):
    sid = client.post("/v1/sessions", headers=headers, json={"module": module}).json()[
        "public_id"
    ]
    path = "/v1/sessions/" + sid
    data = {
        **MAIN_TURN,
        "answer_status": "answered" if answer else "skipped",
        "answer": answer,
    }
    assert client.put(path + "/turns/Q01", headers=headers, json=data).is_success
    assert client.post(path + "/complete", headers=headers, json={}).is_success
    return sid


def fake(module):
    return {
        "items": [
            {
                "chain_id": "C01",
                "dimension": k,
                "level": 3,
                "reason": "已有具体说明",
                "met": ["职责清晰"],
                "missing": ["补充实例"],
                "quotes": [{"question_id": "Q01", "text": "数据处理"}],
            }
            for k in rubrics.RUBRICS[module]
        ],
        "next_step": "补充具体实例。",
    }


@pytest.mark.parametrize("module", ["英语面试", "专业知识", "综合素质"])
def test_generation_cache_and_scope(client, monkeypatch, module):
    alice = make_user(client)
    other = make_user(client, "another")
    calls = []

    async def model(messages, timeout):
        calls.append(messages)
        return fake(module)

    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "json_async", model)
    sid = complete(client, alice, module)
    path = "/v1/growth/reports/" + sid
    assert client.get(path, headers=other).status_code == 404
    assert client.post(path + "/generate", headers=other).status_code == 404
    assert client.get("/v1/growth/overview", headers=other).json()["sessions"] == []
    assert client.get(path, headers=alice).json()["report_status"] == "queued"
    assert asyncio.run(dashboard.process_one())
    report = client.get(path, headers=alice).json()
    assert report["score"] == 75 and report["next_step"] == "补充具体实例。"
    assert report["coverage"] == (0.65 if module == "英语面试" else 1)
    assert "流利度" not in report["dimensions"]
    assert client.post(path + "/generate", headers=alice).json()["status"] == "ready"
    assert client.post("/v1/sessions/" + sid + "/report", headers=alice).is_success
    assert not asyncio.run(dashboard.process_one()) and len(calls) == 1


def test_recovery_retry_and_missing_data(client, monkeypatch):
    alice = make_user(client)
    monkeypatch.setattr(llm, "configured", lambda: False)

    def status(sid):
        return client.get("/v1/growth/reports/" + sid, headers=alice).json()[
            "report_status"
        ]

    skipped = complete(client, alice, "英语面试", None)
    asyncio.run(dashboard.process_one())
    assert status(skipped) == "insufficient"
    sid = complete(client, alice, "英语面试")
    path = "/v1/growth/reports/" + sid + "/generate"
    asyncio.run(dashboard.process_one())
    assert status(sid) == "unconfigured"
    with db.connect() as con:
        con.execute("UPDATE sessions SET report_status=NULL WHERE public_id=?", (sid,))
    dashboard.recover()
    assert status(sid) == "pending" and not asyncio.run(dashboard.process_one())
    monkeypatch.setattr(llm, "configured", lambda: True)

    async def fail(*args):
        raise llm.ModelError("offline")

    monkeypatch.setattr(llm, "json_async", fail)
    assert client.post(path, headers=alice).is_success
    with db.connect() as con:
        con.execute(
            "UPDATE sessions SET report_status='running' WHERE public_id=?", (sid,)
        )
    dashboard.recover()
    assert status(sid) == "queued"
    asyncio.run(dashboard.process_one())
    assert status(sid) == "failed"

    async def success(*args):
        return fake("英语面试")

    monkeypatch.setattr(llm, "json_async", success)
    assert client.post(path, headers=alice).is_success
    asyncio.run(dashboard.process_one())
    assert status(sid) == "ready"


def test_worker(client, monkeypatch):
    monkeypatch.setattr(dashboard, "ENABLE_WORKER", True)
    monkeypatch.setattr(llm, "configured", lambda: True)

    async def success(*args):
        return fake("综合素质")

    monkeypatch.setattr(llm, "json_async", success)
    alice = make_user(client)
    sid = complete(client, alice, "综合素质")

    async def run():
        async with dashboard.worker():
            for _ in range(30):
                await asyncio.sleep(0.05)
                if (
                    dashboard.overview({"id": owner})["sessions"][0]["report_status"]
                    == "ready"
                ):
                    return
            pytest.fail("后台未生成报告")

    with db.connect() as con:
        owner = con.execute(
            "SELECT user_id FROM sessions WHERE public_id=?", (sid,)
        ).fetchone()[0]
    asyncio.run(run())
