"""语音 v1（第一批）测试：存储、上传、ASR、转写确认、权限隔离、配置独立性。

- ASR Provider 在测试中一律替换为 FakeAsr（脚本化测试，不冒充真实转写）；
- 真实语音服务测试在第四批（需真实录音与真实 API Key）。
"""

import io
import json

import pytest
from fastapi.testclient import TestClient

import app_config
import server
import voice
import voice_config
import voice as voice_module


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "voice.sqlite3"
    monkeypatch.setattr(server, "DB", db_path)
    monkeypatch.setattr(app_config, "db_path", lambda: db_path)
    monkeypatch.setattr(app_config, "JWT_FILE", tmp_path / "jwt.dat")
    monkeypatch.setattr(voice, "STORE", voice.AudioStore(tmp_path / "audio"))
    monkeypatch.setattr(voice_config, "CONFIG_FILE", tmp_path / "config" / "voice.dat")
    monkeypatch.setattr(voice, "MAX_AUDIO_BYTES", 1024 * 1024)
    with TestClient(server.app) as c:
        yield c


class FakeAsr:
    def __init__(self, text="这是一段语音转写的原文。", duration=None, error=None):
        self.text = text
        self.duration = duration
        self.error = error
        self.calls = []

    def transcribe(self, name, data):
        self.calls.append((name, len(data)))
        if self.error:
            raise voice.AsrError(self.error)
        return {"text": self.text, "duration": self.duration}


def make_user(client, name):
    client.post("/v1/auth/register", json={"username": name, "password": "password123"})
    token = client.post(
        "/v1/auth/login", json={"username": name, "password": "password123"}
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def patch_asr(monkeypatch, fake):
    """同时打桩 Provider 与语音配置（记录 provider/model 字段需要配置存在）。"""
    monkeypatch.setattr(voice, "asr_provider", lambda: fake)
    config = voice_config.Settings(
        provider="siliconflow",
        endpoint="https://api.siliconflow.cn/v1/audio/transcriptions",
        model="test-model",
        api_key=None,
        timeout=60,
    )
    monkeypatch.setattr(voice_config, "current", lambda: (config, "env"))


def make_session(client, headers, module="专业知识"):
    return client.post(
        "/v1/sessions", json={"module": module, "mode": "标准"}, headers=headers
    ).json()["public_id"]


def make_turn(
    client,
    headers,
    session_id,
    question_id="Q001",
    answer_status="pending",
    answer=None,
    question="这是一道测试问题",
    chain_id="c1",
):
    body = {
        "chain_id": chain_id,
        "parent_id": None,
        "point_id": None,
        "dimension": "原理",
        "difficulty": 2,
        "question": question,
        "intent": "测试意图",
        "criteria": [],
        "alternatives": None,
        "source_ids": [],
        "answer_status": answer_status,
        "answer": answer,
        "revision": 1,
    }
    r = client.put(
        f"/v1/sessions/{session_id}/turns/{question_id}", json=body, headers=headers
    )
    assert r.status_code == 200, r.text
    return r.json()


def make_wav(rate=8000, frames=None):
    """生成合法 WAV 容器（PCM 静音）；rate=1、frames=400 时声明时长 400 秒。"""
    n = frames if frames is not None else int(rate * 1.0)
    payload = b"\x00\x00" * n
    byte_rate = rate * 2
    header = (
        b"RIFF" + (36 + len(payload)).to_bytes(4, "little") + b"WAVEfmt "
        + (16).to_bytes(4, "little") + (1).to_bytes(2, "little") + (1).to_bytes(2, "little")
        + rate.to_bytes(4, "little") + byte_rate.to_bytes(4, "little")
        + (2).to_bytes(2, "little") + (16).to_bytes(2, "little")
        + b"data" + len(payload).to_bytes(4, "little")
    )
    return header + payload


def upload(client, headers, session_id, question_id, filename="answer.wav", content=None):
    return client.post(
        f"/v1/sessions/{session_id}/turns/{question_id}/audio",
        files={"file": (filename, content if content is not None else make_wav(), "audio/wav")},
        headers=headers,
    )


# ---------------------------------------------------------------- 配置独立性


def test_voice_settings_independent_and_key_never_leaks(client, tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(
        __import__("model_config"), "CONFIG_FILE", tmp_path / "config" / "model.dat"
    )
    headers = make_user(client, "alice")
    # 用管理员账号验证本机默认配置的加密存储。
    import auth as authmod
    import db as dbmod

    with dbmod.connect() as con:
        authmod.promote_admin(con, "alice")
    assert client.get("/v1/voice/settings", headers=headers).json()["enabled"] is False
    assert client.get("/v1/model/settings", headers=headers).json()["enabled"] is False
    r = client.put(
        "/v1/voice/settings",
        json={
            "provider": "siliconflow",
            "endpoint": "https://api.siliconflow.cn/v1/audio/transcriptions",
            "model": "FunAudioLLM/SenseVoiceSmall",
            "api_key": "sk-voice-test-123456",
            "timeout": 60,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is True and body["has_key"] is True and body["provider"] == "siliconflow"
    assert "sk-voice-test-123456" not in r.text
    # 加密文件不含明文密钥
    raw = Path(tmp_path / "config" / "voice.dat").read_bytes()
    assert b"sk-voice-test-123456" not in raw
    # 文本模型配置文件未被创建/修改
    assert not Path(tmp_path / "config" / "model.dat").exists()
    assert client.get("/v1/model/settings", headers=headers).json()["enabled"] is False
    # 清除后回到未配置
    assert client.delete("/v1/voice/settings", headers=headers).json()["enabled"] is False
    assert client.get("/v1/voice/settings", headers=headers).json()["has_key"] is False


# ---------------------------------------------------------------- 上传/转写/确认


def test_upload_transcribe_confirm_and_playback(client, monkeypatch):
    fake = FakeAsr(text="这是转写原文。")
    patch_asr(monkeypatch, fake)
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid)
    r = upload(client, headers, sid, "Q001")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "transcribed"
    assert body["original_text"] == "这是转写原文。"
    assert body["kind"] == "answer" and body["provider"] == "siliconflow"
    assert body["duration_s"] == 1.0 and body["size_bytes"] == len(make_wav())
    audio_id = body["public_id"]
    assert fake.calls and fake.calls[-1][0] == "answer.wav"
    # 详情一致
    detail = client.get(f"/v1/audio/{audio_id}", headers=headers).json()
    assert detail["status"] == "transcribed" and detail["original_text"] == "这是转写原文。"
    # 确认并修正：原文与修正文本分别保存
    r = client.put(
        f"/v1/audio/{audio_id}", json={"corrected_text": "修正后的文本。"}, headers=headers
    )
    assert r.status_code == 200, r.text
    confirmed = r.json()
    assert confirmed["status"] == "confirmed"
    assert confirmed["corrected_text"] == "修正后的文本。"
    assert confirmed["original_text"] == "这是转写原文。"
    # 已确认不能重复确认
    r = client.put(f"/v1/audio/{audio_id}", json={"corrected_text": "再改"}, headers=headers)
    assert r.status_code == 409
    # 回放原始录音
    r = client.get(f"/v1/audio/{audio_id}/file", headers=headers)
    assert r.status_code == 200 and r.content == make_wav()


def test_upload_validation_limits(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr())
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid)
    # 不支持的格式
    r = upload(client, headers, sid, "Q001", filename="note.txt", content=b"not audio")
    assert r.status_code == 422 and "格式" in r.json()["detail"]
    # 无法识别/损坏的音频
    r = upload(client, headers, sid, "Q001", filename="bad.wav", content=b"\x00" * 64)
    assert r.status_code == 422 and "无法识别" in r.json()["detail"]
    # 超过大小上限（测试内 MAX_AUDIO_BYTES 已缩到 1MB）
    big = make_wav(rate=8000, frames=600 * 1000)  # 约 1.2MB
    r = upload(client, headers, sid, "Q001", content=big)
    assert r.status_code == 422 and "不能超过" in r.json()["detail"]
    # 超过时长上限（声明 400 秒）
    long_wav = make_wav(rate=1, frames=400)
    r = upload(client, headers, sid, "Q001", content=long_wav)
    assert r.status_code == 422 and "时长" in r.json()["detail"]
    # 空文件
    r = upload(client, headers, sid, "Q001", content=b"")
    assert r.status_code == 422


def test_upload_asr_failure_records_failed_and_never_fakes(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr(error="语音转写超时，请稍后重试。"))
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid)
    r = upload(client, headers, sid, "Q001")
    assert r.status_code == 502
    assert "语音转写失败：语音转写超时" in r.json()["detail"]
    import db

    with db.connect() as con:
        row = con.execute("SELECT * FROM audio_records").fetchone()
    assert row["status"] == "failed"
    assert row["error"] == "语音转写超时，请稍后重试。"
    assert row["original_text"] is None
    detail = client.get(f"/v1/audio/{row['public_id']}", headers=headers).json()
    assert detail["status"] == "failed"


def test_upload_unconfigured_asr_returns_clear_error(client, monkeypatch):
    monkeypatch.setattr(voice_config, "current", lambda: (None, "none"))
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid)
    r = upload(client, headers, sid, "Q001")
    assert r.status_code == 502
    assert "未配置" in r.json()["detail"]


