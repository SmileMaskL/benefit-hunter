"""오늘의 다이제스트를 만든다: 수집 → 정렬/태깅 → HTML/RSS/ICS/위젯/검색색인 생성.

이 스크립트 하나로 다음을 전부 만든다.
- docs/index.html        : GitHub Pages로 공개되는 오늘의 웹 페이지 (salary-calculator와
  같은 디자인 시스템 — docs/css/style.css, docs/js/common.js 참고)
- docs/feed.xml          : 오늘 다이제스트의 RSS 미러
- docs/deadlines.ics     : 마감일 캘린더 구독 파일
- docs/widget.html       : 다른 사이트에 <iframe>으로 심는 초소형 위젯(TOP3만)
- docs/archive/YYYY-MM-DD.html : 그날 발행분 아카이브
- docs/archive/index.html      : 아카이브 목록 + 클라이언트 사이드 검색
- docs/search-index.json       : 검색용 데이터(날짜별로 계속 누적)
- automation/output/entries.json  : 오늘 항목의 원본 구조화 데이터 — send_email_brevo.py가
  유료 구독자 맞춤 필터링에 재사용한다
- automation/output/email_body.html / subject.txt : 무료 구독자용 기본 발송 본문

⚠️ 이 파일이 만드는 docs/index.html 등은 **매일 자동으로 덮어써진다.** 그래서
구글 애널리틱스 측정 ID·애드센스 클라이언트/슬롯 ID는 생성된 HTML 파일을
직접 손으로 고치면 안 되고(다음 실행에 사라짐), 반드시 아래 환경변수
(GitHub 저장소 Settings → Actions → Variables)로 넣어야 한다. 채워야 할
값과 위치는 MY_SETUP_CHECKLIST.md 참고. docs/privacy.html처럼 이 스크립트가
안 건드리는 정적 파일은 직접 고쳐도 유지된다.

실행 위치는 저장소 루트를 가정한다(`python automation/build_digest.py`).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date
from html import escape

from collect_bizinfo import collect as collect_bizinfo
from collect_kstartup import collect as collect_kstartup
from common import (
    INDEXNOW_KEY,
    cleanup_old_logs,
    days_left,
    guess_categories,
    log_error,
    log_success,
    today_kst,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(REPO_ROOT, "docs")
ARCHIVE_DIR = os.path.join(DOCS_DIR, "archive")
OUTPUT_DIR = os.path.join(REPO_ROOT, "automation", "output")

TOP_N = 3
# GitHub Actions에서 `env: PAGES_URL: https://<계정>.github.io/<저장소>/` 로 넘겨주면
# RSS/위젯의 절대경로 링크가 실제 주소로 채워진다. 안 넘기면 상대경로로 대체.
PAGES_URL = os.environ.get("PAGES_URL", "").rstrip("/")
# 공개 페이지는 개인 메일 주소와 외부 푸시 식별자를 사용하지 않는다.
CONTACT_EMAIL = ""
ONESIGNAL_APP_ID = ""
KAKAO_ID = os.environ.get("KAKAO_ID", "")
KAKAO_OPENCHAT_URL = os.environ.get("KAKAO_OPENCHAT_URL", "")

# 방문자가 많아질수록 수익이 커지는 광고(구글 애드센스) — "무언가를 팔거나
# 대여하는" 모델이 아니라 트래픽에 비례해 자동으로 붙는 수익이라 이 프로젝트의
# "최대한 많이/자주 찾아오게" 전략과 방향이 같다. 승인 전엔 자리만 예약해둔다.
GA_MEASUREMENT_ID = os.environ.get("GA_MEASUREMENT_ID", "")
ADSENSE_CLIENT_ID = os.environ.get("ADSENSE_CLIENT_ID", "")
# 구글/네이버 웹마스터 도구의 "HTML 태그" 소유확인 방식. 파일 업로드 방식 대신
# 이걸 쓰는 이유: docs/는 매일 자동으로 통째로 다시 생성되므로, 검증 파일을
# 手동으로 docs/에 넣어두면 다음 실행에 사라진다 — 환경변수(Variables)로 넣어야
# 영구적으로 유지된다.
GOOGLE_SITE_VERIFICATION = os.environ.get("GOOGLE_SITE_VERIFICATION", "")
NAVER_SITE_VERIFICATION = os.environ.get("NAVER_SITE_VERIFICATION", "")
ADSENSE_SLOTS = {
    "top": os.environ.get("ADSENSE_SLOT_TOP", ""),
    "mid": os.environ.get("ADSENSE_SLOT_MID", ""),
    "bottom": os.environ.get("ADSENSE_SLOT_BOTTOM", ""),
    # 본문 좌우 사이드 레일 광고 — 넓은 화면에서만 보인다(docs/css/style.css의
    # .side-rail 참고). 슬롯을 아직 하나만 만들었다면 같은 값을 양쪽에 등록해도
    # 동작은 하지만(정상), 애드센스 리포트에서 좌/우를 구분해서 보고 싶으면
    # 나중에 슬롯을 하나 더 만들어 등록하면 된다.
    "left": os.environ.get("ADSENSE_SLOT_LEFT", ""),
    "right": os.environ.get("ADSENSE_SLOT_RIGHT", ""),
}

# 제휴 마케팅(쿠팡파트너스, 금융상품 비교 등) 배너 — 애드센스와 같은 철학:
# 실제 제휴 링크가 생기기 전까지는 조용히 숨어있고, 값이 채워지면 자동으로
# 나타난다. MONETIZATION_HOWTO.md 경로 B 참고.
AFFILIATE_BANNER_URL = ""  # BH-AFFILIATE-PAUSED
AFFILIATE_BANNER_TEXT = os.environ.get("AFFILIATE_BANNER_TEXT", "")
# 쿠팡파트너스 자동 노출 위젯(클릭 없이 상품이 바로 보이는 캐러셀).
# partners.coupang.com → 배너 관리 → 위젯 만들기에서 발급받은 값을
# COUPANG_TRACKING_CODE / COUPANG_WIDGET_ID_TOP / COUPANG_WIDGET_ID_BOTTOM로
# 등록하면 다음 자동 발행부터 본문 상단·하단에 실제 상품이 자동 표시된다.
COUPANG_TRACKING_CODE = ""  # BH-AFFILIATE-PAUSED
COUPANG_WIDGET_IDS = {
    "top": os.environ.get("COUPANG_WIDGET_ID_TOP", ""),
    "bottom": os.environ.get("COUPANG_WIDGET_ID_BOTTOM", ""),
}
# 쿠팡 약관 + 공정위 추천보증 심사지침이 요구하는 필수 표시 문구.
# 쿠팡파트너스가 아닌 다른 제휴(금융상품 등)를 걸 땐 AFFILIATE_DISCLOSURE로
# 그 프로그램에 맞는 문구로 바꿔서 등록할 것.
# 주의: GitHub Actions 워크플로가 이 변수를 항상 env로 넘기기 때문에(값을
# 안 채웠으면 빈 문자열로) os.environ.get(key, 기본값) 방식은 못 쓴다 —
# 키가 "존재"만 해도(빈 값이어도) 기본값이 무시되고 빈 문자열이 반환돼서,
# 법적으로 필수인 고지 문구가 조용히 사라지는 사고가 실제로 있었다. 그래서
# 빈 문자열도 "안 채워진 것"으로 취급하는 or 방식으로 바꿨다.
AFFILIATE_DISCLOSURE = os.environ.get("AFFILIATE_DISCLOSURE") or \
    "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."


def build_entries(today: date) -> list[dict]:
    raw = collect_bizinfo() + collect_kstartup()
    entries = []
    for it in raw:
        dleft = days_left(it["deadline"], today)
        if dleft is not None and dleft < 0:
            continue  # 이미 마감된 건은 제외
        it["days_left"] = dleft
        it["tags"] = guess_categories(it["title"], it["agency"], it["source"])
        entries.append(it)

    # 마감 임박순 정렬. days_left가 None(상시/소진형)인 건 맨 뒤로 보낸다.
    entries.sort(key=lambda x: (x["days_left"] is None, x["days_left"] if x["days_left"] is not None else 0))
    return entries


def _urgency(days_left_val: int | None) -> str:
    """마감 긴급도를 3단계 CSS 클래스로 — None(예산 소진시까지 등)도 언제 끝날지
    모른다는 점에서 사실 가장 긴급할 수 있어 urgent로 취급한다."""
    if days_left_val is None or days_left_val <= 3:
        return "urgent"
    if days_left_val <= 7:
        return "soon"
    return "normal"


def _tag_pills(it: dict) -> str:
    pills = "".join(f'<span class="tag-pill">{escape(t)}</span>' for t in it["tags"])
    if it["region"]:
        pills += f'<span class="tag-pill">📍{escape(it["region"])}</span>'
    return pills


def render_digest_card(it: dict) -> str:
    urgency = _urgency(it["days_left"])
    dday_text = f"D-{it['days_left']}" if it["days_left"] is not None else "⚠️ 상시/소진임박"
    return f"""<a class="digest-card" href="{escape(it['detail_url'])}" target="_blank" rel="noopener">
  <span class="dday-badge {urgency}">{dday_text}</span>
  <h3>{escape(it['title'])}</h3>
  <p class="meta">{escape(it['agency'])} · 마감 {escape(it['deadline_note'] or '정보 없음')} · {escape(it['source'])}</p>
  <div>{_tag_pills(it)}</div>
