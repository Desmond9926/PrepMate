"""Qwen-Audio-4-ASR streaming and retry from a saved recording."""

import asyncio
import json
import uuid

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

import voice_config


class AsrError(RuntimeError):
    """Safe error for the recorder."""


async def recognize(config, audio, preview=None):
    if not config.key:
        raise AsrError("请先填写百炼语音服务的 API Key。")
    url = voice_config.dashscope_endpoint(config.workspace_id)
    task_id = str(uuid.uuid4())

    def command(action, **fields):
        return json.dumps({
            "header": {"action": action, "task_id": task_id, "streaming": "duplex"},
            "payload": {"input": {}, **fields},
        })

    async def send_audio(ws):
        async for chunk in audio:
            await ws.send(chunk)
        await ws.send(command("finish-task"))

    async def receive(ws):
        sentences = {}
        async for raw in ws:
            event = json.loads(raw)
            header = event["header"]
            kind = header["event"]
            if kind == "task-failed":
                raise AsrError("百炼语音服务拒绝了任务，请核对业务空间、模型权限和额度。")
            if kind == "task-finished":
                text = " ".join(sentences[i] for i in sorted(sentences)).strip()
                if not text:
                    raise AsrError("没有识别到语音，请试听录音后重试。")
                return text
            if kind != "result-generated":
                continue
            sentence = event["payload"]["output"]["sentence"]
            if sentence.get("heartbeat"):
                continue
            index = sentence["sentence_id"]
            text = sentence.get("text", "").strip()
            if sentence.get("sentence_end"):
                sentences[index] = text
            if preview and text:
                current = {**sentences, index: text}
                await preview(" ".join(current[i] for i in sorted(current))[-240:])
        raise AsrError("语音服务连接中断，请重新提交录音。")

    try:
        async with connect(url, additional_headers={
            "Authorization": "Bearer " + config.key,
            "X-DashScope-WorkSpace": config.workspace_id,
        }, open_timeout=6, close_timeout=1, compression=None) as ws:
            await ws.send(command(
                "run-task", task_group="audio", task="asr", function="recognition",
                model=voice_config.DASHSCOPE_MODEL,
                parameters={"format": "pcm", "sample_rate": 16000,
                            "intermediate_result_enabled": True},
            ))
            first = json.loads(await asyncio.wait_for(ws.recv(), 6))
            if first["header"]["event"] != "task-started":
                raise AsrError("百炼语音服务启动失败，请检查模型权限和业务空间。")
            sender = asyncio.create_task(send_audio(ws))
            reader = asyncio.create_task(receive(ws))
            try:
                done, _ = await asyncio.wait([sender, reader], return_when=asyncio.FIRST_COMPLETED)
                if reader in done and not sender.done():
                    reader.result()
                    raise AsrError("语音识别提前结束，请重新提交录音。")
                await sender
                return await asyncio.wait_for(reader, min(config.timeout, 6 if preview else 30))
            finally:
                sender.cancel()
                reader.cancel()
                await asyncio.gather(sender, reader, return_exceptions=True)
    except InvalidStatus as error:
        if error.response.status_code in (401, 403):
            raise AsrError("百炼语音服务认证失败，请检查北京地域的 API Key 和业务空间 ID。") from None
        raise AsrError("百炼语音服务连接失败，请检查业务空间和额度。") from None
    except AsrError:
        raise
    except TimeoutError:
        raise AsrError("语音转写超时，请重新提交录音。") from None
    except Exception:
        raise AsrError("无法完成百炼语音转写，请检查网络与语音设置。") from None


class DashScopeAsr:
    def __init__(self, config):
        self.config = config

    def transcribe(self, name, data):
        import wave
        from io import BytesIO

        try:
            with wave.open(BytesIO(data), "rb") as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
                    raise wave.Error()
                pcm = wav.readframes(wav.getnframes())
        except (wave.Error, EOFError):
            raise AsrError("百炼语音转写需要单声道 16 kHz PCM16 WAV，请使用面试录音按钮。") from None

        async def replay():
            for pos in range(0, len(pcm), 3200):
                yield pcm[pos:pos + 3200]
                await asyncio.sleep(0)

        async def retry():
            return await asyncio.wait_for(recognize(self.config, replay()), self.config.timeout)

        try:
            return {"text": asyncio.run(retry()), "duration": len(pcm) / 32000}
        except TimeoutError:
            raise AsrError("语音转写超时，请稍后重试。") from None