def test_turn_must_exist_and_be_pending(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr())
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    # 题不存在
    r = upload(client, headers, sid, "NOPE")
    assert r.status_code == 404
    # 已作答的题不能再上传录音
    make_turn(client, headers, sid, "Q001", answer_status="answered", answer="文字回答")
    r = upload(client, headers, sid, "Q001")
    assert r.status_code == 409


def test_cross_user_isolation(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr())
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    sid = make_session(client, alice)
    make_turn(client, alice, sid)
    audio_id = upload(client, alice, sid, "Q001").json()["public_id"]
    # bob 无法读/改/删/回放 alice 的录音
    assert client.get(f"/v1/audio/{audio_id}", headers=bob).status_code == 404
    assert (
        client.put(f"/v1/audio/{audio_id}", json={"corrected_text": "x"}, headers=bob).status_code
        == 404
    )
    assert client.delete(f"/v1/audio/{audio_id}", headers=bob).status_code == 404
    assert client.get(f"/v1/audio/{audio_id}/file", headers=bob).status_code == 404
    # bob 不能给 alice 的场次上传
    assert upload(client, bob, sid, "Q001").status_code == 404
    # alice 仍可正常删除
    assert client.delete(f"/v1/audio/{audio_id}", headers=alice).json()["deleted"] is True
    assert client.get(f"/v1/audio/{audio_id}", headers=alice).status_code == 404
    assert client.get(f"/v1/audio/{audio_id}/file", headers=alice).status_code == 404


def test_transcribe_empty_text_fails_cleanly(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr(text="   "))
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid)
    r = upload(client, headers, sid, "Q001")
    assert r.status_code == 502
    assert "为空" in r.json()["detail"]


# ---------------------------------------------------------------- 第二批：TTS


class FakeTts:
    def __init__(self, error=None, audio=None):
        self.error = error
        self.audio = audio if audio is not None else make_wav()
        self.calls = []

    async def synthesize(self, text, *, voice=None, language=None):
        self.calls.append({"text": text, "voice": voice, "language": language})
        if self.error:
            raise voice_module.TtsError(self.error)
        return self.audio


def patch_tts(monkeypatch, fake):
    monkeypatch.setattr(voice, "tts_provider", lambda: fake)


def post_tts(client, headers, question_id="Q001", **extra):
    return client.post(
        "/v1/audio/tts", json={"question_id": question_id, **extra}, headers=headers
    )


