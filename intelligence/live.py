"""On-demand discovery. Only directory URLs, never cached admission answers."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader

import search_config

# Each URL is an index. Article titles, dates, links and evidence come from a fresh request.
INDEXES = {
    "南京大学": ["https://yzb.nju.edu.cn/xlyxx/list.htm"],
    "南京大学人工智能学院": ["https://ai.nju.edu.cn/yjszs/list.htm"],
    "南京大学计算机学院": ["https://cs.nju.edu.cn/1702/list.htm"],
    "北京大学": ["https://admission.pku.edu.cn/zsxx/sszs/tjms/index.htm"],
    "清华大学": ["https://yz.tsinghua.edu.cn/zsxx/sszs/tjms.htm"],
    "复旦大学": [
        "https://gsao.fudan.edu.cn/15029/list.htm",
        "https://gsao.fudan.edu.cn/15028/list.htm",
    ],
    "上海交通大学": ["https://yzb.sjtu.edu.cn/zsjz/sszs?c=219"],
    "中国科学技术大学": ["https://yz.ustc.edu.cn/column/182"],
    "中山大学": ["https://graduate.sysu.edu.cn/zsw/postgraduate"],
    "中山大学计算机学院": ["https://cse.sysu.edu.cn/admission/master"],
}
ALIASES = {
    "南大": "南京大学",
    "NJU": "南京大学",
    "北大": "北京大学",
    "PKU": "北京大学",
    "清华": "清华大学",
    "THU": "清华大学",
    "中科大": "中国科学技术大学",
    "中国科大": "中国科学技术大学",
    "复旦": "复旦大学",
    "上交大": "上海交通大学",
    "上海交大": "上海交通大学",
    "浙大": "浙江大学",
    "人大": "中国人民大学",
    "北航": "北京航空航天大学",
    "哈工大": "哈尔滨工业大学",
    "西交大": "西安交通大学",
    "武大": "武汉大学",
    "华科": "华中科技大学",
    "北邮": "北京邮电大学",
    "中大": "中山大学",
    "东南": "东南大学",
}
TERMS = {
    "推荐信": ["专家推荐信", "推荐信", "推荐书", "专家推荐函"],
    "材料": [
        "申请材料",
        "提交材料",
        "材料清单",
        "申请表",
        "成绩单",
        "推荐信",
        "提交",
        "材料",
    ],
    "时间": [
        "截止",
        "关闭",
        "报名时间",
        "报名日期",
        "开放",
        "起止",
        "时间安排",
        "注册时间",
        "具体时间",
    ],
    "条件": [
        "申请条件",
        "申请资格",
        "申请者",
        "申请人",
        "基本条件",
        "推免资格",
        "成绩",
    ],
    "英语": ["英语", "外语", "外国语", "六级", "四级", "CET"],
    "复试": ["复试", "机试", "面试", "考核", "笔试"],
    "清单": [
        "申请材料",
        "申请表",
        "成绩单",
        "推荐信",
        "报名时间",
        "截止",
        "提交",
        "材料",
    ],
    "政策": [
        "申请条件",
        "申请资格",
        "报名时间",
        "申请材料",
        "申请人须",
        "报名",
        "复试",
        "接收条件",
        "申请者",
    ],
}


def compact(s: str) -> str:
    return re.sub(r"\s+", "", s)


def yr(title):
    m = re.search(r"(20\d{2})\s*[级年]", title)
    if not m:
        m = re.search(r"(20\d{2})", title)
    return int(m[1]) if m else None


def allowed(url: str) -> bool:
    try:
        u = urlsplit(url)
        return bool(
            u.scheme == "https"
            and not u.username
            and not u.password
            and u.port in (None, 443)
            and len(url) < 1500
            and re.fullmatch(r"(?:[a-z0-9-]+\.)+edu\.cn", u.hostname or "")
            and not re.search(r"[\\\x00-\x20]", url)
        )
    except ValueError:
        return False


def root_domain(url):
    return ".".join((urlsplit(url).hostname or "").split(".")[-3:])


def same_site(url, base):
    return allowed(url) and root_domain(url) == root_domain(base)


async def public_host(url):
    # Only public education hosts, including every redirect hop. Never follow user-supplied URLs.
    host = urlsplit(url).hostname
    addrs = await asyncio.get_running_loop().getaddrinfo(
        host, 443, type=socket.SOCK_STREAM
    )
    return bool(addrs) and all(ipaddress.ip_address(a[4][0]).is_global for a in addrs)


@dataclass
class Page:
    url: str
    raw: bytes


async def fetch(client, url, base):
    try:
        return await _fetch(client, url, base)
    except (httpx.ConnectTimeout, httpx.ConnectError):
        # Retry a transient connection failure once, within the overall search timeout.
        return await _fetch(client, url, base)


async def _fetch(client, url, base):
    for _ in range(3):
        if not same_site(url, base) or not await public_host(url):
            return None
        async with client.stream("GET", url, follow_redirects=False) as r:
            if r.is_redirect:
                url = urljoin(url, r.headers.get("location", ""))
                continue
            if r.status_code != 200:
                return None
            data = bytearray()
            async for chunk in r.aiter_bytes(65536):
                if len(data) + len(chunk) > 6_000_000:
                    return None
                data.extend(chunk)
            return Page(str(r.url), bytes(data))
    return None


def html(raw: bytes):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        text = raw.decode("gb18030", errors="replace")
    return BeautifulSoup(text, "html.parser")


def entries(page: Page):
    for tag in html(page.raw).select("a[href], .line-box-new[onclick]"):
        link = tag.get("href", "").strip()
        # Some school directories use a fixed window.open pattern instead of an anchor.
        # Read only the literal path; never evaluate code from a page.
        if not link:
            target = re.match(
                r"window\.open\(['\"](/article/[^'\"]+)['\"]", tag.get("onclick", "")
            )
            if not target:
                continue
            link = target[1]
        caption = tag.select_one("span.text,span.txt") or tag
        name = (caption.get("title") or caption.get_text(" ", strip=True)).strip()
        name = re.sub(r"\s+", " ", name)
        name = re.sub(
            r"^(?:20\d{2}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}\s+20\d\d\.\d\d)\s*", "", name
        )
        name = re.sub(
            r"\s*(?:20\d{2}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}\.\d{1,2}/20\d\d)$", "", name
        )
        link = urljoin(page.url, link).split("#")[0]
        if name and same_site(link, page.url):
            yield name, link


def rank_title(title, ctx):
    t = compact(title)
    if (
        len(t) < 9
        or not yr(t)
        or re.search(
            "名单|公示|成绩查询|拟录取|调剂|不含推免|不含推荐免试|统考|推免生推荐办法|工作布置|专业目录|说明会|推荐资格",
            t,
        )
    ):
        return -1
    if not re.search(
        "推荐免试|推免|免试攻读|保研|免试研究生|免试直硕|免试直博|夏令营", t
    ):
        return -1
    if ctx["years"] and yr(t) not in ctx["years"]:
        return -1
    if (
        ctx["college"]
        and ctx["college"] not in t
        and ctx["school"] + ctx["college"] not in INDEXES
    ):
        return -1
    if ("专项" in t) != bool(ctx.get("special")):
        return -1
    if "夏令营" in t and ctx.get("stage") != "夏令营":
        return -1
    if (
        ctx.get("degree") == "硕士"
        and "直博" in t
        and not re.search("硕士|直硕|研究生|含直博", t)
    ):
        return -1
    if ctx.get("stage") == "预报名" and not re.search("预报名|预推免", t):
        return -1
    if ctx.get("stage") == "接收细则" and not re.search("办法|细则|章程", t):
        return -1
    if ctx.get("stage") == "夏令营" and "夏令营" not in t:
        return -1
    is_time = ctx["topic"] == "时间"
    rank = 3 if "研究生" in t else 0
    rank += 7 if re.search("细则|办法|章程", t) else 0
    rank += (12 if is_time else 1) if re.search("报名|时间", t) else 0
    rank += 5 if ctx["college"] and ctx["college"] in t else 0
    if re.search("复审|履行正式", t):
        rank -= 2
    return rank


async def directory(client, url, ctx):
    output = []
    for _ in range(2):
        page = await fetch(client, url, url)
        if not page:
            if not output:
                raise OSError("directory unavailable")
            break
        links = list(entries(page))
        output.extend((n, u) for n, u in links if rank_title(n, ctx) >= 0)
        if not ctx["years"] or all(
            any(yr(n) == y for n, u in output) for y in ctx["years"]
        ):
            break
        nxt = next(
            (u for n, u in links if re.search(r"下一页|下页|next", n, re.IGNORECASE)),
            None,
        )
        if not nxt or nxt == url:
            break
        url = nxt
    return output


async def discovery(client, ctx, year):
    # Only a narrow institutional query leaves this machine: never raw chat, answers or uploaded text.
    if not all(
        re.fullmatch(r"[\u4e00-\u9fffA-Za-z]{0,30}", ctx[k])
        for k in ("school", "college")
    ):
        return []
    terms = " ".join(
        filter(
            None,
            [
                ctx["school"],
                ctx["college"],
                str(year) if year else "",
                "夏令营" if ctx.get("stage") == "夏令营" else "接收推荐免试研究生",
                ctx.get("stage"),
                "专项" if ctx.get("special") else "",
            ],
        )
    )
    key, source = search_config.current()
    if source == "invalid":
        raise OSError("search configuration unavailable")
    if key:
        r = await client.post(
            "https://api.tavily.com/search",
            headers={"Authorization": "Bearer " + key},
            json={
                "query": terms + " site:edu.cn",
                "max_results": 8,
                "search_depth": "basic",
                "include_answer": False,
            },
        )
        r.raise_for_status()
        candidates = [
            (i.get("title", ""), i.get("url", "")) for i in r.json().get("results", [])
        ]
    else:
        r = await client.get(
            "https://www.bing.com/search",
            params={"format": "rss", "q": terms + " site:edu.cn"},
        )
        r.raise_for_status()
        if len(r.content) > 500_000 or b"<!DOCTYPE" in r.content.upper():
            raise ValueError("RSS unavailable")
        tree = ET.fromstring(r.content)
        candidates = [
            (i.findtext("title") or "", i.findtext("link") or "")
            for i in tree.findall(".//item")
        ]
    domain = INDEXES.get(ctx["school"], [])
    return [
        (t, u)
        for t, u in candidates
        if allowed(u)
        and ctx["school"] in compact(t)
        and (not ctx["college"] or ctx["college"] in compact(t))
        and (not domain or same_site(u, domain[0]))
        and rank_title(t, ctx) >= 0
        and (not year or yr(t) == year)
    ]


def pdf_blocks(raw):
    doc = PdfReader(BytesIO(raw))
    if doc.is_encrypted:
        return []
    return [
        (f"PDF 第 {i + 1} 页", (doc.pages[i].extract_text() or "")[:20000])
        for i in range(min(len(doc.pages), 8))
    ]


def excerpt(blocks, ctx):
    topic, degree = ctx["topic"], ctx["degree"]
    terms = TERMS[topic]
    pool = []
    tail = ""
    for label, text in blocks:
        text = compact(text)
        prefix = ""
        if label.startswith("PDF"):
            # A condition such as “申请直博者” may be stranded on the preceding page.
            prefix = tail
            text = prefix + text
            last = re.split(r"[。；！？]", text)[-1]
            tail = last[-100:] if len(last) < 100 else ""
        for part in re.finditer(r"[^。；！？]+[。；！？]?", text):
            sentence = part[0]
            hits = [k for k in terms if k.lower() in sentence.lower()]
            if not hits or len(sentence) < 7:
                continue
            if re.search(
                "浏览次数|点击次数|首页招生|打印本页|当前位置|上一篇|下一篇", sentence
            ):
                continue
            if (
                degree == "硕士"
                and re.search("直博|申请博士", sentence)
                and not re.search("硕士|直硕", sentence)
            ):
                continue
            if (
                degree == "直博"
                and re.search("申请硕士|申请直硕|硕士申请人", sentence)
                and not re.search("直博|博士", sentence)
            ):
                continue
            if topic == "推荐信" and not any(
                x in sentence for x in ("推荐信", "推荐书", "推荐函")
            ):
                continue
            hit = hits[0]
            pos = sentence.lower().find(hit.lower())
            start = max(0, pos - 105)
            stop = start + 228
            value = (
                ("…" if start else "")
                + sentence[start:stop]
                + ("…" if len(sentence) > stop else "")
            )
            score = 15 - terms.index(hit)
            if degree and degree in value:
                score += 7
            if topic == "时间":
                if re.search(r"\d+月\d+日|\d+[:：]\d+|\d+时", value):
                    score += 14
                if "关闭" in value:
                    score += 7
                if "报名" in value:
                    score += 4
            if topic in ("材料", "清单") and re.search(
                "须提交|须在|须上传|申请表|成绩单|推荐信|身份证", value
            ):
                score += 7
            if topic == "推荐信" and re.search(
                "申请|须|应当|无需|不用|免交|提交", value
            ):
                score += 6
            if re.search("附件[0-9]+[：:]|取消|虚假", value):
                score -= 8
            if (
                label.startswith("PDF")
                and not sentence.endswith(tuple("。；！？"))
                and part.end() == len(text)
            ):
                # Prefer the continued clause on the next page to an incomplete quotation.
                value += "…"
                score -= 5
            locator = label + "（接上页）" if part.start() < len(prefix) else label
            pool.append((score, locator, value))
    pool.sort(key=lambda p: -p[0])
    chosen = []
    limit = 3 if topic in ("清单", "材料", "政策") else 1
    if topic == "推荐信" and not degree:
        limit = 2
    for _, label, s in pool:
        if any(s.strip("…") in value or value.strip("…") in s for _, value in chosen):
            continue
        chosen.append((label, s))
        if len(chosen) >= limit:
            break
    return chosen


async def article(client, title, url, ctx):
    page = await fetch(client, url, url)
    if not page:
        return None
    blocks = []
    pdf_url = None
    if page.raw.startswith(b"%PDF"):
        pdf_url = page.url
        blocks = await asyncio.to_thread(pdf_blocks, page.raw)
    else:
        soup = html(page.raw)
        for x in soup.select("nav,footer,script,style,header,noscript"):
            x.decompose()
        sections = soup.select(
            ".wp_articlecontent, #vsb_content, .article-content, .mce-content-body, .field-body, .txt-new-txt-aa"
        )
        main = (
            max(sections, key=lambda el: len(el.get_text(strip=True)))
            if sections
            else (soup.select_one(".article, article, .content, main") or soup)
        )
        raw = main.get_text(" ", strip=True)
        if len(raw) > 60:
            blocks = [("通知正文", raw[:45000])]
        pdf = main.select_one(
            '[pdfsrc],iframe[src$=".pdf"],embed[src$=".pdf"],a[href$=".pdf"]'
        )
        if pdf and (pdf.has_attr("pdfsrc") or not blocks or len(raw) < 450):
            target = urljoin(
                page.url, pdf.get("pdfsrc") or pdf.get("src") or pdf.get("href")
            )
            if same_site(target, page.url):
                try:
                    attached = await fetch(client, target, page.url)
                except (httpx.RequestError, OSError):
                    if not blocks:
                        raise
                    attached = None
                if attached and attached.raw.startswith(b"%PDF"):
                    pdf_url = attached.url
                    blocks = await asyncio.to_thread(pdf_blocks, attached.raw) + blocks
    # Discovery can return a school name mentioned on an unrelated page. Verify
    # the destination, not just the snippet delivered by a search provider.
    if ctx["school"] + ctx["college"] not in INDEXES:
        content = compact("".join(text for _, text in blocks))
        if not page.raw.startswith(b"%PDF"):
            content += compact(soup.get_text(" ", strip=True))
        if not (
            ctx["school"] in content
            and ctx["college"] in content
            and str(yr(title)) in content
        ):
            return None
    parts = excerpt(blocks, ctx)
    return {
        "origin": "official",
        "title": title,
        "year": yr(title),
        "url": page.url,
        "pdf_url": pdf_url,
        "passages": [{"locator": label, "text": s} for label, s in parts],
    }


async def collect(*tasks):
    results = await asyncio.gather(*tasks, return_exceptions=True)
    return [x for x in results if not isinstance(x, BaseException) and x is not None]


async def online(ctx):
    portals = INDEXES.get(ctx["school"] + ctx["college"], [])
    async with httpx.AsyncClient(
        timeout=4.5,
        headers={
            "User-Agent": "PrepMate/0.2 (student research; on-demand admission lookup)"
        },
    ) as client:
        batches = await collect(*(directory(client, url, ctx) for url in portals))
        links = [p for batch in batches for p in batch]
        missing = [
            y for y in ctx["years"] if not any(yr(title) == y for title, _ in links)
        ]
        if not links or missing:
            discovery_batches = await collect(
                *(discovery(client, ctx, y) for y in (missing or [None]))
            )
            links.extend(p for batch in discovery_batches for p in batch)
            if not links and not discovery_batches:
                return [], "unavailable"
        links.sort(key=lambda p: (yr(p[0]), rank_title(p[0], ctx)), reverse=True)
        picked = []
        seen = set()
        for year in ctx["years"] or ([yr(links[0][0])] if links else []):
            n = 0
            for title, url in links:
                if yr(title) != year or url in seen:
                    continue
                picked.append((title, url))
                seen.add(url)
                n += 1
                if n == 2:
                    break
        results = await collect(*(article(client, t, u, ctx) for t, u in picked))
        if picked and not results:
            return [], "unavailable"
        results.sort(key=lambda x: not bool(x["passages"]))
        return results, "ok" if results else "empty"
