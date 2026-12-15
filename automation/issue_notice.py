"""Deliver only after a new edition has been committed and is publicly readable."""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests

KST = timezone(timedelta(hours=9))
BASE = "https://smilemaskl.github.io/benefit-hunter"
ROOT = Path(__file__).resolve().parent.parent


def date_key():
    return datetime.now(KST).date().isoformat()


def eligible(issue, env, day):
    link = f"{BASE}/archive/{day}.html"
    return (env.get("GITHUB_ACTIONS") == "true"
            and env.get("GITHUB_REPOSITORY") == "SmileMaskL/benefit-hunter"
            and env.get("GITHUB_REF") == "refs/heads/main"
            and env.get("GITHUB_EVENT_NAME") in ("schedule", "workflow_dispatch")
            and env.get("GITHUB_RUN_ATTEMPT") == "1"
            and env.get("ROUTE") in ("discord", "slack")
            and issue.get("date") == day and issue.get("id") == issue.get("link") == link
            and type(issue.get("count")) is int and issue["count"] > 0)


def deliver_live(issue, env, operation):
    day = date_key()
    if not eligible(issue, env, day):
        return False
    # Only safe GETs are repeated. Never retry a send with an uncertain response.
    for i in range(8):
        if i:
            time.sleep(15)
        if date_key() != day:
            break
        try:
            target = requests.get(issue["link"], timeout=8, allow_redirects=False)
            if target.status_code != 200 or f"지원금헌터 · {day}".encode() not in target.content:
                continue
        except requests.RequestException:
            continue
        if date_key() != day:
            break
        operation(issue, env["ROUTE"])
        return True
    return False


def main():
    try:
        from daily_delivery import deliver
        issue = json.loads((ROOT / "docs" / "daily.json").read_text(encoding="utf-8"))
        if not deliver_live(issue, os.environ, deliver):
            print("발행·설정 확인 실패. 재전송하지 않습니다.")
            return 1
        return 0
    except Exception:
        print("전송 상태 확인 필요. 중복 방지를 위해 자동 재전송하지 않습니다.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
