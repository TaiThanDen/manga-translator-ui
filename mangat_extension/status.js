'use strict';
const $ = s => document.querySelector(s);
const state = {settings: {...MT.DEFAULTS}, desktopAppearance: null, page: null, info: null, snapshot: null, tabId: null, readerCatalog: null,
  work: null, workRequest: null, langs: null,
  languagesLoading: false, feed: [], feedComplete: false, loadedLang: '', loadingFeed: false,
  totalRequest: null, chapterTotal: null, picked: [], submittingBatch: false,
  loadingWebCatalog: false, webCatalog: null, webChapters: [], webPicked: [], webBatch: null,
  requestingWebBatch: false, jobs: null, failures: 0, busy: false, timer: 0,
  download: null, submittingDownload: false, capturingTab: false, pollAgain: false};
const BATCH = 50;
const READER_RELEASES = 'reader-releases';
const COOLDOWN_MS = 30000;
const tabs = [...document.querySelectorAll('[role="tab"]')];
let languageNames;
let nextLanguage;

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
    return name ? name[0].toLocaleUpperCase(MTLocale.get()) + name.slice(1) : code;
  } catch {
    return code;
  }
}
function say(text, tone, context = '') {
  const n = $('#status');
  n.textContent = text;
  n.dataset.tone = tone || '';
  n.dataset.context = context;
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
  if (e && /^host-/.test(e.code) && e.code !== 'host-refused') setConn(false, MTLocale.t('Mất kết nối'));
}
function applyTheme() {
  const root = document.documentElement;
  const preference = state.settings.theme;
  const appearance = preference === 'app' ? state.desktopAppearance : null;
  root.dataset.theme = appearance?.mode ?? (['light', 'dark'].includes(preference) ? preference : 'auto');
  root.toggleAttribute('data-desktop-accent', !!appearance);
  if (appearance) root.style.setProperty('--desktop-accent', appearance.accent);
  else root.style.removeProperty('--desktop-accent');
}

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
    if (!state.page) loadWebCatalog();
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

async function submitToWorker(message) {
  const reply = await chrome.runtime.sendMessage({kind: 'submit-native', message});
  if (!reply?.ok) throw new MT.MtError('host-refused', reply?.error || MTLocale.t('Tiện ích chưa nhận được kết quả.'));
  return reply;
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
      await submitToWorker(message);
      setConn(true, MTLocale.t('Đã kết nối'));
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
    const r = await submitToWorker(message);
    if (r.duplicate) {
      const done = r.duplicate === 'done';
      say(done ? MTLocale.t('Mục này đã có trong thư viện (đã xử lý xong).') : MTLocale.t('Mục này đang chờ hoặc đang tải.'), 'warn');
      hint(done ? MTLocale.t('Muốn tải lại từ đầu?') : '', done
        ? el('button', {type: 'button', className: 'retry', textContent: MTLocale.t('Tải lại'),
          onclick: () => submit({...message, force: true}, label)})
        : null);
    } else {
      say(MTLocale.t('Đang chờ MangaT xử lý: ') + label + MTLocale.t('. Theo dõi ở Hàng đợi bên dưới.'));
      hint('');
    }
    setConn(true, MTLocale.t('Đã kết nối'));
    pollNow();
  } catch (e) { fail(e); }
}

// ---- current page ---------------------------------------------------------
async function detectPage() {
  let tab = null;
  try { [tab] = await chrome.tabs.query({active: true, currentWindow: true}); } catch (e) { /* no tab */ }
  if (tab && tab.id >= 0) chrome.action.setBadgeText({tabId: tab.id, text: ''}).catch(() => {});
  if (!tab || !tab.url) {
    showPageNotice(MTLocale.t('Không đọc được địa chỉ tab.'));
    return;
  }
  state.tabId = tab.id;
  state.page = MT.parsePage(tab.url);
  if (state.page?.kind === 'chapter') pollNow();
  if (!state.page) {
    const target = MTReader.describe(tab.url, tab.title);
    if (target) await showWebReader(target);
    else showPageNotice(MTLocale.t('Tab này không phải trang web.'));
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
    const source = hasReaderInfo ? MTLocale.t('Thông tin lấy từ tab. ') : MTLocale.t('Không lấy được thông tin. ');
    notice = source + (api.reason?.status === 403 ?
      MTLocale.t('API MangaDex từ chối yêu cầu của tiện ích (HTTP 403).') : MT.describe(api.reason).text);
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
      else $('#actions').append(el('p', {className: 'hint', textContent: MTLocale.t('Chưa đọc được ảnh từ tab.')}));
    }
  }
}

function showPageNotice(text) {
  $('#pageInfo').replaceChildren(el('p', {className: 'hint', textContent: text}));
  $('#seriesUnavailable').textContent = MTLocale.t('Chưa thấy danh sách chương.');
}

async function showWebReader(target) {
  const data = await MTReader.inspect(state.tabId, target).catch(() => null);
  const recognized = data?.chapterPage || data?.seriesPage || data?.chapters?.length;
  const recover = async () => {
    const roles = [];
    if (!data?.title || data.weakTitle) roles.push('title');
    let cover;
    if (!data?.cover) {
      const local = await MTReader.inspectCover(state.tabId, target.url, !!data?.seriesPage).catch(() => null);
      if (local?.data) cover = 'data:image/jpeg;base64,' + local.data;
      else roles.push('cover');
    }
    if (!data?.pages?.length && !data?.seriesPage) roles.push('reader');
    if ((data?.chapters || []).filter(row => !row.navigation).length < 2 && !data?.catalogUrl) roles.push('chapters', 'catalog');
    const choice = await MTReader.assist(state.tabId, target, roles);
    if (choice.chapters && !data?.chapterPage && !choice.chapterPage) choice.seriesPage = true;
    return {...data, ...(cover && {cover}), ...choice};
  };
  renderWebReader(target, data);
  if (recognized && !target.mangaPlus) {
    const initial = state.snapshot;
    recover().then(info => {
      if (state.snapshot !== initial || state.capturingTab || state.requestingWebBatch) return;
      if (Object.keys(info || {}).every(key => info[key] === initial[key])) return;
      renderWebReader(target, info);
      showWebChapters(state.snapshot);
    }).catch(() => {});
  }
  if (!recognized && !target.mangaPlus) {
    const button = el('button', {type: 'button', className: 'full-button secondary',
      textContent: MTLocale.t('Nhận diện truyện bằng AI')});
    button.onclick = async () => {
      button.disabled = true;
      try {
        const result = await recover();
        renderWebReader(target, result);
        showWebChapters(state.snapshot);
        if (!result.chapterPage && !result.seriesPage) say(MTLocale.t('AI chưa xác định được trang truyện.'), 'warn');
      } catch (error) { fail(error); button.disabled = false; }
    };
    $('#actions').append(button);
  }
  showWebChapters(state.snapshot);
  const catalog = state.snapshot.catalogUrl || (state.snapshot.seriesPage && target.url);
  if (catalog && !target.mangaPlus) {
    const preview = $('#pageInfo .cover');
    chrome.runtime.sendMessage({kind: 'web-series-cover', source: target.url, catalog}).then(reply => {
      if (reply?.cover && preview?.isConnected) {
        preview.querySelector('img')?.remove();
        preview.append(el('img', {alt: '', src: 'data:image/jpeg;base64,' + reply.cover}));
      }
    }).catch(() => {});
  }
  if (!$('#seriesBox').hidden) loadWebCatalog();
}

