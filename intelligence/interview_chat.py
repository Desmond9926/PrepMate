"""对话与正式面试的适配层。状态只从当前用户已保存的上一条回复读取。"""

import asyncio
import json
import logging
import re

from fastapi import Response

import chat
import db
import growth
import interview
import llm
import materials
import projects
import sessions
from fixed_questions import canonical_direction, resume_project
from errors import Conflict, ExternalServiceError

MODULES = {
    "科研": "科研项目",
    "专业": "专业知识",
    "专业素养": "专业素养",
    "英语": "英语面试",
}
START = ["开始科研经历", "开始专业知识", "开始专业素养", "开始英语面试"]
END = {"结束面试", "结束训练", "先到这里"}


def _kind(text):
    for kind, pattern in [
        ("英语", "英语|英文|english"),
        ("专业素养", "素养|综合|素质|美赛|建模|MCM"),
        ("专业", "专业知识"),
        ("科研", "科研|项目经历|PrepMate"),
        ("专业素养", "行为|情境|团队"),
        (
            "专业",
            "专业|知识|算法|数据结构|计算机|数学|机器学习|深度学习|transformer|网络|数据库",
        ),
        ("科研", "科研|研究|项目|论文"),
    ]:
        if re.search(pattern, text, re.I):
            return kind


def _request_resume(ctx, message="请先上传简历。我会从项目经历中提取面试内容，供你确认。"):
    return chat.reply(
        message, {**ctx, "stage": "material"}, heading="科研经历",
        actions=["结束面试"],
    )


def _profile_review_text(profile, fallback):
    """Turn the stored project profile into a short confirmation view."""
    projects_data = profile.get("projects") if isinstance(profile, dict) else None
    if not projects_data:
        return fallback
    lines = ["\u6211\u5df2\u6839\u636e\u7b80\u5386\u4e2d\u7684\u9879\u76ee\u7ecf\u5386\u6574\u7406\u51fa\u4ee5\u4e0b\u9879\u76ee\u6863\u6848\uff0c\u8bf7\u6838\u5bf9\uff1a"]
    for project in projects_data:
        if not isinstance(project, dict):
            continue
        name = (project.get("name") or "\u672a\u547d\u540d\u9879\u76ee").strip()
        lines.append(f"\n\u9879\u76ee\uff1a{name}")
        facts = project.get("facts") or []
        for fact in facts[:8]:
            if isinstance(fact, dict) and fact.get("value"):
                field = fact.get("field") or "\u4e8b\u5b9e"
                lines.append(f"- {field}\uff1a{fact['value']}")
        results = project.get("results") or []
        for result in results[:4]:
            if not isinstance(result, dict):
                continue
            value = result.get("value")
            if value is None:
                continue
            metric = result.get("metric") or "\u7ed3\u679c"
            unit = result.get("unit") or ""
            lines.append(f"- {metric}\uff1a{value}{unit}")
        conflicts = project.get("conflicts") or []
        if conflicts:
            lines.append(f"- \u5f85\u6838\u5bf9\u51b2\u7a81\uff1a{len(conflicts)} \u9879")
    questions = [
        question
        for project in projects_data
        if isinstance(project, dict)
        for question in (project.get("confirm_questions") or [])
        if question
    ]
    if questions:
        lines.append("\n\u8bf7\u91cd\u70b9\u786e\u8ba4\uff1a")
        lines.extend(f"- {question}" for question in questions[:3])
    return "\n".join(lines)


