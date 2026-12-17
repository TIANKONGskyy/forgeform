import {profile,atlas,unwrap} from './wrap.js';
import {prepareProjection} from './matte.js';
import * as T from 'three';
import {OrbitControls} from './controls/OrbitControls.js';
import {GLTFLoader} from './loaders/GLTFLoader.js';
import {GLTFExporter} from './exporters/GLTFExporter.js';
import {bind,mannequin} from './rig.js';
const $=id=>document.getElementById(id),note=s=>$('status').textContent=s;
const view=$('view'),scene=new T.Scene(),camera=new T.PerspectiveCamera(37,1,.001,100);
const renderer=new T.WebGLRenderer({antialias:true,alpha:true});
renderer.setPixelRatio(Math.min(devicePixelRatio,1.25));view.append(renderer.domElement);
const ctrl=new OrbitControls(camera,renderer.domElement);
const key=new T.DirectionalLight(0xfff6ec,2.1);key.position.set(3,4,5);
scene.add(key,new T.HemisphereLight(0xffffff,0xb5cadd,1.8));
new ResizeObserver(()=>{if(view.clientWidth){renderer.setSize(view.clientWidth,view.clientHeight);camera.aspect=view.clientWidth/view.clientHeight;camera.updateProjectionMatrix()}}).observe(view);
let src=mannequin(),model,helper,bones=[],rest=[],maps=[],clip=null,record=false,frames=[],mode='',start=0,pose={},worker,stream,epoch=0;
const video=$('video');
const reset=()=>{ctrl.target.set(0,0,0);camera.position.set(0,.09,4.35);ctrl.update()};
$('reset').onclick=reset;
function restore(){
 for(const [mesh,mat,original] of maps){mesh.material.map?.dispose();mesh.material.dispose();mesh.material=mat;mesh.geometry.dispose();mesh.geometry=original}
 maps=[];
}
function install(next){
 dirty=true;
 restore();stop();clip=null;$('play').disabled=true;mode='';
 if(model){scene.remove(model,helper);helper.dispose();model.traverse(o=>{if(o.isMesh)o.geometry.dispose()})}
 model=next;scene.add(model);bones=[];
 model.traverse(o=>{if(o.isBone)bones.push(o)});
 rest=bones.map(b=>b.quaternion.clone());
 const box=new T.Box3().setFromObject(model),size=Math.max(...box.getSize(new T.Vector3()).toArray());
 const group=new T.Group();scene.remove(model);group.add(model);model=group;scene.add(model);
 model.scale.setScalar(2/size);model.position.copy(box.getCenter(new T.Vector3())).multiplyScalar(-2/size);
 helper=new T.SkeletonHelper(model);helper.material.depthTest=false;helper.renderOrder=5;scene.add(helper);reset();
 note('已绑定 '+bones.length+' 个关节 · 拖动旋转，滚轮缩放');
}
let projectionFile=null;
function rebind(){
 const file=projectionFile;
 note('正在计算蒙皮权重…');
 setTimeout(async()=>{
  try{
   install(bind(src,$('kind').value==='pet',$('up').value==='z'));
   if(file)await project(file);
  }catch(e){note(e.message)}
 },40)
}
$('bind').onclick=rebind;
$('model').onchange=async e=>{
 try{
  const file=e.target.files[0];if(!file)return;
  const buf=await file.arrayBuffer(),dv=new DataView(buf);
  if(dv.getUint32(0,true)!==0x46546c67)throw Error('请选择二进制 GLB');
  const doc=JSON.parse(new TextDecoder().decode(new Uint8Array(buf,20,dv.getUint32(12,true))));
  if([...(doc.buffers||[]),...(doc.images||[])].some(v=>v.uri&&!v.uri.startsWith('data:')))throw Error('请先将外部资源嵌入 GLB');
  const manager=new T.LoadingManager().setURLModifier(u=>{if(!/^(blob:|data:)/.test(u))throw Error('仅接受内嵌资源');return u});
  src=(await new GLTFLoader(manager).parseAsync(buf,'')).scene;
  projectionFile=null;
  if(doc.skins?.length)install(src);else rebind();
 }catch(e){note('读取失败 · '+e.message)}finally{e.target.value=''}
};
$('restore').onclick=()=>{projectionFile=null;restore();dirty=true;note('已恢复原材质')};
$('image').onchange=e=>{const file=e.target.files[0];e.target.value='';if(file)project(file)};
async function project(file){
 try{
  const target=model,pic=await createImageBitmap(file);
  if(target!==model){pic.close();return}
  projectionFile=file;restore();
  const canvas=document.createElement('canvas'),ratio=Math.min(1,2048/Math.max(pic.width,pic.height));
  canvas.width=pic.width*ratio;canvas.height=pic.height*ratio;canvas.getContext('2d').drawImage(pic,0,0,canvas.width,canvas.height);pic.close();

  model.updateMatrixWorld(true);
  const box=new T.Box3();
  model.traverse(o=>{if(o.isMesh){o.geometry.computeBoundingBox();box.union(o.geometry.boundingBox.clone().applyMatrix4(o.matrixWorld))}});
  const bounds=prepareProjection(canvas);
  const angle=profile(model,box);
  const tex=new T.CanvasTexture(atlas(canvas,bounds));
  tex.colorSpace=T.SRGBColorSpace;tex.wrapS=T.RepeatWrapping;
  model.traverse(o=>{
   if(!o.isMesh)return;
   const original=o.geometry;
   const next=unwrap(o,box,angle);
   maps.push([o,o.material,original]);o.geometry=next;
   o.material=new T.MeshStandardMaterial({map:tex,roughness:.8,side:T.DoubleSide});
  });dirty=true;note('已应用环绕贴图 · 可拖动检查两侧和背面');
 }catch(e){note(e.message)}
};
let neutral=[0,0,0],movieURL='',lastFrame=0;
$('zero').onclick=()=>{if(pose.head){neutral=[...pose.head];note('已将当前角度设为正脸')}};
function drive(p,dt){
 const gain=Number($('gain').value)/100;
 const [pitch,yaw,roll]=p.head?p.head.map((v,i)=>T.MathUtils.clamp((v-neutral[i])*gain,-1,1)):[0,0,0],arms=p.arms||{};
 bones.forEach((b,i)=>{
  const name=b.name.toLowerCase(),side=/left|\.l$|_l$/.test(name)?'L':'R',a=arms[side]||[0,0,0],s=side==='L'?1:-1;
  let r=[0,0,0];
  if(/head|axis.c/.test(name))r=[pitch*.65,yaw*.66,-roll*.76];
  else if(/neck/.test(name))r=[pitch*.24,yaw*.28,-roll*.24];
  else if(/jaw/.test(name))r=[(p.mouth||0)*.45,0,0];
  else if(/shoulder|upperarm|leftarm|rightarm/.test(name))r=[-.32*a[0],0,arms[side]?s*Math.max(0,a[0]*2.4+.32)*gain:0];
  else if(/elbow|forearm/.test(name))r=[-a[2]*.85,0,s*a[0]*.6];
  else if(/hand|wrist/.test(name))r=[a[2]*.6,0,a[1]*.6];
  else if(/spine|axis.b/.test(name)){
   const hand=arms.R&&arms.L?arms.R.map((v,i)=>(v+arms.L[i])/2):arms.R||arms.L;
   if(hand)r=[-hand[0]*.16,hand[1]*.25,hand[2]*.09];
  }
  const target=rest[i].clone().multiply(new T.Quaternion().setFromEuler(new T.Euler(...r)));
  const angle=b.quaternion.angleTo(target);
  const maxSpeed=/shoulder|arm|elbow/.test(name)?3.5:2.5;
  if(angle>.0001)b.quaternion.rotateTowards(target,Math.min(angle*(1-Math.exp(-dt*12)),dt*maxSpeed,.19));
 });
}
function finish(){
 record=false;$('record').textContent='录制动作';
 if(frames.length<2){note('录制时间过短，请重新录制');return}
 const tracks=bones.map((b,i)=>new T.QuaternionKeyframeTrack(b.uuid+'.quaternion',frames.map(f=>f.t),frames.flatMap(f=>f.q[i])));
 clip=new T.AnimationClip('ForgeForm',-1,tracks);$('play').disabled=false;note('动作已保留 · '+clip.duration.toFixed(1)+' 秒');
}
$('record').onclick=()=>{if(record)return finish();if(mode==='play')mode='';frames=[];record=true;$('record').textContent='停止录制';note('正在录制关节动作…')};
$('play').onclick=()=>{if(worker)stop();if(record)finish();mode='play';start=performance.now()};
$('demo').onclick=()=>{if(worker)stop();mode=mode==='demo'?'':'demo';$('demo').textContent=mode?'停止试动':'试动作'};
function stop(){
 epoch++;worker?.terminate();worker=null;stream?.getTracks().forEach(t=>t.stop());stream=null;
 video.onended=null;video.onerror=null;video.pause();video.srcObject=null;
 video.removeAttribute('src');if(movieURL)URL.revokeObjectURL(movieURL);movieURL='';
 video.hidden=true;pose={};delete $('signal').dataset.rate;neutral=[0,0,0];$('zero').disabled=true;$('signal').textContent='摄像头已关闭';$('track').textContent='开启手势与面部追踪';
 if(record)finish();
}
$('track').onclick=()=>worker?stop():beginTracking();
$('movie').onchange=e=>{
 const file=e.target.files[0];e.target.value='';
 if(file){stop();beginTracking(file)}
};
async function beginTracking(file){
 const id=++epoch;mode='';$('demo').textContent='试动作';$('track').textContent='关闭追踪';$('signal').textContent='正在加载本地模型…';
 const fail=e=>{if(epoch===id){
   stop();const reason={NotFoundError:'未发现摄像头，请连接设备或导入本地视频',NotAllowedError:'摄像头权限未开启，请检查系统和应用设置',NotReadableError:'摄像头可能正被占用，请关闭其他视频应用后重试'};
   note(reason[e.name]||'追踪失败 · '+e.message);
  }};
 // 动作追踪素材约 20MB；一键包不再携带，首次使用时按需下载。
 $('signal').textContent='检查动作追踪素材…';
 try{
  const st=await (await fetch('/api/motion/status',{cache:'no-store'})).json();
  if(!st.present){
   $('signal').textContent='首次使用：下载动作追踪素材（约 20MB）…';
   const token=(window.parent&&window.parent.STUDIO_TOKEN)||'';
   const r=await fetch('/api/motion/ensure',{method:'POST',headers:{'X-Studio-Token':token}});
   const j=await r.json().catch(()=>({}));
   if(!r.ok||!j.ok)throw new Error(j.error||'素材下载失败，请从铸想 Studio 打开动作工坊');
  }
 }catch(e){return fail(e)}
 $('signal').textContent='正在加载本地模型…';
 let total=0,heads=0,hands=0,count=0,period=performance.now(),lastTime=-1;
 const seen={};
 function schedule(){
  if(video.requestVideoFrameCallback)video.requestVideoFrameCallback(frame);
  else requestAnimationFrame(frame);
 }
 async function frame(){
  if(id!==epoch)return;
  if(video.readyState<2||video.currentTime===lastTime){schedule();return}
  lastTime=video.currentTime;
  try{const bitmap=await createImageBitmap(video,{resizeWidth:Math.min(640,video.videoWidth),resizeHeight:Math.max(1,Math.round(video.videoHeight*Math.min(1,640/video.videoWidth)))});if(id!==epoch){bitmap.close();return}worker.postMessage({bitmap,t:performance.now()},[bitmap])}catch(e){fail(e)}
 }
 worker=new Worker('./track.js');worker.onerror=fail;
 worker.onmessage=async({data})=>{
  if(id!==epoch)return;
  if(data.error)return fail(new Error(data.error));
  if(data.ready){
   try{
    if(file){
     movieURL=URL.createObjectURL(file);video.src=movieURL;
     video.onended=()=>{stop();note('视频追踪完成 · '+total+' 帧，面部 '+heads+' 帧，手势 '+hands+' 帧'+(clip?' · 可回放和导出':''))};
     video.onerror=()=>fail(new Error('无法解码视频，请尝试 MP4 或 WebM'));
    }else{
    const media=await navigator.mediaDevices.getUserMedia({video:{width:640,height:480},audio:false});
    if(id!==epoch){media.getTracks().forEach(t=>t.stop());return}
    stream=media;video.srcObject=media;
    media.getVideoTracks()[0].onended=()=>fail(new DOMException('设备已断开','NotFoundError'));
    }
    video.hidden=false;await video.play();if(epoch!==id)return;
    note(file?'正在追踪本地视频':'追踪已开启，正对镜头后可校准');
    period=performance.now();
   }catch(e){return fail(e)}
  }else{
   const now=performance.now();lastFrame=now;
   total++;if(data.head)heads++;if(Object.keys(data.arms).length)hands++;
   data.arms={...data.arms};
   const status=(data.head?'已识别面部':'等待面部')+' · '+Object.keys(data.arms).length+' 只手';
   for(const side of ['L','R']){
    if(data.arms[side])seen[side]=now;
    else if(pose.arms?.[side]&&now-seen[side]<330)data.arms[side]=pose.arms[side];
   }
   if(data.head)seen.face=now;
   else if(now-seen.face<270){data.head=pose.head;data.mouth=pose.mouth}
   pose=data;$('zero').disabled=!data.head;
   count++;
   if(now-period>600){$('signal').dataset.rate=Math.round(1000*count/(now-period))+' 帧/秒';count=0;period=now
   }
   $('signal').textContent=status+' · '+($('signal').dataset.rate||'采集中');
  }
  schedule();
 };
 worker.postMessage({init:true});
};
$('save').onclick=async()=>{
 if(record)finish();
 $('save').disabled=true;
 try{
  const data=await new GLTFExporter().parseAsync(model.children[0],{binary:true,animations:clip?[clip]:[]});
  const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([data],{type:'model/gltf-binary'}));link.download='铸想-动作.glb';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);note('已生成 GLB · '+(data.byteLength/1048576).toFixed(2)+' MB');
 }catch(e){console.error(e.stack);note('导出失败 · '+e.message)}finally{$('save').disabled=false}
};
function theme(){document.body.classList.toggle('light',parent.document.body.classList.contains('light'))}
theme();new MutationObserver(theme).observe(parent.document.body,{attributes:true,attributeFilter:['class']});
let active=true,lastRender=0,dirty=true;
ctrl.addEventListener('change',()=>dirty=true);
$('lines').onchange=()=>dirty=true;
new ResizeObserver(()=>dirty=true).observe(view);
document.addEventListener('click',()=>dirty=true);