</a>"""


def render_digest_row(it: dict) -> str:
    urgency = _urgency(it["days_left"])
    dday_text = f"D-{it['days_left']}" if it["days_left"] is not None else "⚠️"
    return f"""<li>
  <span class="dday-badge {urgency}">{dday_text}</span>
  {_tag_pills(it)}
  <a href="{escape(it['detail_url'])}" target="_blank" rel="noopener">{escape(it['title'])}</a>
  <div class="meta">{escape(it['agency'])} · 마감 {escape(it['deadline_note'] or '정보 없음')} · 출처: {escape(it['source'])}</div>
</li>"""


def _ga_snippet() -> str:
    if not GA_MEASUREMENT_ID:
        return """
<!--
  구글 애널리틱스(방문자 수 확인, 완전 무료): analytics.google.com 에서 속성을
  만들고 측정 ID(G-로 시작)를 GitHub 저장소 Settings → Actions → Variables의
  GA_MEASUREMENT_ID에 등록하면 다음 자동 발행부터 이 자리에 실제 코드가 들어간다.
  자세한 방법은 MY_SETUP_CHECKLIST.md 참고.
-->"""
    return f"""
<script async src="https://www.googletagmanager.com/gtag/js?id={GA_MEASUREMENT_ID}"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{ dataLayer.push(arguments); }}
  gtag('js', new Date());
  gtag('config', '{GA_MEASUREMENT_ID}');
</script>"""


def _adsense_head_snippet() -> str:
    if not ADSENSE_CLIENT_ID:
        return """
<!--
  구글 애드센스: 승인 완료 후 발급받은 클라이언트 ID(ca-pub-로 시작)를
  GitHub 저장소 Settings → Actions → Variables의 ADSENSE_CLIENT_ID에 등록하면
  다음 자동 발행부터 이 자리에 실제 코드가 들어간다. 개별 광고 자리(.ad-slot)를
  활성화하려면 ADSENSE_SLOT_TOP / ADSENSE_SLOT_MID / ADSENSE_SLOT_BOTTOM도
  함께 등록할 것. 자세한 방법은 MY_SETUP_CHECKLIST.md 참고.
-->"""
    return f"""
<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={ADSENSE_CLIENT_ID}" crossorigin="anonymous"></script>"""


def _ad_slot(position: str) -> str:
    slot = ADSENSE_SLOTS.get(position, "")
    # top은 히어로 바로 아래, 스크롤 없이(또는 아주 조금만 스크롤해서) 보이는
    # 자리라 PC·모바일 가리지 않고 가장 많은 사람이 보는 위치다. 사이드
    # 레일(_ad_side)은 넓은 화면에서만 보여서 모바일 비중이 큰 트래픽에서는
    # 오히려 top보다 노출이 훨씬 적다 — 그래서 top을 시각적으로도 강조한다.
    css_class = "ad-slot prominent" if position == "top" else "ad-slot"
    if ADSENSE_CLIENT_ID and slot:
        return f"""<div class="{css_class}">
  <ins class="adsbygoogle" style="display:block;width:100%" data-ad-client="{ADSENSE_CLIENT_ID}" data-ad-slot="{slot}" data-ad-format="auto" data-full-width-responsive="true"></ins>
  <script>(adsbygoogle = window.adsbygoogle || []).push({{}});</script>
</div>"""
    return ""


def _ad_side(position: str) -> str:
    """본문 좌우의 사이드 레일 광고. 넓은 화면에서만 보이고(모바일은
    docs/css/style.css의 미디어 쿼리로 숨김), 슬롯이 없으면 빈 자리만 잡는다."""
    slot = ADSENSE_SLOTS.get(position, "")
    if ADSENSE_CLIENT_ID and slot:
        inner = f"""<ins class="adsbygoogle" style="display:inline-block;width:160px;height:600px" data-ad-client="{ADSENSE_CLIENT_ID}" data-ad-slot="{slot}"></ins>
  <script>(adsbygoogle = window.adsbygoogle || []).push({{}});</script>"""
    else:
        inner = ""
    return f'<aside class="side-rail {position}">{inner}</aside>'


def render_affiliate_banner(position: str = "bottom") -> str:
    """제휴 상품 영역. 쿠팡파트너스 위젯 값(COUPANG_TRACKING_CODE +
    COUPANG_WIDGET_ID_TOP/BOTTOM)이 있으면 클릭 없이 상품이 바로 보이는
    캐러셀 위젯을 낸다. 위젯 값이 없고 단순 링크(AFFILIATE_BANNER_URL)만
    있으면 기존처럼 클릭형 배너를, 둘 다 없으면 빈 문자열을 반환한다 —
    애드센스와 같은 "값 채우기 전엔 조용히 숨김" 패턴."""
    widget_id = COUPANG_WIDGET_IDS.get(position, "")
    if COUPANG_TRACKING_CODE and widget_id:
        return f"""<div class="related-site coupang-widget">
  <script src="https://ads-partners.coupang.com/g.js"></script>
  <script>
    new PartnersCoupang.G({{"id":{widget_id},"template":"carousel","trackingCode":"{COUPANG_TRACKING_CODE}","width":"680","height":"140"}});
  </script>
  <div class="affiliate-disclosure">{escape(AFFILIATE_DISCLOSURE)}</div>
</div>"""
    if AFFILIATE_BANNER_URL:
        text = AFFILIATE_BANNER_TEXT or "추천 상품 보러 가기"
        return f"""<div class="related-site">
  <span class="icon">🛍️</span>
  <div class="txt"><strong>{escape(text)}</strong><span>{escape(AFFILIATE_DISCLOSURE)}</span></div>
  <a class="btn-secondary" href="{escape(AFFILIATE_BANNER_URL)}" target="_blank" rel="noopener sponsored">바로가기</a>
</div>"""
    return ""


