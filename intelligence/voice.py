"""语音交互 v1（第一批）：录音上传、ASR 转写与转写确认。

范围约束（用户确认）：
- 仅音频存储、上传、ASR、转写确认；TTS 与四模块语音联动在后续批次；
- 使用 WebSocket 接入百炼实时语音转写；
- ASR Provider 抽象：siliconflow（OpenAI 兼容，默认）+ whisper_local（faster-whisper 预留）；
- 配置完全独立于文本模型（voice_config）；API Key 只进本机 DPAPI 加密配置或环境变量，
  绝不进入 Git、SQLite、日志或 HTTP 响应；
- 音频文件落盘 data/audio（AudioStore 抽象，线上可替换为对象存储）；
- 全部接口 JWT + user_id 归属校验，跨用户访问一律 404。
"""

import asyncio
from contextlib import suppress
from hashlib import sha256
import json
import os
import threading
import uuid
import wave
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Literal

import edge_tts
import httpx
import mutagen
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import app_config
import db
import sessions
import voice_config
import account_settings
from auth import _authenticated_user, get_current_user, owned_or_none
from dashscope_asr import AsrError, DashScopeAsr, recognize
from errors import Conflict, InvalidInput, NotFound

router = APIRouter(prefix="/v1", tags=["voice"])

MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_AUDIO_SECONDS = 300

# 扩展名 → MIME（上传白名单；转写服务按 MIME 提交）
ALLOWED_AUDIO = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".webm": "audio/webm",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
}


def now():
    return datetime.now(UTC).isoformat()


def allocate_public_id():
    return "A" + uuid.uuid4().hex[:10]


_asr_client_lock = threading.Lock()
_asr_client: httpx.Client | None = None
_asr_client_endpoint: str | None = None


def _asr_http_client(endpoint: str) -> httpx.Client:
    global _asr_client, _asr_client_endpoint
    with _asr_client_lock:
        if _asr_client is None or _asr_client_endpoint != endpoint:
            if _asr_client is not None:
                _asr_client.close()
            _asr_client = httpx.Client(
                limits=httpx.Limits(
                    max_connections=8,
                    max_keepalive_connections=4,
                    keepalive_expiry=60,
                ),
            )
            _asr_client_endpoint = endpoint
        return _asr_client


def close_asr_client() -> None:
    global _asr_client, _asr_client_endpoint
    with _asr_client_lock:
        if _asr_client is not None:
            _asr_client.close()
            _asr_client = None
            _asr_client_endpoint = None


# ---------------------------------------------------------------- ASR Provider


class SiliconFlowAsr:
    """OpenAI 兼容 /audio/transcriptions 接口（默认 SiliconFlow SenseVoice）。"""

    def __init__(self, config: voice_config.Settings):
        self.config = config

    def transcribe(self, name: str, data: bytes, language: str | None = None) -> dict:
        headers = {}
        if self.config.key:
            headers["authorization"] = "Bearer " + self.config.key
        try:
            response = _asr_http_client(self.config.endpoint).post(
                self.config.endpoint,
                headers=headers,
                files={"file": (name, data, ALLOWED_AUDIO.get(Path(name).suffix.lower(), "application/octet-stream"))},
                data={
                    "model": self.config.model,
                    **({"language": language} if language else {}),
                },
                timeout=self.config.timeout,
            )
            response.raise_for_status()
            body = response.json()
        except httpx.TimeoutException:
            raise AsrError("语音转写超时，请稍后重试。") from None
        except httpx.HTTPStatusError as err:
            code = err.response.status_code
            if code in (401, 403):
                raise AsrError("语音服务认证失败，请检查语音设置的 API Key。") from None
            if code == 429:
                raise AsrError("语音服务请求受限，请检查额度或稍后再试。") from None
            raise AsrError(f"语音服务返回 HTTP {code}，请检查语音服务配置。") from None
        except (httpx.RequestError, ValueError):
            raise AsrError("无法连接语音转写服务，请检查地址与网络。") from None
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise AsrError("语音服务未返回转写文本，请稍后重试。")
        return {
            "text": body["text"],
            "duration": body.get("duration"),
        }