function renderWebReader(target, data) {
  const snapshot = {...target, ...data, pages: data?.pages || []};
  state.snapshot = snapshot;
  const title = snapshot.title || target.name;
  const details = el('div', {className: 'page-meta'},
    el('p', {className: 'eyebrow', textContent: target.name}),
    el('h2', {className: 'page-title', textContent: title}));
  const chapter = snapshot.chapter;
  if (chapter) details.append(el('p', {textContent: MTLocale.t('Chương ') + chapter}));
  const cover = el('div', {className: 'cover'}, icon('layers'));
  if (snapshot.cover) {
    try {
      const url = new URL(snapshot.cover, target.url);
      if ((url.protocol === 'https:' && !url.username && !url.password) ||
          /^data:image\/jpeg;base64,[A-Za-z0-9+/=]{1,49152}$/.test(snapshot.cover)) {
        const image = el('img', {alt: '', referrerPolicy: 'no-referrer'});
        image.addEventListener('error', () => image.remove(), {once: true});
        image.src = url.href;
        cover.append(image);
      }
    } catch { /* malformed cover data from page */ }
  }
  $('#pageInfo').replaceChildren(cover, details);
  $('#actions').replaceChildren();
  if (snapshot.pageGaps && !target.route) $('#actions').append(el('p', {className: 'hint',
    textContent: MTLocale.t('Có số trang bị thiếu trong danh sách nhận diện.')}));
  if (snapshot.scanLimited) $('#actions').append(el('p', {className: 'hint',
    textContent: MTLocale.t('Đã hết thời gian quét. Có thể vẫn còn trang chưa nhận diện.')}));
  if (target.route || target.mangaPlus === 'chapter' || snapshot.chapterPage) {
    const importChapter = el('button', {id: 'webChapterImport', type: 'button', className: 'full-button primary',
      disabled: !!(snapshot.overLimit || state.requestingWebBatch || state.webBatch?.state === 'running')},
      icon('translate'), MTLocale.t('Dịch chương này'));
    importChapter.addEventListener('click', () => webBatchRequest('web-tab-import', {
      tabId: state.tabId, source: target.url, title: snapshot.title
    }, target.manhwaBuddy ? MTReader.batchOrigins(target.url).slice(1) : []));
    $('#actions').append(importChapter, el('p', {className: 'hint',
      textContent: snapshot.overLimit ? MTLocale.t('Mỗi chương hỗ trợ tối đa 100 ảnh.') :
        MTLocale.t('Tự cuộn để quét đủ trang, sau đó tải chương vào MangaT.')}));
  } else {
    addRenderedImport(target, snapshot, null, !target.cuu && !target.mangaPlus);
  }
  if (snapshot.readerNotice) {
    details.append(el('p', {className: 'hint', textContent: MTLocale.diagnostic(snapshot.readerNotice)}));
  } else if (!target.route && !snapshot.pages.length && !snapshot.overLimit && snapshot.mangaPlus !== 'title') {
    details.append(el('p', {className: 'hint',
      textContent: data ? MTLocale.t('Chưa nhận diện được ảnh trang truyện.') : MTLocale.t('Chưa đọc được nội dung tab.')}));
  }
}

function showWebChapters(snapshot, note) {
  $('#webSeriesHeading').hidden = !snapshot?.title;
  $('#webSeriesSite').textContent = snapshot?.name || '';
  $('#webSeriesTitle').textContent = snapshot?.title || '';
  $('#guideCatalog').hidden = !snapshot || !!(snapshot.mangaPlus || snapshot.cuuManga);
  const fromCatalog = state.webCatalog !== null;
  const chapters = state.webCatalog ?? snapshot?.chapters ?? [];
  const summary = chapters.length && snapshot?.mangaPlus ? chapters.length + MTLocale.t(' mục chương trên MANGA Plus') :
    fromCatalog ? chapters.length + MTLocale.t(' chương từ danh sách của truyện') :
    chapters.some(chapter => !chapter.navigation) ? chapters.length + MTLocale.t(' liên kết chương trên trang') :
    chapters.length ? MTLocale.t('Điều hướng chương') : MTLocale.t('Chưa thấy danh sách chương.');
  $('#seriesUnavailable').textContent = note ? summary + ' · ' + note : summary;
  const links = chapters.map(chapter => el('li', {},
    chapter.action ? mangaPlusChapter(snapshot, chapter) : chapterLink(chapter.url, chapter.text, chapter.current)));
  if ((!fromCatalog || snapshot?.mangaPlus) && snapshot?.catalogUrl) {
    links.unshift(el('li', {}, chapterLink(snapshot.catalogUrl, MTLocale.t('Mở danh sách chương của truyện'))));
  }
  const list = $('#readerChapters');
  list.classList.toggle('long-list', links.length > 8);
  $('#webChapterList').hidden = !links.length;
  if (!chapters.some(chapter => !chapter.navigation)) $('#webChapterList').open = !!links.length;
  list.replaceChildren(...links);
  const canIdentifySeries = fromCatalog || snapshot?.chapterPage || snapshot?.seriesPage ||
    snapshot?.cuuManga || snapshot?.mangaPlus;
  state.webChapters = canIdentifySeries ? MTReader.chapterRange(snapshot, chapters, !fromCatalog) : [];
  const canBatch = state.webChapters.length > 1;
  $('#seriesTab').textContent = canBatch ? MTLocale.t('Tải nhiều chương') : MTLocale.t('Danh sách chương');
  $('#webRange').hidden = !canBatch;
  const options = state.webChapters.map(row => ({
    value: row.action || row.url,
    label: row.action && row.text !== row.action ? row.action + ' · ' + row.text : row.text
  }));
  setRangeOptions('#webFrom', '#webTo', options);
  recomputeWebRange();
}

