// Find only background connected to the image border. Preserve white details inside.
export function prepareProjection(canvas){
 const ctx=canvas.getContext('2d'),w=canvas.width,h=canvas.height,n=w*h;
 const image=ctx.getImageData(0,0,w,h),rgba=image.data;
 const mask=new Uint8Array(n),queue=new Int32Array(n);
 let head=0,tail=0;
 function seed(i){
  const k=4*i;
  if(!mask[i]&&(rgba[k+3]<170||Math.min(rgba[k],rgba[k+1],rgba[k+2])>=224)){
   mask[i]=1;queue[tail++]=i;
  }
 }
 function visit(i,fn){
  if(i%w)fn(i-1);
  if(i%w<w-1)fn(i+1);
  if(i>=w)fn(i-w);
  if(i<n-w)fn(i+w);
 }
 for(let x=0;x<w;x++){seed(x);seed(n-w+x)}
 for(let y=0;y<h;y++){seed(y*w);seed(y*w+w-1)}
 while(head<tail)visit(queue[head++],seed);
 if(!tail||tail>n*.998)return [0,0,w-1,h-1];
 // Reject the antialiased fringe, then extend the nearest interior colour
 // to all background pixels so texture filtering cannot sample the white matte.
 const border=Math.max(1,Math.round(Math.min(w,h)/240));
 head=0;
 for(let r=0;r<border;r++){
  const end=tail;
  while(head<end)visit(queue[head++],i=>{if(!mask[i]){mask[i]=1;queue[tail++]=i}});
 }
 let x0=w,y0=h,x1=0,y1=0;
 head=tail=0;
 for(let i=0;i<n;i++){
  if(mask[i])continue;
  const x=i%w,y=Math.floor(i/w);
  x0=Math.min(x,x0);x1=Math.max(x,x1);y0=Math.min(y,y0);y1=Math.max(y,y1);
  queue[tail++]=i;
 }
 if(x1<=x0||y1<=y0)return [0,0,w-1,h-1];
 let src;
 function extend(i){
  if(!mask[i])return;
  mask[i]=0;queue[tail++]=i;
  const k=i*4;
  rgba[k]=rgba[src];rgba[k+1]=rgba[src+1];rgba[k+2]=rgba[src+2];rgba[k+3]=255;
 }
 while(head<tail){const i=queue[head++];src=i*4;visit(i,extend)}
 ctx.putImageData(image,0,0);
 return [x0,y0,x1,y1];
}
