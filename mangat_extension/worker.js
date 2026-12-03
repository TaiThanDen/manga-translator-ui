importScripts('common.js');

const mangaDex = 'https://mangadex.org/*';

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
  if (item) {
    try {
      const work = await metadata(item).catch(() => null);
      const reply = await MT.sendNative({...item, role: info.menuItemId, metadata: work});
      badge = 'OK';
      message = reply.duplicate
        ? 'Mục này đã có trong hàng đợi/thư viện MangaT. Mở popup để tải lại nếu cần.'
        : 'Đã gửi sang MangaT. Mở popup để xem hàng đợi.';
    } catch (error) {
      message = 'Không gửi được đến MangaT. ' + MT.describe(error).text;
    }
  }
  if (tab && tab.id >= 0) {
    await chrome.action.setBadgeText({tabId: tab.id, text: badge});
    await chrome.action.setTitle({tabId: tab.id, title: message});
  }
});