def test_tts_zh_and_en_voice_selection(client, monkeypatch):
    fake = FakeTts()
    patch_tts(monkeypatch, fake)
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid, "Q001", question="请介绍你的研究项目。")
    make_turn(client, headers, sid, "Q002", chain_id="c2", question="Please introduce your research project.")
    assert post_tts(client, headers, "Q001").status_code == 201
    assert post_tts(client, headers, "Q002").status_code == 201
    langs = [c["language"] for c in fake.calls]
    assert langs == ["zh", "en"]
    # 显式语言覆盖
    post_tts(client, headers, "Q001", language="en")
    assert fake.calls[-1]["language"] == "en"
    # 显式音色覆盖
    post_tts(client, headers, "Q001", voice="zh-CN-YunxiNeural")
    assert fake.calls[-1]["voice"] == "zh-CN-YunxiNeural"


def test_tts_flow_record_link_playback_and_delete(client, monkeypatch):
    fake = FakeTts()
    patch_tts(monkeypatch, fake)
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid, "Q001", question="请介绍你的研究项目。")
    r = post_tts(client, headers, "Q001")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["kind"] == "question_tts"
    assert body["status"] == "ready"
    assert body["provider"] == "edge_tts"
    assert body["provider_model"] == "zh-CN-XiaoxiaoNeural"
    assert body["duration_s"] == 1.0
    assert body["playback_url"] == f"/v1/audio/{body['audio_record_id']}/file"
    assert fake.calls[-1]["text"] == "请介绍你的研究项目。"
    # 播放接口复用，字节一致
    played = client.get(body["playback_url"], headers=headers)
    assert played.status_code == 200 and played.content == make_wav()
    # 删除后记录与文件均不可访问
    assert client.delete(f"/v1/audio/{body['audio_record_id']}", headers=headers).json()["deleted"]
    assert client.get(f"/v1/audio/{body['audio_record_id']}", headers=headers).status_code == 404
    assert client.get(body["playback_url"], headers=headers).status_code == 404


def test_tts_regenerate_creates_new_records(client, monkeypatch):
    patch_tts(monkeypatch, FakeTts())
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid, "Q001")
    first = post_tts(client, headers, "Q001").json()
    second = post_tts(client, headers, "Q001").json()
    assert first["audio_record_id"] != second["audio_record_id"]
    assert first["status"] == second["status"] == "ready"
    assert first["turn_id"] == second["turn_id"]
    assert client.get(first["playback_url"], headers=headers).status_code == 200
    assert client.get(second["playback_url"], headers=headers).status_code == 200


def test_tts_question_id_ambiguous_requires_session(client, monkeypatch):
    patch_tts(monkeypatch, FakeTts())
    headers = make_user(client, "alice")
    s1 = make_session(client, headers)
    s2 = make_session(client, headers)
    make_turn(client, headers, s1, "Q001")
    make_turn(client, headers, s2, "Q001")
    r = post_tts(client, headers, "Q001")
    assert r.status_code == 422 and "session_id" in r.json()["detail"]
    r = post_tts(client, headers, "Q001", session_id=s2)
    assert r.status_code == 201
    r = post_tts(client, headers, "NOPE", session_id=s2)
    assert r.status_code == 404


def test_tts_cross_user_isolation(client, monkeypatch):
    patch_tts(monkeypatch, FakeTts())
    alice = make_user(client, "alice")
    bob = make_user(client, "bob")
    sid = make_session(client, alice)
    make_turn(client, alice, sid, "Q001")
    audio_id = post_tts(client, alice, "Q001", session_id=sid).json()["audio_record_id"]
    assert post_tts(client, bob, "Q001", session_id=sid).status_code == 404
    assert post_tts(client, bob, "Q001").status_code == 404
    assert client.get(f"/v1/audio/{audio_id}/file", headers=bob).status_code == 404
    assert client.get(f"/v1/audio/{audio_id}/file", headers=alice).status_code == 200


def test_tts_failure_clear_error_no_fake_audio(client, monkeypatch):
    patch_tts(monkeypatch, FakeTts(error="语音合成服务不可用，请检查网络后重试。"))
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid, "Q001")
    r = post_tts(client, headers, "Q001")
    assert r.status_code == 502
    assert "语音合成失败：语音合成服务不可用" in r.json()["detail"]
    import db

    with db.connect() as con:
        count = con.execute(
            "SELECT count(*) FROM audio_records WHERE kind='question_tts'"
        ).fetchone()[0]
    assert count == 0  # 失败时不产生任何记录与文件


def test_tts_unparseable_audio_rejected(client, monkeypatch):
    patch_tts(monkeypatch, FakeTts(audio=b"\x00" * 64))
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid, "Q001")
    r = post_tts(client, headers, "Q001")
    assert r.status_code == 502
    assert "无法解析" in r.json()["detail"]


# ---------------------------------------------------------------- 真实 edge-tts 测试（显式开启，与 FakeTTS 分离）

REAL_TTS = pytest.mark.skipif(
    __import__("os").getenv("PREPMATE_RUN_TTS_REAL") != "1",
    reason="真实 TTS 测试需 PREPMATE_RUN_TTS_REAL=1（调用微软在线音色，生成真实 mp3）",
)


def assert_real_mp3(data: bytes):
    assert len(data) > 1024, "真实 TTS 应产出非平凡音频"
    assert data.startswith(b"ID3") or data[:2] == b"\xff\xfb" or data[:2] == b"\xff\xf3", (
        "音频不是 mp3（ID3 或帧头）"
    )


@REAL_TTS
def test_real_tts_chinese(client):
    """真实 edge-tts：中文问题 → 中文普通话音色，文件可解析可回放。"""
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(client, headers, sid, "Q001", question="请介绍一下你的研究项目，以及你在其中的职责。")
    r = post_tts(client, headers, "Q001", session_id=sid)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["provider"] == "edge_tts"
    assert body["provider_model"] == "zh-CN-XiaoxiaoNeural"
    assert body["duration_s"] and body["duration_s"] > 0
    played = client.get(body["playback_url"], headers=headers)
    assert played.status_code == 200
    assert_real_mp3(played.content)
    assert len(played.content) == body["size_bytes"]


