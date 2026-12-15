"""One scheduled, opt-in public announcement. No subscriber data or other destinations."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import sys


DOCS = Path(__file__).resolve().parent.parent / "docs"
BASE = "https://smilemaskl.github.io/benefit-hunter/"
KST = timezone(timedelta(hours=9))
REPO = "SmileMaskL/benefit-hunter"
SECRET_NAME = "BENEFIT_DISCORD_WEBHOOK_URL"
# The public announcements destination is independent of the secret URL.
# Never infer these values from the webhook or the public digest.
PUBLIC_GUILD = "1582289917722103830"
PUBLIC_CHANNEL = "1582289918506569871"
INCOMING_WEBHOOK = 1
MAX_RESPONSE = 65536
SNOWFLAKE = r"[1-9][0-9]{16,19}"
ENDPOINT = re.compile(r"https://discord\.com(/api/webhooks/(" + SNOWFLAKE + r")/[A-Za-z0-9_-]{40,160})")


def kst_day():
    return datetime.now(KST).date().isoformat()


def eligible(env, day):
    required = {
        "BENEFIT_DISCORD_ENABLED": "true",
        "GITHUB_ACTIONS": "true",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_EVENT_NAME": "schedule",
        "GITHUB_RUN_ATTEMPT": "1",
        "RUNNER_ENVIRONMENT": "github-hosted",
        "FIRST_DAY": day,
        "FIRST_PUBLICATION": "true",
        "PUBLIC_OK": "true",
        "PUBLIC_REPO": "true",
        "FORCE": "false",
        "ARCHIVE_ADDED_ONCE": "true",
    }
    return (env.get("GITHUB_REPOSITORY", "").casefold() == REPO.casefold()
            and all(env.get(key) == expected for key, expected in required.items()))


def payload(issue, day):
    """Reconstruct text exclusively from the clock, a verified count and a constant origin."""
    link = f"{BASE}archive/{day}.html"
    count = issue.get("count") if isinstance(issue, dict) else None
    if not (type(count) is int and 0 < count <= 999999
            and issue.get("date") == day
            and issue.get("link") == issue.get("id") == link
            and issue.get("title") == f"지원금헌터 {day} · 지원사업 공고 {count:,}건"):
        raise ValueError("발행 자료 불일치")
    notice = {
        "content": f"지원금헌터 · {day}\n오늘의 지원사업 공고 {count:,}건을 모았습니다.\n{link}",
        "allowed_mentions": {"parse": []},
        "flags": 4,  # Suppress embeds. Do not fetch previews or add role/user mentions.
        "tts": False,
    }
    return json.dumps(notice, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("ambiguous response")
        result[key] = value
    return result


def _discord(method, route, body=None):
    """Only return routing fields. Never follow redirects, retry or log the response."""
    con = HTTPSConnection("discord.com", timeout=8)
    try:
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "Cache-Control": "no-cache, no-store",
            "User-Agent": "BenefitHunterDaily/1.0",
            "Connection": "close",
        }
        if body is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
        con.request(method, route, body=body, headers=headers)
        response = con.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            return {}
        raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            return {}
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        if not isinstance(obj, dict):
            return {}
        return {key: obj[key] for key in ("id", "type", "guild_id", "channel_id", "webhook_id")
                if key in obj}
    finally:
        con.close()


def _target_matches(route, webhook_id):
    metadata = _discord("GET", route)
    return (metadata.get("id") == webhook_id
            and type(metadata.get("type")) is int and metadata["type"] == INCOMING_WEBHOOK
            and metadata.get("guild_id") == PUBLIC_GUILD
            and metadata.get("channel_id") == PUBLIC_CHANNEL)


def _post(route, webhook_id, body):
    message = _discord("POST", route + "?wait=true", body)
    return (message.get("webhook_id") == webhook_id
            and message.get("channel_id") == PUBLIC_CHANNEL
            and message.get("guild_id", PUBLIC_GUILD) == PUBLIC_GUILD
            and isinstance(message.get("id"), str)
            and re.fullmatch(SNOWFLAKE, message["id"]) is not None)


def run(env, docs=None):
    """The workflow verifies the first Git addition across runs. Claim once within this runner."""
    if env.get("BENEFIT_DISCORD_ENABLED") != "true":
        return "disabled"
    started = False
    try:
        day = kst_day()
        if not eligible(env, day):
            return "withheld"
        url = env.get(SECRET_NAME, "")
        if not url:
            return "disabled"
        matched = ENDPOINT.fullmatch(url)
        if matched is None:
            return "withheld"
        docs = DOCS if docs is None else docs
        source = docs / "daily.json"
        archive = docs / "archive" / (day + ".html")
        for path in (source, archive):
            if not path.is_file() or path.resolve() != docs.resolve() / path.relative_to(docs):
                return "withheld"
        if archive.stat().st_size == 0 or source.stat().st_size > 65536:
            return "withheld"
        body = payload(json.loads(source.read_text(encoding="utf-8-sig")), day)
        directory = Path(env["RUNNER_TEMP"])
        if not directory.is_absolute() or not directory.is_dir():
            return "withheld"
        # Acquire before any network operation. Never remove the marker, even
        # after a timeout, so an uncertain delivery cannot be retried in this job.
        marker = directory / f"benefit-public-discord-{day}.claim"
        try:
            with marker.open("xb"):
                pass
        except FileExistsError:
            return "duplicate"
        if kst_day() != day:
            return "withheld"
        if not _target_matches(matched[1], matched[2]) or kst_day() != day:
            return "withheld"
        started = True
        return "accepted" if _post(matched[1], matched[2], body) else "uncertain"
    except Exception:
        # Never log error strings: the request path includes a secret.
        return "uncertain" if started else "withheld"


def main():
    result = run(os.environ)
    messages = {
        "disabled": "디스코드 공지가 꺼져 있거나 설정되지 않았습니다.",
        "withheld": "::warning::신규 공개 조건 또는 공지 서버와 채널을 확인할 수 없어 디스코드 전송을 생략했습니다.",
        "duplicate": "이번 실행에서 이미 처리한 공지이므로 다시 보내지 않습니다.",
        "accepted": "디스코드에서 공개 공지 메시지 생성을 확인했습니다.",
        "uncertain": "::warning::디스코드 메시지 생성 미확인. 중복 방지를 위해 재전송하지 않습니다.",
    }
    print(messages[result])
    return int(result in ("withheld", "uncertain"))


if __name__ == "__main__":
    sys.exit(main())
