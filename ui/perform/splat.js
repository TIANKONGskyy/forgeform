// Local exports use axis-aligned 3D covariances. Render them back-to-front
// in the OpenCV camera convention (+Z forward, +Y down).
export function splatViewer(canvas, slider, reset) {
  const gl=canvas.getContext('webgl2',{alpha:false,antialias:false});
  if(!gl) throw Error('无法启用 WebGL 2');
  const program=gl.createProgram();
  function shader(type,body){
    const s=gl.createShader(type);
    gl.shaderSource(s,'#version 300 es\nprecision highp float;\n'+body);
    gl.compileShader(s);
    if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(s));
    gl.attachShader(program,s);
  }
  shader(gl.VERTEX_SHADER,`
    layout(location=0) in vec3 xyz;
    layout(location=1) in vec3 sigma;
    layout(location=2) in vec4 rgba;
    uniform vec4 a,b,c;
    uniform vec3 lens;
    uniform vec2 footprint;
    out vec4 tint;
    out vec3 conic;
    void main(){
      vec4 p=vec4(xyz,1.);
      float z=dot(c,p);
      vec2 proj=vec2(dot(a,p),-dot(b,p))*lens.z;
      gl_Position=vec4(2.*proj/lens.xy,0.,z);
      vec2 ray=vec2(dot(a,p),dot(b,p))/max(z,.01);
      vec3 size=sigma*footprint.x*lens.z/max(z,.01);
      vec3 jx=(a.xyz-c.xyz*ray.x)*size, jy=(b.xyz-c.xyz*ray.y)*size;
      float xx=dot(jx,jx)+.09, yy=dot(jy,jy)+.09, xy=dot(jx,jy);
      float det=max(xx*yy-xy*xy,.0001);
      gl_PointSize=clamp(6.*sqrt(max(xx,yy)),1.,128.);
      conic=vec3(yy,-2.*xy,xx)*gl_PointSize*gl_PointSize/det;
      tint=vec4(rgba.rgb,rgba.a*footprint.y);
    }`);
  shader(gl.FRAGMENT_SHADER,`
    in vec4 tint;
    in vec3 conic;
    out vec4 result;
    void main(){
      vec2 d=gl_PointCoord-.5;
      result=vec4(tint.rgb,tint.a*exp(-.5*dot(conic,vec3(d.x*d.x,d.x*d.y,d.y*d.y))));
    }`);
  gl.linkProgram(program);
  if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  gl.enable(gl.BLEND);
  gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);
  gl.bindBuffer(gl.ARRAY_BUFFER,gl.createBuffer());
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,gl.createBuffer());
  gl.vertexAttribPointer(0,3,gl.FLOAT,false,32,0);
  gl.vertexAttribPointer(1,3,gl.FLOAT,false,32,12);
  gl.vertexAttribPointer(2,4,gl.UNSIGNED_BYTE,true,32,24);
  for(let i=0;i<3;i++)gl.enableVertexAttribArray(i);
  let report,points,ids,depth,bins,yaw=0,pitch=0,zoom=1,queued=false;
  const counts=new Uint32Array(65536);
  function sortDepth(c){
    // Stable counting sort for interactive camera movement on dense scenes.
    let low=Infinity,high=-Infinity;
    for(let i=0;i<ids.length;i++){
      const z=points[8*i]*c[0]+points[8*i+1]*c[1]+points[8*i+2]*c[2];
      depth[i]=z;
      low=Math.min(low,depth[i]);high=Math.max(high,depth[i]);
    }
    counts.fill(0);
    const factor=65535/Math.max(1e-8,high-low);
    for(let i=0;i<ids.length;i++){
      bins[i]=Math.min(65535,(high-depth[i])*factor);
      counts[bins[i]]++;
    }
    let start=0;
    for(let i=0;i<counts.length;i++){
      const count=counts[i];counts[i]=start;start+=count;
    }
    for(let i=0;i<ids.length;i++)ids[counts[bins[i]]++]=i;
  }
  const mix=(a,b,u)=>a.map((x,i)=>x*Math.cos(u)+b[i]*Math.sin(u));
  function draw(){
    queued=false;
    if(!report||!canvas.clientWidth||canvas.hidden)return;
    const dpr=Math.min(1.5,devicePixelRatio);
    canvas.width=Math.round(canvas.clientWidth*dpr);
    canvas.height=Math.round(canvas.clientHeight*dpr);
    const w=canvas.width,h=canvas.height;
    gl.viewport(0,0,w,h);
    const [x,y,z]=report.cameras[+slider.value].map(r=>r.slice());
    // Rotate around a point one normalized scene unit ahead of the camera.
    z[3]-=1;
    const a=mix(x,z,yaw),back=mix(z,x,-yaw),b=mix(y,back,pitch),c=mix(back,y,-pitch);
    c[3]+=1;
    const focal=report.focal*Math.min(w/report.width,h/report.height)*zoom;
    for(const [key,row] of Object.entries({a,b,c}))gl.uniform4fv(gl.getUniformLocation(program,key),row);
    gl.uniform3f(gl.getUniformLocation(program,'lens'),w,h,focal);
    sortDepth(c);
    const label=document.getElementById('angle');
    if(label){
      const best=Math.max(...report.cameras.map(m=>m[2][0]*c[0]+m[2][1]*c[1]+m[2][2]*c[2]));
      const gap=Math.acos(Math.min(1,Math.max(-1,best)))*180/Math.PI;
      label.textContent='水平 '+Math.round(yaw*180/Math.PI)+'° · 俯仰 '+Math.round(pitch*180/Math.PI)+'°'+
        (gap>12?' · 远离实拍方向，可能出现缺口':'');
    }
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,ids,gl.DYNAMIC_DRAW);
    gl.clearColor(.045,.08,.11,1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    if(!wide){
      const scale=Math.min(w/report.width,h/report.height);
      gl.enable(gl.SCISSOR_TEST);
      gl.scissor(Math.floor((w-report.width*scale)/2),Math.floor((h-report.height*scale)/2),
        Math.round(report.width*scale),Math.round(report.height*scale));
    }
    // Only residual transparency receives the lower-frequency splat layer.
    // Keep the original reconstruction and exported data unchanged.
    const footprint=gl.getUniformLocation(program,'footprint');
    if (support && support.checked){
      gl.uniform2f(footprint,2.4,.32);
      gl.drawElements(gl.POINTS,ids.length,gl.UNSIGNED_INT,0);
    }
    gl.uniform2f(footprint,1.,1.);
    gl.drawElements(gl.POINTS,ids.length,gl.UNSIGNED_INT,0);
    gl.disable(gl.SCISSOR_TEST);
  }
  function refresh(){if(!queued){queued=true;requestAnimationFrame(draw)}}
  const support=document.getElementById('support');
  if(support)support.onchange=refresh;
  let wide=false;
  const framing=document.getElementById('framing');
  framing.onclick=()=>{wide=!wide;framing.textContent=wide?'原画幅':'完整场景';refresh()};
  slider.oninput=refresh;
  reset.onclick=()=>{yaw=pitch=0;zoom=1;slider.value=report.reference;refresh()};
  canvas.onpointerdown=e=>canvas.setPointerCapture(e.pointerId);
  canvas.onpointermove=e=>{
    if(!canvas.hasPointerCapture(e.pointerId))return;
    yaw=Math.max(-1.05,Math.min(1.05,yaw-e.movementX*.004));
    pitch=Math.max(-.7,Math.min(.7,pitch-e.movementY*.004));
    refresh();
  };
  canvas.onwheel=e=>{e.preventDefault();zoom=Math.min(4,Math.max(.6,zoom*Math.exp(-e.deltaY*.001)));refresh()};
  new ResizeObserver(refresh).observe(canvas);
  return (data,meta)=>{
    if(data.byteLength!==meta.points*32)throw Error('高斯文件长度异常');
    report=meta;points=new Float32Array(data);
    ids=Uint32Array.from({length:meta.points},(_,i)=>i);
    depth=new Float32Array(ids.length);bins=new Uint16Array(ids.length);
    gl.bufferData(gl.ARRAY_BUFFER,data,gl.STATIC_DRAW);
    slider.max=meta.cameras.length-1;
    reset.onclick();
  };
}
