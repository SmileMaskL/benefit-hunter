/* salary-calculator의 js/common.js에서 다크모드·공유하기 로직만 그대로 가져왔다.
   완전히 브라우저 안에서만 동작하며 서버/외부 서비스를 쓰지 않는다. */

function toggleTheme() {
  const root = document.documentElement;
  const isDark = root.getAttribute("data-theme") === "dark";
  if (isDark) {
    root.removeAttribute("data-theme");
    try { localStorage.setItem("theme", "light"); } catch (e) {}
  } else {
    root.setAttribute("data-theme", "dark");
    try { localStorage.setItem("theme", "dark"); } catch (e) {}
  }
  updateThemeToggleIcon();
}

function updateThemeToggleIcon() {
  const btn = document.getElementById("themeToggle");
  if (!btn) return;
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  btn.textContent = isDark ? "☀️" : "🌙";
}

document.addEventListener("DOMContentLoaded", updateThemeToggleIcon);

function shareCurrentPage(message) {
  const url = window.location.href;
  if (document.querySelector(".hero[data-previous-edition]")) {
    message = "지원금헌터 최신 발행 공고를 확인하세요";
  }
  if (document.querySelector(".hero[data-previous-edition]")) message = document.title;
  const shareData = { title: document.title, text: message || document.title, url };
  if (navigator.share) {
    navigator.share(shareData).catch(function () {});
    return;
  }
  try {
    navigator.clipboard.writeText(url);
    alert("링크를 복사했습니다. 원하는 곳에 붙여넣어 공유하세요!");
  } catch (e) {
    prompt("아래 링크를 복사해서 공유하세요:", url);
  }
}

// Search the already rendered edition. A date mentioned in a title, an opening
// date or a rolling deadline must never be interpreted as a closing date.
function digestDeadline(meta) {
  const match = / · 마감 (?:\d{4}-\d{2}-\d{2} ~ )?(\d{4}-\d{2}-\d{2})(?: ([01]\d|2[0-3]):([0-5]\d))? · [^·]+$/.exec(meta);
  if (!match) return null;
  const day = Date.parse(match[1] + "T00:00:00Z");
  if (!Number.isFinite(day) || new Date(day).toISOString().slice(0, 10) !== match[1]) return null;
  // Include the displayed minute, or the whole Korean calendar day if untimed.
  const minute = match[2] ? Number(match[2]) * 60 + Number(match[3]) : 1439;
  return { day, until: day + (minute + 1 - 540) * 60000 };
}

document.addEventListener("DOMContentLoaded", function initDigestFilter() {
  const canonical = document.querySelector('link[rel="canonical"]');
  const first = document.querySelector("main #top3");
  const hero = document.querySelector(".hero");
  if (!first || !hero || !canonical || canonical.href !== "https://smilemaskl.github.io/benefit-hunter/") return;
  const issued = hero.querySelector(".hero-kicker").textContent.match(/\d{4}-\d{2}-\d{2}/)?.[0];
  const groups = Array.from(document.querySelectorAll("main .digest-grid, main .digest-list"), list => {
    const heading = list.previousElementSibling;
    const items = Array.from(list.children).filter(el => el.querySelector(".meta")).map(el => {
      const meta = el.querySelector(".meta").textContent.trim();
      const tags = Array.from(el.querySelectorAll(".tag-pill"), tag => tag.textContent);
      const title = el.querySelector("h3, a").textContent;
      return {
        el, badge: el.querySelector(".dday-badge"), deadline: digestDeadline(meta),
        link: (el.matches("a") ? el : el.querySelector("a")).href,
        text: [title, meta.split(" · 마감 ")[0], ...tags].join(" ").normalize().toLowerCase()
      };
    });
    return { heading, list, items, label: heading.textContent.replace(/\s*\([\d,]+건\)$/, "") };
  });
  const items = groups.flatMap(group => group.items);
  if (!items.length || !issued) return;
  // An international entry can also appear in the featured section.
  const total = new Set(items.map(item => item.link)).size;
  const panel = document.createElement("section");
  panel.className = "digest-filter";
  panel.setAttribute("role", "search");
  panel.setAttribute("aria-label", "이번 발행 공고 찾기");
  panel.innerHTML = `
    <div class="filter-line">
      <label for="digest-query">공고 찾기</label>
      <input id="digest-query" type="search" autocomplete="off" maxlength="120"
             placeholder="제목, 기관, 지역 또는 대상" spellcheck="false">
      <button type="button">초기화</button>
    </div>
    <div class="filter-options">
      <label><input type="checkbox"> 마감 지난 공고 숨기기</label>
      <span role="status" aria-atomic="true"></span>
    </div>
    <small>한국 시간 기준입니다. 마감일이 정해지지 않은 공고는 계속 표시합니다.</small>`;
  first.before(panel);
  const query = panel.querySelector("#digest-query");
  const hide = panel.querySelector('[type="checkbox"]');
  const status = panel.querySelector('[role="status"]');

  function filter() {
    const now = Date.now();
    const today = new Date(now + 540 * 60000).toISOString().slice(0, 10);
    const stale = issued < today;
    if (stale && !hero.hasAttribute("data-previous-edition")) {
      hero.setAttribute("data-previous-edition", "");
      hero.querySelector(".hero-giant").textContent = total + "건";
      hero.querySelector("h1").textContent = "최근 발행한 지원사업 공고";
      const weekend = [0, 6].includes(new Date(today + "T00:00:00Z").getUTCDay());
      hero.querySelector(".tagline").textContent = issued + " 발행본입니다. " +
        (weekend ? "주말에는 최근 평일 공고를 보여드립니다." : "오늘 발행분은 아직 반영되지 않았습니다.");
      hero.querySelector(".hero-actions button").textContent = "🔗 공고 모음 공유하기";
      const urgent = document.querySelector(".stat-pill:nth-child(2) .label");
      if (urgent) urgent.textContent = "발행 당시 D-3 이내";
    }
    const words = query.value.normalize().toLowerCase().split(/\s+/).filter(Boolean);
    const shown = new Set();
    for (const { heading, list, items, label } of groups) {
      let count = 0;
      for (const { el, badge, deadline, text, link } of items) {
        const expired = deadline && now >= deadline.until;
        if (deadline && badge) {
          const days = (deadline.day - Date.parse(today)) / 86400000;
          badge.textContent = expired ? "마감 지남" : "D-" + days;
          badge.className = "dday-badge " + (expired ? "expired" : days <= 3 ? "urgent" : days <= 7 ? "soon" : "normal");
        }
        el.hidden = (hide.checked && expired) || !words.every(word => text.includes(word));
        if (!el.hidden) { count++; shown.add(link); }
      }
      const name = heading === first ? (stale ? "🔥 발행 당시 마감임박" : "🔥 마감임박") : label;
      heading.textContent = name + " (" + count + "건)";
      list.hidden = !count;
    }
    const summary = shown.size ? "총 " + total + "건 중 " + shown.size + "건 표시"
      : "조건에 맞는 공고가 없습니다. 검색어를 바꾸거나 초기화해 보세요.";
    if (status.textContent !== summary) status.textContent = summary;
  }
  query.addEventListener("input", filter);
  hide.addEventListener("change", filter);
  panel.querySelector("button").addEventListener("click", () => {
    query.value = "";
    hide.checked = false;
    filter();
    query.focus();
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) filter(); });
  window.setInterval(() => { if (!document.hidden) filter(); }, 60000);
  filter();
});
