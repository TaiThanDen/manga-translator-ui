'use strict';
const $ = s => document.querySelector(s);
const state = {settings: {...MT.DEFAULTS}, page: null, info: null, snapshot: null, tabId: null, readerCatalog: null,
  work: null, workRequest: null, langs: null,
  languagesLoading: false, feed: [], feedComplete: false, loadedLang: '', loadingFeed: false,
  totalRequest: null, chapterTotal: null, picked: [], submittingBatch: false,
  loadingCuuCatalog: false, cuuCatalog: null, jobs: null, failures: 0, busy: false, timer: 0,
  download: null, submittingDownload: false, pollAgain: false};
const BATCH = 50;
const READER_RELEASES = 'reader-releases';
const COOLDOWN_MS = 30000;
const tabs = [...document.querySelectorAll('[role="tab"]')];
const languageNames = new Intl.DisplayNames(['vi'], {type: 'language', fallback: 'none'});

function el(tag, props, ...kids) {
  const n = document.createElement(tag);
  Object.assign(n, props || {});
  n.append(...kids);
  return n;
}
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', '#icon-' + name);
  svg.append(use);
  return svg;
}
function languageName(code) {
  try {
    const name = languageNames.of(code);
    return name ? name[0].toLocaleUpperCase('vi') + name.slice(1) : code;
  } catch {
    return code;
  }
}
function say(text, tone) {
  const n = $('#status');
  n.textContent = text;
  n.dataset.tone = tone || '';
}
function hint(text, button) {
  const n = $('#fix');
  n.replaceChildren(text || '');
  if (button) n.append(' ', button);
  n.hidden = !text && !button;
}
function setConn(ok, text) {
  const n = $('#conn');
  if (n.textContent !== text) n.textContent = text;
  n.dataset.ok = ok ? '1' : '0';
}
function fail(e) {
  const d = MT.describe(e);
  say(d.text, 'bad');
  hint(d.fix);
  if (e && /^host-/.test(e.code) && e.code !== 'host-refused') setConn(false, 'Mất kết nối');
}
const applyTheme = () => { document.documentElement.dataset.theme = state.settings.theme; };

// ---- popup navigation ----------------------------------------------------
function showTab(tab) {
  for (const item of tabs) {
    const selected = item === tab;
    item.setAttribute('aria-selected', String(selected));
    item.tabIndex = selected ? 0 : -1;
    document.getElementById(item.getAttribute('aria-controls')).hidden = !selected;
  }
  $('#content').scrollTop = 0;
  syncSeriesFooter();
  if (tab.id === 'seriesTab') {
    if (state.snapshot?.cuuManga) loadCuuCatalog();
    else loadLanguages();
  }
}

for (const [index, tab] of tabs.entries()) {
  tab.addEventListener('click', () => showTab(tab));
  tab.addEventListener('keydown', event => {
    const next = {ArrowLeft: (index + tabs.length - 1) % tabs.length,
      ArrowRight: (index + 1) % tabs.length, Home: 0, End: tabs.length - 1}[event.key];
    if (next === undefined) return;
    event.preventDefault();
    tabs[next].focus();
    showTab(tabs[next]);
  });
}

function showSettings(open) {
  $('#settingsButton').setAttribute('aria-expanded', String(open));
  $('#settingsBox').hidden = !open;
  $('#tabs').hidden = open;
  $('#workspace').hidden = open;
  $('#content').scrollTop = 0;
  syncSeriesFooter();
  $(open ? '#settingsBack' : '#settingsButton').focus();
}
$('#settingsButton').addEventListener('click', () => showSettings($('#settingsBox').hidden));
$('#settingsBack').addEventListener('click', () => showSettings(false));
$('#settingsBox').addEventListener('keydown', event => {
  if (event.key === 'Escape' && !event.defaultPrevented) showSettings(false);
});

// ---- sending -------------------------------------------------------------
function syncChapterTotal() {
  const id = state.info?.mangaId || state.snapshot?.mangaId
    || (state.page?.kind === 'title' ? state.page.id : '');
  if (!id || state.totalRequest) return;
  let saved = false;
  state.totalRequest = chrome.runtime.sendMessage({kind: 'sync-chapter-total', id}).then(reply => {
    if (reply) state.chapterTotal = reply.total;
    saved = !!reply?.saved;
    recompute();
  }).catch(() => {}).finally(() => {
    if (!saved) state.totalRequest = null;
  });
}

async function submit(message, label) {
  if (message.kind === 'title' || message.kind === 'chapter' || message.kind === 'pair') syncChapterTotal();
  if (message.kind === 'chapter') {
    if (state.submittingDownload) return;
    state.download = message;
    state.submittingDownload = true;
    say('');
    hint('');
    renderDownload([]);
    try {
      await MT.sendNative(message);
      setConn(true, 'Đã kết nối');
    } catch (e) {
      state.download = null;
      $('#chapterDownload').hidden = true;
      fail(e);
    } finally {
      state.submittingDownload = false;
      pollNow();
    }
    return;
  }
  try {
    const r = await MT.sendNative(message);
    if (r.duplicate) {
      const done = r.duplicate === 'done';
      say(done ? 'Mục này đã có trong thư viện (đã xử lý xong).' : 'Mục này đang chờ hoặc đang tải.', 'warn');
      hint(done ? 'Muốn tải lại từ đầu?' : '', done
        ? el('button', {type: 'button', className: 'retry', textContent: 'Tải lại',
          onclick: () => submit({...message, force: true}, label)})
        : null);
    } else {
      say('Đang chờ MangaT xử lý: ' + label + '. Theo dõi ở Hàng đợi bên dưới.');
      hint('');
    }
    setConn(true, 'Đã kết nối');
    pollNow();
  } catch (e) { fail(e); }
}

