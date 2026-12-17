const $=id=>document.getElementById(id);let selected='',lastScan=0,lastAction=null,launchPending=false,models=[],scanData=null,jobBusy=false;
const jobIsBusy=status=>status==='running'||status==='cancelling'||status==='pausing'||status==='queued';
const desktopMode = new URLSearchParams(location.search).get('desktop') === '1';
if (desktopMode) document.body.classList.add('desktop-mode');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function toast(s){$('toast').textContent=s;$('toast').hidden=false;clearTimeout(window.toastTimer);window.toastTimer=setTimeout(()=>$('toast').hidden=true,6500)}
async function api(path,data){
 const automatic=['status','hardware','ping'].includes(path);
 const done=automatic?null:window.ffFeedback?.request(path==='extreme/preview'?'正在检查可释放的资源…':undefined);
 const controller=new AbortController();
 // UAC dialogs can stay open longer than an ordinary request.
 const slow=data!==undefined&&['extreme/apply','extreme/restore'].includes(path);
 const timeout=setTimeout(()=>controller.abort(),data===undefined?30000:slow?300000:120000);
 try{
  const r=await fetch('/api/'+path,{method:data===undefined?'GET':'POST',cache:'no-store',signal:controller.signal,headers:{'Content-Type':'application/json','X-Studio-Token':window.STUDIO_TOKEN},body:data===undefined?undefined:JSON.stringify(data)});
  let j;
  try{j=await r.json()}catch(_){throw Error('服务返回异常，请检查操作记录后重试（HTTP '+r.status+'）')}
  if(!r.ok)throw Error(j.error||'请求失败（HTTP '+r.status+'）');return j;
 }catch(e){
  if(e.name==='AbortError')throw Error(data===undefined?'服务响应超时，请稍后重试':'提交结果暂未确认，请先查看操作记录，避免重复执行');
  throw e;
 }finally{clearTimeout(timeout);done?.()}
}
// Session-only activity. Never store payloads, model paths, or API responses.
const activity=[];
const pendingActions=new Set();
let settingsEdited=false, catalogLoaded=false, catalogLoading=false, saving=false;
let lastJobState='';
let quickPending=false;
function renderActivity(){
  const filter=$('ops-filter').value.trim().toLowerCase();
  const rows=activity.filter(row=>row.text.toLowerCase().includes(filter));
  $('ops-items').innerHTML=rows.map(row=>'<div class="op-entry"><time>'+esc(row.time)+'</time><span>'+esc(row.text)+'</span></div>').join('') ||
    '<div class="empty">'+(filter?'没有匹配的记录':'当前窗口还没有任务记录')+'</div>';
}
function recordActivity(text){
  activity.unshift({text,time:new Date().toLocaleTimeString('zh-CN',{hour12:false})});
  activity.length=Math.min(activity.length,80);
  if(!$('ops').hidden)renderActivity();
}
function observeJob(j){
  const key=[j.kind,j.label,j.status].join('|');
  if(key===lastJobState)return;
  lastJobState=key;
  if(j.status==='idle')return;
  const labels={queued:'等待中',running:'进行中',pausing:'正在暂停',paused:'已暂停',done:'已完成',failed:'未完成',cancelling:'正在取消',cancelled:'已取消'};
  recordActivity((j.label||j.kind||'本机任务')+' · '+(labels[j.status]||j.status));
}
$('ops-filter').addEventListener('input',renderActivity);
$('ops-refresh').onclick=async e=>{
  const btn=e.currentTarget;
  btn.disabled=true;
  try{await poll(); renderActivity(); if(!window.connectionError)toast('进度已刷新');}
  finally{btn.disabled=false;}
};
function filterCatalog(){
  const filter=$('model-filter').value.trim().toLowerCase();
  const cards=[...$('catalog').querySelectorAll('.catalog-item')];
  let count=0;
  for(const card of cards){
    card.hidden=!card.textContent.toLowerCase().includes(filter);
    if(!card.hidden)count++;
  }
  $('model-count').textContent=filter?'匹配 '+count+' / '+cards.length+' 个模型':'共 '+cards.length+' 个模型';
}
$('model-filter').addEventListener('input',filterCatalog);
function locationChanged(){
  return !!scanData && $('model-root').value.trim()!==(scanData.model_root||'').trim();
}
function syncControls(){
  const pathChanged=locationChanged();
  $('root-hint').textContent=pathChanged?'保存位置已更改，请重新检测后再安装。':'';
  $('install').disabled=jobBusy||!selected||pathChanged||pendingActions.has('install');
  $('save-config').disabled=jobBusy||saving||!catalogLoaded;
  $('qs-go').disabled=jobBusy||quickPending||!window.__qs;
  for(const name of ['scan','runtime','launch','cancel','pause','resume']){
    if(pendingActions.has(name))$(name).disabled=true;
  }
}
$('model-root').addEventListener('input',syncControls);
$('settings').addEventListener('input',()=>{
  settingsEdited=true;
  $('save-result').textContent='尚未保存';
});
function page(id){
  const labels={overview:'工作台',setup:'安装与环境',models:'模型与配置',version:'版本与更新',create:'创作空间',assets:'作品库',perform:'动作工坊',gaussian:'视频转 3D 高斯',ops:'操作记录'};
  if(!Object.prototype.hasOwnProperty.call(labels,id)) return;
  document.querySelectorAll('.page').forEach(e=>e.hidden=e.id!==id);
  document.querySelectorAll('.rail button[data-page]').forEach(e=>{
    const current=e.dataset.page===id;
    e.classList.toggle('active',current);
    if(current) e.setAttribute('aria-current','page');
    else e.removeAttribute('aria-current');
  });
  $('breadcrumb').textContent=labels[id];
  const gs=$('gaussian-frame');
  if(id==='gaussian'){
    const q=(location.hash.split('?')[1]||'');
    if(q||!gs.getAttribute('src'))gs.src='/perform/gaussian.html'+(q?'?'+q:'');
  }
  const stage=$('perform-frame');
  if(id==='perform'&&!stage.getAttribute('src'))stage.src='/perform/index.html';
  if(id!=='perform'&&stage.getAttribute('src'))stage.contentWindow.postMessage('stop-stage',location.origin);
  if(id==='ops')renderActivity();
  if(id==='models'){if(!settingsEdited&&!catalogLoading)catalog();refreshDelModel();if(typeof refreshKeys==='function')refreshKeys();}
  if(id==='overview'){hwStart();}else{hwStop();}
  if(id==='assets'){syncAssetsFrame();}
  else if(document.body.classList.contains('xm-on'))releaseAssetViewer();
  if(id==='create'){autoEnterCreate();}
  window.scrollTo(0,0);
}
document.querySelectorAll('[data-page]').forEach(b=>b.addEventListener('click',event=>{
  event.preventDefault();
  const id=b.dataset.page;
  window.__ffAutoWorkspace=true;
  if(location.hash!=='#'+id)history.pushState({},'', '#'+id);
  page(id);
}));
// 深链接挪到文件末尾再执行。
// ★ 2026-11-16 事故：这段原来放在这里（第 8 行），而 `page()` 会调 hwStop()，
//   `HW` 是后面才 `const` 声明的 —— 带 #create / #setup 打开时直接抛
//   "Cannot access 'HW' before initialization"，**后面所有按钮的 onclick 都没绑上**，
//   用户看到的就是"点检测环境、点打开创作空间都没反应"。
$('theme').onclick=()=>{
  document.body.classList.toggle('light');
  const theme=document.body.classList.contains('light')?'light':'dark';
  localStorage.setItem('forgeform-theme',theme);
  for(const id of ['workspace','assets-frame']){
    const frame=$(id);
    if(frame&&frame.contentWindow&&frame.getAttribute('src')){
      try{frame.contentWindow.postMessage({type:'forgeform-theme',theme},new URL(frame.src).origin)}catch(_){}
    }
  }
};
if(localStorage.getItem('forgeform-theme')==='light')document.body.classList.add('light');
// 2026-11-16：用户反馈"点了没反应"。原来的 action() 只在 catch 里 toast，
// 成功路径**什么反馈都没有** —— 而检测环境/启动创作空间都可能几秒到几十秒
// （或者本来就已经就绪，瞬间完成），界面上看起来就像没点。现在：
//   · 立刻把按钮置灰 + 顶栏写"正在…" + toast 一句，让点击必有回显
//   · 出错时把错误同时写进顶栏和 toast（不再只有一个转瞬即逝的提示）
const ACTION_LABEL={scan:'检测环境',runtime:'安装基础环境',install:'安装所选方案',
  launch:'打开创作空间',cancel:'取消任务',pause:'暂停下载',resume:'继续安装',keys:'密钥操作',calibrate:'校准本机耗时',
  location:'安装位置',firstrun:'一键开始',cloud:'云端配置',update:'更新铸想'};