def _onesignal_snippet() -> str:
    if not ONESIGNAL_APP_ID:
        return ""
    return f"""
<script src="https://cdn.onesignal.com/sdks/web/v16/OneSignalSDK.page.js" defer></script>
<script>
  window.OneSignalDeferred = window.OneSignalDeferred || [];
  OneSignalDeferred.push(function(OneSignal) {{
    OneSignal.init({{ appId: "{ONESIGNAL_APP_ID}" }});
  }});
</script>"""


def render_subscribe_box() -> str:
    """브라우저 알림과 구독자 직접 신청용 RSS. 수신자 정보는 받지 않는다."""
    chat = ('<a href="{}" target="_blank" rel="noopener noreferrer" style="font-size:.92rem;text-decoration:underline">카카오톡 오픈채팅 참여</a>'.format(escape(KAKAO_OPENCHAT_URL))
            if KAKAO_OPENCHAT_URL.startswith("https://open.kakao.com/") else "")
    return """<section class="subscribe-box" aria-labelledby="bh-alert-title" style="text-align:left;padding:1.2rem;line-height:1.65">
  <strong id="bh-alert-title" style="font-size:1.1rem">새 공고를 하루 한 번 모아 보세요</strong>
  <p style="margin:5px 0 12px">평일 새 글이 발행되면 공고를 한 건으로 묶어 알려 드립니다. 중복 알림을 피하려면 디스코드, 이메일, 휴대폰 앱, 브라우저 중 하나만 선택하세요.</p>
  <div style="display:flex;align-items:center;flex-wrap:wrap;gap:10px">
    <button id="bh-alert-button" type="button" class="btn-primary" style="font:inherit;cursor:pointer;min-height:44px">이 브라우저에서 알림 켜기</button>
    <a id="bh-discord-join" href="https://discord.gg/yKzXvwUzB" target="_blank" rel="noopener noreferrer" style="font-size:.95rem;font-weight:600;text-decoration:underline;display:inline-flex;align-items:center;min-height:44px">디스코드로 새 공고 받기</a>
    __CHAT__
  </div>
  <p id="bh-discord-note" style="margin:6px 0;font-size:.9rem">디스코드에 참여한 뒤 #오늘의-지원금 채널의 알림에서 ‘모든 메시지’를 선택하세요. 사이트를 닫아도 새 공고를 확인할 수 있습니다.</p>
  <p id="bh-alert-status" aria-live="polite" style="margin:8px 0 0;font-size:.9rem"></p>
  <p style="margin:4px 0 9px;font-size:.88rem">브라우저 알림은 이 사이트를 열어 둔 브라우저에서만 작동합니다. 이 기기에 알림 설정과 발행일을 저장합니다. 사이트 데이터를 지우면 설정과 기록이 초기화됩니다.</p>
  <details id="bh-phone" style="border-top:1px solid currentColor;padding:10px 0;margin-top:4px">
    <summary style="cursor:pointer;font-weight:600">사이트를 닫아도 휴대폰에서 받기</summary>
    <p style="margin:.55em 0">무료 RSS 앱에서 한 번만 등록하세요. 앱이 새 글을 확인할 때 알림을 표시합니다. 휴대폰의 절전 설정과 동기화 간격에 따라 늦어질 수 있습니다.</p>
    <ol style="margin:0;padding-left:1.35rem">
      <li>Android는 <a href="https://f-droid.org/en/packages/com.nononsenseapps.feeder/" target="_blank" rel="noopener noreferrer">Feeder</a>, iPhone은 <a href="https://apps.apple.com/kr/app/id1480640210" target="_blank" rel="noopener noreferrer">NetNewsWire</a>에서 기기 저장 방식을 선택하세요.</li>
      <li><a href="/benefit-hunter/benefit-hunter.opml" download="benefit-hunter.opml" style="text-decoration:underline">지원금헌터 구독 파일 받기</a>를 눌러 앱의 OPML 가져오기로 여세요. 직접 등록할 때는 아래 이메일·RSS 메뉴의 주소 하나만 사용하세요.</li>
      <li>앱에서 지원금헌터의 새 글 알림과 백그라운드 갱신을 허용하세요. 해지하려면 앱에서 해당 구독을 삭제하세요.</li>
    </ol>
    <p style="font-size:.9rem;margin:.55em 0 0">같은 소식을 두 번 받지 않으려면 이메일이나 브라우저 알림과 함께 신청하지 마세요.</p>
  </details>
  <details style="border-top:1px solid currentColor;padding-top:8px">
    <summary style="cursor:pointer;font-weight:600">이메일로 받기 · RSS 구독하기</summary>
    <p style="margin:.6em 0">사이트를 닫아도 소식을 받으려면 아래 주소를 RSS 앱이나 이메일 구독 서비스에 한 번 등록하세요.</p>
    <label for="bh-feed-url" style="font-size:.9rem">하루 한 건 RSS 주소</label>
    <input id="bh-feed-url" type="text" readonly value="https://smilemaskl.github.io/benefit-hunter/daily.xml" style="box-sizing:border-box;width:100%;border:1px solid #8796a8;border-radius:6px;background:#fff;color:#142c43;font:inherit;padding:8px;margin:.25em 0">
    <p style="margin:.55em 0"><button type="button" id="bh-feed-copy" hidden style="font:inherit;cursor:pointer;min-height:40px;border:1px solid #365577;background:#fff;color:#14375b;border-radius:6px;padding:6px 12px">주소 복사</button> <a target="_blank" rel="noopener noreferrer" href="https://blogtrottr.com/">Blogtrottr에서 이메일 구독</a> · <a href="/benefit-hunter/daily.xml">RSS 열기</a></p>
    <p style="font-size:.9rem;margin:0">Blogtrottr의 Feed URL 칸에 위 주소를 붙여 넣고 본인 이메일을 입력하세요. Schedule에서 As soon as possible을 선택하고 Feed Me를 누른 뒤 확인 메일에서 신청을 마치세요. 광고가 포함된 Free 옵션은 무료입니다. 받은 메일 하단에서 구독을 해지할 수 있습니다. 지원금헌터는 이 과정에서 이메일 주소를 받지 않습니다.</p>
    <p style="font-size:.9rem">Slack에서 받으려면 RSS 앱이 설치된 채널에서 <code>/feed list</code>로 기존 등록을 확인하세요. 등록된 적이 없다면 <code style="overflow-wrap:anywhere">/feed subscribe https://smilemaskl.github.io/benefit-hunter/daily.xml</code>을 한 번 입력하세요.</p>
  </details>
</section>
<script defer src="/benefit-hunter/daily-alert.js"></script>""".replace("__CHAT__", chat)


def nav_links(prefix: str = "") -> str:
    """상단 메뉴. prefix는 docs/ 기준 상대경로 보정값 — docs/index.html은 "",
    docs/archive/YYYY-MM-DD.html은 "../" (예전엔 같은 HTML을 archive/에도 그대로
    저장해서 css/js/메뉴 링크가 전부 archive/css/... 로 깨졌다. canonical이
    아카이브 쪽이라 검색엔진·애드센스 심사도 깨진 페이지를 보게 됐었다)."""
    return f"""<a href="{prefix or './'}">최신 발행분</a>
      <a href="{prefix}archive/">아카이브·검색</a>
      <a href="{prefix}guide.html">신청 가이드</a>
      <a href="{prefix}widget.html">위젯 심기</a>
      <a href="{prefix}about.html">소개</a>"""