// ---- current page ---------------------------------------------------------
async function detectPage() {
  let tab = null;
  try { [tab] = await chrome.tabs.query({active: true, currentWindow: true}); } catch (e) { /* no tab */ }
  if (tab && tab.id >= 0) chrome.action.setBadgeText({tabId: tab.id, text: ''}).catch(() => {});
  if (!tab || !tab.url) {
    showPageNotice('Không đọc được địa chỉ tab.');
    return;
  }
  state.tabId = tab.id;
  state.page = MT.parsePage(tab.url);
  if (state.page?.kind === 'chapter') pollNow();
  if (!state.page) {
    const target = MTReader.describe(tab.url, tab.title);
    if (target) await showWebReader(target);
    else showPageNotice('Tab này không phải trang web.');
    return;
  }
  const [api, reader] = await Promise.allSettled([
    MT.describePage(state.page, {gap: state.settings.gapMs}),
    MTTab.inspect(tab.id, state.page)
  ]);
  if (reader.status === 'fulfilled') state.snapshot = reader.value;
  const tabTitle = MTTab.fromTabTitle(tab.title, state.page.kind);
  const fallback = {
    ...state.page, ...state.snapshot,
    title: state.snapshot?.primaryTitle || tabTitle.title || state.snapshot?.title || '',
    chapter: state.snapshot?.chapter || tabTitle.chapter || ''
  };
  const hasReaderInfo = fallback.title || fallback.chapter || fallback.mangaId || fallback.group;
  let notice = '';
  if (api.status === 'fulfilled') {
    state.info = {...api.value, title: api.value.title || fallback.title,
      chapter: api.value.chapter || fallback.chapter, mangaId: api.value.mangaId || fallback.mangaId};
    if (state.info.kind === 'title') state.work = state.info;
  } else {
    if (hasReaderInfo) state.info = fallback;
    const source = hasReaderInfo ? 'Thông tin lấy từ tab. ' : 'Không lấy được thông tin. ';
    notice = source + (api.reason?.status === 403 ?
      'API MangaDex từ chối yêu cầu của tiện ích (HTTP 403).' : MT.describe(api.reason).text);
  }
  renderPage(notice);
  if (!$('#seriesBox').hidden) loadLanguages();
  if (state.info?.mangaId) {
    if (state.info.kind === 'chapter' && api.status === 'fulfilled') loadWork().catch(() => {});
  }
  if (state.page.kind === 'chapter' && !state.info?.external &&
      !state.snapshot?.pages.length && !state.snapshot?.overLimit) {
    const target = MTReader.describe(tab.url, tab.title, {mangadexChapter: true});
    if (target) {
      const data = await MTReader.inspect(state.tabId, target).catch(() => null);
      if (data?.pages.length || data?.overLimit) addRenderedImport(target, data, state.info);
      else $('#actions').append(el('p', {className: 'hint', textContent: 'Chưa đọc được ảnh từ tab.'}));
    }
  }
}

function showPageNotice(text) {
  $('#pageInfo').replaceChildren(el('p', {className: 'hint', textContent: text}));
  $('#seriesUnavailable').textContent = 'Chưa thấy danh sách chương.';
}

async function showWebReader(target) {
  const data = await MTReader.inspect(state.tabId, target).catch(() => null);
  const snapshot = {...target, ...data, pages: data?.pages || []};
  state.snapshot = snapshot;
  const title = snapshot.title || target.name;
  const details = el('div', {className: 'page-meta'},
    el('p', {className: 'eyebrow', textContent: target.name}),
    el('h2', {className: 'page-title', textContent: title}));
  if (snapshot.chapter) details.append(el('p', {textContent: 'Chương ' + snapshot.chapter}));
  const cover = el('div', {className: 'cover'}, icon('layers'));
  if (snapshot.cover) {
    try {
      const url = new URL(snapshot.cover, target.url);
      if (url.protocol === 'https:' && !url.username && !url.password) {
        const image = el('img', {alt: '', referrerPolicy: 'no-referrer'});
        image.addEventListener('error', () => image.remove(), {once: true});
        image.src = url.href;
        cover.append(image);
      }
    } catch { /* malformed cover data from page */ }
  }
  $('#pageInfo').replaceChildren(cover, details);
  addRenderedImport(target, snapshot);
  if (!snapshot.pages.length && !snapshot.overLimit) {
    details.append(el('p', {className: 'hint',
      textContent: data ? 'Chưa nhận diện được ảnh trang truyện.' : 'Chưa đọc được nội dung tab.'}));
  }
  showWebChapters(snapshot);
  if (!$('#seriesBox').hidden && snapshot.cuuManga) loadCuuCatalog();
}