async function action(name,data={},btn=null){
  if(pendingActions.has(name))return;
  pendingActions.add(name);
  const label=ACTION_LABEL[name]||name;
  const old=btn?btn.textContent:'';
  if(btn){btn.disabled=true;btn.setAttribute('aria-busy','true');btn.textContent=label+'中…'}
  toast('正在提交 · '+label);
  try{$('top-status').textContent=label+'中…'}catch(e){}
  try{
    const r=await api(name,data);
    if(!['cancel','pause'].includes(name))lastAction={name,data};
    recordActivity(label+' · 已提交');
    await poll();
    toast(label+' · 已提交');
    return r;
  }catch(e){
    const msg=label+'失败：'+(e&&e.message||e);
    recordActivity(label+' · 提交失败');
    if(name==='launch')launchPending=false;
    toast(msg);
    try{$('top-status').textContent='操作失败'}catch(_){}
    throw e;
  }finally{
    pendingActions.delete(name);
    if(btn){
      btn.removeAttribute('aria-busy');
      btn.disabled=jobBusy && ['scan','runtime','launch','install','version-update'].includes(btn.id);
      btn.textContent=old||'确定';
    }
    syncControls();
  }
}
for(const name of ['scan','runtime','install','cancel','pause','resume','launch']){
  $(name).onclick=ev=>{
    if(name==='install'&&(!selected||locationChanged()))return;
    if(name==='launch')launchPending=true;
    const data=name==='scan'?{model_root:$('model-root').value.trim()}:
      name==='install'?{key:selected,llm:$('install-llm').value}:{};
    action(name,data,ev.currentTarget).catch(()=>{ /* action displays the error */ });
  };
}
function renderScan(s){if(!s||s.scanned_at===lastScan)return;lastScan=s.scanned_at;scanData=s;selected=s.profiles.some(p=>p.key===s.default&&p.fits)?s.default:'';$('install-llm').innerHTML='<option value="">按方案自动选择 / 复用已有服务</option>'+(s.llm_choices||[]).map(c=>`<option value="${esc(c.model)}" ${c.fits?'':'disabled'}>${esc(c.label)} · ${c.size_gb} GB${c.fits?'':' · 资源不足'}</option>`).join('');$('model-root').value=s.model_root;const h=s.hardware;$('hardware').innerHTML=[['显卡',h.gpu_name||'未检测到 NVIDIA',`${h.vram_gb} GB 显存 · 空闲 ${h.vram_free_gb} GB`],['系统内存',`${h.ram_gb} GB`,h.ram_available_gb==null?'加载峰值需额外余量':`当前可用 ${h.ram_available_gb} GB`],['可用磁盘',`${h.disk_free_gb} GB`,'按模型保存位置检测'],['CUDA',h.cuda_driver_max?'驱动支持 '+h.cuda_driver_max:'未检测到',h.cuda_toolkit?'工具包 '+h.cuda_toolkit:'未检测到本地工具包'],['已有环境',s.frameworks.filter(f=>f.alive).length+' 个','只读探测，不预热模型']].map(([a,b,c])=>`<article><small>${esc(a)}</small><strong>${esc(b)}</strong><p>${esc(c)}</p></article>`).join('');$('frameworks').innerHTML=s.frameworks.map(f=>`<span class="${f.alive?'found':''}" title="${esc(f.detail||f.note)}">${f.alive?'●':'○'} ${esc(f.label)}${f.alive&&f.model_count&& !f.key.startsWith('comfyui')?' · '+f.model_count+' 个模型':''}</span>`).join('')+(s.frameworks||[]).filter(f=>f.key==='diffusers'&&f.note).map(f=>`<p class="framework-warning">${esc(f.note)}</p>`).join('');const checks=$('configured-checks');if(checks)checks.remove();const report=document.createElement('div');report.id='configured-checks';report.innerHTML=(s.configured||[]).map(c=>`<p class="muted">${esc(c.stage)} · ${esc(c.model)} · ${esc(c.detail)}</p>`).join('');$('frameworks').after(report);$('scan-time').textContent=s.cached?'已复用上次检测，资源已刷新':'刚刚检测';$('plans').innerHTML=s.profiles.map(p=>`<button class="plan ${p.key===selected?'selected':''}" aria-pressed="${p.key===selected}" data-plan="${esc(p.key)}" ${!p.fits?'disabled':''}><span class="tag">${p.key===s.default?'推荐方案':p.fits?'可选方案':'当前不适合'}</span><h3>${esc(p.name)}</h3><p>${esc(p.desc)}</p><div class="size">${p.download_gb} <small>GB 下载</small></div><p>${esc(p.reason)}</p>${(p.quant_hints||[]).map(h=>`<div class="hint">${esc(h.model)} · ${esc(h.quant)}${h.offload?' / 内存卸载':''}<br>预计显存 ${h.vram_need_gb} GB · 内存 ${h.ram_need_gb} GB${h.fits?'':' · 资源需复核'}</div>`).join('')}</button>`).join('')||'<div class="empty">没有找到可用方案。可在模型与配置中接入已有服务。</div>';$('plans').querySelectorAll('[data-plan]').forEach(b=>b.onclick=()=>{selected=b.dataset.plan;$('plans').querySelectorAll('.plan').forEach(p=>{p.classList.toggle('selected',p===b);p.setAttribute('aria-pressed',String(p===b))});syncControls();installationEstimate()});$('install').disabled=jobBusy||!selected;installationEstimate();}
async function catalog(){
  catalogLoading=true;
  catalogLoaded=false;
  syncControls();
  try{const s=await api('catalog');models=s.models;if(!settingsEdited) { for(const [id,kind] of [['image','image'],['mesh','3d']]){const e=$(id);const current=s.config.stages[kind]?.default_model||'';const options=models.filter(p=>p.kind===kind);e.innerHTML='<option value="">保持当前模型</option>'+options.map(p=>`<option value="${esc(p.id)}" ${p.unavailable_reason?'disabled':''}>${esc(p.label)}${p.unavailable_reason?' · 暂不可用':''}${p.installed?' · 本地已有':''}</option>`).join('');if(options.some(p=>p.id===current))e.value=current;e.onchange=()=>{$(id+'_path').value=options.find(p=>p.id===e.value)?.path||''};e.onchange();}$('mode').value=s.config.backend.mode||'auto';$('mode').dispatchEvent(new Event('change',{bubbles:true}));} $('catalog').innerHTML=models.map(p=>`<div class="catalog-item"><b>${esc(p.label)}</b><p class="${p.installed?'installed':''}">${p.unavailable_reason?esc(p.unavailable_reason):p.installed?'本地已有':'待安装'} · ${esc(p.kind)}</p><p>${esc(p.path||p.repo)}</p></div>`).join('');filterCatalog();catalogLoaded=true;
  }catch(e){toast(e.message)}
  finally{catalogLoading=false;syncControls()}
}
$('settings').onsubmit=async e=>{e.preventDefault();
  if(saving||jobBusy||!catalogLoaded)return;
  saving=true;syncControls();
  $('save-config').textContent='保存中…';
  $('save-result').textContent='';
  settingsEdited=false;
  try{const r=await api('config',{mode:$('mode').value,quant:$('quant').value,image:$('image').value,'3d':$('mesh').value,image_path:$('image_path').value,'3d_path':$('mesh_path').value,llm:$('llm').value,endpoint:$('endpoint').value});$('save-result').textContent=settingsEdited?'仍有改动尚未保存':r.message;
    recordActivity('模型配置 · 已保存');toast('配置已保存')
  }catch(e){settingsEdited=true;$('save-result').textContent=e.message;toast(e.message)}
  finally{saving=false;$('save-config').textContent='保存配置';syncControls()}
};
// A live process is not yet a listening Gradio service. Probe its real
// config before assigning iframe.src; browsers fire iframe load even for an
// error page, so an early assignment otherwise leaves a permanently blank tab.
function releaseAssetViewer(){
  const target=$('assets-frame');
  if(target && target.dataset.appBase && $('assets').hidden){
    target.hidden=true;
    target.removeAttribute('src');
    delete target.dataset.appBase;
  }
}
function syncAssetsFrame(){
  const source=$('workspace'), target=$('assets-frame'), empty=$('assets-empty');
  if(!source || !target || !source.dataset.appBase){if(empty)empty.hidden=false;return;}
  const theme=document.body.classList.contains('light')?'light':'dark';
  const url=source.dataset.appBase+'/?__theme='+theme+'&__view=assets&__embed=1';
  if(target.dataset.appBase!==source.dataset.appBase){target.src=url;target.dataset.appBase=source.dataset.appBase;}
  target.hidden=false;empty.hidden=true;
}
let workspaceProbing = false;
let autoEnterTried = false;
// ★ 2026-12-09：点「创作空间」就等于要用它 —— 不再先弹一个"打开创作空间"的按钮。
//   环境没装好时不动（那种情况该去「安装与环境」），装好了就自动起本地服务。
async function autoEnterCreate(){
  if (autoEnterTried || launchPending) return;
  autoEnterTried = true;
  try{
    const s = await api('status');
    if (s.ready) return;
    if (!s.runtime_ready) return;
    launchPending = true;
    await action('launch',{});
  }catch(_e){ launchPending = false; }
}
let wsMisses = 0;
async function syncWorkspace(s) {
  const frame = $('workspace'), empty = $('create-empty'), wrap = $('ws-wrap');
  if (!frame || !empty || !wrap) return;
  if (!s.ready) {
    // A single 0.65s identity-probe timeout must not tear down a working
    // iframe. Allow three consecutive misses (~4.5s) before detaching.
    if (frame.getAttribute('src') && wsMisses < 3) { wsMisses++; return; }
    wsMisses = 0;
    if (frame.getAttribute('src')) {
      frame.removeAttribute('src');
      delete frame.dataset.appBase;
      frame.hidden = true; wrap.hidden = true; empty.hidden = false;
    }
    return;
  }
  wsMisses = 0;
  const base = String(s.app_url || '').replace(/\/+$/, '');
  if (!base || (frame.getAttribute('src') && frame.dataset.appBase === base) || workspaceProbing) return;
  workspaceProbing = true;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2500);
  try {
    const response = await fetch(base + '/config', {cache: 'no-store', signal: controller.signal});
    if (!response.ok) return;
    const config = await response.json();
    if (!Array.isArray(config.components) || !Array.isArray(config.dependencies)) return;
    const theme = document.body.classList.contains('light') ? 'light' : 'dark';
    const url = base + '/?__theme=' + theme + '&__embed=1';
    frame.dataset.appBase = base;
    if (!$('assets').hidden) syncAssetsFrame();
    if (window.__wsWait) window.__wsWait(url);
    frame.src = url;
    frame.hidden = false; wrap.hidden = false; empty.hidden = true;
    launchPending = false;
  } catch (_) {
    // Keep the launch state visible; the next status poll will retry.
  } finally {
    clearTimeout(timer);
    workspaceProbing = false;
  }
}
function downloadProgress(j){
  const size=Number(j.size_mb), done=Number(j.downloaded_mb), speed=Number(j.speed_mbps);
  if(!j.file || !Number.isFinite(size) || size<=0 || !Number.isFinite(done) || done<0) return null;
  const percent=Math.max(0,Math.min(100,Number.isFinite(Number(j.percent)) ? Number(j.percent) : done/size*100));
  const eta=Number(j.eta_sec);
  const etaText=Number.isFinite(eta)&&eta>0 ? ` · 此文件约剩 ${Math.ceil(eta/60)} 分钟` : '';
  return {percent, detail:`最近报告文件：${done.toFixed(0)} / ${size.toFixed(0)} MB · ${Number.isFinite(speed)&&speed>=0 ? speed.toFixed(2)+' MB/s' : '速度未知'}${etaText}`};
}
function parallelDownloadInfo(j){
  // These are file counts and names reported by the downloader, not a byte
  // total or an estimate of remaining installation time.
  if(!Array.isArray(j.download_active)) return null;
  const names=j.download_active.filter(name=>typeof name==='string' && name.length>0);
  const count=value=>Number.isInteger(value) && value>=0 ? value : null;
  const done=count(j.download_completed), total=count(j.download_total), failed=count(j.download_failed), preparing=count(j.download_preparing);
  if(!names.length && !(total>0) && !(failed>0) && !(preparing>0)) return null;
  const parts=[];
  if(done!==null && total!==null) parts.push(preparing===0 ? `已完成 ${done} / ${total} 个文件` : `已完成 ${done} / 已知 ${total} 个文件`);
  else if(done!==null) parts.push(`已完成 ${done} 个文件`);
  if(failed!==null && failed>0) parts.push(`失败 ${failed} 个文件`);
  parts.push(`正在处理 ${names.length} 个文件`);
  if(preparing>0) parts.push(`正在读取 ${preparing} 个模型清单，文件总数可能增加`);
  else if(preparing===null) parts.push('文件清单状态未知，总数可能增加');
  return {summary:parts.join(' · '), names};
}
function renderInstallTasks(j){
  const box=$('install-tasks'); if(!box)return;
  const tasks=Array.isArray(j.install_tasks)?j.install_tasks:[];
  box.hidden=!tasks.length;
  const label={waiting:'等待中',running:'进行中',done:'已完成',failed:'未完成'};
  box.replaceChildren(...tasks.map(task=>{const row=document.createElement('div');row.className='install-task';
    const name=document.createElement('span');name.textContent=String(task.label||'')+(task.detail?' · '+String(task.detail):'');
    const state=document.createElement('b');state.textContent=label[task.state]||'等待中';
    row.append(name,state);return row;}));
  if(Array.isArray(j.chat_downloads)) j.chat_downloads.forEach(model=>{
    const row=document.createElement('div');row.className='install-task';
    const name=document.createElement('span');name.textContent='对话模型：'+String(model);
    const state=document.createElement('b');state.textContent='下载中';row.append(name,state);box.append(row);
  });
}
function renderDownload(j){
  const card=$('download'), parallel=$('parallel-download');
  const dl=j.status==='running' ? downloadProgress(j) : null;
  const info=j.status==='running' ? parallelDownloadInfo(j) : null;
  card.hidden=!dl&&!info;
  const head=card.querySelector('.download-head'), track=card.querySelector('.download-track');
  head.hidden=!dl; track.hidden=!dl; $('download-detail').hidden=!dl;
  if(dl){$('download-name').textContent=j.file;$('download-pct').textContent=dl.percent.toFixed(1)+'%';$('download-detail').textContent=dl.detail;$('download-bar').style.width=dl.percent+'%';}
  parallel.hidden=!info;
  if(info){
    const summary=document.createElement('div'); summary.className='parallel-summary'; summary.textContent='模型文件下载：'+info.summary;
    const list=document.createElement('ul'); list.className='parallel-files';
    info.names.forEach(name=>{const item=document.createElement('li'); item.textContent=name; list.append(item);});
    parallel.replaceChildren(summary,list);
  }else parallel.replaceChildren();
}
let pollPending=null;
async function poll(){
  if(pollPending)return pollPending;
  pollPending=readStatus();
  try{return await pollPending}finally{pollPending=null}
}
async function readStatus(){try{const s=await api('status'),j=s.job;window.connectionError=false;
  if(typeof s.extreme_active==='boolean')window.syncExtreme?.(s.extreme_active);
  jobBusy=jobIsBusy(j.status);observeJob(j);
  const showJob=$('show-job'); if(showJob) showJob.hidden=j.status==='idle';
  try{if(launchPending&&!s.ready){const el=document.querySelector('#create-empty p');if(el)el.textContent='创作空间正在启动（约 10-20 秒，首次加载更久）…'}}catch(_){}
  await syncWorkspace(s);
      if (s.ready && !window.__ffAutoWorkspace) {
        const ov = document.getElementById('overview');
        if (ov && !ov.hidden) { window.__ffAutoWorkspace = true; page('create'); }
      }
      renderScan(s.snapshot);$('top-status').textContent=jobBusy?(j.status==='cancelling'?'正在取消，等待任务退出':j.label):s.runtime_ready?'环境已安装':'待准备环境';$('job').hidden=j.status==='idle'&&!s.install_session;$('pause').hidden=j.status!=='running'||j.kind!=='install';$('resume').hidden=jobBusy||!s.install_session;if(j.status==='idle'&&s.install_session){j.label='上次安装中断，可继续安装';}$('job-title').textContent=j.label;$('job-kind').textContent=({running:'正在进行',cancelling:'正在取消，等待任务退出',pausing:'正在暂停，等待任务退出',paused:'已暂停',done:'完成',failed:'未完成 · 可重试',cancelled:'已取消'})[j.status]||'';$('logs').textContent=j.logs.join('\n');$('cancel').hidden=!jobBusy;$('cancel').disabled=j.status!=='running';$('cancel').textContent=j.status==='cancelling'?'正在取消…':'取消任务';if(j.total){$('progress').max=j.total;$('progress').value=j.step;$('job-step').textContent=`已完成 ${j.step} / ${j.total} 个步骤`}else{$('progress').removeAttribute('value');$('job-step').textContent=jobBusy?'正在处理，详细记录会持续更新。':''}
// 下载中的文件级进度：只显示"第几步"时，30 GB 的模型看着像卡死
if($('version-update')) $('version-update').disabled=jobBusy||!versionAvailable;if(lastAction?.name==='update'&&j.status==='done'){versionAvailable=false;versionRestartPending=true;$('update-badge').hidden=true;$('version-update').disabled=true;$('version-message').textContent='更新完成，请关闭并重新打开铸想。';}renderInstallTasks(j);renderDownload(j);for(const id of ['scan','runtime','launch','qs-go']){const button=$(id);if(button)button.disabled=jobBusy;}$('install').disabled=jobBusy||!selected;if(j.status==='failed'||j.status==='cancelled'){launchPending=false;if(lastAction&&!$('retry')){const b=document.createElement('button');b.id='retry';b.textContent='重试此任务';b.onclick=()=>{if(lastAction)action(lastAction.name,lastAction.data)};$('job').append(b)}}else $('retry')?.remove();syncControls()}catch(e){$('top-status').textContent='连接中断';if(!window.connectionError){toast('本地服务连接中断，请重新打开启动程序');window.connectionError=true}}}

