'use strict';

const MTReader = (() => {
  function describe(url, title, {mangadexChapter = false} = {}) {
    try {
      const address = new URL(url);
      if (!['https:', 'http:'].includes(address.protocol) || address.username || address.password) return null;
      const cuu = /^(?:www\.)?(?:cuutruyen\.net|cuutruyent9sv7\.xyz)$/i.test(address.hostname);
      const cuuManga = cuu && address.protocol === 'https:' && !address.port ?
        address.pathname.match(/^\/mangas\/([1-9]\d{0,11})(?:\/chapters\/[1-9]\d{0,11})?\/?$/)?.[1] : '';
      const mangaPlusPath = address.origin === 'https://mangaplus.shueisha.co.jp' &&
        address.pathname.match(/^\/(titles|viewer)\/[1-9]\d{0,11}\/?$/)?.[1];
      const mangaPlus = mangaPlusPath ? (mangaPlusPath === 'titles' ? 'title' : 'chapter') : '';
      return {
        url: address.href, source: address.origin + address.pathname,
        name: cuu ? 'Cứu Truyện' : mangaPlus ? 'MANGA Plus' : address.hostname,
        title: typeof title === 'string' ? title.trim().slice(0, 400) : '',
        cuu, cuuManga, mangaPlus, mangadexChapter
      };
    } catch { return null; }
  }

  // Every call is confined to the requested reader tab. For a rendered canvas,
  // Chrome's normal origin checks still apply when it exports a PNG.
  async function readPage(target, requested, action) {
    if (location.href !== target.url) return null;
    const MAX_BYTES = 24 * 1024 * 1024;
    const tidy = value => (value || '').replace(/\s+/g, ' ').trim().slice(0, 400);
    const read = node => tidy(node?.textContent);
    const visible = node => node.getClientRects().length && getComputedStyle(node).visibility === 'visible';
    const og = key => document.querySelector('meta[property="og:' + key + '"]')?.content || '';
    const webReader = !target.cuu && !target.mangadexChapter;
    const reader = document.querySelector('#chapter-content, #reading-detail, .chapter-content, .reader-pages, [data-reader-pages]') ||
      (webReader && document.querySelector('.reading-content, #readerarea'));
    const chapterLabel = /(?:\b(?:chapter|chap|ch\.|chương|episode|ep\.)|第|ตอนที่)\s*#?\s*(\d+(?:[.,]\d+)?)/i;
    const chapterPath = /(?:^|[\/_-])(?:chapters?|chap|ch|chuong|episodes?|ep)(?:[\/_-]|$)/i;
    const urlPath = url => url.pathname.replace(/\/$/, '');
    const routePath = url => urlPath(url) + (url.hash.startsWith('#/') ? url.hash.slice(1).split('?')[0] : '');
    const urlKey = url => urlPath(url) + url.search + (url.hash.startsWith('#/') ? url.hash : '');
    const webURL = (value, base = location.href) => {
      if (!value?.trim()) return null;
      try {
        const url = new URL(value, base);
        return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url : null;
      } catch { return null; }
    };
    const current = new URL(location.href);
    const seriesPrefix = routePath(current).match(/^(.*[\/_-](?:chapters?|chap|ch|chuong|episodes?|ep)[\/_-])\d/i)?.[1];
    const cuuPath = location.pathname.match(/^\/mangas\/(\d+)(?:\/chapters\/(\d+))?\/?$/);
    const bookPath = target.cuu && cuuPath ? '/mangas/' + cuuPath[1] : '';
    const sameSiteLinks = (root, base) => [...root.querySelectorAll('a[href]')].flatMap(link => {
      const url = webURL(link.getAttribute('href'), base);
      return url?.origin === location.origin ? [{link, url}] : [];
    });
    const links = sameSiteLinks(document, document.baseURI);
    const book = bookPath && links.find(({link, url}) => urlPath(url) === bookPath && read(link))?.link;
    const heading = document.querySelector('main h1, article h1, h1');
    const docName = tidy(og('title') || document.title || target.title);
    const chapter = docName.match(chapterLabel)?.[1] || read(heading).match(chapterLabel)?.[1] ||
      [...document.querySelectorAll('button, [aria-label]')].filter(visible)
        .map(node => (node.getAttribute('aria-label') || read(node)).match(chapterLabel)?.[1])
        .find(Boolean) || '';
    const title = read(book) || (heading && !chapterLabel.test(read(heading)) ? read(heading) : '') ||
      docName.split(/\s+[|–—-]\s+/).find(part => !chapterLabel.test(part) &&
        !/^(?:cứu truyện|cuutruyen|\d+)$/i.test(part)) || docName;
    const chapterPage = target.cuu && cuuPath ? !!cuuPath[2] : !!(chapterPath.test(routePath(current)) || chapter || reader);
    const chapterList = (entries, includeCurrent, limit) => {
      const listed = new Map();
      for (const {link, url} of entries) {
        const path = routePath(url);
        if (bookPath && !path.startsWith(bookPath + '/chapters/')) continue;
        if (seriesPrefix && !path.startsWith(seriesPrefix)) continue;
        const key = urlKey(url);
        if (!includeCurrent && key === urlKey(current)) continue;
        const label = tidy(read(link) || link.getAttribute('aria-label') || link.getAttribute('title'));
        const number = label.match(chapterLabel)?.[1] ||
          path.match(/(?:^|[\/_-])(?:chapters?|chap|ch|chuong|episodes?|ep)[\/_-](\d+(?:[.,]\d+)?)(?=\D|$)/i)?.[1];
        const availability = [label, link.getAttribute('aria-label'), link.title].join(' ');
        if ((!chapterPath.test(path) && !number) || /\b(?:coming soon|soon|upcoming)\b/i.test(availability)) continue;
        const text = label.replace(/(?:^|\s)(?:chevron|arrow)\s+(?:left|right)(?:\s+icon)?(?=\s|$)/gi, ' ').trim();
        const previous = /\bprev\b/i.test(link.rel) || /^(?:←\s*)?(?:prev(?:ious)?(?: chapter)?|chương trước|(?:chevron|arrow) left(?: icon)?)$/i.test(label);
        const next = /\bnext\b/i.test(link.rel) || /^(?:next(?: chapter)?|chương sau|(?:chevron|arrow) right(?: icon)?)(?:\s*→)?$/i.test(label);
        const navigation = previous || next;
        if ((!text && !number && !navigation) || (includeCurrent && navigation)) continue;
        const old = listed.get(key);
        if ((!old && listed.size < limit) || (old?.navigation && !navigation)) {
          if (!url.hash.startsWith('#/')) url.hash = '';
          listed.set(key, {url: url.href, text: previous ? 'Chương trước' : next ? 'Chương sau' : text || 'Chương ' + number,
            number: number || '', navigation, current: key === urlKey(current)});
        }
      }
      return [...listed.values()];
    };
    const catalog = webReader && chapterPage && links.find(({link, url}) =>
      urlKey(url) !== urlKey(current) && !chapterPath.test(routePath(url)) &&
      /^(?:(?:see|view|show)\s+)?(?:all\s+chapters|chapter\s+list|danh sách chương|tất cả chương)(?:\s*[›»→↗▾])?$/i
        .test(tidy(link.getAttribute('aria-label') || read(link))));
    const catalogUrl = bookPath && cuuPath[2] ? location.origin + bookPath : catalog?.url?.href || '';
    if (action === 'catalog') {
      if (!catalogUrl || target.catalogUrl !== catalogUrl) return null;
      const address = new URL(catalogUrl);
      const response = await fetch(address, {credentials: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(8000)});
      if (!response.ok) return {status: response.status};
      if (!response.body || !/^text\/html\b/i.test(response.headers.get('content-type') || '')) return null;
      const stream = response.body.getReader();
      const decoder = new TextDecoder();
      let html = '', size = 0;
      try {
        for (;;) {
          const {value, done} = await stream.read();
          if (done) break;
          size += value.length;
          if (size > 4 * 1024 * 1024) return null;
          html += decoder.decode(value, {stream: true});
        }
        html += decoder.decode();
      } finally {
        await stream.cancel().catch(() => {});
      }
      // Keep the fetched markup inert. Only its chapter anchors are used.
      const parsed = new DOMParser().parseFromString('<template>' + html + '</template>', 'text/html');
      const root = parsed.querySelector('template')?.content;
      if (!root) return null;
      const section = address.hash && !address.hash.startsWith('#/') && root.getElementById(address.hash.slice(1));
      let entries = section ? sameSiteLinks(section, address.href) : [];
      if (!entries.some(({url}) => urlKey(url) === urlKey(current))) entries = sameSiteLinks(root, address.href);
      if (chapterPage && !entries.some(({url}) => urlKey(url) === urlKey(current))) return null;
      return {chapters: chapterList(entries, true, 3000)};
    }
    const candidateRoot = reader?.querySelector('img, canvas') ? reader :
      (target.cuu || target.mangadexChapter ? document : document.querySelector('main, article') || document);
    const pageLabel = webReader ? /(?:^|\|\s*)(?:page|trang|image)\s*#?\s*(\d+)(?:\s*(?:of|\/)\s*\d+)?$/i :
      /^(?:page|trang)\s*#?\s*(\d+)(?:\s*(?:of|\/)\s*\d+)?$/i;
    const pageNumber = node => {
      const label = node.getAttribute('alt') || node.getAttribute('aria-label') || '';
      const position = node.dataset.page || node.closest('[data-page]')?.dataset.page ||
        label.match(pageLabel)?.[1];
      return /^[1-9]\d{0,2}$/.test(position) ? Number(position) : null;
    };
    const srcsetURL = list => (list || '').match(/\S+(?:\s+\d+(?:\.\d+)?[wx])?/g)?.map(item => item.replace(/,$/, '').split(/\s+/))
      .sort((a, b) => (parseFloat(b[1]) || 1) - (parseFloat(a[1]) || 1))
      .map(([url]) => url)[0];
    const imageURL = node => {
      if (node.tagName !== 'IMG') return '';
      const lazy = ['data-src', 'data-lazy-src', 'data-original', 'data-original-src', 'data-url']
        .map(attr => node.getAttribute(attr));
      return [...lazy, srcsetURL(node.dataset.srcset || node.dataset.lazySrcset), node.currentSrc,
        srcsetURL(node.getAttribute('srcset')), node.getAttribute('src')]
        .map(src => webURL(src, document.baseURI))
        .find(url => url && !/(?:^|\/)(?:placeholder|spacer|blank|transparent|loading|spinner|pixel)(?:[._-]|$)/i.test(url.pathname))?.href || '';
    };
    const pageNodes = () => [...candidateRoot.querySelectorAll('img, canvas')].filter(node => {
      if (!visible(node) || node.closest('header, nav, footer, aside, [hidden], [aria-hidden="true"]')) return false;
      if (node.tagName === 'CANVAS') return node.width >= 240 && node.height >= 240;
      if (node.complete && node.naturalWidth >= 240 && node.naturalHeight >= 240) return true;
      if (!webReader) return false;
      const numbered = pageNumber(node);
      const branded = node.matches('.chapter-img, .wp-manga-chapter-img, .page-image');
      const width = parseInt(node.getAttribute('width'), 10) || node.getBoundingClientRect().width;
      return !!imageURL(node) && !!(numbered || branded || (candidateRoot === reader && width >= 240));
    });
    let scanLimited = false;
    if ((action === 'scan' || action === 'batch-scan') && webReader && chapterPage) {
      const area = document.scrollingElement || document.documentElement;
      const original = {left: scrollX, top: scrollY, behavior: 'instant'};
      const deadline = performance.now() + (action === 'batch-scan' ? 75000 : 12000);
      let stable = 0;
      try {
        window.scrollTo({top: 0, behavior: 'instant'});
        while (location.href === target.url && performance.now() < deadline && stable < 2) {
          const height = area.scrollHeight;
          const bottom = scrollY + innerHeight >= height - 2;
          window.scrollBy({top: Math.max(1, Math.round(innerHeight * .85)), behavior: 'instant'});
          await new Promise(resolve => setTimeout(resolve, bottom ? 450 : 100));
          stable = bottom && height === area.scrollHeight ? stable + 1 : 0;
        }
        scanLimited = stable < 2;
      } finally {
        if (location.href === target.url) window.scrollTo(original);
      }
      if (location.href !== target.url) return null;
    }
    let candidates = chapterPage ? pageNodes() : [];
    if (target.cuu && candidates.some(node => node.tagName === 'CANVAS')) {
      candidates = candidates.filter(node => node.tagName === 'CANVAS');
    }
    if (target.mangadexChapter) {
      const visibleArea = ({left, top, right, bottom}) =>
        Math.max(0, Math.min(right, innerWidth) - Math.max(left, 0)) *
        Math.max(0, Math.min(bottom, innerHeight) - Math.max(top, 0));
      const wide = candidates.map(node => ({node, rect: node.getBoundingClientRect()}))
        .filter(({rect}) => rect.width >= Math.min(320, innerWidth * .4));
      const numbered = wide.filter(({node}) => pageNumber(node));
      if (numbered.length) {
        candidates = numbered.map(({node}) => node);
      } else {
        const main = wide.reduce((best, page) => {
          const area = visibleArea(page.rect);
          return area > (best?.area || 0) ? {...page, area} : best;
        }, null);
        // Unlabelled art must be in the visible reading column, not a sidebar.
        candidates = main ? wide.filter(({rect}) => {
          const overlap = Math.min(rect.right, main.rect.right) - Math.max(rect.left, main.rect.left);
          return overlap >= Math.max(rect.width, main.rect.width) * .85;
        }).map(({node}) => node) : [];
      }
    }

    const seen = new Set();
    const pages = candidates.flatMap((node, index) => {
      const number = pageNumber(node);
      const url = webReader ? imageURL(node) : '';
      const artwork = url || (node.tagName === 'IMG' ? node.currentSrc || node.src : '');
      const key = url ? JSON.stringify([number, url]) : [node.tagName, node.naturalWidth || node.width,
        node.naturalHeight || node.height, number, artwork].join('|');
      const identity = artwork && (webReader && number ? key : artwork);
      if (identity && seen.has(identity)) return [];
      if (identity) seen.add(identity);
      return [{index, key, number, ...(url && {url})}];
    });
    if (pages.every(page => page.number) && new Set(pages.map(page => page.number)).size === pages.length) {
      pages.sort((a, b) => a.number - b.number);
    }
    if (requested) {
      const detected = pages.find(page => page.key === requested.key && (page.url || page.index === requested.index));
      if (!detected) return {error: 'Ảnh trong tab đã thay đổi. Hãy mở lại popup.'};
      const node = candidates[detected.index];
      const canvas = node.tagName === 'CANVAS' ? node : document.createElement('canvas');
      let blob;
      try {
        if (detected.url && (!node.complete || detected.url !== (node.currentSrc || node.src) ||
            node.naturalWidth < 240 || node.naturalHeight < 240)) throw new Error('Image pending');
        if ((node.naturalWidth || node.width) * (node.naturalHeight || node.height) > 32_000_000) {
          return {error: 'Ảnh vượt giới hạn kích thước.'};
        }
        if (node !== canvas) {
          canvas.width = node.naturalWidth;
          canvas.height = node.naturalHeight;
          canvas.getContext('2d').drawImage(node, 0, 0);
        }
        blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
      } catch {
        if (node === canvas) return {error: 'Trang đọc không cho xuất ảnh đã hiển thị.'};
        const address = webURL(detected.url || node.currentSrc || node.src);
        if (!address) {
          return {error: 'Trang đọc không cho xuất ảnh đã hiển thị.'};
        }
        try {
          const response = await fetch(address.href, {
            credentials: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(20000)
          });
          if (address.origin === location.origin && [401, 403].includes(response.status)) {
            return {error: 'Trang chưa cấp quyền đọc ảnh. Kiểm tra đăng nhập và quyền đọc chương trong tab.'};
          }
          if (!response.ok || !response.body) return {error: 'Máy chủ ảnh trả HTTP ' + response.status + '.'};
          const stream = response.body.getReader();
          const chunks = [];
          let total = 0;
          try {
            for (;;) {
              const item = await stream.read();
              if (item.done) break;
              total += item.value.length;
              if (total > MAX_BYTES) return {error: 'Ảnh vượt giới hạn 24 MiB.'};
              chunks.push(item.value);
            }
          } finally {
            await stream.cancel().catch(() => {});
          }
          blob = new Blob(chunks);
        } catch {
          return {error: 'Trình duyệt không đọc được ảnh này từ trang.'};
        }
      }
      if (!blob?.size || blob.size > MAX_BYTES) return {error: 'Không đọc được ảnh hoặc ảnh vượt 24 MiB.'};
      const data = await new Promise((resolve, reject) => {
        const file = new FileReader();
        file.onload = () => resolve(String(file.result).split(',')[1]);
        file.onerror = reject;
        file.readAsDataURL(blob);
      });
      return {data};
    }

    const chapters = chapterList(links, false, webReader ? 3000 : 100);
    const numberedPages = pages.length > 0 && pages.every(page => page.number);
    const pageGaps = numberedPages && !pages.every((page, index) => page.number === index + 1);
    return {title, chapter, chapterPage, cover: og('image'), chapters, catalogUrl, scanLimited, pageGaps,
      pages: pages.length <= 100 ? pages : [], overLimit: pages.length > 100};
  }

  async function inspect(tabId, target, image, action) {
    if (target.mangaPlus) return MTMangaPlus.inspect(tabId, target, image ? 'image' : action, image);
    const [execution] = await chrome.scripting.executeScript({target: {tabId}, func: readPage,
      args: [target, image || null, action || null]});
    return execution?.result;
  }

  async function readCuuCatalog({source, cuuManga}) {
    if (location.origin + location.pathname !== source) return null;
    const response = await fetch('/api/v2/mangas/' + cuuManga + '/chapters', {
      credentials: 'omit', redirect: 'error', signal: AbortSignal.timeout(8000)
    });
    if (!response.ok) return {status: response.status};
    const {data} = await response.json();
    if (!Array.isArray(data) || data.length > 3000) return null;
    return {chapters: data.map(row => ({id: row?.id, order: row?.order,
      number: typeof row?.number === 'string' ? row.number.trim().slice(0, 40) : '',
      name: typeof row?.name === 'string' ? row.name.replace(/\s+/g, ' ').trim().slice(0, 180) : ''
    }))};
  }

  async function loadCatalog(tabId, target) {
    if (target.mangaPlus) {
      const result = await MTMangaPlus.inspect(tabId, target, 'catalog');
      if (result?.chapters.length) return result.chapters;
      throw new Error('Không đọc được menu chương của MANGA Plus.');
    }
    if (!target.cuuManga) {
      const result = await inspect(tabId, target, null, 'catalog');
      if (result?.chapters?.length) return result.chapters;
      throw new Error(result?.status ? 'HTTP ' + result.status : 'Không đọc được danh sách chương.');
    }
    const [execution] = await chrome.scripting.executeScript({target: {tabId}, func: readCuuCatalog,
      args: [{source: target.source, cuuManga: target.cuuManga}]});
    const result = execution?.result;
    if (!result?.chapters) throw new Error(result?.status ? 'HTTP ' + result.status : 'Không đọc được danh sách từ Cứu Truyện.');
    const root = new URL('/mangas/' + target.cuuManga + '/chapters/', target.source).href;
    const seen = new Set();
    return result.chapters.sort((a, b) => (Number.isFinite(b.order) ? b.order : -1) -
      (Number.isFinite(a.order) ? a.order : -1)).flatMap(row => {
      if (!Number.isSafeInteger(row.id) || row.id < 1 || seen.has(row.id)) return [];
      seen.add(row.id);
      const title = row.number ? 'Chương ' + row.number : '';
      return [{url: root + row.id, number: row.number,
        text: [title, row.name].filter(Boolean).join(' · ') || 'Chương #' + row.id}];
    });
  }

  function chapterRange(snapshot, chapters, includeCurrent) {
    if (!snapshot?.url) return [];
    if (snapshot.mangaPlus) {
      const landing = snapshot.catalogUrl || snapshot.url;
      const rows = chapters.filter(row => /^#\d+(?:[.,]\d+)?[A-Za-z]?$/.test(row.action || ''))
        .map(row => ({...row, url: landing, number: row.action.slice(1).replace(/^0+(?=\d)/, '')}))
      return rows.sort((a, b) => a.number.localeCompare(b.number, 'en', {numeric: true}));
    }
    const origin = new URL(snapshot.url).origin;
    const entries = new Map();
    for (const row of chapters) {
      const target = describe(row.url);
      if (!target || row.navigation || new URL(target.url).origin !== origin) continue;
      const address = new URL(target.url);
      if (!address.hash.startsWith('#/')) address.hash = '';
      if (!entries.has(address.href)) entries.set(address.href, {...row, url: address.href});
    }
    if (includeCurrent && snapshot.chapterPage && snapshot.chapter) {
      const address = new URL(snapshot.url);
      if (!address.hash.startsWith('#/')) address.hash = '';
      if (!entries.has(address.href)) entries.set(address.href, {
        url: address.href, number: snapshot.chapter, text: 'Chương ' + snapshot.chapter, current: true
      });
    }
    const rows = [...entries.values()];
    const number = row => /^\d+(?:[.,]\d+)?$/.test(row.number || '') ? Number(row.number.replace(',', '.')) : null;
    if (rows.every(row => number(row) !== null)) return rows.sort((a, b) => number(a) - number(b));
    const numbered = rows.map(number).filter(n => n !== null);
    if (numbered[0] > numbered.at(-1)) rows.reverse();
    return rows;
  }

  const hostPattern = url => {
    const {protocol, hostname} = new URL(url);
    return protocol + '//' + hostname + '/*';
  };

  return {describe, inspect, loadCatalog, chapterRange, hostPattern};
})();