class WhisperLocalAsr:
    """本地离线兜底（预留）：faster-whisper 为可选依赖，未安装时明确报错。"""

    _model = None

    def __init__(self, config: voice_config.Settings):
        self.config = config

    def transcribe(self, name: str, data: bytes) -> dict:
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise AsrError(
                "本地离线 ASR 需要可选依赖 faster-whisper，请安装后再使用，"
                "或改用线上语音服务。"
            ) from None
        if WhisperLocalAsr._model is None:
            WhisperLocalAsr._model = WhisperModel(
                self.config.model, device="cpu", compute_type="int8"
            )
        segments, info = WhisperLocalAsr._model.transcribe(BytesIO(data))
        text = "".join(segment.text for segment in segments)
        return {"text": text.strip(), "duration": getattr(info, "duration", None)}


def asr_provider():
    """按语音配置构造 Provider；未配置时明确报错。"""
    config, _ = voice_config.current()
    if config is None:
        raise AsrError("语音转写服务未配置，请先在语音设置中填写 ASR 服务。")
    if config.provider == "whisper_local":
        return WhisperLocalAsr(config)
    if config.provider == "dashscope_realtime":
        return DashScopeAsr(config)
    return SiliconFlowAsr(config)


# ---------------------------------------------------------------- TTS Provider


class TtsError(RuntimeError):
    """语音合成失败，消息面向用户：不含密钥或敏感配置。"""


EDGE_VOICES = {
    "zh": "zh-CN-XiaoxiaoNeural",  # 中文普通话音色
    "en": "en-US-JennyNeural",  # 自然英文音色
}


def detect_language(text: str) -> str:
    """按文本内容选择播报语言：含汉字用中文音色，否则用英文音色。"""
    for ch in text:
        if "\u4e00" <= ch <= "\u9fff":
            return "zh"
    return "en"


class EdgeTts:
    """edge-tts（微软在线音色）默认 Provider：免费、无需 API Key，生成真实 mp3。"""

    async def synthesize(self, text: str, *, voice: str | None = None, language: str | None = None) -> bytes:
        lang = language or detect_language(text)
        picked = voice or EDGE_VOICES.get(lang, EDGE_VOICES["en"])
        try:
            communicate = edge_tts.Communicate(text, picked)
            buffer = BytesIO()
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    buffer.write(chunk["data"])
            audio = buffer.getvalue()
        except Exception:
            raise TtsError("语音合成服务不可用，请检查网络后重试。") from None
        if not audio:
            raise TtsError("语音合成结果为空，请稍后重试。")
        return audio


def tts_provider():
    """TTS Provider 工厂：v1 默认 edge-tts，后续可替换 OpenAI 兼容 CosyVoice2。"""
    return EdgeTts()


# ---------------------------------------------------------------- AudioStore


class AudioStore:
    """音频文件存储抽象：v1 为本地磁盘，线上可替换为对象存储（同接口）。"""

    def __init__(self, root: Path):
        self.root = root

    def save(self, public_id: str, ext: str, data: bytes) -> str:
        self.root.mkdir(parents=True, exist_ok=True)
        key = f"{public_id}{ext}"
        (self.root / key).write_bytes(data)
        return key

    def path(self, storage_key: str) -> Path:
        base = self.root.resolve()
        target = (base / storage_key).resolve()
        if not target.is_relative_to(base):
            raise AsrError("音频文件路径不合法。")
        if not target.is_file():
            raise NotFound("音频文件不存在或已被删除。")
        return target

    def delete(self, storage_key: str) -> None:
        try:
            target = (self.root / storage_key).resolve()
            if target.is_relative_to(self.root.resolve()):
                target.unlink(missing_ok=True)
        except OSError:
            pass


STORE = AudioStore(
    Path(os.getenv("PREPMATE_AUDIO_DIR") or app_config.ROOT / "data" / "audio")
)