// 2026-12-07: one-click uninstall (ForgeForm + its venv/models + the Ollama/ComfyUI
// pieces it installed). Confirmation is required because it deletes data.
//
// 2026-12-07 (v4.6.9): show WHICH install directory is about to be removed.
// Two copies can be present at once -- D:\ForgeForm (the installed one) and
// D:\ForgeForm-oss (the dev tree used to build the next version). Uninstalling
// from the wrong Studio silently "deletes the other one" and the user sees
// "删除失败" because the tree they were looking at is untouched. Asking the
// server for the real root first removes the guesswork.
document.querySelector('#version-uninstall')?.addEventListener('click', async () => {
  const btn = document.querySelector('#version-uninstall');
  const msg = document.querySelector('#version-message');
  let root = '';
  let total = '';
  try {
    const plan = await api('uninstall-plan');
    if (plan && plan.root) root = String(plan.root);
    if (plan && typeof plan.total_gb === 'number') total = plan.total_gb.toFixed(2);
  } catch (e) {
    // 拿不到清单不影响继续卸载，但要明说：用户至少知道自己点的是哪个界面
    if (msg) msg.textContent = '（未能读取卸载清单，仍将继续）';
  }
  const sizeLine = total ? `\n占用：约 ${total} GB` : '';
  const ok = confirm(
    `确定要卸载铸想吗？\n\n` +
    `将卸载：${root || '（本界面所在的安装目录）'}${sizeLine}\n\n` +
    `会删除：铸想本体、它装的 Python 环境与模型、它拉取的 Ollama/ComfyUI 组件。\n` +
    `不会动：你自己指定的外部 ComfyUI 目录、其它工具在用的模型。`
  );
  if (!ok) return;
  const removeOllama = confirm('是否一并删除铸想拉取的 Ollama 模型？（点“取消”则保留模型）');
  btn.disabled = true; btn.textContent = '正在卸载…';
  try {
    const res = await api('uninstall', { remove_ollama_models: removeOllama });
    if (msg) msg.textContent = (res && res.message) || '卸载任务已开始，请稍候。';
  } catch (e) {
    if (msg) msg.textContent = '卸载失败：' + (e && e.message || e);
  } finally {
    btn.disabled = false; btn.textContent = '一键卸载';
  }
});
poll();setInterval(()=>{if(!document.hidden)poll()},1500);

