const host = 'com.mangat.library';
async function initialize() {
  const reply = await chrome.runtime.sendNativeMessage(host, {kind:'art-query'});
  if (!reply.ok) throw Error(reply.error);
  const url = 'data:image/jpeg;base64,' + reply.image;
  document.querySelector('#preview').src = url;
  const files = new DataTransfer();
  files.items.add(new File([await (await fetch(url)).blob()], 'panel.jpg', {type:'image/jpeg'}));
  document.querySelector('#query').files = files.files;
  document.querySelector('#search').disabled = false;
  await chrome.storage.session.set({artJob:reply.job});
  document.querySelector('#chosen').onchange = async event => {
    try {
      await sendArt(await createImageBitmap(event.target.files[0]), reply.job);
      document.querySelector('#status').textContent = 'Đã gửi ảnh về MangaT.';
    } catch (error) { document.querySelector('#status').textContent = error.message; }
  };
}
async function sendArt(bitmap, job) {
  for (let side = 1500; side >= 150; side = Math.floor(side*.75)) {
    const scale = Math.min(1,side/Math.max(bitmap.width,bitmap.height));
    const canvas = new OffscreenCanvas(Math.max(1,Math.round(bitmap.width*scale)),Math.max(1,Math.round(bitmap.height*scale)));
    canvas.getContext('2d').drawImage(bitmap,0,0,canvas.width,canvas.height);
    const blob = await canvas.convertToBlob({type:'image/jpeg',quality:.82});
    if (blob.size > 46000) continue;
    const data = new Uint8Array(await blob.arrayBuffer());
    const reply = await chrome.runtime.sendNativeMessage('com.mangat.library',{kind:'art-result',job,image:btoa(String.fromCharCode(...data))});
    if (!reply.ok) throw Error(reply.error);
    return;
  }
  throw Error('Ảnh quá lớn để gửi.');
}
if (typeof document !== 'undefined') initialize().catch(error => document.querySelector('#status').textContent=error.message);