async def _review_resume(ctx, attachment, user):
    name, text = attachment
    excerpt = resume_project(text)
    if not excerpt:
        return _request_resume(ctx, "\u6ca1\u6709\u627e\u5230\u53ef\u8bfb\u7684\u9879\u76ee\u7ecf\u5386\uff0c\u8bf7\u4e0a\u4f20\u5305\u542b\u9879\u76ee\u7ecf\u5386\u6216\u79d1\u7814\u7ecf\u5386\u7684\u7b80\u5386\u3002")
    project = projects.create_project(projects.ProjectCreate(name=excerpt.splitlines()[0][:80]), user)
    pid = project["public_id"]
    materials.upload_material(
        pid, Response(), json.dumps({"kind": "resume", "filename": name[:250]}),
        text="\u7b80\u5386\u539f\u6587\n" + text[:16000], user=user,
    )
    if llm.configured():
        try:
            built = await interview.build_profile(pid, user)
            review = _profile_review_text(built["profile"], excerpt)
            return chat.reply(
                review + "\n\n\u8bf7\u6838\u5bf9\u9879\u76ee\u6863\u6848\u3002\u82e5\u6709\u9519\u8bef\uff0c\u53ef\u4ee5\u91cd\u65b0\u4e0a\u4f20\u7b80\u5386\u3002",
                {**ctx, "stage": "review", "project_id": pid, "profile_ready": True},
                heading="\u79d1\u7814\u7ecf\u5386 \u00b7 \u9879\u76ee\u6863\u6848\u6838\u5bf9",
                actions=["\u786e\u8ba4\u5e76\u5f00\u59cb", "\u91cd\u65b0\u4e0a\u4f20"],
            )
        except ExternalServiceError as err:
            logging.getLogger(__name__).warning("resume profile analysis failed: %s", err)
            notice = "\u6587\u672c\u6a21\u578b\u6682\u65f6\u65e0\u6cd5\u5b8c\u6210\u9879\u76ee\u6863\u6848\u5206\u6790\uff0c\u4e0b\u9762\u5148\u5c55\u793a\u7b80\u5386\u6458\u5f55\uff1b\u914d\u7f6e\u6a21\u578b\u540e\u8bf7\u91cd\u65b0\u4e0a\u4f20\u4ee5\u83b7\u5f97\u5b8c\u6574\u5206\u6790\u3002"
        except Exception:
            logging.getLogger(__name__).exception("resume profile analysis failed")
            notice = "\u9879\u76ee\u6863\u6848\u5206\u6790\u6682\u65f6\u5931\u8d25\uff0c\u4e0b\u9762\u5148\u5c55\u793a\u7b80\u5386\u6458\u5f55\uff1b\u8bf7\u7a0d\u540e\u91cd\u65b0\u4e0a\u4f20\u7b80\u5386\u3002"
    else:
        notice = "\u5f53\u524d\u5c1a\u672a\u914d\u7f6e\u6587\u672c\u6a21\u578b\uff0c\u4e0b\u9762\u5148\u5c55\u793a\u7b80\u5386\u6458\u5f55\uff1b\u914d\u7f6e\u6a21\u578b\u540e\u8bf7\u91cd\u65b0\u4e0a\u4f20\u4ee5\u83b7\u5f97\u5b8c\u6574\u9879\u76ee\u5206\u6790\u3002"
    return chat.reply(
        excerpt + "\n\n" + notice + "\n\n\u8bf7\u6838\u5bf9\u9879\u76ee\u7ecf\u5386\u3002\u82e5\u6709\u8bef\uff0c\u53ef\u4ee5\u91cd\u65b0\u4e0a\u4f20\u7b80\u5386\u3002",
        {**ctx, "stage": "review", "project_id": pid},
        heading="\u79d1\u7814\u7ecf\u5386 \u00b7 \u6838\u5bf9\u7b80\u5386", actions=["\u786e\u8ba4\u5e76\u5f00\u59cb", "\u91cd\u65b0\u4e0a\u4f20"],
    )

def feedback(analysis):
    if not analysis:
        return ""
    data = json.loads(analysis)
    labels = [
        ("covered", "已覆盖"),
        ("missing", "待补充"),
        ("errors", "需要修正"),
        ("weak_points", "薄弱点"),
        ("suggested_revision", "表达建议"),
    ]
    lines = []
    for key, label in labels:
        value = data.get(key)
        if value:
            lines.append(
                label
                + "："
                + (
                    "；".join(map(str, value))
                    if isinstance(value, list)
                    else str(value)
                )
            )
    language = data.get("language_feedback") or {}
    for key, label in [
        ("grammar", "语法"),
        ("vocabulary", "用词"),
        ("terminology", "术语"),
        ("fluency", "节奏练习"),
    ]:
        if language.get(key):
            lines.append(label + "：" + "；".join(language[key]))
    return "\n".join(lines)


def _save_answer(ctx, text, user, skip, evidence=None):
    with db.connect() as con:
        session = sessions.get_session(con, ctx["session_id"], user)
        row = con.execute(
            "SELECT * FROM session_turns WHERE session_id=? ORDER BY id DESC LIMIT 1",
            (session["id"],),
        ).fetchone()
        if (
            not row
            or row["question_id"] != ctx["question_id"]
            or row["answer_status"] != "pending"
        ):
            raise Conflict("题目已更新，请重新打开对话")
        values = sessions.turn_dict(row)
        values.update(
            answer=None if skip else text,
            answer_status="skipped" if skip else "answered",
        )
        if evidence:
            values.update(transcript_original=text, response_duration=evidence["duration_s"],
                          audio_evidence=evidence)
        sessions.put_turn(
            con, session, user, row["question_id"], sessions.TurnPut(**values)
        )


def _finish(ctx, user, reason, **extra):
    sessions.complete_session(
        ctx["session_id"], sessions.CompleteForm(end_reason=reason[:200]), user
    )
    return chat.reply(
        reason + "。面试记录已保存，可前往成长中心查看报告状态和逐题分析。",
        {"completed_session": ctx["session_id"]},
        finished=True,
        actions=START,
        heading="本场面试已结束",
        **extra,
    )


