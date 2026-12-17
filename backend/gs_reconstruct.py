"""Offline short-baseline reconstruction. Run in a separate Studio worker."""
import json
import math
import sys
from pathlib import Path

from backend.gs_depth import refine, multi_seed
import cv2
import numpy as np
from scipy.spatial import cKDTree


def progress(p, message):
    print(json.dumps({"progress": p, "message": message}, ensure_ascii=False), flush=True)


def extract(path, start, seconds, pose_images=None):
    # Accept local media containers only, never playlists or URL descriptors.
    with Path(path).open("rb") as fp:
        header = fp.read(12)
    if header[:4] != bytes.fromhex("1a45dfa3") and header[4:8] not in (
            b"ftyp",b"moov",b"mdat",b"wide",b"free"):
        raise ValueError("无法读取视频，请选择本地 MP4、MOV 或 WebM")
    cap = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    frames = []
    def store(img):
        h, w = img.shape[:2]
        size = tuple(round(x*min(1.,1024/max(h,w))) for x in (w,h))
        if min(size) < 140:
            raise ValueError("画幅过窄，请选择普通横屏或竖屏视频")
        if pose_images is not None:
            # Resample once from the original for reproducible feature tracks.
            key_size = tuple(round(x*608/max(h,w)) for x in (w,h))
            pose_images.append(cv2.resize(img, key_size, interpolation=cv2.INTER_AREA))
        frames.append(cv2.resize(img, size, interpolation=cv2.INTER_AREA))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if not cap.isOpened():
            raise ValueError("无法读取视频，请使用本机可解码的 MP4、MOV 或 WebM")
        if cap.get(3)*cap.get(4) > 4096*2304:
            raise ValueError("请先将视频缩小至 4K 以内")
        # MediaRecorder/WebM live files report fps=1000 and a bogus frame count.
        # Decode the whole short clip and sample 29 frames; start/duration are
        # enforced by the UI/worker for those generated clips.
        if not (1 <= fps <= 500) or not count > 1:
            raw = []
            for _ in range(900):
                ok, img = cap.read()
                if not ok:
                    break
                raw.append(img)
            if len(raw) < 10:
                raise ValueError("可解码的帧数不足")
            for k, i in enumerate(np.linspace(0, len(raw)-1, min(29, len(raw)), dtype=int)):
                store(raw[i])
                progress(2+int(13*k/max(1,len(raw)-1)), f"抽取画面 · {len(frames)} 帧")
            return np.stack(frames)
        first = int(start*fps)
        length = min(int(seconds*fps), int(count)-first)
        if length < 10:
            raise ValueError("片段过短，请调整起点，至少保留 10 帧")
        if first and not cap.set(cv2.CAP_PROP_POS_FRAMES, first):
            raise ValueError("视频无法定位到指定位置")
        selected = set(np.linspace(0, length-1, min(29, length), dtype=int))
        for i in range(length):
            if not cap.grab():
                break
            if i in selected:
                ok, img = cap.retrieve()
                if not ok:
                    continue
                store(img)
                progress(2+int(13*i/length), f"抽取画面 · {len(frames)} 帧")
    finally:
        cap.release()
    if len(frames) < 10:
        raise ValueError("可解码的帧数不足")
    return np.stack(frames)


def track(gray, ref):
    h,w = gray[0].shape
    mask = np.zeros((h,w), np.uint8)
    mask[10:-20,8:-8] = 255
    p = cv2.goodFeaturesToTrack(gray[ref], 2700, .002, 5, mask=mask)
    if p is None or len(p) < 80:
        raise ValueError("缺少清晰纹理，请避免模糊、纯色或黑屏画面")
    p = p[:,0]
    uv = np.full((len(gray),len(p),2),np.nan,np.float32)
    uv[ref] = p
    opts = dict(winSize=(19,19),maxLevel=3)
    for step in (-1,1):
        ids = np.arange(len(p))
        for j in range(ref+step,len(gray) if step>0 else -1,step):
            if len(ids)<25:
                break
            a = uv[j-step,ids]
            b,s,e = cv2.calcOpticalFlowPyrLK(gray[j-step],gray[j],a,None,**opts)
            c,t,_ = cv2.calcOpticalFlowPyrLK(gray[j],gray[j-step],b,None,**opts)
            good = (s.ravel()>0)&(t.ravel()>0)&(e.ravel()<24)&(np.linalg.norm(a-c,axis=1)<1.0)
            ids = ids[good]
            uv[j,ids] = b[good]
    return uv


