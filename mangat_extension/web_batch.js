'use strict';

// The service worker owns the temporary tabs and keeps running after the popup closes.
const MTWebBatch = (() => {
  const KEY = 'webChapterBatch';
  const PAUSE = 'webChapterBatchPause';
  const TAB = 'webChapterBatchTab';
  const FOREGROUND = 'webChapterForegroundTab';
  const ALARM = 'mangat-web-chapters';
  let runner;
  let progress;
  const seriesCovers = new Map();
  let control = Promise.resolve();

  const read = async () => (await chrome.storage.local.get(KEY))[KEY];
  const save = batch => chrome.storage.local.set({[KEY]: batch});
  const text = (value, max) => typeof value === 'string' ? value.trim().slice(0, max) : '';
  const errorText = error => text(error?.message, 300) || 'Không tải được chương.';
  const readerError = message => Object.assign(new Error(message), {retryInForeground: true});
  const lacksPageList = (batch, snapshot) =>
    batch.tabId === undefined && snapshot?.pageNavigation && !snapshot.advertisedTotal;
  const paginationError = 'Trình đọc tách chương thành nhiều địa chỉ trang.';
  const chapterMatches = (target, snapshot) => !target.route?.number || !snapshot?.observedChapter ||
    target.route.number === snapshot.observedChapter;

  async function withLibraryRetry(run) {
    for (let attempt = 0; ; attempt++) {
      try {
        return await run();
      } catch (error) {
        if (attempt >= 7 || !MT.isLibraryBusy(error)) throw error;
        await MT.sleep(Math.min(2500, 300 * 2 ** attempt));
      }
    }
  }

  function sameChapter(url, expected) {
    try {
      const a = new URL(url), b = new URL(expected);
      const route = address => address.hash.startsWith('#/') ? address.hash : '';
      const target = MTReader.describe(a.href);
      const wanted = MTReader.describe(b.href);
      if (target?.viewer && wanted?.viewer) return target.viewer === wanted.viewer;
      if (target?.route && wanted?.route) {
        return a.origin === b.origin && target.route.series === wanted.route.series &&
          target.route.release === wanted.route.release && target.route.number === wanted.route.number &&
          a.search === b.search && route(a) === route(b);
      }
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
      if (!entry || entry.url.length > 2000 || new URL(entry.url).origin !== origin ||
          (target.route && entry.route?.series !== target.route.series)) {
        throw new Error('Danh sách có chương nằm ngoài trang đọc.');
      }
      const action = entry.mangaPlus && /^#\d+(?:[.,]\d+)?[A-Za-z]?$/.test(row.action) ? row.action : '';
      if (entry.mangaPlus && !action && entry.mangaPlus !== 'chapter') {
        throw new Error('Chương MANGA Plus chưa có trong danh sách đọc.');
      }
      const label = text(row.text, 180);
      const number = entry.route?.number || (action ? action.slice(1).replace(/^0+(?=\d)/, '') : text(row.number, 40));
      let guidePages;
      if (row.guidePages) {
        guidePages = row.guidePages;
        if (!Array.isArray(guidePages) || !guidePages.length || guidePages.length > 100 ||
            guidePages[0] !== entry.url || new Set(guidePages).size !== guidePages.length ||
            guidePages.some(url => typeof url !== 'string' || url.length > 2000 || MTReader.describe(url)?.url !== url ||
              new URL(url).origin !== origin)) throw new Error('Danh sách trang theo chương không hợp lệ.');
      }
      const key = entry.url + '\n' + action;
      if (!chapters.has(key)) chapters.set(key, {url: entry.url, action,
        text: label || action || 'Chương', number, ...(guidePages && {guidePages}), state: 'pending'});
    }
    const catalog = MTReader.describe(request.seriesSource);
    const catalogUrl = catalog && new URL(catalog.url);
    const seriesSource = catalogUrl?.origin === origin && !catalogUrl.search &&
      !catalogUrl.hash.startsWith('#/') && catalog.source.length <= 1600 ? catalog.source : '';
    const batch = {id: crypto.randomUUID(), title: text(request.title, 400) || target.name,
      origin, seriesSource, state: 'running', chapters: [...chapters.values()]};
    return enqueue(batch);
  }

  async function startTab(request) {
    const existing = await read();
    if (existing?.state === 'running') throw new Error('MangaT đang tải một lượt chương.');
    const tab = await chrome.tabs.get(request.tabId);
    const target = MTReader.describe(tab.url, tab.title);
    if (!target || MT.parsePage(target.url) || target.mangaPlus === 'title' ||
        !sameChapter(tab.url, request.source)) {
      throw new Error('Hãy mở chương muốn dịch rồi thử lại.');
    }
    const batch = {id: crypto.randomUUID(), title: text(request.title, 400), origin: new URL(tab.url).origin,
      seriesSource: '', state: 'running', tabId: tab.id,
      chapters: [{url: tab.url, number: target.route?.number, text: text(tab.title, 180), state: 'pending'}]};
    return enqueue(batch);
  }

  const hasSiteAccess = origin => chrome.permissions.contains({origins: MTReader.batchOrigins(origin)});

  async function wakeOnAccess() {
    const batch = await read();
    if (!batch?.awaitingAccess || !await hasSiteAccess(batch.origin)) return;
    delete batch.awaitingAccess;
    delete batch.problem;
    batch.state = 'running';
    await save(batch);
    resume();
  }

  async function enqueue(batch) {
    if (batch.tabId === undefined && !await hasSiteAccess(batch.origin)) {
      batch.state = 'paused';
      batch.awaitingAccess = true;
      batch.problem = 'Chrome chưa cấp quyền đọc chương trên website này.';
    }
    await chrome.alarms.create(ALARM, {periodInMinutes: 1});
    await chrome.storage.local.remove(PAUSE);
    await save(batch);
    if (batch.awaitingAccess) await wakeOnAccess();
    else resume();
    return {ok: true};
  }

  chrome.permissions.onAdded.addListener(() => {
    const action = control.then(wakeOnAccess);
    control = action.catch(console.error);
  });

  async function waitForChapter(tabId, url) {
    const deadline = Date.now() + (MTReader.describe(url)?.archive ? 60000 : 25000);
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
    throw readerError('Trang chương không mở kịp.');
  }

  async function readChapter(batch, entry, tabId, setReaderUrl) {
    const current = batch.tabId !== undefined && await chrome.tabs.get(tabId);
    if (current && !sameChapter(current.url, entry.url)) throw new Error('Tab đã chuyển chương.');
    let target = current ? MTReader.describe(current.url, current.title) : await waitForChapter(tabId, entry.url);
    if (!current && target.release) {
      const viewer = new URL('/read/' + target.release + '/1', batch.origin).href;
      await setReaderUrl(viewer);
      target = await waitForChapter(tabId, viewer);
    }
    if (!current && entry.guidePages) {
      const snapshot = await MTGuide.capture(tabId,target.url,entry.guidePages,batch.guideRule);
      batch.guideRule = snapshot.guideRule;
      await sendChapter(batch,entry,tabId,target,snapshot,true);
      return;
    }
    if (!current && (target.gunnerPage || target.archive)) {
      progress = {...progress, phase: 'scan'};
      const load = target.archive ? () => MTReader.archiveChapter(tabId, target, true) :
        () => MTReader.gunnerChapter(tabId, target);
      const snapshot = await load().catch(() => null);
      if (!snapshot?.pages.length && !snapshot?.overLimit) throw readerError('Không đọc đủ các trang được liệt kê trong mục lục.');
      if (target.archive && snapshot.catalogUrl) batch.seriesSource = snapshot.catalogUrl;
      await sendChapter(batch, entry, tabId, target, snapshot, true);
      return;
    }
    const expectedURL = target.url;
    let snapshot;
    if (entry.action) {
      const visible = target.mangaPlus === 'chapter' && await MTReader.inspect(tabId, target);
      if (visible?.chapter !== entry.number) {
        ({target, snapshot} = await openMangaPlusChapter(batch.origin, tabId, target, entry, setReaderUrl));
      }
    }
    // GlobalComix mounts the numbered reader after the release request completes.
    const attempts = target.viewer ? 50 : target.mangaPlus ? 8 : 16;
    for (let attempt = 0; !snapshot && attempt < attempts; attempt++) {
      const tab = await chrome.tabs.get(tabId);
      if (!entry.action && !sameChapter(tab.url, expectedURL)) throw new Error('Tab đã chuyển chương.');
      target = MTReader.describe(tab.url, tab.title);
      snapshot = await MTReader.inspect(tabId, target);
      if (chapterMatches(target, snapshot) &&
          (snapshot?.overLimit || snapshot?.pages?.length || snapshot?.mangaPlusReady || lacksPageList(batch, snapshot))) break;
      if (attempt < attempts - 1) {
        snapshot = null;
        await MT.sleep(500);
      }
    }
    if (snapshot?.overLimit) throw new Error('Chương có hơn 100 ảnh.');
    if (snapshot?.mangaPlusReady) {
      const position = current && await MTMangaPlus.inspect(tabId, target, 'position');
      try {
        await scanAndSend(batch, entry, tabId, target, snapshot);
      } finally {
        if (position) await MTMangaPlus.inspect(tabId, target, 'restore', position.top).catch(() => {});
      }
      return;
    }
    await scanAndSend(batch, entry, tabId, target, snapshot);
  }

  async function scanAndSend(batch, entry, tabId, target, snapshot) {
    if (target.release) throw readerError('Hãy mở trình đọc GlobalComix để tải ảnh chương.');
    if (lacksPageList(batch, snapshot)) throw new Error(paginationError);
    if (!chapterMatches(target, snapshot)) {
      throw readerError('Trang đọc đang hiển thị một chương khác.');
    }
    progress = {...progress, phase: 'scan'};
    if (snapshot?.mangaPlusReady) {
      const prepared = await MTMangaPlus.inspect(tabId, target, 'prepare');
      if (!prepared?.pages?.length) throw readerError(prepared?.error || 'Chưa nhận diện đủ ảnh chương MANGA Plus.');
      snapshot = {...snapshot, pages: prepared.pages};
    } else if (!target.mangaPlus && snapshot?.chapterPage && !snapshot.completeNumberedPages) {
      const scanned = await MTReader.inspect(tabId, target, null, 'batch-scan');
      if (!scanned) throw new Error('Tab đã chuyển chương trong lúc quét.');
      if (!chapterMatches(target, scanned)) throw readerError('Trang đọc đang hiển thị một chương khác.');
      if (scanned.pages.length < snapshot.pages.length && !scanned.overLimit) {
        scanned.pageGaps = true;
        scanned.expectedTotal = Math.max(scanned.expectedTotal || 0, snapshot.pages.length);
      }
      snapshot = scanned;
    }
    if (snapshot && !target.mangaPlus && !snapshot.overLimit) {
      const missingPages = !snapshot.pages?.length || snapshot.scanLimited || snapshot.pageGaps;
      const roles = [];
      if (missingPages) roles.push('reader');
      if (snapshot.weakTitle && (!batch.title || batch.title === target.name || batch.title === snapshot.title)) roles.push('title');
      if (roles.length) {
        const choice = await MTReader.assist(tabId, target, roles).catch(() => ({}));
        if (choice.readerToken) {
          target = {...target, readerToken: choice.readerToken};
          const retry = await MTReader.inspect(tabId, target, null, 'batch-scan');
          if (!retry || !chapterMatches(target, retry)) throw readerError('Tab đã chuyển chương.');
          const minimum = Math.max(snapshot.expectedTotal || 0, snapshot.pages?.length || 0);
          if (minimum > retry.pages.length || (snapshot.pages || []).some(page =>
            page.number && !retry.pages.some(found => found.number === page.number))) retry.pageGaps = true;
          retry.advertisedTotal ||= snapshot.advertisedTotal;
          if (retry.advertisedTotal && retry.advertisedTotal !== retry.pages.length) retry.pageGaps = true;
          snapshot = retry;
        }
        if (choice.title) snapshot = {...snapshot, title: choice.title, assistedTitle: true};
      }
    }
    if (lacksPageList(batch, snapshot)) throw new Error(paginationError);
    await sendChapter(batch, entry, tabId, target, snapshot);
  }

  async function sendChapter(batch, entry, tabId, target, snapshot, archive = false) {
    if (snapshot?.overLimit) throw new Error('Chương có hơn 100 ảnh.');
    if (snapshot?.scanLimited || snapshot?.pageGaps) throw readerError('Quét chưa đủ trang của chương.');
    if (!snapshot?.pages?.length) throw readerError(snapshot?.readerNotice || 'Không đọc được ảnh từ chương này.');
    const remoteOrigins = new Set();
    const imageOrigins = [...new Set(snapshot.pages.filter(page => page.url)
      .map(page => new URL(page.url).origin).filter(origin => origin.startsWith('https://') && (archive || origin !== batch.origin)))];
    const required = [];
    for (const origin of imageOrigins) {
      const pattern = MTReader.hostPattern(origin);
      if (await chrome.permissions.contains({origins: [pattern]})) remoteOrigins.add(origin);
      else required.push(pattern);
    }
    if (archive && required.length) {
      throw Object.assign(new Error('Cần cấp quyền đọc máy chủ ảnh.'), {imagePermission:required[0]});
    }
    const readImage = async page => {
      if (archive) throw readerError('Không tải được ảnh đã xác minh trong mục lục.');
      const result = await MTReader.inspect(tabId, target, page);
      if (!result?.data) {
        if (!result) throw new Error('Tab đã chuyển chương trong lúc tải ảnh.');
        const pattern = page.url && MTReader.hostPattern(page.url);
        if (required.includes(pattern)) {
          throw Object.assign(new Error('Cần cấp quyền đọc máy chủ ảnh.'), {imagePermission: pattern});
        }
        throw readerError(result.error || 'Ảnh trong chương đã thay đổi.');
      }
      return result.data;
    };
    progress = {...progress, phase: 'send', page: 0, total: snapshot.pages.length};
    const candidate = MTReader.describe(snapshot.catalogUrl || batch.seriesSource || target.seriesSource);
    let seriesSource = batch.seriesSource;
    let seriesTitle;
    if (!target.mangaPlus && candidate && !seriesSource) {
      const catalog = await readCatalog(target, candidate, true).catch(() => null);
      if (catalog) {
        seriesSource = candidate.source;
        seriesTitle = catalog.title;
      }
    }
    const readCover = async () => (seriesSource && await seriesCover(seriesSource)) ||
      (!archive && !target.viewer && await coverInTab(tabId, target.url, false));
    const release = target.viewer && MTReader.describe(entry.url);
    const source = entry.guidePages ? target.url : release?.release ? release.source : target.source;
    await withLibraryRetry(() => MTTab.sendImages({...target, ...snapshot, source, seriesSource,
      captureId: progress.captureId,
      ...(target.viewer && {cover: null}),
      backgroundCapture: true, batchCapture: batch.download ?? batch.tabId === undefined}, {
      title: (target.archive && snapshot.title) || seriesTitle || (snapshot.assistedTitle && snapshot.title) || batch.title || snapshot.title,
      chapter: (target.archive && snapshot.chapter) || target.route?.number || entry.number || snapshot.chapter
    }, (page, total) => { progress = {...progress, page, total}; }, readImage, remoteOrigins, readCover));
    entry.unverifiedTotal = !target.mangaPlus && snapshot.advertisedTotal !== snapshot.pages.length;
  }

  async function coverInTab(tabId, url, titlePage) {
    const target = MTReader.describe(url);
    if (target?.archive) {
      const snapshot = await MTReader.archiveChapter(tabId, target);
      const cover = snapshot?.cover || (await MTReader.assist(tabId, target, ['cover']).catch(() => ({}))).cover;
      return cover ? MTTab.captureCover({source: url, cover}) : null;
    }
    const cover = await MTReader.inspectCover(tabId, url, titlePage);
    if (cover?.data) return cover.data;
    if (cover?.urls?.[0]) {
      const data = await MTTab.captureCover({source: url, cover: cover.urls[0]});
      if (data) return data;
    }
    if (target && !MT.parsePage(url) && !target.mangaPlus) {
      const choice = await MTReader.assist(tabId, target, ['cover']).catch(() => ({}));
      if (choice.cover) {
        const result = await MTReader.inspectCover(tabId, url, titlePage, choice.cover);
        return result?.data || MTTab.captureCover({source: url, cover: choice.cover});
      }
    }
    return null;
  }

  function seriesCover(url) {
    if (!seriesCovers.has(url)) {
      const cover = inSeriesTab(url, async (tab, current) => ({data: await coverInTab(tab, current.url, true)}))
        .then(result => result?.data).catch(() => null);
      seriesCovers.set(url, cover);
      cover.then(data => {
        if (!data && seriesCovers.get(url) === cover) seriesCovers.delete(url);
      });
    }
    return seriesCovers.get(url);
  }

  async function inSeriesTab(url, inspect) {
    const expected = MTReader.describe(url);
    if (!expected || !await chrome.permissions.contains({origins: [MTReader.hostPattern(url)]})) return null;
    const tab = await chrome.tabs.create({active: false, url});
    const deadline = Date.now() + 12000;
    try {
      do {
        await MT.sleep(400);
        const current = await chrome.tabs.get(tab.id);
        if (current.pendingUrl || current.status !== 'complete') continue;
        if (!sameChapter(current.url, url)) return null;
        const result = await inspect(tab.id, MTReader.describe(current.url, current.title));
        if (result) return result;
      } while (Date.now() < deadline);
      return null;
    } finally {
      await closeTab({tabId: tab.id});
    }
  }

  async function readCatalog(target, catalog, chapterPage) {
    if (!catalog || new URL(catalog.url).origin !== new URL(target.url).origin) return null;
    let triedAI = false;
    return inSeriesTab(catalog.url, async (tab, current) => {
      let result = await MTReader.inspect(tab, {
        ...current, catalogKnown: chapterPage, catalogSeriesPath: target.route?.series, catalogNumbered: !!target.route
      }, null, 'visible-catalog');
      if (!result?.chapters.length && !triedAI) {
        triedAI = true;
        const choice = await MTReader.assist(tab, current, ['title', 'chapters']).catch(() => ({}));
        if (choice.chapters) result = choice;
      }
      if (!result?.chapters.length || (chapterPage &&
          !result.chapters.some(chapter => sameChapter(chapter.url, target.url)))) return null;
      return result;
    });
  }

  async function openMangaPlusChapter(origin, tabId, landing, entry, setReaderUrl) {
    const result = await MTMangaPlus.inspect(tabId, landing, 'open', entry.action);
    if (!result?.opened) throw readerError('Chương MANGA Plus không mở được từ danh sách.');
    const deadline = Date.now() + 25000;
    do {
      await MT.sleep(450);
      const tab = await chrome.tabs.get(tabId);
      const target = MTReader.describe(tab.url, tab.title);
      if (tab.pendingUrl || target?.mangaPlus !== 'chapter' || new URL(target.url).origin !== origin) continue;
      const snapshot = await MTReader.inspect(tabId, target).catch(() => null);
      if (snapshot?.chapter === entry.number) {
        await setReaderUrl?.(target.url);
        if (snapshot.overLimit || snapshot.mangaPlusReady || !snapshot.readerNotice?.includes('chưa hiển thị ảnh')) {
          return {target, snapshot};
        }
      }
    } while (Date.now() < deadline);
    throw readerError('Không mở được chương đã chọn trong trình đọc MANGA Plus.');
  }

  async function ownedTab(batch) {
    const saved = (await chrome.storage.session.get(TAB))[TAB];
    if (saved?.batchId === batch.id) {
      const tab = await chrome.tabs.get(saved.tabId).catch(() => null);
      if (tab && isOwnedUrl(tab.pendingUrl || tab.url, saved.url)) return saved;
    }
    await closeTab(saved, TAB);
    const tab = await chrome.tabs.create({active: false, url: 'about:blank'});
    const owned = {batchId: batch.id, tabId: tab.id};
    await chrome.storage.session.set({[TAB]: owned});
    return owned;
  }

  const isOwnedUrl = (url, expected) => url === 'about:blank' || sameChapter(url, expected);

  async function closeTab(owned, key) {
    if (!owned) return;
    // Only callers that created a temporary tab supply its ID. A redirect still belongs to that tab.
    if (owned.previousTabId !== undefined) {
      const tab = await chrome.tabs.get(owned.tabId).catch(() => null);
      if (tab?.active) {
        const previous = await chrome.tabs.get(owned.previousTabId).catch(() => null);
        if (previous && previous.windowId === tab.windowId) {
          await chrome.tabs.update(previous.id, {active: true}).catch(() => {});
        }
      }
    }
    await chrome.tabs.remove(owned.tabId).catch(() => {});
    if (key) await chrome.storage.session.remove(key);
  }

  async function readOwnedChapter(batch, entry, owned, key) {
    const setReaderUrl = async url => {
      owned.url = url;
      await chrome.storage.session.set({[key]: owned});
    };
    await setReaderUrl(entry.url);
    await readChapter(batch, entry, owned.tabId, setReaderUrl);
  }

  async function readWithFallback(batch, entry, owned) {
    try {
      await readOwnedChapter(batch, entry, owned, TAB);
    } catch (error) {
      if (!error.retryInForeground || error.imagePermission ||
          (await chrome.runtime.getContexts?.({contextTypes: ['POPUP']}))?.length) throw error;
      const background = await chrome.tabs.get(owned.tabId).catch(() => null);
      const [previous] = await chrome.tabs.query({active: true,
        ...(background ? {windowId: background.windowId} : {currentWindow: true})});
      const tab = await chrome.tabs.create({active: true, url: 'about:blank',
        ...(background && {windowId: background.windowId})});
      const foreground = {batchId: batch.id, tabId: tab.id, previousTabId: previous?.id};
      progress = {...progress, foreground: true};
      try {
        await readOwnedChapter(batch, entry, foreground, FOREGROUND);
      } finally {
        await closeTab(foreground, FOREGROUND).catch(() => {});
      }
    }
  }

  async function drain() {
    const batch = await read();
    if (batch?.state !== 'running') return;
    let owned;
    const orderedManhwaBuddy = batch.tabId === undefined && batch.origin === 'https://manhwabuddy.com';
    let blockedByChapter = false;
    try {
      await closeTab((await chrome.storage.session.get(FOREGROUND))[FOREGROUND], FOREGROUND);
      await chrome.alarms.create(ALARM, {periodInMinutes: 1});
      if (batch.tabId === undefined && !await hasSiteAccess(batch.origin)) {
        throw new Error('Chrome chưa cấp quyền đọc chương trên website này.');
      }
      await withLibraryRetry(() => MT.sendNative({kind: 'status'})).catch(error => {
        throw new Error(MT.describe(error).text);
      });
      delete batch.problem;
      for (const entry of batch.chapters) {
        if (orderedManhwaBuddy && entry.state === 'failed') {
          blockedByChapter = true;
          break;
        }
        if (entry.state !== 'pending') continue;
        if ((await chrome.storage.local.get(PAUSE))[PAUSE] === batch.id) break;
        const captureId = crypto.randomUUID();
        progress = {batchId: batch.id, chapter: entry.text, captureId};
        try {
          // The card can appear while the reader is still discovering its pages.
          // An older native host can still accept the actual capture.
          const target = MTReader.describe(entry.url);
          await MT.sendNative({kind: 'browser-capture-start', captureId, mode: 'rendered',
            source: target.source, seriesSource: batch.seriesSource, chapter: entry.number}).catch(() => {});
          if (batch.tabId !== undefined) {
            await readChapter(batch, entry, batch.tabId);
          } else {
            owned = await ownedTab(batch);
            await readWithFallback(batch, entry, owned);
          }
          entry.state = 'done';
        } catch (error) {
          await MT.sendNative({kind: 'browser-capture-stop', captureId}).catch(() => {});
          entry.state = 'failed';
          entry.error = errorText(error);
          entry.imagePage = error.imagePage;
          entry.imagePermission = error.imagePermission;
          if (entry.guidePages && entry.error.includes('(HTTP 429)')) {
            batch.problem = entry.error;
            break;
          }
        }
        await save(batch);
        if (orderedManhwaBuddy && entry.state === 'failed') {
          blockedByChapter = true;
          break;
        }
        await MT.sleep(600);
      }
      if (blockedByChapter) batch.problem = 'Đã dừng ở chương lỗi đầu tiên. Tải phần còn lại để thử lại từ chương đó.';
      batch.state = blockedByChapter || batch.chapters.some(entry => entry.state === 'pending') ? 'paused' : 'done';
    } catch (error) {
      batch.state = 'paused';
      batch.problem = errorText(error);
    } finally {
      progress = null;
      seriesCovers.clear();
      const savedTab = (await chrome.storage.session.get(TAB).catch(() => ({})))[TAB];
      await closeTab(owned || savedTab, TAB).catch(() => {});
      await save(batch);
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
    const origins = [...new Set([...MTReader.batchOrigins(batch.origin), ...failed.map(row => row.imagePermission).filter(Boolean)])];
    return {title: batch.title, origin: batch.origin, state: batch.state, problem: batch.problem,
      counts, total: batch.chapters.length, origins,
      unverified: batch.chapters.filter(row => row.state === 'done' && row.unverifiedTotal).length,
      failures: failed.slice(0, 5).map(row => ({chapter: row.text, number: row.number, page: row.imagePage, error: row.error})),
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

  async function handle(request) {
    if (request.kind === 'web-batch-status') return status();
    if (request.kind === 'web-series-cover' || request.kind === 'web-series-catalog') {
      const target = MTReader.describe(request.source);
      const catalog = MTReader.describe(request.catalog);
      if (!target || !catalog || new URL(target.url).origin !== new URL(catalog.url).origin) return null;
      if (request.kind === 'web-series-cover') return {cover: await seriesCover(catalog.url)};
      return readCatalog(target, catalog, request.chapterPage === true);
    }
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
      if (request.kind === 'web-tab-import') return startTab(request);
      if (request.kind === 'web-batch-retry' && batch?.chapters.some(row => row.state !== 'done')) {
        for (const row of batch.chapters) {
          if (row.state === 'done') continue;
          row.state = 'pending';
          delete row.error;
          delete row.imagePage;
          delete row.imagePermission;
        }
        batch.state = 'running';
        batch.download ??= batch.tabId === undefined;
        delete batch.tabId;  // A retry may outlive the reader tab used for the original click.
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
