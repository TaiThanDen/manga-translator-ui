'use strict';

// The model receives labels and indexes only. All destinations come from observed markup.
const MTGuide = (() => {
  async function observe(expected, address, goal, selection, token, excluded) {
    if (location.href !== expected || new URL(address).origin !== location.origin) return null;
    let selected;
    if (selection !== null) {
      const saved = globalThis.mangaTGuide;
      if (saved?.token !== token || saved.address !== address) return null;
      selected = saved.rows[selection];
      if (selected?.kind === 'reveal') {
        const img = selected.node;
        if (address !== expected || !img?.isConnected) return null;
        const position = [window.scrollX, window.scrollY];
        try {
          img.scrollIntoView({block:'center',behavior:'instant'});
          for (let attempt=0; attempt<12 && !img.naturalWidth; attempt++) {
            await new Promise(resolve => setTimeout(resolve,150));
          }
        } finally { window.scrollTo(...position); }
        return {revealed:true};
      }
      if (!selected || address !== expected) return selected?.result;
      excluded = saved.excluded;
    }
    const publicUrl = (raw, base, local) => {
      if (!raw) return null;
      try {
        const u = new URL(raw, base);
        if (u.protocol !== 'https:' || u.username || u.password || u.hash ||
            (local && (u.origin !== location.origin || (u.search && !/^\?(?:p|c|page)=\d+$/.test(u.search))))) return null;
        return u.href;
      } catch { return null; }
    };
    async function read(url) {
      if (!publicUrl(url, address, true)) throw Error('Địa chỉ trang không hợp lệ.');
      if (url === expected) return document;
      const r = await fetch(url, {credentials:'omit', redirect:'error', cache:goal === 'catalog' ? 'default' : 'force-cache', signal:AbortSignal.timeout(45000)});
      if (!r.ok || !/^text\/html\b/i.test(r.headers.get('content-type') || '')) throw Error('Không đọc được trang.');
      const reader = r.body.getReader(), decoder = new TextDecoder();
      let html = '', bytes = 0;
      try {
        for (;;) {
          const {done,value} = await reader.read();
          if (done) break;
          bytes += value.length;
          if (bytes > 5000000) throw Error('Trang quá lớn.');
          html += decoder.decode(value,{stream:true});
        }
      } finally { await reader.cancel(); }
      const template = document.createElement('template');
      template.innerHTML = html + decoder.decode();
      return template.content;
    }
    const clean = value => String(value || '').replace(/https?:\/\/\S+|\S+@\S+|[A-Za-z0-9_-]{32,}/gi,'').replace(/\s+/g,' ').trim().slice(0,150);
    const rows = [];
    const add = (kind,label,result,node) => {
      if (rows.length < 95) rows.push({id:rows.length,kind,label:clean(label),result,node});
    };
    const doc = await read(address);
    if (goal === 'catalog') {
      const groups = [];
      const seen = new Set();
      for (const heading of doc.querySelectorAll('h1,h2,h3,h4,span[class*="chapter"],[class*="chapter-heading"]')) {
        const title = clean(heading.textContent);
        if (!/^(?:chapter|chương|book|interlude|prologue|the \w+ book)\b/i.test(title)) continue;
        let node = heading;
        for (let depth=0; node && depth<5; depth++,node=node.parentElement) {
          let links = [...node.querySelectorAll('a[href]')];
          if (!links.length && node.nextElementSibling?.matches('table,ul,ol')) {
            links = [...node.nextElementSibling.querySelectorAll('a[href]')];
          }
          if (links.length < 2) continue;
          const bookmarks = links.filter(a=>a.relList.contains('bookmark'));
          const numbered = links.filter(a=>/^(?:page\s*)?#?\d+$/i.test(clean(a.textContent)));
          const selected = bookmarks.length ? bookmarks : numbered;
          if (selected.length < 2 || selected.length > 100) break;
          const pages = selected.map(a=>publicUrl(a.getAttribute('href'),address,true));
          if (pages.every(Boolean) && new Set(pages).size === pages.length && !seen.has(pages[0])) {
            seen.add(pages[0]);
            groups.push({text:title, number:title.match(/^(?:chapter|chương|book)\s+(\d+)/i)?.[1] || (/book/i.test(title) ? String(groups.length+1) : title),
              url:pages[0], guidePages:pages});
          }
          break;
        }
      }
      if (groups.length >= 2) add('use_groups',groups.length+' groups: '+groups.slice(0,4).map(g=>g.text+' ('+g.guidePages.length+' pages)').join(', '),{groups});
      const links = new Map();
      for (const a of doc.querySelectorAll('a[href]')) {
        const url = publicUrl(a.getAttribute('href'), address, true);
        const label = clean(a.textContent || a.title || a.getAttribute('aria-label') || a.querySelector('img')?.alt);
        if (!url || !label || excluded.includes(url) || url === address || links.has(url)) continue;
        const likely = /archive|chapter list|contents|mục lục|home|chapters/i.test(label);
        if (likely || a.closest('nav,[role="navigation"]')) links.set(url, {label, likely});
      }
      const options = [...links].sort((a,b) => Number(b[1].likely) - Number(a[1].likely));
      for (const [url, option] of options) add('open', option.label, {open:url});
    } else {
      const imageUrl = node => publicUrl(node.getAttribute('data-src') || node.getAttribute('data-original') ||
        node.getAttribute('src'), address, false);
      if (typeof goal === 'object') {
        const matches = doc.querySelectorAll(goal.selector);
        if (matches.length !== 1 || matches[0].tagName !== 'IMG') return null;
        const asset = imageUrl(matches[0]);
        return asset && new URL(asset).origin === goal.origin ? {asset} : null;
      }
      for (const img of doc.querySelectorAll('img')) {
        if (address === expected && !img.naturalWidth && !excluded.includes('reveal') &&
            (img.loading === 'lazy' || !img.getAttribute('src'))) {
          add('reveal', [img.alt,img.title,img.parentElement?.id].join(' '), null, img);
        }
        const asset = imageUrl(img);
        if (!asset) continue;
        const parent = img.closest('[id]');
        const selectors = [
          /^Page \d+$/i.test(img.alt) && 'img[alt^="Page "]',
          parent && '#' + CSS.escape(parent.id) + (parent===img?'':' img'),
          img.alt && 'img[alt="'+CSS.escape(img.alt)+'"]'
        ];
        const selector = selectors.find(value => value && doc.querySelectorAll(value).length===1);
        if (!selector) continue;
        add('use_image',[img.alt,img.title,parent?.id,new URL(asset).pathname.split('/').pop()].join(' '),
          {selector,origin:new URL(asset).origin,asset});
      }
    }
    if (selected) {
      return rows.find(row => row.kind === selected.kind && row.label === selected.label &&
        JSON.stringify(row.result) === JSON.stringify(selected.result))?.result;
    }
    const key = crypto.randomUUID();
    globalThis.mangaTGuide = {address,token:key,rows,excluded};
    return {token:key,candidates:rows.map(({id,kind,label})=>({id,kind,label}))};
  }
  async function run(tabId, expected, url, goal, index=null, token=null, excluded=[]) {
    const [result] = await chrome.scripting.executeScript({target:{tabId},func:observe,args:[expected,url,goal,index,token,excluded]});
    return result?.result;
  }
  async function choose(tabId,expected,url,goal,excluded=[]) {
    const data = await run(tabId,expected,url,goal,null,null,excluded);
    if (!data?.candidates.length) return null;
    const request = {kind:'reader-ai',roles:['step'],candidates:data.candidates};
    let reply;
    try { reply = await MT.sendNative(request); }
    catch (error) {
      if (!String(error?.message).includes('model')) throw error;
      await MT.sleep(800);
      reply = await MT.sendNative(request);
    }
    if (!Number.isInteger(reply?.selection?.step)) return null;
    return run(tabId,expected,url,goal,reply.selection.step,data.token);
  }
  async function catalog(tabId,expected) {
    const visited = new Set();
    const history = [expected];
    for (let step = 0; step < 6 && history.length; step++) {
      const url = history[history.length - 1];
      visited.add(url);
      const choice = await choose(tabId,expected,url,'catalog',[...visited]);
      if (choice?.groups) return {chapters:choice.groups,catalogUrl:url};
      if (choice?.open && !visited.has(choice.open)) history.push(choice.open);
      else history.pop();
    }
    throw Error('AI chưa tìm được mục lục có danh sách trang theo chương.');
  }
  async function capture(tabId,expected,urls,previousRule) {
    const matched = previousRule && await run(tabId,expected,urls[0],previousRule);
    let first = matched?.asset ? {...previousRule,...matched} : await choose(tabId,expected,urls[0],'image');
    if (first?.revealed) first = await choose(tabId,expected,urls[0],'image',['reveal']);
    if (!first?.asset) throw Error('AI chưa xác định được ảnh truyện.');
    let rule = {selector:first.selector,origin:first.origin};
    let changes = 0;
    const pages = [{url:first.asset,number:1}];
    for (let i=1;i<urls.length;i+=4) {
      const addresses = urls.slice(i,i+4);
      const batch = await Promise.all(addresses.map(url=>run(tabId,expected,url,rule)));
      for (const [index,match] of batch.entries()) {
        let item = match;
        if (!item && changes < 3) {
          item = await choose(tabId,expected,addresses[index],'image');
          if (item?.asset) rule = {selector:item.selector,origin:item.origin};
          changes++;
        }
        if (!item?.asset) throw Error('Không xác minh được ảnh trong danh sách trang.');
        pages.push({url:item.asset,number:pages.length+1});
      }
    }
    if (new Set(pages.map(p=>p.url)).size!==pages.length) throw Error('Danh sách ảnh trùng lặp.');
    return {pages, guideRule:rule};
  }
  return {catalog,capture};
})();
