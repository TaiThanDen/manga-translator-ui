const host = "com.mangat.library";
const mangaDex = "https://mangadex.org/*";

chrome.runtime.onInstalled.addListener(() => chrome.contextMenus.removeAll(() => {
  chrome.contextMenus.create({
    id: "translate", title: "Dịch trong MangaT", contexts: ["page", "link", "image"],
    documentUrlPatterns: [mangaDex]
  });
  chrome.contextMenus.create({
    id: "reference", title: "Lưu làm bản tham khảo trong MangaT",
    contexts: ["page", "link", "image"], documentUrlPatterns: [mangaDex]
  });
}));

function target(url) {
  const match = /^https:\/\/mangadex\.org\/(title|chapter)\/([0-9a-f-]{36})(?:[/?#]|$)/i.exec(url || "");
  return match && { kind: match[1], id: match[2].toLowerCase() };
}

async function lookup(path) {
  const response = await fetch("https://api.mangadex.org" + path, {
    signal: AbortSignal.timeout(4500)
  });
  if (!response.ok) throw new Error("MangaDex HTTP " + response.status);
  return (await response.json()).data;
}

async function metadata(item) {
  let work = item.id;
  if (item.kind === "chapter") {
    const chapter = await lookup("/chapter/" + work);
    work = chapter.relationships.find(row => row.type === "manga").id;
    if (!/^[0-9a-f-]{36}$/.test(work)) throw new Error("MangaDex trả về ID không hợp lệ.");
  }
  const manga = await lookup("/manga/" + work + "?includes[]=cover_art");
  return {
    id: work,
    titles: manga.attributes.title,
    cover: manga.relationships.find(row => row.type === "cover_art")?.attributes?.fileName
  };
}

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  const item = target(info.linkUrl) || target(info.pageUrl);
  let message = "Hãy mở trang truyện/chương MangaDex hoặc bấm phải vào link chương.";
  try {
    if (item) {
      const work = await metadata(item).catch(() => null);
      const reply = await chrome.runtime.sendNativeMessage(host, {
        ...item, role: info.menuItemId, metadata: work
      });
      if (!reply?.ok) throw new Error(reply?.error || "App không nhận được yêu cầu.");
      message = "Đã gửi sang MangaT. Xem tiến trình trong tab Thư viện.";
    }
    await chrome.action.setBadgeText({tabId: tab.id, text: item ? "OK" : "!"});
  } catch (error) {
    message = "Không gửi được đến MangaT. " + error.message;
    await chrome.action.setBadgeText({tabId: tab.id, text: "!"});
  }
  await chrome.action.setTitle({tabId: tab.id, title: message});
});