def poses(frames, optimize=True, pose_images=None):
    h,w = frames.shape[1:3]
    ratio = 608/max(h,w)
    shape = (round(w*ratio), round(h*ratio))
    if pose_images is None:
        pose_images = [cv2.resize(f,shape,interpolation=cv2.INTER_AREA) for f in frames]
    gray = [cv2.cvtColor(f,cv2.COLOR_BGR2GRAY) for f in pose_images]
    ref = len(gray)//2
    h,w = gray[0].shape
    f = .82*max(h,w)
    K = np.array([[f,0,w/2],[0,f,h/2],[0,0,1.]])
    uv = track(gray,ref)
    origin = np.eye(3,4)
    best = 0
    for j in range(0,len(gray),2):
        ids = np.flatnonzero(np.isfinite(uv[j,:,0]))
        if len(ids)<70 or abs(j-ref)<2:
            continue
        a,b = uv[ref,ids],uv[j,ids]
        if np.median(np.linalg.norm(a-b,axis=1))<4:
            continue
        # Reject pure rotation, a planar pan or digital zoom with no depth signal.
        _,flat = cv2.findHomography(a,b,cv2.RANSAC,2.)
        if flat is not None and flat.mean()>.94:
            continue
        E,mask = cv2.findEssentialMat(a,b,K,method=cv2.RANSAC,prob=.999,threshold=.85)
        if E is None or E.shape!=(3,3):
            continue
        _,R,t,inliers = cv2.recoverPose(E,a,b,K,mask=mask)
        m = inliers.ravel()>0
        if m.sum()<60:
            continue
        X = cv2.triangulatePoints(K@origin,K@np.c_[R,t],a[m].T,b[m].T)
        X = (X[:3]/X[3]).T
        score = len(X)*min(.18,1/np.median(X[:,2]))
        if score>best:
            best = score
            landmarks = X,ids[m]
    if not best:
        raise ValueError("视差不足，请绕静止主体缓慢横移，避免固定机位、纯转动或画面切换")
    X,ids = landmarks
    X = X/np.median(X[:,2])
    cameras = {ref:origin}
    errors = []
    for j in range(len(gray)):
        if j==ref:
            continue
        p = uv[j,ids]
        m = np.isfinite(p[:,0])
        if m.sum()<40:
            continue
        ok,r,t,ii = cv2.solvePnPRansac(X[m],p[m],K,None,iterationsCount=150,reprojectionError=2.5)
        if not ok or len(ii)<max(34,.38*m.sum()):
            continue
        a,b = X[m][ii.ravel()],p[m][ii.ravel()]
        r,t = cv2.solvePnPRefineLM(a,b,K,None,r,t)
        errors.append(np.median(np.linalg.norm(cv2.projectPoints(a,r,t,K,None)[0][:,0]-b,axis=1)))
        cameras[j] = np.c_[cv2.Rodrigues(r)[0],t]
    if len(cameras)<8:
        raise ValueError("有效机位不足 8 个，请缩短片段，保持镜头稳定、主体静止")
    order = sorted(cameras)
    trajectory = np.stack([cameras[i] for i in order])
    error = float(np.median(errors))
    if optimize:
        trajectory, X, error = refine(K,trajectory,X,uv[order][:,ids],order.index(ref))
    K[:2] /= ratio
    return K, trajectory, frames[order], X, uv[ref,ids]/ratio, order.index(ref), error