function mangaPlusChapter(snapshot, chapter) {
  const control = el('button', {type: 'button', disabled: !!chapter.current},
    el('span', {textContent: chapter.text}));
  if (chapter.current) control.append(el('span', {className: 'current-chapter', textContent: MTLocale.t('Đang đọc')}));
  else control.append(icon('open'));
  control.addEventListener('click', async () => {
    control.disabled = true;
    try {
      const result = await MTMangaPlus.inspect(state.tabId, snapshot, 'open', chapter.action);
      if (result?.opened) window.close();
      else throw new Error();
    } catch {
      say(MTLocale.t('Không mở được chương. Hãy kiểm tra chương trên trang MANGA Plus.'), 'warn');
      control.disabled = false;
    }
  });
  return control;
}

function chapterLink(href, title, current = false) {
  const link = el('a', {href, target: '_blank', rel: 'noopener noreferrer'},
    el('span', {textContent: title}));
  if (current) {
    link.setAttribute('aria-current', 'page');
    link.append(el('span', {className: 'current-chapter', textContent: MTLocale.t('Đang đọc')}));
  }
  link.append(icon('open'));
  return link;
}

let guidePending;
async function guideCatalog(snapshot) {
  if (!guidePending || guidePending.url !== snapshot.url) {
    const pending = {url:snapshot.url, result:MTGuide.catalog(state.tabId,snapshot.url)};
    guidePending = pending;
    pending.result.finally(() => { if (guidePending === pending) guidePending = null; }).catch(() => {});
  }
  const result = await guidePending.result;
  if (state.snapshot?.url !== snapshot.url) return;
  state.snapshot.catalogUrl = result.catalogUrl;
  state.webCatalog = result.chapters;
  showWebChapters(state.snapshot);
}

$('#guideCatalog').onclick = async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try { await guideCatalog(state.snapshot); }
  catch (error) { say(MTLocale.t(error.message),'warn'); }
  finally { button.disabled = false; }
};

async function loadWebCatalog() {
  const snapshot = state.snapshot;
  const onCatalogPage = snapshot?.url && !snapshot.chapterPage && !snapshot.mangaPlus && !snapshot.cuuManga;
  const canGuide = snapshot?.chapterPage && !snapshot.archive && !snapshot.mangaPlus &&
    !snapshot.cuuManga && !snapshot.catalogUrl && (snapshot.chapters || []).filter(row=>!row.navigation).length < 2;
  if (!(canGuide || snapshot?.cuuManga || snapshot?.mangaPlusMenu ||
      (snapshot?.catalogUrl && !snapshot.mangaPlus) || onCatalogPage) ||
      state.loadingWebCatalog || state.webCatalog !== null) return;
  state.loadingWebCatalog = true;
  showWebChapters(snapshot, MTLocale.t('Đang lấy danh sách chương…'));
  try {
    if (onCatalogPage) {
      for (let attempt = 0; attempt < 4; attempt++) {
        const reply = await MTReader.inspect(state.tabId, snapshot, null, 'visible-catalog');
        if (reply?.chapters?.length) {
          state.webCatalog = reply.chapters;
          break;
        }
        if (attempt < 3) await MT.sleep(500);
      }
    } else if (snapshot.catalogUrl && !snapshot.cuu && !snapshot.mangaPlus &&
        await chrome.permissions.contains({origins: [MTReader.hostPattern(snapshot.url)]})) {
      const reply = await chrome.runtime.sendMessage({kind: 'web-series-catalog',
        source: snapshot.url, catalog: snapshot.catalogUrl, chapterPage: snapshot.chapterPage});
      if (reply?.chapters?.length) state.webCatalog = reply.chapters;
    }
    if (!state.webCatalog && onCatalogPage && snapshot.seriesPage && snapshot.chapters?.length) {
      state.webCatalog = snapshot.chapters;
    }
    if (!state.webCatalog) {
      try { state.webCatalog = await MTReader.loadCatalog(state.tabId, snapshot); }
      catch (error) {
        if (snapshot.archive || snapshot.mangaPlus || snapshot.cuuManga) throw error;
        await guideCatalog(snapshot);
        return;
      }
    }
    if (!snapshot.archive && !snapshot.mangaPlus && !snapshot.cuuManga &&
        (state.webCatalog || snapshot.chapters || []).filter(row => !row.navigation).length < 2) {
      await guideCatalog(snapshot);
    }
    showWebChapters(snapshot);
  } catch (error) {
    const status = /^HTTP \d{3}$/.test(error.message) ? ' (' + error.message + ')' : '';
    showWebChapters(state.snapshot, MTLocale.t('Không lấy được danh sách của truyện') + status + '.');
    const origin = snapshot.catalogUrl && MTReader.hostPattern(snapshot.catalogUrl);
    const needsAccess = origin && !await chrome.permissions.contains({origins: [origin]});
    $('#seriesUnavailable').append(' ', el('button', {type: 'button', className: 'text-button',
      textContent: MTLocale.t(needsAccess ? 'Cấp quyền mở danh sách chương' : 'Thử lại'),
      onclick: needsAccess ? () => {
        chrome.permissions.request({origins: [origin]}).then(granted => {
          if (granted) loadWebCatalog();
        }).catch(fail);
      } : loadWebCatalog}));
  } finally {
    state.loadingWebCatalog = false;
    recomputeWebRange();
  }
}

function recomputeWebRange() {
  const from = $('#webFrom').selectedIndex - 1;
  const to = $('#webTo').selectedIndex - 1;
  const first = Math.max(0, from);
  const last = to < 0 ? state.webChapters.length - 1 : to;
  const size = Math.max(0, last - first + 1);
  state.webPicked = state.webChapters.slice(first, first + Math.min(size, state.settings.limit));
  const count = state.webPicked.length;
  const skipped = size - count;
  $('#webRangeSummary').textContent = size
    ? MTLocale.t('Đã chọn ') + count + MTLocale.t(' chương') + (skipped ? ' · ' + skipped + MTLocale.t(' chương vượt giới hạn mỗi lần tải') : '')
    : MTLocale.t('Chọn chương kết thúc từ chương bắt đầu trở đi.');
  const locked = state.loadingWebCatalog || state.requestingWebBatch || state.webBatch?.state === 'running';
  $('#webFrom').disabled = $('#webTo').disabled = !!locked;
  if (!state.page) {
    $('#sStart').disabled = !!locked || !count;
    $('#sStartLabel').textContent = count ? MTLocale.t('Tải ') + count + MTLocale.t(' chương') : MTLocale.t('Tải chương đã chọn');
  }
  syncSeriesFooter();
}

