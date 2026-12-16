importScripts('./mp/vision_bundle.js');
let hands,face;
const wrists={};
const clamp=x=>Math.max(-1,Math.min(1,x));
self.onmessage=async({data})=>{
 try{
  if(data.init){
   const files=await Vision.FilesetResolver.forVisionTasks(new URL('./mp/wasm',location.href).href);
   const options=name=>({baseOptions:{modelAssetPath:new URL('./mp/'+name+'_landmarker.task',location.href).href,delegate:'CPU'},runningMode:'VIDEO'});
   hands=await Vision.HandLandmarker.createFromOptions(files,{...options('hand'),numHands:2,minHandDetectionConfidence:.38,minHandPresenceConfidence:.38,minTrackingConfidence:.42});
   face=await Vision.FaceLandmarker.createFromOptions(files,{...options('face'),numFaces:1,minFaceDetectionConfidence:.4,minFacePresenceConfidence:.42,outputFaceBlendshapes:true});
   postMessage({ready:true});return;
  }
  const {bitmap,t}=data, f=face.detectForVideo(bitmap,t), h=hands.detectForVideo(bitmap,t);
  const aspect=bitmap.height/bitmap.width;
  const pts=f.faceLandmarks[0],result={arms:{}};
  if(pts){
   const a=pts[33],b=pts[263],nose=pts[1],w=Math.max(.03,Math.abs(a.x-b.x));
   result.head=[clamp((nose.y-(a.y+b.y)/2)*aspect/w-.52),clamp(((a.x+b.x)/2-nose.x)*3/w),Math.atan2((b.y-a.y)*aspect,b.x-a.x)];
   result.mouth=f.faceBlendshapes[0]?.categories.find(v=>v.categoryName==='jawOpen')?.score||0;
  }
  h.landmarks.forEach((p,i)=>{
   const dist=(a,b)=>Math.hypot(p[a].x-p[b].x,(p[a].y-p[b].y)*aspect);
   const wrist=p[0],label=h.handedness[i][0];
   // Anatomical handedness assumes a mirrored selfie. Use the displayed side
   // for a new track and match recent wrists by position across occlusions.
   const mirror=label.categoryName==='Left'?'L':'R';
   const cost=side=>{
    if(result.arms[side])return Infinity;
    const old=wrists[side];
    const bias=side===mirror?0:.09*label.score;
    if(old&&t-old.t<420)return Math.hypot(wrist.x-old.x,(wrist.y-old.y)*aspect)+bias;
    return Math.abs(wrist.x-(side==='L'?.75:.25))*.58+bias;
   };
   const side=cost('L')<cost('R')?'L':'R';
   wrists[side]={x:wrist.x,y:wrist.y,t};
   const spread=Math.max(.015,dist(5,17));
   const pinch=Math.max(0,1-dist(4,8)/spread);
   result.arms[side]=[clamp((.68-wrist.y)*2.1),clamp((.5-wrist.x)*2),pinch];
  });
  postMessage(result);
 }catch(e){postMessage({error:String(e)})}finally{data.bitmap?.close()}
};