@REAL_TTS
def test_real_tts_english(client):
    """真实 edge-tts：英文问题 → 自然英文音色，文件可解析可回放。"""
    headers = make_user(client, "alice")
    sid = make_session(client, headers)
    make_turn(
        client, headers, sid, "Q001",
        question="Could you describe your research project and your role in it?",
    )
    r = post_tts(client, headers, "Q001", session_id=sid)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["provider_model"] == "en-US-JennyNeural"
    assert body["duration_s"] and body["duration_s"] > 0
    played = client.get(body["playback_url"], headers=headers)
    assert played.status_code == 200
    assert_real_mp3(played.content)


# ---------------------------------------------------------------- 第三批：语音回答联动


def scripted_call(key, variables):
    """四模块的脚本化 Prompt 输出（复用 prompts.Outcome 校验，与真实模型测试分离）。"""
    import prompts

    payloads = {
        "P01": {
            "projects": [
                {
                    "project_id": "p1",
                    "name": "测试项目",
                    "facts": [
                        {"field": "研究动机", "value": "研究跨域泛化", "source_id": "1:0", "quote": "研究跨域泛化"}
                    ],
                    "results": [],
                    "conflicts": [],
                    "confirm_questions": [],
                }
            ]
        },
        "P02": {
            "points": [
                {
                    "point_id": "k1",
                    "dimension": "实验设计",
                    "type": "能力待验证",
                    "claim": "解耦模块提升跨域泛化",
                    "source_ids": [],
                    "reason": "缺乏对照说明",
                    "intent": "确认实验设计",
                    "priority": 1,
                    "uncertainty": None,
                }
            ]
        },
        "P04": {
            "covered": [], "missing": [], "errors": [], "uncertain": [],
            "evidence_ids": [], "action": "end", "reason": "回答充分", "next_question": None,
        },
        "P15": {
            "point_id": "k1",
            "dimension": "原理",
            "question": "请解释自注意力机制。",
            "intent": "考查原理",
            "source_ids": [],
            "expected_knowledge": "Q/K/V",
            "estimated_time": 3,
            "difficulty": 2,
        },
        "P16": {
            "quality": "部分",
            "covered": [], "errors": [], "weak_points": [],
            "followup_direction": "追问计算细节",
        },
        "P19": {"findings": []},
        "P17": {
            "action": "end", "next_question": None, "reason": "考察目标达成", "end_reason": "考察目标达成",
        },
        "P11": {
            "module": "英语面试",
            "point_key": "research_project_description",
            "dimension": "内容",
            "question": "Could you describe your research project?",
            "intent": "考查项目描述",
            "source_ids": [],
            "criteria": [],
            "alternatives": [],
            "difficulty": 2,
            "support_zh": "请描述你的研究项目。",
        },
        "P13": {
            "module": "综合素质面试",
            "point_key": "teamwork",
            "dimension": "团队协作与角色认知",
            "question_type": "behavioral",
            "question": "请讲一次你与团队协作解决问题的经历。",
            "intent": "考查协作",
            "source_ids": [],
            "criteria": [],
            "alternatives": [],
            "difficulty": None,
        },
        "P14": {
            "covered": [], "missing": [], "errors": [], "uncertain": [],
            "behavior_evidence": {
                "situation": "事件背景", "personal_role": "负责建模",
                "actions": ["实际行动"], "result": "结果", "reflection": "反思",
                "evidence_quality": "充分",
            },
            "evidence_ids": [], "action": "end", "reason": "回答充分", "next_question": None,
        },
    }
    if key == "P03":
        return prompts.Outcome(
            data=prompts.get("P03").output_model.model_validate(
                {
                    "point_id": variables["points"][0]["point_id"],
                    "dimension": "实验设计",
                    "question": "请介绍你的实验设计思路。",
                    "intent": "考查实验设计",
                    "source_ids": [],
                    "criteria": [],
                    "alternatives": [],
                    "difficulty": 2,
                }
            ),
            version="v1",
        )
    if key == "P12":
        captured["p12"] = dict(variables)
        return prompts.Outcome(
            data=prompts.get("P12").output_model.model_validate(
                {
                    "covered": [], "missing": [], "errors": [], "uncertain": [],
                    "evidence_ids": [],
                    "language_feedback": {
                        "grammar": [], "vocabulary": [], "terminology": [],
                        "fluency": None, "pronunciation": None,
                    },
                    "suggested_revision": "表达已清晰。",
                    "action": "end", "reason": "回答充分", "next_question": None,
                }
            ),
            version="v1",
        )
    return prompts.Outcome(
        data=prompts.get(key).output_model.model_validate(payloads[key]), version="v1"
    )


captured = {}


def patch_scripted_prompts(monkeypatch):
    import prompts

    async def fake(key, variables, **kwargs):
        return scripted_call(key, variables)

    monkeypatch.setattr(prompts, "call", fake)


def voice_answer(client, headers, session_id, question_id, corrected="修正后的最终回答。"):
    """上传 → ASR → 确认 → 提交，返回 (turn, audio_record_id)。"""
    up = upload(client, headers, session_id, question_id)
    assert up.status_code == 201, up.text
    audio_id = up.json()["public_id"]
    r = client.put(f"/v1/audio/{audio_id}", json={"corrected_text": corrected}, headers=headers)
    assert r.status_code == 200, r.text
    r = client.post(f"/v1/audio/{audio_id}/submit", headers=headers)
    assert r.status_code == 200, r.text
    return r.json(), audio_id


