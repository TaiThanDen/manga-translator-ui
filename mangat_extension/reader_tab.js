'use strict';

const MTReader = (() => {
  // Recognize a nested numbered route on any host. The catalog still has to
  // list the open release before this candidate can identify the work.
  function numberedRoute(path) {
    const match = path.match(new RegExp(numberedRoutePattern, 'i'));
    if (!match) return null;
    return {series: match[1], release: match[2] || '', number: match[3].replace(/[,-]/, '.').toLowerCase()};
  }

  const numberedRoutePattern = String.raw`^(/[^/]+(?:/[^/]+)*?)/(?:([0-9]+)-)?(?:chapter|chap|chuong|episode)-([0-9]+(?:[.,-][0-9]+)?[a-z]?)/?$`;
  const manhwaBuddyOrigin = 'https://manhwabuddy.com';
  const manhwaBuddyImageOrigin = 'https://img03.manhwabuddy.com';

  const archives = {
    'https://www.meekcomic.com': ['comicpress', '/archives/', 'The Meek', '#comic img', '/comics/', '^/comic/[^/?]+/$'],
    'https://www.marecomic.com': ['comicpress', '/archive/', 'Mare Internum', '#comic img', '/comics/', '^/comic/[^/?]+/$'],
    'https://rice-boy.com': ['rice', '/rb/', 'Rice Boy', 'img[alt^="Page "][src]', '/rb/', '^/rb/index[.]php[?]c=[0-9]{3}$'],
    'https://twokinds.keenspot.com': ['twokinds', '/archive/', 'Twokinds', 'article.comic img[alt="Comic Page"]',
      '/comics/', '^/comic/[^/?]+/$', 'https://cdn.twokinds.keenspot.com'],
    'https://www.twindragonscomic.com': ['twindragons', '/archive/', 'Twin Dragons', '#comic img',
      '/wp-content/uploads/', '^/chapter/[^/?]+/$'],
    'https://www.namesakecomic.com': ['namesake', '/comic/archive', 'Namesake', 'img#cc-comic', '/comics/', '^/comic/[^/?]+$'],
    'https://paperheroes.nekoweb.org': ['paper', '/archive/', 'WebComic', 'main img[src^="/img/comics/"]', '/img/comics/', '^/comic/[0-9]+/$']
  };

  function archiveFor(address) {
    const settings = archives[address.origin];
    if (!settings) return null;
    const [kind, path, title, image, assetPath, pagePath, assetOrigin = address.origin] = settings;
    if (address.pathname + address.search !== path && !new RegExp(pagePath).test(address.pathname + address.search)) return null;
    return {kind, path, title, image, assetPath, pagePath, assetOrigin};
  }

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
      const globalComix = address.origin === 'https://globalcomix.com';
      const release = globalComix && address.pathname.match(/^\/c\/([a-z0-9-]+)\/r\/([a-f0-9-]{36})\/?$/i);
      const viewer = globalComix && address.pathname.match(/^\/read\/([a-f0-9-]{36})\/([1-9]\d*)(?:\/)?$/i);
      const gunner = address.origin === 'https://www.gunnerkrigg.com';
      const gunnerPage = gunner && address.pathname === '/' && /^\?p=[1-9]\d{0,5}$/.test(address.search) ?
        Number(address.search.slice(3)) : 0;
      const archive = archiveFor(address);
      const route = archive ? null : numberedRoute(address.pathname);
      const seriesSource = route ? new URL(route.series, address.origin).href : '';
      const manhwaBuddy = address.origin === manhwaBuddyOrigin && /^\/manhwa\/[^/]+$/.test(route?.series || '');
      return {
        url: address.href, source: address.origin + address.pathname + (gunnerPage || archive?.kind === 'rice' ? address.search : ''),
        name: cuu ? 'Cứu Truyện' : mangaPlus ? 'MANGA Plus' : address.hostname,
        title: typeof title === 'string' ? title.trim().slice(0, 400) : '',
        cuu, cuuManga, archive, globalComix, release: release?.[2], viewer: viewer?.[1], gunner, gunnerPage, mangaPlus, mangadexChapter, route, seriesSource, manhwaBuddy
      };
    } catch { return null; }
  }

  // This function runs in Chrome's isolated world. Node references and URLs stay in the tab.
  function readerEvidence(url, roles, token, selection) {
    if (location.href !== url) return null;
    if (selection) {
      const evidence = globalThis.mangaTEvidence;
      if (evidence?.token !== token) return null;
      const get = (id, kind) => {
        const row = Number.isInteger(id) && evidence.rows[id];
        return row?.kind === kind && row.node.isConnected ? row : null;
      };
      const result = {};
      const title = get(selection.title, 'title');
      const cover = get(selection.cover, 'image');
      const reader = get(selection.reader, 'reader');
      const catalog = get(selection.catalog, 'link');
      if (title) result.title = title.value;
      if (cover) result.cover = cover.value;
      if (catalog) result.catalogUrl = catalog.value;
      if (reader) {
        globalThis.mangaTReaderRoot = {url, token, node: reader.node};
        result.readerToken = token;
        result.chapterPage = true;
      }
      const chapters = (Array.isArray(selection.chapters) ? selection.chapters : [])
        .map(id => get(id, 'link')).filter(Boolean)
        .map(row => ({url: row.value, text: row.text, number: row.text.match(/(?:chapter|chap|ch\.|chương|episode|installment|part|第)\s*#?\s*(\d+(?:[.,]\d+)?)/i)?.[1] ||
          row.text.match(/^#?(\d+(?:[.,]\d+)?)$/)?.[1] || ''}));
      if (chapters.length) result.chapters = chapters;
      return result;
    }
    const rows = [];
    const clean = value => String(value || '').replace(/(?:https?:\/\/|www\.)\S+|\S+@\S+|[A-Za-z0-9_-]{32,}/gi, '')
      .replace(/\s+/g, ' ').trim().slice(0, 100);
    const address = value => {
      try {
        const parsed = value && new URL(value, document.baseURI);
        if (['http:', 'https:'].includes(parsed?.protocol) && !parsed.username && !parsed.password) return parsed;
      } catch { /* Invalid page attribute. */ }
      return null;
    };
    const add = (kind, node, label, value, text) => {
      if (rows.length < 300) rows.push({id: rows.length, kind, node, label: clean(label), value, text});
    };
    { // Headings also give the model work context for cover and chapter selection.
      for (const node of [...document.querySelectorAll('h1,h2,[itemprop="name"],title')].slice(0, 18)) {
        const name = clean(node.textContent);
        if (name) add('title', node, node.tagName + ' ' + name, name);
      }
    }
    const images = [...document.querySelectorAll('img,canvas')].filter(node =>
      !node.closest('header,nav,footer,aside,[hidden]')).slice(0, 450);
    if (roles.includes('reader')) {
      const groups = new Map();
      for (const image of images) {
        let node = image.parentElement;
        for (let depth = 0; node && node !== document.body && depth < 6; depth++, node = node.parentElement) {
          groups.set(node, (groups.get(node) || 0) + 1);
        }
      }
      for (const [node, count] of [...groups].sort((a, b) => b[1] - a[1]).slice(0, 32)) {
        const image = node.querySelector('img,canvas');
        add('reader', node, count + ' images in ' + node.tagName + ' ' + clean(node.className) +
          ' first ' + clean(image?.alt) + ' ' + (image?.clientWidth || 0) + 'x' + (image?.clientHeight || 0));
      }
    }
    if (roles.includes('cover')) {
      for (const node of images.slice(0, 40)) {
        const src = address(node.dataset.src || node.dataset.original || node.currentSrc || node.getAttribute('src'));
        if (src) add('image', node, [node.alt, node.parentElement?.className,
          node.naturalWidth + 'x' + node.naturalHeight].map(clean).join(' '), src.href);
      }
    }
    if (roles.includes('chapters') || roles.includes('catalog')) {
      const seen = new Set();
      for (const node of document.querySelectorAll('a[href]')) {
        const link = address(node.href);
        const text = clean(node.textContent || node.title || node.getAttribute('aria-label'));
        if (link?.origin !== location.origin || link.href === url || seen.has(link.href) || !text) continue;
        seen.add(link.href);
        add('link', node, text + ' ' + clean(node.parentElement?.className), link.href, text);
        if (rows.length >= 300) break;
      }
    }
    const key = crypto.randomUUID();
    globalThis.mangaTEvidence = {token: key, rows};
    // Keep a single native message within its 64 KiB frame even for multibyte text.
    const candidates = rows.map(({id, kind, label}) => ({id, kind, label}));
    while (new TextEncoder().encode(JSON.stringify(candidates)).length > 63000) candidates.pop();
    return {token: key, candidates};
  }

  async function assist(tabId, target, roles) {
    if (!roles.length || target.mangaPlus || target.mangadexChapter) return {};
    const run = async (token, selection) => (await chrome.scripting.executeScript({
      target: {tabId}, func: readerEvidence, args: [target.url, roles, token, selection]
    }))[0]?.result;
    const evidence = await run(null, null);
    if (!evidence?.candidates.length) return {};
    const reply = await MT.sendNative({kind: 'reader-ai', roles, candidates: evidence.candidates});
    return await run(evidence.token, reply.selection || {}) || {};
  }

  // Every call is confined to the requested reader tab. For a rendered canvas,
  // Chrome's normal origin checks still apply when it exports a PNG.
  async function readPage(target, requested, action, labels, routePattern) {
    const onChapter = () => location.href === target.url || !!target.viewer &&
      location.origin === 'https://globalcomix.com' &&
      location.pathname.split('/')[2] === target.viewer && /^\/read\/[^/]+\/\d+\/?$/.test(location.pathname);
    if (!onChapter()) return null;
    const MAX_BYTES = 24 * 1024 * 1024;
    const tidy = value => (value || '').replace(/\s+/g, ' ').trim().slice(0, 400);
    const read = node => tidy(node?.textContent);
    const visible = node => node.getClientRects().length && getComputedStyle(node).visibility === 'visible';
    const og = key => document.querySelector('meta[property="og:' + key + '"]')?.content || '';
    const webReader = !target.cuu && !target.mangadexChapter;
    const selected = globalThis.mangaTReaderRoot;
    const assisted = target.readerToken && selected?.token === target.readerToken &&
      selected.url === target.url && selected.node.isConnected && selected.node;
    if (target.readerToken && !assisted) return null;
    const reader = assisted || (target.archive && document.querySelector(target.archive.image)?.parentElement) || document.querySelector('#chapter-content, #reading-detail, .chapter-content, .reader-pages, [data-reader-pages], main[class*="long-strip" i]') ||
      (webReader ? document.querySelector('.reading-content, #readerarea') : null);
    const chapterLabel = /(?:\b(?:chapter|chap|ch\.|chương|episode|ep\.)|第|ตอนที่)\s*#?\s*(\d+(?:[.,]\d+)?[a-z]?)/i;
    const chapterPath = /(?:^|[\/_-])(?:chapters?|chap|ch|chuong|episodes?|ep)(?:[\/_-]|$)/i;
    const numberedPath = new RegExp(routePattern, 'i');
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
    const observedChapter = (docName.match(chapterLabel)?.[1] || read(heading).match(chapterLabel)?.[1] || '')
      .replace(',', '.').toLowerCase();
    const chapter = target.route?.number || observedChapter ||
      [...document.querySelectorAll('button, [aria-label]')].filter(visible)
        .map(node => (node.getAttribute('aria-label') || read(node)).match(chapterLabel)?.[1])
        .find(Boolean) || '';
    const title = read(book) || (heading && !chapterLabel.test(read(heading)) ? read(heading) : '') ||
      docName.split(/\s+[|·–—-]\s+/).find(part => !chapterLabel.test(part) &&
        !/^(?:cứu truyện|cuutruyen|\d+)$/i.test(part)) || docName;
    const globalSeries = target.globalComix && /^\/c\/[^/]+\/?$/.test(current.pathname);
    const chapterPage = globalSeries ? false : target.viewer || target.archive && current.pathname !== target.archive.path ? true : target.cuu && cuuPath ? !!cuuPath[2] : !!(chapterPath.test(routePath(current)) || chapter || reader);
    const pepperSeries = location.hostname === 'www.peppercarrot.com' &&
      /^\/[a-z-]+\/webcomics\/[a-z0-9_-]+\.html$/i.test(current.pathname);
    const seriesPage = pepperSeries || globalSeries || target.gunner && location.pathname === '/archives/' || !chapterPage && (links.some(({url}) => url.pathname.match(numberedPath)?.[1] === urlPath(current)) ||
      /^(?:book|comicseries)$/i.test(og('type')) || !!document.querySelector('[data-chapter-list]'));
    const chapterList = (entries, includeCurrent, limit, seriesPath = target.route?.series) => {
      const listed = new Map();
      for (const {link, url} of entries) {
        const path = routePath(url);
        if (bookPath && !path.startsWith(bookPath + '/chapters/')) continue;
        const route = url.pathname.match(numberedPath);
        if (seriesPath && route?.[1] !== seriesPath) continue;
        if (!seriesPath && seriesPrefix && !path.startsWith(seriesPrefix)) continue;
        const key = urlKey(url);
        if (!includeCurrent && key === urlKey(current)) continue;
        const label = tidy(read(link) || link.getAttribute('aria-label') || link.getAttribute('title'));
        const globalRelease = globalSeries && path.startsWith(urlPath(current) + '/r/') &&
          /^\/c\/[^/]+\/r\/[a-f0-9-]{36}$/i.test(path);
        const number = route?.[3].replace(/[,-]/, '.').toLowerCase() || label.match(chapterLabel)?.[1] ||
          (globalRelease && label.match(/(?:^#|Chapter\s+)(\d+)/i)?.[1]) ||
          path.match(/(?:^|[\/_-])(?:chapters?|chap|ch|chuong|episodes?|ep)[\/_-](\d+(?:[.,]\d+)?)(?=\D|$)/i)?.[1];
        const availability = [label, link.getAttribute('aria-label'), link.title].join(' ');
        if ((!chapterPath.test(path) && !number && !globalRelease) || /\b(?:coming soon|soon|upcoming)\b/i.test(availability)) continue;
        const text = label.replace(/(?:^|\s)(?:chevron|arrow)\s+(?:left|right)(?:\s+icon)?(?=\s|$)/gi, ' ').trim();
        const previous = /\bprev\b/i.test(link.rel) || /^(?:←\s*)?(?:prev(?:ious)?(?: chapter)?|chương trước|(?:chevron|arrow) left(?: icon)?)$/i.test(label);
        const next = /\bnext\b/i.test(link.rel) || /^(?:next(?: chapter)?|chương sau|(?:chevron|arrow) right(?: icon)?)(?:\s*→)?$/i.test(label);
        const navigation = previous || next;
        if ((!text && !number && !navigation) || (includeCurrent && navigation)) continue;
        const old = listed.get(key);
        if ((!old && listed.size < limit) || (old?.navigation && !navigation)) {
          if (!url.hash.startsWith('#/')) url.hash = '';
          listed.set(key, {url: url.href, text: previous ? labels.previous : next ? labels.next : text || labels.chapter + number,
            number: number || '', navigation, current: key === urlKey(current)});
        }
      }
      return [...listed.values()];
    };
    const catalog = webReader && chapterPage && links.find(({link, url}) =>
      urlKey(url) !== urlKey(current) && !chapterPath.test(routePath(url)) &&
      (link.relList.contains('up') ||
        /^(?:(?:see|view|show)\s+)?(?:all\s+chapters|chapter\s+list|danh sách chương|tất cả chương)(?:\s*[›»→↗▾])?$/i
          .test(tidy(link.getAttribute('aria-label') || read(link)))));
    const up = webURL(document.querySelector('link[rel~="up"]')?.getAttribute('href'));
    const breadcrumb = chapterPage && links.findLast(({link, url}) =>
      !!link.closest('[itemtype$="/BreadcrumbList"], [aria-label*="breadcrumb" i]') &&
      !!urlPath(url) && !chapterPath.test(routePath(url)) && urlKey(url) !== urlKey(current));
    const catalogUrl = (target.archive && new URL(target.archive.path, location.origin).href) || (bookPath && cuuPath[2] ? location.origin + bookPath :
      (up?.origin === current.origin && urlKey(up) !== urlKey(current) ? up.href : '') ||
      catalog?.url?.href || target.seriesSource || breadcrumb?.url?.href || '');
    if (action === 'visible-catalog') {
      if (!target.catalogKnown && !seriesPage) return null;
      const seriesPath = target.catalogSeriesPath || urlPath(current);
      return {title, chapters: chapterList(links, true, 3000, target.catalogNumbered ? seriesPath : null)};
    }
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
    const candidateRoot = reader && (!target.mangadexChapter || reader.querySelector('img, canvas')) ? reader :
      (target.cuu || target.mangadexChapter ? document : document.querySelector('main, article') || document);
    const pageLabel = target.viewer ? /^Image for page (\d+)$/i : webReader ? /(?:^|[,|]\s*)(?:page|trang|image)\s*#?\s*(\d+)(?:\s*(?:of|\/)\s*\d+)?$/i :
      /^(?:page|trang)\s*#?\s*(\d+)(?:\s*(?:of|\/)\s*\d+)?$/i;
    const pageNumber = node => {
      const label = node.getAttribute('alt') || node.getAttribute('aria-label') || '';
      if (target.manhwaBuddy) {
        const match = label.match(/\sChapter\s+(\d+(?:\.\d+)?[a-z]?)\s+-\s+Page\s+([1-9]\d{0,2})$/i);
        return match?.[1].toLowerCase() === target.route.number ? Number(match[2]) : null;
      }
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
    const globalComplete = target.viewer && !!document.querySelector('[data-testid="endOfIssueInterstitial"]');
    const isPepperPage = webReader && location.hostname === 'www.peppercarrot.com' &&
      !!candidateRoot.querySelector('.webcomic-page img[alt*=", Page "]');
    const numberedReader = reader?.matches('main[class*="long-strip" i]') && reader.querySelector('[data-page]');
    const pageNodes = () => [...candidateRoot.querySelectorAll('img, canvas')].filter(node => {
      if (target.manhwaBuddy) {
        return !!reader && node.tagName === 'IMG' && !!pageNumber(node) && !!imageURL(node) && visible(node);
      }
      if (target.viewer) {
        const number = pageNumber(node);
        const asset = webURL(imageURL(node));
        if (!number || asset?.origin !== 'https://reader-cdn.globalcomix.com' ||
            !asset.pathname.startsWith('/r/' + target.viewer + '/p/' + number + '/') ||
            !asset.pathname.endsWith('/desktop.webp')) return false;
      }
      if (isPepperPage) return node.matches('.webcomic-page img[alt="Header"], .webcomic-page img[alt*=", Page "]') &&
        (node.naturalWidth > 0 || !!imageURL(node));
      if (target.archive && !node.matches(target.archive.image)) return false;
      if (!visible(node) || node.closest('header, nav, footer, aside, [hidden], [aria-hidden="true"]')) return false;
      if (numberedReader && !pageNumber(node)) return false;
      if (node.tagName === 'CANVAS') return node.width >= 240 && node.height >= 240;
      if (node.complete && node.naturalWidth >= 240 && node.naturalHeight >= 240) return true;
      if (target.mangadexChapter) return false;
      const numbered = pageNumber(node);
      const branded = node.matches('.chapter-img, .wp-manga-chapter-img, .page-image');
      const width = parseInt(node.getAttribute('width'), 10) || node.getBoundingClientRect().width;
      return !!imageURL(node) && !!(numbered || branded || (candidateRoot === reader && width >= 240));
    });
    const chapterNodes = () => {
      const nodes = chapterPage ? pageNodes() : [];
      return target.cuu && nodes.some(node => node.tagName === 'CANVAS') ?
        nodes.filter(node => node.tagName === 'CANVAS') : nodes;
    };
    const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
    const position = area => ({left: area.scrollLeft, top: area.scrollTop, behavior: 'instant'});
    const scrollArea = () => {
      const documentArea = document.scrollingElement || document.documentElement;
      const first = chapterNodes()[0] || reader?.querySelector('[data-page], img, canvas') || reader;
      for (let node = first; node && node !== documentArea; node = node.parentElement) {
        if (/^(auto|scroll|overlay)$/.test(getComputedStyle(node).overflowY) &&
            node.clientHeight && node.scrollHeight > node.clientHeight) return node;
      }
      return documentArea;
    };
    const describePages = nodes => {
      const seen = new Set();
      return nodes.flatMap((node, index) => {
        const number = pageNumber(node);
        const url = target.mangadexChapter ? '' : imageURL(node);
        const artwork = url || (node.tagName === 'IMG' ? node.currentSrc || node.src : '');
        const key = url ? JSON.stringify([number, url]) : [node.tagName, node.naturalWidth || node.width,
          node.naturalHeight || node.height, number, artwork].join('|');
        const identity = artwork && (webReader && number ? key : artwork);
        if (identity && seen.has(identity)) return [];
        if (identity) seen.add(identity);
        return [{index, key, number, ...(url && {url})}];
      });
    };
    const pepperNumbers = isPepperPage ? [...candidateRoot.querySelectorAll('.webcomic-page img[alt*=", Page "]')]
      .map(pageNumber).filter(Boolean) : [];
    const pepperHeader = isPepperPage && !!candidateRoot.querySelector('.webcomic-page img[alt="Header"]');
    const viewerNumbers = globalComplete ? pageNodes().map(pageNumber) : [];
    let advertisedTotal = viewerNumbers.length ? Math.max(...viewerNumbers) : pepperNumbers.length ? Math.max(...pepperNumbers) + Number(pepperHeader) : 0;
    const expectedCount = () => {
      const total = reader?.dataset.totalPages || reader?.dataset.pageCount;
      if (/^[1-9]\d{0,3}$/.test(total)) {
        advertisedTotal = Number(total);
        return advertisedTotal;
      }
      if (pepperNumbers.length || viewerNumbers.length) return advertisedTotal;
      const scope = reader || candidateRoot;
      if (target.manhwaBuddy && reader) {
        // Count numbered image slots even if their URLs are still missing or the images are hidden.
        return [...reader.querySelectorAll('img[alt]')].reduce((max, image) => Math.max(max, pageNumber(image) || 0), 0);
      }
      const slots = new Set([...scope.querySelectorAll('[data-page]')].map(node => node.dataset.page)
        .filter(value => /^[1-9]\d{0,2}$/.test(value)));
      return chapterNodes().reduce((count, node) => {
        const label = node.getAttribute('alt') || node.getAttribute('aria-label') || '';
        const advertised = label.match(/(?:page|trang|image)\s*#?\s*\d+\s*(?:of|\/)\s*([1-9]\d{0,3})\s*$/i)?.[1];
        advertisedTotal = Math.max(advertisedTotal, Number(advertised) || 0);
        return Math.max(count, advertisedTotal);
      }, slots.size);
    };
    let scanLimited = false;
    let walked;
    let expected = 0;
    if (action === 'batch-scan' && !target.mangadexChapter && chapterPage) {
      const area = scrollArea();
      const original = position(area);
      const deadline = performance.now() + 75000;
      const captured = new Map();
      let settled = 0;
      try {
        area.scrollTo({top: 0, behavior: 'instant'});
        while (onChapter() && performance.now() < deadline && captured.size <= 100) {
          const height = area.scrollHeight;
          const bottom = area.scrollTop + area.clientHeight >= height - 2;
          await pause(assisted ? (bottom ? 850 : 420) : (bottom ? 500 : 160));
          const before = captured.size;
          const nodes = chapterNodes();
          for (const page of describePages(nodes)) {
            const offset = Math.round(nodes[page.index].getBoundingClientRect().top + area.scrollTop);
            const id = page.number ? 'page:' + page.number : page.url || page.key + ':' + offset;
            if (!captured.has(id)) captured.set(id, {...page, top: area.scrollTop, offset});
          }
          expected = Math.max(expected, expectedCount());
          if (expected > 100) break;
          const unchanged = height === area.scrollHeight && before === captured.size;
          settled = bottom && unchanged ? settled + 1 : 0;
          if (settled >= (captured.size && captured.size >= expected ? 3 : 5)) break;
          if (area.scrollTop + area.clientHeight < area.scrollHeight - 2) {
            area.scrollBy({top: Math.max(1, Math.round(area.clientHeight * .75)), behavior: 'instant'});
          }
        }
        scanLimited = settled < 3 && captured.size <= 100 && expected <= 100;
        walked = [...captured.values()];
        // Retain descriptors in Chrome's isolated extension world for images that unmount.
        globalThis.mangaTScan = {url: target.url, area, pages: walked};
      } finally {
        if (onChapter()) area.scrollTo(original);
      }
      if (!onChapter()) return null;
    }
    let candidates = chapterNodes();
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

    const pages = walked || describePages(candidates);
    if (pages.every(page => page.number) && new Set(pages.map(page => page.number)).size === pages.length) {
      pages.sort((a, b) => a.number - b.number);
    } else if (walked) {
      pages.sort((a, b) => a.offset - b.offset);
    }
    if (requested) {
      const matches = page => page.key === requested.key && (page.url || page.number || page.index === requested.index);
      const scan = globalThis.mangaTScan;
      const cached = scan?.url === target.url && scan.pages.find(matches);
      const detected = pages.find(matches);
      let node = detected && candidates[detected.index];
      const area = cached && scan.area.isConnected && scan.area;
      let original;
      if (area && !cached.url && (!node || !cached.number && cached.top !== area.scrollTop)) {
        original = position(area);
        area.scrollTo({top: cached.top, behavior: 'instant'});
        node = null;
        const deadline = performance.now() + 4000;
        do {
          await pause(120);
          candidates = chapterNodes();
          const found = describePages(candidates).find(matches);
          node = found && candidates[found.index];
        } while (!node && onChapter() && performance.now() < deadline);
      }
      const imagePosition = target.viewer && node && position(scrollArea());
      const readURLOnce = async (address, retry) => {
        try {
          const response = await fetch(address.href, {
            credentials: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(20000),
            cache: retry ? 'reload' : 'default'
          });
          if (address.origin === location.origin && [401, 403].includes(response.status)) {
            return {error: 'Trang chưa cấp quyền đọc ảnh. Kiểm tra đăng nhập và quyền đọc chương trong tab.'};
          }
          if (!response.ok || !response.body) return {error: 'Máy chủ ảnh trả HTTP ' + response.status + '.',
            retryable: response.status === 408 || response.status >= 500};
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
          return {blob: new Blob(chunks)};
        } catch (error) {
          if (error.name === 'TimeoutError') return {error: 'Hết thời gian tải ảnh.', retryable: true};
          return {error: 'Trình duyệt không đọc được ảnh này từ trang.'};
        }
      };
      const readURL = async address => {
        for (let attempt = 0; ; attempt++) {
          const result = await readURLOnce(address, attempt > 0);
          if (!result.retryable || attempt >= 2 || !onChapter()) return result;
          await pause(500 * (attempt + 1));
          if (!onChapter()) return result;
        }
      };
      const exportPage = async () => {
        if (!onChapter()) return null;
        if (!node && !cached?.url) return {error: 'Không tìm lại được ảnh đã quét trong tab.'};
        const url = detected?.url || cached?.url;
        const address = webURL(url || node?.currentSrc || node?.src);
        // Use the same source bytes whether or not a scanned image is still mounted.
        if (imagePosition && (!node.complete || !node.naturalWidth)) {
          node.scrollIntoView({block: 'center', behavior: 'instant'});
          await Promise.race([node.decode().catch(() => {}), pause(5000)]);
        }
        const fromURL = !target.viewer && url && address ? await readURL(address) : null;
        let blob = fromURL?.blob;
        if (!blob && node && (!url ||
            node.complete && url === (node.currentSrc || node.src) &&
            node.naturalWidth >= 240 && node.naturalHeight >= 240)) {
          try {
            if ((node.naturalWidth || node.width) * (node.naturalHeight || node.height) > 32_000_000) {
              return {error: 'Ảnh vượt giới hạn kích thước.'};
            }
            const canvas = node.tagName === 'CANVAS' ? node : document.createElement('canvas');
            if (node !== canvas) {
              canvas.width = node.naturalWidth;
              canvas.height = node.naturalHeight;
              canvas.getContext('2d').drawImage(node, 0, 0);
            }
            blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
          } catch { /* Browser origin rules may restrict canvas export. */ }
        }
        if (!blob) {
          const result = fromURL || (!target.viewer && address && await readURL(address));
          if (!result?.blob) return {error: result?.error || 'Trang đọc không cho xuất ảnh đã hiển thị.'};
          blob = result.blob;
        }
        if (!blob?.size || blob.size > MAX_BYTES) return {error: 'Không đọc được ảnh hoặc ảnh vượt 24 MiB.'};
        const data = await new Promise((resolve, reject) => {
          const file = new FileReader();
          file.onload = () => resolve(String(file.result).split(',')[1]);
          file.onerror = reject;
          file.readAsDataURL(blob);
        });
        return onChapter() ? {data} : null;
      };
      try {
        return await exportPage();
      } finally {
        if (original && onChapter()) area.scrollTo(original);
        if (imagePosition && onChapter()) scrollArea().scrollTo(imagePosition);
      }
    }

    const chapters = chapterList(links, false, webReader ? 3000 : 100);
    const numberedPages = pages.length > 0 && pages.every(page => page.number);
    const expectedTotal = walked ? expected : expectedCount();
    const pepperGap = pepperNumbers.length && (pages.filter(page => page.number).length !== advertisedTotal - Number(pepperHeader) ||
      !pages.filter(page => page.number).every((page, index) => page.number === index + 1));
    const pageGaps = pepperGap || (numberedPages && !pages.every((page, index) => page.number === index + 1)) ||
      expectedTotal > pages.length || (advertisedTotal > 0 && pages.length !== advertisedTotal);
    const overLimit = pages.length > 100 || expectedTotal > 100;
    const declaredTotal = Number(reader?.dataset.totalPages || reader?.dataset.pageCount);
    const continuous = !!reader?.matches('main[class*="long-strip" i]') && pages.length > 3;
    const completeNumberedPages = numberedPages && !pageGaps &&
      (declaredTotal === pages.length || (continuous || globalComplete) && expectedTotal === pages.length) &&
      pages.every(page => page.url);
    const weakTitle = !title || /^(?:archives?|comics?)$/i.test(title) || title === target.name || (!book && !heading && !og('title')) || chapterLabel.test(title);
    const pageNavigation = !!document.querySelector(
      'a.comic-nav-next[href], a[href][rel~="next"][aria-label*="page" i], a[href][title*="next page" i]') ||
      [...candidateRoot.querySelectorAll('a[href] > img[alt]')].some(image => {
        const number = image.alt.match(/^Page 0*(\d+)$/i)?.[1];
        const next = number && webURL(image.parentElement.href);
        if (!next || next.origin !== current.origin || next.pathname !== current.pathname) return false;
        return [...current.searchParams].some(([key, value]) => /^\d+$/.test(value) &&
          Number(value) === Number(number) && /^\d+$/.test(next.searchParams.get(key)) &&
          Number(next.searchParams.get(key)) === Number(number) + 1);
      });
    return {title, weakTitle, expectedTotal, advertisedTotal, chapter, observedChapter, chapterPage, seriesPage, pageNavigation,
      cover: (globalSeries && [...document.images].find(image => image.alt === 'Cover for ' + title)?.currentSrc) ||
        og('image'), chapters, catalogUrl, scanLimited, pageGaps, completeNumberedPages,
      pages: overLimit ? [] : pages, overLimit};
  }

  async function inspect(tabId, target, image, action) {
    if (target.archive && !image && ['visible-catalog', 'catalog'].includes(action)) {
      return archiveChapter(tabId, target);
    }
    const catalog = target.archive && !action && !image ? await archiveChapter(tabId, target) : null;
    if (catalog?.seriesPage) return catalog;
    if (target.mangaPlus) return MTMangaPlus.inspect(tabId, target, image ? 'image' : action, image);
    const [execution] = await chrome.scripting.executeScript({target: {tabId}, func: readPage,
      args: [target, image || null, action || null, {
        previous: MTLocale.t('Chương trước'), next: MTLocale.t('Chương sau'), chapter: MTLocale.t('Chương ')
      }, numberedRoutePattern]});
    const snapshot = execution?.result;
    return catalog && snapshot ? {...snapshot, title: catalog.title, cover: catalog.cover,
      catalogUrl: catalog.catalogUrl, chapters: catalog.chapters, chapter: catalog.chapter} : snapshot;
  }

  async function readArchive(target, capture) {
    if (location.href !== target.url) return null;
    const {kind, path, image, assetOrigin, assetPath, pagePath, title} = target.archive;
    const catalogURL = new URL(path, location.origin);
    const resolve = (value, base) => {
      if (!value) return null;
      try {
        const url = new URL(value, base);
        return url.protocol === 'https:' && !url.username && !url.password && !url.hash ? url : null;
      } catch { return null; }
    };
    const pageURL = (value, base = catalogURL) => {
      const url = resolve(value, base);
      return url?.origin === location.origin && new RegExp(pagePath).test(url.pathname + url.search) ? url.href : null;
    };
    const readDocument = async url => {
      const response = await fetch(url, {credentials: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(45000)});
      if (!response.ok || !response.body || !/^text\/html\b/i.test(response.headers.get('content-type') || '')) return null;
      const stream = response.body.getReader();
      const decoder = new TextDecoder();
      let html = '', size = 0;
      try {
        for (;;) {
          const {done, value} = await stream.read();
          if (done) break;
          size += value.length;
          if (size > 5_000_000) return null;
          html += decoder.decode(value, {stream: true});
        }
        html += decoder.decode();
      } finally {
        await stream.cancel().catch(() => {});
      }
      // Keep external markup inert while reading links and image attributes.
      return new DOMParser().parseFromString('<template>' + html + '</template>', 'text/html')
        .querySelector('template')?.content;
    };
    const fetchDocument = async url => {
      try {
        return await readDocument(url);
      } catch (error) {
        if (!['TypeError', 'TimeoutError', 'NetworkError', 'AbortError'].includes(error.name) ||
            location.href !== target.url) throw error;
        return readDocument(url);
      }
    };
    const current = new URL(location.href);
    const onCatalog = current.pathname === path && !current.search;
    const root = onCatalog ? document : await fetchDocument(catalogURL);
    if (!root || location.href !== target.url) return null;

    const clean = value => (value || '').trim().replace(/\s+/g, ' ').slice(0, 180);
    const hrefs = (node, selector) => [...(node?.querySelectorAll(selector) || [])]
      .map(link => pageURL(link.getAttribute('href')));
    const chapter = (label, pages, number) => ({
      text: clean(label), number: number ?? clean(label).match(/^Chapter (\d+(?:[.,]\d+)?)/i)?.[1] ?? '', pages
    });
    let groups;
    if (kind === 'comicpress') {
      groups = [...root.querySelectorAll('.comic-archive-chapter-wrap')].map(section =>
        chapter(section.querySelector('.comic-archive-chapter-heading')?.textContent,
          hrefs(section, '.comic-archive-list-wrap a[rel="bookmark"][href]')));
    } else if (kind === 'rice') {
      groups = [...root.querySelectorAll('#page > center > h1')].map((heading, index) =>
        chapter(heading.textContent, hrefs(heading.parentElement.nextElementSibling, 'a[href]:not(:has(img))'), String(index + 1)));
    } else if (kind === 'twokinds') {
      groups = [...root.querySelectorAll('#archiveContent > section.chapter')].map(section => {
        const heading = clean(section.querySelector('h2')?.textContent);
        return chapter(heading, hrefs(section, '.chapter-links > a[href]'),
          /^Prologue\b/i.test(heading) ? '0' : heading.match(/^Chapter (\d+), Part (\d+)/)?.slice(1).join('.'));
      });
    } else if (kind === 'twindragons') {
      groups = [...root.querySelectorAll('li.cat-item > a[href]')].map(link =>
        chapter(link.textContent, [pageURL(link.getAttribute('href'))]));
    } else if (kind === 'namesake') {
      const pages = [...root.querySelectorAll('select[name="comic"] option[value]')]
        .map(option => pageURL(option.getAttribute('value'), location.origin + '/'));
      const boundaries = [];
      let inBook = false;
      for (const section of root.querySelectorAll('.cc-storyline-contain')) {
        const heading = section.querySelector('.cc-storyline-header');
        if (section.style.marginLeft === '0px') {
          inBook = /^Book\b/i.test(clean(heading?.textContent));
          continue;
        }
        const link = heading?.querySelector('a[href]');
        if (!inBook || !link) continue;
        const index = pages.indexOf(pageURL(link.getAttribute('href')));
        if (index >= 0) boundaries.push({index, text: link.textContent});
      }
      boundaries.sort((a, b) => a.index - b.index);
      groups = boundaries.map(({index, text}, position) =>
        chapter(text, pages.slice(index, boundaries[position + 1]?.index)));
    } else {
      groups = [...root.querySelectorAll('main h2')].filter(heading => /^Chapter \d+$/.test(clean(heading.textContent))).map(heading => {
        const pages = [];
        for (let row = heading.nextElementSibling; row?.matches('.chapter'); row = row.nextElementSibling) {
          pages.push(...hrefs(row, 'h3 > a[href]'));
        }
        return chapter(heading.textContent, pages);
      });
    }

    groups = groups.filter(group => group.text && group.pages.length && group.pages.every(Boolean) &&
      new Set(group.pages).size === group.pages.length);
    if (!groups.length) return null;
    const currentPage = pageURL(current.href);
    const chosen = groups.find(group => group.pages[0] === currentPage) || groups.find(group => group.pages.includes(currentPage));
    const coverSrc = kind === 'rice' ? root.querySelector('#page img[src$="index.rb1.png"]')?.getAttribute('src') :
      root.querySelector('meta[property="og:image"]')?.getAttribute('content');
    const localCover = resolve(coverSrc?.replace(/^http:/, 'https:'), catalogURL);
    const cover = localCover?.origin === location.origin && /\.(?:jpe?g|png|webp)$/i.test(localCover.pathname) ?
      localCover.href : '';
    if (!capture) {
      return {title, cover, catalogUrl: catalogURL.href, archiveCatalog: true,
        seriesPage: onCatalog, chapterPage: !onCatalog && !!chosen, chapter: chosen && (chosen.number || chosen.text), pages: [],
        chapters: groups.map(group => ({url: group.pages[0], text: group.text, number: group.number,
          count: kind === 'twindragons' ? undefined : group.pages.length, current: group === chosen}))};
    }
    // Only the first page in a published group may start a batch chapter.
    if (!chosen || chosen.pages[0] !== currentPage) return null;
    if (kind === 'twindragons') {
      const listed = new Set();
      let section = document;
      for (let index = 1; ; index++) {
        const rows = [...section.querySelectorAll('h2.post-title > a[href]')];
        if (!rows.length) return null;
        for (const row of rows) {
          const url = resolve(row.getAttribute('href'), current);
          if (url?.origin !== current.origin || !/^\/comic\/[^/?]+\/$/.test(url.pathname + url.search) ||
              listed.has(url.href)) return null;
          listed.add(url.href);
        }
        if (listed.size > 100) return {overLimit: true, pages: []};
        const next = new URL('page/' + (index + 1) + '/', current).href;
        if (![...section.querySelectorAll('a[href]')].some(link => resolve(link.getAttribute('href'), current)?.href === next)) break;
        section = await fetchDocument(next);
        if (!section) return null;
      }
      const chronological = [...root.querySelectorAll('.archive-title a[rel="bookmark"]')]
        .map(link => resolve(link.getAttribute('href'), catalogURL)?.href).filter(url => listed.has(url));
      if (chronological.length !== listed.size || new Set(chronological).size !== listed.size) return null;
      chosen.pages = chronological;
    }
    if (chosen.pages.length > 100) return {overLimit: true, pages: []};
    const pages = [];
    for (let offset = 0; offset < chosen.pages.length; offset += 6) {
      if (location.href !== target.url) return null;
      const group = await Promise.all(chosen.pages.slice(offset, offset + 6).map(async url => {
        const page = url === currentPage ? document : await fetchDocument(url);
        const candidates = [...(page?.querySelectorAll(image) || [])];
        if (!candidates.length || (kind !== 'paper' && candidates.length !== 1)) return null;
        const assets = candidates.map(node => resolve(node.getAttribute('src'), url));
        if (assets.some(asset => asset?.origin !== assetOrigin || !asset.pathname.startsWith(assetPath) ||
            !/\.(?:jpe?g|png|webp|gif)$/i.test(asset.pathname))) return null;
        return assets.map(asset => asset.href);
      }));
      if (group.some(assets => !assets)) return null;
      for (const urls of group) {
        if (pages.length + urls.length > 100) return {overLimit: true, pages: []};
        for (const url of urls) pages.push({url, number: pages.length + 1});
      }
    }
    return location.href === target.url ? {title, cover, chapter: chosen.number || chosen.text, catalogUrl: catalogURL.href,
      pages, advertisedTotal: pages.length} : null;
  }

  async function archiveChapter(tabId, target, capture = false) {
    const [execution] = await chrome.scripting.executeScript({target: {tabId}, func: readArchive, args: [target, capture]});
    return execution?.result;
  }

  async function readGunnerChapter(expected, start) {
    if (location.href !== expected || location.origin !== 'https://www.gunnerkrigg.com') return null;
    const fetchDocument = async url => {
      const response = await fetch(url, {credentials: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(12000)});
      if (!response.ok || !/^text\/html\b/i.test(response.headers.get('content-type') || '')) return null;
      const html = await response.text();
      if (html.length > 3_000_000) return null;
      return new DOMParser().parseFromString('<template>' + html + '</template>', 'text/html')
        .querySelector('template')?.content;
    };
    const catalog = await fetchDocument('/archives/');
    const startURL = new URL('/?p=' + start, location.origin).href;
    const chapter = [...(catalog?.querySelectorAll('.chapters a.chapter_button') || [])].find(link =>
      new URL(link.getAttribute('href'), location.origin + '/archives/').href === startURL);
    const select = chapter?.nextElementSibling;
    if (!select?.matches('select[name="page"]')) return null;
    const numbers = [...select.options].map(option => Number(option.value));
    if (numbers[0] !== start || !numbers.every((number, index) =>
      Number.isSafeInteger(number) && number > (numbers[index - 1] || 0))) return null;
    if (numbers.length > 100) return {overLimit: true, pages: []};
    const pages = [];
    for (let offset = 0; offset < numbers.length; offset += 4) {
      if (location.href !== expected) return null;
      const group = await Promise.all(numbers.slice(offset, offset + 4).map(async (number, index) => {
        const page = await fetchDocument('/?p=' + number);
        const image = page?.querySelector('img[alt="Page ' + number + '"]');
        const src = image?.getAttribute('src');
        if (!src) return null;
        const asset = new URL(src, location.origin);
        if (asset.origin !== location.origin || !asset.pathname.startsWith('/comics/') ||
            asset.username || asset.password) return null;
        return {url: asset.href, number: offset + index + 1};
      }));
      if (group.some(page => !page)) return null;
      pages.push(...group);
    }
    return location.href === expected ? {pages, advertisedTotal: pages.length} : null;
  }

  async function gunnerChapter(tabId, target) {
    const [execution] = await chrome.scripting.executeScript({target: {tabId}, func: readGunnerChapter,
      args: [target.url, target.gunnerPage]});
    return execution?.result;
  }

  async function readCover(expected, titlePage, selected) {
    if (location.href !== expected) return null;
    const title = titlePage && document.querySelector('main h1, h1')?.textContent?.trim().toLowerCase();
    const matchingTitle = title ? [...document.querySelectorAll('img[alt]')]
      .filter(image => image.alt.trim().toLowerCase() === title) : [];
    const globalCover = location.origin === 'https://globalcomix.com' && titlePage &&
      [...document.images].find(image => image.alt === 'Cover for ' + document.querySelector('h1')?.textContent?.trim());
    const images = [...new Set([...(globalCover ? [globalCover] : []), ...document.querySelectorAll(
      'img[itemprop="image"], img[class*="cover" i], [class*="cover" i] img, [class*="poster" i] img'
    ), ...matchingTitle])].slice(0, 12);
    const metadata = [...document.querySelectorAll(
      'meta[property="og:image"], meta[property="og:image:secure_url"], meta[name="twitter:image"], link[rel="image_src"]'
    )].map(node => node.content || node.href);
    const imageSources = images.flatMap(image => [image.dataset.src, image.dataset.original,
      image.dataset.lazySrc, image.currentSrc, image.getAttribute('src')]);
    const coverURL = globalCover && (globalCover.currentSrc || globalCover.src);
    const possible = selected ? [selected] : coverURL ? [coverURL] : titlePage ? [...metadata, ...imageSources] : [...imageSources, ...metadata];
    const urls = [...new Set(possible.flatMap(value => {
      if (!value) return [];
      try {
        const url = new URL(value, document.baseURI);
        if (['https:', 'http:'].includes(url.protocol) && !url.username && !url.password &&
            !/(?:placeholder|transparent|spacer|default[-_]?cover)/i.test(url.pathname)) return [url.href];
      } catch { /* Ignore malformed metadata. */ }
      return [];
    }))].slice(0, 5);

    async function coverBitmap(url) {
      const limit = 2 * 1024 * 1024;
      const localCover = url === coverURL && new URL(url).origin === location.origin;
      const response = await fetch(url, {credentials: 'same-origin', redirect: localCover ? 'follow' : 'error',
        signal: AbortSignal.timeout(2500)});
      if (localCover && !['https://globalcomix.com', 'https://img.globalcomix.com'].includes(new URL(response.url).origin)) return null;
      if (!response.ok || !response.body || Number(response.headers.get('content-length')) > limit) return null;
      const reader = response.body.getReader();
      const chunks = [];
      let bytes = 0;
      try {
        for (;;) {
          const {done, value} = await reader.read();
          if (done) return await createImageBitmap(new Blob(chunks));
          bytes += value.length;
          if (bytes > limit) return null;
          chunks.push(value);
        }
      } finally {
        await reader.cancel().catch(() => {});
      }
    }

    for (const url of urls.slice(0, 3)) {
      if (location.href !== expected) return null;
      let bitmap;
      try {
        const image = images.find(node => node.complete && node.currentSrc === url && node.naturalWidth >= 64);
        const input = image || (bitmap = await coverBitmap(url));
        if (!input) continue;
        const width = input.naturalWidth || input.width;
        const height = input.naturalHeight || input.height;
        if (width < 64 || height < 64 || width > height * 1.25) continue;
        const scale = Math.min(1, 256 / width, 384 / height);
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.floor(width * scale));
        canvas.height = Math.max(1, Math.floor(height * scale));
        const context = canvas.getContext('2d', {alpha: false});
        context.fillStyle = '#fff';
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.drawImage(input, 0, 0, canvas.width, canvas.height);
        for (const quality of [0.85, 0.65]) {
          const encoded = canvas.toDataURL('image/jpeg', quality).split(',')[1];
          if (encoded && encoded.length <= 48 * 1024 && location.href === expected) return {data: encoded};
        }
      } catch {
        // Try the next candidate when Chrome cannot read or export this image.
      } finally {
        bitmap?.close();
      }
    }
    return location.href === expected ? {urls} : null;
  }

  async function inspectCover(tabId, url, titlePage, selected = null) {
    const [execution] = await chrome.scripting.executeScript({target: {tabId}, func: readCover, args: [url, titlePage, selected]});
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
      throw new Error(MTLocale.t('Không đọc được menu chương của MANGA Plus.'));
    }
    if (target.globalComix && target.seriesPage) {
      const result = await inspect(tabId, target, null, 'visible-catalog');
      if (result?.chapters.length) return result.chapters;
    }
    if (!target.cuuManga) {
      const result = await inspect(tabId, target, null, 'catalog');
      if (result?.chapters?.length) return result.chapters;
      throw new Error(result?.status ? 'HTTP ' + result.status : MTLocale.t('Không đọc được danh sách chương.'));
    }
    const [execution] = await chrome.scripting.executeScript({target: {tabId}, func: readCuuCatalog,
      args: [{source: target.source, cuuManga: target.cuuManga}]});
    const result = execution?.result;
    if (!result?.chapters) throw new Error(result?.status ? 'HTTP ' + result.status : MTLocale.t('Không đọc được danh sách từ Cứu Truyện.'));
    const root = new URL('/mangas/' + target.cuuManga + '/chapters/', target.source).href;
    const seen = new Set();
    return result.chapters.sort((a, b) => (Number.isFinite(b.order) ? b.order : -1) -
      (Number.isFinite(a.order) ? a.order : -1)).flatMap(row => {
      if (!Number.isSafeInteger(row.id) || row.id < 1 || seen.has(row.id)) return [];
      seen.add(row.id);
      const title = row.number ? MTLocale.t('Chương ') + row.number : '';
      return [{url: root + row.id, number: row.number,
        text: [title, row.name].filter(Boolean).join(' · ') || MTLocale.t('Chương #') + row.id}];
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
    const addressOfSnapshot = new URL(snapshot.url);
    const origin = addressOfSnapshot.origin;
    const series = snapshot.route?.series || (snapshot.catalogUrl && new URL(snapshot.catalogUrl).pathname.replace(/\/$/, '')) ||
      addressOfSnapshot.pathname.replace(/\/$/, '');
    const scoped = !!snapshot.route || chapters.some(row => describe(row.url)?.route?.series === series);
    const entries = new Map();
    for (const row of chapters) {
      const target = describe(row.url);
      if (!target || row.navigation || new URL(target.url).origin !== origin) continue;
      const address = new URL(target.url);
      if (!address.hash.startsWith('#/')) address.hash = '';
      const inNumberedSeries = target.route?.series === series;
      if (scoped && !inNumberedSeries) continue;
      const key = inNumberedSeries ? target.route.number : address.href;
      const current = address.href === snapshot.url;
      if (!entries.has(key) || current) entries.set(key, {...row, url: address.href, current,
        number: target.route?.number || row.number,
        text: inNumberedSeries ? MTLocale.t('Chương ') + target.route.number : row.text});
    }
    if (snapshot.archive || chapters.some(row => row.guidePages)) return [...entries.values()];
    if (includeCurrent && snapshot.chapterPage && snapshot.chapter) {
      const address = new URL(snapshot.url);
      if (!address.hash.startsWith('#/')) address.hash = '';
      const key = snapshot.route?.number || address.href;
      if (!entries.has(key)) entries.set(key, {
        url: address.href, number: snapshot.chapter, text: MTLocale.t('Chương ') + snapshot.chapter, current: true
      });
    }
    const rows = [...entries.values()];
    const number = row => /^\d+(?:[.,]\d+)?$/.test(row.number || '') ? Number(row.number.replace(',', '.')) : null;
    if (rows.every(row => /^\d+(?:[.,]\d+)?[a-z]?$/i.test(row.number || ''))) {
      return rows.sort((a, b) => parseFloat(a.number.replace(',', '.')) - parseFloat(b.number.replace(',', '.')) ||
        a.number.localeCompare(b.number, 'en', {numeric: true}));
    }
    const numbered = rows.map(number).filter(n => n !== null);
    if (numbered[0] > numbered.at(-1)) rows.reverse();
    return rows;
  }

  const hostPattern = url => {
    const {protocol, hostname} = new URL(url);
    return protocol + '//' + hostname + '/*';
  };

  function batchOrigins(url) {
    const origins = [hostPattern(url)];
    const origin = new URL(url).origin;
    const assetOrigin = archives[origin]?.[6];
    if (assetOrigin) origins.push(hostPattern(assetOrigin));
    if (origin === 'https://globalcomix.com') {
      origins.push('https://reader-cdn.globalcomix.com/*', 'https://img.globalcomix.com/*');
    }
    if (origin === manhwaBuddyOrigin) origins.push(hostPattern(manhwaBuddyImageOrigin));
    return origins;
  }

  return {describe, assist, inspect, gunnerChapter, archiveChapter, inspectCover, loadCatalog, chapterRange, hostPattern, batchOrigins};
})();
