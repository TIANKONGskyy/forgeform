"""Multi-view initialization and robust camera refinement, in OpenCV coordinates."""
import cv2
import numpy as np
from scipy.spatial import cKDTree


def refine(K, cameras, X, tracks, reference):
    """Alternate robust multi-ray triangulation and pose updates, fixing the gauge."""
    f = K[0, 0]
    obs = (tracks - K[:2, 2]) / f
    valid = np.isfinite(obs).all(-1)
    rays = np.concatenate((np.nan_to_num(obs), np.ones((*valid.shape, 1))), axis=-1)
    rays /= np.linalg.norm(rays, axis=-1, keepdims=True)
    P = cameras.copy()
    points = X.copy()

    def residual():
        v = points @ P[:, :, :3].transpose(0, 2, 1) + P[:, None, :, 3]
        err = np.linalg.norm(v[:, :, :2] / np.maximum(v[:, :, 2:], .01) - obs, axis=-1) * f
        return np.where(valid, err, np.inf)

    errors = residual()
    keep = valid & (errors < 3)
    initial = np.median(errors[keep])
    for _ in range(4):
        R = P[:, :, :3]
        centers = -np.einsum("nji,nj->ni", R, P[:, :, 3])
        directions = rays @ R
        proj = np.eye(3) - directions[..., None] * directions[:, :, None, :]
        weights = np.where(errors < 5, 1 / (1 + (errors / 1.5)**2), 0)
        A = (weights[..., None, None] * proj).sum(axis=0)
        b = np.einsum("kn,knij,kj->ni", weights, proj, centers)
        # Damping keeps poorly observed points near their original estimates.
        estimate = np.linalg.solve(A + 1e-4*np.eye(3), (b + 1e-4*X)[..., None])[..., 0]
        ok = (weights.sum(0)>2) & (estimate[:, 2]>.25) & (estimate[:, 2]<4)
        points[ok] = estimate[ok]
        for j, cam in enumerate(P):
            chosen = errors[j] < 2.5
            if j == reference or chosen.sum() < 30:
                continue
            r, t = cv2.solvePnPRefineLM(points[chosen], tracks[j, chosen], K, None,
                                        cv2.Rodrigues(cam[:, :3])[0], cam[:, 3].copy())
            P[j] = np.c_[cv2.Rodrigues(r)[0], t]
        errors = residual()
    final = np.median(errors[keep])
    if final < initial and np.isfinite(P).all():
        return P, points, float(final)
    return cameras, X, float(initial)


def depth_map(gray, P, X, focal, j, training):
    """Plane sweep from neighboring cameras, regularized by sparse landmark depth."""
    h, w = gray[j].shape
    center = np.array([w/2, h/2], np.float32)
    R, t = P[j, :, :3], P[j, :, 3]
    vertices = X @ R.T + t
    vertices = vertices[vertices[:, 2] > .1]
    if len(vertices) < 8:
        raise ValueError("可见特征不足，请减小镜头移动范围")
    xy = vertices[:, :2]*focal/vertices[:, 2:] + center
    y, x = np.mgrid[:h:4, :w:4]
    _, ids = cKDTree(xy).query(np.c_[x.ravel(), y.ravel()], k=6)
    coarse = np.median(vertices[ids, 2], axis=1).reshape(x.shape)
    prior = cv2.resize((1/coarse).astype(np.float32), (w,h)).clip(.32, 3.)
    positions = -np.einsum("nji,nj->ni", P[:, :, :3], P[:, :, 3])
    offsets = np.linalg.norm(positions-positions[j], axis=1)
    others = [i for i in training if i != j and offsets[i] > .012]
    others.sort(key=lambda i: abs(offsets[i]-.08)+abs(i-j)*.003)
    if not others:
        return 1/prior
    y, x = np.mgrid[:h,:w].astype(np.float32)
    rays = np.stack(((x-center[0])/focal, (y-center[1])/focal, np.ones_like(y)), -1)
    neighbors = []
    for i in others[:3]:
        rotation = P[i,:,:3] @ R.T
        shift = P[i,:,3] - rotation @ t
        neighbors.append((gray[i], rays @ rotation.T.astype(np.float32), shift.astype(np.float32)))
    best, result = np.full_like(x, np.inf), prior.copy()
    for delta in np.linspace(-.5, .5, 33, dtype=np.float32):
        inv = (prior + delta).clip(.32, 3.)
        costs = []
        for image, projection, shift in neighbors:
            q = projection + inv[:,:,None]*shift
            src = q[:,:,:2]*(focal/np.maximum(q[:,:,2:],.01))+center
            warped = cv2.remap(image,src.astype(np.float32),None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT,borderValue=-150.)
            costs.append(cv2.blur(np.minimum(np.abs(warped-gray[j]),45.),(5,5)))
        # Drop one inconsistent observation at occlusion boundaries.
        cost = (np.mean(np.sort(costs,axis=0)[:2],axis=0) + 6*abs(delta))
        mask = cost < best
        result[mask] = inv[mask]
        best[mask] = cost[mask]
    return 1/cv2.medianBlur(result,5)


def multi_seed(rgb, P, X, fx, ref, training, progress):
    h,w = rgb.shape[1:3]
    ratio = min(1., 352/max(w,h))
    gray = [cv2.resize(cv2.cvtColor(im,cv2.COLOR_RGB2GRAY),(round(w*ratio),round(h*ratio)),
                       interpolation=cv2.INTER_AREA)*255 for im in rgb]
    # More anchor views expose surfaces that only appear at one end of the
    # short clip; 9 evenly spaced interior anchors + ref + endpoints.
    anchors = list(dict.fromkeys([ref, training[0], training[-1]]+
                   [training[round(i*(len(training)-1)/9)] for i in range(1,10)]))
    y,x = np.mgrid[:h:1.55,:w:1.55]
    xy = np.c_[x.ravel(), y.ravel()].astype(np.float32)
    center = np.array([w/2,h/2],np.float32)
    rays = np.c_[(xy-center)/fx, np.ones(len(xy),np.float32)]
    xyz = np.empty((0,3),np.float32)
    colors = []
    for k,j in enumerate(anchors):
        progress(19+int(11*k/len(anchors)),f"多视角深度与遮挡补点 · {k+1}/{len(anchors)}")
        R,t = P[j,:,:3].astype(np.float32),P[j,:,3].astype(np.float32)
        depth = cv2.resize(depth_map(gray,P,X,fx*ratio,j,training),(w,h))
        z = cv2.remap(depth,x.astype(np.float32),y.astype(np.float32),cv2.INTER_LINEAR,
                      borderMode=cv2.BORDER_REPLICATE).ravel()
        mask = np.ones(len(z),bool)
        if k:
            projected = xyz @ R.T + t
            projected = projected[projected[:,2]>.05]
            if not len(projected):
                continue
            uv = projected[:,:2]*fx/projected[:,2:]+center
            # Seed newly exposed surfaces, not just uncovered image borders.
            dist,idx = cKDTree(uv).query(xy)
            mask = (dist>1.45) | ((dist>1.) & (projected[idx,2]>z*1.12))
        samples = (rays[mask]*z[mask,None]-t) @ R
        ok = (samples[:,2]>.1)&(samples[:,2]<4)
        xyz = np.concatenate([xyz,samples[ok]])
        colors.append(rgb[j,y.astype(int),x.astype(int)].reshape(-1,3)[mask][ok])
    return xyz, np.concatenate(colors)
