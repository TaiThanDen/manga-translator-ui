'use strict';

const MTMangaPlus = (() => {
  async function readTab(target, action, value) {
    if (location.href !== target.url) return null;
    const titlePage = target.mangaPlus === 'title';
    const surface = document.querySelector('.zao-surface');
    const vertical = surface && getComputedStyle(surface).overflowY === 'scroll';
    const rows = () => [...(surface?.children || [])].filter(node => node.classList.contains('zao-container'));
    const imageIn = row => {
      const images = row?.querySelectorAll('img.zao-image');
      return images?.length === 1 ? images[0] : null;
    };
    const isReaderPanel = row => {
      const frames = row?.querySelectorAll('.zao-page');
      return frames?.length === 1 && frames[0].firstElementChild?.classList.contains('zao-html-container');
    };
    const tidy = text => (text || '').replace(/\s+/g, ' ').trim().slice(0, 400);
    const number = () => document.querySelector('[class*="Viewer-module_pageNumber_"]')?.textContent
      .match(/^\s*(\d+)\s*\/\s*(\d+)\s*$/);
    const pause = () => new Promise(resolve => setTimeout(resolve, 120));
    const chaptersFrom = (nodes, label, chapter) => {
      const found = new Map();
      for (const node of nodes) {
        const id = tidy(label(node));
        if (!/^#\d+(?:[.,]\d+)?[A-Za-z]?$/.test(id) || found.has(id)) continue;
        const text = tidy(node.querySelector('[class*="ChapterListItem-module_title_"]')?.textContent) || id;
        found.set(id, {node, chapter: {action: id, text, current: id === chapter}});
      }
      return found;
    };
    const heading = document.querySelector('[class*="Navigation-module_chapterTitle_"]');
    const currentChapter = tidy(heading?.textContent);
    const titleLink = [...document.querySelectorAll('a[href]')].find(link =>
      link.origin === location.origin && /^\/titles\/[1-9]\d*\/?$/.test(link.pathname) && tidy(link.textContent));
    const title = tidy(titlePage ? document.querySelector('h1')?.textContent : titleLink?.textContent) ||
      tidy(document.title.replace(/\s*\|\s*MANGA Plus.*$/i, '')) || 'MANGA Plus';

    if (titlePage || action === 'catalog' || action === 'open') {
      const picker = heading?.closest('[class*="Navigation-module_chapterTitleWrapper_"]');
      const getChapters = () => titlePage ? chaptersFrom(
        document.querySelectorAll('[class*="ChapterListItem-module_chapterWrapper_"]'),
        row => row.querySelector('[class*="ChapterListItem-module_name_"]')?.textContent, '') : chaptersFrom(
        [...(picker?.querySelectorAll('*') || [])].filter(node => !node.childElementCount && node !== heading && node.getClientRects().length),
        node => node.textContent, currentChapter);
      let chapters = getChapters();
      const opened = !titlePage && !chapters.size && !!picker;
      if (opened) {
        picker.click();
        for (let tries = 0; tries < 8 && !chapters.size && location.href === target.url; tries++) {
          await pause();
          chapters = getChapters();
        }
      }
      if (location.href !== target.url) return null;
      if (action === 'open') {
        const entry = chapters.get(value);
        if (entry) {
          entry.node.click();
          return {opened: true};
        }
      }
      if (opened && chapters.size) picker.click();
      return {title, chapterPage: false, pages: [], chapters: [...chapters.values()].map(row => row.chapter)};
    }

    if (action === 'position') return vertical ? {top: surface.scrollTop} : null;
    if (action === 'restore') {
      if (vertical && Number.isFinite(value)) surface.scrollTo({top: value, behavior: 'instant'});
      return null;
    }

    const total = Number(number()?.[2]) || 0;
    const advance = (row, stalled) => {
      // Move through visible regions so the viewer can append its next rows.
      const step = surface.clientHeight * .68;
      const distance = row ? row.getBoundingClientRect().top - surface.getBoundingClientRect().top + step / 2 : step;
      const before = surface.scrollTop;
      surface.scrollBy({top: Math.max(-step, Math.min(step, distance)), behavior: 'instant'});
      if (Math.abs(surface.scrollTop - before) >= 1) return 0;
      if (!row && stalled === 3) {
        surface.scrollBy({top: -step, behavior: 'instant'});
        return 0;
      }
      return stalled + 1;
    };
    if (action === 'prepare') {
      if (!vertical || !total || total > 100) return {error: 'Trình đọc MANGA Plus đã đổi chương hoặc chế độ hiển thị.'};
      const deadline = performance.now() + 65000;
      let stalled = 0;
      do {
        const frames = rows().slice(0, total);
        const unknown = frames.findIndex(row => !imageIn(row) && !isReaderPanel(row));
        if (frames.length === total && unknown === -1) {
          const pages = frames.flatMap((row, index) => imageIn(row) ? [{number: index + 1, total}] : []);
          if (pages.length) return {pages};
          break;
        }
        stalled = advance(frames[unknown], stalled);
        await pause();
      } while (location.href === target.url && surface.isConnected && performance.now() < deadline);
      return {error: 'MANGA Plus chưa hiển thị đủ các khung của chương. Hãy thử lại khi tab đã tải xong.'};
    }
    if (action === 'image') {
      const requested = value.number;
      if (!vertical || total !== value.total || requested < 1 || requested > total) {
        return {error: 'Trình đọc MANGA Plus đã đổi chương hoặc chế độ hiển thị.'};
      }
      const deadline = performance.now() + 15000;
      let stalled = 0;
      do {
        const pages = rows();
        const row = pages[requested - 1];
        const image = imageIn(row);
        if (image?.complete && image.naturalWidth && image.naturalHeight &&
            image.currentSrc.startsWith('blob:' + location.origin + '/')) {
          if (image.naturalWidth * image.naturalHeight > 32_000_000) return {error: 'Ảnh vượt giới hạn kích thước.'};
          const canvas = document.createElement('canvas');
          canvas.width = image.naturalWidth;
          canvas.height = image.naturalHeight;
          try {
            canvas.getContext('2d').drawImage(image, 0, 0);
            const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
            if (!blob?.size || blob.size > 24 * 1024 * 1024) return {error: 'Ảnh vượt giới hạn 24 MiB hoặc không thể xuất.'};
            const data = await new Promise((resolve, reject) => {
              const file = new FileReader();
              file.onload = () => resolve(String(file.result).split(',')[1]);
              file.onerror = reject;
              file.readAsDataURL(blob);
            });
            if (location.href !== target.url) return null;
            return {data};
          } catch {
            return {error: 'Chrome không thể xuất ảnh đã hiển thị trên trang này.'};
          }
        }
        stalled = advance(row, stalled);
        await pause();
      } while (location.href === target.url && surface.isConnected && performance.now() < deadline);
      return {error: 'MANGA Plus chưa hiển thị được trang ' + requested + '/' + total + '.'};
    }

    const supported = vertical && !!imageIn(rows()[0]) && total > 0;
    return {title, chapterPage: true, chapter: currentChapter.replace(/^#0*(?=\d)/, ''),
      catalogUrl: titleLink?.href || '', mangaPlusMenu: !!heading,
      readerNotice: !total ? 'Chưa thấy chương có thể đọc trên web. Hãy mở chương trong MANGA Plus trước.' :
        !vertical ? 'Chọn chế độ cuộn dọc trong trình đọc MANGA Plus rồi mở lại tiện ích.' :
          !supported ? 'MANGA Plus chưa hiển thị ảnh trang truyện.' :
            'MangaT sẽ cuộn và kiểm tra đủ các khung ảnh. Bạn có thể đóng popup khi tiện ích đã nhận lượt quét.',
      pages: [], mangaPlusReady: supported && total <= 100,
      overLimit: total > 100};
  }

  async function inspect(tabId, target, action, value) {
    const [execution] = await chrome.scripting.executeScript({target: {tabId}, func: readTab,
      args: [target, action || null, value ?? null]});
    return execution?.result;
  }

  return {inspect};
})();