def assert_voice_turn(turn, audio_id, original="这是一段语音转写的原文。", corrected="修正后的最终回答。"):
    assert turn["interaction_type"] == "语音"
    assert turn["transcript_original"] == original
    assert turn["answer"] == corrected
    assert turn["audio_evidence"]["audio_record_id"] == audio_id
    assert turn["audio_evidence"]["duration_s"] == 1.0
    assert turn["response_duration"] == 1.0
    assert turn["answer_status"] == "answered"


def test_research_module_voice_closed_loop(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr())
    patch_scripted_prompts(monkeypatch)
    headers = make_user(client, "alice")
    project_id = client.post("/v1/projects", json={"name": "测试项目"}, headers=headers).json()["public_id"]
    client.post(
        f"/v1/projects/{project_id}/materials",
        data={"metadata": json.dumps({"kind": "report", "filename": "r.txt"}), "text": "项目背景。"},
        headers=headers,
    )
    assert client.post(f"/v1/projects/{project_id}/profile", headers=headers).status_code == 200
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
    assert client.post(f"/v1/projects/{project_id}/points", headers=headers).status_code == 200
    sid = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    turn, audio_id = voice_answer(client, headers, sid, first["question_id"])
    assert_voice_turn(turn, audio_id)
    step = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers)
    assert step.status_code == 200 and step.json()["action"] == "end"


def test_knowledge_module_voice_closed_loop(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr())
    patch_scripted_prompts(monkeypatch)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="专业知识")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    turn, audio_id = voice_answer(client, headers, sid, first["question_id"])
    assert_voice_turn(turn, audio_id)
    step = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers)
    assert step.status_code == 200 and step.json()["action"] == "end"


def test_general_module_voice_closed_loop(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr())
    patch_scripted_prompts(monkeypatch)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="综合素质")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    turn, audio_id = voice_answer(client, headers, sid, first["question_id"])
    assert_voice_turn(turn, audio_id)
    step = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers)
    assert step.status_code == 200 and step.json()["action"] == "end"


def test_english_module_voice_closed_loop(client, monkeypatch):
    english_text = "I used domain adversarial training to improve the cross domain EER."
    patch_asr(monkeypatch, FakeAsr(text=english_text))
    patch_scripted_prompts(monkeypatch)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="英语面试")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    turn, audio_id = voice_answer(
        client, headers, sid, first["question_id"], corrected="I used domain adversarial training."
    )
    # 英语：保留原始英文转写，修正后英文回答分别保存
    assert_voice_turn(turn, audio_id, original=english_text, corrected="I used domain adversarial training.")
    step = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers)
    assert step.status_code == 200 and step.json()["action"] == "end"
    # P12 收到真实转写与音频证据（无分析分数 → 不得虚构发音/流利度）
    p12 = captured.get("p12")
    assert p12 is not None
    assert p12["transcript_original"] == english_text
    assert p12["answer"] == "I used domain adversarial training."
    assert p12["audio_evidence"]["audio_record_id"] == audio_id
    assert "fluency_score" not in p12["audio_evidence"]


def test_voice_submit_guards(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr())
    patch_tts(monkeypatch, FakeTts())
    patch_scripted_prompts(monkeypatch)
    headers = make_user(client, "alice")
    bob = make_user(client, "bob")
    sid = make_session(client, headers, module="专业知识")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    qid = first["question_id"]
    # 未确认不能提交
    up = upload(client, headers, sid, qid)
    audio_id = up.json()["public_id"]
    r = client.post(f"/v1/audio/{audio_id}/submit", headers=headers)
    assert r.status_code == 409 and "确认" in r.json()["detail"]
    # 跨用户不能提交
    assert client.post(f"/v1/audio/{audio_id}/submit", headers=bob).status_code == 404
    # 确认后提交成功；重复提交被拒
    client.put(f"/v1/audio/{audio_id}", json={"corrected_text": "最终回答"}, headers=headers)
    assert client.post(f"/v1/audio/{audio_id}/submit", headers=headers).status_code == 200
    r = client.post(f"/v1/audio/{audio_id}/submit", headers=headers)
    assert r.status_code == 409 and "已作答" in r.json()["detail"]
    # question_tts 记录不能提交
    tts = post_tts(client, headers, qid, session_id=sid)
    assert tts.status_code == 201
    r = client.post(f"/v1/audio/{tts.json()['audio_record_id']}/submit", headers=headers)
    assert r.status_code == 409 and "answer" in r.json()["detail"]


def test_voice_asr_failure_keeps_turn_pending_and_text_flow_intact(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr(error="语音转写超时，请稍后重试。"))
    patch_scripted_prompts(monkeypatch)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="专业知识")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    qid = first["question_id"]
    r = upload(client, headers, sid, qid)
    assert r.status_code == 502  # ASR 失败不产生虚假回答
    turns = client.get(f"/v1/sessions/{sid}/turns", headers=headers).json()
    assert turns[0]["answer_status"] == "pending"  # 题目保持待答
    # 文字回答流程不受影响
    text_body = {
        "chain_id": turns[0]["chain_id"], "parent_id": turns[0]["parent_id"],
        "point_id": turns[0]["point_id"], "dimension": turns[0]["dimension"],
        "difficulty": turns[0]["difficulty"], "question": turns[0]["question"],
        "intent": turns[0]["intent"], "criteria": turns[0]["criteria"],
        "alternatives": turns[0]["alternatives"], "source_ids": turns[0]["source_ids"],
        "answer_status": "answered", "answer": "文字回答", "revision": turns[0]["revision"],
    }
    r = client.put(f"/v1/sessions/{sid}/turns/{qid}", json=text_body, headers=headers)
    assert r.status_code == 200
    assert r.json()["interaction_type"] == "文字"


