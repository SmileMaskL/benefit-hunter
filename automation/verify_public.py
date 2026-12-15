"""Validate the day's Pages files and, by default, GET their public copies.

Install as automation/verify_public.py. No script is executed, no recipient is
contacted, and no link read from a document is used as a network destination.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urljoin
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from xml.etree import ElementTree as ET


DOCS = Path(__file__).resolve().parent.parent / "docs"
BASE = "https://smilemaskl.github.io/benefit-hunter/"
KST = timezone(timedelta(hours=9))
MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = 6


class VerificationError(Exception):
    """Only fixed diagnostic text and locally generated path names go to Actions."""


def _require(ok, message):
    if not ok:
        raise VerificationError(message)


def today():
    return datetime.now(KST).date()


def _paths(day):
    archive = f"archive/{day.isoformat()}.html"
    return {"index.html": BASE, archive: BASE + archive,
            **{name: BASE + name for name in ("daily.json", "daily.xml", "daily-alert.js", "benefit-hunter.opml")}}


def _clean(text):
    return " ".join(text.split()) if isinstance(text, str) else ""


def _read(docs, name):
    try:
        path = docs / name
        _require(path.is_file() and path.resolve() == Path(os.path.abspath(path)), f"{name} 일반 파일 누락")
        with path.open("rb") as fp:
            return fp.read(MAX_BYTES + 1)
    except OSError:
        raise VerificationError(f"{name} 로컬 파일 읽기 실패") from None


class _Page(HTMLParser):
    """Look at markup and visible labels, not raw HTML or embedded structured data."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.scripts = []
        self.base = ""
        self.capture = {}
        self.labels = {"hero-kicker": [], "tagline": []}

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "base" and not self.base:
            self.base = attr.get("href") or ""
        if tag == "link":
            self.links.append(((attr.get("rel") or "").lower().split(), attr.get("href") or ""))
        if tag == "script" and attr.get("src"):
            self.scripts.append(attr["src"])
        for key in (attr.get("class") or "").split():
            if key in self.labels:
                self.capture[key] = tag

    def handle_data(self, data):
        for key in self.capture:
            self.labels[key].append(data)

    def handle_endtag(self, tag):
        self.capture = {k: v for k, v in self.capture.items() if v != tag}


def _check_page(text, name, url, stamp, count):
    page = _Page()
    page.feed(text)
    page.close()
    base = urljoin(url, page.base)
    canonical = {urljoin(base, href.strip()) for rel, href in page.links if "canonical" in rel and href}
    _require(canonical == {url}, f"{name} 대표 주소 불일치")
    _require(any("alternate" in rel and urljoin(base, href.strip()) == BASE + "daily.xml"
                 for rel, href in page.links), f"{name} 일일 RSS 연결 누락")
    _require(any(urljoin(base, src.strip()).split("?", 1)[0] == BASE + "daily-alert.js"
                 for src in page.scripts), f"{name} 알림 스크립트 연결 누락")
    _require("/benefit-hunter/benefit-hunter.opml" in text and "https://blogtrottr.com/" in text,
             f"{name} 구독 경로 오류")
    marker = _clean("".join(page.labels["hero-kicker"]))
    _require(re.fullmatch(r"지원금헌터\s*·\s*" + re.escape(stamp), marker), f"{name} 발행일 불일치")
    totals = re.findall(r"총\s*([0-9,]+)\s*건", "".join(page.labels["tagline"]))
    _require(len(totals) == 1 and int(totals[0].replace(",", "")) == count, f"{name} 공고 수 불일치")


def _json_issue(text, stamp, archive):
    issue = json.loads(text)
    _require(isinstance(issue, dict) and issue.get("date") == stamp, "daily.json 발행일 불일치")
    _require(issue.get("id") == issue.get("link") == archive, "daily.json 보관 주소 또는 ID 불일치")
    count = issue.get("count")
    _require(type(count) is int and count > 0, "daily.json 공고 수 오류")
    title = _clean(issue.get("title"))
    _require(title == f"지원금헌터 {stamp} · 지원사업 공고 {count:,}건", "daily.json 제목 불일치")
    top = issue.get("top")
    _require(isinstance(top, list) and len(top) == min(3, count), "daily.json 주요 공고 수 불일치")
    lines = [f"전체 {count:,}건 중 첫 {len(top)}건을 소개합니다."]
    for i, row in enumerate(top, 1):
        _require(isinstance(row, dict) and _clean(row.get("title")) and _clean(row.get("description")),
                 "daily.json 주요 공고 누락")
        lines.append(f"{i}. {row['title']} — {row['description']}")
    summary = _clean(" ".join(lines))
    _require(_clean(issue.get("summary")) == summary, "daily.json 요약 불일치")
    return count, title, summary


