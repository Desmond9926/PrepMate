"""统一压力事件调度服务（四个面试模块共用）。

规则（任务书 6.2，与现有配置一致）：
- 后端随机调度，模型不得自行决定是否触发事件；
- 概率 PRESSURE_EVENT_PROBABILITY，事件类型仅 interrupt（随机中途打断）/ silence（随机短暂停顿或沉默）；
- 连续抑制：上一轮已触发事件时本轮不触发（随机事件不得连续频繁出现）；
- 每道主问题（以追问链 chain_id 为单位）事件次数上限 PRESSURE_EVENTS_PER_QUESTION_MAX；
- 切换新考点（新链）后事件计数独立；
- 状态持久化在 sessions.pressure_events_json，多轮追问正确传递，
  不同 Session/用户/主问题之间相互隔离。
注意：本服务仅调度"模拟打断/停顿"的提示事件，不是真实语音打断。
"""

import json
import random

import app_config


def _state(con, session) -> dict:
    if session["pressure_events_json"]:
        try:
            return json.loads(session["pressure_events_json"])
        except json.JSONDecodeError:
            pass
    return {"last_event_on_prev": False, "per_chain": {}}


def _save(con, session, state):
    save = getattr(con, "defer", con.execute)
    save(
        "UPDATE sessions SET pressure_events_json=? WHERE id=?",
        (json.dumps(state, ensure_ascii=False), session["id"]),
    )


def roll_pressure_event(con, session, chain_id):
    """按配置掷骰并更新持久状态；返回事件类型（interrupt/silence）或 None。"""
    state = _state(con, session)
    per_chain = state.get("per_chain", {})
    used = per_chain.get(chain_id, 0)
    if state.get("last_event_on_prev") or used >= app_config.PRESSURE_EVENTS_PER_QUESTION_MAX:
        event = None
    elif random.random() < app_config.PRESSURE_EVENT_PROBABILITY:
        event = random.choice(["interrupt", "silence"])
        per_chain[chain_id] = used + 1
    else:
        event = None
    state["last_event_on_prev"] = event is not None
    state["per_chain"] = per_chain
    _save(con, session, state)
    return event


def event_notice(event):
    """随用户消息传入 Prompt 的压力事件说明（仅事件触发时附加，null 时不附加）。

    interrupt=随机中途打断（可重述或收紧问题）；silence=随机短暂停顿或沉默。
    语义与任务书 6.2 一致，不新增事件类型。
    """
    if not event:
        return ""
    return (
        f"\n本轮由后端随机调度触发压力事件「{event}」。"
        "interrupt 表示随机中途打断（可重述问题或收紧问题），"
        "silence 表示随机短暂停顿或沉默。此事件由后端决定，"
        "未触发时不得自行虚构打断或沉默。"
    )