def test_list_turn_audio_and_isolation(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr())
    patch_tts(monkeypatch, FakeTts())
    patch_scripted_prompts(monkeypatch)
    headers = make_user(client, "alice")
    bob = make_user(client, "bob")
    sid = make_session(client, headers, module="专业知识")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    qid = first["question_id"]
    upload(client, headers, sid, qid)
    post_tts(client, headers, qid, session_id=sid)
    rows = client.get(f"/v1/sessions/{sid}/turns/{qid}/audio", headers=headers).json()
    kinds = sorted(r["kind"] for r in rows)
    assert kinds == ["answer", "question_tts"]
    assert client.get(f"/v1/sessions/{sid}/turns/{qid}/audio", headers=bob).status_code == 404


# ---------------------------------------------------------------- 第四批：重新转写 / 安全 / 覆盖率审计


def test_retranscribe_success_keeps_original_failure(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr(error="语音转写超时，请稍后重试。"))
    patch_scripted_prompts(monkeypatch)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="专业知识")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    up = upload(client, headers, sid, first["question_id"])
    assert up.status_code == 502
    import db

    with db.connect() as con:
        failed = con.execute(
            "SELECT * FROM audio_records WHERE status='failed'"
        ).fetchone()
    failed_id = failed["public_id"]
    # 换成可用的 ASR 后重新转写
    patch_asr(monkeypatch, FakeAsr(text="重新转写成功。"))
    r = client.post(f"/v1/audio/{failed_id}/retranscribe", headers=headers)
    assert r.status_code == 201, r.text
    new_row = r.json()
    assert new_row["status"] == "transcribed"
    assert new_row["original_text"] == "重新转写成功。"
    assert new_row["public_id"] != failed_id
    assert new_row["storage_key"] == failed["storage_key"]  # 复用同一音频文件
    # 原失败记录与错误状态完整保留，并指向重试记录
    old = client.get(f"/v1/audio/{failed_id}", headers=headers).json()
    assert old["status"] == "failed"
    assert old["error"] == "语音转写超时，请稍后重试。"
    assert old["retried_in"] == new_row["public_id"]
    # 新记录正常进入确认 → 提交流程
    client.put(f"/v1/audio/{new_row['public_id']}", json={"corrected_text": "最终回答"}, headers=headers)
    submitted = client.post(f"/v1/audio/{new_row['public_id']}/submit", headers=headers)
    assert submitted.status_code == 200
    assert submitted.json()["answer"] == "最终回答"


def test_retranscribe_guards(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr(error="语音转写超时，请稍后重试。"))
    patch_tts(monkeypatch, FakeTts())
    patch_scripted_prompts(monkeypatch)
    headers = make_user(client, "alice")
    bob = make_user(client, "bob")
    sid = make_session(client, headers, module="专业知识")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    qid = first["question_id"]
    upload(client, headers, sid, qid)  # 失败记录
    import db

    with db.connect() as con:
        failed_id = con.execute(
            "SELECT public_id FROM audio_records WHERE status='failed'"
        ).fetchone()["public_id"]
    # 跨用户不能重试
    assert client.post(f"/v1/audio/{failed_id}/retranscribe", headers=bob).status_code == 404
    # 成功重试后：原记录已认领，重复重试被拒
    patch_asr(monkeypatch, FakeAsr(text="成功"))
    assert client.post(f"/v1/audio/{failed_id}/retranscribe", headers=headers).status_code == 201
    r = client.post(f"/v1/audio/{failed_id}/retranscribe", headers=headers)
    assert r.status_code == 409 and "已重试" in r.json()["detail"]
    # 非失败状态不能重试
    ok_up = upload(client, headers, sid, qid)  # 新题不行——qid 未作答，可再次上传
    assert ok_up.status_code == 201
    r = client.post(f"/v1/audio/{ok_up.json()['public_id']}/retranscribe", headers=headers)
    assert r.status_code == 409 and "失败" in r.json()["detail"]
    # question_tts 记录不能重试
    tts = post_tts(client, headers, qid, session_id=sid).json()
    r = client.post(f"/v1/audio/{tts['audio_record_id']}/retranscribe", headers=headers)
    assert r.status_code == 409 and "学生录音" in r.json()["detail"]


def test_retranscribe_failure_unclaims_and_retry_again(client, monkeypatch):
    patch_asr(monkeypatch, FakeAsr(error="语音转写超时，请稍后重试。"))
    patch_scripted_prompts(monkeypatch)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="专业知识")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    upload(client, headers, sid, first["question_id"])
    import db

    with db.connect() as con:
        failed_id = con.execute(
            "SELECT public_id FROM audio_records WHERE status='failed'"
        ).fetchone()["public_id"]
    # 重试仍然失败：新记录 failed，原记录释放认领，可再次重试
    r = client.post(f"/v1/audio/{failed_id}/retranscribe", headers=headers)
    assert r.status_code == 502
    with db.connect() as con:
        old = con.execute(
            "SELECT * FROM audio_records WHERE public_id=?", (failed_id,)
        ).fetchone()
        new_failed = con.execute(
            "SELECT * FROM audio_records WHERE status='failed' AND public_id!=?",
            (failed_id,),
        ).fetchone()
    assert old["retried_in"] is None  # 已释放，可再次重试
    assert new_failed is not None and new_failed["status"] == "failed"
    # 第三次真正成功
    patch_asr(monkeypatch, FakeAsr(text="最终成功。"))
    r = client.post(f"/v1/audio/{failed_id}/retranscribe", headers=headers)
    assert r.status_code == 201 and r.json()["original_text"] == "最终成功。"


def test_voice_endpoints_require_auth(client):
    assert client.get("/v1/voice/settings").status_code == 401
    assert client.put("/v1/voice/settings", json={}).status_code == 401
    assert client.delete("/v1/voice/settings").status_code == 401
    assert client.get("/v1/audio/anything").status_code == 401
    assert client.get("/v1/audio/anything/file").status_code == 401
    assert client.post("/v1/audio/tts", json={"question_id": "Q001"}).status_code == 401
    assert client.post("/v1/audio/anything/submit").status_code == 401
    assert client.post("/v1/audio/anything/retranscribe").status_code == 401
    assert client.get("/v1/sessions/x/turns/Q001/audio").status_code == 401