// ── 删除：单模型 / 整个铸想 ──
// 都走"先看清单再删"：purge-plan 显示要删什么、多大；删除前 confirm 一次。
async function refreshDelModel(){
  try{
    const s = await api('catalog');
    const sel = $('del-model');
    if(!sel) return;
    const installed = (s.models||[]).filter(m => m.installed);
    sel.innerHTML = installed.length
      ? installed.map(m => `<option value="${esc(m.id)}">${esc(m.label)}（${esc(m.kind)}）</option>`).join('')
      : '<option value="">没有已安装的铸想模型</option>';
  }catch(e){}
}

$('del-model-go')?.addEventListener('click', async () => {
  const id = $('del-model')?.value;
  if(!id){ $('del-model-msg').textContent = '没有可删的模型'; return; }
  if(!confirm(`删除模型「${id}」的本地权重？\n只删铸想目录下的文件，ComfyUI 的共享权重不动。\n删除后要重新下载才能用。`)) return;
  $('del-model-msg').textContent = '正在删除…';
  try{
    const r = await api('remove', {id});
    $('del-model-msg').textContent = r.ok ? `已删除，释放 ${r.freed_gb} GB` : (r.error || '删除失败');
    await refreshDelModel();
    await catalog();
  }catch(e){ $('del-model-msg').textContent = '删除失败：' + e.message; }
});

$('purge-inspect')?.addEventListener('click', async () => {
  try{
    const plan = await api('purge-plan');
    const box = $('purge-plan');
    $('purge-total').textContent = `共 ${plan.total_gb} GB`;
    box.innerHTML = plan.items.length
      ? plan.items.map(i => `<div class="purge-item"><b>${esc(i.label)}</b>
          <span>${i.size_gb} GB</span>
          <small>${esc(i.note || '')}</small>
          <code>${esc(i.path)}</code></div>`).join('')
      : '<p class="muted">没有可删的内容。</p>';
  }catch(e){ toast('读取失败：' + e.message); }
});

$('purge-all')?.addEventListener('click', async () => {
  const ok = confirm(
    '删除铸想在本机生成的全部数据？\n\n' +
    '包含：Python 环境(.venv)、铸想下的模型权重、生成结果、日志、对话组存档、配置文件。\n' +
    '不含：ComfyUI 及其权重、仓库源码本身。\n\n' +
    '删除后无法恢复，需要重新安装。确定继续？'
  );
  if(!ok) return;
  const twice = prompt('再确认一次：输入 删除 两个字');
  if(twice !== '删除'){ toast('已取消'); return; }
  await action('purge', {scope: 'all'});
});

function installationEstimate(){
  const plan=scanData?.profiles.find(p=>p.key===selected);
  const choice=scanData?.llm_choices?.find(c=>c.model===$('install-llm').value);
  if(!plan){$('install-estimate').textContent='';return}
  let size=plan.download_gb;
  if(choice){
    size-=plan.downloads.filter(d=>d.kind==='llm').reduce((n,d)=>n+d.gb,0);
    size+=choice.size_gb;
    if(!plan.downloads.some(d=>d.plugin==='ollama'))size+=0.7;
  }
  $('install-estimate').textContent=`当前组合预计下载 ${size.toFixed(2)} GB（卡片为默认组合）`;
}
$('install-llm').onchange=installationEstimate;
$('show-job')?.addEventListener('click',()=> $('job')?.scrollIntoView({behavior:'smooth',block:'start'}));

// ── 硬件实时监控（overview 页）──────────────────────────────
// 每 2 秒拉 /api/hardware。monitor.py 那边维护滚动历史，这里只负责画。
const HW = { timer: 0, shown: false };
const HW_COL = { gpu: '#9ce4da', vram: '#8fb8f0', ram: '#c4a8f0', cpu: '#f0c48f' };

function spark(id, series, color, max) {
  const cv = $(id);
  if (!cv || !series || !series.length) return;
  const dpr = Math.min(devicePixelRatio || 1, 2);
  const w = cv.clientWidth || 300;
  const h = cv.clientHeight || 44;
  if (cv.width !== w * dpr) { cv.width = w * dpr; cv.height = h * dpr; }
  const g = cv.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const n = series.length;
  const hi = max || Math.max(...series, 1);
  g.beginPath();
  series.forEach((v, i) => {
    const x = n === 1 ? w : (i / (n - 1)) * w;
    const y = h - 2 - (Math.min(v, hi) / hi) * (h - 6);
    i ? g.lineTo(x, y) : g.moveTo(x, y);
  });
  g.strokeStyle = color;
  g.lineWidth = 1.6;
  g.lineJoin = 'round';
  g.stroke();
  // 面积填充
  g.lineTo(w, h);
  g.lineTo(0, h);
  g.closePath();
  g.fillStyle = color + '18';
  g.fill();
}

function setText(id, v) { const el = $(id); if (el && el.textContent!==String(v)) el.textContent = v; }