NAV_LINKS = nav_links()
ARCHIVE_NAV_LINKS = nav_links("../")

# 애드센스 "가치 없는 콘텐츠" 반려 대응 — 공고 목록(외부 데이터)만 있는 얇은
# 페이지가 되지 않도록, 매일 페이지에 운영자가 직접 쓴 이용 안내를 함께 싣는다.
# 더 자세한 내용은 정적 파일 docs/guide.html, docs/about.html (자동 덮어쓰기 안 됨).
SITE_GUIDE_HTML = """<section class="guide-article">
  <h2>지원금헌터 이용 안내</h2>
  <p>지원금헌터는 정부 공식 창구인 <strong>기업마당(bizinfo.go.kr)</strong>과 <strong>K-Startup(k-startup.go.kr)</strong>에 올라오는 지원사업 공고를 매일 아침 자동으로 모아, <strong>마감이 가까운 순서</strong>로 정리해 보여 주는 무료 서비스입니다. 수백 건의 공고를 일일이 확인하지 않아도 "이번 주에 놓치면 안 되는 공고"를 한눈에 볼 수 있습니다.</p>
  <ul>
    <li><strong>D-day 배지</strong>: 빨간색은 3일 이내, 주황색은 일주일 이내 마감입니다. "⚠️"는 예산 소진 시 마감처럼 날짜가 정해지지 않은 공고로, 빨리 신청할수록 유리합니다.</li>
    <li><strong>태그</strong>: 예비창업·소상공인·청년 등 대상과 지역(📍)을 공고 제목과 기관명으로 자동 분류한 것입니다. 정확한 자격 요건은 반드시 원문 공고에서 확인하세요.</li>
    <li><strong>신청 방법</strong>: 공고 제목을 누르면 원문 페이지로 이동합니다. 신청은 지원금헌터가 아닌 해당 기관 사이트에서 직접 진행합니다.</li>
  </ul>
  <p>처음이라면 <a href="{prefix}guide.html">지원사업 신청 가이드</a>에서 공고 읽는 법, 준비 서류, 사업계획서 작성 요령, 지원금 사칭 사기 구별법을 먼저 확인해 보세요.</p>
</section>"""

# 이메일 클라이언트는 외부 스타일시트(<link>)를 대부분 무시하거나 잘라낸다.
# docs/css/style.css의 CSS 변수(var(--text) 등)도 구버전 Outlook 등에서
# 지원이 약해서, 이메일 전용으로 값을 하드코딩한 최소 <style> 블록을 따로 둔다.
EMAIL_STYLE = """<style>
  body { font-family: -apple-system, "Malgun Gothic", sans-serif; color:#191d28; }
  .section-title { font-size:1.05rem; font-weight:800; margin:24px 4px 14px; padding-bottom:8px; border-bottom:2px solid #191d28; }
  .digest-grid { display:block; }
  .digest-card { display:block; background:#fff; border:1px solid #e6e8ee; border-radius:14px; padding:16px 18px; margin-bottom:12px; color:#191d28; }
  .dday-badge { display:inline-block; font-size:.72rem; font-weight:800; padding:3px 9px; border-radius:999px; margin-bottom:8px; }
  .dday-badge.urgent { color:#dc2626; background:#fee2e2; }
  .dday-badge.soon { color:#d97706; background:#fef3c7; }
  .dday-badge.normal { color:#2563eb; background:#eef2ff; }
  .digest-card h3 { margin:0 0 6px; font-size:1rem; }
  .meta { margin:0; font-size:.82rem; color:#6b7280; }
  .tag-pill { display:inline-block; font-size:.7rem; font-weight:700; padding:2px 8px; border-radius:999px; background:#eef2ff; color:#2563eb; margin:0 4px 4px 0; }
  .digest-list { list-style:none; margin:0; padding:0; }
  .digest-list li { padding:10px 4px; border-bottom:1px solid #e6e8ee; font-size:.92rem; }
  .digest-list li a { color:#191d28; font-weight:600; }
</style>"""


def render_html(entries: list[dict], today: date, *, embeddable: bool = False, for_email: bool = False, asset_prefix: str = "") -> str:
    # asset_prefix: docs/archive/ 아래에 저장할 땐 "../" — css/js/메뉴 상대경로 보정용
    p = asset_prefix
    # entries는 이미 "날짜 있는 건 먼저, 마감 임박순"으로 정렬돼 있으므로
    # 앞쪽 TOP_N개를 그대로 잘라 쓰면 된다.
    top = entries[:TOP_N]

    if embeddable:
        # 위젯 페이지는 TOP3만 보여주는 초소형 버전 — 임베드용, 자체 광고는 없음
        top_html = "\n".join(render_digest_row(e) for e in top)
        page_url = f"{PAGES_URL}/" if PAGES_URL else "."
        return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<title>지원금헌터 위젯</title>
<meta name="robots" content="noindex, follow">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="css/style.css">
<style>body{{margin:0;padding:.6rem;font-size:.85rem}} main{{padding:0;max-width:none}} h1{{font-size:.95rem;margin:0 0 .6rem}}</style>
</head>
<body>
<h1>🎯 오늘의 마감임박 지원금 (지원금헌터)</h1>
<ul class="digest-list">{top_html or "<li>표시할 항목이 없습니다.</li>"}</ul>
<p style="font-size:.72rem;color:var(--text-sub)">Powered by <a href="{page_url}" target="_blank">지원금헌터</a></p>
</body></html>"""

    rest = entries[TOP_N:]
    domestic = [e for e in rest if "해외" not in e["tags"]]
    intl = [e for e in entries if "해외" in e["tags"]]
    top_html = "\n".join(render_digest_card(e) for e in top)
    rest_html = "\n".join(render_digest_row(e) for e in domestic)
    intl_html = "\n".join(render_digest_row(e) for e in intl)
    intl_section = f"""
