'use strict';

// One reusable background tab for a reader batch. Only the service worker
// owns the tab. Popup closure does not affect the batch.
const MTWebBatch = (() => {
  const KEY = 'webChapterBatch';
  const PAUSE = 'webChapterBatchPause';
  const TAB = 'webChapterBatchTab';
  const ALARM = 'mangat-web-chapters';
  let runner;
  let progress;
  let control = Promise.resolve();

  const read = async () => (await chrome.storage.local.get(KEY))[KEY];
  const save = batch => chrome.storage.local.set({[KEY]: batch});
  const text = (value, max) => typeof value === 'string' ? value.trim().slice(0, max) : '';
  const errorText = error => text(error?.message, 300) || 'Không tải được chương.';

  function sameChapter(url, expected) {
    try {
      const a = new URL(url), b = new URL(expected);
      const route = address => address.hash.startsWith('#/') ? address.hash : '';
      return a.origin === b.origin && a.pathname.replace(/\/$/, '') === b.pathname.replace(/\/$/, '') &&
        a.search === b.search && route(a) === route(b) && !a.username && !a.password;
    } catch { return false; }
  }

  async function start(request) {
    const target = MTReader.describe(request.source);
    if (!target || MT.parsePage(target.url)) throw new Error('Địa chỉ trang đọc không hợp lệ.');
    const origin = new URL(target.url).origin;
    const limit = (await MT.loadSettings()).limit;
    if (!Array.isArray(request.chapters) || !request.chapters.length || request.chapters.length > limit) {
      throw new Error('Chọn từ 1 đến ' + limit + ' chương.');
    }
    const chapters = new Map();
    for (const row of request.chapters) {
      const entry = MTReader.describe(row?.url);
      if (!entry || new URL(entry.url).origin !== origin || entry.url.length > 2000) {
        throw new Error('Danh sách có chương nằm ngoài trang đọc.');
      }
      const action = entry.mangaPlus && /^#\d+(?:[.,]\d+)?[A-Za-z]?$/.test(row.action) ? row.action : '';
      if (entry.mangaPlus && !action && entry.mangaPlus !== 'chapter') {
        throw new Error('Chương MANGA Plus chưa có trong danh sách đọc.');
      }
      const label = text(row.text, 180);
      chapters.set(entry.url + '\n' + action, {url: entry.url, action, text: label || action || 'Chương',
        number: action ? action.slice(1).replace(/^0+(?=\d)/, '') : text(row.number, 40), state: 'pending'});
    }
    const catalog = MTReader.describe(request.seriesSource);
    const catalogUrl = catalog && new URL(catalog.url);
    const seriesSource = catalogUrl?.origin === origin && !catalogUrl.search &&
      !catalogUrl.hash.startsWith('#/') && catalog.source.length <= 1600 ? catalog.source : '';
    const batch = {id: crypto.randomUUID(), title: text(request.title, 400) || target.name,
      origin, seriesSource, state: 'running', chapters: [...chapters.values()]};
    return enqueue(batch);
  }

  async function enqueue(batch) {
    if (!await chrome.permissions.contains({origins: [MTReader.hostPattern(batch.origin)]})) {
      throw new Error('Chrome chưa cấp quyền đọc chương trên website này.');
    }
    await MT.sendNative({kind: 'status'});
    await chrome.alarms.create(ALARM, {periodInMinutes: 1});
    await chrome.storage.local.remove(PAUSE);
    await save(batch);
    resume();
    return {ok: true};
  }

  async function waitForChapter(tabId, url) {
    const deadline = Date.now() + 25000;
    let ready;
    await chrome.tabs.update(tabId, {url});
    do {
      await MT.sleep(400);
      const tab = await chrome.tabs.get(tabId);
      if (tab.pendingUrl || !tab.url) continue;
      if (!sameChapter(tab.url, url)) {
        if (tab.status === 'complete' && tab.url !== 'about:blank') {
          throw new Error('Trang đã chuyển hướng sang địa chỉ khác.');
        }
        continue;
      }
      const target = MTReader.describe(tab.url, tab.title);
      ready = target;
      if (tab.status === 'complete') return ready;
    } while (Date.now() < deadline);
    if (ready) return ready;
    throw new Error('Trang chương không mở kịp.');
  }

  async function readChapter(batch, entry, tabId) {
    let target = await waitForChapter(tabId, entry.url);
    let snapshot;
    if (entry.action) {
      const visible = target.mangaPlus === 'chapter' && await MTReader.inspect(tabId, target);
      if (visible?.chapter !== entry.number) {
        ({target, snapshot} = await openMangaPlusChapter(batch.origin, tabId, target, entry));
      }
    }
    // Some readers render after the document load event.
    for (let attempt = 0; !snapshot && attempt < 4; attempt++) {
      snapshot = await MTReader.inspect(tabId, target);
      if (snapshot?.overLimit || snapshot?.pages?.length || snapshot?.mangaPlusReady ||
          (!target.cuu && !target.mangaPlus && snapshot?.chapterPage)) break;
      await MT.sleep(650);
      if (attempt < 3) snapshot = null;
    }
    if (snapshot?.mangaPlusReady) {
      const prepared = await MTMangaPlus.inspect(tabId, target, 'prepare');
      if (!prepared?.pages?.length) throw new Error(prepared?.error || 'Chưa nhận diện đủ ảnh chương MANGA Plus.');
      snapshot = {...snapshot, pages: prepared.pages};
    } else if (!target.cuu && !target.mangaPlus && snapshot?.chapterPage && !snapshot.overLimit) {
      const scanned = await MTReader.inspect(tabId, target, null, 'batch-scan');
      if (!scanned || (scanned.pages.length < snapshot.pages.length && !scanned.overLimit)) {
        throw new Error('Một số trang biến mất khi quét. Hãy thử lại.');
      }
      snapshot = scanned;
    }
    if (snapshot?.overLimit) throw new Error('Chương có hơn 100 ảnh.');
    if (snapshot?.scanLimited || snapshot?.pageGaps) throw new Error('Quét chưa đủ trang của chương.');
    if (!snapshot?.pages?.length) throw new Error(snapshot?.readerNotice || 'Không đọc được ảnh từ chương này.');
    const remoteOrigins = new Set();
    const imageOrigins = [...new Set(snapshot.pages.filter(page => page.url)
      .map(page => new URL(page.url).origin).filter(origin => origin.startsWith('https://') && origin !== batch.origin))];
    const required = [];
    for (const origin of imageOrigins) {
      const pattern = MTReader.hostPattern(origin);
      if (await chrome.permissions.contains({origins: [pattern]})) remoteOrigins.add(origin);
      else required.push(pattern);
    }
    const readImage = async page => {
      const result = await MTReader.inspect(tabId, target, page);
      if (!result?.data) {
        const error = new Error(result?.error || 'Ảnh trong chương đã thay đổi.');
        const pattern = page.url && MTReader.hostPattern(page.url);
        if (required.includes(pattern)) error.imagePermission = pattern;
        throw error;
      }
      return result.data;
    };
    await MTTab.sendImages({...target, ...snapshot, seriesSource: batch.seriesSource, batchCapture: true}, {
      title: batch.title, chapter: entry.number || snapshot.chapter
    }, (page, total) => { progress = {...progress, page, total}; }, readImage, remoteOrigins);
  }

  async function openMangaPlusChapter(origin, tabId, landing, entry) {
    const result = await MTMangaPlus.inspect(tabId, landing, 'open', entry.action);
    if (!result?.opened) throw new Error('Chương MANGA Plus không mở được từ danh sách.');
    const deadline = Date.now() + 25000;
    do {
      await MT.sleep(450);
      const tab = await chrome.tabs.get(tabId);
      const target = MTReader.describe(tab.url, tab.title);
      if (tab.pendingUrl || target?.mangaPlus !== 'chapter' || new URL(target.url).origin !== origin) continue;
      const snapshot = await MTReader.inspect(tabId, target).catch(() => null);
      if (snapshot?.chapter === entry.number) {
        if (snapshot.overLimit || snapshot.mangaPlusReady || !snapshot.readerNotice?.includes('chưa hiển thị ảnh')) {
          return {target, snapshot};
        }
      }
    } while (Date.now() < deadline);
    throw new Error('Không mở được chương đã chọn trong trình đọc MANGA Plus.');
  }

  async function ownedTab(batch) {
    const saved = (await chrome.storage.session.get(TAB))[TAB];
    if (saved?.batchId === batch.id) {
      const tab = await chrome.tabs.get(saved.tabId).catch(() => null);
      if (tab && (!tab.active || sameChapter(tab.pendingUrl || tab.url, saved.url))) return saved;
    }
    const tab = await chrome.tabs.create({active: false, url: 'about:blank'});
    const owned = {batchId: batch.id, tabId: tab.id};
    await chrome.storage.session.set({[TAB]: owned});
    return owned;
  }

  async function closeTab(owned) {
    if (!owned) return;
    const tab = await chrome.tabs.get(owned.tabId).catch(() => null);
    if (tab && (!tab.active || sameChapter(tab.pendingUrl || tab.url, owned.url))) {
      await chrome.tabs.remove(owned.tabId).catch(() => {});
    }
    await chrome.storage.session.remove(TAB);
  }

  async function drain() {
    const batch = await read();
    if (batch?.state !== 'running') return;
    let owned;
    try {
      await chrome.alarms.create(ALARM, {periodInMinutes: 1});
      if (!await chrome.permissions.contains({origins: [MTReader.hostPattern(batch.origin)]})) {
        throw new Error('Chrome chưa cấp quyền đọc chương trên website này.');
      }
      await MT.sendNative({kind: 'status'}).catch(() => {
        throw new Error('Mất kết nối với MangaT. Mở lại ứng dụng rồi tiếp tục.');
      });
      delete batch.problem;
      for (const entry of batch.chapters) {
        if (entry.state !== 'pending') continue;
        if ((await chrome.storage.local.get(PAUSE))[PAUSE] === batch.id) break;
        progress = {batchId: batch.id, chapter: entry.text};
        try {
          owned = await ownedTab(batch);
          owned.url = entry.url;
          await chrome.storage.session.set({[TAB]: owned});
          await readChapter(batch, entry, owned.tabId);
          entry.state = 'done';
        } catch (error) {
          entry.state = 'failed';
          entry.error = errorText(error);
          entry.imagePermission = error.imagePermission;
        }
        await save(batch);
        await MT.sleep(600);
      }
      batch.state = batch.chapters.some(entry => entry.state === 'pending') ? 'paused' : 'done';
    } catch (error) {
      batch.state = 'paused';
      batch.problem = errorText(error);
    } finally {
      progress = null;
      await save(batch);
      await closeTab(owned || (await chrome.storage.session.get(TAB))[TAB]).catch(() => {});
    }
  }

  function resume() {
    runner ??= drain().catch(console.error).finally(() => { runner = null; });
  }

  async function status() {
    const batch = await read();
    if (!batch) return null;
    if (batch.state === 'running') resume();
    const counts = {pending: 0, done: 0, failed: 0};
    for (const row of batch.chapters) counts[row.state]++;
    const failed = batch.chapters.filter(row => row.state === 'failed');
    const origins = [...new Set([MTReader.hostPattern(batch.origin), ...failed.map(row => row.imagePermission).filter(Boolean)])];
    return {title: batch.title, origin: batch.origin, state: batch.state, problem: batch.problem,
      counts, total: batch.chapters.length, origins,
      failures: failed.slice(0, 5).map(row => ({chapter: row.text, error: row.error})),
      progress: progress?.batchId === batch.id ? progress : null,
      pausing: (await chrome.storage.local.get(PAUSE))[PAUSE] === batch.id && batch.state === 'running'};
  }

  chrome.alarms.onAlarm.addListener(async ({name}) => {
    if (name !== ALARM) return;
    if ((await read())?.state === 'running') resume();
    else if (!runner) await chrome.alarms.clear(ALARM);
  });
  chrome.runtime.onStartup.addListener(resume);
  chrome.runtime.onInstalled.addListener(resume);

  function handle(request) {
    if (request.kind === 'web-batch-status') return status();
    const action = control.then(async () => {
      const batch = await read();
      if (request.kind === 'web-batch-pause') {
        if (batch?.state === 'running') await chrome.storage.local.set({[PAUSE]: batch.id});
        return {ok: true};
      }
      if (runner || batch?.state === 'running') {
        resume();
        throw new Error('MangaT đang tải một lượt chương. Hãy chờ lượt này kết thúc hoặc tạm dừng trước.');
      }
      if (request.kind === 'web-batch-start') return start(request);
      if (request.kind === 'web-batch-retry' && batch?.chapters.some(row => row.state !== 'done')) {
        for (const row of batch.chapters) {
          if (row.state === 'done') continue;
          row.state = 'pending';
          delete row.error;
          delete row.imagePermission;
        }
        batch.state = 'running';
        delete batch.problem;
        return enqueue(batch);
      }
      throw new Error('Không còn chương nào để tiếp tục.');
    });
    control = action.catch(() => {});
    return action;
  }

  return {handle};
})();