def probe_duration(data: bytes) -> float | None:
    # WAV is the browser's recording format. Reading its header directly avoids
    # the generic mutagen parser on every voice submission.
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        try:
            with wave.open(BytesIO(data), "rb") as wav:
                rate = wav.getframerate()
                frames = wav.getnframes()
            if rate > 0:
                return round(frames / rate, 2)
        except (wave.Error, EOFError, ValueError):
            return None
    try:
        audio = mutagen.File(BytesIO(data))
        if audio is None or audio.info is None:
            return None
        length = audio.info.length
    except Exception:
        return None
    return round(length, 2) if length is not None else None


# ---------------------------------------------------------------- 记录读写


def record_dict(row) -> dict:
    data = dict(row)
    data.pop("id", None)
    return data


def get_record(con, public_id, user):
    return owned_or_none(
        con, "SELECT * FROM audio_records WHERE public_id=?", (public_id,), user, "user_id"
    )


# ---------------------------------------------------------------- 接口


class TranscriptConfirm(BaseModel):
    corrected_text: str = Field(min_length=1, max_length=20000)


async def _read_audio(file: UploadFile):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_AUDIO:
        raise InvalidInput("仅支持 mp3、wav、webm、m4a、ogg 格式的录音文件。")
    data = await file.read(MAX_AUDIO_BYTES + 1)
    if not data:
        raise InvalidInput("录音文件为空，请重新上传。")
    if len(data) > MAX_AUDIO_BYTES:
        raise InvalidInput(f"录音文件不能超过 {MAX_AUDIO_BYTES // (1024 * 1024)}MB。")
    duration = probe_duration(data)
    if duration is None:
        raise InvalidInput("无法识别音频格式或读取时长，请使用 mp3、wav、webm、m4a、ogg 录音。")
    if duration > MAX_AUDIO_SECONDS:
        raise InvalidInput(f"录音时长不能超过 {MAX_AUDIO_SECONDS} 秒。")

    return ext, data, duration



_finished_audio = {}


@router.websocket("/voice/stream")
async def realtime_voice_stream(websocket: WebSocket):
    await websocket.accept()
    try:
        request = await asyncio.wait_for(websocket.receive_json(), 6)
        user = _authenticated_user("Bearer " + request["token"])
        with account_settings.use_account(user):
            config, _ = voice_config.current()
        if not config or config.provider != "dashscope_realtime":
            raise AsrError("请先启用百炼实时识别。")
        with db.connect() as con:
            row = con.execute(
                "SELECT t.reply FROM turns t JOIN chats c ON c.id=t.chat_id "
                "WHERE c.id=? AND c.user_id=? AND c.center='interview' "
                "ORDER BY t.id DESC LIMIT 1", (request["chat_id"], user["id"]),
            ).fetchone()
            if not row:
                raise NotFound("面试不存在")
            ctx = json.loads(row["reply"])["context"]
            if ctx.get("stage") != "answer" or ctx.get("question_id") != request["question_id"]:
                raise Conflict("题目已更新")
            session = sessions.get_session(con, ctx["session_id"], user)
            if session["user_id"] != user["id"]:
                raise NotFound("面试不存在")

        digest = sha256()

        async def audio():
            size = 0
            while True:
                message = await asyncio.wait_for(websocket.receive(), 15)
                if message["type"] == "websocket.disconnect":
                    raise WebSocketDisconnect()
                chunk = message.get("bytes")
                if chunk is None:
                    if size and json.loads(message["text"]).get("type") == "finish":
                        return
                    raise AsrError("录音数据不完整。")
                size += len(chunk)
                if not chunk or len(chunk) % 2 or size > MAX_AUDIO_SECONDS * 32000:
                    raise AsrError("录音格式或时长不符合要求。")
                digest.update(chunk)
                yield chunk

        async def preview(text):
            await websocket.send_json({"type": "partial", "text": text})

        text = await asyncio.wait_for(
            recognize(config, audio(), preview), MAX_AUDIO_SECONDS + 25
        )
        key = (user["id"], ctx["session_id"], ctx["question_id"], digest.digest())
        if len(_finished_audio) >= 128:
            _finished_audio.pop(next(iter(_finished_audio)))
        _finished_audio[key] = text
        asyncio.get_running_loop().call_later(600, _finished_audio.pop, key, None)
        await websocket.send_json({"type": "final", "text": text})
    except WebSocketDisconnect:
        return
    except Exception as error:
        with suppress(RuntimeError, WebSocketDisconnect):
            await websocket.send_json({
                "type": "error",
                "message": str(error) if isinstance(error, AsrError) else "实时识别连接失败。",
            })
    finally:
        with suppress(RuntimeError, WebSocketDisconnect):
            await websocket.close()