function localAdvice(vram,ram,free,gpu){
 const cuda=!!gpu && !/radeon|intel|apple/i.test(gpu);
 const enough=cuda && vram>=5.5 && ram>=15;
 const full=enough && vram>=7.5 && ram>=23;
 const mid=enough && vram>=7.5;
 const brain=ram<8?'内置尺寸指令':full&&vram>=15?'Qwen3.5 9B':mid&&ram>=20?'Qwen3.5 4B':ram>=15?'Qwen3.5 2B':'Qwen3.5 0.8B';
 const tier=full?'本地全流程':enough?'分阶段运行':'轻量创作';
 const image=full?'SD 1.5 / SD-Turbo（实验·需权重）':enough?'SD 1.5 · 512 px':cuda&&vram>=3.5&&ram>=12?'Tiny-SD · 实验（需权重）':'CPU 几何预览';
 const mesh=enough?'Hunyuan3D 2mini':'CPU 尺寸建模';
 let tip=full?'先生成一张参考图，确认轮廓后再建模。低步数草图可先下载权重后试用 SD-Turbo。':enough?'6 GB 显存或 16 GB 内存属于实验配置。建议每次一张，生图后释放缓存再建模。':'优先用尺寸建模。复杂造型建议导入参考图，在显存更充足的设备完成。';
 if(enough&&free!=null&&free<4)tip='当前可用显存不足 4 GB。先释放空闲模型缓存，或使用尺寸建模。';
 return {brain,tier,image,mesh,tip};
}
$('copy-dim')?.addEventListener('click',async()=>{
 const done=window.ffFeedback?.begin('复制指令…');
 try{await navigator.clipboard.writeText($('local-command').textContent);toast('已复制，在创作空间粘贴并发送即可');}
 catch{const range=document.createRange();range.selectNodeContents($('local-command'));const selection=getSelection();selection.removeAllRanges();selection.addRange(range);toast('已选中指令，请复制');}
 finally{done?.()}
});
let hardwarePending=null;
async function hardware(){
  if(hardwarePending)return hardwarePending;
  hardwarePending=readHardware();
  try{return await hardwarePending}finally{hardwarePending=null}
}
async function readHardware() {
  let s;
  try {
    s = await api('hardware');
  } catch (e) {
    // 别静默失败：面板得能看出是"取不到"还是"没数据"
    setText('hw-stamp', '采集失败：' + (e && e.message ? e.message : e));
    return;
  }
  if (!s || !s.ok) {
    setText('hw-stamp', (s && s.error) ? ('采集失败：' + s.error) : '没有数据');
    return;
  }
  HW.shown = true;

  // GPU
  setText('hw-gpu-name', (s.gpu_model || '—').replace(/^Tesla |^NVIDIA /, ''));
  setText('hw-gpu-util', s.gpu ?? '—');
  setText('hw-gpu-temp', s.gpu_temp ?? '—');
  setText('hw-gpu-power', (s.gpu_power_w ?? '—') + ' / ' + (s.gpu_power_limit_w ?? '—'));
  spark('hw-gpu-spark', s.gpu_hist, HW_COL.gpu, 100);

  // 显存
  const vu = s.vram_used_gb == null ? null : Number(s.vram_used_gb);
  const vt = s.vram_total_gb == null ? null : Number(s.vram_total_gb);
  const vp = vt ? Math.round(vu / vt * 100) : 0;
  setText('hw-vram-used', vu == null ? '—' : vu.toFixed(1));
  setText('hw-vram-total', vt == null ? '—' : vt.toFixed(0));
  setText('hw-vram-frac', vt == null || vu == null ? '—' : vp + '%');
  setText('hw-vram-note', vt == null || vu == null ? '暂不可用' : vp > 85 ? '接近上限' : '余量 ' + (vt - vu).toFixed(1) + ' GB');
  spark('hw-vram-spark', s.vram_hist, HW_COL.vram, vt || 32);
  $('hw-vram-spark')?.closest('.hw-card')?.classList.toggle('warn', vp > 90);

  // 内存
  const ru = Number(s.ram_used_gb || 0);
  const rt = Number(s.ram_total_gb || 0);
  if(rt>0){
    const advice=localAdvice(vt||0,rt,vt&&vu!=null?vt-vu:null,s.gpu_model);
    for(const [key,val] of Object.entries(advice))if($('local-'+key)?.textContent!==val)setText('local-'+key,val);
  }
  const rp = rt ? Math.round(ru / rt * 100) : 0;
  setText('hw-ram-used', ru.toFixed(1));
  setText('hw-ram-total', rt.toFixed(0));
  setText('hw-ram-frac', rp + '%');
  setText('hw-ram-note', rp > 85 ? '接近上限' : '余量 ' + (rt - ru).toFixed(1) + ' GB');
  spark('hw-ram-spark', s.ram_hist, HW_COL.ram, rt || 32);
  $('hw-ram-spark')?.closest('.hw-card')?.classList.toggle('warn', rp > 90);

  // CPU
  setText('hw-cpu-name', (s.cpu_model || '—').replace(/\s*(Processor|CPU)\s*$/i, ''));
  setText('hw-cpu-util', s.cpu ?? '—');
  setText('hw-cpu-cores', s.cpu_cores ?? '—');
  setText('hw-cpu-freq', s.cpu_freq_mhz ?? '—');
  spark('hw-cpu-spark', s.cpu_hist, HW_COL.cpu, 100);

  setText('hw-stamp', new Date().toLocaleTimeString('zh-CN', { hour12: false }));
}

function hwStart() {
  if (HW.timer || document.hidden || document.body.classList.contains('xm-on')) return;
  hardware();
  HW.timer = setInterval(hardware, 2000);
}
function hwStop() {
  if (HW.timer) { clearInterval(HW.timer); HW.timer = 0; }
}

hwStart();   // 首屏就是 overview，直接开监控（必须在 const HW 之后，否则 TDZ）

let versionAvailable=false,versionChecking=false,versionRestartPending=false;
async function checkVersion(manual=false){
  if(versionChecking||versionRestartPending)return;
  versionChecking=true;
  const btn=$('version-check'), msg=$('version-message'), badge=$('update-badge');
  btn.disabled=true;
  if(manual)msg.textContent='正在检查版本…';
  try{
    const r=await api('version');
    if(versionRestartPending)return;
    if(!r.ok)throw Error(r.error||'请检查网络后重试');
    $('version-current').textContent='v'+(r.current||'未知');
    versionAvailable=!!r.newer;
    badge.hidden=!versionAvailable;
    badge.title=versionAvailable?'发现新版本 v'+r.latest:'';
    $('version-update').disabled=!versionAvailable||jobBusy;
    msg.textContent=versionAvailable?'发现新版本 v'+r.latest+'，可以点击更新。':'已经是最新版本 v'+r.current+'。';
  }catch(e){if(manual)msg.textContent='检查失败：'+e.message;}
  finally{versionChecking=false;btn.disabled=false;}
}
$('version-check')?.addEventListener('click',()=>checkVersion(true));
// Background checks never delay startup or install. Network failures are silent.
setTimeout(()=>checkVersion(false),1200);
setInterval(()=>checkVersion(false),6*60*60*1000);
window.addEventListener('online',()=>checkVersion(false));
$('version-update')?.addEventListener('click',async()=>{
  if(!versionAvailable||jobBusy)return;
  if(!confirm('现在更新铸想？请先保存作品并关闭创作空间。更新完成后需要重新启动。'))return;
  $('version-message').textContent='正在更新，请查看下方任务记录。';
  try{await action('update',{},$('version-update'));}catch(e){$('version-message').textContent='更新失败：'+e.message;}
});

let memoryCleanupEnabled=false,memoryCleanupKnown=false;
async function refreshMemoryCleanup(){
  const button=$('memory-cleanup-toggle'), msg=$('memory-cleanup-msg'); if(!button)return;
  button.disabled=true;
  try{const r=await api('memory-cleanup'); memoryCleanupEnabled=!!r.enabled; memoryCleanupKnown=true;
    button.textContent=memoryCleanupEnabled?'关闭自动清理':'启用自动清理';
    msg.textContent=memoryCleanupEnabled?'已开启 · 直连模型每次运算结束后执行':'未开启';
    button.disabled=false;
  }catch(e){memoryCleanupKnown=false;button.textContent='重新读取设置';msg.textContent='读取失败：'+e.message;button.disabled=false;}
}
$('memory-cleanup-toggle')?.addEventListener('click',async()=>{
  if(!memoryCleanupKnown){await refreshMemoryCleanup();return;}
  const enabled=!memoryCleanupEnabled;
  if(enabled&&!confirm('启用后，铸想会在直连模型每次运算结束时释放模型和缓存，下一次加载可能变慢。是否启用？'))return;
  try{const r=await api('memory-cleanup',{enabled}); await refreshMemoryCleanup(); $('memory-cleanup-msg').textContent=r.message;}
  catch(e){$('memory-cleanup-msg').textContent='设置失败：'+e.message;}
});
refreshMemoryCleanup();

