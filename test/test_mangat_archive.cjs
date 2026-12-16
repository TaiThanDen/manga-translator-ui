const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

test('Namesake keeps pages published after bonus art in the selected chapter', async () => {
  const origin = 'https://www.namesakecomic.com';
  const catalog = origin + '/comic/archive';
  const attribute = href => ({getAttribute: () => href});
  const pages = ['first', 'second', 'illustration', 'penultimate', 'last', 'third'];
  const section = (textContent, marginLeft, page) => {
    const heading = {textContent, querySelector: () => page && {...attribute('/comic/' + page), textContent}};
    return {style: {marginLeft}, querySelector: () => heading};
  };
  const sections = [
    section('Book One', '0px', 'first'),
    section('Chapter 1', '50px', 'first'),
    section('Chapter 2', '50px', 'second'),
    section('Chapter 3', '50px', 'third'),
    section('Bonus Material', '0px'),
    section('Illustration', '50px', 'illustration')
  ];
  const document = {
    querySelector: () => null,
    querySelectorAll(selector) {
      if (selector === 'select[name="comic"] option[value]') return pages.map(page => attribute('comic/' + page));
      assert.equal(selector, '.cc-storyline-contain');
      return sections;
    }
  };
  const chrome = {scripting: {executeScript: async ({func, args}) => [{result: await func(...args)}]}};
  const script = fs.readFileSync(path.join(__dirname, '../mangat_extension/reader_tab.js'), 'utf8');
  const reader = vm.runInNewContext(script + '\nMTReader', {URL, document, chrome, location: new URL(catalog)});
  const snapshot = await reader.archiveChapter(1, reader.describe(catalog));
  assert.deepEqual(Array.from(snapshot.chapters, row => [row.number, row.count]), [['1', 1], ['2', 4], ['3', 1]]);
});

test('an interrupted archive image retries before any bytes reach the native host', async () => {
  const sent = [];
  let acknowledge;
  const port = {
    onMessage: {addListener(listener) { acknowledge = listener; }},
    onDisconnect: {addListener() {}},
    postMessage(frame) {
      sent.push(frame);
      queueMicrotask(() => acknowledge({ok: true}));
    },
    disconnect() {}
  };
  const attempts = [];
  const fetch = async (url, options) => {
    attempts.push(options.cache);
    if (attempts.length === 2) return new Response(Uint8Array.of(1, 2, 3));
    let started = false;
    return new Response(new ReadableStream({pull(controller) {
      if (started) controller.error(new TypeError('network error'));
      else controller.enqueue(Uint8Array.of(99));
      started = true;
    }}));
  };
  const chrome = {runtime: {connectNative: () => port}};
  const script = fs.readFileSync(path.join(__dirname, '../mangat_extension/mangadex_tab.js'), 'utf8');
  const tab = vm.runInNewContext(script + '\nMTTab', {URL, AbortSignal, Response, Blob, btoa,
    clearTimeout, setTimeout, chrome, fetch, MT: {sleep: async () => {}}});
  const origin = 'https://reader.example';
  const snapshot = {archive: {}, source: origin + '/chapter', pages: [{url: origin + '/1.jpg', number: 1}]};
  await tab.sendImages(snapshot, {}, () => {}, assert.fail, new Set([origin]));
  assert.deepEqual(attempts, ['force-cache', 'reload']);
  assert.deepEqual(sent.map(frame => frame.kind), ['browser-capture', 'chunk', 'page', 'finish']);
  assert.equal(sent[1].data, 'AQID');
});