function showWebChapters(snapshot, note) {
  const fromApi = state.cuuCatalog !== null;
  const chapters = state.cuuCatalog ?? snapshot.chapters ?? [];
  const summary = fromApi ? chapters.length + ' chương · Cứu Truyện' :
    chapters.some(chapter => !chapter.navigation) ? 'Các chương trên trang' :
    chapters.length ? 'Điều hướng chương' : 'Chưa thấy danh sách chương.';
  $('#seriesUnavailable').textContent = note ? summary + ' · ' + note : summary;
  const links = chapters.map(chapter => el('li', {},
    el('a', {href: chapter.url, textContent: chapter.text, target: '_blank', rel: 'noopener noreferrer'})));
  if (!fromApi && snapshot.catalogUrl) {
    links.unshift(el('li', {}, el('a', {href: snapshot.catalogUrl, textContent: 'Mở danh sách chương của truyện',
      target: '_blank', rel: 'noopener noreferrer'})));
  }
  const list = $('#readerChapters');
  list.classList.toggle('series-chapters', fromApi);
  list.hidden = !links.length;
  list.replaceChildren(...links);
}

async function loadCuuCatalog() {
  const snapshot = state.snapshot;
  if (!snapshot?.cuuManga || state.loadingCuuCatalog || state.cuuCatalog !== null) return;
  state.loadingCuuCatalog = true;
  showWebChapters(snapshot, 'Đang lấy danh sách từ Cứu Truyện…');
  try {
    state.cuuCatalog = await MTReader.loadCatalog(state.tabId, snapshot);
    showWebChapters(snapshot);
  } catch (error) {
    const status = /^HTTP \d{3}$/.test(error.message) ? ' (' + error.message + ')' : '';
    showWebChapters(snapshot, 'Không lấy được danh sách từ Cứu Truyện' + status + '.');
    $('#seriesUnavailable').append(' ', el('button', {type: 'button', className: 'text-button',
      textContent: 'Thử lại', onclick: loadCuuCatalog}));
  } finally {
    state.loadingCuuCatalog = false;
  }
}

function workTitle() {
  return state.work?.title || state.info?.title ||
    (state.page.kind === 'title' ? 'Truyện ' : 'Chương ') + state.page.id.slice(0, 8) + '…';
}

function renderWork() {
  $('#pageTitle').textContent = workTitle();
  $('#seriesTitle').textContent = workTitle();
  const cover = state.work?.cover;
  const id = state.work?.mangaId || state.info?.mangaId;
  const candidates = [];
  if (typeof cover === 'string' && /^[a-z0-9._-]+$/i.test(cover) &&
      MT.parsePage('https://mangadex.org/title/' + id)?.id === id) {
    candidates.push('https://uploads.mangadex.org/covers/' + id + '/' + encodeURIComponent(cover) + '.256.jpg');
  }
  if (state.snapshot?.coverUrl && (!id || state.snapshot.mangaId === id)) {
    candidates.push(state.snapshot.coverUrl);
  }
  const frame = $('#pageCover');
  const urls = [...new Set(candidates)];
  const key = JSON.stringify([id, state.info?.title, urls]);
  if (frame.dataset.sources === key) return;
  frame.dataset.sources = key;
  renderCover(frame, key, urls).catch(() => {});
}

async function renderCover(frame, key, urls) {
  const show = src => new Promise(resolve => {
    if (!frame.isConnected || frame.dataset.sources !== key) return resolve(false);
    const image = el('img', {alt: 'Bìa truyện', referrerPolicy: 'no-referrer'});
    image.addEventListener('load', () => resolve(true), {once: true});
    image.addEventListener('error', () => { image.remove(); resolve(false); }, {once: true});
    const previous = frame.querySelector('img');
    if (previous) previous.replaceWith(image);
    else frame.append(image);
    image.src = src;
  });
  for (const url of urls) {
    if (await show(url)) return;
  }
  if (!frame.isConnected || frame.dataset.sources !== key) return;
  const response = await MT.sendNative({kind: 'cover', id: state.page.id, page: state.page.kind,
    mangaId: state.work?.mangaId || state.info?.mangaId, title: state.info?.title});
  if (/^data:image\/(?:jpeg|png|gif|webp);base64,[a-z0-9+/]+=*$/i.test(response.cover || '')) {
    await show(response.cover);
  }
}

function loadWork() {
  if (state.work) return Promise.resolve(state.work);
  if (!state.workRequest) {
    state.workRequest = MT.describeManga(state.info.mangaId, {gap: state.settings.gapMs}).then(work => {
      state.work = work;
      renderWork();
      return work;
    }).catch(error => {
      state.workRequest = null;
      throw error;
    });
  }
  return state.workRequest;
}

