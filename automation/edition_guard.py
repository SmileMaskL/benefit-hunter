"""Choose only a safe action for this KST edition. Never contact a recipient."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent
RECOVERY_START = 3 * 60
DAY_END = 23 * 60 + 45
SLOTS = {"17 18 * * 0-4": 3*60+17, "37 23 * * 0-4": 8*60+37,
         "43 1 * * 1-5": 10*60+43, "11 4 * * 1-5": 13*60+11,
         "23 7 * * 1-5": 16*60+23}


def choose(now, slot, exists, force=False):
    minutes = now.hour * 60 + now.minute
    if slot:
        if slot not in SLOTS:
            raise ValueError("unrecognized schedule")
        # A queued cron can arrive before its next nominal time. Only an
        # original scheduled run on main may fill today's missing edition.
        if (not exists and os.environ.get("GITHUB_EVENT_NAME") == "schedule"
                and os.environ.get("GITHUB_RUN_ATTEMPT", "1") != "1"):
            return "defer", False, "예약 재실행에서는 신규 발행과 공지를 생략합니다."
        recover_today = (
            not exists and not force
            and RECOVERY_START <= minutes < SLOTS[slot]
            and os.environ.get("GITHUB_EVENT_NAME") == "schedule"
            and os.environ.get("GITHUB_RUN_ATTEMPT") == "1"
            and os.environ.get("GITHUB_REPOSITORY") == "SmileMaskL/benefit-hunter"
            and os.environ.get("GITHUB_REF") == "refs/heads/main"
        )
        if now.weekday() > 4 or minutes >= DAY_END or (minutes < SLOTS[slot] and not recover_today):
            return "defer", False, "평일 발행 시간 밖에 도착한 예약을 건너뜁니다."
        if recover_today:
            return "build", True, "지연된 정규 예약에서 오늘 보관본이 없어 당일 발행을 시작합니다."
        force = False
    late = not exists and minutes >= SLOTS["17 18 * * 0-4"] + 30
    if exists and not force:
        return "inspect", False, "기존 발행본을 유지하고 구독 파일과 공개 상태를 확인합니다."
    if force:
        return "build", False, "요청에 따라 웹 문서만 다시 생성합니다. 별도 알림은 보내지 않습니다."
    if late:
        return "build", True, "첫 예약 30분 경과 후에도 오늘 발행본이 없어 복구 발행을 시작합니다."
    return "build", False, "오늘 첫 발행을 시작합니다."


def main():
    now = datetime.now(KST)
    stamp = now.date().isoformat()
    slot = os.environ.get("SLOT", "")
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and not slot:
        raise ValueError("missing schedule")
    path = ROOT / "docs" / "archive" / (stamp + ".html")
    if path.is_symlink():
        raise ValueError("invalid archive")
    action, late, reason = choose(now, slot, path.exists(), os.environ.get("FORCE") == "true")
    print(("::warning::" if late else "") + reason)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as f:
        print("action=" + action, "day=" + stamp, sep="\n", file=f)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as f:
        print(f"## 지원금헌터 {stamp} · {now:%H시 %M분} (한국 시간)\n\n{reason}\n", file=f)


if __name__ == "__main__":
    main()
