"""Manual intake only. A source URL is a citation, never a download instruction."""

import re
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.table import Table
from pptx import Presentation
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator
from pypdf import PdfReader

Kind = Literal["policy", "mentor_paper"]
Audience = Literal["通用", "硕士", "直博"]
MAX_BYTES = 8 * 1024 * 1024
MAX_CHARS = 120_000


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_max_length=300)


class Scope(Strict):
    school: str = Field(min_length=1)
    college: str = Field(min_length=1)
    admission_year: int = Field(ge=2000, le=2100)
    channel: str = "推免接收"
    stage: str = Field(min_length=1)
    major: str | None = None
    special_program: str | None = None


class Metadata(Strict):
    kind: Kind
    filename: str = Field(min_length=1)
    url: HttpUrl
    published_at: date | None = None
    scope: Scope | None = None
    mentor_id: str | None = None
    author: str | None = None
    profile_url: HttpUrl | None = None

    @model_validator(mode="after")
    def require_context(self):
        if self.kind == "policy" and not self.scope:
            raise ValueError("政策需有学校、学院、入学年度和阶段")
        if self.kind == "mentor_paper" and not (
            self.mentor_id and self.author and self.profile_url
        ):
            raise ValueError("论文需填作者、导师编号和已核实的主页")
        for link in (self.url, self.profile_url):
            if link and (link.username or link.password):
                raise ValueError("来源链接不能包含登录凭据")
        return self


class Annotation(Strict):
    index: int = Field(ge=0)
    topic: str = Field(min_length=1, max_length=70)
    value: str = Field(min_length=1)
    state: Literal["必做", "免交", "待确认", "参考"] = "参考"
    audience: Audience = "通用"


class Review(Strict):
    items: list[Annotation] = Field(min_length=1, max_length=500)


class Filters(Strict):
    school: str | None = None
    college: str | None = None
    admission_year: int | None = None
    channel: str | None = None
    stage: str | None = None
    major: str | None = None
    special_program: str | None = None
    degree_track: Audience | None = None
    mentor_id: str | None = None
    as_of: date | None = None


class Search(Strict):
    project_id: str | None = None
    query: str = ""
    kinds: list[Kind] = Field(default_factory=lambda: ["policy", "mentor_paper"], min_length=1)
    version: int | None = Field(None, ge=1)
    limit: int = Field(10, ge=1, le=100)
    filters: Filters = Field(default_factory=Filters)


class Resolve(Strict):
    source_ids: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1, max_length=100)


def _blocks(name: str, data: bytes):
    suffix = Path(name).suffix.lower()
    if suffix == ".txt":
        yield "文本", data.decode("utf-8-sig")
    elif suffix == ".pdf":
        pdf = PdfReader(BytesIO(data))
        if pdf.is_encrypted or len(pdf.pages) > 100:
            raise ValueError("请上传未加密、100 页以内的文字 PDF")
        for i, page in enumerate(pdf.pages, 1):
            raw = page.extract_text() or ""
            if not raw.strip():
                raise ValueError(f"第 {i} 页没有可提取的文字，请人工核对或粘贴文本")
            yield f"PDF 第 {i} 页", raw
    elif suffix == ".docx":
        with ZipFile(BytesIO(data)) as z:
            if (
                len(z.infolist()) > 1500
                or sum(x.file_size for x in z.infolist()) > 32 * 1024 * 1024
            ):
                raise ValueError("文档解压后过大，请拆分后导入")
        for i, part in enumerate(Document(BytesIO(data)).iter_inner_content(), 1):
            if isinstance(part, Table):
                for j, row in enumerate(part.rows, 1):
                    yield f"DOCX 块 {i} 表格行 {j}", " | ".join(c.text for c in row.cells)
            else:
                yield f"DOCX 段落 {i}", part.text
    elif suffix == ".pptx":
        prs = Presentation(BytesIO(data))
        if len(prs.slides) > 200:
            raise ValueError("PPTX 页数过多，请拆分后导入")
        for i, slide in enumerate(prs.slides, 1):
            parts = []
            if slide.shapes.title and slide.shapes.title.text.strip():
                parts.append(slide.shapes.title.text.strip())
            for shape in slide.shapes:
                if shape.has_table:
                    for row in shape.table.rows:
                        parts.append(" | ".join(c.text for c in row.cells))
                elif shape.has_text_frame and shape != slide.shapes.title:
                    text = shape.text_frame.text.strip()
                    if text:
                        parts.append(text)
            if slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame.text.strip()
                if notes:
                    parts.append("备注：" + notes)
            raw = "\n".join(parts).strip()
            if raw:
                yield f"PPTX 第 {i} 页", raw
    else:
        raise ValueError("仅接受文字 PDF、DOCX、PPTX、UTF-8 TXT 或直接粘贴文本")