def seed_points(frames, K, P, X, uv, ref, width):
    # Interpolate landmark depth, then refine the observed rays during training.
    h,w = frames[ref].shape[:2]
    scale = width/max(h,w)
    size = (round(w*scale),round(h*scale))
    rgb = np.stack([cv2.resize(im,size,interpolation=cv2.INTER_AREA)[:,:,::-1] for im in frames])/255.
    fx = K[0,0]*scale
    y,x = np.mgrid[0:size[1]:1.35,0:size[0]:1.35]
    xy = np.stack([x.ravel(),y.ravel()],axis=1)
    d,idx = cKDTree(uv*scale).query(xy, k=6)
    depth = np.clip(np.median(X[idx,2],axis=1),.38,2.8)
    rays = np.c_[(xy-np.array(size)/2)/fx,np.ones(len(xy))]
    xyz = rays*depth[:,None]
    color = rgb[ref,y.astype(int),x.astype(int)].reshape(-1,3)
    # Fill disoccluded regions from the end cameras. Only seed missing rays,
    # so a point near the foreground never gets three competing copies.
    for j in (0,len(P)-1):
        R,t = P[j,:,:3],P[j,:,3]
        def project(points):
            v = points@R.T+t
            return fx*v[:,:2]/v[:,2:]+np.array(size)/2, v[:,2]
        projected,z = project(xyz)
        unseen = cKDTree(projected[z>.1]).query(xy)[0]>1.35
        hits,z = project(X)
        ok = z>.1
        neighbors = cKDTree(hits[ok]).query(xy[unseen],k=5)[1]
        depth = np.clip(np.median(z[ok][neighbors],axis=1),.4,2.8)
        extra = (rays[unseen]*depth[:,None]-t)@R
        inside = (extra[:,2]>.16)&(extra[:,2]<3.4)
        xyz = np.concatenate((xyz,extra[inside]))
        color = np.concatenate((color,rgb[j,y.astype(int),x.astype(int)].reshape(-1,3)[unseen][inside]))
    return rgb,fx,xyz,color


def render(torch, xyz, log_scale, opacity, color, camera, focal, h, w, offsets, crop=None):
    """Project diagonal 3D covariances through the pinhole camera Jacobian."""
    p = xyz @ camera[:,:3].T + camera[:,3]
    z = p[:,2].clamp_min(.05)
    uv = p[:,:2]*(focal/z[:,None]) + p.new_tensor([w/2,h/2])
    if crop is not None:
        left,top,w,h = crop
        uv = uv-uv.new_tensor([left,top])
        with torch.no_grad():
            visible = (uv[:,0]>=-4)&(uv[:,1]>=-4)&(uv[:,0]<w+4)&(uv[:,1]<h+4)&(p[:,2]>.05)
            subset = torch.where(visible)[0]
        order = subset[torch.argsort(z[subset])]
    else:
        order = torch.argsort(z)
    uv = uv[order]
    bins = uv.detach().round().long()[:,None,:]+offsets
    x,y = bins.unbind(-1)
    valid = (x>=0)&(x<w)&(y>=0)&(y<h)&(p[order,2,None]>.05)
    ids = (y*w+x)[valid]
    # Stable ordering keeps nearer splats first inside each pixel.
    perm = torch.argsort(ids,stable=True)
    ids = ids[perm]
    dx,dy = (bins-uv[:,None,:]).unbind(-1)
    if log_scale.ndim==1:
        sigma = (log_scale.exp()*focal/z)[order].clamp(.35,1.7)
        d2 = (dx.square()+dy.square())/sigma[:,None].square()
    else:
        var = (log_scale[order].exp()*(focal/z[order,None])).square()
        ray = (p[order,:2]/z[order,None]).clamp(-1.3,1.3)
        jx = camera[0,:3]-ray[:,0:1]*camera[2,:3]
        jy = camera[1,:3]-ray[:,1:2]*camera[2,:3]
        a = (jx.square()*var).sum(1)+.09
        c = (jy.square()*var).sum(1)+.09
        b = (jx*jy*var).sum(1)
        det = (a*c-b*b).clamp_min(.0001)
        d2 = (dx.square()*c[:,None]+dy.square()*a[:,None]-2*dx*dy*b[:,None])/det[:,None]
    alpha = (opacity[order,None].sigmoid()*torch.exp(-.5*d2))[valid][perm]
    alpha = alpha.clamp_max(.995)
    log_t = torch.log1p(-alpha).double()
    exclusive = log_t.cumsum(0)-log_t
    start = torch.ones_like(ids,dtype=torch.bool)
    start[1:] = ids[1:]!=ids[:-1]
    segment = start.long().cumsum(0)-1
    weights = alpha*(exclusive-exclusive[start][segment]).float().exp()
    cid = order[:,None].expand_as(valid)[valid][perm]
    return xyz.new_zeros((h*w,3)).index_add_(0,ids,weights[:,None]*color[cid]).view(h,w,3)