// ══ API 密钥管理（生成 / 撤销 / 删除）══
// 安全点：
//   · 明文只在 issue 的响应里出现一次，本函数只把它写进 DOM 一次，不缓存、不写外部
//   · 列表里永远不显示明文
//   · 删除/撤销都要二次确认（删除不可恢复）
async function refreshKeys(){
  const box = $('key-list');
  if(!box) return;
  try{
    const s = await api('keys');
    const rows = s.keys || [];
    if(s.weak){
      $('key-msg').textContent = '⚠️ 当前加密后端是弱兜底（非 Windows），密钥只做了掩码，不是真加密。';
    }
    if(!rows.length){
      box.innerHTML = '<p class="muted">还没有密钥。填个备注，点「生成密钥」。</p>';
      return;
    }
    box.innerHTML = `<div class="key-table">${
      rows.map(k=>{
        const state = k.revoked ? '已撤销' : (k.expired ? '已过期' : '有效');
        const cls = (k.revoked||k.expired) ? 'muted' : '';
        return `<div class="key-row ${cls}" data-id="${esc(k.id)}">
          <code>${esc(k.id)}</code>
          <span class="key-label">${esc(k.label||'—')}</span>
          <span class="key-state">${state}</span>
          <span class="key-meta">${esc(k.expires_at||'永久')} · ${k.calls} 次${k.last_ip?' · '+esc(k.last_ip):''}</span>
          <span class="key-ops">
            ${(!k.revoked && !k.expired) ? `<button data-op="revoke" data-id="${esc(k.id)}">撤销</button>` : ''}
            <button class="danger" data-op="delete" data-id="${esc(k.id)}">删除</button>
          </span>
        </div>`;
      }).join('')
    }</div>`;
  }catch(e){ box.innerHTML = '<p class="muted">读取失败：'+esc(e.message||e)+'</p>'; }
}

$('key-issue')?.addEventListener('click', async ()=>{
  if(!$('key-ttl').reportValidity())return;
  $('key-issue').disabled=true;
  const label = ($('key-label')?.value || '').trim() || 'default';
  const ttl = parseInt($('key-ttl')?.value || '90', 10);
  $('key-msg').textContent = '正在生成…';
  try{
    const r = await api('keys', {action:'issue', label, ttl});
    $('key-new').innerHTML = `已生成（<b>只显示这一次</b>，请现在复制）：<br><code class="key-plain">${esc(r.token)}</code><br><span class="muted">id ${esc(r.id)} · 有效至 ${esc(r.expires_at||'永久')}</span>`;
    $('key-msg').textContent = '';
    $('key-label').value = '';
    refreshKeys();
  }catch(e){ $('key-msg').textContent = '生成失败：'+(e.message||e); }
  finally{$('key-issue').disabled=false;}
});

$('key-list')?.addEventListener('click', async (ev)=>{
  const btn = ev.target.closest('button[data-op]');
  if(!btn) return;
  const id = btn.dataset.id, op = btn.dataset.op;
  if(op === 'revoke'){
    if(!confirm(`撤销 ${id}？\n撤销后立刻无法调用，但记录保留（便于查谁调用过）。`)) return;
  } else {
    if(!confirm(`删除 ${id}？\n记录会从本机彻底消失，不可恢复。`)) return;
  }
  btn.disabled = true;
  try{
    await api('keys', {action: op, id});
    $('key-msg').textContent = op === 'revoke' ? '已撤销' : '已删除';
    refreshKeys();
  }catch(e){ $('key-msg').textContent = '操作失败：'+(e.message||e); btn.disabled = false; }
});

refreshKeys();

// ══ 一键开始：先显示这台机器现在能干什么，再一键落到最快路径 ══
async function refreshQuick(){
  const box = $('qs-stages'), sub = $('qs-sub');
  if(!box) return;
  try{
    const s = await api('firstrun');
    const st = s.stages || {};
    const order = [['chat','对话'],['image','出图'],['mesh','建模']];
    box.innerHTML = order.map(([k,label])=>{
      const v = st[k] || {};
      return `<span class="qs-chip ${v.ready?'on':''}">${v.ready?'✓':'✗'} ${label}
        <em>${esc((v.how||'').slice(0,42))}</em></span>`;
    }).join('');
    // Match firstrun.auto(): an incomplete image-only or mesh-only route is
    // not a complete one-click generation path.
    const fastest = (s.candidates||[]).find(c=>c.ok && c.key!=='ui-only' &&
      Array.isArray(c.stages) && c.stages.includes('image') && c.stages.includes('mesh'));
    if(fastest){
      sub.textContent = fastest.gb > 0
        ? `最快路径：${fastest.name}（要下载约 ${fastest.gb} GB）`
        : `最快路径：${fastest.name}（0 下载，直接可用）`;
    }else{
      sub.textContent = '没有完整的出图和建模方案，一键开始将只打开界面；可在「安装与环境」中配置模型。';
    }
    window.__qs = s;
    const go=$('qs-go');
    if(go)syncControls(); if(go)go.textContent=fastest?(fastest.gb>0?'下载并开始':'开始创作'):'打开界面';
  }catch(e){ sub.textContent = '检查失败：' + (e.message||e); }
}

$('qs-go')?.addEventListener('click', async ()=>{
  const btn = $('qs-go'), msg = $('qs-msg');
  if(quickPending)return;
  quickPending=true;btn.disabled=true;
  msg.textContent = '正在配置…';
  try{
    const r = await api('firstrun', {mode:'auto', launch:true});
    const healed = (r.healed||[]).map(h=>`${h.stage}: ${h.from} → ${h.to}`).join('；');
    if(r.download_started){
      // 下载已经开起来了 —— 就地显示进度，别让用户再去别的页面点一次
      msg.textContent = `${r.name}：开始下载约 ${r.gb} GB，界面现在就能用`;
      quickPending=false;jobBusy=true;pollQuickDownload();
      return;
    }
    msg.textContent = r.need_download
      ? `${r.name}：要下载约 ${r.gb} GB`
      : `已用「${r.name}」启动${healed ? ' · 自动修正 '+healed : ''}`;
    if(!r.need_download){
      setTimeout(()=>{ location.hash='#create'; location.reload(); }, 900);
    }else{
      quickPending=false;btn.disabled=false;
    }
  }catch(e){
    quickPending=false;
    msg.textContent = '失败：' + (e.message||e);
    btn.disabled = false;
  }
});

// 下载进度就地显示；下完自动应用配置并进入创作空间
let _qsTimer = null;
function pollQuickDownload(){
  const msg = $('qs-msg');
  clearInterval(_qsTimer);
  _qsTimer = setInterval(async ()=>{
    try{
      const s = await api('status'), j = s.job || {};
      if(j.status === 'pausing'){msg.textContent = '正在暂停，等待任务退出…'; return;}
      if(j.status === 'cancelling'){
        msg.textContent = '正在取消，等待任务退出…';
        return;
      }
      if(j.status === 'running' || j.status === 'queued'){
        const dl=downloadProgress(j);
        const info=parallelDownloadInfo(j);
        msg.textContent = info ? `${j.label||'正在安装'} · ${info.summary}` : dl ? `${j.label||'正在安装'} · 最近文件 ${dl.percent.toFixed(0)}%（并非总进度）` : `${j.label||'正在安装'} · 进度请查看详细记录`;
        return;
      }
      clearInterval(_qsTimer);
      if(j.status !== 'done'){
        msg.textContent = j.status === 'paused' ? '已暂停，可点击继续安装' : j.status === 'cancelled' ? '下载已取消' : '安装失败：' + (j.label || '查看安装日志');
        const b = $('qs-go'); if(b) b.disabled = false;
        return;
      }
      msg.textContent = '安装完成，正在打开创作空间…';
      setTimeout(()=>{ location.hash='#create'; location.reload(); }, 1000);
    }catch(e){ /* 轮询失败继续等下一轮 */ }
  }, 2500);
}

refreshQuick();

// ══ 连接自检 ══
// 用户反馈"点了没反应"，一半情况其实是**页面和 Studio 失联了**（服务被关、
// 或换了个端口）。这里周期性探活，一旦断了就在顶栏明说，而不是让按钮静默失效。
let _pingFails = 0;
let pingPending=false;
async function ping(){
  if(pingPending)return;
  pingPending=true;
  try{
    await api('ping');
    _pingFails = 0;
    document.body.classList.remove('offline');
    return true;
  }catch(e){
    if(++_pingFails >= 2){
      document.body.classList.add('offline');
      try{ $('top-status').textContent = '与 Studio 断开 · 请刷新或重启'; }catch(_){}
    }
    return false;
  }finally{pingPending=false}
}
ping(); setInterval(()=>{if(!document.hidden&&!pollPending)ping()},5000);
document.addEventListener('visibilitychange',()=>{
  if(document.hidden){hwStop();return}
  poll();
  if(!$('overview').hidden)hwStart();
});

