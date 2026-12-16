importScripts('art.js');
importScripts('locale.js', 'common.js', 'mangadex_tab.js', 'mangaplus_tab.js', 'reader_tab.js', 'reader_guide.js', 'web_batch.js');

const mangaDex = 'https://mangadex.org/*';
const languageAlarm = 'mangat-ui-language';

chrome.runtime.onMessage.addListener((request, sender, reply) => {
  if (sender.id !== chrome.runtime.id) return;
  if (request?.kind === 'sync-ui-language') {
    syncLanguage().then(language => reply({language}));
    return true;
  }
  if (['web-batch-start', 'web-batch-status', 'web-batch-pause', 'web-batch-retry', 'web-tab-import',
      'web-series-catalog', 'web-series-cover'].includes(request?.kind)) {
    MTWebBatch.handle(request).then(reply, error => reply({error: error.message || MTLocale.t('MangaT không phản hồi.')}));
    return true;
  }
  if (request?.kind === 'submit-native') {
    const message = request.message;
    if (!message || !['title', 'chapter', 'pair'].includes(message.kind)) {
      reply({ok: false, error: MTLocale.t('Yêu cầu nhập không hợp lệ.')});
      return;
    }
    MT.sendNative(message).then(reply, error => reply({ok: false, error: MT.describe(error).text}));
    return true;
  }
  if (request?.kind !== 'sync-chapter-total') return;
  MT.syncChapterTotal(request.id).then(reply, () => reply(null));
  return true;
});

const menus = [
  {
    id: 'translate', title: 'Dịch trong MangaT', contexts: ['page', 'link', 'image'],
    documentUrlPatterns: [mangaDex]
  },
  {
    id: 'art-reference', title: 'Dùng ảnh đối chiếu trong MangaT', contexts: ['image']
  },
  {
    id: 'web-translate', title: 'Dịch chương này trong MangaT', contexts: ['page', 'link', 'image'],
    documentUrlPatterns: ['*://*/title/*/*-chapter-*', 'https://mangaplus.shueisha.co.jp/viewer/*',
      '*://*/*/chapter/*', '*://*/*/chapters/*', '*://*/chapters/*',
      '*://*/*/chapter-*', '*://*/chapter-*', '*://*/*/chuong-*', '*://*/chuong-*']
  },
  {
    id: 'reference', title: 'Lưu làm bản tham khảo trong MangaT',
    contexts: ['page', 'link', 'image'], documentUrlPatterns: [mangaDex]
  }
];

// Repair missing menus after an extension reload and update their labels after locale changes.
function updateMenus() {
  for (const {id, title, ...options} of menus) {
    const properties = {...options, title: MTLocale.t(title)};
    chrome.contextMenus.update(id, properties, () => {
      if (!chrome.runtime.lastError) return;
      chrome.contextMenus.create({id, ...properties}, () => {
        if (chrome.runtime.lastError) console.warn('MangaT context menu:', chrome.runtime.lastError.message);
      });
    });
  }
}

let languageRequest;
let menuLanguage;

async function readLanguage() {
  const [native, cache] = await Promise.all([
    MT.sendNative({kind: 'ui-language'}).catch(() => null),
    chrome.storage.local.get(MTLocale.key).catch(() => ({}))
  ]);
  const saved = cache[MTLocale.key];
  const language = MTLocale.valid(native?.uiLanguage) ? native.uiLanguage :
    MTLocale.valid(saved) ? saved : 'vi';
  MTLocale.set(language);
  if (menuLanguage !== language) {
    updateMenus();
    menuLanguage = language;
  }
  if (language !== saved) await chrome.storage.local.set({[MTLocale.key]: language}).catch(() => {});
  return language;
}

function syncLanguage() {
  languageRequest ??= readLanguage().finally(() => { languageRequest = null; });
  return languageRequest;
}

chrome.alarms.onAlarm.addListener(({name}) => {
  if (name === languageAlarm) syncLanguage();
});
chrome.alarms.get(languageAlarm).then(alarm => {
  if (!alarm) return chrome.alarms.create(languageAlarm, {periodInMinutes: 1});
});
syncLanguage();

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
  if (info.menuItemId === 'art-reference') {
    try {
      const {artJob} = await chrome.storage.session.get('artJob');
      if (!artJob) throw Error('Mở tìm ảnh từ MangaT trước.');
      const url = new URL(info.srcUrl);
      if (url.protocol !== 'https:') throw Error('Hãy tải ảnh rồi chọn trong trang tìm ảnh MangaT.');
      if (!await chrome.permissions.request({origins:[url.origin+'/*']})) throw Error('Thiếu quyền đọc ảnh.');
      const result = await fetch(url.href, {credentials:'omit', referrerPolicy:'no-referrer'});
      if (!result.ok) throw Error('Không tải được ảnh.');
      await sendArt(await createImageBitmap(await result.blob()), artJob);
      await chrome.action.setBadgeText({text:'OK'});
    } catch (error) {
      await chrome.action.setBadgeText({text:'!'});
      await chrome.action.setTitle({title:error.message});
    }
    return;
  }
  await syncLanguage();
  const item = MT.parsePage(info.linkUrl) || MT.parsePage(info.pageUrl);
  let message = MTLocale.t('Hãy mở trang truyện/chương MangaDex hoặc bấm phải vào link chương.');
  let badge = '!';
  let totalRequest;
  if (info.menuItemId === 'web-translate' && tab?.id >= 0) {
    try {
      await MTWebBatch.handle({kind: 'web-tab-import', tabId: tab.id, source: info.pageUrl});
      badge = '…';
      message = MTLocale.t('Đang quét chương. Mở tiện ích để xem tiến độ.');
    } catch (error) {
      message = MTLocale.diagnostic(error.message) || MTLocale.t('Không thể nhập chương.');
    }
  } else if (item) {
    try {
      const work = await metadata(item).catch(() => null);
      const reply = await MT.sendNative({...item, role: info.menuItemId, metadata: work});
      if (work?.id || item.kind === 'title') {
        totalRequest = MT.syncChapterTotal(work?.id || item.id).catch(() => null);
      }
      badge = reply.duplicate === 'done' ? 'OK' : '…';
      message = reply.duplicate === 'done'
        ? MTLocale.t('Mục này đã có trong thư viện MangaT.')
        : MTLocale.t('Đang chờ MangaT xử lý. Mở popup để xem tiến độ trong hàng đợi.');
    } catch (error) {
      message = MTLocale.t('Không gửi được đến MangaT. ') + MT.describe(error).text;
    }
  }
  if (tab && tab.id >= 0) {
    await chrome.action.setBadgeText({tabId: tab.id, text: badge});
    await chrome.action.setTitle({tabId: tab.id, title: message});
  }
  await totalRequest;
});
