'use strict';
// Shared by the popup (status.js) and the service worker (worker.js). No cookies are read here.
const MT = (() => {
  const HOST = 'com.mangat.library';
  const HEX = '[0-9a-f]';
  const UUID = HEX + '{8}-' + HEX + '{4}-' + HEX + '{4}-' + HEX + '{4}-' + HEX + '{12}';
  const ID = new RegExp('^' + UUID + '$');
  const PAGE = new RegExp('^https://mangadex[.]org/(title|chapter)/(' + UUID + ')(?:[/?#]|$)', 'i');
  const API = 'https://api.mangadex.org';
  const DEFAULTS = {theme: 'app', language: 'vi', limit: 200, gapMs: 1000};
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

  class MtError extends Error {
    constructor(code, message, status) {
      super(message || code);
      this.code = code;
      this.status = status || 0;
    }
  }

  const parsePage = url => {
    const m = PAGE.exec(typeof url === 'string' ? url : '');
    return m ? {kind: m[1].toLowerCase(), id: m[2].toLowerCase()} : null;
  };
  const chapterId = url => {
    const p = parsePage(url);
    return p && p.kind === 'chapter' ? p.id : null;
  };

  // Retry-After as seconds, as an HTTP date, or as a unix timestamp; otherwise exponential backoff.
  function retryDelay(header, attempt, now) {
    let ms = NaN;
    if (typeof header === 'string' && header.trim()) {
      const s = Number(header);
      if (Number.isFinite(s)) ms = s > 1e9 ? s * 1000 - (now || Date.now()) : s * 1000;
      else ms = Date.parse(header) - (now || Date.now());
    }
    if (!Number.isFinite(ms)) ms = 2000 * 2 ** attempt;
    return Math.min(60000, Math.max(1000, ms));
  }

  // Every API call from this context takes a slot at least `gap` ms after the previous one.
  let slot = 0;
  async function throttle(gap) {
    const now = Date.now();
    const at = Math.max(now, slot);
    slot = at + gap;
    if (at > now) await sleep(at - now);
  }

  async function apiGet(path, options) {
    const o = Object.assign({gap: 1000, retries: 3, timeout: 15000, onWait: null}, options);
    for (let attempt = 0; ; attempt++) {
      await throttle(o.gap);
      let response;
      try {
        response = await fetch(API + path, {credentials: 'omit', signal: AbortSignal.timeout(o.timeout)});
      } catch (e) {
        const timeout = e && (e.name === 'TimeoutError' || e.name === 'AbortError');
        throw new MtError(timeout ? 'timeout' : 'network');
      }
      if (response.status === 429 || response.status === 503) {
        if (attempt >= o.retries) throw new MtError('rate', '', response.status);
        const wait = retryDelay(response.headers.get('retry-after') || response.headers.get('x-ratelimit-retry-after'), attempt);
        if (o.onWait) o.onWait(wait, attempt + 1);
        await sleep(wait);
        continue;
      }
      if (!response.ok) throw new MtError('http', 'HTTP ' + response.status, response.status);
      return response.json();
    }
  }

  const pick = (titles, lang) => (titles && (titles[lang] || titles.vi || titles.en || Object.values(titles)[0])) || '';

  async function describeManga(id, options) {
    const r = (await apiGet('/manga/' + id + '?includes[]=cover_art',
      Object.assign({retries: 2, timeout: 8000}, options))).data;
    const a = r.attributes || {};
    const cover = (r.relationships || []).find(row => row.type === 'cover_art')?.attributes?.fileName;
    return {kind: 'title', id, mangaId: id, title: pick(a.title), titles: a.title,
      langs: a.availableTranslatedLanguages || [], cover};
  }

  async function describePage(p, options) {
    if (p.kind === 'title') return describeManga(p.id, options);
    const c = (await apiGet('/chapter/' + p.id + '?includes[]=scanlation_group&includes[]=manga',
      Object.assign({retries: 2, timeout: 8000}, options))).data;
    const rel = c.relationships || [];
    const manga = rel.find(x => x.type === 'manga') || {};
    const groups = rel.filter(x => x.type === 'scanlation_group').map(x => x.attributes && x.attributes.name).filter(Boolean);
    const a = c.attributes || {};
    const titles = manga.attributes?.title;
    return {kind: 'chapter', id: p.id, mangaId: manga.id || '', title: pick(titles), titles,
      chapter: a.chapter, volume: a.volume, chapterTitle: a.title || '', lang: a.translatedLanguage || '',
      group: groups.join(', '), langs: [], external: !!a.externalUrl};
  }

  const numberOf = v => {
    if (typeof v !== 'string' || !v.trim()) return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  };

  function chapterCount(items, group = '') {
    const numbers = new Set();
    for (const row of items) {
      if ((group && row.group !== group) || row.unavailable || row.isUnavailable) continue;
      const raw = typeof row.chapter === 'string' ? row.chapter.trim() : '';
      if (!/^[0-9]+(?:\.[0-9]+)?$/.test(raw)) continue;
      const [whole, fraction = ''] = raw.split('.');
      const decimal = fraction.replace(/0+$/, '');
      numbers.add(whole.replace(/^0+(?=[0-9])/, '') + (decimal ? '.' + decimal : ''));
    }
    return numbers.size;
  }

  async function syncChapterTotal(id) {
    if (typeof id !== 'string' || !ID.test(id)) return null;
    const result = await apiGet('/manga/' + id + '/aggregate', {retries: 0, timeout: 6500});
    if (result?.result !== 'ok' || !result.volumes || typeof result.volumes !== 'object') return null;
    const volumes = Object.values(result.volumes);
    if (volumes.some(volume => !volume?.chapters || typeof volume.chapters !== 'object')) return null;
    const rows = volumes.flatMap(volume => Object.values(volume.chapters));
    if (rows.some(row => !row || (row.chapter !== null && typeof row.chapter !== 'string'))) return null;
    const total = chapterCount(rows);
    const saved = await sendNative({kind: 'chapter-total', id, total}).then(() => true, () => false);
    return {total, saved};
  }

  function normalizeFeedItem(item) {
    const a = (item && item.attributes) || {};
    const groups = ((item && item.relationships) || []).filter(r => r.type === 'scanlation_group')
      .map(r => (r.attributes && r.attributes.name) || '').filter(Boolean);
    return {id: item.id, chapter: typeof a.chapter === 'string' ? a.chapter : null, volume: a.volume || null,
      title: a.title || '', pages: Number.isFinite(a.pages) ? a.pages : -1, external: !!a.externalUrl,
      lang: a.translatedLanguage || '', group: groups.join(', ')};
  }

  // Chooses chapters from a normalised feed. Skips external-only, empty and unnumbered releases
  // and keeps one release per chapter number (the first in feed order).
  function selectSeries(items, options) {
    const o = Object.assign({from: null, to: null, group: '', limit: 200}, options);
    const skipped = {external: 0, empty: 0, unnumbered: 0, outOfRange: 0, duplicate: 0, overLimit: 0};
    const seen = new Set();
    let rows = [];
    for (const it of items) {
      if (o.group && it.group !== o.group) continue;
      if (it.external) { skipped.external++; continue; }
      if (it.pages === 0) { skipped.empty++; continue; }
      const n = numberOf(it.chapter);
      if (n === null) { skipped.unnumbered++; continue; }
      if ((o.from !== null && n < o.from) || (o.to !== null && n > o.to)) { skipped.outOfRange++; continue; }
      if (seen.has(n)) { skipped.duplicate++; continue; }
      seen.add(n);
      rows.push(Object.assign({n}, it));
    }
    rows.sort((a, b) => a.n - b.n);
    if (rows.length > o.limit) {
      skipped.overLimit = rows.length - o.limit;
      rows = rows.slice(0, o.limit);
    }
    return {picked: rows, skipped};
  }

  async function fetchFeed(mangaId, lang, options) {
    const o = Object.assign({gap: 1000, max: 3000, onWait: null, onProgress: null}, options);
    const out = [];
    for (let offset = 0; offset < o.max; offset += 500) {
      const path = '/manga/' + mangaId + '/feed?limit=500&offset=' + offset + '&translatedLanguage[]=' +
        encodeURIComponent(lang) + '&includes[]=scanlation_group&order[chapter]=asc&order[volume]=asc';
      const r = await apiGet(path, {gap: o.gap, onWait: o.onWait});
      const data = r.data || [];
      for (const it of data) out.push(normalizeFeedItem(it));
      if (o.onProgress) o.onProgress(out.length, r.total || out.length);
      if (Number.isInteger(r.total) && offset + data.length >= r.total && (data.length || offset === 0)) {
        return {items: out, complete: true};
      }
      if (!data.length) break;
    }
    return {items: out, complete: false};
  }

  const clamp = (v, lo, hi, d) => {
    if (v === null || v === undefined || v === '') return d;
    const n = Math.round(Number(v));
    return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : d;
  };

  function cleanSettings(raw) {
    const r = raw && typeof raw === 'object' ? raw : {};
    const lang = typeof r.language === 'string' ? r.language.trim().toLowerCase() : '';
    return {
      theme: ['app', 'system', 'light', 'dark'].includes(r.theme) ? r.theme : DEFAULTS.theme,
      language: /^[a-z]{2,3}(-[a-z]{2,4})?$/.test(lang) ? lang : DEFAULTS.language,
      limit: clamp(r.limit, 10, 1000, DEFAULTS.limit),
      gapMs: clamp(r.gapMs, 500, 5000, DEFAULTS.gapMs)
    };
  }

  async function loadSettings() {
    try {
      const r = await chrome.storage.local.get('settings');
      return cleanSettings(r.settings);
    } catch (e) {
      return cleanSettings(null);
    }
  }
  const saveSettings = s => chrome.storage.local.set({settings: cleanSettings(s)});

  const nativeCode = text => /not found/i.test(text) ? 'host-missing'
    : /forbidden/i.test(text) ? 'host-forbidden'
    : /exit|disconnect/i.test(text) ? 'host-exited' : 'host-error';
  const isLibraryBusy = error => error?.message?.startsWith('Thư viện đang bận.');

  async function sendNative(message) {
    let reply;
    try {
      reply = await chrome.runtime.sendNativeMessage(HOST, message);
    } catch (e) {
      throw new MtError(nativeCode(String((e && e.message) || e)));
    }
    if (!reply || typeof reply !== 'object') throw new MtError('host-error');
    if (!reply.ok) {
      const text = String(reply.error || '');
      const oldHost = text.includes('Chỉ nhận link truyện') && (message.kind === 'status' || message.kind === 'batch');
      throw new MtError(oldHost ? 'host-old' : 'host-refused', text);
    }
    return reply;
  }

  function registerCommand() {
    const BS = String.fromCharCode(92);
    const win = typeof navigator !== 'undefined' && /win/i.test(navigator.platform || '');
    return win
      ? ['.venv', 'Scripts', 'python.exe'].join(BS) + ' ' + ['desktop_qt_ui', 'mangat_native.py'].join(BS) + ' --register-chrome'
      : '.venv/bin/python desktop_qt_ui/mangat_native.py --register-chrome';
  }

  function describe(e) {
    const code = (e && e.code) || 'unknown';
    const run = MTLocale.t('Trong thư mục runtime, chạy: ') + registerCommand();
    switch (code) {
      case 'host-missing': return {text: MTLocale.t('Chưa đăng ký host MangaT với trình duyệt này.'), fix: run};
      case 'host-forbidden': return {text: MTLocale.t('Host MangaT không nhận extension này (sai ID).'), fix: MTLocale.t('Nạp extension từ thư mục mangat_extension (có khóa cố định) rồi chạy lại. ') + run};
      case 'host-exited': return {text: MTLocale.t('Host MangaT dừng đột ngột.'), fix: MTLocale.t('Xem native-host.log trong thư mục dữ liệu MangaT hoặc chạy lại lệnh đăng ký. ') + run};
      case 'host-old': return {text: MTLocale.t('Host MangaT là bản cũ, chưa hỗ trợ hàng đợi.'), fix: MTLocale.t('Cập nhật runtime rồi đăng ký lại. ') + run};
      case 'host-refused': return {text: MTLocale.diagnostic(e?.message) || MTLocale.t('Host từ chối yêu cầu.'), fix: ''};
      case 'rate': return {text: MTLocale.t('MangaDex đang giới hạn tốc độ (429); đã chờ và thử lại nhưng vẫn bị chặn.'), fix: MTLocale.t('Đợi vài phút rồi thử lại, hoặc tăng khoảng nghỉ trong Cài đặt.')};
      case 'timeout': return {text: MTLocale.t('MangaDex không trả lời kịp.'), fix: MTLocale.t('Kiểm tra mạng rồi thử lại.')};
      case 'network': return {text: MTLocale.t('Không kết nối được tới MangaDex.'), fix: MTLocale.t('Kiểm tra mạng rồi thử lại.')};
      case 'http': return {text: MTLocale.t('MangaDex báo lỗi (') + (e.message || '') + ').', fix: ''};
      default: return {text: MTLocale.t('Lỗi không mong đợi.'), fix: ''};
    }
  }

  return {HOST, DEFAULTS, MtError, parsePage, chapterId, retryDelay, apiGet, describePage, describeManga,
    normalizeFeedItem, selectSeries, fetchFeed, chapterCount, syncChapterTotal,
    cleanSettings, loadSettings, saveSettings, sendNative, isLibraryBusy,
    nativeCode, registerCommand, describe, sleep};
})();
if (typeof module !== 'undefined') module.exports = MT;
