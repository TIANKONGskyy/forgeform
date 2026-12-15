(()=>{
 if(window.ffFeedback)return;
 const stack='<span class="ff-stack" aria-hidden="true"><i></i><i></i><i></i></span>';
 const pending=new Map();
 let current=null, timer=0, last=-Infinity, gradioDone=null, label='正在处理…';
 function render(){
  let node=document.getElementById('ff-feedback');
  if(!pending.size){if(node)node.hidden=true;return}
  const owner=document.querySelector('dialog[open]')||document.body;
  if(!owner)return;
  if(!node){
   node=document.createElement('div');node.id='ff-feedback';node.setAttribute('role','status');
   node.innerHTML=stack+'<b>铸想</b><span></span>';
  }
  if(node.parentNode!==owner)owner.appendChild(node);
  node.lastElementChild.textContent=Array.from(pending.values()).at(-1);
  node.hidden=false;
 }
 function begin(label){
  const key=Symbol();pending.set(key,label||'正在处理…');
  if(pending.size===1)timer=setTimeout(render,160);
  else if(document.getElementById('ff-feedback')?.hidden===false)render();
  return ()=>{if(!pending.delete(key))return;if(!pending.size)clearTimeout(timer);render()};
 }
 function clicked(e){
  const b=e.target.closest?.('button,[role="button"],summary');
  if(!b||b.disabled||b.getAttribute('aria-disabled')==='true')return;
  b.classList.remove('ff-hit');
  requestAnimationFrame(()=>b.classList.add('ff-hit'));
  setTimeout(()=>b.classList.remove('ff-hit'),480);
  last=performance.now();
  label=({'send_btn':'正在处理需求…','btn_gen':'正在生成图片…','btn_model':'正在准备模型…','btn_stl':'正在导出 STL…'})[b.id]||'正在处理…';
  current=(b.getAttribute('aria-label')||b.textContent||'操作').trim().slice(0,24);
  setTimeout(()=>{current=null},0);
  if(b.id==='send_btn')document.querySelector('.creation-starters')?.removeAttribute('open');
 }
 document.addEventListener('click',clicked,true);
 document.addEventListener('click',e=>{
  const choice=e.target.closest?.('[data-ff-prompt]');
  if(!choice)return;
  const input=document.querySelector('#chat_input textarea');
  const status=document.getElementById('starter-feedback');
  if(!input||input.disabled||input.readOnly)return;
  if(input.value.trim()){
   if(status)status.textContent='输入框里还有内容，请先发送或清空，再选择示例。';
   input.focus();return;
  }
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(input,choice.dataset.ffPrompt);
  input.dispatchEvent(new Event('input',{bubbles:true}));
  input.focus();
  if(status)status.textContent='已填入输入框，可以修改尺寸或描述后发送。';
  input.scrollIntoView({block:'nearest',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
 });
 document.addEventListener('keydown',e=>{
  if(e.key==='Enter'&&!e.isComposing&&!e.shiftKey&&e.target.closest?.('#chat_input')){
   last=performance.now();label='正在处理需求…';
   document.querySelector('.creation-starters')?.removeAttribute('open');
  }
 },true);
 window.ffFeedback={
  begin,
  request(label){return current||window.event?.target?.closest?.('button')?begin(label||(current||'正在处理')+'…'):()=>{}},
  stack
 };
 function mount(){
  const hints={btn_gen:'根据当前需求生成候选图，供后续建模使用',btn_image_only:'只生成图片，保留在作品中',btn_model:'用已选参考图生成三维模型',btn_work:'让本地助手执行当前需求',btn_stl:'导出当前模型的 STL 打印文件',ref_up:'添加本机图片作为参考',send_btn:'发送需求，也可以按 Enter'};
  const applyHints=()=>Object.entries(hints).forEach(([id,title])=>{
   const button=document.getElementById(id);if(button&&!button.title)button.title=title;
  });
  applyHints();
  const spin=document.querySelector('.ws-spin');
  if(spin)spin.innerHTML=stack+'<strong>铸想</strong>';
  if(document.querySelector('.rail')){
   const go=document.getElementById('qs-go');
   if(go){
    const reflect=()=>go.classList.toggle('ff-working',go.disabled&&/检测中|准备中|下载中|安装中|启动中/.test(go.textContent));
    new MutationObserver(reflect).observe(go,{attributes:true,attributeFilter:['disabled'],childList:true,subtree:true});
    reflect();
   }
   return;
  }
  let scheduled=false;
  const poll=()=>{
   scheduled=false;
   applyHints();
   const busy=document.querySelector('.gradio-container :is(.generating,.pending,.loading,.progress-level,[aria-busy="true"]):not([hidden])');
   if(busy&&!gradioDone&&performance.now()-last<4000)gradioDone=begin(label);
   if(!busy&&gradioDone){gradioDone();gradioDone=null}
  };
  new MutationObserver(()=>{
   if(scheduled||(!gradioDone&&performance.now()-last>=4000))return;
   scheduled=true;requestAnimationFrame(poll);
  }).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['class','aria-busy','hidden']});
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount,{once:true});else mount();
})();
