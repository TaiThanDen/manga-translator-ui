'use strict';

const MTTab = (() => {
  const MAX_PAGES = 100;
  const MAX_IMAGE = 24 * 1024 * 1024;
  const CHUNK = 36 * 1024;

  // This function runs in the tab's isolated world. It reads the rendered
  // reader and never reaches into its session or makes network requests.
  function readReader() {
    const text = node => (node?.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 400);
    const links = [...document.querySelectorAll('a[href]')];
    const chapterText = /(?:^|[\s·|–—-])(?:chapter|chương|ch\.)\s*#?(\d+(?:[.,]\d+)?)(?=$|[\s:·|–—-])/i;
    const path = location.pathname.split('/');
    const visible = node => node.getClientRects().length > 0;
    const workLinks = links.filter(a => a.origin === location.origin &&
      /^\/title\/[\da-f-]{36}(?:\/|$)/i.test(a.pathname));
    const workIds = new Set(workLinks.map(a => a.pathname.split('/')[2].toLowerCase()));
    const titleLink = workLinks.find(a => a.classList.contains('reader--header-manga')) ||
      (workIds.size === 1 ? workLinks.find(a => visible(a) && text(a)) || workLinks[0] : null);
    const groupLink = links.find(a => visible(a) && a.origin === location.origin &&
      /^\/group\/[\da-f-]{36}(?:\/|$)/i.test(a.pathname) && text(a));
    const og = key => document.querySelector('meta[property="og:' + key + '"]')?.content || '';
    const documentName = (og('title') || document.title).replace(/\s+[-|·–—]\s+MangaDex\s*$/i, '').trim();
    const labels = document.querySelectorAll('h1,h2,[role="heading"],button,[aria-label]');
    const chapter = documentName.match(chapterText)?.[1] || [...labels].filter(visible)
      .map(node => (node.getAttribute('aria-label') || text(node)).match(/^(?:chapter|chương)\s*#?(\d+(?:[.,]\d+)?)\s*$/i)?.[1])
      .find(Boolean) || '';
    const fallbackTitle = documentName.split(/\s+[|·–—-]\s+/).find(part =>
      part && !chapterText.test(part) && !/^(?:page\s*)?\d+(?:\s*\/\s*\d+)?$/i.test(part) &&
      !/^MangaDex$/i.test(part));
    const primaryTitle = path[1] === 'title' ? text(document.querySelector('h1')) : text(titleLink);
    const language = links.find(a => visible(a) && a.rel === 'alternate' &&
      a.origin === location.origin && a.pathname === location.pathname)?.hreflang || '';
    const pages = path[1] === 'chapter' ? [...document.images].filter(image =>
      image.complete && image.naturalWidth > 0 && visible(image)).map(image => ({
      url: image.currentSrc || image.src,
      page: image.alt.match(/^(?:page|trang)\s*#?(\d+)\s*$/i)?.[1] || ''
    })) : [];
    const releases = path[1] === 'chapter' ?
      [...document.querySelectorAll('#chapter-selector li[data-value]')].slice(0, 3000).map(row => ({
        id: row.dataset.value, label: text(row)
      })) : [];
    const catalogRequests = path[1] === 'chapter' ? performance.getEntriesByType('resource')
      .map(entry => entry.name).filter(name =>
        name.startsWith('https://api.mangadex.org/manga/') && name.includes('/aggregate?')).slice(-12) : [];
    const covers = [];
    for (const node of document.querySelectorAll(
      'meta[property="og:image"], meta[property="og:image:secure_url"], meta[name="twitter:image"], link[rel="image_src"]')) {
      covers.push({url: node.content || node.href, metadata: true});
    }
    for (const node of document.querySelectorAll('img, picture source')) {
      for (const url of [node.currentSrc, node.getAttribute('src'), node.getAttribute('data-src')]) {
        if (url?.includes('/covers/')) covers.push({url});
      }
      for (const srcset of [node.getAttribute('srcset'), node.getAttribute('data-srcset')]) {
        for (const entry of (srcset || '').split(',')) {
          const url = entry.trim().split(/\s+/)[0];
          if (url.includes('/covers/')) covers.push({url});
        }
      }
    }
    return {
      url: location.href,
      title: (primaryTitle || fallbackTitle || '').slice(0, 400),
      primaryTitle,
      manga: path[1] === 'title' ? location.href : titleLink?.href,
      chapter, group: text(groupLink), language, covers, pages, releases, catalogRequests
    };
  }

  function cdnURL(value) {
    try {
      const url = new URL(value);
      const host = url.hostname;
      if (url.protocol === 'https:' && !url.port && !url.username && !url.password &&
          !url.search && !url.hash && (host === 'uploads.mangadex.org' ||
          host === 'mangadex.network' || host.endsWith('.mangadex.network'))) return url;
    } catch { /* malformed URL from the page */ }
    return null;
  }

  function normalize(raw, expected) {
    const page = MT.parsePage(raw?.url);
    if (!page || page.kind !== expected.kind || page.id !== expected.id) return null;
    const manga = MT.parsePage(raw.manga);
    const mangaId = page.kind === 'title' ? page.id : manga?.kind === 'title' ? manga.id : '';
    const cover = findCover(raw.covers || [{url: raw.cover, metadata: true}], raw.url, mangaId);
    const captured = [];
    const seen = new Set();
    let hash;
    for (const item of raw.pages || []) {
      const url = cdnURL(item.url);
      const match = url?.pathname.match(/^\/data(?:-saver)?\/([a-f0-9]{32,128})\/([a-z0-9_-]+\.(?:jpe?g|png|webp|gif))$/i);
      if (!match || (hash && hash !== match[1]) || seen.has(match[2])) continue;
      hash = match[1];
      seen.add(match[2]);
      captured.push({url: url.href, page: /^\d{1,3}$/.test(item.page) ? Number(item.page) : null});
    }
    const numbered = captured.every(entry => entry.page > 0) &&
      new Set(captured.map(entry => entry.page)).size === captured.length;
    if (numbered) captured.sort((a, b) => a.page - b.page);
    else for (const entry of captured) entry.page = null;
    const releases = readerReleases(raw.releases || [], page);
    return {
      ...page, title: raw.title || '', chapter: raw.chapter || '', group: raw.group || '',
      primaryTitle: raw.primaryTitle || '',
      lang: /^[a-z]{2,3}(?:-[a-z]{2,4})?$/i.test(raw.language) ? raw.language.toLowerCase() : '',
      mangaId: mangaId || cover?.id || '',
      cover: cover?.file, coverUrl: cover?.url,
      pages: captured.length <= MAX_PAGES ? captured : [], overLimit: captured.length > MAX_PAGES,
      releases, catalogUrl: readerCatalogUrl(raw.catalogRequests || [], mangaId || cover?.id)
    };
  }

  function readerReleases(rows, page) {
    if (page.kind !== 'chapter') return [];
    const unique = new Map();
    for (const row of rows) {
      const release = MT.parsePage('https://mangadex.org/chapter/' + row.id);
      const match = row.label.match(/^(?:Chapter|Chương|Ch\.)\s*#?\s*(\d+(?:[.,]\d+)?)(?=\s|:|$)/i);
      if (!release || release.id !== row.id.toLowerCase() || !match || unique.has(release.id)) continue;
      unique.set(release.id, {
        id: release.id, chapter: match[1].replace(',', '.'), title: '',
        pages: -1, external: false, lang: '', group: ''
      });
    }
    // The same sidebar can briefly contain the previous chapter's releases during navigation.
    return unique.has(page.id) ? [...unique.values()] : [];
  }

  function readerCatalogUrl(requests, mangaId) {
    for (const value of [...requests].reverse()) {
      let url;
      try { url = new URL(value); } catch { continue; }
      const match = url.pathname.match(/^\/manga\/([a-f0-9-]{36})\/aggregate$/);
      if (url.origin !== 'https://api.mangadex.org' || url.username || url.password || !match ||
          (mangaId && mangaId !== match[1]) || MT.parsePage('https://mangadex.org/title/' + match[1])?.id !== match[1]) continue;
      const lang = url.searchParams.get('translatedLanguage[]');
      const groups = url.searchParams.getAll('groups[]');
      if (!/^[a-z]{2,3}(?:-[a-z]{2,4})?$/.test(lang || '') || groups.length > 12 ||
          groups.some(group => MT.chapterId('https://mangadex.org/chapter/' + group) !== group)) continue;
      const query = new URLSearchParams([['translatedLanguage[]', lang], ...groups.map(group => ['groups[]', group])]);
      return url.origin + url.pathname + '?' + query;
    }
    return '';
  }

  async function readCatalog(url, releaseId) {
    if (location.origin !== 'https://mangadex.org' ||
        location.pathname.split('/').slice(1, 3).join('/') !== 'chapter/' + releaseId) return null;
    const response = await fetch(url, {credentials: 'omit', redirect: 'error', signal: AbortSignal.timeout(5000)});
    if (!response.ok) return null;
    const data = await response.json();
    if (data.result !== 'ok' || !data.volumes) return null;
    const rows = Object.values(data.volumes).flatMap(volume => Object.values(volume.chapters || {}));
    return rows.length <= 3000 ? rows.map(row => ({
      id: row.id, chapter: row.chapter, unavailable: row.isUnavailable,
      current: row.id === releaseId || (Array.isArray(row.others) && row.others.includes(releaseId))
    })) : null;
  }

  async function loadCatalog(tabId, snapshot) {
    const [execution] = await chrome.scripting.executeScript({
      target: {tabId}, func: readCatalog, args: [snapshot.catalogUrl, snapshot.id]
    });
    const rows = execution?.result || [];
    if (!rows.some(row => row.current && !row.unavailable)) return [];
    return readerReleases(rows.filter(row => !row.unavailable && typeof row.chapter === 'string').map(row => ({
      id: row.current ? snapshot.id : row.id,
      label: 'Chapter ' + row.chapter
    })), snapshot);
  }

  function findCover(candidates, pageUrl, mangaId) {
    for (const {url: value, metadata} of candidates) {
      if (!value || (!mangaId && !metadata)) continue;
      let url;
      try { url = cdnURL(new URL(value, pageUrl).href); } catch { continue; }
      const match = url?.pathname.match(/^\/covers\/([a-f0-9-]{36})\/([a-z0-9_-]+\.(?:jpe?g|png|webp|gif))(?:\.\d+\.(?:jpe?g|webp))?$/i);
      const id = match?.[1].toLowerCase();
      if (!id || (mangaId && id !== mangaId) || !MT.parsePage('https://mangadex.org/title/' + id)) continue;
      return {id, file: match[2], url: url.href};
    }
    return null;
  }

  async function inspect(tabId, expected) {
    const [execution] = await chrome.scripting.executeScript({target: {tabId}, func: readReader});
    return normalize(execution?.result, expected);
  }

  function fromTabTitle(value, kind) {
    const text = typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '';
    const name = text.replace(/\s+[-|·–—]\s+MangaDex$/i, '');
    if (!name || /^MangaDex$/i.test(name)) return {};
    if (kind === 'title') return {title: name.slice(0, 400)};
    const chapterFirst = name.match(/^(?:\d+\s*\|\s*)?(?:chapter|chương|ch\.)\s*#?(\d+(?:[.,]\d+)?)\s+[-|·–—]\s+(.+)$/i);
    if (chapterFirst) return {chapter: chapterFirst[1], title: chapterFirst[2].slice(0, 400)};
    const chapterLast = name.match(/^(.+)\s+[-|·–—]\s+(?:chapter|chương|ch\.)\s*#?(\d+(?:[.,]\d+)?)$/i);
    return chapterLast ? {title: chapterLast[1].slice(0, 400), chapter: chapterLast[2]} : {};
  }

  async function requestImages(pages) {
    const origins = [...new Set(pages.map(page => new URL(page.url).origin + '/*'))];
    return chrome.permissions.request({origins});
  }

  async function fetchRemoteImage(page, siteOrigin, timeout = 25000, cache = 'force-cache') {
    const readerAsset = siteOrigin === 'https://globalcomix.com' &&
      new URL(page.url).origin === 'https://reader-cdn.globalcomix.com';
    const response = await fetch(page.url, {
      credentials: readerAsset ? 'include' : 'omit',
      redirect: 'error', cache, signal: AbortSignal.timeout(timeout)
    });
    if (!response.ok || !response.body) {
      const error = new Error('Máy chủ ảnh trả HTTP ' + response.status + '.');
      error.status = response.status;
      throw error;
    }
    if (Number(response.headers.get('content-length')) > MAX_IMAGE) throw Error('Ảnh vượt giới hạn 24 MiB.');
    return response;
  }

  async function* imageChunks(response) {
    const reader = response.body.getReader();
    let size = 0;
    try {
      for (;;) {
        const {done, value} = await reader.read();
        if (done) break;
        size += value.length;
        if (size > MAX_IMAGE) throw Error('Ảnh vượt giới hạn 24 MiB.');
        yield value;
      }
    } finally {
      await reader.cancel().catch(() => {});
    }
  }

  async function fetchImageWithRetry(page, siteOrigin, timeout) {
    for (let attempt = 0; ; attempt++) {
      try {
        const response = await fetchRemoteImage(page, siteOrigin, timeout, attempt ? 'reload' : 'force-cache');
        const chunks = [];
        for await (const chunk of imageChunks(response)) chunks.push(chunk);
        // A disconnected source cannot leave a partial image in the native stream.
        return new Response(new Blob(chunks));
      } catch (error) {
        const transient = ['TypeError', 'TimeoutError', 'NetworkError', 'AbortError'].includes(error.name) ||
          error.status === 408 || error.status >= 500;
        if (!transient || attempt >= 2) {
          if (error.name === 'TimeoutError') throw new Error('Hết thời gian tải ảnh.', {cause: error});
          throw error;
        }
        await MT.sleep(500 * (attempt + 1));
      }
    }
  }

  async function sendRemoteImage(response, send) {
    for await (const value of imageChunks(response)) {
      for (let offset = 0; offset < value.length; offset += CHUNK) {
        const chunk = value.subarray(offset, offset + CHUNK);
        await send({kind: 'chunk', data: btoa(String.fromCharCode(...chunk))});
      }
    }
  }

  async function acquireImage(page, siteOrigin, readImage, useRemote, strictRemote) {
    let remoteError;
    if (useRemote) {
      try {
        const response = await fetchImageWithRetry(page, siteOrigin, strictRemote ? 60000 : 25000);
        return {response};
      } catch (error) {
        if (!readImage || strictRemote) throw error;
        remoteError = error;
      }
    }
    try {
      return {data: await readImage(page)};
    } catch (error) {
      // Keep the original HTTP failure or timeout when the tab fallback fails as well.
      if (remoteError) error.message = remoteError.message;
      throw error;
    }
  }

  async function captureCover(snapshot) {
    const source = snapshot.coverUrl || (snapshot.source && snapshot.cover);
    if (!source) return;
    try {
      const url = new URL(source, snapshot.source || snapshot.url);
      if (url.protocol !== 'https:' || url.username || url.password) return;
      const globalCover = url.origin === 'https://globalcomix.com' &&
        url.pathname.startsWith('/img/processed/comic-cover/');
      const response = await fetch(url.href, {
        credentials: 'omit', redirect: globalCover ? 'follow' : 'error',
        cache: 'force-cache', signal: AbortSignal.timeout(8000)
      });
      if (!response.ok || !response.body) return;
      if (globalCover && !['https://globalcomix.com', 'https://img.globalcomix.com'].includes(new URL(response.url).origin)) return;
      const chunks = [];
      let size = 0;
      const reader = response.body.getReader();
      try {
        for (;;) {
          const {done, value} = await reader.read();
          if (done) break;
          size += value.length;
          if (size > 2 * 1024 * 1024) return;
          chunks.push(value);
        }
      } finally {
        await reader.cancel().catch(() => {});
      }
      const image = await createImageBitmap(new Blob(chunks));
      try {
        const scale = Math.min(1, 256 / image.width, 384 / image.height);
        const canvas = new OffscreenCanvas(
          Math.max(1, Math.round(image.width * scale)), Math.max(1, Math.round(image.height * scale))
        );
        const context = canvas.getContext('2d', {alpha: false});
        context.fillStyle = '#ffffff';
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.drawImage(image, 0, 0, canvas.width, canvas.height);
        for (const quality of [0.85, 0.65]) {
          const thumbnail = await canvas.convertToBlob({type: 'image/jpeg', quality});
          if (thumbnail.size <= CHUNK) {
            const bytes = new Uint8Array(await thumbnail.arrayBuffer());
            return btoa(String.fromCharCode(...bytes));
          }
        }
      } finally {
        image.close();
      }
    } catch {
      // A cover blocked by Chrome or the image host is optional.
    }
  }

  async function sendImages(snapshot, info, onProgress, readImage, remoteOrigins = new Set(), readCover) {
    const cover = readCover ? readCover().catch(() => null).then(data => data || captureCover(snapshot)) :
      captureCover(snapshot);
    const native = chrome.runtime.connectNative(MT.HOST);
    let pending;
    let disconnected;
    const release = (error, reply) => {
      if (!pending) return;
      const {resolve, reject, timer} = pending;
      pending = null;
      clearTimeout(timer);
      if (error) reject(error);
      else resolve(reply);
    };
    native.onMessage.addListener(reply => release(reply?.ok ? null :
      new Error(reply?.error || MTLocale.t('MangaT từ chối dữ liệu ảnh.')), reply));
    native.onDisconnect.addListener(() => {
      const reason = chrome.runtime.lastError?.message;
      const message = reason ? MT.describe(new MT.MtError(MT.nativeCode(reason))).text : '';
      disconnected = new Error(message || MTLocale.t('Mất kết nối với MangaT khi gửi ảnh.'));
      release(disconnected);
    });
    function send(message) {
      if (disconnected) return Promise.reject(disconnected);
      return new Promise((resolve, reject) => {
        pending = {resolve, reject, timer: setTimeout(() => release(new Error(MTLocale.t('MangaT không trả lời kịp.'))), 30000)};
        try { native.postMessage(message); } catch (e) { release(e); }
      });
    }

    try {
      const capture = readImage ? {mode: 'rendered', source: snapshot.source,
        seriesSource: snapshot.seriesSource, batchCapture: snapshot.batchCapture,
        backgroundCapture: snapshot.backgroundCapture} : {id: snapshot.id};
      await send({
        ...capture, kind: 'browser-capture', count: snapshot.pages.length,
        captureId: snapshot.captureId,
        title: info?.title || snapshot.title, chapter: info?.chapter || snapshot.chapter,
        language: info?.lang || snapshot.lang, group: info?.group || snapshot.group
      });
      for (const [index, page] of snapshot.pages.entries()) {
        onProgress(index + 1, snapshot.pages.length);
        const useRemote = !readImage || page.url && remoteOrigins.has(new URL(page.url).origin);
        const siteOrigin = readImage && useRemote ? new URL(snapshot.source).origin : undefined;
        const {response, data} = await acquireImage(page, siteOrigin, readImage, useRemote,
          snapshot.archive || snapshot.guideRule).catch(error => {
          error.imagePage = page.number || page.page || index + 1;
          throw error;
        });
        if (response) {
          await sendRemoteImage(response, send);
        } else {
          const encodedChunk = CHUNK * 4 / 3;
          for (let offset = 0; offset < data.length; offset += encodedChunk) {
            await send({kind: 'chunk', data: data.slice(offset, offset + encodedChunk)});
          }
        }
        await send(readImage ? {kind: 'page', number: page.number} : {kind: 'page', number: page.page, url: page.url});
      }
      return await send({kind: 'finish', cover: await cover});
    } finally {
      native.disconnect();
    }
  }

  return {inspect, fromTabTitle, loadCatalog, requestImages, sendImages, captureCover};
})();