function renderPage(notice) {
  const p = state.page, i = state.info;
  const details = el('div', {className: 'page-meta'},
    el('p', {className: 'eyebrow', textContent: 'MangaDex'}),
    el('h2', {id: 'pageTitle', className: 'page-title'}));
  if (i?.kind === 'chapter') {
    const chapter = i.chapter ? 'Chương ' + i.chapter : '';
    const line = [i.volume && 'Tập ' + i.volume, chapter, i.lang && languageName(i.lang)].filter(Boolean).join(' · ');
    if (line) details.append(el('p', {textContent: line}));
    if (i.chapterTitle) details.append(el('p', {className: 'hint', textContent: i.chapterTitle}));
    if (i.group) details.append(el('p', {className: 'hint', textContent: 'Nhóm dịch · ' + i.group}));
    if (i.external) details.append(el('p', {className: 'external',
      textContent: 'Chương dẫn ra website ngoài; MangaT sẽ không tải được.'}));
  }
  if (notice) details.append(el('p', {className: 'external', textContent: notice}));
  $('#pageInfo').replaceChildren(el('div', {id: 'pageCover', className: 'cover'}, icon('layers')), details);
  renderWork();

  const row = $('#actions');
  $('#pairBox').hidden = false;
  const add = (text, graphic, role, label, primary) => row.append(el('button', {
    type: 'button', className: 'full-button ' + (primary ? 'primary' : 'secondary'),
    onclick: () => submit({kind: p.kind, id: p.id, role, metadata: meta()}, label)
  }, icon(graphic), text));
  if (p.kind === 'chapter') {
    add('Dịch chương này', 'translate', 'translate', 'chương cần dịch', true);
    add('Làm bản tham khảo', 'bookmark', 'reference', 'bản tham khảo');
    if (!i?.external) addTabImport(state.snapshot);
    $('#prefillPair').hidden = false;
    prefillPair(true);
  } else {
    add('Thêm truyện vào thư viện', 'bookmark', 'translate', 'truyện', true);
  }
  const canList = !!(i?.mangaId || readerFeed().length || state.snapshot?.catalogUrl);
  $('#seriesControls').hidden = !canList;
  $('#seriesUnavailable').hidden = canList;
  $('#seriesUnavailable').textContent = 'Chưa lấy được danh sách chương.';
  if (state.jobs) renderJobs(state.jobs);
}

function addTabImport(snapshot, readImage) {
  const count = snapshot?.pages.length;
  if (count) {
    const button = el('button', {type: 'button', className: 'full-button ' + (readImage ? 'primary' : 'secondary')},
      icon('download'), 'Nhập ' + count + ' ảnh từ tab');
    button.addEventListener('click', () => importFromTab(button, snapshot, readImage));
    $('#actions').append(button, el('p', {className: 'hint', textContent: 'Ảnh đã hiển thị trên trang đang mở.'}));
  } else if (snapshot?.overLimit) {
    $('#actions').append(el('p', {className: 'hint', textContent: 'Mỗi lần nhập từ tab hỗ trợ tối đa 100 ảnh.'}));
  }
}

function addRenderedImport(target, snapshot, info) {
  const readImage = async page => {
    const result = await MTReader.inspect(state.tabId, target, page);
    if (!result?.data) throw Error(result?.error || 'Trang đã thay đổi hoặc không đọc được ảnh.');
    return result.data;
  };
  addTabImport({...target, ...snapshot, title: info?.title || snapshot.title,
    chapter: info?.chapter || snapshot.chapter}, readImage);
}

async function importFromTab(button, snapshot, readImage) {
  button.disabled = true;
  try {
    if (!readImage) {
      if (!await MTTab.requestImages(snapshot.pages)) {
        say('Chrome chưa cấp quyền tải ảnh từ máy chủ của trang này.', 'warn');
        return;
      }
      const tab = await chrome.tabs.get(state.tabId);
      const page = MT.parsePage(tab.url);
      if (page?.kind !== 'chapter' || page.id !== snapshot.id) {
        say('Tab đã chuyển chương. Hãy mở lại popup trên chương muốn nhập.', 'warn');
        return;
      }
    }
    hint('');
    const result = await MTTab.sendImages(snapshot, state.info, (pageNumber, total) =>
      say('Đang gửi ảnh ' + pageNumber + '/' + total + ' sang MangaT…'), readImage);
    say('Đã nhập ' + result.pages + ' ảnh từ tab vào thư viện MangaT.', 'ok');
    pollNow();
  } catch (error) {
    say(error.message || 'Không thể gửi ảnh từ tab sang MangaT.', 'bad');
  } finally {
    button.disabled = false;
  }
}

function meta() {
  const i = state.info;
  return i?.mangaId ? {id: i.mangaId, titles: state.work?.titles || i.titles, cover: state.work?.cover} : null;
}

function prefillPair(quiet) {
  const i = state.info, p = state.page;
  if (!p || p.kind !== 'chapter') return;
  const url = 'https://mangadex.org/chapter/' + p.id;
  const lang = i && i.lang;
  const field = lang === 'en' ? $('#source') : $('#reference');
  if (!quiet || ((lang === 'en' || lang === 'vi') && !field.value)) field.value = url;
}
$('#prefillPair').addEventListener('click', () => prefillPair(false));

$('#pair').addEventListener('submit', event => {
  event.preventDefault();
  const source = MT.chapterId($('#source').value);
  const reference = MT.chapterId($('#reference').value);
  if (!source || !reference || source === reference) {
    say('Chọn hai link chương MangaDex khác nhau.', 'bad');
    return;
  }
  submit({kind: 'pair', id: source, role: 'translate', metadata: {reference}}, 'cặp Anh–Việt');
});

// ---- series ---------------------------------------------------------------
function readerFeed() {
  const work = state.info?.mangaId;
  const readerWork = state.snapshot?.mangaId;
  if (work && readerWork && work !== readerWork) return [];
  return state.snapshot?.releases?.length ? state.snapshot.releases : state.readerCatalog || [];
}

