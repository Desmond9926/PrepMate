"""从网页使用的 /v1/chat 入口验证场次、模型、重试和回顾。"""

import json

import httpx
import pytest

import prompts
from test_demo import ask, client, isolated_model_settings
from test_growth import ResearchFake, GrowthFake
from test_interview_english import EnglishFake, make_user
from test_interview_knowledge import KnowledgeFake
from test_interview_comprehensive import ComprehensiveFake


@pytest.fixture(autouse=True)
def model(monkeypatch, isolated_model_settings):
    monkeypatch.setenv("PREPMATE_MODEL_URL", "https://example.org/mock")
    monkeypatch.setenv("PREPMATE_MODEL", "test")


def test_http_model_retry(client, monkeypatch):
    fake = EnglishFake()
    calls = []

    async def post(self, url, **kwargs):
        assert url == "https://example.org/mock"
        calls.append(kwargs["json"]["messages"])
        if len(calls) == 2:
            return httpx.Response(503, request=httpx.Request("POST", url))
        data = fake.P11({}) if len(calls) == 1 else fake.P12({})
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [
                    {"message": {"content": json.dumps(data.data.model_dump())}}
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    start = ask(client, "英语面试，练习自我介绍", center="interview")
    assert "自我介绍" in calls[0][-1]["content"]
    key = start["chat_id"]
    sid = start["reply"]["context"]["session_id"]
    interrupted = ask(client, "I worked on OCR.", key, "interview")["reply"]
    assert "重试生成" in interrupted["actions"] and interrupted["answered"]
    follow = ask(client, "重试生成", key, "interview")["reply"]
    assert (
        "specific method" in follow["answer"]
        and "I worked on OCR." in calls[-1][-1]["content"]
    )
    assert "研究方法" in follow["feedback"]
    assert "研究方法" in ask(client, "回顾英语", center="growth")["reply"]["answer"]
    assert ask(client, "结束面试", key, "interview")["reply"]["finished"]
    turns = client.get(f"/v1/sessions/{sid}/turns", headers=client.user).json()
    assert [t["answer_status"] for t in turns] == ["answered", "skipped"]
    assert turns[0]["revision"] == 2


@pytest.mark.parametrize(
    "kind,engine", [("专业知识", KnowledgeFake), ("综合素质", ComprehensiveFake)]
)
def test_dialogue(client, monkeypatch, kind, engine):
    fake = engine()
    monkeypatch.setattr(prompts, "call", fake)
    first = ask(client, f"开始{kind}深度面试", center="interview")
    assert first["reply"]["answer_mode"] == "model"
    assert "深度" in first["reply"]["heading"]
    answer = ask(client, "我先分析了具体原因。", first["chat_id"], "interview")["reply"]
    assert answer["answered"] and "追问" in answer["heading"]
    assert (
        "我先分析了具体原因"
        in ask(client, f"回顾{kind}", center="growth")["reply"]["answer"]
    )


def test_research_and_report(client, monkeypatch):
    monkeypatch.setattr(prompts, "call", ResearchFake())
    key = ask(client, "科研训练", center="interview")["chat_id"]

    def send(text):
        return ask(client, text, key, "interview")["reply"]

    assert "实验训练" in send("语音伪造检测，我负责数据处理与实验训练。")["answer"]
    assert "主问题" in send("确认并开始")["heading"]
    assert "追问" in send("消融实验")["heading"]
    assert "主问题" in send("增加对照组")["heading"]
    assert send("跨域 EER 降了。")["finished"]
    fake = GrowthFake()
    monkeypatch.setattr(prompts, "call", fake)
    for _ in range(2):
        assert (
            "设计对照实验"
            in ask(client, "科研面试报告", center="growth")["reply"]["answer"]
        )
    assert len(fake.calls) == 3


def test_skip_and_account_isolation(client, monkeypatch):
    monkeypatch.setattr(prompts, "call", EnglishFake())
    start = ask(client, "英语面试", center="interview")
    key = start["chat_id"]
    sid = start["reply"]["context"]["session_id"]
    other = make_user(client, "other1")
    assert client.get("/v1/chats/" + key, headers=other).status_code == 404
    assert client.get(f"/v1/sessions/{sid}/turns", headers=other).status_code == 404
    skipped = ask(client, "跳过本题", key, "interview")["reply"]
    assert not skipped["answered"] and not skipped["feedback"]
    assert "主问题" in skipped["heading"]
    assert "没有" in ask(client, "回顾", center="growth")["reply"]["answer"]
    assert ask(client, "结束面试", key, "interview")["reply"]["finished"]


def test_old_rule_session(client, monkeypatch):
    monkeypatch.delenv("PREPMATE_MODEL")
    first = ask(client, "英语面试", center="interview")
    assert first["reply"]["answer_mode"] == "rules"
    monkeypatch.setenv("PREPMATE_MODEL", "test")
    reply = ask(client, "My first project", first["chat_id"], "interview")["reply"]
    assert reply["answer_mode"] == "rules" and reply["answered"]


def upload(client, center, message='', name='简历.txt', raw=None, key=None):
    data = {'center': center, 'message': message}
    if key:
        data['chat_id'] = key
    return client.post('/v1/chat/attachment', data=data, headers=client.user,
                       files={'file': (name, raw if raw is not None else '语音伪造检测，我负责数据处理与实验训练。'.encode())})


def test_document_chat(client, monkeypatch):
    calls = []

    async def model(messages):
        calls.append(json.loads(messages[-1]['content']))
        return {'answer': '文档摘要'}

    monkeypatch.setattr('llm.json_async', model)
    first = upload(client, 'intel').json()
    assert first['reply']['attachment'] == '简历.txt'
    assert '实验训练' in calls[0]['document'] and '实验训练' not in str(first)
    key = first['chat_id']
    assert upload(client, 'intel', '展开说明', key=key).status_code == 200
    assert calls[-1]['previous_answer'] == '文档摘要'
    assert upload(client, 'intel', raw=b'other text', key=key).status_code == 200
    assert not calls[-1]['previous_answer']
    assert upload(client, 'intel', name='bad.exe').status_code == 422
    assert upload(client, 'intel', raw=b'').status_code == 422
    assert upload(client, 'intel', raw=(b'x'*4001+b'\n')*4).status_code == 422
    assert len(calls) == 3


def test_document_interview(client, monkeypatch):
    monkeypatch.setattr(prompts, 'call', ResearchFake())
    review = upload(client, 'interview').json()
    assert review['reply']['context']['stage'] == 'review'
    assert '实验训练' in review['reply']['answer']
    fake = EnglishFake()
    monkeypatch.setattr(prompts, 'call', fake)
    repeat = upload(client, 'interview', key=review['chat_id']).json()
    assert repeat['reply']['answer'] == review['reply']['answer'] and not fake.calls
    first = upload(client, 'interview', '开始英语面试').json()
    assert '实验训练' in str(fake.calls)
    assert upload(client, 'interview', key=first['chat_id']).status_code == 422


def test_image_chat(client, monkeypatch):
    from io import BytesIO
    from PIL import Image
    import llm

    buf = BytesIO()
    Image.new('RGB', (30, 20), 'green').save(buf, format='PNG')
    calls = []

    async def model(messages):
        parts = messages[-1]['content']
        assert parts[1]['image_url']['url'].startswith('data:image/jpeg;base64,')
        calls.append(parts[0]['text'])
        return {'answer': '语音伪造检测，我负责数据处理与实验训练。'}

    monkeypatch.setattr(llm, 'json_async', model)
    monkeypatch.setattr(prompts, 'call', ResearchFake())
    assert upload(client, 'intel', name='截图.png', raw=b'bad').status_code == 422
    first = upload(client, 'intel', '解读截图', '截图.png', buf.getvalue())
    assert first.status_code == 200 and 'base64' not in first.text
    assert '解读截图' in calls[0]
    review = upload(client, 'interview', name='图.png', raw=buf.getvalue()).json()
    assert review['reply']['context']['stage'] == 'review'
    assert len(calls) == 2

    async def no_vision(messages):
        raise llm.ModelError('unsupported')

    monkeypatch.setattr(llm, 'json_async', no_vision)
    failure = upload(client, 'intel', name='图.png', raw=buf.getvalue())
    assert failure.status_code == 502 and '图片输入' in failure.text


def test_rehearsal_reuses_first_question_in_new_session(client, monkeypatch):
    fake = ResearchFake()
    calls = []

    async def record(key, variables, **kwargs):
        calls.append(key)
        return await fake(key, variables, **kwargs)

    monkeypatch.setattr(prompts, "call", record)
    sessions = []
    for _ in range(2):
        review = upload(client, "interview").json()
        first = ask(client, "确认并开始", review["chat_id"], "interview")["reply"]
        assert "主问题" in first["heading"]
        sessions.append(first["context"]["session_id"])
    assert sessions[0] != sessions[1]
    assert calls == ["P01", "P02", "P03"]
