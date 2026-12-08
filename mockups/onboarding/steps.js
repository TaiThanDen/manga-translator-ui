const I={
 check:'<svg class=i viewBox="0 0 24 24"><path d="M5 12l5 5 9-11"/></svg>',
 eye:'<svg class=i viewBox="0 0 24 24"><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
 chip:'<svg class=i viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/></svg>',
 link:'<svg class=i viewBox="0 0 24 24"><path d="M10 14a4 4 0 006 0l3-3a4 4 0 00-6-6l-1 1M14 10a4 4 0 00-6 0l-3 3a4 4 0 006 6l1-1"/></svg>',
 folder:'<svg class=i viewBox="0 0 24 24"><path d="M3 6h6l2 2h10v10a2 2 0 01-2 2H5a2 2 0 01-2-2z"/></svg>',
 puzzle:'<svg class=i viewBox="0 0 24 24"><path d="M10 3h4v3a2 2 0 104 0V3h3v7h-3a2 2 0 100 4h3v7h-7v-3a2 2 0 10-4 0v3H3v-7h3a2 2 0 100-4H3V3z"/></svg>'
};
const P={
 openai:{n:'OpenAI-compatible',d:'DeepSeek, OpenRouter, new-api…',url:'https://api.openai.com/v1',key:true,models:['gpt-4.1-mini','gpt-4.1','deepseek-chat']},
 gemini:{n:'Gemini',d:'Google AI Studio',url:'https://generativelanguage.googleapis.com',key:true,models:['gemini-2.5-flash','gemini-2.5-pro']},
 local:{n:'Chạy trên máy',d:'Ollama, LM Studio',url:'http://localhost:11434/v1',key:false,models:['qwen2.5:14b','gemma3:12b']}
};
const LANGS='<option>Tiếng Việt</option><option>English</option><option>简体中文</option><option>繁體中文</option><option>日本語</option><option>한국어</option><option>Español</option>';
const STEPS=[
 {id:'lang',t:'Chào mừng',s:'Ngôn ngữ',body:()=>`<h1>Chào mừng đến MangaT</h1><p class=sub>Vài bước để bắt đầu dịch chương đầu tiên. Mọi thứ đều đổi được sau trong Cài đặt.</p>
 <div class=row><div class=field><label>Ngôn ngữ giao diện</label><select class=select>${LANGS}</select></div>
 <div class=field><label>Dịch sang</label><select class=select>${LANGS}</select><span class=hint>Chọn sẵn theo ngôn ngữ hệ thống.</span></div></div>`},
 {id:'conn',t:'Kết nối dịch',s:'Provider & API key',skip:true,body:()=>`<h2>Kết nối dịch</h2><p class=sub>Chọn dịch vụ AI để dịch. Key chỉ lưu trên máy này.</p>
 <div class=providers>${Object.entries(P).map(([k,p],i)=>`<button class='prov${i?'':' on'}' data-p=${k}><b>${p.n}</b><span>${p.d}</span></button>`).join('')}</div>
 <div class=field id=fKey><label>API key</label><div class=inwrap><input class=input id=key type=password placeholder='sk-…'><button class=eye id=eye title='Hiện/ẩn'>${I.eye}</button></div></div>
 <div class=field><label>Base URL</label><input class=input id=url value='${P.openai.url}'></div>
 <div class=testrow><button class=btn id=test>Kiểm tra kết nối</button><span id=st class=pill>Chưa kiểm tra</span></div>
 <div class=field><label>Model</label><select class=select id=model disabled><option>Kiểm tra kết nối để tải danh sách</option></select></div>`},
 {id:'dev',t:'Thiết bị',s:'Tự phát hiện',body:()=>`<h2>Thiết bị</h2><p class=sub>MangaT đã tự chọn cấu hình phù hợp với máy của bạn.</p>
 <div class=card><div class=dev-head><div class=ic>${I.chip}</div><div style='flex:1'><b>NVIDIA GeForce RTX 3060 · 12 GB</b><div class=hint>Phát hiện chữ và xóa chữ chạy trên GPU</div></div><span class='pill ok'>GPU (CUDA)</span></div>
 <div class=dev-grid><div><small>Cỡ phát hiện chữ</small><b>1536 px</b></div><div><small>Cỡ xóa chữ</small><b>2048 px</b></div><div><small>Trang mỗi lô</small><b>4</b></div></div>
 <div class=adv id=adv><div class=row><div class=field><label>Thiết bị</label><select class=select><option>GPU (CUDA)</option><option>CPU</option></select></div><div class=field><label>Trang mỗi lô</label><input class=input type=number value=4></div></div></div>
 <div style='margin-top:12px'><button class='btn ghost' id=advb>Tùy chỉnh…</button></div></div><p class=hint style='margin-top:12px'>Có thể đổi sau trong Cài đặt.</p>`},
 {id:'first',t:'Chương đầu tiên',s:'Bắt đầu',body:st=>`<h2>Mở chương đầu tiên</h2><p class=sub>Chọn cách bạn muốn đưa truyện vào MangaT.</p>
 <div class=tiles><button class=tile><span class=ic>${I.link}</span><b>Dán link MangaDex</b><span>Tải và dịch theo chương</span></button><button class=tile><span class=ic>${I.folder}</span><b>Mở thư mục ảnh</b><span>Ảnh trang có sẵn trên máy</span></button><button class=tile><span class=ic>${I.puzzle}</span><b>Cài extension Chrome</b><span>Dịch ngay khi đọc trên web</span></button></div>
 <label class=hint style='font-weight:600'>Tóm tắt</label><ul class=check style='margin-top:8px'>${STEPS.slice(0,3).map((x,i)=>{const k=st.skipped.includes(i)?'skip':st.done.includes(i)?'ok':'';return `<li><span class='m ${k}'>${k=='ok'?'✓':k=='skip'?'!':i+1}</span>${x.t}${k=='skip'?' <span class=hint>— để sau, sẽ hỏi lại khi bấm Dịch chương</span>':''}</li>`}).join('')}</ul>`}
];
const W={
 key:'mangat-onb',st:{cur:0,done:[],skipped:[]},
 init(){const q=new URLSearchParams(location.search);document.documentElement.dataset.theme=q.get('theme')||localStorage.getItem('mangat-theme')||'dark';
  if(q.has('step')){const n=Math.min(+q.get('step')-1,3);this.st={cur:n,done:[...Array(n).keys()],skipped:[]}}else{try{Object.assign(this.st,JSON.parse(localStorage.getItem(this.key)))}catch(e){}}
  this.demo=q.get('demo');
  $('#next').onclick=()=>this.next();$('#back').onclick=()=>this.go(this.st.cur-1);$('#skip').onclick=()=>this.skipStep();
  $('#theme').onclick=()=>{const t=document.documentElement.dataset.theme=='dark'?'light':'dark';document.documentElement.dataset.theme=t;localStorage.setItem('mangat-theme',t)};
  $('#reset').onclick=()=>{localStorage.removeItem(this.key);location.search=''};this.render()},
 save(){localStorage.setItem(this.key,JSON.stringify(this.st))},
 go(i){if(i<0||i>3)return;this.st.cur=i;this.save();this.render()},
 next(){const c=this.st.cur;if(!this.st.done.includes(c))this.st.done.push(c);this.st.skipped=this.st.skipped.filter(x=>x!=c);if(c==3)return this.finish();this.go(c+1);toast('Đã lưu tiến độ')},
 skipStep(){const c=this.st.cur;if(!this.st.skipped.includes(c))this.st.skipped.push(c);this.go(c+1)},
 render(){const s=STEPS[this.st.cur];const b=$('#body');b.innerHTML=s.body(this.st);b.classList.remove('enter');void b.offsetWidth;b.classList.add('enter');
  $('#back').style.visibility=this.st.cur?'visible':'hidden';$('#skip').style.display=s.skip?'':'none';$('#next').textContent=this.st.cur==3?'Hoàn tất':'Tiếp tục';
  this.wire();window.onStep&&onStep(this.st)},
 wire(){const tb=$('#test');if(!tb)return$('#advb')&&($('#advb').onclick=()=>$('#adv').classList.toggle('open'));
  let cur='openai';document.querySelectorAll('.prov').forEach(b=>b.onclick=()=>{document.querySelectorAll('.prov').forEach(x=>x.classList.toggle('on',x==b));cur=b.dataset.p;$('#url').value=P[cur].url;$('#fKey').style.display=P[cur].key?'':'none';$('#st').className='pill';$('#st').textContent='Chưa kiểm tra';const m=$('#model');m.disabled=true;m.innerHTML='<option>Kiểm tra kết nối để tải danh sách</option>'});
  $('#eye').onclick=()=>{const k=$('#key');k.type=k.type=='password'?'text':'password'};
  const ok=()=>{$('#st').className='pill ok';$('#st').innerHTML=I.check+' Đã kết nối · '+P[cur].models.length+' model';const m=$('#model');m.disabled=false;m.innerHTML=P[cur].models.map(x=>`<option>${x}</option>`).join('')};
  tb.onclick=()=>{if(P[cur].key&&!$('#key').value.trim()){$('#st').className='pill err';$('#st').textContent='Thiếu API key';return}$('#st').className='pill';$('#st').innerHTML='<span class=spin></span> Đang kết nối…';setTimeout(ok,900)};
  if(this.demo=='connected'){$('#key').value='sk-demo-••••••••••';ok()}},
 finish(){this.save();toast('Thiết lập xong — sẵn sàng dịch');window.onFinish&&onFinish()}
};
function $(s){return document.querySelector(s)}
function toast(m){const t=$('#toast');t.textContent=m;t.classList.add('show');clearTimeout(t._h);t._h=setTimeout(()=>t.classList.remove('show'),1600)}
addEventListener('DOMContentLoaded',()=>W.init());