for (const id of ['#webFrom', '#webTo']) $(id).addEventListener('change', recomputeWebRange);

async function webBatchRequest(kind, payload = {}, origins = []) {
  if (state.requestingWebBatch) return;
  state.requestingWebBatch = true;
  if ($('#webChapterImport')) $('#webChapterImport').disabled = true;
  recomputeWebRange();
  $('#webBatchPause').disabled = $('#webBatchRetry').disabled = true;
  try {
    const submit = () => chrome.runtime.sendMessage({kind, ...payload}).catch(() => {
      throw new MT.MtError('worker-unavailable', MTLocale.t('Trang điều khiển của tiện ích cần được nạp lại.'));
    });
    let queued;
    // Store the selected chapters in the worker before a permission dialog can dismiss the popup.
    if (kind === 'web-batch-start') queued = submit();
    const granted = !origins.length || await chrome.permissions.request({origins});
    const reply = await (queued || (granted ? submit() : null));
    if (!granted) throw new Error(MTLocale.t('Chrome chưa cấp quyền đọc website hoặc máy chủ ảnh.'));
    if (!reply?.ok) throw new Error(reply?.error || MTLocale.t('Tiện ích chưa xác nhận lượt tải.'));
    say(kind === 'web-tab-import' ? MTLocale.t('Đã nhận lượt quét. Bạn có thể đóng popup và giữ tab chương đang mở.') : '');
    if (kind === 'web-tab-import') hint('');
    await refreshWebBatch();
  } catch (error) {
    say(MTLocale.diagnostic(error.message), 'warn');
    if (error.code === 'worker-unavailable') {
      hint(MTLocale.t('Mở lại popup sau khi nạp lại tiện ích.'), el('button', {type: 'button', className: 'retry',
        textContent: MTLocale.t('Nạp lại tiện ích'), onclick: () => chrome.runtime.reload()}));
    }
  } finally {
    state.requestingWebBatch = false;
    renderWebBatch(state.webBatch);
    recomputeWebRange();
  }
}

function startWebBatch() {
  if ($('#sStart').disabled || !state.webPicked.length || !state.snapshot) return;
  const snapshot = state.snapshot;
  const origins = MTReader.batchOrigins(snapshot.url);
  const seriesSource = (state.webCatalog !== null && snapshot.catalogUrl) ||
    (snapshot.cuuManga && new URL('/mangas/' + snapshot.cuuManga, snapshot.url).href) ||
    ((snapshot.seriesPage || snapshot.mangaPlus === 'title') && snapshot.source) || undefined;
  return webBatchRequest('web-batch-start', {source: snapshot.url, seriesSource, title: snapshot.title,
    chapters: state.webPicked}, origins);
}

$('#webBatchPause').addEventListener('click', () => webBatchRequest('web-batch-pause'));
$('#webBatchRetry').addEventListener('click', () => webBatchRequest('web-batch-retry', {}, state.webBatch?.origins || []));

function renderWebBatch(batch) {
  const running = batch?.state === 'running';
  if ($('#webChapterImport')) {
    $('#webChapterImport').disabled = !!(running || state.requestingWebBatch || state.snapshot?.overLimit);
  }
  const currentOrigin = state.snapshot?.url && new URL(state.snapshot.url).origin;
  $('#webBatchStatus').hidden = !(batch && (running || batch.origin === currentOrigin || batch.counts.failed || batch.counts.pending));
  if ($('#webBatchStatus').hidden) return;
  const {done, failed, pending} = batch.counts;
  const label = batch.pausing ? MTLocale.t('Sẽ dừng sau chương này') :
    running ? MTLocale.t('Đang tải') : batch.state === 'paused' ? MTLocale.t('Đã tạm dừng') : MTLocale.t('Hoàn tất lượt tải');
  const summary = label + ' · ' + done + '/' + batch.total + MTLocale.t(' chương đã nhập') + (failed ? ' · ' + failed + MTLocale.t(' lỗi') : '');
  if ($('#webBatchSummary').textContent !== summary) $('#webBatchSummary').textContent = summary;
  const bar = $('#webBatchBar');
  bar.max = batch.total;
  bar.value = done + failed;
  const progress = batch.progress;
  $('#webBatchDetail').textContent = [batch.title, batch.unverified &&
    batch.unverified + MTLocale.t(' chương chưa xác minh được tổng số trang'), MTLocale.diagnostic(batch.problem) || (progress &&
    [progress.chapter, progress.foreground && MTLocale.t('Đang thử lại trong tab mới'),
      progress.phase === 'scan' ? MTLocale.t('Đang cuộn để quét đủ trang') :
      progress.total && MTLocale.t('Đang gửi ') + progress.page + '/' + progress.total + MTLocale.t(' ảnh')].filter(Boolean).join(' · '))]
    .filter(Boolean).join(' · ');
  const errors = $('#webBatchErrors');
  errors.hidden = !batch.failures.length;
  errors.replaceChildren(...batch.failures.map(row => el('li', {textContent: [
    row.number ? MTLocale.t('Chương ') + row.number : row.chapter,
    row.page && MTLocale.t('Trang {page}', {page: row.page}), MTLocale.diagnostic(row.error)
  ].filter(Boolean).join(' · ')})));
  $('#webBatchPause').hidden = !running || batch.pausing;
  $('#webBatchRetry').hidden = running || !pending && !failed;
  $('#webBatchPause').disabled = $('#webBatchRetry').disabled = state.requestingWebBatch;
}

async function refreshWebBatch() {
  const batch = await chrome.runtime.sendMessage({kind: 'web-batch-status'}).catch(() => null);
  state.webBatch = batch?.counts ? batch : null;
  renderWebBatch(state.webBatch);
  recomputeWebRange();
}