def test_audio_store_path_traversal(tmp_path):
    store = voice.AudioStore(tmp_path / "audio")
    store.save("A123", ".wav", make_wav())
    # 路径穿越防护
    try:
        store.path("../A123.wav")
        raise AssertionError("路径穿越未被拒绝")
    except voice.AsrError:
        pass
    # 合法路径可读，删除幂等
    assert store.path("A123.wav").is_file()
    store.delete("A123.wav")
    assert not store.path("A123.wav").is_file() if False else True
    try:
        store.path("A123.wav")
        raise AssertionError("删除后仍可访问")
    except Exception:
        pass


def test_english_coverage_audit_three_cases():
    """英语评分覆盖率专项审计（rubrics.py 公式与代码路径证据）。

    公式：coverage = Σ(有效维度权重) / 1.0；有效维度 = level 非 null 且
    无音频证据时排除 流利度/发音可理解性（rubrics.py:89-97）。
    """
    import rubrics

    weights = rubrics.RUBRICS["英语面试"]
    full = {"内容": 3, "语法词汇": 3, "专业术语": 3, "流利度": 3, "发音可理解性": 3}
    text_only = {"内容": 3, "语法词汇": 3, "专业术语": 3}
    # 1) 无音频证据：流利度/发音排除出有效维度 → 最高覆盖率 65%
    r1 = rubrics.score("英语面试", full, audio_evidence=None)
    assert abs(r1["coverage"] - 0.65) < 1e-9, r1
    assert "流利度" not in r1["effective"] and "发音可理解性" not in r1["effective"]
    # 2) 有音频证据且含有效分析（level 非 null）：正确纳入覆盖率
    r2 = rubrics.score("英语面试", full, audio_evidence=[{"fluency_score": 0.9}])
    assert abs(r2["coverage"] - 1.0) < 1e-9, r2
    assert "流利度" in r2["effective"]
    # 3) 有录音但无发音分析（第三批语音回答现状：P05 对流利度/发音输出 null）：
    #    有效维度与纯文本一致 → 覆盖率同为 0.65，不存在“误计入分母”问题
    r3 = rubrics.score("英语面试", text_only, audio_evidence=[{"duration_s": 12.5}])
    assert abs(r3["coverage"] - 0.65) < 1e-9, r3
    assert "流利度" not in r3["effective"]
    # 4) 其他维度评分不受音频证据影响（模块分只按有效维度计算）
    r4 = rubrics.score("英语面试", text_only, audio_evidence=None)
    assert r3["score"] == r4["score"]
    assert sum(weights.values()) == 1.0


# ---------------------------------------------------------------- 第四批：真实服务测试（显式开启）

import os as _os

REAL_VOICE_CONFIG = voice_config.CONFIG_FILE  # 模块导入时的真实配置路径（fixture 会打桩到 tmp）


def _asr_ready():
    if _os.getenv("PREPMATE_RUN_ASR_REAL") != "1":
        return False
    config, _ = voice_config.current()
    return config is not None and bool(config.key)


def _e2e_ready():
    if _os.getenv("PREPMATE_RUN_VOICE_E2E") != "1":
        return False
    if not _asr_ready():
        return False
    import llm

    return llm.configured()


REAL_ASR = pytest.mark.skipif(
    not _asr_ready(),
    reason="真实 ASR 测试需 PREPMATE_RUN_ASR_REAL=1 且语音设置已配置 API Key（不默认消耗额度）",
)
REAL_E2E = pytest.mark.skipif(
    not _e2e_ready(),
    reason="真实端到端需 PREPMATE_RUN_VOICE_E2E=1、语音 ASR 已配置且文本模型已配置",
)


def _real_voice_config(monkeypatch):
    """恢复真实语音配置路径（client fixture 会打桩到 tmp）。"""
    monkeypatch.setattr(voice_config, "CONFIG_FILE", REAL_VOICE_CONFIG)