async function loadReaderFeed() {
  const snapshot = state.snapshot;
  if (!readerFeed().length && snapshot?.catalogUrl) {
    const work = state.info?.mangaId;
    if (work && new URL(snapshot.catalogUrl).pathname.split('/')[2] !== work) return [];
    state.readerCatalog = await MTTab.loadCatalog(state.tabId, snapshot).catch(() => []);
  }
  return readerFeed();
}

function showLanguages(langs) {
  state.langs = langs;
  const select = $('#sLang');
  const previous = select.value;
  const options = langs.map(lang => el('option', {value: lang,
    textContent: lang === READER_RELEASES ? 'Bản đang đọc' : languageName(lang)}));
  select.replaceChildren(...(options.length ? options : [el('option', {value: '', textContent: 'Không có dữ liệu'})]));
  const preferred = [previous, state.info?.lang, state.settings.language].find(lang => langs.includes(lang));
  if (preferred) select.value = preferred;
  if (select.value === READER_RELEASES) showSeriesFeed(readerFeed(), READER_RELEASES);
  else if (state.loadedLang && state.loadedLang !== select.value) resetSeriesFeed();
}

async function loadLanguages(refresh = false) {
  if (state.languagesLoading || (state.langs && !refresh)) return;
  if (!state.info?.mangaId && !readerFeed().length && !state.snapshot?.catalogUrl) return;
  syncChapterTotal();
  state.languagesLoading = true;
  $('#sLangRetry').hidden = true;
  syncSeriesControls();
  try {
    if (!state.info?.mangaId) {
      const fromReader = await loadReaderFeed();
      showLanguages(fromReader.length ? [READER_RELEASES] : []);
      $('#sLangRetry').hidden = !!fromReader.length;
      return;
    }
    const work = await loadWork();
    const langs = work.langs.filter(lang => typeof lang === 'string' && lang);
    if (!langs.length) await loadReaderFeed();
    showLanguages([...new Set(langs), ...(readerFeed().length ? [READER_RELEASES] : [])]);
  } catch (e) {
    const fromReader = await loadReaderFeed();
    showLanguages(fromReader.length ? [READER_RELEASES] : []);
    if (!fromReader.length) fail(e);
    $('#sLangRetry').hidden = false;
  } finally {
    state.languagesLoading = false;
    recompute();
  }
}
$('#sLangRetry').addEventListener('click', () => loadLanguages(true));

function syncSeriesFooter() {
  $('#seriesFooter').hidden = !state.loadedLang || $('#seriesBox').hidden || !$('#settingsBox').hidden;
}

function syncSeriesControls() {
  const locked = state.languagesLoading || state.loadingFeed || state.submittingBatch;
  const hasFeed = !!state.loadedLang;
  const fromReader = state.loadedLang === READER_RELEASES;
  $('#sLang').disabled = !state.langs?.length || locked;
  $('#sLoad').hidden = $('#sLang').value === READER_RELEASES;
  $('#sLoad').disabled = !$('#sLang').value || locked;
  $('#sGroup').disabled = !hasFeed || fromReader || locked;
  $('#sFrom').disabled = !hasFeed || locked;
  $('#sTo').disabled = !hasFeed || locked;
  $('#sStart').disabled = !state.picked.length || locked;
  $('#sResult').hidden = !hasFeed;
  $('#sSummary').hidden = !hasFeed && state.chapterTotal === null;
  $('#sSkipped').hidden = !hasFeed || !$('#sSkipped').textContent;
  $('#sSource').hidden = !fromReader;
  $('#sChapters').hidden = !hasFeed || !state.picked.length;
  $('#sLoad').textContent = hasFeed ? 'Tải lại danh sách' : 'Tải danh sách chương';
  syncSeriesFooter();
}

function resetSeriesFeed() {
  state.feed = [];
  state.feedComplete = false;
  state.loadedLang = '';
  $('#sGroup').replaceChildren(el('option', {value: '', textContent: 'Tất cả nhóm'}));
}

function showSeriesFeed(feed, lang, complete = false) {
  state.feed = feed;
  state.feedComplete = complete;
  state.loadedLang = lang;
  const group = $('#sGroup').value;
  const groups = [...new Set(feed.map(x => x.group).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'vi'));
  $('#sGroup').replaceChildren(el('option', {value: '', textContent: 'Tất cả nhóm'}),
    ...groups.map(g => el('option', {value: g, textContent: g})));
  if (groups.includes(group)) $('#sGroup').value = group;
  if (state.jobs) renderJobs(state.jobs);
}

$('#sLang').addEventListener('change', () => {
  resetSeriesFeed();
  if ($('#sLang').value === READER_RELEASES) {
    showSeriesFeed(readerFeed(), READER_RELEASES);
    say('');
    hint('');
  }
  recompute();
});