function workTitle() {
  return state.work?.title || state.info?.title ||
    (state.page.kind === 'title' ? MTLocale.t('Truyện ') : MTLocale.t('Chương ')) + state.page.id.slice(0, 8) + '…';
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
    const image = el('img', {alt: MTLocale.t('Bìa truyện'), referrerPolicy: 'no-referrer'});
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
    const chapter = i.chapter ? MTLocale.t('Chương ') + i.chapter : '';
    const line = [i.volume && MTLocale.t('Tập ') + i.volume, chapter, i.lang && languageName(i.lang)].filter(Boolean).join(' · ');
    if (line) details.append(el('p', {textContent: line}));
    if (i.chapterTitle) details.append(el('p', {className: 'hint', textContent: i.chapterTitle}));
    if (i.group) details.append(el('p', {className: 'hint', textContent: MTLocale.t('Nhóm dịch · ') + i.group}));
    if (i.external) details.append(el('p', {className: 'external',
      textContent: MTLocale.t('Chương dẫn ra website ngoài; MangaT sẽ không tải được.')}));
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
    add(MTLocale.t('Dịch chương này'), 'translate', 'translate', MTLocale.t('chương cần dịch'), true);
    add(MTLocale.t('Làm bản tham khảo'), 'bookmark', 'reference', MTLocale.t('bản tham khảo'));
    if (!i?.external) addTabImport(state.snapshot);
    $('#prefillPair').hidden = false;
    prefillPair(true);
  } else {
    add(MTLocale.t('Thêm truyện vào thư viện'), 'bookmark', 'translate', MTLocale.t('truyện'), true);
  }
  const canList = !!(i?.mangaId || readerFeed().length || state.snapshot?.catalogUrl);
  $('#seriesTab').textContent = canList ? MTLocale.t('Tải nhiều chương') : MTLocale.t('Danh sách chương');
  $('#seriesControls').hidden = !canList;
  $('#webSeries').hidden = canList;
  $('#seriesUnavailable').textContent = MTLocale.t('Chưa lấy được danh sách chương.');
  if (state.jobs) renderJobs(state.jobs);
}

function addTabImport(snapshot, readImage, webImages = false) {
  const count = snapshot?.pages.length;
  if (count || snapshot?.mangaPlusReady) {
    const button = el('button', {type: 'button', className: 'full-button ' + (readImage ? 'primary' : 'secondary')},
      icon('download'), snapshot.mangaPlusReady ? MTLocale.t('Nhập chương từ tab') : MTLocale.t('Nhập ') + count + MTLocale.t(' ảnh từ tab'));
    button.addEventListener('click', () => importFromTab(button, snapshot, readImage, webImages));
    $('#actions').append(button);
    if (!webImages && !snapshot.mangaPlusReady) {
      $('#actions').append(el('p', {className: 'hint', textContent: MTLocale.t('Ảnh đã hiển thị trên trang đang mở.')}));
    }
  } else if (snapshot?.overLimit) {
    $('#actions').append(el('p', {className: 'hint', textContent: MTLocale.t('Mỗi lần nhập từ tab hỗ trợ tối đa 100 ảnh.')}));
  }
}

function addRenderedImport(target, snapshot, info, webImages = false) {
  const readImage = async page => {
    const result = await MTReader.inspect(state.tabId, target, page);
    if (!result?.data) throw Error(result?.error || MTLocale.t('Trang đã thay đổi hoặc không đọc được ảnh.'));
    return result.data;
  };
  addTabImport({...target, ...snapshot, title: info?.title || snapshot.title,
    chapter: info?.chapter || snapshot.chapter}, readImage, webImages);
}

async function importFromTab(button, snapshot, readImage, webImages) {
  if (state.capturingTab) return;
  state.capturingTab = true;
  clearTimeout(state.timer);
  const buttons = webImages ? $('#actions').querySelectorAll('button') : [button];
  buttons.forEach(action => { action.disabled = true; });
  let readerPosition = null;
  try {
    if (snapshot.mangaPlus) {
      readerPosition = await MTMangaPlus.inspect(state.tabId, snapshot, 'position');
      if (!readerPosition) throw new Error(MTLocale.t('Hãy mở chương MANGA Plus ở chế độ cuộn dọc rồi thử lại.'));
      say(MTLocale.t('Đang cuộn và kiểm tra các khung trong trình đọc MANGA Plus…'));
      const prepared = await MTMangaPlus.inspect(state.tabId, snapshot, 'prepare');
      if (!prepared?.pages?.length) throw new Error(prepared?.error || MTLocale.t('Chưa nhận diện đủ ảnh chương MANGA Plus.'));
      snapshot = {...snapshot, pages: prepared.pages};
    }
    let remoteOrigins = new Set();
    if (webImages) {
      const tabOrigin = new URL(snapshot.source).origin;
      const cdnPages = snapshot.pages.filter(page => page.url?.startsWith('https://') &&
        new URL(page.url).origin !== tabOrigin && !new URL(page.url).port);
      const assets = [...cdnPages];
      try {
        const cover = snapshot.cover && new URL(snapshot.cover, snapshot.source);
        if (cover && cover.protocol === 'https:' && !cover.username && !cover.password &&
            !cover.port && cover.origin !== tabOrigin) assets.push({url: cover.href});
      } catch { /* malformed cover metadata */ }
      if (assets.length && await MTTab.requestImages(assets)) {
        remoteOrigins = new Set(cdnPages.map(page => new URL(page.url).origin));
      }
      const tab = await chrome.tabs.get(state.tabId);
      if (tab.url !== snapshot.url) throw new Error(MTLocale.t('Tab đã chuyển chương. Hãy mở lại popup trên chương muốn nhập.'));
    }
    if (!readImage) {
      if (!await MTTab.requestImages(snapshot.pages)) {
        say(MTLocale.t('Chrome chưa cấp quyền tải ảnh từ máy chủ của trang này.'), 'warn');
        return;
      }
      const tab = await chrome.tabs.get(state.tabId);
      const page = MT.parsePage(tab.url);
      if (page?.kind !== 'chapter' || page.id !== snapshot.id) {
        say(MTLocale.t('Tab đã chuyển chương. Hãy mở lại popup trên chương muốn nhập.'), 'warn');
        return;
      }
    }
    hint('');
    const result = await MTTab.sendImages(snapshot, state.info, (pageNumber, total) =>
      say(MTLocale.t('Đang gửi ảnh ') + pageNumber + '/' + total + MTLocale.t(' sang MangaT…')), readImage, remoteOrigins);
    say(MTLocale.t('Đã nhập ') + result.pages + MTLocale.t(' ảnh từ tab vào thư viện MangaT.'), 'ok');
  } catch (error) {
    const message = MTLocale.diagnostic(error.message) || MTLocale.t('Không thể gửi ảnh từ tab sang MangaT.');
    say(error.imagePage ? [
      snapshot.chapter && MTLocale.t('Chương ') + snapshot.chapter,
      MTLocale.t('Trang {page}', {page: error.imagePage}), message
    ].filter(Boolean).join(' · ') : message, 'bad');
  } finally {
    if (readerPosition) {
      await MTMangaPlus.inspect(state.tabId, snapshot, 'restore', readerPosition.top).catch(() => {});
    }
    buttons.forEach(action => { action.disabled = false; });
    state.capturingTab = false;
    pollNow();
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
    say(MTLocale.t('Chọn hai link chương MangaDex khác nhau.'), 'bad');
    return;
  }
  submit({kind: 'pair', id: source, role: 'translate', metadata: {reference}}, MTLocale.t('cặp Anh–Việt'));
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
    textContent: lang === READER_RELEASES ? MTLocale.t('Bản đang đọc') : languageName(lang)}));
  select.replaceChildren(...(options.length ? options : [el('option', {value: '', textContent: MTLocale.t('Không có dữ liệu')})]));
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
  const canChoose = state.page ? !!state.loadedLang : !$('#webRange').hidden;
  $('#seriesFooter').hidden = !canChoose || $('#seriesBox').hidden || !$('#settingsBox').hidden;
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
  $('#sPreview').hidden = !hasFeed || !state.picked.length;
  $('#sLoad').textContent = hasFeed ? MTLocale.t('Tải lại danh sách') : MTLocale.t('Tải danh sách chương');
  syncSeriesFooter();
}