def _check_rss(text, day, archive, title, summary):
    _require("<!DOCTYPE" not in text and "<!ENTITY" not in text, "daily.xml 허용되지 않은 선언")
    root = ET.fromstring(text)
    _require(root.tag == "rss" and root.get("version") == "2.0" and len(root.findall("channel")) == 1,
             "daily.xml RSS 형식 오류")
    channel = root.find("channel")
    links = {(row.get("rel"), row.get("href")) for row in channel.findall("{http://www.w3.org/2005/Atom}link")}
    _require(("hub","https://pubsubhubbub.appspot.com/") in links and ("self",BASE+"daily.xml") in links,
             "daily.xml WebSub 연결 누락")
    _require(_clean(channel.findtext("link")) == BASE, "daily.xml 채널 주소 불일치")
    _require(len(root.findall(".//item")) == len(root.findall(".//guid")) == 1, "daily.xml 항목 또는 GUID 수 오류")
    item = channel.find("item")
    _require(item is not None and len(item.findall("guid")) == len(item.findall("link")) == 1,
             "daily.xml 날짜별 링크 또는 GUID 누락")
    _require(_clean(item.findtext("link")) == _clean(item.findtext("guid")) == archive
             and item.find("guid").get("isPermaLink", "true").lower() == "true", "daily.xml 보관 주소 또는 GUID 불일치")
    when = parsedate_to_datetime(_clean(item.findtext("pubDate")))
    _require(when.utcoffset() is not None and when.astimezone(KST).date() == day, "daily.xml 발행일 불일치")
    _require(_clean(item.findtext("title")) == title, "daily.xml 제목 또는 공고 수 불일치")
    body = re.sub(r"<br\s*/?>", " ", item.findtext("description") or "", flags=re.I)
    _require(_clean(unescape(body)) == summary, "daily.xml 공고 요약 불일치")


def _validate(day, raw):
    paths = _paths(day)
    text = {}
    for name, data in raw.items():
        _require(0 < len(data) <= MAX_BYTES, f"{name} 크기 오류")
        try:
            text[name] = data.decode("utf-8-sig")
        except UnicodeError:
            raise VerificationError(f"{name} UTF-8 형식 오류") from None
    stamp = day.isoformat()
    archive = f"archive/{stamp}.html"
    try:
        name = "daily.json"
        count, title, summary = _json_issue(text[name], stamp, paths[archive])
        name = "daily.xml"
        _check_rss(text[name], day, paths[archive], title, summary)
        name = "benefit-hunter.opml"
        _require("<!DOCTYPE" not in text[name] and "<!ENTITY" not in text[name], "구독 파일 형식 오류")
        outlines = ET.fromstring(text[name]).findall(".//outline")
        _require(len(outlines) == 1 and outlines[0].get("xmlUrl") == BASE + "daily.xml"
                 and outlines[0].get("htmlUrl") == BASE, "구독 파일 주소 불일치")
        for name in ("index.html", archive):
            _check_page(text[name], name, paths[name], stamp, count)
    except (ValueError, TypeError, OverflowError, RecursionError, ET.ParseError, IndexError):
        raise VerificationError(f"{name} 문서 형식 오류") from None
    js = text["daily-alert.js"].strip()
    _require(all(marker in js for marker in ("daily.json", "Notification", "bh-feed-copy"))
             and not re.match(r"(?i)<(?:!doctype|html)", js), "daily-alert.js 파일 내용 오류")
    # Compare just the edition and normalized script. Pages can reformat HTML,
    # XML indentation, JSON whitespace and line endings without changing meaning.
    return {"date": stamp, "count": count, "summary": summary,
            "js": sha256(_clean(js).encode("utf-8")).hexdigest()}


def verify_local(docs: Path, day: date):
    return _validate(day, {name: _read(Path(docs), name) for name in _paths(day)})


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch(opener, name, url, nonce):
    target = f"{url}?bh_verify={nonce}"
    request = Request(target, headers={"Cache-Control": "no-cache, no-store", "Pragma": "no-cache",
                                      "Accept-Encoding": "identity"}, method="GET")
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            _require(response.status == 200 and response.geturl() == target, f"{name} 공개 주소 또는 상태 오류")
            if name == "daily-alert.js":
                _require(response.headers.get_content_type() in {"application/javascript", "text/javascript",
                                                                "application/x-javascript"},
                         "daily-alert.js 실행 가능한 응답 형식 필요")
            return response.read(MAX_BYTES + 1)
    except (OSError, HTTPException) as exc:
        status = getattr(exc, "code", None)
        detail = f"HTTP {status}" if isinstance(status, int) else "연결 또는 응답 오류"
        raise VerificationError(f"{name} 공개 확인 실패 ({detail})") from None


def verify_public(expected, day: date, *, attempts=3, interval=10):
    _require(1 <= attempts <= 5 and 0 <= interval <= 30, "재시도 범위 오류")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    for attempt in range(1, attempts + 1):
        try:
            nonce = f"{time.time_ns()}-{attempt}"
            public = _validate(day, {name: _fetch(opener, name, url, nonce)
                                     for name, url in _paths(day).items()})
            _require(public["js"] == expected["js"], "daily-alert.js 공개본이 로컬 버전과 다릅니다.")
            _require(public == expected, "공개 발행본이 로컬 발행본과 다릅니다.")
            return
        except VerificationError as exc:
            if attempt == attempts:
                raise
            print(f"[verify_public] {attempt}/{attempts} {exc} · 재확인 대기", flush=True)
            time.sleep(interval)


def main(argv=None):
    parser = argparse.ArgumentParser(description="지원금헌터 한국 날짜 기준 당일 배포 확인", allow_abbrev=False)
    parser.add_argument("--local-only", action="store_true", help="로컬 docs만 확인")
    parser.add_argument("--attempts", type=int, default=3, choices=range(1, 6))
    parser.add_argument("--interval", type=int, default=10, choices=range(31), help="재확인 간격(초)")
    args = parser.parse_args(argv)
    try:
        day = today()
        result = verify_local(DOCS, day)
        if not args.local_only:
            verify_public(result, day, attempts=args.attempts, interval=args.interval)
        _require(today() == day, "점검 중 한국 날짜가 변경되었습니다.")
        where = "로컬" if args.local_only else "로컬 및 공개 사이트"
        print(f"[verify_public] {where} 확인 완료 · {day} · 공고 {result['count']}건 · 일일 RSS 1건")
        return 0
    except VerificationError as exc:
        print(f"::warning::지원금헌터 배포 확인 실패 · {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
