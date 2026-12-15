/* Optional browser-only notice; no service worker or remote push.
 * Closing the site stops checks. Clearing site data resets deduplication.
 * Existing v1 IDB claims are retained across upgrades.
 */
(() => {
  'use strict';
  const ORIGIN = 'https://smilemaskl.github.io';
  const BASE = '/benefit-hunter/';
  const ENABLED = 'bh.alert.enabled.v1';
  const LAST_READ = 'bh.alert.lastread.v2';
  const DONE = 'bh.alert.completed.v2';
  const INTERVAL = 30 * 60 * 1000;
  const DEADLINE = 20 * 1000;
  const button = document.getElementById('bh-alert-button');
  const status = document.getElementById('bh-alert-status');
  if (!button || !status) return;
  status.setAttribute('aria-live', 'polite');
  let active = null;
  let lastAttempt = null;
  const today = () => new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
  const say = text => { status.textContent = text; };
  const storage = (key, value) => {
    if (value !== undefined) localStorage.setItem(key, value);
    return localStorage.getItem(key);
  };
  const enabled = () => storage(ENABLED) === '1';
  function render() {
    try {
      const on = enabled();
      button.textContent = on ? '브라우저 알림 끄기' : '브라우저 알림 켜기';
      button.setAttribute('aria-pressed', String(on));
    } catch (_) { say('저장소를 사용할 수 없어 알림을 확인하지 못했습니다.'); }
  }
  function cancel(run) {
    if (!run || run.cancelled) return;
    run.cancelled = true;
    run.controller.abort();
    if (active === run) active = null;
  }
  function current(run) {
    return active === run && !run.cancelled && Date.now() - run.started < DEADLINE &&
      today() === run.day && enabled() && Notification.permission === 'granted';
  }
  function abortable(promise, run) {
    return new Promise((resolve, reject) => {
      const signal = run.controller.signal;
      const cleanup = () => signal.removeEventListener('abort', abort);
      const abort = () => { cleanup(); reject(new Error('cancelled')); };
      if (signal.aborted) { abort(); return; }
      signal.addEventListener('abort', abort, { once: true });
      Promise.resolve(promise).then(value => { cleanup(); resolve(value); }, error => { cleanup(); reject(error); });
    });
  }
  function openDB(run) {
    // Do not cache rejected promises or closed connections between checks.
    return new Promise((resolve, reject) => {
      const signal = run.controller.signal;
      let settled = false;
      const finish = (error, db) => {
        if (settled) { if (db) db.close(); return; }
        settled = true;
        signal.removeEventListener('abort', abort);
        if (error) reject(error); else resolve(db);
      };
      const abort = () => finish(new Error('cancelled'));
      if (signal.aborted) { abort(); return; }
      signal.addEventListener('abort', abort, { once: true });
      let request;
      try { request = indexedDB.open('bh-daily-alert-v1', 1); }
      catch (error) { finish(error); return; }
      request.onupgradeneeded = () => {
        if (!request.result.objectStoreNames.contains('claims')) request.result.createObjectStore('claims');
      };
      request.onerror = () => finish(new Error('storage'));
      request.onblocked = () => finish(new Error('blocked'));
      request.onsuccess = () => {
        const db = request.result;
        db.onversionchange = () => db.close();
        finish(null, db);
      };
    });
  }
  async function claim(run) {
    const db = await openDB(run);
    try {
      if (!current(run)) throw new Error('stale');
      return await new Promise((resolve, reject) => {
        const tx = db.transaction('claims', 'readwrite');
        const request = tx.objectStore('claims').add(true, run.day);
        const signal = run.controller.signal;
        let duplicate = false;
        let settled = false;
        const finish = (error, value) => {
          if (settled) return;
          settled = true;
          signal.removeEventListener('abort', abort);
          if (error) reject(error); else resolve(value);
        };
        const abort = () => {
          try { tx.abort(); } catch (_) { /* A committed claim must remain. */ }
          finish(new Error('cancelled'));
        };
        signal.addEventListener('abort', abort, { once: true });
        if (signal.aborted) { abort(); return; }
        request.onerror = event => {
          if (request.error && request.error.name === 'ConstraintError') {
            duplicate = true;
            event.preventDefault(); event.stopPropagation();
          }
        };
        tx.oncomplete = () => finish(null, !duplicate);
        tx.onabort = () => finish(new Error('claim'));
      });
    } finally { db.close(); }
  }
  function valid(data, day) {
    if (!data || data.date !== day || typeof data.title !== 'string' ||
        !data.title.trim() || data.title.length > 200 || /[\x00-\x1f\x7f]/.test(data.title) ||
        !Number.isInteger(data.count) || data.count < 0 || data.count > 100000) return false;
    const expected = ORIGIN + BASE + 'archive/' + day + '.html';
    return data.id === expected && data.link === expected;
  }
  function recent(record, day, now) {
    return record && record.day === day && Number.isFinite(record.at) &&
      now >= record.at && now - record.at < INTERVAL;
  }
  async function check() {
    const day = today(), now = Date.now();
    if (active) {
      if (active.day !== day || now - active.started >= DEADLINE) cancel(active);
      else return;
    }
    let run, timer;
    try {
      if (!enabled()) return;
      if (Notification.permission !== 'granted') {
        storage(ENABLED, '0'); render();
        say('알림 권한이 꺼져 있습니다. 버튼으로 설정을 확인해 주세요.');
        return;
      }
      if (storage(DONE) === day) {
        say('이 브라우저에서 오늘 알림은 이미 처리했습니다.'); return;
      }
      let previous = null;
      const savedRead = storage(LAST_READ);
      try { previous = JSON.parse(savedRead); } catch (_) { /* Ignore malformed timing only. */ }
      if (recent(lastAttempt, day, now) || recent(previous, day, now)) return;
      lastAttempt = { day, at: now };
      storage(LAST_READ, JSON.stringify(lastAttempt));
      run = { day, started: now, cancelled: false, controller: new AbortController() };
      active = run;
      timer = setTimeout(() => {
        if (active === run) {
          cancel(run);
          say('응답이 늦어 확인을 멈췄습니다. 30분 간격으로 다시 확인합니다.');
        }
      }, DEADLINE);
      const response = await abortable(fetch(BASE + 'daily.json', {
        cache: 'no-store', credentials: 'omit', redirect: 'error', referrerPolicy: 'no-referrer',
        signal: run.controller.signal
      }), run);
      if (!response.ok) throw new Error('fetch');
      const data = await abortable(response.json(), run);
      if (!current(run)) return;
      if (data && typeof data.date === 'string' && data.date !== day) {
        say('오늘 새 소식을 기다리고 있습니다.'); return;
      }
      if (!valid(data, day)) throw new Error('invalid');
      if (data.count === 0) { say('오늘 새 공고는 아직 없습니다. 30분 간격으로 다시 확인합니다.'); return; }
      const first = await claim(run);
      if (!current(run)) return;
      // Commit precedes display. Uncertain display never releases the claim.
      storage(DONE, day);
      if (!first) { say('이 브라우저에서 오늘 알림은 이미 처리했습니다.'); return; }
      const notice = new Notification(data.title, {
        body: '오늘 지원사업 공고 ' + data.count + '건을 확인해 보세요.',
        tag: 'bh-' + day, renotify: false
      });
      notice.onclick = () => { location.assign(data.link); notice.close(); };
      notice.onerror = () => {
        if (today() === day) say('표시 여부를 확인할 수 없어 오늘 알림은 다시 보내지 않습니다.');
      };
      say('오늘 알림을 요청했습니다. 브라우저가 실제 표시를 제한할 수 있습니다.');
    } catch (_) {
      if (!run || (active === run && !run.cancelled)) {
        say('확인하지 못했습니다. 30분 간격으로 다시 확인하며, 이미 처리한 알림은 다시 보내지 않습니다.');
      }
    } finally {
      if (timer !== undefined) clearTimeout(timer);
      if (run && active === run) active = null;
    }
  }
  if (location.origin !== ORIGIN || !location.pathname.startsWith(BASE) ||
      !window.isSecureContext || !('Notification' in window) || !('indexedDB' in window) ||
      !('AbortController' in window)) {
    button.disabled = true;
    say('이 환경에서는 브라우저 알림을 사용할 수 없습니다.');
    return;
  }
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      if (enabled()) {
        cancel(active); storage(ENABLED, '0'); say('브라우저 알림을 껐습니다.');
      } else {
        let permission = Notification.permission;
        // The only permission request requires this explicit click.
        if (permission === 'default') permission = await Notification.requestPermission();
        if (permission === 'granted') {
          storage(ENABLED, '1');
          say('사이트가 열린 동안만 확인합니다. 브라우저를 닫으면 원격 알림은 오지 않습니다.');
          void check();
        } else say('알림을 허용하지 않았습니다. 브라우저 사이트 설정에서 변경할 수 있습니다.');
      }
    } catch (_) { cancel(active); say('설정을 저장하지 못해 알림을 중단했습니다.'); }
    finally { render(); button.disabled = false; }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') void check();
  });
  window.addEventListener('storage', event => {
    if (event.key === ENABLED || event.key === null) {
      try { if (!enabled()) cancel(active); } catch (_) { cancel(active); }
      render();
    }
  });
  render();
  void check();
  setInterval(() => { void check(); }, INTERVAL);
})();

(() => {
  const copy = document.getElementById('bh-feed-copy');
  const field = document.getElementById('bh-feed-url');
  if (!copy || !field) return;
  copy.hidden = false;
  copy.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(field.value);
      copy.textContent = '복사 완료';
    } catch (_) {
      field.focus();
      field.select();
      copy.textContent = '선택한 주소를 복사하세요';
    }
  });
})();
