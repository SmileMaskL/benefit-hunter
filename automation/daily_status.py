"""Read-only status of the public KST edition. Standard library, no account needed."""
import argparse
from datetime import date, datetime
import json
from pathlib import Path
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_public as edition

API = "https://api.github.com/repos/SmileMaskL/benefit-hunter"
WORKFLOW = "/actions/workflows/daily-digest.yml/runs"
OUTCOMES = {
    "디스코드 · 메시지 생성 확인": "accepted",
    "디스코드 · 중복 시도 차단": "duplicate",
    "디스코드 · 응답 미확인": "uncertain",
    "디스코드 · 전송 보류": "withheld",
}
STATUS = {
    "accepted": "디스코드 메시지 생성 1건 확인",
    "duplicate": "메시지 생성 기록이 여러 건입니다. 채널을 확인하세요.",
    "uncertain": "공지 시도 기록은 있지만 생성 여부는 미확인입니다. 재전송하지 마세요.",
    "withheld": "발행 이력 또는 전송 조건을 확인하지 못해 공지를 보류했습니다.",
    "pending": "발행 또는 확인 대기 중",
    "unknown": "공지 결과를 확인할 수 없습니다. 채널을 직접 확인하세요.",
}


def api(opener, suffix):
    req = Request(API + suffix, headers={"User-Agent":"BenefitHunter-ReadOnly/1",
                                        "Accept":"application/vnd.github+json"}, method="GET")
    with opener.open(req, timeout=8) as response:
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000 or response.status != 200:
            raise ValueError("unexpected response")
        return json.loads(raw)


def read_site(opener, today):
    nonce = str(time.time_ns())
    raw = {"daily.json": edition._fetch(opener, "daily.json", edition.BASE+"daily.json", nonce)}
    day = date.fromisoformat(json.loads(raw["daily.json"])["date"])
    if day > today:
        raise ValueError("future edition")
    paths = edition._paths(day)
    for name, url in paths.items():
        if name not in raw:
            raw[name] = edition._fetch(opener, name, url, nonce)
    valid = edition._validate(day, raw)
    return {"day": day.isoformat(), "count": valid["count"], "current": day == today,
            "link": paths["archive/"+day.isoformat()+".html"]}


def read_actions(fetch, today):
    tag = "tags/benefit-notice-" + today.isoformat()
    refs = fetch("/git/matching-refs/"+tag)
    if not isinstance(refs, list):
        raise ValueError("tag unavailable")
    claim = any(ref["ref"] == "refs/"+tag for ref in refs)
    batch = fetch(WORKFLOW+"?branch=main&per_page=30")
    records = batch["workflow_runs"]
    if len(records) == 30 and datetime.fromisoformat(
            records[-1]["created_at"].replace("Z","+00:00")).astimezone(edition.KST).date() >= today:
        raise ValueError("partial day")
    runs = []
    for row in records:
        when = datetime.fromisoformat(row["created_at"].replace("Z","+00:00")).astimezone(edition.KST)
        if when.date() != today or row["event"] not in ("schedule", "workflow_dispatch"):
            continue
        if len(runs) >= 10:
            raise ValueError("read budget")
        run = dict(number=int(row["run_number"]), time=when.strftime("%H:%M"),
                   state=row.get("conclusion") or row["status"], outcome=None, deferred=False)
        runs.append(run)
        if row["status"] != "completed":
            continue
        if row["run_attempt"] != 1:
            raise ValueError("attempt history incomplete")
        packet = fetch("/actions/runs/"+str(int(row["id"]))+"/jobs?per_page=30")
        if packet["total_count"] != len(packet["jobs"]):
            raise ValueError("partial job list")
        for job in packet["jobs"]:
            success = {s["name"] for s in job.get("steps", []) if s["conclusion"]=="success"}
            if job["name"] == "build-and-publish":
                run["deferred"] |= "발행 보류 · 시간 또는 실행 조건 미충족" in success
            if (job["name"] == "verify-deployment" and job["conclusion"] == "skipped"
                    and row["event"] == "schedule" and run["state"] == "success"):
                run["deferred"] = True
            if job["name"] == "discord-public-digest":
                marks = [OUTCOMES[name] for name in success if name in OUTCOMES]
                if len(marks) > 1 or run["outcome"] is not None:
                    raise ValueError("ambiguous notice")
                if marks:
                    run["outcome"] = marks[0]
                elif job["conclusion"] != "skipped":
                    run["outcome"] = "unknown"
    return {"claim": claim, "runs": runs}


def outcome(actions):
    if actions is None:
        return "unknown"
    states = [r["outcome"] for r in actions["runs"]]
    if states.count("accepted") > 1:
        return "duplicate"
    if actions["claim"] and "accepted" in states and not set(states) & {"uncertain","unknown"}:
        return "accepted"
    if actions["claim"] or "uncertain" in states:
        return "uncertain"
    if set(states) & {"accepted","unknown","duplicate"}:
        return "unknown"
    return "withheld" if "withheld" in states else "pending"


def check():
    now = datetime.now(edition.KST)
    today = now.date()
    opener = build_opener(ProxyHandler({}), edition._NoRedirect())
    result = dict(checked=now.isoformat(timespec="seconds"), weekday=today.weekday()<5,
                  site=None, actions=None)
    for key, operation in (
        ("site", lambda: read_site(opener, today)),
        ("actions", lambda: read_actions(lambda path: api(opener,path), today)),
    ):
        try:
            result[key] = operation()
        except (OSError, edition.HTTPException, ValueError, TypeError, IndexError, KeyError,
                OverflowError, edition.VerificationError):
            # Missing evidence on one service does not invalidate the other.
            pass
    if datetime.now(edition.KST).date() != today:
        result.update(site=None,actions=None)
    result["notice"] = outcome(result["actions"])
    return result


def display(result):
    print("지원금헌터 | 한국 시간", result["checked"][:16].replace("T"," "))
    site, actions = result["site"], result["actions"]
    if site:
        label = "오늘 공개 완료" if site["current"] else (
            "오늘 글 대기 중" if result["weekday"] else "주말 정기 발행 없음")
        print(f"{label} · 최근 발행 {site['day']} · 공고 {site['count']:,}건")
        print(site["link"])
    else:
        print("공개 자료 일치 여부 미확인")
    if actions is not None:
        print("오늘 실행", len(actions["runs"]), "건 · 중복 차단",
              sum(x["outcome"]=="duplicate" for x in actions["runs"]), "건")
        for row in actions["runs"]:
            state = "공개 검증 생략" if row["deferred"] else {
                "success":"실행 완료", "queued":"대기 중", "failure":"실행 실패",
                "in_progress":"진행 중", "cancelled":"실행 취소"}.get(row["state"],row["state"])
            print(f"  {row['time']}  #{row['number']}  {state}")
    else:
        print("GitHub 조회 불가 · 사용량 제한 또는 연결 상태를 확인하세요.")
    print("주말 정기 공지 없음" if not result["weekday"] and result["notice"]=="pending"
          else STATUS[result["notice"]])
    print("조회 전용입니다. 발행하거나 알림을 보내지 않습니다.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json",action="store_true")
    args = parser.parse_args()
    result = check()
    if args.json:
        print(json.dumps(result,ensure_ascii=False))
    else:
        display(result)
    return int(result["site"] is None or result["actions"] is None)


if __name__ == "__main__":
    sys.exit(main())