// ══ 创作空间加载遮罩 ══
// iframe 里是 Gradio，首屏要 10–20 秒且默认是浅灰骨架 —— 用户看到一片灰就以为
// "点了没反应"。这里盖一层自家深色遮罩，等 iframe 的 load 事件再撤；
// 超过 40 秒还没好就把"在新窗口打开"露出来（有时嵌在 iframe 里被浏览器限制）。
(function(){
  const w = document.getElementById('ws-wrap');
  const f = document.getElementById('workspace');
  const box = document.getElementById('ws-loading');
  const hint = document.getElementById('ws-hint');
  const open = document.getElementById('ws-open');
  if(!w || !f || !box) return;
  let timer = null;
  f.addEventListener('load', ()=>{
    if(!f.getAttribute('src')) return;
    box.hidden = true;
    if(timer){ clearTimeout(timer); timer = null; }
  });
  window.__wsWait = function(url){
    w.hidden = false;
    box.hidden = false;
    hint.textContent = '';
    open.hidden = true;
    if(desktopMode)open.textContent='重新载入创作空间';
    open.onclick = ()=>{if(desktopMode){window.__wsWait(url);f.src=url;hint.textContent='正在重试…';}else window.open(url || f.getAttribute('src'), '_blank', 'noopener')};
    f.hidden = false;
    if(timer) clearTimeout(timer);
    timer = setTimeout(()=>{
      if(!box.hidden){
        hint.textContent = desktopMode
          ? '加载比平时慢，请稍候；也可以返回工作台检查环境。'
          : '加载比平时慢（这机器首次启动会读模型）。可以直接在新窗口打开。';
        open.hidden = false;
      }
    }, 40000);
  };
})();

// 深链接（放到最后执行）：#models / #setup / #create 直接落到对应页
(function(){
  try{
    const h=(location.hash||'').replace('#','').split('?')[0];
    if(h)window.__ffAutoWorkspace=true;
    page(['overview','setup','models','create','assets','perform','gaussian','ops','version'].includes(h) ? h : 'overview');
    window.addEventListener('popstate',()=>{
      const raw=location.hash.slice(1)||'overview';
      page(['overview','setup','models','create','assets','perform','gaussian','ops','version'].includes(raw.split('?')[0]) ? raw.split('?')[0] : 'overview');
    });
  }catch(e){ console.warn('deep-link skipped', e); }
})();

/* Round selection controls with a readable fan; the native select remains the source of truth. */
(function(){
  let openMenu=null;
  function close(){if(!openMenu)return;openMenu.panel.remove();openMenu.trigger.setAttribute('aria-expanded','false');openMenu=null;}
  function selectedText(select){return select.selectedOptions[0]?.textContent?.trim()||'请选择';}
  function enhance(select){
    if(select.dataset.ffFan==='1'||select.multiple)return;
    select.dataset.ffFan='1'; select.classList.add('ff-native-select'); select.tabIndex=-1; select.setAttribute('aria-hidden','true');
    const wrap=document.createElement('span'); wrap.className='ff-select-control'; select.before(wrap); wrap.append(select);
    const trigger=document.createElement('button'); trigger.type='button';trigger.className='ff-select-trigger';trigger.setAttribute('aria-haspopup','listbox');trigger.setAttribute('aria-expanded','false');
    const icon=document.createElement('span');icon.className='ff-select-icon';icon.textContent='⌄';icon.setAttribute('aria-hidden','true');
    const text=document.createElement('span');text.className='ff-select-text';trigger.append(icon,text);wrap.append(trigger);
    const sync=()=>{text.textContent=selectedText(select);trigger.disabled=select.disabled;trigger.setAttribute('aria-label',(select.closest('label')?.childNodes[0]?.textContent?.trim()||'选择')+'：'+text.textContent)};
    new MutationObserver(sync).observe(select,{childList:true,subtree:true,attributes:true,attributeFilter:['disabled','selected','label']});select.addEventListener('change',sync);sync();
    trigger.addEventListener('click',()=>{
      if(openMenu?.trigger===trigger){close();return} close();sync();
      const overlay=document.createElement('div');overlay.className='ff-fan-overlay';
      const panel=document.createElement('div');panel.className='ff-fan-panel';panel.setAttribute('role','listbox');panel.setAttribute('aria-label',trigger.getAttribute('aria-label'));
      const options=[...select.options];const list=document.createElement('div');list.className=options.length<=6?'ff-fan-options':'ff-fan-options ff-fan-list';
      options.forEach((option,i)=>{const item=document.createElement('button');item.type='button';item.className='ff-fan-option';item.setAttribute('role','option');item.setAttribute('aria-selected',String(option.selected));item.disabled=option.disabled;item.textContent=option.textContent;
        if(options.length<=6){const angle=(options.length===1?0:-55+110*i/(options.length-1))*Math.PI/180;item.style.setProperty('--fan-x',(Math.cos(angle)*72)+'px');item.style.setProperty('--fan-y',(Math.sin(angle)*145)+'px');}
        item.onclick=()=>{select.selectedIndex=i;select.dispatchEvent(new Event('input',{bubbles:true}));select.dispatchEvent(new Event('change',{bubbles:true}));close();trigger.focus()};list.append(item)});
      const title=document.createElement('strong');title.className='ff-fan-title';title.textContent=select.closest('label')?.childNodes[0]?.textContent?.trim()||'选择';
      const dismiss=document.createElement('button');dismiss.type='button';dismiss.className='ff-fan-close';dismiss.textContent='×';dismiss.setAttribute('aria-label','关闭选择');dismiss.onclick=()=>{close();trigger.focus()};
      panel.append(title,dismiss,list);overlay.append(panel);document.body.append(overlay);overlay.onclick=e=>{if(e.target===overlay)close()};trigger.setAttribute('aria-expanded','true');openMenu={panel:overlay,trigger};(list.querySelector('[aria-selected="true"]:not(:disabled)')||list.querySelector('button:not(:disabled)')||dismiss).focus();
    });
  }
  document.addEventListener('keydown',e=>{if(!openMenu)return;
    if(e.key==='Escape'){const t=openMenu.trigger;close();t.focus();return}
    if(!['Tab','ArrowDown','ArrowUp','Home','End'].includes(e.key))return;
    const buttons=[...openMenu.panel.querySelectorAll(e.key==='Tab'?'button:not(:disabled)':'.ff-fan-option:not(:disabled)')];
    if(!buttons.length)return;
    e.preventDefault();
    const i=buttons.indexOf(document.activeElement), n=buttons.length;
    const next=e.key==='Home'?0:e.key==='End'?n-1:(i+(e.key==='ArrowUp'||e.shiftKey?-1:1)+n)%n;
    buttons[next].focus();
  });
  function scan(){document.querySelectorAll('select').forEach(enhance)}
  scan();new MutationObserver(scan).observe(document.body,{childList:true,subtree:true});
})();