<h2 class="section-title">🌐 국내 체류 외국인 창업가를 위한 영문 공고 ({len(intl)}건)</h2>
<ul class="digest-list">
{intl_html}
</ul>""" if intl else ""

    widget_link = f"{PAGES_URL}/widget.html" if PAGES_URL else "widget.html"
    page_url = f"{PAGES_URL}/" if PAGES_URL else ""
    # index.html과 archive/YYYY-MM-DD.html은 발행 당일엔 내용이 완전히 같다
    # (같은 html 문자열을 그대로 두 곳에 저장하기 때문). 검색엔진이 이걸
    # "중복 콘텐츠"로 보지 않도록, 영구적으로 안 바뀌는 아카이브 쪽 주소를
    # 정식 주소(canonical)로 지정한다 — index.html은 매일 내용이 바뀌는
    # "오늘자 미리보기", 아카이브가 그날의 진짜 permalink라는 개념.
    #
    # 2026-11-30 변경: 홈페이지(index.html)의 canonical이 매일 바뀌는 아카이브
    # 주소를 가리키면, 검색엔진은 홈페이지를 "그날 아카이브의 사본"으로 보고
    # 홈페이지 자체를 색인·순위에서 빼 버린다. 링크·클릭 신호도 하루짜리
    # 아카이브로 흩어져 쌓이지 않는다. 그래서 각 페이지가 자기 자신을
    # canonical로 갖도록 바꾼다 — 홈페이지는 "지원금" 검색어로 순위를 쌓는
    # 대표 주소, 아카이브는 날짜별 permalink.
    is_archive = asset_prefix == "../"
    archive_url = f"{page_url}archive/{today.isoformat()}.html" if page_url else f"archive/{today.isoformat()}.html"
    canonical_url = archive_url if is_archive else (page_url or "./")
    # 제목: 홈페이지는 날짜 대신 사람들이 실제로 검색하는 단어를 앞에 둔다
    # (날짜가 들어간 제목은 다음 날이면 낡아 보이고 검색어와도 안 맞는다).
    if is_archive:
        page_title = f"{today.isoformat()} 정부지원사업 마감임박 목록 | 지원금헌터"
    else:
        page_title = "정부지원금·지원사업 마감임박 모음 | 지원금헌터"
    top_title = top[0]["title"] if top else "오늘의 지원사업"
    # 예전 설명은 오늘의 TOP1 공고 하나로만 채워져서("마감임박 D-3: 성북구
    # 중장년 기술창업센터 입주기업...") 검색 결과에 특정 지역·업종 공고 하나만
    # 노출됐다 - "지원금" 같은 일반 검색에선 자기 상황과 안 맞아 보여 클릭률이
    # 떨어진다(실측 CTR 0.35%, 노출 287회/클릭 1회). 총 건수를 앞에 내세워
    # "다양한 공고가 모여 있다"는 걸 먼저 보여주고, TOP1은 구체성을 위한
    # 예시로만 뒤에 붙인다.
    if top:
        hook = f"D-{top[0]['days_left']} {top_title}" if top[0]["days_left"] is not None else top_title
        description = f"{today.isoformat()} 발행분 {len(entries)}건 중 마감임박 {len(top)}건 — {hook[:40]} 등. 원문에서 접수 시각과 신청 대상을 확인하세요."
    else:
        description = "지역과 신청 자격, 마감 시각을 확인하는 정부·지자체 지원사업 안내입니다."
    site_verification = (
        (f'<meta name="google-site-verification" content="{escape(GOOGLE_SITE_VERIFICATION)}">\n' if GOOGLE_SITE_VERIFICATION else "")
        + (f'<meta name="naver-site-verification" content="{escape(NAVER_SITE_VERIFICATION)}">\n' if NAVER_SITE_VERIFICATION else "")
    )
    json_ld = ""
    if not for_email and not embeddable and page_url:
        item_list = [
            {"@type": "ListItem", "position": i + 1, "url": e["detail_url"], "name": e["title"]}
            for i, e in enumerate(entries[:10])
        ]
        ld = {
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": f"지원금헌터 — {today.isoformat()}",
            "url": canonical_url,
            "description": description,
            "mainEntity": {"@type": "ItemList", "itemListElement": item_list},
        }
        json_ld = f'<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>'
    # SNS·카카오톡에 링크를 올렸을 때 큰 미리보기 이미지가 뜨게 하는 태그
    # (X는 이 태그만 있으면 글에 링크만 넣어도 이미지 카드를 자동으로 보여준다)
    og_image_url = f"{page_url}og-image.png" if page_url else ""
    og_tags = f"""
{site_verification}<link rel="canonical" href="{escape(canonical_url)}">
<meta property="og:title" content="{escape(page_title)}">
<meta property="og:description" content="{escape(description)}">
<meta property="og:type" content="website">
<meta property="og:locale" content="ko_KR">
<meta property="og:site_name" content="지원금헌터">
{f'<meta property="og:url" content="{escape(canonical_url)}">' if page_url else ''}
{f'<meta property="og:image" content="{escape(og_image_url)}">' if og_image_url else ''}
{f'<meta property="og:image:width" content="1200">' if og_image_url else ''}
{f'<meta property="og:image:height" content="630">' if og_image_url else ''}
{f'<meta name="twitter:card" content="summary_large_image">' if og_image_url else ''}
{f'<meta name="twitter:image" content="{escape(og_image_url)}">' if og_image_url else ''}
<link rel="alternate" type="application/rss+xml" title="지원금헌터 하루 한 건" href="{p}daily.xml">
<link rel="alternate" type="application/rss+xml" title="지원금헌터 RSS" href="{p}feed.xml">
{json_ld}""" if not for_email else ""
    subscribe_html = "" if (for_email or embeddable) else render_subscribe_box()
    css_link = EMAIL_STYLE if for_email else f'<link rel="stylesheet" href="{p}css/style.css">'
    head_extra = "" if for_email else _ga_snippet()
    if entries and not (for_email or embeddable or is_archive):
        head_extra += _adsense_head_snippet()
    # 2026-12-09: 날짜별 아카이브는 외부 공고 목록을 그대로 담은 페이지라 애드센스가
    # "가치가 별로 없는 콘텐츠"로 판단하는 주 원인이 된다. 검색 색인(noindex)과
    # 광고에서 모두 빼고, 사람이 지난 공고를 찾아보는 용도로만 남긴다.
    if is_archive and not for_email:
        head_extra = '\n<meta name="robots" content="noindex, follow">' + _ga_snippet()
    # 2026-09-28: 애드센스가 "가치가 별로 낮은 콘텐츠"로 반려 - 공고 목록 위주의
    # 얇은 본문에 광고가 5개(top/mid/bottom/좌우 사이드)나 붙어 광고 밀도가
    # 너무 높았던 게 원인으로 보인다. 재검토를 통과하려고 본문 맨 아래 1개만 남긴다.
    top_ad = ""
    mid_ad = ""
    bottom_ad = "" if (for_email or embeddable or is_archive or not entries) else _ad_slot("bottom")
    left_side = ""
    right_side = ""
    affiliate_html_top = "" if (for_email or embeddable) else render_affiliate_banner("top")
    affiliate_html_bottom = "" if (for_email or embeddable) else render_affiliate_banner("bottom")
    header_nav = "" if for_email else f"""<header>
  <div class="header-inner">
    <a class="logo" href="{p or './'}"><span class="logo-mark">🎯</span>지원금헌터</a>
    <nav>
      {nav_links(p)}
    </nav>
    <button id="themeToggle" class="theme-toggle" onclick="toggleTheme()" aria-label="다크모드 전환">🌙</button>
  </div>