$('#sLoad').addEventListener('click', async () => {
  const lang = $('#sLang').value;
  if (!lang || lang === READER_RELEASES || !state.info?.mangaId || state.loadingFeed || state.submittingBatch) return;
  state.loadingFeed = true;
  syncChapterTotal();
  syncSeriesControls();
  hint('');
  say('Đang lấy danh sách chương…');
  try {
    const {items, complete} = await MT.fetchFeed(state.info.mangaId, lang, {
      gap: state.settings.gapMs,
      onWait: (ms, n) => say('MangaDex đang giới hạn tốc độ. Chờ ' + Math.ceil(ms / 1000) + ' giây rồi thử lại (lần ' + n + ').', 'warn'),
      onProgress: (n, total) => say('Đã lấy ' + n + '/' + total + ' bản phát hành…')
    });
    showSeriesFeed(items, lang, complete);
    say('');
  } catch (e) {
    fail(e);
    if ((await loadReaderFeed()).length) {
      if (!state.langs.includes(READER_RELEASES)) showLanguages([...state.langs, READER_RELEASES]);
      hint('Chọn “Bản đang đọc” để dùng danh sách có sẵn trên tab.');
    }
  } finally {
    state.loadingFeed = false;
    recompute();
  }
});

function bound(id) {
  const v = $(id).value.trim();
  const n = v === '' ? null : Number(v);
  return n !== null && Number.isFinite(n) ? n : null;
}
function recompute() {
  const r = MT.selectSeries(state.feed, {from: bound('#sFrom'), to: bound('#sTo'), group: $('#sGroup').value, limit: state.settings.limit});
  state.picked = r.picked;
  const pages = r.picked.reduce((a, c) => a + Math.max(0, c.pages), 0);
  const s = r.skipped;
  const skip = [['ngoài MangaDex', s.external], ['không có trang', s.empty], ['không có số chương', s.unnumbered],
    ['trùng số chương', s.duplicate], ['vượt giới hạn ' + state.settings.limit, s.overLimit]]
    .filter(x => x[1]).map(x => x[0] + ': ' + x[1]).join('; ');
  const knownPages = r.picked.length > 0 && r.picked.every(chapter => chapter.pages >= 0);
  const editionTotal = MT.chapterCount(state.feed, $('#sGroup').value);
  const fromReader = state.loadedLang === READER_RELEASES;
  const edition = state.feedComplete ? 'Bản đã chọn: ' + editionTotal + ' chương'
    : fromReader ? 'Danh sách trên tab: ' + editionTotal + ' chương' : '';
  const whole = state.chapterTotal === null ? '' : 'Cả bộ trên MangaDex: ' + state.chapterTotal + ' chương';
  const picked = state.loadedLang
    ? 'Đã chọn tải ' + r.picked.length + ' chương' + (knownPages ? ' (' + pages + ' trang)' : '') : '';
  $('#sSummary').textContent = [whole, edition, picked].filter(Boolean).join(' · ');
  $('#sSkipped').textContent = skip ? 'Bỏ qua — ' + skip + '.' : '';
  $('#sSource').textContent = 'Lấy từ tab MangaDex, theo bản phát hành đang đọc.';
  const chapters = $('#sChapters');
  chapters.replaceChildren(...r.picked.map(chapter => el('li', {}, el('a', {
    href: 'https://mangadex.org/chapter/' + encodeURIComponent(chapter.id), target: '_blank',
    rel: 'noopener noreferrer', textContent: 'Chương ' + chapter.chapter
  }))));
  $('#sStartLabel').textContent = r.picked.length ? 'Bắt đầu (' + r.picked.length + ' chương)' : 'Bắt đầu';
  syncSeriesControls();
}
for (const id of ['#sFrom', '#sTo', '#sGroup']) $(id).addEventListener('input', recompute);

$('#sStart').addEventListener('click', async () => {
  const ids = state.picked.map(x => x.id);
  if (!ids.length || state.submittingBatch || state.loadingFeed) return;
  syncChapterTotal();
  state.submittingBatch = true;
  syncSeriesControls();
  let queued = 0, duplicate = 0;
  try {
    for (let i = 0; i < ids.length; i += BATCH) {
      const r = await MT.sendNative({kind: 'batch', ids: ids.slice(i, i + BATCH), role: 'translate'});
      queued += r.queued || 0;
      duplicate += r.duplicate || 0;
    }
    say('Đã xếp ' + queued + ' chương' + (duplicate ? ', ' + duplicate + ' chương đã có trong hàng đợi hoặc thư viện' : '') + '.');
    hint('');
    setConn(true, 'Đã kết nối');
  } catch (e) {
    fail(e);
    if (queued || duplicate) say('Đã xếp ' + queued + ' chương trước khi gặp lỗi. ' + $('#status').textContent, 'bad');
  } finally {
    state.submittingBatch = false;
    syncSeriesControls();
    pollNow();
  }
});

// ---- queue ----------------------------------------------------------------
const KIND = {title: 'Truyện', chapter: 'Chương', pair: 'Cặp Anh–Việt', catalog: 'Danh sách', browser: 'Ảnh từ tab'};
const STATE = {pending: 'Chờ', processing: 'Đang tải', done: 'Xong', failed: 'Lỗi'};
const RANK = {processing: 0, pending: 1, failed: 2, done: 3};

function downloadItem() {
  return state.download?.id || (state.page?.kind === 'chapter' ? state.page.id : null);
}

function chapterProgress(job) {
  if (job.state === 'done') return {text: 'Đã có trong thư viện MangaT · 100%', value: 100};
  if (job.state === 'failed') return {text: job.error || 'Không tải được chương.'};
  if (job.state === 'pending') return {text: 'Đang chờ tải…'};
  if (!job.total) return {text: 'Đang lấy danh sách trang…'};
  if (job.completed === job.total) return {text: 'Đã lưu ' + job.total + ' trang. Đang cập nhật thư viện…'};
  const value = Math.floor(100 * job.completed / job.total);
  return {text: 'Đang tải · ' + job.completed + '/' + job.total + ' trang · ' + value + '%', value};
}

