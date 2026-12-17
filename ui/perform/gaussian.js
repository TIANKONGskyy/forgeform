import {splatViewer} from './splat.js';
const $=id=>document.getElementById(id);
const status=s=>$('status').textContent=s;
const movie=$('movie'), file=$('file'), history=$('history');
let viewer,key='',active='',busy=false,source='',fallback='',sequence=0,latest='',timer;
let referenceURL='',refIndex=0,comparing=false;
function theme(){document.body.classList.toggle('light',parent.document.body.classList.contains('light'))}
theme();
new MutationObserver(theme).observe(parent.document.body,{attributes:true,attributeFilter:['class']});
async function request(url,body,headers={}){
  const response=await fetch('/api/gaussian/'+url,{method:body?'POST':'GET',body,cache:'no-store',
    headers:{'X-Studio-Token':parent.STUDIO_TOKEN,...headers}});
  if(!response.ok)throw Error((await response.json()).error||'请求失败');
  return response;
}
function show(which){
  movie.pause();
  if(which!=='cloud')exitCompare();
  $('angle').hidden=which!=='cloud';
  $('coverage').hidden=which!=='cloud'||!$('coverage').textContent;
  for(const id of ['placeholder','cloud','movie','fallback'])$(id).hidden=id!==which;
  $('reference').hidden=true;
  $('orbit').hidden=which!=='cloud';
  $('compare').hidden=which!=='cloud'||!referenceURL;
  $('compare-note').hidden=true;
}
function exitCompare(){
  if(!comparing)return;
  comparing=false;
  $('reference').hidden=true;
  $('compare').textContent='原图对照';
  $('compare-note').hidden=true;
  $('angle').hidden=false;
  $('coverage').hidden=!$('coverage').textContent;
}
function lock(on){
  busy=on;
  for(const id of ['start','duration','quality','file','mark'])$(id).disabled=on;
  $('mark').disabled=on||!movie.duration;
  $('build').disabled=on||!file.files.length;
  $('build').textContent=on?'正在重建…':'开始重建';
  $('progress').hidden=$('cancel').hidden=!on;
}
function failure(e){status(e.message||String(e))}
async function load(id){
  if(!id)return;
  const seq=++sequence;
  try{
    const meta=await (await request(id+'/report.json')).json();
    const data=await (await request(id+'/scene.splat')).arrayBuffer();
    let reference=null;
    // Old results predate reference.jpg; skip the request instead of a 404.
    if(meta.reference_image)try{reference=await (await request(id+'/reference.jpg')).blob()}catch(e){}
    if(seq!==sequence)return;
    key=id;history.value=id;
    refIndex=meta.reference??0;
    URL.revokeObjectURL(referenceURL);
    referenceURL=reference?URL.createObjectURL(reference):'';
    $('reference').src=referenceURL;
    comparing=false;
    const gaps=meta.gaps_percent;
    $('coverage').textContent=gaps?.['-40']!=null?
      '原始场景未覆盖比例　−40° '+gaps['-40']+'%　+40° '+gaps['40']+'% · 补缝只影响预览':'';
    $('exports').hidden=false;
    $('metrics').textContent=meta.width+' × '+meta.height+' · '+meta.points.toLocaleString()+' 个高斯 · '+meta.frames+' 个机位 · '+meta.device.toUpperCase()+' · 留出视角 '+meta.psnr+' dB';
    try{
      show('cloud');
      viewer??=splatViewer($('cloud'),$('seek'),$('reset'));
      viewer(data,meta);
      if(!busy)status('拖动改变视角，滚轮缩放，滑动机位查看拍摄路径。');
    }catch(e){
      const img=await (await request(id+'/preview.jpg')).blob();
      if(seq!==sequence)return;
      URL.revokeObjectURL(fallback);
      $('fallback').src=fallback=URL.createObjectURL(img);
      referenceURL&&URL.revokeObjectURL(referenceURL);referenceURL='';$('reference').src='';
      show('fallback');status('交互预览不可用，已显示三个重建视角。');
    }
  }catch(e){failure(e)}
}
function stamp(id){return id.replace(/^(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d).*/,'$1-$2-$3  $4:$5:$6')}
async function poll(initial=false){
  clearTimeout(timer);
  try{
    const {job,history:items}=await (await request('status')).json();
    active=job.id||'';
    const running=['uploading','running','cancelling'].includes(job.state);
    lock(running);
    $('progress').value=job.progress||0;
    if(job.message)status(job.message);
    const changed=items.join('|')!==latest;
    if(changed){
      latest=items.join('|');
      history.replaceChildren(new Option('选择重建结果',''),...items.map(id=>new Option(stamp(id),id)));
      history.value=key;
    }
    if(running)timer=setTimeout(()=>poll(),1000);
    else if(job.state==='done'&&active!==key&&!initial)await load(active);
    else if(initial&&items.length&&!file.files.length)await load(items[0]);
  }catch(e){failure(e);timer=setTimeout(()=>poll(),3000)}
}
history.onchange=()=>load(history.value);
file.onchange=()=>{
  if(!file.files.length)return;
  sequence++;key=history.value='';$('exports').hidden=true;
  comparing=false;URL.revokeObjectURL(referenceURL);referenceURL='';$('reference').src='';
  $('compare').hidden=true;$('reference').hidden=true;$('compare-note').hidden=true;
  URL.revokeObjectURL(source);
  const f=file.files[0];
  $('name').textContent=f.name+' · '+(f.size/1048576).toFixed(1)+' MB';
  $('metrics').textContent='选择主体清晰、有横向位移的片段。位置固定或只有主体移动时，重建可能失败。';
  movie.src=source=URL.createObjectURL(f);
  show('movie');lock(false);status('视频已选择');
};
movie.onloadedmetadata=()=>{$('mark').disabled=busy};
movie.onerror=()=>status('浏览器无法预览，可尝试由本机解码重建。');
$('mark').onclick=()=>{$('start').value=movie.currentTime.toFixed(1)};
$('start').onchange=()=>{if(movie.duration)movie.currentTime=+$('start').value};
$('build').onclick=async()=>{
  const f=file.files[0];
  if(!f||busy)return;
  if(f.size>2147483648||!f.size)return status('请选择 2 GB 以内的有效视频');
  for(const id of ['start','duration'])if(!$(id).value||!$(id).reportValidity())return;
  movie.pause();lock(true);active='';$('progress').value=0;
  $('cancel').disabled=true;status('正在读入本机视频…');
  try{
    const job=await (await request('start',f,{'X-Clip-Start':$('start').value,
      'X-Clip-Duration':$('duration').value,'X-Quality':$('quality').value})).json();
    active=job.id;await poll();
  }catch(e){failure(e);lock(false)}
  finally{$('cancel').disabled=false}
};
$('cancel').onclick=async()=>{
  try{await request('cancel',JSON.stringify({id:active}));await poll()}catch(e){failure(e)}
};
$('compare').onclick=()=>{
  if(!referenceURL)return;
  if(comparing){exitCompare();return}
  $('reset').click();
  comparing=true;
  $('reference').hidden=false;
  $('compare').textContent='返回重建';
  $('compare-note').textContent='参考机位原图（第 '+(refIndex+1)+' 帧） · 拖动或滑动机位会返回重建';
  $('compare-note').hidden=false;
  $('angle').hidden=true;
  $('coverage').hidden=true;
};
$('seek').addEventListener('input',exitCompare);
$('cloud').addEventListener('pointerdown',exitCompare);
$('cloud').addEventListener('wheel',exitCompare,{passive:true});
$('reset').addEventListener('click',exitCompare);
for(const button of document.querySelectorAll('[data-export]')){
  button.onclick=async()=>{
    try{
      const id=key,name=button.dataset.export;
      const blob=await (await request(id+'/'+name)).blob();
      const link=document.createElement('a');
      link.download='铸想-'+id+'-'+name;
      link.href=URL.createObjectURL(blob);link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    }catch(e){failure(e)}
  };
}
new IntersectionObserver(([e])=>{if(!e.isIntersecting)movie.pause()}).observe(movie);
poll(true);
