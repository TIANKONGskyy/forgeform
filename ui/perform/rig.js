import * as T from 'three';
import {mergeGeometries} from './utils/BufferGeometryUtils.js';
export function mannequin(){
 const parts=[];
 function oval(x,y,w,h,z=.13){
  parts.push(new T.SphereGeometry(1,24,18).scale(w,h,z).translate(x,y,0));
 }
 oval(0,1.16,.28,.4,.2);oval(0,1.78,.245,.27,.22);
 for(const s of [-1,1]){
  oval(.14*s,.46,.125,.46);oval(.35*s,1.28,.095,.23);oval(.39*s,.96,.084,.21);
  oval(.39*s,.72,.085,.12,.075);
  oval(.085*s,1.82,.024,.04,.015);parts.at(-1).translate(0,0,.211);
 }
 // Retain the exact membership of the separate shapes. The hand and
 // thigh are close enough that distance alone can link them together.
 const geometry=mergeGeometries(parts);
 geometry.userData.partSize=parts[0].attributes.position.count;
 return new T.Mesh(geometry,new T.MeshStandardMaterial({color:0x7ecac1,roughness:.66}));
}
export function bind(source,pet,zUp){
 const model=new T.Group(),bones=[],loc=[],links=[];
 source.updateMatrixWorld(true);
 const parts=[];
 source.traverse(o=>{
  if(!o.isMesh)return;
  const g=o.geometry.clone().applyMatrix4(o.matrixWorld);
  if(zUp)g.rotateX(-Math.PI/2);
  g.deleteAttribute('skinIndex');g.deleteAttribute('skinWeight');
  parts.push([g,o.material]);
 });
 if(!parts.length)throw Error('没有可绑定的网格');
 const box=new T.Box3();
 for(const [g] of parts){g.computeBoundingBox();box.union(g.boundingBox)}
 const point=(x,y,z=.5)=>new T.Vector3().lerpVectors(box.min,box.max,0).add(box.getSize(new T.Vector3()).multiply(new T.Vector3(x,y,z)));
 // Horizontal sections let the template follow an off-centre head and asymmetric limbs.
 const size=box.getSize(new T.Vector3()),slices=Array.from({length:64},()=>[]);
 if(size.y<1e-7||size.x<1e-7)throw Error('模型缺少有效宽度或高度，请检查朝向');
 for(const [g] of parts){
  const v=g.attributes.position;
  for(let i=0;i<v.count;i++){
   const y=(v.getY(i)-box.min.y)/size.y;
   slices[Math.min(63,Math.max(0,Math.floor(y*64)))].push([(v.getX(i)-box.min.x)/size.x,(v.getZ(i)-box.min.z)/(size.z||1)]);
  }
 }
 function section(y){
  const i=Math.floor(y*64);
  return slices.slice(Math.max(0,i-2),i+3).flat();
 }
 function range(values){
  values.sort((a,b)=>a-b);
  return [values[Math.floor(values.length*.03)],values[Math.floor(values.length*.97)]];
 }
 let neck=.72,narrowest=Infinity;
 for(let i=pet?36:44;i<=(pet?49:53);i++){
  const row=section(i/64).filter(([x])=>pet||Math.abs(x-.5)<.28);
  if(row.length<12)continue;
  const [lo,hi]=range(row.map(v=>v[0]));
  const score=hi-lo+Math.abs(i/64-.72)*.45;
  if(score<narrowest){narrowest=score;neck=i/64}
 }
 function joint(name,parent,x,y){
  let row=section(y);
  const limb=x!==.5;
  if(limb){
   const left=x<.5,leg=/knee|foot/.test(name);
   row=row.filter(([u])=>left?u<.5:u>.5);
   if(row.length&&!leg){
    const [a,b]=range(row.map(v=>v[0]));
    row=row.filter(([u])=>left?u<a+.17:u>b-.17);
   }
  }else if(!pet)row=row.filter(([u])=>Math.abs(u-.5)<.26);
  let z=.5;
  if(row.length>=8){
   const [a,b]=range(row.map(v=>v[0])),[c,d]=range(row.map(v=>v[1]));
   const delta=(a+b)/2-x;
   x+=Math.max(-.19,Math.min(.19,delta))*.88;
   z=c+(d-c)*(name==='jaw'?.78:.5);
  }
  const bone=new T.Bone(),i=bones.length;
  bone.name=name;loc.push(point(x,y,z));bones.push(bone);bone.position.copy(loc[i]);
  if(parent!=null){bone.position.sub(loc[parent]);bones[parent].add(bone);links.push([parent,i])}else model.add(bone);
  return i;
 }
 joint('hips',null,.5,.39);joint('spine',0,.5,neck*.76);joint('neck',1,.5,neck);
 joint('head',2,.5,neck+(1-neck)*.29);joint('jaw',3,.5,neck+(1-neck)*.18);
 if(!pet)for(const [side,x] of [['R',.14],['L',.86]]){
  const a=joint('shoulder.'+side,1,x,neck-.055),b=joint('elbow.'+side,a,x,neck-.225);
  joint('hand.'+side,b,x,neck-.39);
  const leg=joint('knee.'+side,0,x<.5?.35:.65,.23);
  joint('foot.'+side,leg,x<.5?.35:.65,.05);
 }
 model.updateMatrixWorld(true);
 const skeleton=new T.Skeleton(bones);
 const jawZ=loc[3].z-size.z*.08;
 const scale=Math.max(...box.getSize(new T.Vector3()).toArray());
 for(const [geo,mat] of parts){
  const v=geo.attributes.position,j=new Uint16Array(v.count*4),w=new Float32Array(v.count*4),p=new T.Vector3();
  const p4=new Float64Array(bones.length);
  const radius=scale*(pet?.135:.091);
  const order=Array.from(bones.keys());
  for(let i=0;i<v.count;i++){
   p.fromBufferAttribute(v,i);
   const part=!pet&&!zUp&&geo.userData.partSize?Math.floor(i/geo.userData.partSize):-1;
   const limb=part>=2?(part-2)%5:-1;
   const start=part<7?5:10;
   for(let k=0;k<bones.length;k++){
    if(part>=0){
     const allowed=part===0?k<=2:part===1?k===3||k===4:limb===4?k===3:
      limb===0?k===0||k===start+3||k===start+4:k>=start&&k<=start+2;
     if(!allowed){p4[k]=0;continue}
    }
    let d=p.distanceToSquared(loc[k]);
    // Attenuate cross-body influence between the arm and the torso.
    if(!pet&&k>=5&&/shoulder|elbow|hand/.test(bones[k].name)){
     const span=loc[k].x-loc[1].x;
     const along=(p.x-loc[1].x)/(span||1);
     if(part<0){
      // Prevent low wrists influencing the pelvis on standing figures.
      const outer=T.MathUtils.smoothstep(along,.65,.92);
      const above=T.MathUtils.smoothstep((p.y-box.min.y)/size.y,.27,.39);
      if(!outer||!above){p4[k]=0;continue}
      d-=radius*radius*Math.log(outer*above);
     }
    }
    if(k===4)d+=4*(p.y-loc[4].y)**2;
    p4[k]=Math.exp(-d/(radius*radius))*(k===4?Math.max(0,Math.min(1,(p.z-jawZ)/radius))*.35:1);
   }
   if(part>=0&&(limb===4||limb===3)){
    p4.fill(0);p4[limb===3?start+2:3]=1;
   }
   order.sort((a,b)=>p4[b]-p4[a]);
   const cutoff=p4[order[4]]||0;
   let total=0;
   for(let k=0;k<4;k++){
    j[i*4+k]=order[k];w[i*4+k]=p4[order[k]]-cutoff;total+=w[i*4+k];
   }
   if(total>0)for(let k=0;k<4;k++)w[i*4+k]/=total;
   else w[i*4]=1;
  }
  geo.setAttribute('skinIndex',new T.Uint16BufferAttribute(j,4));
  geo.setAttribute('skinWeight',new T.Float32BufferAttribute(w,4));
  if(!geo.attributes.normal)geo.computeVertexNormals();
  const mesh=new T.SkinnedMesh(geo,mat);model.add(mesh);mesh.bind(skeleton,new T.Matrix4());mesh.frustumCulled=false;
 }
 return model;
}