function renderDownload(jobs) {
  const item = downloadItem();
  const matching = jobs.filter(j => j.kind === 'chapter' && j.item === item);
  const job = state.download ? matching.find(j => j.role === state.download.role)
    : matching.sort((a, b) => Number(b.state === 'processing' || b.state === 'pending')
      - Number(a.state === 'processing' || a.state === 'pending') || b.id - a.id)[0];
  const box = $('#chapterDownload');
  box.hidden = !job && !state.download;
  if (box.hidden) return;
  const progress = job ? chapterProgress(job)
    : {text: state.submittingDownload ? 'Đang gửi yêu cầu tải…' : 'Đang chờ desktop cập nhật hàng đợi…'};
  const chapter = job?.chapter || (state.page?.id === item && state.info?.chapter);
  const title = chapter ? 'Chương ' + chapter : 'Chương';
  const role = (job?.role || state.download?.role) === 'reference' ? ' (tham khảo)' : '';
  const text = title + role + ' · ' + progress.text;
  if ($('#downloadText').textContent !== text) $('#downloadText').textContent = text;
  box.dataset.tone = job?.state === 'done' ? 'ok' : job?.state === 'failed' ? 'bad' : '';
  const bar = $('#downloadBar');
  bar.hidden = job?.state === 'failed';
  if (progress.value === undefined) bar.removeAttribute('value');
  else bar.value = progress.value;
}

function cooling(id) {
  const t = Number(localStorage.getItem('mt-retry-' + id) || 0);
  return Math.max(0, t + COOLDOWN_MS - Date.now());
}

function renderJobs(jobs) {
  state.jobs = jobs;
  const list = jobs.slice().sort((a, b) => (RANK[a.state] ?? 4) - (RANK[b.state] ?? 4) || b.id - a.id).slice(0, 20);
  $('#jobsEmpty').textContent = 'Chưa có việc nào.';
  $('#jobsEmpty').hidden = list.length > 0;
  const activeRetry = document.activeElement?.dataset.retryId;
  let nextRetry;
  const chapters = new Map(state.feed.map(row => [row.id, row.chapter]));
  if (state.info?.kind === 'chapter') chapters.set(state.info.id, state.info.chapter);
  $('#jobs').replaceChildren(...list.map(j => {
    const li = el('li', {className: 'job'});
    li.dataset.state = j.state;
    const chapter = j.kind === 'chapter' && (j.chapter || chapters.get(j.item));
    const kind = KIND[j.kind] || j.kind;
    const title = j.kind === 'browser' ? kind : kind + ' ' + (chapter || String(j.item).slice(0, 8) + '…');
    li.append(el('div', {className: 'job-title'}, icon('file'), el('strong', {textContent: title})),
      el('span', {className: 'tag', textContent: (j.role === 'reference' ? 'tham khảo · ' : '') + (STATE[j.state] || j.state)}));
    if (j.kind === 'chapter' && j.state === 'processing') {
      const {text, value} = chapterProgress(j);
      const bar = el('progress', {className: 'download-bar', max: 100});
      if (value !== undefined) bar.value = value;
      bar.setAttribute('aria-label', title + ' · ' + text);
      li.append(bar, el('div', {className: 'download-detail', textContent: text}));
    }
    if (j.state === 'failed') {
      const waitMs = cooling(j.id);
      const rate = j.code === 'rate';
      const text = rate ? 'MangaDex đang giới hạn yêu cầu. Nên đợi vài phút rồi thử lại.'
        : j.code === 'external' ? 'Chương dẫn ra website ngoài MangaDex, không tải được.' : (j.error || 'Lỗi không rõ.');
      li.append(el('div', {className: 'err', textContent: text}));
      if (j.code !== 'external' && j.kind !== 'browser') {
        const b = el('button', {type: 'button', className: 'retry',
          textContent: waitMs ? 'Chờ ' + Math.ceil(waitMs / 1000) + 's' : 'Thử lại', disabled: waitMs > 0});
        b.dataset.retryId = j.id;
        b.setAttribute('aria-label', b.textContent + ' · ' + title);
        if (!b.disabled && b.dataset.retryId === activeRetry) nextRetry = b;
        b.addEventListener('click', () => retry(j));
        li.append(b);
      }
    }
    return li;
  }));
  nextRetry?.focus({preventScroll: true});
}

function retry(j) {
  if (cooling(j.id)) return;
  localStorage.setItem('mt-retry-' + j.id, String(Date.now()));
  renderJobs(state.jobs);
  const message = {kind: j.kind, id: j.item, role: j.role, force: true};
  if (j.kind === 'pair') message.metadata = {reference: j.reference};
  submit(message, 'thử lại');
}