function resetSeriesFeed() {
  state.feed = [];
  state.feedComplete = false;
  state.loadedLang = '';
  $('#sGroup').replaceChildren(el('option', {value: '', textContent: MTLocale.t('Tất cả nhóm')}));
  setRangeOptions('#sFrom', '#sTo', []);
}

function showSeriesFeed(feed, lang, complete = false) {
  state.feed = feed;
  state.feedComplete = complete;
  state.loadedLang = lang;
  const group = $('#sGroup').value;
  const groups = [...new Set(feed.map(x => x.group).filter(Boolean))].sort((a, b) => a.localeCompare(b, MTLocale.get()));
  $('#sGroup').replaceChildren(el('option', {value: '', textContent: MTLocale.t('Tất cả nhóm')}),
    ...groups.map(g => el('option', {value: g, textContent: g})));
  if (groups.includes(group)) $('#sGroup').value = group;
  updateMangaDexRange();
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
  say(MTLocale.t('Đang lấy danh sách chương…'));
  try {
    const {items, complete} = await MT.fetchFeed(state.info.mangaId, lang, {
      gap: state.settings.gapMs,
      onWait: (ms, n) => say(MTLocale.t('MangaDex đang giới hạn tốc độ. Chờ ') + Math.ceil(ms / 1000) + MTLocale.t(' giây rồi thử lại (lần ') + n + ').', 'warn'),
      onProgress: (n, total) => say(MTLocale.t('Đã lấy ') + n + '/' + total + MTLocale.t(' bản phát hành…'))
    });
    showSeriesFeed(items, lang, complete);
    say('');
  } catch (e) {
    fail(e);
    if ((await loadReaderFeed()).length) {
      if (!state.langs.includes(READER_RELEASES)) showLanguages([...state.langs, READER_RELEASES]);
      hint(MTLocale.t('Chọn “Bản đang đọc” để dùng danh sách có sẵn trên tab.'));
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

function setRangeOptions(from, to, options) {
  for (const [selector, label] of [[from, MTLocale.t('Đầu danh sách')], [to, MTLocale.t('Cuối danh sách')]]) {
    const select = $(selector);
    const previous = select.value;
    select.replaceChildren(el('option', {value: '', textContent: label}),
      ...options.map(row => el('option', {value: row.value, textContent: row.label})));
    if (options.some(row => row.value === previous)) select.value = previous;
  }
}

function recompute() {
  const from = bound('#sFrom');
  const to = bound('#sTo');
  const r = MT.selectSeries(state.feed, {from, to, group: $('#sGroup').value, limit: state.settings.limit});
  state.picked = r.picked;
  const pages = r.picked.reduce((a, c) => a + Math.max(0, c.pages), 0);
  const s = r.skipped;
  const skip = [[MTLocale.t('ngoài MangaDex'), s.external], [MTLocale.t('không có trang'), s.empty], [MTLocale.t('không có số chương'), s.unnumbered],
    [MTLocale.t('trùng số chương'), s.duplicate], [MTLocale.t('vượt giới hạn ') + state.settings.limit, s.overLimit]]
    .filter(x => x[1]).map(x => x[0] + ': ' + x[1]).join('; ');
  const knownPages = r.picked.length > 0 && r.picked.every(chapter => chapter.pages >= 0);
  const editionTotal = MT.chapterCount(state.feed, $('#sGroup').value);
  const fromReader = state.loadedLang === READER_RELEASES;
  const edition = state.feedComplete ? MTLocale.t('Bản đã chọn: ') + editionTotal + MTLocale.t(' chương')
    : fromReader ? MTLocale.t('Danh sách trên tab: ') + editionTotal + MTLocale.t(' chương') : '';
  const whole = state.chapterTotal === null ? '' : MTLocale.t('Cả bộ trên MangaDex: ') + state.chapterTotal + MTLocale.t(' chương');
  const picked = state.loadedLang
    ? MTLocale.t('Đã chọn tải ') + r.picked.length + MTLocale.t(' chương') + (knownPages ? ' (' + pages + MTLocale.t(' trang)') : '') : '';
  $('#sSummary').textContent = from !== null && to !== null && from > to
    ? MTLocale.t('Chọn chương kết thúc từ chương bắt đầu trở đi.') : [whole, edition, picked].filter(Boolean).join(' · ');
  $('#sSkipped').textContent = skip ? MTLocale.t('Bỏ qua — ') + skip + '.' : '';
  $('#sSource').textContent = MTLocale.t('Lấy từ tab MangaDex, theo bản phát hành đang đọc.');
  $('#sChapters').replaceChildren(...r.picked.map(chapter => el('li', {}, chapterLink(
    'https://mangadex.org/chapter/' + encodeURIComponent(chapter.id), MTLocale.t('Chương ') + chapter.chapter))));
  $('#sPreviewLabel').textContent = MTLocale.t('Chương đã chọn (') + r.picked.length + ')';
  $('#sStartLabel').textContent = r.picked.length ? MTLocale.t('Tải ') + r.picked.length + MTLocale.t(' chương') : MTLocale.t('Tải chương đã chọn');
  syncSeriesControls();
}

function updateMangaDexRange() {
  const {picked} = MT.selectSeries(state.feed, {group: $('#sGroup').value, limit: state.feed.length});
  const options = picked.map(row => ({value: String(row.n), label: MTLocale.t('Chương ') + row.chapter}));
  setRangeOptions('#sFrom', '#sTo', options);
  recompute();
}

for (const id of ['#sFrom', '#sTo']) $(id).addEventListener('change', recompute);
$('#sGroup').addEventListener('change', updateMangaDexRange);

$('#sStart').addEventListener('click', async () => {
  if (!state.page) return startWebBatch();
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
    say(MTLocale.t('Đã xếp ') + queued + MTLocale.t(' chương') + (duplicate ? ', ' + duplicate + MTLocale.t(' chương đã có trong hàng đợi hoặc thư viện') : '') + '.');
    hint('');
    setConn(true, MTLocale.t('Đã kết nối'));
  } catch (e) {
    fail(e);
    if (queued || duplicate) say(MTLocale.t('Đã xếp ') + queued + MTLocale.t(' chương trước khi gặp lỗi. ') + $('#status').textContent, 'bad');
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
  if (job.state === 'done') return {text: MTLocale.t('Đã có trong thư viện MangaT · 100%'), value: 100};
  if (job.state === 'failed') return {text: MTLocale.diagnostic(job.error) || MTLocale.t('Không tải được chương.')};
  if (job.state === 'pending') return {text: MTLocale.t('Đang chờ tải…')};
  if (!job.total) return {text: MTLocale.t('Đang lấy danh sách trang…')};
  if (job.completed === job.total) return {text: MTLocale.t('Đã lưu ') + job.total + MTLocale.t(' trang. Đang cập nhật thư viện…')};
  const value = Math.floor(100 * job.completed / job.total);
  return {text: MTLocale.t('Đang tải · ') + job.completed + '/' + job.total + MTLocale.t(' trang · ') + value + '%', value};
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
    : {text: state.submittingDownload ? MTLocale.t('Đang gửi yêu cầu tải…') : MTLocale.t('Đang chờ desktop cập nhật hàng đợi…')};
  const chapter = job?.chapter || (state.page?.id === item && state.info?.chapter);
  const title = chapter ? MTLocale.t('Chương ') + chapter : MTLocale.t('Chương');
  const role = (job?.role || state.download?.role) === 'reference' ? MTLocale.t(' (tham khảo)') : '';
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
  const counts = {processing: 0, pending: 0, failed: 0, done: 0};
  for (const job of jobs) {
    if (Object.hasOwn(counts, job.state)) counts[job.state]++;
  }
  const summary = [
    counts.processing ? counts.processing + MTLocale.t(' đang tải') : '',
    counts.pending ? counts.pending + MTLocale.t(' chờ') : '',
    counts.failed ? counts.failed + MTLocale.t(' lỗi') : ''
  ].filter(Boolean).join(' · ') || (counts.done ? counts.done + MTLocale.t(' đã xong') : MTLocale.t('Trống'));
  const label = $('#queueSummary');
  if (label.textContent !== summary) label.textContent = summary;
  label.dataset.tone = counts.failed ? 'bad' : counts.processing || counts.pending ? 'active' : '';
  if (!$('#queueBox').open) return;
  const list = jobs.slice().sort((a, b) => (RANK[a.state] ?? 4) - (RANK[b.state] ?? 4) || b.id - a.id).slice(0, 20);
  $('#jobsEmpty').textContent = MTLocale.t('Chưa có việc nào.');
  $('#jobsEmpty').hidden = list.length > 0;
  const activeRetry = document.activeElement?.dataset.retryId;
  let nextRetry;
  const chapters = new Map(state.feed.map(row => [row.id, row.chapter]));
  if (state.info?.kind === 'chapter') chapters.set(state.info.id, state.info.chapter);
  $('#jobs').replaceChildren(...list.map(j => {
    const li = el('li', {className: 'job'});
    li.dataset.state = j.state;
    const chapter = j.kind === 'chapter' && (j.chapter || chapters.get(j.item));
    const kind = MTLocale.t(KIND[j.kind] || j.kind);
    const title = j.kind === 'browser' ? kind : kind + ' ' + (chapter || String(j.item).slice(0, 8) + '…');
    li.append(el('div', {className: 'job-title'}, icon('file'), el('strong', {textContent: title})),
      el('span', {className: 'tag', textContent: (j.role === 'reference' ? MTLocale.t('tham khảo · ') : '') + MTLocale.t(STATE[j.state] || j.state)}));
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
      const text = rate ? MTLocale.t('MangaDex đang giới hạn yêu cầu. Nên đợi vài phút rồi thử lại.')
        : j.code === 'external' ? MTLocale.t('Chương dẫn ra website ngoài MangaDex, không tải được.') : (MTLocale.diagnostic(j.error) || MTLocale.t('Lỗi không rõ.'));
      li.append(el('div', {className: 'err', textContent: text}));
      if (j.code !== 'external' && j.kind !== 'browser') {
        const b = el('button', {type: 'button', className: 'retry',
          textContent: waitMs ? MTLocale.t('Chờ ') + Math.ceil(waitMs / 1000) + 's' : MTLocale.t('Thử lại'), disabled: waitMs > 0});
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

$('#queueBox').addEventListener('toggle', () => {
  if ($('#queueBox').open && state.jobs) renderJobs(state.jobs);
});

function retry(j) {
  if (cooling(j.id)) return;
  localStorage.setItem('mt-retry-' + j.id, String(Date.now()));
  renderJobs(state.jobs);
  const message = {kind: j.kind, id: j.item, role: j.role, force: true};
  if (j.kind === 'pair') message.metadata = {reference: j.reference};
  submit(message, MTLocale.t('thử lại'));
}

async function refreshQueue() {
  if (state.capturingTab) return;
  if (nextLanguage && !state.submittingBatch && !state.submittingDownload && !state.requestingWebBatch) {
    location.reload();
    return;
  }
  state.busy = true;
  let delay = 4000;
  const web = refreshWebBatch().catch(() => {});
  const chapter = downloadItem();
  const tracked = state.download;
  const submitting = state.submittingDownload;
  try {
    const r = await MT.sendNative({kind: 'status', chapter});
    const appearance = r.appearance;
    state.desktopAppearance = ['light', 'dark'].includes(appearance?.mode) &&
      typeof appearance.accent === 'string' && /^#[0-9a-f]{6}$/i.test(appearance.accent) ? appearance : null;
    applyTheme();
    const jobs = r.jobs || [];
    renderJobs(jobs);
    if (!submitting && tracked === state.download && chapter === downloadItem()) renderDownload(jobs);
    setConn(true, MTLocale.t('Đã kết nối'));
    state.failures = 0;
    delay = jobs.some(j => j.state === 'pending' || j.state === 'processing') ? 1000 : 12000;
  } catch (e) {
    if (state.capturingTab || MT.isLibraryBusy(e)) {
      delay = 1000;
      return;
    }
    state.failures++;
    setConn(false, MTLocale.t('Mất kết nối'));
    if (!state.jobs) {
      $('#queueSummary').textContent = MTLocale.t('Chưa lấy được');
      $('#jobsEmpty').textContent = MTLocale.t('Chưa lấy được hàng đợi.');
    }
    if (state.failures === 1) fail(e);
    delay = Math.min(60000, 4000 * 2 ** state.failures);
  } finally {
    await web;
    if (state.webBatch?.state === 'running') delay = Math.min(delay, 1000);
    state.busy = false;
    clearTimeout(state.timer);
    if (state.pollAgain) delay = 0;
    state.pollAgain = false;
    if (!state.capturingTab) state.timer = setTimeout(refreshQueue, delay);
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
  if (!state.page) recomputeWebRange();
  try { await MT.saveSettings(state.settings); } catch (e) { say(MTLocale.t('Không lưu được cài đặt.'), 'bad'); }
});
$('#settings').addEventListener('submit', event => event.preventDefault());

// ---- permissions ----------------------------------------------------------
const WHY = {
  nativeMessaging: 'Gửi yêu cầu tới app MangaT trên máy này.',
  contextMenus: 'Thêm mục MangaT vào menu chuột phải trên MangaDex.',
  storage: 'Lưu cài đặt của extension trên máy này.',
  activeTab: 'Đọc địa chỉ tab hiện tại, chỉ khi bạn bấm biểu tượng MangaT.',
  'https://api.mangadex.org/*': 'Hỏi API công khai của MangaDex về tên truyện và danh sách chương (không dùng cookie).',
  'https://comix.li/*': 'Đọc danh sách chương và ảnh bìa Comix trong tab nền.',
  'https://comix.to/*': 'Đọc danh sách chương và ảnh bìa Comix trong tab nền.',
  'https://*/*': 'Chỉ yêu cầu quyền cho website đang tải và máy chủ ảnh HTTPS đã nhận diện.',
  'http://*/*': 'Chỉ yêu cầu quyền cho website HTTP khi bạn chọn tải nhiều chương.',
  scripting: 'Đọc thông tin và ảnh truyện trong tab đọc.',
  alarms: 'Tiếp tục lượt tải chương khi Chrome đánh thức tiện ích.'
};
const isOrigin = p => p.includes('://');
const scope = p => isOrigin(p) ? {origins: [p]} : {permissions: [p]};

function permRow(name, optional) {
  const why = WHY[name] || 'Không có mô tả.';
  const row = el('div', {className: 'perm'}, el('strong', {textContent: name}),
    el('div', {textContent: MTLocale.t(why)}));
  if (!optional) return row;
  const status = el('span', {className: 'tag'});
  const button = el('button', {type: 'button'});
  const sync = async () => {
    const has = await chrome.permissions.contains(scope(name));
    status.textContent = has ? MTLocale.t('Đã cấp') : MTLocale.t('Chưa cấp');
    button.textContent = has ? MTLocale.t('Thu hồi') : MTLocale.t('Cấp quyền');
    button.dataset.has = has ? '1' : '';
  };
  // permissions.request must be called straight from the click handler (user gesture).
  button.addEventListener('click', () => {
    const p = button.dataset.has ? chrome.permissions.remove(scope(name)) : chrome.permissions.request(scope(name));
    p.then(sync, () => say(MTLocale.t('Không đổi được quyền.'), 'bad'));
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
  box.replaceChildren(el('p', {className: 'hint', textContent: MTLocale.t('Bắt buộc')}), ...required.map(n => permRow(n, false)),
    el('p', {className: 'hint', textContent: MTLocale.t('Tùy chọn')}),
    ...(optional.length ? optional.map(n => permRow(n, !['https://*/*', 'http://*/*'].includes(n)))
      : [el('p', {textContent: MTLocale.t('Hiện không có quyền tùy chọn nào.')})]));
}

// ---- start ----------------------------------------------------------------
function localizePopup() {
  const root = document.documentElement;
  root.lang = MTLocale.get();
  languageNames = new Intl.DisplayNames([root.lang], {type: 'language', fallback: 'none'});
  // At startup the DOM contains only the extension's static markup.
  const text = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (text.nextNode()) {
    const node = text.currentNode;
    const source = node.data.trim();
    const translated = MTLocale.t(source);
    if (source !== translated) node.data = node.data.replace(source, () => translated);
  }
  for (const node of document.querySelectorAll('[aria-label], [title], [placeholder]')) {
    for (const attribute of ['aria-label', 'title', 'placeholder']) {
      if (node.hasAttribute(attribute)) node.setAttribute(attribute, MTLocale.t(node.getAttribute(attribute)));
    }
  }
}

(async () => {
  const [settings, locale, cache] = await Promise.all([
    MT.loadSettings(),
    chrome.runtime.sendMessage({kind: 'sync-ui-language'}).catch(() => null),
    chrome.storage.local.get(MTLocale.key).catch(() => ({}))
  ]);
  state.settings = settings;
  MTLocale.set(locale?.language || cache[MTLocale.key]);
  localizePopup();
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== 'local' || !changes[MTLocale.key]) return;
    const language = changes[MTLocale.key].newValue;
    nextLanguage = MTLocale.valid(language) && language !== MTLocale.get() ? language : null;
    if (nextLanguage && !state.capturingTab) pollNow();
  });
  applyTheme();
  fillSettings();
  renderPermissions();
  detectPage();
  refreshQueue();
})();
