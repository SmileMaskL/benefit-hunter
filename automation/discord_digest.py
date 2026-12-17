"""One opt-in public announcement for a schedule or verified owner recovery."""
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
OWNER = "SmileMaskL"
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
        "GITHUB_RUN_ATTEMPT": "1",
        "RUNNER_ENVIRONMENT": "github-hosted",
        "FIRST_DAY": day,
        "PUBLIC_OK": "true",
        "PUBLIC_REPO": "true",
        "FORCE": "false",
        "ARCHIVE_ADDED_ONCE": "true",
    }
    if (env.get("GITHUB_REPOSITORY", "").casefold() != REPO.casefold()
            or not all(env.get(key) == expected for key, expected in required.items())):
        return False
    if env.get("GITHUB_EVENT_NAME") == "schedule":
        return True
    # A dispatch may only announce the edition created by its own first run.
    # The claim below independently verifies the producer through GitHub.
    return (env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and env.get("RECOVERY_DAY") == day
            and env.get("GITHUB_ACTOR") == env.get("GITHUB_TRIGGERING_ACTOR") == OWNER
            and env.get("PRODUCER_RUN") == env.get("GITHUB_RUN_ID", "")
            and env.get("PRODUCER_PARENT") == env.get("GITHUB_SHA", "")
            and env.get("VERIFIED_MAIN") == env.get("EDITION_SHA", ""))


def _origin_allowed(origin, caller_event, day):
    if origin.get("event") == "schedule":
        return caller_event == "schedule"
    # A later schedule may finish verification for a genuine owner recovery
    # that did not claim a notice, never for an ordinary manual run.
    return (origin.get("event") == "workflow_dispatch"
            and origin.get("display_title") == "Benefit Hunter recovery " + day
            and all(isinstance(origin.get(key), dict) and origin[key].get("login") == OWNER
                    for key in ("actor", "triggering_actor")))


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


def _github(token, suffix, create=None):
    """Fixed origin, bounded response, no redirect, credential logging or retries."""
    con = HTTPSConnection("api.github.com", timeout=10)
    try:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "BenefitHunterDaily/2",
                   "Authorization": "Bearer " + token, "Cache-Control": "no-cache",
                   "Accept-Encoding": "identity", "Connection": "close"}
        body = None
        if create is not None:
            if suffix != "/git/refs":
                raise ValueError("invalid claim")
            headers["Content-Type"] = "application/json"
            body = json.dumps(create).encode()
        con.request("POST" if body else "GET", "/repos/" + REPO + suffix, body=body, headers=headers)
        response = con.getresponse()
        if response.status not in (200, 201, 404) or response.headers.get_content_type() != "application/json":
            raise ValueError("GitHub verification unavailable")
        raw = response.read(262145)
        if len(raw) > 262144:
            raise ValueError("oversized response")
        obj = json.loads(raw.decode(), object_pairs_hook=_unique_object)
        if not isinstance(obj, dict):
            raise ValueError("unexpected response")
        return response.status, obj
    finally:
        con.close()


def _claim(env, day, hook):
    # This tag is a durable attempt marker, never proof of delivery. Do not delete
    # it on a timeout. GitHub CREATE ref (not update) is the cross-run exclusion.
    token = env.get("NOTICE_TOKEN")
    run = env.get("PRODUCER_RUN", "")
    parent = env.get("PRODUCER_PARENT", "")
    edition = env.get("EDITION_SHA", "")
    expected = env.get("VERIFIED_MAIN", "")
    if (not token or not re.fullmatch(r"[1-9][0-9]{0,19}", run)
            or not all(re.fullmatch("[0-9a-f]{40}", s) for s in (parent, edition, expected))
            or datetime.fromisoformat(day).weekday() >= 5):
        return "withheld"
    tag = "tags/benefit-notice-" + day
    status, _ = _github(token, "/git/ref/" + tag)
    if status == 200:
        return "duplicate"
    if status != 404:
        return "withheld"
    status, repo = _github(token, "")
    if not (status == 200 and repo.get("full_name") == REPO and repo.get("private") is False
            and repo.get("visibility") == "public" and repo.get("default_branch") == "main"
            and repo.get("archived") is False and repo.get("disabled") is False):
        return "withheld"
    status, origin = _github(token, "/actions/runs/" + run)
    if not (status == 200 and str(origin.get("id")) == run
            and _origin_allowed(origin, env.get("GITHUB_EVENT_NAME"), day)
            and origin.get("head_branch") == "main" and origin.get("head_sha") == parent
            and origin.get("path") == ".github/workflows/daily-digest.yml"
            and origin.get("run_attempt") == 1
            and origin.get("repository", {}).get("full_name") == REPO
            and origin.get("head_repository", {}).get("full_name") == REPO
            and datetime.fromisoformat(origin["created_at"].replace("Z", "+00:00"))
            .astimezone(KST).date().isoformat() == day):
        return "withheld"
    if not _target_matches(hook[1], hook[2]):
        return "withheld"
    status, head = _github(token, "/git/ref/heads/main")
    if not (status == 200 and head.get("ref") == "refs/heads/main"
            and head.get("object", {}).get("sha") == expected and kst_day() == day):
        return "withheld"
    ref = "refs/" + tag
    status, claim = _github(token, "/git/refs", {"ref": ref, "sha": edition})
    if (status != 201 or claim.get("ref") != ref
            or claim.get("object", {}).get("sha") != edition
            or claim.get("object", {}).get("type") != "commit"):
        return "withheld"
    return "claimed"


def run(env, docs=None):
    """One eligible edition, one permanent claim, at most one Discord POST."""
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
        body = payload(json.loads(source.read_text(encoding="utf-8-sig"),
                                  object_pairs_hook=_unique_object), day)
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
        result = _claim(env, day, matched)
        if result != "claimed":
            return result
        if kst_day() != day:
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
        "duplicate": "오늘 공지 시도 기록이 남아 있어 다시 보내지 않습니다. 발송 성공 여부는 별도 확인하세요.",
        "accepted": "디스코드에서 공개 공지 메시지 생성을 확인했습니다.",
        "uncertain": "::warning::디스코드 메시지 생성 미확인. 중복 방지를 위해 재전송하지 않습니다.",
    }
    print(messages[result])
    # Only the fixed outcome goes to Actions. A claim is not a receipt.
    # A reporting failure must never trigger a second Discord POST.
    if os.environ.get("GITHUB_OUTPUT"):
        try:
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
                print("notice_result=" + result, file=stream)
        except OSError:
            print("::warning::공지 상태 기록 실패. 재발송하지 않습니다.")
            return 1
    return int(result in ("withheld", "uncertain"))


if __name__ == "__main__":
    sys.exit(main())