async function refreshQueue() {
  state.busy = true;
  let delay = 4000;
  const chapter = downloadItem();
  const tracked = state.download;
  const submitting = state.submittingDownload;
  try {
    const r = await MT.sendNative({kind: 'status', chapter});
    const jobs = r.jobs || [];
    renderJobs(jobs);
    if (!submitting && tracked === state.download && chapter === downloadItem()) renderDownload(jobs);
    setConn(true, 'Đã kết nối');
    state.failures = 0;
    delay = jobs.some(j => j.state === 'pending' || j.state === 'processing') ? 1000 : 12000;
  } catch (e) {
    state.failures++;
    setConn(false, 'Mất kết nối');
    if (!state.jobs) $('#jobsEmpty').textContent = 'Chưa lấy được hàng đợi.';
    if (state.failures === 1) fail(e);
    delay = Math.min(60000, 4000 * 2 ** state.failures);
  } finally {
    state.busy = false;
    clearTimeout(state.timer);
    if (state.pollAgain) delay = 0;
    state.pollAgain = false;
    state.timer = setTimeout(refreshQueue, delay);
  }
}
function pollNow() {
  clearTimeout(state.timer);
  if (state.busy) state.pollAgain = true;
  else refreshQueue();
}

// ---- settings -------------------------------------------------------------
function fillSettings() {
  const s = state.settings;
  $('#cTheme').value = s.theme;
  $('#cLang').value = s.language;
  $('#cLimit').value = s.limit;
  $('#cGap').value = s.gapMs;
}
$('#settings').addEventListener('change', async () => {
  state.settings = MT.cleanSettings({theme: $('#cTheme').value, language: $('#cLang').value,
    limit: $('#cLimit').value, gapMs: $('#cGap').value});
  fillSettings();
  applyTheme();
  if (state.loadedLang) recompute();
  try { await MT.saveSettings(state.settings); } catch (e) { say('Không lưu được cài đặt.', 'bad'); }
});
$('#settings').addEventListener('submit', event => event.preventDefault());

// ---- permissions ----------------------------------------------------------
const WHY = {
  nativeMessaging: ['Gửi yêu cầu tới app MangaT trên máy này.', 'Send requests to the MangaT app on this computer.'],
  contextMenus: ['Thêm mục MangaT vào menu chuột phải trên MangaDex.', 'Add MangaT items to the right-click menu on MangaDex.'],
  storage: ['Lưu cài đặt của extension trên máy này.', 'Store extension settings on this computer.'],
  activeTab: ['Đọc địa chỉ tab hiện tại, chỉ khi bạn bấm biểu tượng MangaT.', 'Read the current tab address, only when you click the MangaT icon.'],
  'https://api.mangadex.org/*': ['Hỏi API công khai của MangaDex về tên truyện và danh sách chương (không dùng cookie).', 'Query the public MangaDex API for titles and chapter lists (no cookies).'],
  'https://uploads.mangadex.org/*': ['Tải những ảnh MangaDex đã nhận diện khi bạn chọn nhập ảnh từ tab.', 'Fetch detected MangaDex images when you choose to import them.'],
  'https://*.mangadex.network/*': ['Tải ảnh đã nhận diện từ máy chủ ảnh MangaDex được chọn.', 'Fetch detected images from the selected MangaDex image host.'],
  scripting: ['Đọc thông tin và ảnh truyện trong tab khi mở popup.', 'Read reader information and loaded images in the current tab when opening the popup.']
};
const isOrigin = p => p.includes('://');
const scope = p => isOrigin(p) ? {origins: [p]} : {permissions: [p]};

function permRow(name, optional) {
  const why = WHY[name] || ['Không có mô tả.', 'No description.'];
  const row = el('div', {className: 'perm'}, el('strong', {textContent: name}), el('div', {textContent: why[0]}),
    el('div', {className: 'hint', textContent: why[1]}));
  if (!optional) return row;
  const status = el('span', {className: 'tag'});
  const button = el('button', {type: 'button'});
  const sync = async () => {
    const has = await chrome.permissions.contains(scope(name));
    status.textContent = has ? 'Đã cấp / Granted' : 'Chưa cấp / Not granted';
    button.textContent = has ? 'Thu hồi / Revoke' : 'Cấp quyền / Grant';
    button.dataset.has = has ? '1' : '';
  };
  // permissions.request must be called straight from the click handler (user gesture).
  button.addEventListener('click', () => {
    const p = button.dataset.has ? chrome.permissions.remove(scope(name)) : chrome.permissions.request(scope(name));
    p.then(sync, () => say('Không đổi được quyền.', 'bad'));
  });
  row.append(status, ' ', button);
  sync();
  return row;
}

function renderPermissions() {
  const m = chrome.runtime.getManifest();
  const required = [...(m.permissions || []), ...(m.host_permissions || [])];
  const optional = [...(m.optional_permissions || []), ...(m.optional_host_permissions || [])];
  const box = $('#perms');
  box.replaceChildren(el('p', {className: 'hint', textContent: 'Bắt buộc / Required'}), ...required.map(n => permRow(n, false)),
    el('p', {className: 'hint', textContent: 'Tùy chọn / Optional'}),
    ...(optional.length ? optional.map(n => permRow(n, true))
      : [el('p', {textContent: 'Hiện không có quyền tùy chọn nào. / No optional permissions are declared.'})]));
}

// ---- start ----------------------------------------------------------------
(async () => {
  state.settings = await MT.loadSettings();
  applyTheme();
  fillSettings();
  renderPermissions();
  detectPage();
  refreshQueue();
})();
