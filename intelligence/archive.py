"""Personal snapshots of grounded answers, separate from the reviewed source library."""

import json
import re
from hashlib import sha256

TOPICS = {
    "政策": "招生政策",
    "时间": "报名时间",
    "条件": "申请条件",
    "材料": "申请材料",
    "清单": "材料清单",
    "英语": "英语要求",
    "推荐信": "推荐信",
    "复试": "考核方式",
    "论文": "导师论文",
}


def initialize(con):
    # The column and the backfill commit together. Never re-import a snapshot the
    # student deliberately removed, even if its original chat still exists.
    con.execute("BEGIN IMMEDIATE")
    con.execute("""
        CREATE TABLE IF NOT EXISTS intel_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL REFERENCES users(id),
            fingerprint TEXT NOT NULL,
            message TEXT NOT NULL, reply TEXT NOT NULL, created TEXT NOT NULL,
            favorite INTEGER NOT NULL DEFAULT 0 CHECK(favorite IN (0,1)),
            UNIQUE(user_id, fingerprint)
        )
    """)
    if any(c["name"] == "intel_id" for c in con.execute("PRAGMA table_info(turns)")):
        return
    con.execute(
        "ALTER TABLE turns ADD COLUMN intel_id INTEGER REFERENCES intel_items(id) ON DELETE SET NULL"
    )
    con.execute("CREATE INDEX turns_by_intel ON turns(intel_id)")
    history = con.execute("""
        SELECT t.id, t.message, t.reply, t.created, COALESCE(c.user_id, 'local') AS user_id
        FROM turns t
        JOIN chats c ON c.id=t.chat_id WHERE c.center='intel' ORDER BY t.id
    """)
    for turn in history:
        try:
            reply = json.loads(turn["reply"])
        except json.JSONDecodeError:
            continue
        item_id, _ = save(con, turn["message"], reply, turn["created"], turn["user_id"])
        if item_id is not None:
            con.execute("UPDATE turns SET intel_id=? WHERE id=?", (item_id, turn["id"]))


def grounded(source):
    return (
        source.get("origin") in ("official", "local")
        and str(source.get("url")).startswith(("https://", "http://"))
        and any(
            isinstance(p, dict) and isinstance(p.get("text"), str) and p["text"].strip()
            for p in source["passages"]
        )
    )


def save(con, message, reply, created, user_id):
    """Keep the entire ordered result set: [n] indexes include empty matches."""
    if not isinstance(reply, dict) or not isinstance(reply.get("context"), dict):
        return None, False
    sources = reply.get("results")
    answer = reply.get("answer")
    if (
        not isinstance(answer, str)
        or not answer.strip()
        or not isinstance(sources, list)
        or not all(
            isinstance(s, dict) and isinstance(s.get("passages"), list) for s in sources
        )
        or not any(grounded(s) for s in sources)
    ):
        return None, False

    # Repeated identical results share a bookmark. A changed answer or passage
    # is a separate snapshot, never a replacement for a saved conclusion.
    # 指纹唯一性按用户隔离：不同用户的相同问答各自归档，互不可见。
    content = json.dumps(
        [message, reply["context"], answer, sources], ensure_ascii=False, sort_keys=True
    )
    fingerprint = sha256(content.encode()).hexdigest()
    row = con.execute(
        """INSERT INTO intel_items(user_id, fingerprint, message, reply, created) VALUES (?,?,?,?,?)
           ON CONFLICT(user_id, fingerprint) DO UPDATE SET created=excluded.created, reply=excluded.reply
           RETURNING id, favorite""",
        (user_id, fingerprint, message, json.dumps(reply, ensure_ascii=False), created),
    ).fetchone()
    return row["id"], bool(row["favorite"])


def summary(row, reply):
    ctx = reply["context"]
    sources = [s for s in reply["results"] if grounded(s)]
    topic = ctx.get("topic", "政策")
    paper = topic == "论文"
    # A paper search can inherit policy context from an earlier turn. That does
    # not establish the author's affiliation, stage or admission year.
    scope = {} if paper else ctx
    return {
        "id": row["id"],
        "created": row["created"],
        "favorite": bool(row["favorite"]),
        "message": row["message"],
        "topic": topic,
        "category": TOPICS.get(topic, topic),
        "school": scope.get("school", ""),
        "college": scope.get("college", ""),
        "years": scope.get("years", []),
        "stage": scope.get("stage", ""),
        "degree": scope.get("degree", ""),
        "special": bool(scope.get("special")),
        "preview": (sources[0]["title"] if paper else reply["answer"])[:180],
        "evidence_count": len(sources),
        "official": any(s["origin"] == "official" for s in sources),
    }


def searchable(item, reply):
    values = [
        item["message"],
        item["category"],
        item["topic"],
        item["school"],
        item["college"],
        item["stage"],
        item["degree"],
        reply.get("heading"),
        reply["answer"],
    ]
    values.extend(str(year) for year in item["years"])
    for source in reply["results"]:
        values.extend(
            source.get(k)
            for k in ("title", "author", "mentor_id", "note", "scope", "topic", "url")
        )
        for passage in source["passages"]:
            values.extend((passage.get("locator"), passage.get("text")))
    return "\n".join(filter(None, values)).casefold()


def listing(con, query, user_id=None):
    normalize = lambda text: re.sub(r"[\s\W_]+", "", text.casefold())
    words = [normalize(word) for word in query.split() if normalize(word)]
    items = []
    if user_id is not None:
        rows = con.execute(
            "SELECT * FROM intel_items WHERE user_id=? ORDER BY created DESC, id DESC",
            (user_id,),
        )
    else:
        rows = con.execute("SELECT * FROM intel_items ORDER BY created DESC, id DESC")
    for row in rows:
        reply = json.loads(row["reply"])
        item = summary(row, reply)
        if words:
            text = normalize(searchable(item, reply))
            if not all(word in text for word in words):
                continue
        items.append(item)
    return items