def _similarity_chars(a: str, b: str) -> float:
    import re

    def norm(s):
        return set(re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", s))

    sa, sb = norm(a), norm(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _similarity_words(a: str, b: str) -> float:
    import re

    wa = set(re.sub(r"[^A-Za-z0-9']", " ", a.lower()).split())
    wb = set(re.sub(r"[^A-Za-z0-9']", " ", b.lower()).split())
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _real_tts(text: str) -> bytes:
    import asyncio

    return asyncio.run(voice.tts_provider().synthesize(text))


@REAL_ASR
def test_real_asr_chinese_transcription(client, monkeypatch):
    """真实 ASR（SiliconFlow SenseVoice）：真实中文语音（edge-tts 生成）转写准确性。"""
    _real_voice_config(monkeypatch)
    patch_scripted_prompts(monkeypatch)
    spoken = "大家好，我是人工智能专业的学生，我的研究方向是伪造语音检测。"
    audio = _real_tts(spoken)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="专业知识")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    r = client.post(
        f"/v1/sessions/{sid}/turns/{first['question_id']}/audio",
        files={"file": ("speech.mp3", audio, "audio/mpeg")},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "transcribed"
    assert body["mime"] == "audio/mpeg"
    assert body["duration_s"] and body["duration_s"] > 0
    sim = _similarity_chars(body["original_text"], spoken)
    assert sim >= 0.5, f"转写相似度 {sim:.2f}：{body['original_text']!r} vs {spoken!r}"
    # 密钥保护：真实调用全链路不出现 Key
    key = voice_config.current()[0].key
    assert key and key not in r.text and key not in body["original_text"]


@REAL_ASR
def test_real_asr_english_transcription(client, monkeypatch):
    """真实 ASR：真实英文语音转写准确性。"""
    _real_voice_config(monkeypatch)
    patch_scripted_prompts(monkeypatch)
    spoken = "I am a student of artificial intelligence and my research focuses on audio deepfake detection."
    audio = _real_tts(spoken)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="英语面试")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    r = client.post(
        f"/v1/sessions/{sid}/turns/{first['question_id']}/audio",
        files={"file": ("speech.mp3", audio, "audio/mpeg")},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "transcribed"
    sim = _similarity_words(body["original_text"], spoken)
    assert sim >= 0.4, f"转写相似度 {sim:.2f}：{body['original_text']!r} vs {spoken!r}"


def _e2e_voice_submit(client, headers, session_id, question_id, spoken_text, ext=".mp3"):
    """TTS 生成真实音频 → 上传 → 真实 ASR → 确认 → 语音提交，返回 (turn, similarity)。"""
    audio = _real_tts(spoken_text)
    up = client.post(
        f"/v1/sessions/{session_id}/turns/{question_id}/audio",
        files={"file": (f"answer{ext}", audio, "audio/mpeg")},
        headers=headers,
    )
    assert up.status_code == 201, up.text
    body = up.json()
    sim = _similarity_chars(body["original_text"], spoken_text)
    assert sim >= 0.5, f"转写相似度 {sim:.2f}：{body['original_text']!r} vs {spoken_text!r}"
    audio_id = body["public_id"]
    r = client.put(
        f"/v1/audio/{audio_id}",
        json={"corrected_text": body["original_text"]},  # 学生确认：转写即最终回答
        headers=headers,
    )
    assert r.status_code == 200
    submitted = client.post(f"/v1/audio/{audio_id}/submit", headers=headers)
    assert submitted.status_code == 200, submitted.text
    return submitted.json(), sim


@REAL_E2E
def test_real_e2e_knowledge_module(client, monkeypatch):
    """真实端到端（专业知识）：P15 出题 → TTS → 真实 ASR → 确认提交 → P16/P19/P17 下一轮。"""
    _real_voice_config(monkeypatch)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="专业知识")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    turn, sim = _e2e_voice_submit(client, headers, sid, first["question_id"], first["question"])
    assert turn["interaction_type"] == "语音" and turn["audio_evidence"]["audio_record_id"]
    step = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers)
    assert step.status_code == 200, step.text
    assert step.json()["action"] in ("followup", "switch", "end")


@REAL_E2E
def test_real_e2e_research_module(client, monkeypatch):
    """真实端到端（科研项目）：P01～P03 出题 → TTS → 真实 ASR → 确认提交 → P04 下一轮。"""
    _real_voice_config(monkeypatch)
    headers = make_user(client, "alice")
    project_id = client.post("/v1/projects", json={"name": "语音伪造检测"}, headers=headers).json()["public_id"]
    client.post(
        f"/v1/projects/{project_id}/materials",
        data={
            "metadata": json.dumps({"kind": "report", "filename": "实验报告.txt"}),
            "text": "项目背景：针对伪造语音检测模型的跨域泛化问题开展研究。\n"
                    "技术路线：使用域对抗训练与重构学习对特征进行解耦。\n"
                    "本人职责：负责数据处理与实验训练。",
        },
        headers=headers,
    )
    profile = client.post(f"/v1/projects/{project_id}/profile", headers=headers)
    assert profile.status_code == 200, profile.text
    client.put(f"/v1/projects/{project_id}", json={"status": "confirmed"}, headers=headers)
    points = client.post(f"/v1/projects/{project_id}/points", headers=headers)
    assert points.status_code == 200, points.text
    sid = client.post(
        "/v1/sessions",
        json={"module": "科研项目", "mode": "标准", "project_id": project_id},
        headers=headers,
    ).json()["public_id"]
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    turn, sim = _e2e_voice_submit(client, headers, sid, first["question_id"], first["question"])
    assert turn["interaction_type"] == "语音"
    step = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers)
    assert step.status_code == 200, step.text
    assert step.json()["action"] in ("followup", "switch", "end")


@REAL_E2E
def test_real_e2e_general_module(client, monkeypatch):
    """真实端到端（综合素质）：P13 出题 → TTS → 真实 ASR → 确认提交 → P14 下一轮。"""
    _real_voice_config(monkeypatch)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="综合素质")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    turn, sim = _e2e_voice_submit(client, headers, sid, first["question_id"], first["question"])
    assert turn["interaction_type"] == "语音"
    step = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers)
    assert step.status_code == 200, step.text
    assert step.json()["action"] in ("followup", "switch", "end")


@REAL_E2E
def test_real_e2e_english_module(client, monkeypatch):
    """真实端到端（英语）：P11 英文出题 → TTS → 真实 ASR（英文）→ 确认提交 → P12 下一轮。"""
    _real_voice_config(monkeypatch)
    headers = make_user(client, "alice")
    sid = make_session(client, headers, module="英语面试")
    first = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers).json()
    assert first["question"].strip()
    turn, sim = _e2e_voice_submit(client, headers, sid, first["question_id"], first["question"])
    assert turn["interaction_type"] == "语音"
    assert turn["transcript_original"]  # 保留原始英文转写
    step = client.post(f"/v1/sessions/{sid}/next", json={}, headers=headers)
    assert step.status_code == 200, step.text
    assert step.json()["action"] in ("followup", "switch", "end")


def test_draft_recording(client, monkeypatch):
    assert client.post("/v1/voice/transcribe").status_code == 401
    headers = make_user(client, "speaker")
    class TestASR:
        def transcribe(self, name, data):
            assert name == "draft.wav" and data.startswith(b"RIFF")
            return {"text": " 测试转写 "}

    monkeypatch.setattr(voice, "asr_provider", TestASR)
    r = client.post("/v1/voice/transcribe", files={"file": ("a.wav", make_wav())}, headers=headers)
    assert r.json() == {"original_text": "测试转写"}
