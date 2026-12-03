'use strict';

const MTReader = (() => {
  function describe(url, title, {mangadexChapter = false} = {}) {
    try {
      const address = new URL(url);
      if (!['https:', 'http:'].includes(address.protocol) || address.username || address.password) return null;
      const cuu = /^(?:www\.)?(?:cuutruyen\.net|cuutruyent9sv7\.xyz)$/i.test(address.hostname);
      const cuuManga = cuu && address.protocol === 'https:' && !address.port ?
        address.pathname.match(/^\/mangas\/([1-9]\d{0,11})(?:\/chapters\/[1-9]\d{0,11})?\/?$/)?.[1] : '';
      return {
        url: address.href, source: address.origin + address.pathname,
        name: cuu ? 'Cứu Truyện' : address.hostname,
        title: typeof title === 'string' ? title.trim().slice(0, 400) : '',
        cuu, cuuManga, mangadexChapter
      };
    } catch { return null; }
  }

  // Every call is confined to the active reader tab. For a rendered canvas,
  // Chrome's normal origin checks still apply when it exports a PNG.
  async function readPage(target, requested) {
    if (location.href !== target.url) return null;
    const MAX_BYTES = 24 * 1024 * 1024;
    const tidy = value => (value || '').replace(/\s+/g, ' ').trim().slice(0, 400);
    const read = node => tidy(node?.textContent);
    const visible = node => node.getClientRects().length && getComputedStyle(node).visibility === 'visible';
    const og = key => document.querySelector('meta[property="og:' + key + '"]')?.content || '';
    const reader = document.querySelector('#chapter-content, #reading-detail, .chapter-content, .reader-pages, [data-reader-pages]');
    const chapterLabel = /\b(?:chapter|chap|chương)\s*#?\s*(\d+(?:[.,]\d+)?)/i;
    const chapterPath = /(?:^|[\/_-])(?:chapters?|chap|chuong)(?:[\/_-]|$)/i;
    const cuuPath = location.pathname.match(/^\/mangas\/(\d+)(?:\/chapters\/(\d+))?\/?$/);
    const bookPath = target.cuu && cuuPath ? '/mangas/' + cuuPath[1] : '';
    const links = [...document.querySelectorAll('a[href]')].filter(a => a.origin === location.origin);
    const book = bookPath && links.find(a => a.pathname.replace(/\/$/, '') === bookPath && read(a));
    const heading = document.querySelector('main h1, article h1, h1');
    const docName = tidy(og('title') || document.title || target.title);
    const chapter = docName.match(chapterLabel)?.[1] || read(heading).match(chapterLabel)?.[1] ||
      [...document.querySelectorAll('button, [aria-label]')].filter(visible)
        .map(node => (node.getAttribute('aria-label') || read(node)).match(chapterLabel)?.[1])
        .find(Boolean) || '';
    const title = read(book) || (heading && !chapterLabel.test(read(heading)) ? read(heading) : '') ||
      docName.split(/\s+[|–—-]\s+/).find(part => !chapterLabel.test(part) &&
        !/^(?:cứu truyện|cuutruyen|\d+)$/i.test(part)) || docName;
    const chapterPage = target.cuu && cuuPath ? !!cuuPath[2] : !!(chapterPath.test(location.pathname) || chapter || reader);
    const candidateRoot = reader?.querySelector('img, canvas') ? reader :
      (target.cuu || target.mangadexChapter ? document : document.querySelector('main, article') || document);
    const pageNumber = node => {
      const position = node.dataset.page || node.closest('[data-page]')?.dataset.page ||
        (node.getAttribute('alt') || node.getAttribute('aria-label') || '')
          .match(/^(?:page|trang)\s*#?\s*(\d+)(?:\s*(?:of|\/)\s*\d+)?$/i)?.[1];
      return /^[1-9]\d{0,2}$/.test(position) ? Number(position) : null;
    };
    let candidates = chapterPage ? [...candidateRoot.querySelectorAll('img, canvas')].filter(node => {
      if (!visible(node) || node.closest('header, nav, footer, aside, [hidden], [aria-hidden="true"]')) return false;
      if (node.tagName === 'CANVAS') return node.width >= 240 && node.height >= 240;
      return node.complete && node.naturalWidth >= 240 && node.naturalHeight >= 240;
    }) : [];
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
      const artwork = node.tagName === 'CANVAS' ? '' : node.currentSrc || node.src;
      if (artwork && seen.has(artwork)) return [];
      if (artwork) seen.add(artwork);
      const number = pageNumber(node);
      const key = [node.tagName, node.naturalWidth || node.width, node.naturalHeight || node.height,
        number, artwork].join('|');
      return [{index, key, number}];
    });
    if (pages.every(page => page.number) && new Set(pages.map(page => page.number)).size === pages.length) {
      pages.sort((a, b) => a.number - b.number);
    }
    if (requested) {
      const detected = pages.find(page => page.index === requested.index && page.key === requested.key);
      if (!detected) return {error: 'Ảnh trong tab đã thay đổi. Hãy mở lại popup.'};
      const node = candidates[detected.index];
      const canvas = node.tagName === 'CANVAS' ? node : document.createElement('canvas');
      let blob;
      try {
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
        const imageURL = new URL(node.currentSrc || node.src);
        if (!['https:', 'http:'].includes(imageURL.protocol) || imageURL.username || imageURL.password) {
          return {error: 'Trang đọc không cho xuất ảnh đã hiển thị.'};
        }
        try {
          const response = await fetch(imageURL.href, {
            credentials: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(20000)
          });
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

    const chapters = [];
    const listed = new Set();
    for (const link of links) {
      if (chapters.length === 100) break;
      const path = link.pathname.replace(/\/$/, '');
      if (!chapterPath.test(path) || (bookPath && !path.startsWith(bookPath + '/chapters/'))) continue;
      if (listed.has(path) || path === location.pathname.replace(/\/$/, '')) continue;
      const label = tidy(link.getAttribute('aria-label') || link.getAttribute('title') || read(link));
      const text = label.replace(/(?:^|\s)(?:chevron|arrow)\s+(?:left|right)(?:\s+icon)?(?=\s|$)/gi, ' ').trim();
      const previous = /\bprev\b/i.test(link.rel) || /^(?:chương trước|previous chapter|(?:chevron|arrow) left(?: icon)?)$/i.test(label);
      const next = /\bnext\b/i.test(link.rel) || /^(?:chương sau|next chapter|(?:chevron|arrow) right(?: icon)?)$/i.test(label);
      if (!text && !previous && !next) continue;
      listed.add(path);
      chapters.push({url: link.href, text: previous ? 'Chương trước' : next ? 'Chương sau' : text, navigation: previous || next});
    }
    const catalogUrl = bookPath && cuuPath[2] ? location.origin + bookPath : '';
    return {title, chapter, cover: og('image'), chapters, catalogUrl,
      pages: pages.length <= 100 ? pages : [], overLimit: pages.length > 100};
  }

  async function inspect(tabId, target, image) {
    const [execution] = await chrome.scripting.executeScript({target: {tabId}, func: readPage,
      args: [target, image || null]});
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
      return [{url: root + row.id, text: [title, row.name].filter(Boolean).join(' · ') || 'Chương #' + row.id}];
    });
  }

  return {describe, inspect, loadCatalog};
})();