def parse(name: str, data: bytes) -> list[dict]:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("请提供 1 字节至 8 MB 的材料")
    result, size = [], 0
    try:
        for location, raw in _blocks(name, data):
            size += len(raw)
            if size > MAX_CHARS or "\x00" in raw:
                raise ValueError("含不可用字符或超过 12 万字，请核对并拆分")
            raw = raw.replace("\r\n", "\n").replace("\r", "\n")
            # Avoid treating every line break in a typeset PDF as a new paragraph.
            split = r"\n\s*\n|(?<=[。；？！])\n" if location.startswith("PDF") else r"\n+"
            number = 0
            for paragraph in re.split(split, raw):
                paragraph = paragraph.strip()
                if not paragraph:
                    continue
                if len(paragraph) > 5000:
                    raise ValueError(f"{location} 有超长段落，请分段后粘贴，以免截断条件")
                number += 1
                result.append({"locator": f"{location} · 片段 {number}", "text": paragraph})
                if len(result) > 500:
                    raise ValueError("超过 500 个片段，请拆分材料")
    except (UnicodeError, BadZipFile) as err:
        raise ValueError("请核对文件格式或 UTF-8 编码") from err
    except ValueError:
        raise
    except Exception as err:
        raise ValueError("文件解析失败，请核对文件或粘贴原文") from err
    if not result:
        raise ValueError("未找到可核对的文字，请先转成文本")
    return result


def make_sources(row: dict) -> list[dict]:
    sources = []
    for item in row["reviews"]:
        pos = item["index"]
        src = {
            **row["meta"],
            **row["blocks"][pos],
            "document_id": row["doc"],
            "version": row["version"],
            "source_id": row["blocks"][pos].get("source_id") or f"{row['id']}:{pos}",
            "project_id": None,
            "annotation": item,
        }
        if item["audience"] != "通用" and src.get("scope"):
            src["scope"] = {**src["scope"], "degree_track": item["audience"]}
        sources.append(src)
    return sources


def search_sources(rows: list[dict], request: Search) -> list[dict]:
    filters = request.filters.model_dump(mode="json", exclude_none=True)
    as_of = filters.pop("as_of", None)
    mentor = filters.pop("mentor_id", None)
    # Select the applicable edition BEFORE looking for keywords, never revive a removed clause.
    latest = {}
    for row in rows:
        meta = row["meta"]
        published = meta.get("published_at")
        if meta["kind"] not in request.kinds or (as_of and (not published or published > as_of)):
            continue
        if request.version and request.version != row["version"]:
            continue
        if row["doc"] not in latest or row["version"] > latest[row["doc"]]["version"]:
            latest[row["doc"]] = row
    words = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", request.query.lower())
    tokens = {
        t
        for w in words
        for t in ([w] if w.isascii() or len(w) < 3 else [w[j : j + 2] for j in range(len(w) - 1)])
    }
    matches = []
    for row in latest.values():
        for source in make_sources(row):
            if source["kind"] == "mentor_paper":
                if mentor and source.get("mentor_id") != mentor:
                    continue
            else:
                scope = source["scope"]
                if any(scope.get(k) not in (None, "", value) for k, value in filters.items()):
                    continue
            note = source["annotation"]
            text = " ".join(
                [
                    source["filename"],
                    source["text"],
                    note["topic"],
                    note["value"],
                    source.get("author") or "",
                ]
            ).lower()
            score = sum(t in text for t in tokens) + 5 * bool(
                request.query and request.query.lower() in text
            )
            if score or not request.query:
                matches.append((score, source))
    matches.sort(key=lambda x: (-x[0], x[1]["source_id"]))
    return [source for _, source in matches[: request.limit]]