for (const {chapter, recover, failures, errorMessage} of [
  {chapter: 202, recover: true, failures: ['503']},
  {chapter: 203, recover: true, failures: ['timeout']},
  {chapter: 204, recover: false, failures: ['500', '502', '503'], errorMessage: 'Máy chủ ảnh trả HTTP 503.'},
  {chapter: 205, recover: false, failures: ['timeout', 'timeout', 'timeout'], errorMessage: 'Hết thời gian tải ảnh.'},
  {chapter: 206, recover: false, failures: ['403'], errorMessage: 'Máy chủ ảnh trả HTTP 403.'}
]) {
  test(`web image retry and diagnostic for fixture chapter ${chapter}`, async () => {
    const sent = [];
    const attempts = [];
    let acknowledge;
    const port = {
      onMessage: {addListener(listener) { acknowledge = listener; }},
      onDisconnect: {addListener() {}},
      postMessage(frame) {
        sent.push(frame);
        queueMicrotask(() => acknowledge({ok: true}));
      },
      disconnect() {}
    };
    const origin = 'https://images.example';
    const snapshot = {source: `https://reader.example/chapters/${chapter}`, chapter,
      pages: [{url: origin + '/1.jpg', number: 1}, {url: origin + '/2.jpg', number: 2}]};
    const fetch = async (url, options) => {
      if (url.endsWith('/1.jpg')) return new Response(Uint8Array.of(1));
      const outcome = failures[attempts.length];
      attempts.push(options.cache);
      if (outcome === 'timeout') throw new DOMException('The operation timed out.', 'TimeoutError');
      if (outcome) return new Response(null, {status: Number(outcome)});
      return new Response(Uint8Array.of(2));
    };
    let tabAttempts = 0;
    const readTab = async () => {
      tabAttempts++;
      throw new Error('Trình duyệt không đọc được ảnh này từ trang.');
    };
    const chrome = {runtime: {connectNative: () => port}};
    const script = fs.readFileSync(path.join(__dirname, '../mangat_extension/mangadex_tab.js'), 'utf8');
    const tab = vm.runInNewContext(script + '\nMTTab', {URL, AbortSignal, Response, Blob, btoa,
      clearTimeout, setTimeout, chrome, fetch, MT: {sleep: async () => {}}});
    const run = tab.sendImages(snapshot, {}, () => {}, readTab, new Set([origin]));
    if (recover) await run;
    else await assert.rejects(run, {message: errorMessage, imagePage: 2});
    assert.deepEqual(attempts, ['force-cache', ...Array(failures.length + Number(recover) - 1).fill('reload')]);
    assert.deepEqual(sent.filter(frame => frame.kind === 'page').map(frame => frame.number), recover ? [1, 2] : [1]);
    assert.equal(sent[0].chapter, chapter);
    assert.equal(sent.at(-1).kind === 'finish', recover);
    assert.equal(tabAttempts, recover ? 0 : 1);
  });
}

test('guided discovery revisits a dead end with fresh evidence and excludes visited links', async () => {
  const start = 'https://reader.example/comic/12', dead = start + '/empty', archive = start + '/archive';
  const decisions = [];
  const observations = [];
  const chrome = {scripting: {executeScript: async ({args}) => {
    const [,url,,selection,token,excluded] = args;
    if (selection !== null) {
      assert.equal(token, observations.length.toString());
      return [{result: url===archive ? {groups:[{text:'Chapter 1'}]} :
        {open: observations.length===1 ? dead : archive}}];
    }
    observations.push(url);
    if (url===dead) return [{result:{candidates:[]}}];
    if (observations.length===3) assert.ok(excluded.includes(dead));
    return [{result:{token:observations.length.toString(), candidates:[{id:0,kind:url===archive?'use_groups':'open',label:'Archive'}]}}];
  }}};
  const MT = {sendNative: async request => {
    decisions.push(request.candidates[0].kind);
    return {selection:{step:0}};
  }};
  const script = fs.readFileSync(path.join(__dirname,'../mangat_extension/reader_guide.js'),'utf8');
  const guide = vm.runInNewContext(script+'\nMTGuide',{chrome, MT});
  assert.equal((await guide.catalog(1,start)).catalogUrl,archive);
  assert.deepEqual(observations,[start,dead,start,archive]);
  assert.deepEqual(decisions,['open','open','use_groups']);
});