</header>"""
    scripts = "" if for_email else f'<script src="{p}js/common.js"></script>'

    body_count = f"마감 임박 {len(top)}건 포함, 총 {len(entries)}건"
    soonest = top[0]["days_left"] if top and top[0]["days_left"] is not None else None
    giant = f"D-{soonest}" if soonest is not None else "NEW"
    urgent_count = sum(1 for e in entries if e["days_left"] is not None and e["days_left"] <= 3)
    startup_count = sum(1 for e in entries if "예비창업" in e["tags"])
    biz_count = sum(1 for e in entries if "소상공인" in e["tags"])
    intl_count = len(intl)

    quicknav = f"""<div class="quicknav">
      <a href="#top3"><span class="qicon">🔥</span>마감임박</a>
      <a href="#all"><span class="qicon">📂</span>전체공고</a>
      <a href="#intl"><span class="qicon">🌐</span>해외</a>
      <a href="{p}archive/"><span class="qicon">🔍</span>아카이브</a>
      <a href="{p}guide.html"><span class="qicon">📘</span>신청 가이드</a>
    </div>""" if intl_count else f"""<div class="quicknav">
      <a href="#top3"><span class="qicon">🔥</span>마감임박</a>
      <a href="#all"><span class="qicon">📂</span>전체공고</a>
      <a href="{p}archive/"><span class="qicon">🔍</span>아카이브</a>
      <a href="{p}guide.html"><span class="qicon">📘</span>신청 가이드</a>
    </div>"""

    hero = "" if for_email else f"""<section class="hero">
  <div class="hero-deco" aria-hidden="true">
    <svg class="blob-1" viewBox="0 0 200 200"><defs><linearGradient id="hg1" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#dc2626"/><stop offset="100%" stop-color="#7c3aed"/></linearGradient></defs><circle cx="100" cy="100" r="90" fill="url(#hg1)"/></svg>
    <svg class="blob-2" viewBox="0 0 200 200"><defs><linearGradient id="hg2" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#7c3aed"/><stop offset="100%" stop-color="#2563eb"/></linearGradient></defs><circle cx="100" cy="100" r="90" fill="url(#hg2)"/></svg>
  </div>
  <div class="hero-inner">
    <span class="hero-kicker">지원금헌터 · {today.isoformat()}</span>
    <div class="hero-giant">{giant}</div>
    <h1>발행일 기준 마감이 가까운 지원사업</h1>
    <p class="tagline">{escape(body_count)} · 기업마당·K-Startup 원문을 발행 때 수집</p>
    <div class="trust-badge on-dark"><span class="pulse-dot"></span> 평일에 자동으로 갱신합니다. 최신 발행일은 위 날짜를 확인하세요.</div>
    <div class="hero-actions">
      <button class="btn-primary" onclick="shareCurrentPage('마감이 가까운 지원사업 확인하기')">🔗 최신 발행분 공유하기</button>
      <a class="btn-secondary" href="{widget_link}">내 블로그에 위젯 심기</a>
    </div>
    {quicknav}
  </div>
</section>"""

    stat_bar = f"""<div class="stat-bar">
  <div class="stat-pill"><span class="num">{len(entries)}</span><span class="label">전체 공고</span></div>
  <div class="stat-pill"><span class="num">{urgent_count}</span><span class="label">D-3 이내</span></div>
  <div class="stat-pill"><span class="num">{startup_count}</span><span class="label">예비창업</span></div>
  <div class="stat-pill"><span class="num">{biz_count}</span><span class="label">소상공인</span></div>
  <div class="stat-pill"><span class="num">{intl_count}</span><span class="label">해외/영문</span></div>
</div>"""

    related_site = """<div class="related-site">
  <span class="icon">🧮</span>
  <div class="txt"><strong>같이 보면 좋은 사이트: SmileMaskL의 계산기</strong><span>연봉·퇴직금·육아휴직급여·재산세 계산기 — 지원금 받을 때 세금·수령액도 같이 확인하세요</span></div>
  <a class="btn-secondary" href="https://smilemaskl.github.io/" target="_blank" rel="noopener">바로가기</a>
</div>
<div class="related-site">
  <span class="icon">🛡️</span>
  <div class="txt"><strong>PulseGuard — 가벼운 PC 상태 감시 프로그램</strong><span>오래된 저사양 PC가 멈추기 전에 미리 알려주는 초경량 무료 프로그램</span></div>
  <a class="btn-secondary" href="https://smilemaskl.github.io/PulseGuard/" target="_blank" rel="noopener">바로가기</a>
</div>"""

    site_guide = SITE_GUIDE_HTML.replace("{prefix}", p)

    body_main = f"""<div class="page-shell">
{left_side}
<main>
<section aria-label="마감일 확인 방법" style="padding:1rem;margin:1rem 0;border:1px solid #afbac9;border-radius:12px">
  <h2 style="font-size:1.15rem;margin-top:0">마감일과 접수 완료를 따로 확인하세요</h2>
  <p>D-0은 위에 적힌 발행일에 마감하는 공고입니다. 지난 발행분을 보는 경우 이미 끝났을 수 있습니다. 관심 공고의 원문에서 접수 시간과 정정 공지를 먼저 확인하세요.</p>
  <p>예를 들어 16시 마감이라면 15시 50분에 임시 저장한 신청서만으로는 접수가 확인되지 않습니다. 제출 후 접수 번호나 완료 화면을 남기세요.</p>
  <a href="https://smilemaskl.github.io/benefit-hunter/guide.html#deadline">소재지와 업력 기준을 대조하는 예시 보기</a>
</section>
{affiliate_html_top}
{top_ad}
{stat_bar}
{subscribe_html}
<h2 class="section-title" id="top3">🔥 마감일이 가까운 공고 TOP {len(top)}</h2>
<div class="digest-grid">
{top_html or '<p>표시할 항목이 없습니다.</p>'}
</div>

{mid_ad}

<h2 class="section-title" id="all">📂 전체 공고 ({len(domestic)}건)</h2>
<ul class="digest-list">
{rest_html or "<li>추가 공고가 없습니다.</li>"}
</ul>
{f'<div id="intl">{intl_section}</div>' if intl_section else ""}
{site_guide}
{related_site}
{affiliate_html_bottom}
{bottom_ad}
</main>
{right_side}
</div>""" if not for_email else f"""
{top_ad}
<h2 class="section-title">🔥 마감일이 가까운 공고 TOP {len(top)}</h2>
<div class="digest-grid">
{top_html or '<p>표시할 항목이 없습니다.</p>'}
</div>
<h2 class="section-title">📂 전체 공고 ({len(domestic)}건)</h2>
<ul class="digest-list">
{rest_html or "<li>추가 공고가 없습니다.</li>"}
</ul>
{intl_section}"""

    footer = "" if for_email else f"""<footer>
  지원금헌터{f' · 문의/수신거부: {escape(CONTACT_EMAIL)}로 회신' if CONTACT_EMAIL else ''} ·
  <a href="{page_url or p}guide.html">신청 가이드</a> ·
  <a href="{page_url or p}about.html">소개</a> ·
  <a href="{page_url or p}privacy.html">개인정보처리방침</a>
</footer>"""
    footer_email = f'<p style="font-size:.75rem;color:#888">지원금헌터{f" · 문의/수신거부: {escape(CONTACT_EMAIL)}로 회신" if CONTACT_EMAIL else ""} · <a href="{page_url}privacy.html">개인정보처리방침</a> · 이 메일은 구독 신청하신 분께만 발송됩니다.</p>' if for_email else ""

    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>{escape(page_title)}</title>
<meta name="description" content="{escape(description)}">
<meta name="viewport" content="width=device-width, initial-scale=1">
{css_link}{og_tags}{head_extra}
{_onesignal_snippet()}
</head>
<body>
{header_nav}
{hero}
{body_main}
{footer_email}
{footer}
{scripts}
</body>
</html>"""


