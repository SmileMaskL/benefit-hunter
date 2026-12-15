/* Optional, same-browser daily notice. No service worker or remote push.
 * Load with <script src="/benefit-hunter/daily-alert.js" defer></script>.
 * Closing the site/browser stops checks. Clearing browser data resets deduplication.
 */
(() => {
  'use strict';
  const ORIGIN = 'https://smilemaskl.github.io';
  const BASE = '/benefit-hunter/';
  const ENABLED = 'bh.alert.enabled.v1';
  const FAILED = 'bh.alert.failed.v1.';
  const button = document.getElementById('bh-alert-button');
  const status = document.getElementById('bh-alert-status');
  if (!button || !status) return;
  status.setAttribute('aria-live', 'polite');
  let busy = false;
  let broken = false;
  let dbPromise;
  const today = () => new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
  const say = text => { status.textContent = text; };
  const storage = (key, value) => {
    try {
      if (value !== undefined) localStorage.setItem(key, value);
      return localStorage.getItem(key);
    } catch (_) {
      broken = true;
      say('브라우저 저장소를 사용할 수 없어 알림을 중단했습니다.');
      return null;
    }
  };
  const enabled = () => storage(ENABLED) === '1';
  function render() {
    const on = enabled();
    button.textContent = on ? '브라우저 알림 끄기' : '브라우저 알림 켜기';
    button.setAttribute('aria-pressed', String(on));
  }
  function fail(day) {
    storage(FAILED + day, '1');
    say('확인 중 오류가 발생하여 오늘은 다시 시도하지 않습니다.');
  }
  function openDB() {
    if (!dbPromise) dbPromise = new Promise((resolve, reject) => {
      const request = indexedDB.open('bh-daily-alert-v1', 1);
      request.onupgradeneeded = () => request.result.createObjectStore('claims');
      request.onerror = () => reject(new Error('storage'));
      request.onblocked = () => reject(new Error('blocked'));
      request.onsuccess = () => {
        const db = request.result;
        db.onversionchange = () => db.close();
        resolve(db);
      };
    });
    return dbPromise;
  }
  async function claim(day) {
    const db = await openDB();
    return new Promise((resolve, reject) => {
      const tx = db.transaction('claims', 'readwrite');
      const request = tx.objectStore('claims').add(true, day);
      let duplicate = false;
      request.onerror = event => {
        if (request.error && request.error.name === 'ConstraintError') {
          duplicate = true;
          event.preventDefault();
          event.stopPropagation();
        }
      };
      tx.oncomplete = () => resolve(!duplicate);
      tx.onabort = tx.onerror = () => reject(new Error('claim'));
    });
  }
  function valid(data, day) {
    if (!data || data.date !== day || typeof data.title !== 'string' ||
        !data.title.trim() || data.title.length > 200 || /[\x00-\x1f\x7f]/.test(data.title) ||
        !Number.isInteger(data.count) || data.count < 0 || data.count > 100000) return false;
    const expected = ORIGIN + BASE + 'archive/' + day + '.html';
    return data.id === expected && data.link === expected;
  }
  async function check() {
    const day = today();
    if (busy || broken || !enabled() || storage(FAILED + day) === '1') return;
    if (Notification.permission !== 'granted') {
      storage(ENABLED, '0'); render();
      say('알림 권한이 꺼져 있습니다. 버튼으로 설정을 확인해 주세요.');
      return;
    }
    busy = true;
    try {
      const response = await fetch(BASE + 'daily.json', {
        cache: 'no-store', credentials: 'omit', redirect: 'error', referrerPolicy: 'no-referrer'
      });
      if (!response.ok) throw new Error('fetch');
      const data = await response.json();
      if (data.date !== day) { say('오늘 새 소식을 기다리고 있습니다.'); return; }
      if (!valid(data, day)) throw new Error('invalid');
      if (!enabled() || broken || today() !== day || Notification.permission !== 'granted' ||
          storage(FAILED + day) === '1') return;
      if (!(await claim(day))) { say('이 브라우저에서 오늘 알림은 이미 처리했습니다.'); return; }
      // Never release a claim, even if display fails or permission changes here.
      if (!enabled() || broken || today() !== day || Notification.permission !== 'granted' ||
          storage(FAILED + day) === '1') return;
      const notice = new Notification(data.title, {
        body: '오늘 지원사업 공고 ' + data.count + '건을 확인해 보세요.',
        tag: 'bh-' + day, renotify: false
      });
      notice.onclick = () => { location.assign(data.link); notice.close(); };
      notice.onerror = () => fail(day);
      say('오늘 알림을 요청했습니다. 브라우저가 실제 표시를 제한할 수 있습니다.');
    } catch (_) { fail(day); }
    finally { busy = false; }
  }
  if (location.origin !== ORIGIN || !location.pathname.startsWith(BASE) ||
      !window.isSecureContext || !('Notification' in window) || !('indexedDB' in window)) {
    button.disabled = true;
    say('이 환경에서는 브라우저 알림을 사용할 수 없습니다.');
    return;
  }
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      if (broken) {
        storage(ENABLED, '0');
        say('저장소 오류로 이 페이지의 알림을 중단했습니다.');
        return;
      }
      if (enabled()) { storage(ENABLED, '0'); say('브라우저 알림을 껐습니다.'); }
      else {
        let permission = Notification.permission;
        // This is the only permission request, reached only by a button click.
        if (permission === 'default') permission = await Notification.requestPermission();
        if (permission === 'granted') {
          storage(ENABLED, '1');
          say('사이트가 열린 동안만 확인합니다. 브라우저를 닫으면 원격 알림은 오지 않습니다.');
          void check();
        } else say('알림을 허용하지 않았습니다. 브라우저 사이트 설정에서 변경할 수 있습니다.');
      }
    } catch (_) { fail(today()); }
    finally { render(); button.disabled = false; }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') void check();
  });
  window.addEventListener('storage', event => { if (event.key === ENABLED) render(); });
  render();
  if (!broken && enabled()) say('사이트가 열린 동안만 알림을 확인합니다. 브라우저를 닫으면 원격 알림은 오지 않습니다.');
  void check();
  setInterval(() => { void check(); }, 30 * 60 * 1000);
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