@router.post("/voice/transcribe")
async def transcribe_draft(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    """Transcribe a draft before there is a session question. Do not persist the recording."""
    ext, data, _ = await _read_audio(file)
    try:
        provider = asr_provider()
        result = await run_in_threadpool(provider.transcribe, "draft" + ext, data)
    except AsrError as err:
        raise HTTPException(502, str(err)) from None
    text = (result.get("text") or "").strip()
    if not text:
        raise HTTPException(502, "未识别到语音，请重新录音。")
    return {"original_text": text}


@router.post("/sessions/{session_id}/turns/{question_id}/audio", status_code=201)
async def upload_answer_audio(
    session_id: str,
    question_id: str,
    response: Response,
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
):
    return await store_answer(session_id, question_id, file, user, await _read_audio(file))


async def store_answer(session_id, question_id, file, user, recording, language=None):
    ext, data, duration = recording
    with db.connect() as con:
        session = sessions.get_session(con, session_id, user)
        turn = con.execute(
            "SELECT * FROM session_turns WHERE session_id=? AND question_id=?",
            (session["id"], question_id),
        ).fetchone()
        if turn is None:
            raise NotFound("该题不存在。")
        if turn["answer_status"] != "pending":
            raise Conflict("该题已作答，不能再上传录音。")

        config, _ = voice_config.current()
        if config is None:
            raise HTTPException(502, "语音转写服务未配置，请先在语音设置中填写 ASR 服务。")
        public_id = allocate_public_id()
        storage_key = STORE.save(public_id, ext, data)
        con.execute(
            "INSERT INTO audio_records(public_id, user_id, session_id, turn_id, kind, filename, "
            "mime, size_bytes, duration_s, provider, provider_model, storage_key, status, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?)",
            (
                public_id,
                user["id"],
                session["id"],
                turn["id"],
                "answer",
                file.filename or f"recording{ext}",
                ALLOWED_AUDIO[ext],
                len(data),
                duration,
                config.provider,
                config.model,
                storage_key,
                now(),
                now(),
            ),
        )
        con.commit()  # 远程转写期间释放 SQLite 写锁
        transcript = None
        if config.provider == "dashscope_realtime" and ext == ".wav":
            # The recorder writes a standard 44-byte WAV header before the streamed PCM.
            key = (user["id"], session_id, question_id, sha256(memoryview(data)[44:]).digest())
            transcript = _finished_audio.pop(key, None)
        provider = asr_provider() if transcript is None else None
        try:
            if transcript is not None:
                result = {"text": transcript, "duration": duration}
            elif language and isinstance(provider, SiliconFlowAsr):
                result = await run_in_threadpool(
                    provider.transcribe, file.filename or "", data, language
                )
            else:
                result = await run_in_threadpool(provider.transcribe, file.filename or "", data)
        except AsrError as err:
            con.execute(
                "UPDATE audio_records SET status='failed', error=?, updated_at=? WHERE public_id=?",
                (str(err), now(), public_id),
            )
            con.commit()  # 异常路径下连接事务默认回滚，先提交失败状态
            raise HTTPException(502, f"语音转写失败：{err}") from None
        text = (result.get("text") or "").strip()
        if not text:
            con.execute(
                "UPDATE audio_records SET status='failed', error=?, updated_at=? WHERE public_id=?",
                ("语音转写结果为空，请确认录音内容后重试。", now(), public_id),
            )
            con.commit()  # 异常路径下连接事务默认回滚，先提交失败状态
            raise HTTPException(502, "语音转写结果为空，请确认录音内容后重试。")
        con.execute(
            "UPDATE audio_records SET status='transcribed', original_text=?, duration_s=?, "
            "updated_at=? WHERE public_id=?",
            (text, result.get("duration") or duration, now(), public_id),
        )
        row = get_record(con, public_id, user)
    return record_dict(row)


@router.get("/audio/{public_id}")
def audio_detail(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        return record_dict(get_record(con, public_id, user))


@router.put("/audio/{public_id}")
def confirm_transcript(
    public_id: str, form: TranscriptConfirm, user: dict = Depends(get_current_user)
):
    """转写确认：学生可修正转写文本；原文与修正文本分别保存。"""
    with db.connect() as con:
        row = get_record(con, public_id, user)
        if row["status"] != "transcribed":
            raise Conflict("只有转写完成的录音才能确认，当前状态为 " + row["status"] + "。")
        con.execute(
            "UPDATE audio_records SET corrected_text=?, status='confirmed', updated_at=? "
            "WHERE public_id=?",
            (form.corrected_text, now(), public_id),
        )
        return record_dict(get_record(con, public_id, user))


@router.delete("/audio/{public_id}")
def remove_audio(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = get_record(con, public_id, user)
        con.execute("DELETE FROM audio_records WHERE public_id=?", (public_id,))
    STORE.delete(row["storage_key"])
    return {"deleted": True}


@router.get("/audio/{public_id}/file")
def audio_file(public_id: str, user: dict = Depends(get_current_user)):
    """回放录音（用于转写确认）；仅限本人。"""
    with db.connect() as con:
        row = get_record(con, public_id, user)
    return FileResponse(STORE.path(row["storage_key"]), media_type=row["mime"], filename=row["filename"])


@router.post("/audio/{public_id}/submit")
def submit_voice_answer(public_id: str, user: dict = Depends(get_current_user)):
    """提交语音回答：把已确认的转写作为最终回答写入 session_turns。

    严格复用 sessions.put_turn（修订号与题目一致性校验），
    原文与修正文本分别保存，interaction_type 固定为「语音」。
    """
    with db.connect() as con:
        record = get_record(con, public_id, user)
        if record["kind"] != "answer":
            raise Conflict("只有学生录音（answer）可以提交回答。")
        if record["status"] != "confirmed":
            raise Conflict("请先确认或修改转写文本，再提交回答。")
        turn = con.execute(
            "SELECT * FROM session_turns WHERE id=? AND session_id=?",
            (record["turn_id"], record["session_id"]),
        ).fetchone()
        if turn is None:
            raise Conflict("录音关联的题目不存在，无法提交。")
        if turn["answer_status"] != "pending":
            raise Conflict("该题已作答，不能重复提交。")
        session = con.execute(
            "SELECT * FROM sessions WHERE id=?", (turn["session_id"],)
        ).fetchone()
        form = sessions.TurnPut(
            chain_id=turn["chain_id"],
            parent_id=turn["parent_id"],
            point_id=turn["point_id"],
            dimension=turn["dimension"],
            difficulty=turn["difficulty"],
            question=turn["question"],
            intent=turn["intent"],
            criteria=json.loads(turn["criteria"]) if turn["criteria"] else [],
            alternatives=json.loads(turn["alternatives"]) if turn["alternatives"] else None,
            source_ids=json.loads(turn["source_ids"]) if turn["source_ids"] else [],
            answer_status="answered",
            answer=record["corrected_text"],
            transcript_original=record["original_text"],
            hint_used=bool(turn["hint_used"]),
            challenge_reason=turn["challenge_reason"],
            audio_evidence={
                "audio_record_id": record["public_id"],
                "duration_s": record["duration_s"],
                "mime": record["mime"],
                "size_bytes": record["size_bytes"],
            },
            response_duration=record["duration_s"],
            interaction_type="语音",
            rubric_version=turn["rubric_version"] or "v1",
            prompt_version=turn["prompt_version"],
            support_zh=turn["support_zh"],
            question_type=turn["question_type"],
            revision=turn["revision"],
        )
        row = sessions.put_turn(con, session, user, turn["question_id"], form)
    return sessions.turn_dict(row)


@router.post("/audio/{public_id}/retranscribe", status_code=201)
async def retranscribe_audio(public_id: str, user: dict = Depends(get_current_user)):
    """对转写失败的录音重新转写：原失败记录与错误状态保留，重试产生新记录。

    - 仅本人；仅 status='failed' 的 answer 记录可重试；
    - 复用同一音频文件（不复制字节）；成功后新记录进入正常确认/提交流程；
    - 原子认领（retried_in）防重复与并发重试；重试失败时释放认领，可再次重试。
    """
    with db.connect() as con:
        record = get_record(con, public_id, user)
        if record["kind"] != "answer":
            raise Conflict("只有学生录音可以重新转写。")
        if record["status"] != "failed":
            raise Conflict("只有转写失败的录音才能重新转写。")
        config, _ = voice_config.current()
        if config is None:
            raise HTTPException(502, "语音转写服务未配置，请先在语音设置中填写 ASR 服务。")
        new_id = allocate_public_id()
        claimed = con.execute(
            "UPDATE audio_records SET retried_in=? WHERE public_id=? AND status='failed' "
            "AND retried_in IS NULL",
            (new_id, public_id),
        ).rowcount
        if claimed != 1:
            raise Conflict("该录音正在重新转写或已重试，请勿重复操作。")
        con.execute(
            "INSERT INTO audio_records(public_id, user_id, session_id, turn_id, kind, filename, "
            "mime, size_bytes, duration_s, provider, provider_model, storage_key, status, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?)",
            (
                new_id,
                record["user_id"],
                record["session_id"],
                record["turn_id"],
                record["kind"],
                record["filename"],
                record["mime"],
                record["size_bytes"],
                record["duration_s"],
                config.provider,
                config.model,
                record["storage_key"],
                now(),
                now(),
            ),
        )
        provider = asr_provider()
        try:
            audio = STORE.path(record["storage_key"]).read_bytes()
            result = await run_in_threadpool(provider.transcribe, record["filename"], audio)
            text = (result.get("text") or "").strip()
            if not text:
                raise AsrError("语音转写结果为空，请确认录音内容后重试。")
        except AsrError as err:
            con.execute(
                "UPDATE audio_records SET status='failed', error=?, updated_at=? WHERE public_id=?",
                (str(err), now(), new_id),
            )
            con.execute(
                "UPDATE audio_records SET retried_in=NULL WHERE public_id=?",
                (public_id,),
            )
            con.commit()  # 异常路径下连接事务默认回滚，先提交失败状态与认领释放
            raise HTTPException(502, f"语音转写失败：{err}") from None
        con.execute(
            "UPDATE audio_records SET status='transcribed', original_text=?, duration_s=?, "
            "updated_at=? WHERE public_id=?",
            (text, result.get("duration") or record["duration_s"], now(), new_id),
        )
        row = get_record(con, new_id, user)
    return record_dict(row)


@router.get("/sessions/{session_id}/turns/{question_id}/audio")
def list_turn_audio(session_id: str, question_id: str, user: dict = Depends(get_current_user)):
    """列出某题的全部语音记录（录音与播报），供前端完成确认/提交闭环。"""
    with db.connect() as con:
        session = sessions.get_session(con, session_id, user)
        turn = con.execute(
            "SELECT * FROM session_turns WHERE session_id=? AND question_id=?",
            (session["id"], question_id),
        ).fetchone()
        if turn is None:
            raise NotFound("该题不存在。")
        rows = con.execute(
            "SELECT * FROM audio_records WHERE user_id=? AND session_id=? AND turn_id=? "
            "ORDER BY id DESC",
            (user["id"], session["id"], turn["id"]),
        ).fetchall()
    return [record_dict(r) for r in rows]


class TtsForm(BaseModel):
    question_id: str = Field(min_length=1, max_length=64)
    session_id: str | None = Field(None, max_length=64)
    language: Literal["zh", "en"] | None = None
    voice: str | None = Field(None, max_length=100)


@router.post("/audio/tts", status_code=201)
async def synthesize_question_audio(
    form: TtsForm, user: dict = Depends(get_current_user)
):
    """为面试问题生成播报语音：kind=question_tts，关联原 Session 与 Turn。"""
    with db.connect() as con:
        if form.session_id:
            session = sessions.get_session(con, form.session_id, user)
            turn = con.execute(
                "SELECT * FROM session_turns WHERE session_id=? AND question_id=?",
                (session["id"], form.question_id),
            ).fetchone()
        else:
            rows = con.execute(
                "SELECT t.* FROM session_turns t JOIN sessions s ON s.id=t.session_id "
                "WHERE t.user_id=? AND t.question_id=? ORDER BY t.id DESC",
                (user["id"], form.question_id),
            ).fetchall()
            if not rows:
                turn = None
            elif len(rows) > 1:
                raise InvalidInput("该题号存在于多个场次，请补充 session_id 后再生成。")
            else:
                turn = rows[0]
        if turn is None:
            raise NotFound("该题不存在。")

        question = turn["question"]
        language = form.language or detect_language(question)
        provider = tts_provider()
        try:
            audio = await provider.synthesize(question, voice=form.voice, language=language)
        except TtsError as err:
            raise HTTPException(502, f"语音合成失败：{err}") from None
        duration = probe_duration(audio)
        if duration is None or duration <= 0:
            raise HTTPException(502, "语音合成生成的音频无法解析，请稍后重试。")
        public_id = allocate_public_id()
        storage_key = STORE.save(public_id, ".mp3", audio)
        voice_used = form.voice or EDGE_VOICES.get(language, EDGE_VOICES["en"])
        con.execute(
            "INSERT INTO audio_records(public_id, user_id, session_id, turn_id, kind, filename, "
            "mime, size_bytes, duration_s, provider, provider_model, storage_key, status, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'ready',?,?)",
            (
                public_id,
                user["id"],
                turn["session_id"],
                turn["id"],
                "question_tts",
                f"question-{turn['question_id']}.mp3",
                "audio/mpeg",
                len(audio),
                duration,
                "edge_tts",
                voice_used,
                storage_key,
                now(),
                now(),
            ),
        )
        row = get_record(con, public_id, user)
    data = record_dict(row)
    data["audio_record_id"] = data.pop("public_id")
    data["playback_url"] = f"/v1/audio/{data['audio_record_id']}/file"
    return data


# ---------------------------------------------------------------- 语音设置（与模型设置独立）


@router.get("/voice/settings")
def voice_settings(user: dict = Depends(get_current_user)):
    return voice_config.public_settings()


def _candidate(form: voice_config.Settings) -> voice_config.Settings:
    try:
        return voice_config.prepare(form)
    except voice_config.ConfigError as err:
        raise HTTPException(422, str(err)) from None


@router.put("/voice/settings")
def save_voice_settings(form: voice_config.Settings, user: dict = Depends(get_current_user)):
    """保存当前账号的语音设置。"""
    config = _candidate(form)
    try:
        voice_config.save(config)
    except OSError:
        raise HTTPException(
            500, "无法保存语音设置，请检查本机用户目录的写入权限。"
        ) from None
    return voice_config.public_settings()


@router.delete("/voice/settings")
def clear_voice_settings(user: dict = Depends(get_current_user)):
    try:
        voice_config.clear()
    except OSError:
        raise HTTPException(
            500, "无法清除语音设置，请检查本机用户目录的写入权限。"
        ) from None
    return voice_config.public_settings()