def render_rss(entries: list[dict], today: date) -> str:
    base = PAGES_URL or "https://example.github.io/benefit-hunter"
    items_xml = "\n".join(
        f"""    <item>
      <title>{escape(('[D-' + str(e['days_left']) + '] ') if e['days_left'] is not None else '')}{escape(e['title'])}</title>
      <link>{escape(e['detail_url'])}</link>
      <description>{escape(e['agency'])} · 마감 {escape(e['deadline_note'])}</description>
      <guid isPermaLink="false">{escape(e['detail_url'])}-{today.isoformat()}</guid>
    </item>"""
        for e in entries
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>지원금헌터 — {today.isoformat()}</title>
    <link>{escape(base)}/</link>
    <description>마감임박 정부·지자체 지원금·지원사업 데일리 큐레이션</description>
{items_xml}
  </channel>
</rss>"""


def _ics_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")


def render_ics(entries: list[dict]) -> str:
    events = []
    for e in entries:
        if not e["deadline"]:
            continue
        dt = e["deadline"].strftime("%Y%m%d")
        # Python 내장 hash()는 프로세스마다 값이 달라져서(해시 랜덤화) 같은
        # URL인데도 매일 실행마다 UID가 바뀌는 버그가 있었다 — 캘린더 앱은
        # UID로 "같은 일정의 갱신"을 판단하므로, 안 바뀌는 md5로 바꿔서
        # 아직 마감 안 된 같은 공고가 매일 새 일정으로 중복 추가되지 않게 한다.
        uid = f"{hashlib.md5(e['detail_url'].encode('utf-8')).hexdigest()}@benefit-hunter"
        summary = _ics_escape(f"[마감] {e['title']} ({e['agency']})")
        events.append(
            f"""BEGIN:VEVENT
UID:{uid}
DTSTAMP:{dt}T000000Z
DTSTART;VALUE=DATE:{dt}
SUMMARY:{summary}
URL:{e['detail_url']}
END:VEVENT"""
        )
    body = "\n".join(events)
    return f"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//benefit-hunter//deadlines//KO
CALSCALE:GREGORIAN
{body}
END:VCALENDAR"""


def render_email(entries: list[dict], today: date) -> tuple[str, str]:
    top = [e for e in entries if e["days_left"] is not None][:TOP_N]
    count = len(entries)
    subject = (
        f"[지원금헌터] 오늘 마감 D-{top[0]['days_left']}, {top[0]['title'][:20]} 외 {max(count - 1, 0)}건"
        if top else f"[지원금헌터] {today.isoformat()} 소식"
    )
    html = render_html(entries, today, for_email=True)  # 이메일 본문 — 구독 유도 박스/광고는 뺀다
    return subject, html


def update_search_index(entries: list[dict], today: date) -> None:
    """검색 인덱스(JSON)에 오늘자 항목을 누적한다. 아카이브 검색 페이지가 이 파일을 읽는다."""
    index_path = os.path.join(DOCS_DIR, "search-index.json")
    existing: list[dict] = []
    if os.path.exists(index_path):
        try:
            with open(index_path, encoding="utf-8") as f:
                existing = json.load(f)
        except (json.JSONDecodeError, OSError):
            existing = []  # 손상됐으면 새로 시작 — 검색 기능이 죽는 것보다 낫다

    existing = [row for row in existing if row.get("date") != today.isoformat()]  # 재실행 시 중복 방지
    for e in entries:
        existing.append({
            "date": today.isoformat(),
            "title": e["title"],
            "agency": e["agency"],
            "url": e["detail_url"],
            "tags": e["tags"],
        })

    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(existing, f, ensure_ascii=False)


def render_archive_index() -> str:
    # 2026-12-10: 검색 결과가 스크립트로만 채워져 HTML 본문이 비어 있으므로
    #   광고를 두지 않고(콘텐츠 없는 화면의 광고 = 애드센스 정책 위반 위험) noindex 처리한다.
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>지원금헌터 — 지난 발행 검색</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,follow">
<link rel="stylesheet" href="../css/style.css">
</head>
<body>
{_onesignal_snippet()}
<header>
  <div class="header-inner">
    <a class="logo" href="../"><span class="logo-mark">🎯</span>지원금헌터</a>
    <nav>
      {ARCHIVE_NAV_LINKS}
    </nav>
    <button id="themeToggle" class="theme-toggle" onclick="toggleTheme()" aria-label="다크모드 전환">🌙</button>
  </div>
</header>
<main>
<h2 class="section-title">지난 발행 검색</h2>
<input id="q" type="search" placeholder="예: 청년, 대구, 창업 ..." style="width:100%;padding:.7rem;font-size:1rem;border:1.5px solid var(--border);border-radius:10px;margin-bottom:1rem;background:var(--card-bg);color:var(--text)">
<ul class="digest-list" id="results"></ul>
</main>
<footer>지원금헌터 · <a href="../guide.html">신청 가이드</a> · <a href="../about.html">소개</a> · <a href="../privacy.html">개인정보처리방침</a></footer>
<script src="../js/common.js"></script>
<script>
  let data = [];
  fetch('../search-index.json').then(r => r.json()).then(d => {{ data = d; render(''); }});
  function render(query) {{
    const q = query.trim().toLowerCase();
    const filtered = q ? data.filter(row =>
      row.title.toLowerCase().includes(q) ||
      row.agency.toLowerCase().includes(q) ||
      (row.tags || []).some(t => t.toLowerCase().includes(q))
    ) : data;
    const ul = document.getElementById('results');
    ul.innerHTML = filtered.slice(0, 200).map(row =>
      `<li><span class="meta">${{row.date}}</span> — <a href="${{row.url}}" target="_blank" rel="noopener">${{row.title}}</a><div class="meta">${{row.agency}}</div></li>`
    ).join('') || '<li>결과가 없습니다.</li>';
  }}
  document.getElementById('q').addEventListener('input', e => render(e.target.value));
</script>
</body>
</html>"""


def render_sitemap(today: date) -> str:
    """공개 홈과 검색 가능한 안내 페이지에만 실제 수정일을 표시한다."""
    base = f"{PAGES_URL}/" if PAGES_URL else "https://smilemaskl.github.io/benefit-hunter/"
    urls = [(base, today, "daily", "1.0")]

    # 2026-12-09: 날짜별 아카이브(외부 공고 목록)는 noindex 처리했으므로 사이트맵에 넣지 않는다.

    # 2026-12-10: 아카이브 검색 페이지도 noindex라 사이트맵에서 뺀다.
    # 정적 페이지를 수정할 때만 갱신한다. 매일 공고 발행일로 바꾸지 않는다.
    static_updated = date(2026, 12, 29)
    urls.append((f"{base}guide.html", static_updated, "monthly", "0.7"))
    urls.append((f"{base}about.html", static_updated, "yearly", "0.3"))
    urls.append((f"{base}privacy.html", static_updated, "yearly", "0.2"))

    entries_xml = "\n".join(
        f"""  <url>
    <loc>{escape(loc)}</loc>
    <lastmod>{d.isoformat()}</lastmod>
    <changefreq>{freq}</changefreq>
    <priority>{prio}</priority>
  </url>"""
        for loc, d, freq, prio in urls
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{entries_xml}
</urlset>"""


def render_kakao_text(entries: list[dict], today: date, subject: str) -> str:
    """카카오톡 오픈채팅방에 매일 복사·붙여넣기용 평문 요약.

    카카오톡 알림톡/브랜드메시지 자동 발송은 건당 비용이 드는 유료
    서비스라(FEATURES_BACKLOG.md 참고) 무료 자동화에는 못 넣었다. 대신
    이 파일을 매일 자동으로 만들어 `docs/kakao-message.txt`로 공개해두면,
    운영자가 매일 아침 이 주소를 열어 복사한 뒤 오픈채팅방에 붙여넣기만
    하면 된다(완전 자동은 아니지만 10초 이내로 끝나는 반자동).
    """
    lines = [f"🎯 지원금헌터 — {subject}", ""]
    page_url = f"{PAGES_URL}/" if PAGES_URL else ""
    for e in entries[:TOP_N]:
        dday = f"D-{e['days_left']}" if e["days_left"] is not None else "⚠️"
        lines.append(f"[{dday}] {e['title']} ({e['agency']})")
        lines.append(f"  마감: {e['deadline_note']} · {e['detail_url']}")
    lines.append("")
    lines.append(f"전체 목록 보기: {page_url or './'}")
    return "\n".join(lines)


_COUPANG_HIDE_OPEN = "<!--COUPANG-HIDDEN "
_COUPANG_HIDE_CLOSE = " COUPANG-HIDDEN-->"
_COUPANG_BLOCK_RE = re.compile(
    r'<div class="related-site coupang-widget">.*?</div>\s*</div>', re.S
)
_COUPANG_HIDDEN_RE = re.compile(
    re.escape(_COUPANG_HIDE_OPEN) + r"(.*?)" + re.escape(_COUPANG_HIDE_CLOSE), re.S
)


def _toggle_old_coupang(text: str) -> str:
    """예전 아카이브에 박혀 있는 쿠팡 위젯을 현재 설정에 맞춘다.
    COUPANG_TRACKING_CODE가 비어 있으면(애드센스 심사 중) 위젯 블록을
    주석으로 감싸 숨기고, 값이 다시 등록되면 주석을 풀어 원래대로 보인다.
    이미 원하는 상태인 파일은 바뀌지 않으므로 매번 돌려도 안전하다."""
    if COUPANG_TRACKING_CODE:
        return _COUPANG_HIDDEN_RE.sub(lambda m: m.group(1), text)
    hidden_spans = [m.span() for m in _COUPANG_HIDDEN_RE.finditer(text)]

    def _hide(m: "re.Match[str]") -> str:
        if any(s <= m.start() < e for s, e in hidden_spans):
            return m.group(0)
        return _COUPANG_HIDE_OPEN + m.group(0) + _COUPANG_HIDE_CLOSE

    return _COUPANG_BLOCK_RE.sub(_hide, text)


_ADS_SCRIPT_RE = re.compile(r'\n?<script async src="https://pagead2\.googlesyndication\.com/[^"]*"[^>]*></script>')
_AD_SLOT_RE = re.compile(r'<div class="ad-slot[^"]*">\s*(?:<ins class="adsbygoogle".*?</ins>\s*<script>.*?</script>\s*|광고 영역[^<]*)</div>\n?', re.S)
_SIDE_AD_RE = re.compile(r'(<aside class="side-rail [^"]*">).*?(</aside>)', re.S)


def _strip_archive_ads(text: str) -> str:
    """아카이브 페이지에서 광고 코드를 빼고 noindex를 붙인다(여러 번 실행해도 안전)."""
    text = _ADS_SCRIPT_RE.sub("", text)
    text = _AD_SLOT_RE.sub("", text)
    text = _SIDE_AD_RE.sub(r"\1\2", text)
    if 'name="robots"' not in text:
        text = text.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n<meta name="robots" content="noindex, follow">', 1)
    return text


def repair_old_archives() -> int:
    """예전 버전이 만든 docs/archive/YYYY-MM-DD.html은 css/js/메뉴가 상대경로
    그대로라 스타일이 깨져 있다. 매 실행마다 "../" 보정을 적용한다 — 이미
    고쳐진 파일은 패턴이 안 맞아 그대로 두므로 여러 번 돌려도 안전하다."""
    fixes = [
        ('href="css/', 'href="../css/'),
        ('src="js/', 'src="../js/'),
        ('href="./"', 'href="../"'),
        ('href="archive/"', 'href="../archive/"'),
        ('href="widget.html"', 'href="../widget.html"'),
        ('href="feed.xml"', 'href="../feed.xml"'),
    ]
    if not os.path.isdir(ARCHIVE_DIR):
        return 0
    repaired = 0
    for fname in os.listdir(ARCHIVE_DIR):
        if not fname.endswith(".html") or fname == "index.html":
            continue
        path = os.path.join(ARCHIVE_DIR, fname)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        new_text = text
        for old, new in fixes:
            new_text = new_text.replace(old, new)
        new_text = _toggle_old_coupang(new_text)
        new_text = _strip_archive_ads(new_text)
        if new_text != text:
            with open(path, "w", encoding="utf-8") as f:
                f.write(new_text)
            repaired += 1
    return repaired


def main() -> None:
    today = today_kst()
    entries = build_entries(today)

    os.makedirs(DOCS_DIR, exist_ok=True)
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    html = render_html(entries, today)
    with open(os.path.join(DOCS_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    # 아카이브는 docs/archive/ 한 단계 아래라 css/js/메뉴 경로를 "../"로 보정해서 따로 렌더링
    with open(os.path.join(ARCHIVE_DIR, f"{today.isoformat()}.html"), "w", encoding="utf-8") as f:
        f.write(render_html(entries, today, asset_prefix="../"))
    repaired = repair_old_archives()
    if repaired:
        print(f"[build_digest] 예전 아카이브 {repaired}개 경로 보정")
    with open(os.path.join(ARCHIVE_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(render_archive_index())

    with open(os.path.join(DOCS_DIR, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write(render_sitemap(today))

    # IndexNow(네이버·Bing) 소유 검증용 키 파일 — notify_indexnow.py가 핑을
    # 보낼 때 이 파일이 실제로 공개돼 있어야 검색엔진이 신뢰한다.
    with open(os.path.join(DOCS_DIR, f"{INDEXNOW_KEY}.txt"), "w", encoding="utf-8") as f:
        f.write(INDEXNOW_KEY)

    with open(os.path.join(DOCS_DIR, "widget.html"), "w", encoding="utf-8") as f:
        f.write(render_html(entries, today, embeddable=True))

    with open(os.path.join(DOCS_DIR, "feed.xml"), "w", encoding="utf-8") as f:
        f.write(render_rss(entries, today))

    with open(os.path.join(DOCS_DIR, "deadlines.ics"), "w", encoding="utf-8") as f:
        f.write(render_ics(entries))

    update_search_index(entries, today)

    # 일일 RSS는 모든 날짜별 파일을 만든 뒤에만 갱신한다.
    from daily_feed import publish as publish_daily
    print("[daily_feed]", publish_daily())

    # 유료 구독자 맞춤 필터링(send_email_brevo.py)이 재사용할 원본 구조화 데이터.
    # date는 JSON으로 못 담으니 문자열로 바꿔서 저장한다.
    serializable = [{**e, "deadline": e["deadline"].isoformat() if e["deadline"] else None} for e in entries]
    with open(os.path.join(OUTPUT_DIR, "entries.json"), "w", encoding="utf-8") as f:
        json.dump(serializable, f, ensure_ascii=False)

    subject, email_html = render_email(entries, today)
    with open(os.path.join(OUTPUT_DIR, "subject.txt"), "w", encoding="utf-8") as f:
        f.write(subject)
    with open(os.path.join(OUTPUT_DIR, "email_body.html"), "w", encoding="utf-8") as f:
        f.write(email_html)

    # 카카오톡 오픈채팅방 반자동 공유용 — automation/output/은 커밋 안 되니
    # (gitignore) 사람이 매일 열어볼 수 있게 docs/에도 공개해둔다.
    with open(os.path.join(DOCS_DIR, "kakao-message.txt"), "w", encoding="utf-8") as f:
        f.write(render_kakao_text(entries, today, subject))

    print(f"[build_digest] {len(entries)}건 처리 완료 (기업마당+K-Startup). 제목: {subject}")
    log_success("build_digest", f"{len(entries)}건 처리 완료 (기업마당+K-Startup). 제목: {subject}")


if __name__ == "__main__":
    cleanup_old_logs()
    try:
        main()
    except Exception as e:
        log_error("build_digest", "다이제스트 생성 실패 (기업마당/K-Startup 수집 또는 페이지 생성 중 오류)", exc=e)
        raise
