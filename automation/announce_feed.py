"""Tell the public feed hub once, without subscriber data or credentials."""
from datetime import datetime, timedelta, timezone
from http.client import HTTPSConnection
from pathlib import Path
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
import os

DAYZONE = timezone(timedelta(hours=9))
BASE = "https://smilemaskl.github.io/benefit-hunter/"
HOST = "pubsubhubbub.appspot.com"
FEED = BASE + "daily.xml"
HUB = "https://" + HOST + "/"
PATH = Path(__file__).resolve().parent.parent / "docs" / "daily.xml"


def eligible(env, day, xml):
    if not (env.get("GITHUB_REPOSITORY") == "SmileMaskL/benefit-hunter" and
            env.get("GITHUB_ACTIONS") == "true" and env.get("GITHUB_REF") == "refs/heads/main" and
            env.get("GITHUB_EVENT_NAME") in ("schedule","workflow_dispatch") and
            env.get("GITHUB_RUN_ATTEMPT") == "1" and env.get("FIRST_DAY") == day and
            env.get("PUBLIC_OK") == "true" and env.get("FORCE") == "false"):
        return False
    root = ET.fromstring(xml)
    links = {(l.get("rel"),l.get("href")) for l in root.findall("channel/{http://www.w3.org/2005/Atom}link")}
    items = root.findall("channel/item")
    return (("hub",HUB) in links and ("self",FEED) in links and len(items)==1 and
            items[0].findtext("guid")==items[0].findtext("link")==BASE+"archive/"+day+".html")


def ping():
    connection = HTTPSConnection(HOST,timeout=9)
    try:
        body = urlencode({"hub.mode":"publish", "hub.url":FEED})
        connection.request("POST","/",body,{"Content-Type":"application/x-www-form-urlencoded"})
        status = connection.getresponse().status
        if not 200 <= status < 300:
            raise ValueError("unconfirmed")
    finally:
        connection.close()


def main():
    try:
        stamp = datetime.now(DAYZONE).date().isoformat()
        if not eligible(os.environ, stamp, PATH.read_bytes()):
            print("::warning::발행 조건 불일치로 허브 알림을 생략합니다.")
            return
        ping()
        print("WebSub 허브가 공개 RSS 주소를 접수했습니다. 개별 메일 수신은 확인할 수 없습니다.")
    except Exception:
        print("::warning::WebSub 접수 불명. 중복 방지를 위해 재요청하지 않습니다. 공개 RSS는 유지됩니다.")


if __name__ == "__main__":
    main()
