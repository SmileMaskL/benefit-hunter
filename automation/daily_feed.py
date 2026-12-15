"""Publish one daily edition from the finished public Pages build, without I/O to services.

Install as automation/daily_feed.py and run after build_digest.py. Only daily.xml
and daily.json are outputs. The job publishing Pages must include both files.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from html import escape
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET


BASE = "https://smilemaskl.github.io/benefit-hunter"
DOCS = Path(__file__).resolve().parent.parent / "docs"
KST = timezone(timedelta(hours=9))
MARKER = re.compile(r"지원금헌터\s*·\s*(\d{4}-\d{2}-\d{2})(?!\d)")


def _require(ok):
    if not ok:
        raise ValueError("incomplete daily edition")


def _text(node, tag):
    child = node.find(tag)
    _require(child is not None and len(child) == 0 and child.text and child.text.strip())
    return child.text.strip()


def _brief(text):
    compact = " ".join(text.split())
    return compact if len(compact) <= 100 else compact[:99].rstrip() + "…"


def _edition(day, count, top):
    stamp = day.isoformat()
    url = f"{BASE}/archive/{stamp}.html"
    _require(type(count) is int and count > 0 and isinstance(top, list)
             and len(top) == min(count, 3))
    lines = []
    for i, row in enumerate(top, 1):
        _require(isinstance(row, dict) and row.keys() == {"title", "description"})
        for value in row.values():
            _require(isinstance(value, str) and value and _brief(value) == value)
        lines.append(f"{i}. {row['title']} — {row['description']}")
    return {
        "date": stamp, "id": url, "link": url,
        "title": f"지원금헌터 {stamp} · 지원사업 공고 {count:,}건",
        "count": count, "top": top,
        "summary": f"전체 {count:,}건 중 첫 {len(top)}건을 소개합니다.\n" + "\n".join(lines),
    }


def _fresh(docs, day):
    stamp = day.isoformat()
    index = docs / "index.html"
    archive = docs / "archive" / f"{stamp}.html"
    _require(not docs.is_symlink() and not archive.parent.is_symlink())
    for path in (index, archive):
        _require(path.is_file() and not path.is_symlink())
        page = path.read_text(encoding="utf-8-sig")
        dates = set(MARKER.findall(page))
        _require(page.strip() and (dates == {stamp} or (path == archive and not dates)))
    source = docs / "feed.xml"
    _require(source.is_file() and not source.is_symlink())
    xml = source.read_text(encoding="utf-8-sig")
    _require("<!DOCTYPE" not in xml and "<!ENTITY" not in xml)
    rss = ET.fromstring(xml)
    _require(rss.tag == "rss" and rss.get("version") == "2.0" and len(rss.findall("channel")) == 1)
    channel = rss.find("channel")
    _require(_text(channel, "title") == f"지원금헌터 — {stamp}")
    items = channel.findall("item")
    top = []
    for item in items:
        link = _text(item, "link")
        _require(_text(item, "guid") == f"{link}-{stamp}")
        title, description = _text(item, "title"), _text(item, "description")
        if len(top) < 3:
            top.append({"title": _brief(title), "description": _brief(description)})
    return _edition(day, len(items), top)


def _rss(issue):
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")
    ET.SubElement(channel, "title").text = "지원금헌터 · 하루 한 번"
    ET.SubElement(channel, "link").text = BASE + "/"
    ET.SubElement(channel, "description").text = "발행일마다 지원사업 공고를 한 편으로 모아 전합니다."
    ET.SubElement(channel, "language").text = "ko-KR"
    atom = "http://www.w3.org/2005/Atom"
    ET.register_namespace("atom", atom)
    ET.SubElement(channel, "{"+atom+"}link", rel="self", href=BASE+"/daily.xml", type="application/rss+xml")
    ET.SubElement(channel, "{"+atom+"}link", rel="hub", href="https://pubsubhubbub.appspot.com/")
    item = ET.SubElement(channel, "item")
    ET.SubElement(item, "title").text = issue["title"]
    ET.SubElement(item, "link").text = issue["link"]
    ET.SubElement(item, "guid", isPermaLink="true").text = issue["id"]
    # A calendar publication date, independent of build time or runner timezone.
    midnight = datetime.combine(date.fromisoformat(issue["date"]), time.min, KST)
    ET.SubElement(item, "pubDate").text = format_datetime(midnight)
    # RSS readers may interpret description as HTML after decoding XML.
    ET.SubElement(item, "description").text = "<br/>".join(
        escape(line) for line in issue["summary"].splitlines())
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


def _stage(path, data, temporary):
    with NamedTemporaryFile(dir=path.parent, prefix=".daily-", delete=False) as fp:
        staged = Path(fp.name)
        temporary.append(staged)
        fp.write(data)
    return staged


def _install(outputs):
    # Stage both files before replacing either. Publish the RSS last, so a
    # stopped job can repair it from the first same-day JSON on the next run.
    temporary, changes, committed = [], [], []
    try:
        for path, data in outputs:
            before = path.read_bytes() if path.exists() else None
            if before != data:
                changes.append((path, before, _stage(path, data, temporary)))
        for path, before, staged in changes:
            os.replace(staged, path)
            committed.append((path, before))
    except OSError:
        for path, before in reversed(committed):
            if before is None:
                path.unlink(missing_ok=True)
            else:
                os.replace(_stage(path, before, temporary), path)
        raise
    finally:
        for staged in temporary:
            staged.unlink(missing_ok=True)
    return bool(committed)


def publish(docs: Path = DOCS, *, now: datetime | None = None) -> str:
    """Return published, unchanged or skipped. A bad source never blocks the main site."""
    try:
        current = datetime.now(KST) if now is None else now
        _require(current.utcoffset() is not None)
        day = current.astimezone(KST).date()
        data_file, feed_file = docs / "daily.json", docs / "daily.xml"
        _require(not data_file.is_symlink() and not feed_file.is_symlink())
        issue = _fresh(docs, day)
        if data_file.exists():
            previous = json.loads(data_file.read_text(encoding="utf-8-sig"))
            _require(isinstance(previous, dict) and date.fromisoformat(previous["date"]) <= day)
            if previous["date"] == day.isoformat():
                # Freeze the first valid issue of the day, even if the source
                # order changes. Readers that detect edits see no second event.
                _require(previous == _edition(day, previous["count"], previous["top"]))
                issue = previous
        payload = (json.dumps(issue, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        changed = _install(((data_file, payload), (feed_file, _rss(issue))))
        return "published" if changed else "unchanged"
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, ET.ParseError):
        return "skipped"


if __name__ == "__main__":
    status = publish()
    print("[daily_feed] " + {"published": "오늘의 구독 파일 저장 완료",
                            "unchanged": "오늘의 구독 파일 유지",
                            "skipped": "입력 자료·날짜 또는 저장 상태 확인 필요, 구독 파일 갱신 생략"}[status])
