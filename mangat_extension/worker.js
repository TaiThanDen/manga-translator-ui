importScripts('common.js', 'mangadex_tab.js', 'mangaplus_tab.js', 'reader_tab.js', 'web_batch.js');

const mangaDex = 'https://mangadex.org/*';

chrome.runtime.onMessage.addListener((request, sender, reply) => {
  if (sender.id === chrome.runtime.id && sender.url === chrome.runtime.getURL('status.html') &&
      ['web-batch-start', 'web-batch-status', 'web-batch-pause', 'web-batch-retry'].includes(request?.kind)) {
    MTWebBatch.handle(request).then(reply, error => reply({error: error.message}));
    return true;
  }
  if (sender.id !== chrome.runtime.id || request?.kind !== 'sync-chapter-total') return;
  MT.syncChapterTotal(request.id).then(reply, () => reply(null));
  return true;
});

chrome.runtime.onInstalled.addListener(() => chrome.contextMenus.removeAll(() => {
  chrome.contextMenus.create({
    id: 'translate', title: 'Dịch trong MangaT', contexts: ['page', 'link', 'image'],
    documentUrlPatterns: [mangaDex]
  });
  chrome.contextMenus.create({
    id: 'reference', title: 'Lưu làm bản tham khảo trong MangaT',
    contexts: ['page', 'link', 'image'], documentUrlPatterns: [mangaDex]
  });
}));

// Optional extra; the app can refetch it, so one quick attempt is enough.
async function metadata(item) {
  const quick = {gap: 0, retries: 1, timeout: 4500};
  let work = item.id;
  if (item.kind === 'chapter') {
    const chapter = (await MT.apiGet('/chapter/' + work, quick)).data;
    work = chapter.relationships.find(row => row.type === 'manga').id;
    if (!MT.parsePage('https://mangadex.org/title/' + work)) throw new Error('bad id');
  }
  const manga = (await MT.apiGet('/manga/' + work + '?includes[]=cover_art', quick)).data;
  return {
    id: work,
    titles: manga.attributes.title,
    cover: manga.relationships.find(row => row.type === 'cover_art')?.attributes?.fileName
  };
}

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  const item = MT.parsePage(info.linkUrl) || MT.parsePage(info.pageUrl);
  let message = 'Hãy mở trang truyện/chương MangaDex hoặc bấm phải vào link chương.';
  let badge = '!';
  let totalRequest;
  if (item) {
    try {
      const work = await metadata(item).catch(() => null);
      const reply = await MT.sendNative({...item, role: info.menuItemId, metadata: work});
      if (work?.id || item.kind === 'title') {
        totalRequest = MT.syncChapterTotal(work?.id || item.id).catch(() => null);
      }
      badge = reply.duplicate === 'done' ? 'OK' : '…';
      message = reply.duplicate === 'done'
        ? 'Mục này đã có trong thư viện MangaT.'
        : 'Đang chờ MangaT xử lý. Mở popup để xem tiến độ trong hàng đợi.';
    } catch (error) {
      message = 'Không gửi được đến MangaT. ' + MT.describe(error).text;
    }
  }
  if (tab && tab.id >= 0) {
    await chrome.action.setBadgeText({tabId: tab.id, text: badge});
    await chrome.action.setTitle({tabId: tab.id, title: message});
  }
  await totalRequest;
});