def _interrupted(ctx, answered, reason="下一问生成中断"):
    return chat.reply(
        ("回答已保存。" if answered else "") + reason + "。可以继续面试或结束本场练习。",
        ctx, heading="面试暂时中断", actions=["继续面试", "结束面试"],
        answered=answered,
    )


def restore_saved_answers(con):
    """服务中断时，作答可能已提交，但聊天记录仍停在原题。只补录未推进的最后一题。"""
    rows = con.execute("""
        SELECT c.id AS chat_id, c.user_id, t.reply, q.updated_at, q.answer,
               q.audio_evidence, q.response_duration, s.module
        FROM chats c
        JOIN turns t ON t.id=(SELECT MAX(id) FROM turns WHERE chat_id=c.id)
        JOIN sessions s ON s.public_id=json_extract(t.reply, '$.context.session_id')
                       AND s.user_id=c.user_id AND s.status='active'
        JOIN session_turns q ON q.id=(SELECT MAX(id) FROM session_turns WHERE session_id=s.id)
        WHERE c.center='interview' AND t.user_id=c.user_id AND q.user_id=c.user_id
          AND json_extract(t.reply, '$.context.stage')='answer'
          AND q.question_id=json_extract(t.reply, '$.context.question_id')
          AND q.answer_status='answered' AND q.answer IS NOT NULL
    """).fetchall()
    for row in rows:
        ctx = json.loads(row["reply"])["context"]
        ctx.update(stage="next", skipped=False)
        reply = _interrupted(ctx, True)
        evidence = json.loads(row["audio_evidence"] or "{}")
        message = row["answer"]
        if evidence.get("audio_record_id"):
            message = "语音回答"
            reply["voice"] = {
                "id": evidence["audio_record_id"],
                "duration": row["response_duration"] or evidence.get("duration_s", 0),
                "english": row["module"] == "英语面试",
            }
        con.execute(
            "INSERT INTO turns(chat_id,message,reply,created,user_id) VALUES(?,?,?,?,?)",
            (row["chat_id"], message, json.dumps(reply, ensure_ascii=False),
             row["updated_at"], row["user_id"]),
        )
        con.execute("UPDATE chats SET updated=? WHERE id=?", (row["updated_at"], row["chat_id"]))


async def voice_reply(previous, user, file):
    import wave
    from starlette.concurrency import run_in_threadpool
    import voice
    import speech_analysis
    from errors import InvalidInput

    recording = await voice._read_audio(file)
    if recording[0] != ".wav":
        raise InvalidInput("请使用面试录音按钮录制 WAV 音频")
    english = previous["kind"] == "英语"
    # 本地节奏分析和远程转写同时开始，避免把本地分析时间叠加到 ASR 等待时间上。
    transcribe_task = asyncio.create_task(
        voice.store_answer(
            previous["session_id"], previous["question_id"], file, user, recording,
            language="en" if english else "zh",
        )
    )
    try:
        evidence = await run_in_threadpool(speech_analysis.measure, recording[1], english)
    except (wave.Error, EOFError, ValueError):
        transcribe_task.cancel()
        raise InvalidInput("请使用面试录音按钮重新录制单声道 WAV 音频") from None
    # 节奏证据不足不等于没有语音，只有全静音才在转写前拦截。
    if evidence["silent"]:
        transcribe_task.cancel()
        raise InvalidInput("录音中没有音频信号。请切换输入设备或检查麦克风静音开关，本题已保留。")
    record = await transcribe_task
    text = record["original_text"]
    if len(text) > 20000:
        raise InvalidInput("回答过长，请分段录音")
    if not any(c.isalnum() for c in text):
        raise InvalidInput("语音服务只返回了标点或空白，请试听并重新录音。本题已保留。")
    evidence.update(audio_record_id=record["public_id"], question_id=previous["question_id"])
    reply = await respond(text, previous, user, evidence=evidence)
    reply["voice"] = {"id": record["public_id"], "duration": evidence["duration_s"],
                      "english": english}
    return reply