addEventListener('message',e=>{if(e.origin===location.origin&&e.data==='stop-stage')stop()});
addEventListener('pagehide',stop);document.addEventListener('visibilitychange',()=>{if(document.hidden)stop()});
new IntersectionObserver(([e])=>{active=e.isIntersecting}).observe(view);
install(bind(src,false,false));
renderer.setAnimationLoop(t=>{
 if(!active&&!record)return;
 if(worker&&t-lastFrame>600)pose={};
 if(!dirty&&!record&&!mode&&!worker&&bones.every((b,i)=>b.quaternion.angleTo(rest[i])<.001))return;
 if(t-lastRender<32)return;
 const dt=Math.min(.1,(t-lastRender)/1000);dirty=false;lastRender=t;
 if(mode==='play'){
  const time=(t-start)/1000;
  clip.tracks.forEach((tr,i)=>bones[i].quaternion.fromArray(tr.createInterpolant().evaluate(time)));
  if(time>=clip.duration){mode='';$('demo').textContent='试动作'}
 }else drive(mode==='demo'?{head:[.2*Math.cos(t/600),.6*Math.sin(t/700),.15],arms:{R:[.7+.3*Math.sin(t/300),.3,.7]}}:pose,dt);
 if(record&&(!frames.length||t-frames.at(-1).stamp>=40)){
  const elapsed=(t-(frames[0]?.stamp??t))/1000;
  frames.push({stamp:t,t:elapsed,q:bones.map(b=>b.quaternion.toArray())});
  if(elapsed>=60)finish();
 }
 helper.visible=$('lines').checked;renderer.render(scene,camera);
});
