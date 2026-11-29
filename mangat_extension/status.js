chrome.tabs.query({active: true, currentWindow: true}).then(async ([tab]) => {
  if (!tab) return;
  const title = await chrome.action.getTitle({tabId: tab.id});
  if (title !== "MangaT") document.querySelector("#status").textContent = title;
});
