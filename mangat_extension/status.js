chrome.tabs.query({active: true, currentWindow: true}).then(async ([tab]) => {
  if (!tab) return;
  const title = await chrome.action.getTitle({tabId: tab.id});
  if (title !== "MangaT") document.querySelector("#status").textContent = title;
});

const idFromLink = url => /^https:\/\/mangadex\.org\/chapter\/([0-9a-f-]{36})(?:[/?#]|$)/i.exec(url)?.[1].toLowerCase();
document.querySelector("#pair").addEventListener("submit", async event => {
  event.preventDefault();
  const status = document.querySelector("#status");
  const source = idFromLink(document.querySelector("#source").value);
  const reference = idFromLink(document.querySelector("#reference").value);
  if (!source || !reference || source === reference) {
    status.textContent = "Chọn hai link chapter MangaDex khác nhau.";
    return;
  }
  try {
    const response = await chrome.runtime.sendNativeMessage("com.mangat.library", {
      kind: "pair", id: source, role: "translate", metadata: {reference}
    });
    status.textContent = response?.ok ? "Đã gửi cặp bản phát hành sang MangaT." : response?.error;
  } catch (error) {
    status.textContent = "Không gửi được. " + error.message;
  }
});