// Preview tokens bind confirmation to the windows that the user actually saw.
(()=>{
 const trigger=$('extreme'), dialog=$('extreme-dialog');
 if(!trigger||!dialog)return;
 const body=$('xm-body'), yes=$('xm-yes'), cancel=$('xm-cancel'), error=$('xm-error');
 const gb=n=>(n/1073741824).toFixed(2)+' GB';
 let busy=false, plan=null, active=false, serial=0;
 function sync(s){
  active=s.active;
  trigger.dataset.on=String(active);
  trigger.querySelector('small').hidden=!active;
  document.body.classList.toggle('xm-on',active);
  if(active){hwStop();releaseAssetViewer();}
  else if(!$('overview').hidden) hwStart();
 }
 function waiting(flag){
  busy=flag;
  yes.disabled=cancel.disabled=$('xm-x').disabled=flag;
  body.inert=flag;
  error.hidden=true;
 }
 function fail(e){
  waiting(false);
  error.hidden=false;
  error.textContent=e.message;dialog.scrollTop=dialog.scrollHeight;
  // A failed restore can be retried from the same dialog; only an apply
  // failure before activation has nothing to confirm.
  yes.hidden=!active;
  if(active) yes.textContent='重试退出';
  cancel.textContent='关闭';
 }
 function preview(s){
  plan=s;
  const rows=s.apps.map(a=>{
   const kind=a.kind==='folder'?'文件夹窗口':a.kind==='tray'?(a.count?'后台 / 托盘':'无窗口 · 需勾选直接结束'):'应用窗口';
   const mb=Math.round(a.rss/1048576);
   return '<label><input type="checkbox"'+(a.kind==='tray'?'':' checked')+' data-app="'+esc(a.id)+'"><span>'+
    esc(a.kind==='folder'?'资源管理器':a.name)+'<em>'+kind+
    (a.count>1?' · '+a.count+' 个窗口':'')+'</em></span><small>'+(a.kind==='folder'?'保留桌面':mb>=1024?gb(a.rss):mb+' MB')+'</small></label>';
  });
  body.innerHTML='<div class="xm-stat">当前可用内存<strong>'+gb(s.available)+'</strong></div>'+
   '<p>请先保存文件并结束传输。勾选的应用将收到关闭请求，请处理应用弹出的保存提示。</p>'+
   '<div class="xm-row"><b id="xm-count"></b>'+(s.apps.length?'<button id="xm-all">取消全选</button>':'')+'</div>'+
   (rows.length?'<div class="xm-list xm-apps">'+rows.join('')+'</div>':'<p>当前没有可关闭的应用。</p>')+
   (s.apps.some(a=>a.can_quit_tray)?'<div id="xm-tray-warning"><label><input type="checkbox" id="xm-quit-tray">直接结束仍驻留托盘的已选应用</label><p id="xm-tray-names"></p></div>':'')+
   (s.services?.length?
    '<div class="xm-row"><b id="xm-service-count"></b><button id="xm-services-all">取消全选</button></div>'+
    '<p>勾选服务后会申请管理员权限，取消授权不会关闭应用。服务影响所有用户，重启后按原设置启动。通知、投屏等功能可能暂时中断。</p>'+
    '<div class="xm-list xm-services">'+s.services.map(v=>'<label><input type="checkbox" checked data-service="'+esc(v.name)+'"><span>'+esc(v.title)+' <small>'+esc(v.name)+'</small><em>'+esc(v.impact)+'</em></span></label>').join('')+'</div>':
    '<p>'+(s.services?'当前没有可临时停止的自动启动服务，无需管理员授权。':'请重新启动新版铸想，以加载服务清单。')+'</p>')+
   (s.effects.length?'<label><input id="xm-effects" type="checkbox" checked>暂时关闭 Windows 界面动画</label><p>'+s.effects.map(esc).join('、')+'</p>':'')+
   (s.background.length?'<label><input id="xm-bg" type="checkbox" checked>回收后台驻留内存，不退出程序</label><p>'+s.background.map(esc).join('、')+'</p>':'')+
   '<label><input id="xm-cache" type="checkbox" checked>释放空闲建模缓存，下一次生成可能较慢</label>'+
   '<p>保留铸想、系统与安全服务、终端、远程连接和模型进程。'+(s.desktop?'':'网页版保留浏览器，桌面版可关闭浏览器。')+'暂停硬件轮询并释放隐藏的作品库预览。回收后台驻留内存可能让开始菜单、搜索或输入法短暂卡顿，稍后会自动恢复。退出模式或重启后恢复临时设置，应用可随时手动重开。</p>';
  const boxes=[...body.querySelectorAll('[data-app]')];
  const update=()=>{
   const count=boxes.filter(b=>b.checked).length;
   $('xm-count').textContent='关闭应用与窗口 · '+count+'/'+boxes.length;
   if($('xm-tray-warning')){
    const names=s.apps.filter((a,i)=>a.can_quit_tray&&boxes[i].checked).map(a=>a.name);
    $('xm-tray-warning').hidden=!names.length;
    $('xm-tray-names').textContent=[...new Set(names)].join('、')+'。仅限没有可见窗口的程序；不勾选“直接结束”，这些应用会被跳过。通话、同步或下载可能中断，未保存内容可能丢失。';
    $('xm-quit-tray').checked=false;
   }
   if($('xm-all'))$('xm-all').textContent=count===boxes.length?'取消全选':'全选';
  };
  if($('xm-all'))$('xm-all').onclick=()=>{
   const check=boxes.some(b=>!b.checked);
   boxes.forEach(b=>b.checked=check);update();
  };
  boxes.forEach(b=>b.onchange=update);update();
  const services=[...body.querySelectorAll('[data-service]')];
  if(services.length){
   const toggle=$('xm-services-all');
   const refresh=()=>{
    const n=services.filter(b=>b.checked).length;
    $('xm-service-count').textContent='临时停止 Windows 服务 · '+n+'/'+services.length;
    toggle.textContent=n===services.length?'取消全选':'全选';
   };
   toggle.onclick=()=>{
    const check=services.some(b=>!b.checked);
    services.forEach(b=>b.checked=check);refresh();
   };
   services.forEach(b=>b.onchange=refresh);refresh();
  }
  yes.textContent='确定';yes.hidden=false;
 }
 function report(s){
  const r=s.result;
  body.innerHTML='<div class="xm-stat">可用内存<strong>'+gb(r.before)+' → '+gb(r.after)+'</strong></div>'+
   '<b>已开启极致模式</b><p>已发送 '+r.sent.length+' 个应用的关闭请求。内存读数会随系统负载变化。</p>'+
   (r.closed?.length?'<p>已退出 · '+r.closed.map(esc).join('、')+'</p>':'')+
   (r.remaining?.length?'<p>仍在运行 · '+r.remaining.map(esc).join('、')+'。请检查是否有保存提示或托盘图标。</p>':'')+
   (r.skipped.length?'<p>未授权直接结束、窗口已变化或无法关闭，已跳过 '+r.skipped.map(esc).join('、')+'</p>':'')+
   (r.services?.length?'<p>已停止 '+r.services.map(esc).join('、')+'。退出时可能再次请求管理员权限。</p>':'')+
   (r.pending?.length?'<p>正在等待停止 '+r.pending.map(esc).join('、')+'</p>':'')+
   (r.unchanged?.length?'<p>状态变化或系统未允许，已跳过 '+r.unchanged.map(esc).join('、')+'</p>':'')+
   r.notes.map(n=>'<p>'+esc(n)+'</p>').join('')+
   '<p>可随时手动重开应用。退出会恢复临时停止的服务、动画和工作台监控，不会重开已关闭的应用。</p>';
  yes.textContent='退出极致模式';yes.hidden=false;cancel.textContent='完成';
 }
 trigger.onclick=async()=>{
  const id=++serial;
  plan=null;yes.hidden=true;cancel.textContent='取消';error.hidden=true;
  body.textContent='正在检查可关闭的窗口和可用内存…';dialog.showModal();cancel.focus();
  try{
   const s=await api('extreme/preview',{});
   if(!dialog.open||id!==serial)return;
   sync({active:!!s.active});if(active)report(s);else preview(s);
  }catch(e){if(id===serial)fail(e)}
 };
 dialog.oncancel=e=>{if(busy)e.preventDefault()};
 dialog.onclose=()=>{serial++;plan=null;body.textContent=''};
 cancel.onclick=$('xm-x').onclick=()=>{if(!busy)dialog.close()};
 yes.onclick=async()=>{
  if(busy||(!active&&!plan))return;
  waiting(true);
  try{
   if(active){
    yes.textContent='正在恢复…';
    sync(await api('extreme/restore',{}));
    recordActivity('已退出极致模式');dialog.close();toast('已恢复工作台和临时系统设置');
   }else{
    const services=[...body.querySelectorAll('[data-service]:checked')].map(b=>b.dataset.service);
    yes.textContent=services.length?'等待授权与释放…':'正在释放…';
    const s=await api('extreme/apply',{ticket:plan.ticket,confirm:true,
     apps:[...body.querySelectorAll('[data-app]:checked')].map(b=>b.dataset.app),
     quit_tray:!!$('xm-quit-tray')?.checked,background:!!$('xm-bg')?.checked,services,
     effects:!!$('xm-effects')?.checked,cache:$('xm-cache').checked});
    sync(s);report(s);recordActivity('已开启极致模式');dialog.scrollTop=0;
   }
   waiting(false);if(dialog.open)cancel.focus();
  }catch(e){fail(e)}
 };
 window.syncExtreme=on=>{if(!dialog.open && !busy && on!==active)sync({active:on})};
 api('extreme/status',{}).then(s=>{if(!serial&&s.active)sync(s)}).catch(()=>{});
})();

/* 2026-12-06：双击快捷方式后自动把创作空间拉起来。
 * 原来的流程是「打开 Studio → 还得点一次『打开创作空间』」，
 * 用户以为程序没启动成功。这里在页面加载 1.2 秒后自动请求一次启动；
 * 已经在跑（s.ready）就什么都不做。
 */
(() => {
  if (window.__ffAutoLaunched) return;
  window.__ffAutoLaunched = true;
  let tried = false;
  async function autoLaunch() {
    // Isolated unit tests run this snippet without the page's $ helper.
    if (typeof $ === 'function') {
      const gaussian = $('gaussian');
      if (gaussian && !gaussian.hidden) return;
    }
    if (tried || (typeof launchPending!=='undefined'&&launchPending)) return;
    try {
      const r = await fetch('/api/status', {cache: 'no-store'});
      if (!r.ok) throw Error('状态读取失败');
      const s = await r.json();
      if (s.ready || (typeof launchPending!=='undefined'&&launchPending)) { tried = true; return; }
      if (jobIsBusy(s.job?.status)) { setTimeout(autoLaunch, 10000); return; }
      if (!s.runtime_ready) return;
      tried = true;
      const res = await fetch('/api/launch', {
        method: 'POST',
        headers: {'X-Studio-Token': window.STUDIO_TOKEN || '', 'Content-Type': 'application/json'},
        body: '{}',
      });
      if (!res.ok) {
        const details = await res.json().catch(() => ({}));
        console.log('[auto] 创作空间启动失败:', details.error || res.status);
      }
    } catch (e) {
      console.log('[auto] 启动请求失败:', e && e.message);
    }
  }
  setTimeout(autoLaunch, 1200);
})();