def write_cloud(folder, xyz, log_scale, opacity, color):
    n = len(xyz)
    columns = "x y z nx ny nz f_dc_0 f_dc_1 f_dc_2 opacity scale_0 scale_1 scale_2 rot_0 rot_1 rot_2 rot_3"
    fields = np.zeros((n,17),dtype="<f4")
    fields[:,:3] = xyz
    fields[:,6:9] = (color-.5)/.28209479177387814
    fields[:,9] = opacity
    fields[:,10:13] = log_scale.reshape(n,-1)
    fields[:,13] = 1
    if not np.isfinite(fields).all():
        raise ValueError("训练出现数值异常，请换用稳定片段")
    with (folder/"scene.ply").open("wb") as f:
        f.write((f"ply\nformat binary_little_endian 1.0\nelement vertex {n}\n"+
                 "".join(f"property float {c}\n" for c in columns.split())+"end_header\n").encode())
        fields.tofile(f)
    packed = np.zeros((n,32),np.uint8)
    packed[:,:24] = np.ascontiguousarray(np.c_[xyz,np.exp(fields[:,10:13])],dtype='<f4').view(np.uint8)
    packed[:,24:27] = np.round(color*255)
    packed[:,27] = np.round(255/(1+np.exp(-opacity)))
    packed[:,28:] = [255,128,128,128]
    packed.tofile(folder/"scene.splat")


