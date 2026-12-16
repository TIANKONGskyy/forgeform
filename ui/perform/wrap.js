import * as T from 'three';

// Estimate the local oval of each horizontal slice, so a projecting tail
// doesn't shift the head's centre. Angles run from -pi to pi across the back.
export function profile(model,box){
 const bins=96,rows=Array.from({length:bins},()=>new T.Box3());
 const p=new T.Vector3(),height=Math.max(1e-8,box.max.y-box.min.y);
 const row=y=>Math.max(0,Math.min(bins-1,Math.floor((y-box.min.y)/height*bins)));
 model.traverse(o=>{
  if(!o.isMesh)return;
  const v=o.geometry.attributes.position;
  for(let i=0;i<v.count;i++){
   p.fromBufferAttribute(v,i).applyMatrix4(o.matrixWorld);
   rows[row(p.y)].expandByPoint(p);
  }
 });
 const sections=rows.map((_,i)=>{
  const b=new T.Box3();
  for(let j=Math.max(0,i-3);j<=Math.min(bins-1,i+3);j++)b.union(rows[j]);
  if(b.isEmpty())b.copy(box);
  return {center:b.getCenter(new T.Vector3()),size:b.getSize(new T.Vector3())};
 });
 return p=>{
  const {center,size}=sections[row(p.y)];
  const x=(p.x-center.x)/Math.max(.00001,size.x);
  const z=(p.z-center.z)/Math.max(.00001,size.z);
  return Math.atan2(x,z)/Math.PI;
 };
}

// Centre half holds the front image. Continue each flank with a narrow band
// of local colour; blend both edges at the rear seam without repeating eyes.
export function atlas(canvas,[x0,y0,x1,y1]){
 const c=document.createElement('canvas');
 c.width=2*canvas.width;c.height=canvas.height;
 const ctx=c.getContext('2d'),w=c.width,h=c.height;
 const source=canvas.getContext('2d').getImageData(0,0,canvas.width,h).data;
 // Separate low frequency colour from detail to avoid horizontal streaks.
 function blur(radius){
  const layer=document.createElement('canvas');
  layer.width=canvas.width;layer.height=h;
  const g=layer.getContext('2d');
  g.drawImage(canvas,0,0);g.filter='blur('+radius+'px)';g.drawImage(canvas,0,0);
  return g.getImageData(0,0,layer.width,h).data;
 }
 const base=blur(Math.max(2,h*.042)),smooth=blur(Math.max(1,h*.004));
 const pixels=ctx.createImageData(w,h),dest=pixels.data;
 for(let y=0;y<h;y++){
  const sy=Math.round(y0+(y1-y0)*y/h);
  const offset=sy*canvas.width;
  for(let i=0;i<w;i++){
   const u=(i+.5)/w,a=Math.abs(u-.5)*4;
   const width=x1-x0,sign=u<.5?1:-1;
   const edge=u<.5?x0:x1;
   const x=a<1?x0+width*(2*u-.5):edge;
   const k=4*(offset+Math.round(x)),d=4*(y*w+i);
   if(a<.68){dest[d]=source[k];dest[d+1]=source[k+1];dest[d+2]=source[k+2];dest[d+3]=255;continue}
   const f=T.MathUtils.smoothstep(a,.68,.955);
   const rear=T.MathUtils.smoothstep(a,1.12,2);
   const inside=4*(offset+Math.round(edge+sign*width*.15));
   const other=4*(offset+Math.round(x0+x1-edge-sign*width*.15));
   // Mirror small patches instead of transferring recognizable contours to the back.
   const patch=u=>1-Math.abs(1-(u%2));
   const dy=patch(9*y/h+Math.abs(u-.5)*6);
   const dx=patch(Math.abs(u-.5)*24+y/h*1.8);
   const detail=4*(Math.round(y0+(y1-y0)*(.39+.22*dy))*canvas.width+Math.round(x0+width*(.41+.18*dx)));
   for(let j=0;j<3;j++){
    const tone=T.MathUtils.lerp(base[inside+j],base[other+j],rear*.5);
    const grain=T.MathUtils.clamp(source[detail+j]-smooth[detail+j],-15,15);
    dest[d+j]=T.MathUtils.lerp(source[k+j],tone+grain,f);
   }
   dest[d+3]=255;
  }
 }
 ctx.putImageData(pixels,0,0);return c;
}

export function unwrap(mesh,box,angle){
 const original=mesh.geometry,g=original.clone(),v=g.attributes.position;
 const p=new T.Vector3(),uv=new Float32Array(v.count*2);
 for(let i=0;i<v.count;i++){
  p.fromBufferAttribute(v,i).applyMatrix4(mesh.matrixWorld);
  const a=angle(p),x=(p.x-box.min.x)/Math.max(1e-8,box.max.x-box.min.x);
  const f=T.MathUtils.smoothstep(Math.abs(a),.17,.53);
  uv[i*2]=T.MathUtils.lerp(.25+.5*x,.5+.5*a,f);
  uv[i*2+1]=(p.y-box.min.y)/Math.max(1e-8,box.max.y-box.min.y);
 }
 g.setAttribute('uv',new T.BufferAttribute(uv,2));
 // Split the shared vertices of seam triangles. Preserve skin weights and normals.
 const index=g.index?Array.from(g.index.array):Array.from({length:v.count},(_,i)=>i);
 const dup=new Map();
 for(let i=0;i<index.length;i+=3){
  const a=uv[index[i]*2],b=uv[index[i+1]*2],c=uv[index[i+2]*2];
  if(Math.max(a,b,c)-Math.min(a,b,c)<.5)continue;
  for(let j=i;j<i+3;j++){
   const k=index[j];if(uv[k*2]>=.5)continue;
   if(!dup.has(k))dup.set(k,v.count+dup.size);
   index[j]=dup.get(k);
  }
 }
 if(dup.size){
  function expand(key,attr){
   const n=attr.itemSize,arr=new attr.array.constructor((v.count+dup.size)*n);
   const copy=(i,k)=>{
    const start=attr.isInterleavedBufferAttribute?attr.offset+i*attr.data.stride:i*n;
    for(let j=0;j<n;j++)arr[k*n+j]=attr.array[start+j];
   };
   for(let i=0;i<v.count;i++)copy(i,i);
   dup.forEach((k,i)=>{copy(i,k);if(key==='uv')arr[k*n]+=1});
   return new T.BufferAttribute(arr,n,attr.normalized);
  }
  for(const [key,attr] of Object.entries(g.attributes))g.setAttribute(key,expand(key,attr));
  for(const [key,attrs] of Object.entries(g.morphAttributes))g.morphAttributes[key]=attrs.map(attr=>expand('',attr));
  g.setIndex(index);
 }
 return g;
}
