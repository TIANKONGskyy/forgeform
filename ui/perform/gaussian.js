import {splatViewer} from './splat.js';
const $=id=>document.getElementById(id);
const status=s=>$('status').textContent=s;
const movie=$('movie'), file=$('file'), history=$('history');
const wanted=new URLSearchParams(location.search).get('id')||'';
let viewer,key='',active='',busy=false,source='',fallback='',sequence=0,latest='',timer;
let referenceURL='',refIndex=0,comparing=false,modelFile=null;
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
  for(const id of ['start','duration','quality','file','mark','mode'])$(id).disabled=on;
  $('mark').disabled=on||!movie.duration;
  $('build').disabled=on||!file.files.length;
  $('build').textContent=on?'正在重建…':'开始重建';
  const scene=$('mode').value==='scene';
  $('model-file').disabled=on||scene;
  $('model-build').disabled=on||scene||!modelFile;
  $('model-build').textContent=on?'处理中…':'渲染环绕视频并重建';
  $('progress').hidden=$('cancel').hidden=!on;
}
function applyMode(){
  const scene=$('mode').value==='scene';
  $('duration').max=scene?'60':'12';
  $('duration').min=scene?'8':'1';
  const qlabels=scene?{fast:'快速 · 40 帧 / 长边 512',fine:'精细 · 60 帧 / 长边 768',pro:'超清 · 80 帧 / 长边 1024'}
    :{fast:'快速 · GPU 320 / CPU 160',fine:'精细 · 长边 768',pro:'超清 · 长边 1024'};
  for(const [v,t] of Object.entries(qlabels)){const o=document.querySelector('#quality option[value="'+v+'"]');if(o)o.textContent=t}
  if(scene&&Number($('duration').value)<8)$('duration').value=20;
  if(!scene&&Number($('duration').value)>12)$('duration').value=6;
  $('model-file').disabled=busy||scene;
  $('model-build').disabled=busy||scene||!modelFile;
  if(!busy)$('model-name').textContent=scene?'场景模式使用真实视频（8–60 秒）；模型环绕视频只用于物体模式。':'用本机 Three.js 把铸想导出的 GLB 摆件渲染成约 120° 环绕视频，再交给高斯重建；适合已有模型的快速高斯化。';
  if(!busy)$('metrics').textContent=scene?'场景模式：COLMAP CPU 定位 + 多帧高斯；8–60 秒、镜头缓慢移动；首次约需下载 106MB COLMAP。':'建议选取 4–8 秒，镜头缓慢横移或环绕静止物体，避免变焦和切镜。';
}
$('mode').onchange=applyMode;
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
    const sceneResult=meta.mode==='scene';
    const qChanged=!!meta.quality&&$('quality').value!==meta.quality;
    if(qChanged)$('quality').value=meta.quality;
    if(sceneResult!==($('mode').value==='scene')||qChanged){$('mode').value=sceneResult?'scene':'object';applyMode()}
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
    $('metrics').textContent=(meta.mode==='scene'?'场景 · ':'物体 · ')+meta.width+' × '+meta.height+' · '+meta.points.toLocaleString()+' 个高斯 · '+meta.frames+' 个机位 · '+meta.device.toUpperCase()+' · 留出视角 '+meta.psnr+' dB';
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
    else if(initial&&wanted&&items.includes(wanted))await load(wanted);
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
$('model-file').onchange=()=>{
  modelFile=$('model-file').files[0]||null;
  $('model-name').textContent=modelFile?modelFile.name+' · '+(modelFile.size/1048576).toFixed(1)+' MB':'用本机 Three.js 把铸想导出的 GLB 摆件渲染成约 120° 环绕视频，再交给高斯重建；适合已有模型的快速高斯化。';
  $('model-build').disabled=busy||$('mode').value==='scene'||!modelFile;
};
async function renderOrbit(file){
  if(file.size>64*1048576)throw Error('模型超过 64 MB，请先用铸想导出较小的 GLB');
  const buf=await file.arrayBuffer();
  if(new DataView(buf).getUint32(0,true)!==0x46546c67)throw Error('请选择二进制 GLB 模型');
  const THREE=await import('three');
  const {GLTFLoader}=await import('./loaders/GLTFLoader.js');
  const canvas=document.createElement('canvas');canvas.width=640;canvas.height=640;
  const renderer=new THREE.WebGLRenderer({canvas,antialias:false,alpha:false,preserveDrawingBuffer:true});
  renderer.setPixelRatio(1);renderer.setSize(640,640,false);renderer.outputColorSpace=THREE.SRGBColorSpace;
  const scene=new THREE.Scene();scene.background=new THREE.Color(0x18242c);
  scene.add(new THREE.HemisphereLight(0xffffff,0x3a4a55,1.6));
  const key=new THREE.DirectionalLight(0xffffff,2.6);key.position.set(2.5,3.5,4);scene.add(key);
  const fill=new THREE.DirectionalLight(0xbfe3ff,.8);fill.position.set(-3,1,-2);scene.add(fill);
  const gltf=await new GLTFLoader().parseAsync(buf,'');
  const root=gltf.scene;root.updateMatrixWorld(true);
  const box=new THREE.Box3().setFromObject(root),center=box.getCenter(new THREE.Vector3()),size=box.getSize(new THREE.Vector3());
  const maxDim=Math.max(size.x,size.y,size.z)||1;
  const pivot=new THREE.Group();root.position.sub(center);pivot.add(root);pivot.scale.setScalar(2/maxDim);scene.add(pivot);
  const camera=new THREE.PerspectiveCamera(35,1,.01,100),R=4.0,arc=1.05;
  const duration=Math.min(8,Math.max(3,Number($('duration').value)||5));
  const stream=canvas.captureStream(30);
  const mime=['video/webm;codecs=vp9','video/webm;codecs=vp8','video/webm'].find(m=>window.MediaRecorder&&MediaRecorder.isTypeSupported(m));
  if(!mime)throw Error('当前浏览器不支持 MediaRecorder，无法生成环绕视频');
  const rec=new MediaRecorder(stream,{mimeType:mime,videoBitsPerSecond:6000000}),chunks=[];
  rec.ondataavailable=e=>{if(e.data.size)chunks.push(e.data)};
  const stopped=new Promise((res,rej)=>{rec.onstop=()=>res();rec.onerror=e=>rej(e.error||Error('环绕视频录制失败'))});
  camera.position.set(0,.38,R);camera.lookAt(0,0,0);renderer.render(scene,camera);
  rec.start(200);
  const t0=performance.now();
  await new Promise(resolve=>{
    (function tick(){
      const t=Math.min(1,(performance.now()-t0)/1000/duration),a=-arc+2*arc*t;
      camera.position.set(Math.sin(a)*R,.38,Math.cos(a)*R);camera.lookAt(0,0,0);renderer.render(scene,camera);
      if(t<1)requestAnimationFrame(tick);else setTimeout(resolve,150);
    })();
  });
  rec.stop();await stopped;stream.getTracks().forEach(t=>t.stop());renderer.dispose();
  const blob=new Blob(chunks,{type:mime});
  if(blob.size<2000)throw Error('环绕视频生成失败，请换一个 GLB 重试');
  return {blob,duration};
}
$('model-build').onclick=async()=>{
  if(busy||!modelFile)return;
  lock(true);active='';$('progress').value=0;$('cancel').disabled=true;
  status('正在渲染模型环绕视频…');
  try{
    const {blob,duration}=await renderOrbit(modelFile);
    URL.revokeObjectURL(source);movie.src=source=URL.createObjectURL(blob);show('movie');
    status('正在读入模型环绕视频…');
    const job=await (await request('start',blob,{'X-Clip-Start':'0','X-Clip-Duration':String(duration),'X-Quality':$('quality').value})).json();
    active=job.id;await poll();
  }catch(e){failure(e);lock(false)}
  finally{$('cancel').disabled=false}
};
$('build').onclick=async()=>{
  const f=file.files[0];
  if(!f||busy)return;
  if(f.size>2147483648||!f.size)return status('请选择 2 GB 以内的有效视频');
  const scene=$('mode').value==='scene';
  if(scene&&(Number($('duration').value)<8||Number($('duration').value)>60))return status('场景模式时长需在 8–60 秒');
  if(!scene&&(Number($('duration').value)<1||Number($('duration').value)>12))return status('物体模式时长需在 1–12 秒');
  for(const id of ['start','duration'])if(!$(id).value||!$(id).reportValidity())return;
  movie.pause();lock(true);active='';$('progress').value=0;
  $('cancel').disabled=true;status('正在读入本机视频…');
  try{
    const job=await (await request('start',f,{'X-Clip-Start':$('start').value,
      'X-Clip-Duration':$('duration').value,'X-Quality':$('quality').value,'X-Mode':$('mode').value})).json();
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
applyMode();
poll(true);