def train(folder, frames, quality, pose_images=None, precomputed=None, scene=False):
    import torch
    torch.set_num_threads(min(6,torch.get_num_threads()))
    device = "cuda" if torch.cuda.is_available() else "cpu"
    high = quality in ("fine","pro") or scene
    if device=="cpu" and high:
        raise ValueError("精细和超清档需要可用的 CUDA 显卡，请改用快速档")
    if scene:
        width,steps = {"pro":(1024,1650),"fine":(768,950),"fast":(512,500)}[quality]
    else:
        width,steps = {"pro":(1024,1650),"fine":(768,950),"fast":(320,240)}[quality]
    if device=="cpu":
        width,steps = 160,90
    width = min(width,max(frames.shape[1:3]))
    if precomputed is not None:
        # Scene mode: COLMAP poses/points + aligned COLMAP frames.
        K,P,frames,X,uv,ref,error = precomputed
        total = len(P)
        progress(18, f"COLMAP 已定位 {len(P)} 个机位 · {len(X)} 个三维点 · {device.upper()}")
    else:
        total = len(frames)
        K,P,frames,X,uv,ref,error = poses(frames, pose_images=pose_images)
    progress(18, f"定位 {len(P)}/{total} 帧 · {len(X)} 个特征点 · {device.upper()}")
    hold = [i for i in range(2,len(P)-1,6) if i!=ref]
    other = [i for i in range(len(P)) if i not in hold]
    if high:
        ratio = width/max(frames.shape[1:3])
        size = tuple(round(v*ratio) for v in frames.shape[2:0:-1])
        rgb = np.stack([cv2.resize(im,size,interpolation=cv2.INTER_AREA)[:,:,::-1] for im in frames]).astype(np.float32)/255
        fx = K[0,0]*ratio
        coarse = np.stack([cv2.resize(frame,(size[0]//2,size[1]//2),interpolation=cv2.INTER_AREA) for frame in rgb])
        xyz0,col = multi_seed(coarse,P,X,fx/2,ref,other,progress)
    else:
        rgb,fx,xyz0,col = seed_points(frames,K,P,X,uv,ref,width)
    _,h,w,_ = rgb.shape
    if len(col)*(4 if high else 1)>(1_200_000 if scene else 900_000):
        raise ValueError("场景过大，请缩短片段或选择较低画质")
    def tensor(x):
        return torch.as_tensor(x,dtype=torch.float32,device=device)
    offsets = torch.cartesian_prod(*[torch.arange(-3,4,device=device)]*2)
    cam = tensor(P)
    rng = np.random.default_rng(17)
    warmup = 0
    if high:
        # Optimize a low-frequency representation across complete camera views.
        warmup = (480 if quality=="pro" else 340) if not scene else {"pro":480,"fine":340,"fast":240}[quality]
        low = tensor(coarse)
        base = [tensor(v).requires_grad_() for v in
                (xyz0,np.log(2.55*xyz0[:,2]/fx),np.full(len(col),1.7),col)]
        solver = torch.optim.Adam([dict(params=[v],lr=lr) for v,lr in
                                   zip(base,[.52/fx,.021,.04,.023])])
        for step in range(warmup):
            if step%len(other)==0:
                rng.shuffle(other)
            index = other[step%len(other)]
            solver.zero_grad(set_to_none=True)
            pred = render(torch,*base,cam[index],fx/2,h//2,w//2,offsets)
            residual = pred-low[index]
            (residual.abs().mean()+.3*residual.square().mean()).backward()
            solver.step()
            with torch.no_grad():
                base[1].clamp_(math.log(.9/fx),math.log(5/fx))
                base[2].clamp_(-6,6)
                base[3].clamp_(0,1)
            if step%25==0:
                progress(30+int(step*21/warmup),f"全画幅几何优化 · {step+1}/{warmup}")
        # Split each parent parallel to the reference sensor, conserving approximate area.
        with torch.no_grad():
            children = tensor([[-1,-1,0],[1,-1,0],[-1,1,0],[1,1,0]])
            pos = base[0][:,None,:]+children[None]*base[1].exp()[:,None,None]*.55
            xyz0 = pos.reshape(-1,3).cpu().numpy()
            initial = (base[1]-math.log(1.85)).repeat_interleave(4).cpu().numpy()
            opacity0 = base[2].repeat_interleave(4).cpu().numpy()
            col = base[3].repeat_interleave(4,dim=0).cpu().numpy()
        del base,solver
    else:
        initial = np.log(1.12*xyz0[:,2]/fx)
        opacity0 = np.full(len(col),1.6)
    if high:
        initial = np.repeat(initial[:,None],3,axis=1)
    params = [tensor(x).requires_grad_() for x in (xyz0,initial,opacity0,col)]
    xyz,scale,alpha,color = params
    opt = torch.optim.Adam([dict(params=[p],lr=lr) for p,lr in zip(params,[.075/fx,.012,.021,.014] if high else [.22/fx,.021,.035,.024])])
    target = tensor(rgb)
    def view(i,crop=None):
        return render(torch,*params,cam[i],fx,h,w,offsets,crop)
    @torch.no_grad()
    def measure_gaps(angle):
        # Accumulated opacity is order-independent. No RGB or viewer gap fill.
        rad = math.radians(angle)
        c,s = math.cos(rad),math.sin(rad)
        camera = tensor([[c,0,s,-s],[0,1,0,0],[-s,0,c,1-c]])
        opaque = torch.ones_like(color)
        coverage = torch.empty((h,w),device=device)
        for y in range(0,h,256):
            for x in range(0,w,256):
                crop = (x,y,min(256,w-x),min(256,h-y))
                coverage[y:y+256,x:x+256] = render(
                    torch,xyz,scale,alpha,opaque,camera,fx,h,w,offsets,crop)[:,:,0]
        return round(100*float((coverage<.5).float().mean()),2)

    @torch.no_grad()
    def full(i):
        if not high:
            return view(i)
        image = torch.empty_like(target[i])
        for y in range(0,h,256):
            for x in range(0,w,256):
                image[y:y+256,x:x+256] = view(i,(x,y,min(256,w-x),min(256,h-y)))
        return image
    @torch.no_grad()
    def score():
        losses = [float((target[i]-full(i)).square().mean()) for i in hold]
        return round(-10*math.log10(max(np.mean(losses),1e-10)),2)
    before = score()
    begin = 51 if high else 30
    progress(begin,f"{w} × {h} · {len(col):,} 个高斯 · 开始优化")
    # Shuffle tiles separately per camera to cover edges as often as the center.
    tile = 224
    tiles = [(i,x,y,min(tile,w-x),min(tile,h-y)) for i in other
             for y in range(0,h,tile) for x in range(0,w,tile)] if high else [(i,0,0,w,h) for i in other]
    for step in range(steps):
        if step%len(tiles)==0:
            rng.shuffle(tiles)
        if step==int(steps*.72):
            for group in opt.param_groups:
                group["lr"] *= .25
        i,x,y,tw,th = tiles[step%len(tiles)]
        opt.zero_grad(set_to_none=True)
        pred = view(i,(x,y,tw,th) if high else None)
        truth = target[i,y:y+th,x:x+tw]
        residual = pred-truth
        loss = residual.abs().mean()+.3*residual.square().mean()
        if high and min(th,tw)>1:
            loss = loss + .09*(residual.diff(dim=0).abs().mean()+residual.diff(dim=1).abs().mean())
        loss.backward()
        opt.step()
        with torch.no_grad():
            color.clamp_(0,1)
            scale.clamp_(math.log(.25/fx),math.log(3.2/fx))
            alpha.clamp_(-6,6)
        if step%20==0:
            progress(begin+int((94-begin)*step/steps),f"{w} × {h} · 优化 {step+1}/{steps} · 误差 {loss.item():.4f}")
    with torch.no_grad():
        progress(95,"验证未参与颜色训练的机位")
        after = score()
        preview = torch.cat([full(i) for i in [hold[0],ref,hold[-1]]],1)
        cv2.imwrite(str(folder/"preview.jpg"),(preview.cpu().numpy()[:,:,::-1]*255).clip(0,255).astype(np.uint8))
        # Keep the untouched reference frame so the UI can compare it with
        # the reconstructed view instead of showing only synthetic renders.
        cv2.imwrite(str(folder/"reference.jpg"),(np.clip(rgb[ref],0,1)[:,:,::-1]*255).astype(np.uint8))
        write_cloud(folder,*(x.detach().cpu().numpy() for x in params))
    gaps = {}
    if high:
        progress(98,"检查左右 40° 视角的未覆盖区域")
        gaps = {str(angle): measure_gaps(angle) for angle in (-40,40)}
    report = dict(gaps_percent=gaps,reference_image=True,mode="scene" if scene else "object",frames=len(P),sampled=total,landmarks=len(X),width=w,height=h,focal=fx,device=device,
                  points=len(xyz),steps=steps+warmup,warmup=warmup,holdout=hold,psnr_before=before,psnr=after,quality=quality,
                  anisotropic=high,median_error=round(error,3),reference=ref,cameras=P.tolist())

    if not (folder/"preview.jpg").exists():
        raise ValueError("预览保存失败，请检查剩余空间")
    if not (folder/"reference.jpg").exists():
        raise ValueError("参考原图保存失败，请检查剩余空间")
    tmp = folder/"report.tmp"
    tmp.write_text(json.dumps(report,allow_nan=False),encoding="utf8")
    tmp.replace(folder/"report.json")
    progress(100,f"已生成 {len(xyz):,} 个高斯 · 留出视角 PSNR {after} dB")


if __name__=="__main__":
    path,start,duration,quality = sys.argv[1:]
    cv2.setNumThreads(4)
    try:
        pose_images = []
        frames = extract(path,float(start),float(duration),pose_images)
        progress(16,"估计相机轨迹与三维特征")
        train(Path(path).parent,frames,quality,pose_images)
    except ValueError as exc:
        progress(0,str(exc))
        sys.exit(2)