async def respond(text, previous, user, attachment=None, evidence=None, interview_mode=None):
    ctx = previous.copy()
    if ctx.get("kind"):
        ctx["kind"] = canonical_direction(ctx["kind"])
    if not ctx.get("stage"):
        kind = _kind(text) or ("科研" if attachment else None)
        if ctx.get("round") and not kind:
            return chat.reply("旧版练习已结束，请选择一个方向开始面试。", actions=START)
        if not kind:
            return chat.reply(
                "想练哪种面试？可以告诉我方向和具体想练的内容。", actions=START
            )
        mode = interview_mode or next(
            (m for m in ["压力", "深度", "专项"] if m in text.replace("深度学习", "")),
            "标准",
        )
        ctx = dict(kind=kind, mode=mode, focus="", stage="start")
        if kind == "科研":
            ctx["stage"] = "material"

    if not evidence and not attachment and text in END:
        if not ctx.get("session_id"):
            return chat.reply("已退出准备阶段。", actions=START)
        if ctx["stage"] == "answer":
            _save_answer(ctx, text, user, True)
        return _finish(ctx, user, "你已结束本场面试")

    if ctx["kind"] == "科研" and not ctx.get("session_id"):
        if attachment:
            return await _review_resume(ctx, attachment, user)
        if ctx["stage"] != "review":
            return _request_resume(ctx)
        if text != "确认并开始":
            return chat.reply("请确认项目经历，或重新上传简历。", ctx, actions=["确认并开始", "结束面试"])
        projects.update_project(
            ctx["project_id"], projects.ProjectUpdate(status="confirmed"), user
        )
        ctx["stage"] = "start"

    if ctx["stage"] == "next" and text not in {"继续面试", "重试生成"}:
        return chat.reply("请先继续面试或结束本场练习。", ctx, actions=["继续面试", "结束面试"])

    answered = False
    skip = not evidence and text in {"跳过", "换一题", "下一题", "跳过本题"}
    if ctx["stage"] == "start":
        session = sessions.create_session(
            sessions.SessionCreate(
                module=MODULES[ctx["kind"]],
                mode=ctx["mode"],
                project_id=ctx.get("project_id"),
            ),
            user,
        )
        ctx.update(session_id=session["public_id"], stage="next")
    if ctx["stage"] == "answer":
        _save_answer(ctx, text, user, skip, evidence)
        answered = not skip
        ctx.update(stage="next", skipped=skip)
    sid = ctx["session_id"]
    try:
        step = await interview.next_step(
            sid,
            interview.NextForm(skip=ctx.get("skipped", False), focus=ctx["focus"]),
            user,
        )
    except (ExternalServiceError, Conflict) as err:
        return _interrupted(ctx, answered, err.detail)
    except Exception:
        # 作答事务已提交，失败时只重试出题，不能要求学生再次提交。
        logging.getLogger(__name__).exception("生成面试下一问失败")
        return _interrupted(ctx, answered)

    extra = dict(answered=answered)
    if step["action"] == "end":
        return _finish(ctx, user, step.get("reason") or "本场练习已完成", **extra)
    ctx.update(
        stage="answer", question=step["question"], question_id=step["question_id"]
    )
    direction = "科研经历" if ctx["kind"] == "科研" else MODULES[ctx["kind"]]
    label = " · 追问" if step["action"] == "followup" else ""
    return chat.reply(
        step["question"],
        ctx,
        heading=f"{direction} · {ctx['mode']}{label}",
        actions=["跳过本题", "结束面试"],
        **extra,
    )


async def research_report(user):
    with db.connect() as con:
        row = con.execute(
            "SELECT public_id,report_json FROM sessions WHERE user_id=? AND module='科研项目' "
            "AND status='completed' AND EXISTS (SELECT 1 FROM session_turns WHERE session_id=sessions.id "
            "AND answer_status='answered') ORDER BY completed_at DESC LIMIT 1",
            (user["id"],),
        ).fetchone()
    if not row:
        return chat.reply("请先完成一次科研项目面试，至少回答一道题。", train=True)
    if row["report_json"]:
        report = json.loads(row["report_json"])
    else:
        try:
            report = await growth.generate_report(row["public_id"], user)
        except ExternalServiceError:
            return chat.reply(
                "\u9762\u8bd5\u62a5\u544a\u6682\u672a\u751f\u6210\u3002\u8bf7\u5148\u5728\u6a21\u578b\u8bbe\u7f6e\u4e2d\u914d\u7f6e\u6587\u672c\u6a21\u578b\uff0c\u518d\u56de\u5230\u6210\u957f\u4e2d\u5fc3\u70b9\u51fb\u751f\u6210\u62a5\u544a\u3002",
                heading="\u9762\u8bd5\u62a5\u544a \u00b7 \u7b49\u5f85\u6a21\u578b",
                train=True,
            )
    score = report["score"] if report["score"] is not None else "待评估"
    lines = [f"综合得分：{score}　覆盖率：{report['coverage']:.0%}"]
    if report["history"].get("next_step"):
        lines.append("下一步：" + report["history"]["next_step"])
    for item in report["weaknesses"]:
        lines.append(f"{item['category']} · {item['reason']}\n建议：{item['task']}")
    return chat.reply(
        "\n\n".join(lines),
        heading="最近一次科研面试报告",
        answer_mode="model",
        train=True,
    )
