import io
import json
import threading
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import numpy as np
import pytest
from backend.gs_jobs import GaussianJobs
from backend.studio import Studio, make_server


def test_reject_bad_clip(tmp_path):
    jobs = GaussianJobs(tmp_path)
    for params in [(0,0,6,"fast"),(10,-1,1,"fast"),(4,1,30,"fine"),(4,0,1,"large")]:
        with pytest.raises(ValueError):
            jobs.start(io.BytesIO(),*params)
    with pytest.raises(ValueError):
        jobs.start(io.BytesIO(b"bad"),10,0,6,"fast")
    assert not list(tmp_path.rglob("input.video"))
    assert jobs.history()["job"]["state"]=="failed"


def test_routes_require_token_and_only_serve_results(tmp_path):
    studio = Studio(root=tmp_path)
    server = make_server(studio,0)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        def call(path, auth=True, body=None):
            req=Request(f"http://127.0.0.1:{server.server_port}/api/gaussian/"+path, data=body)
            if auth:
                req.add_header("X-Studio-Token",studio.token)
            try:
                with urlopen(req,timeout=5) as r:
                    return r.status,r.read()
            except HTTPError as exc:
                return exc.code,None
        assert call("status",False)[0]==403
        assert call("start",False,b"bad")[0]==403
        assert call("start",True,b"")[0]==400
        assert call("cancel",True,b'{"id":"wrong"}')[0]==400
        key="20260101120000-123456789a"
        d=tmp_path/"outputs"/"gaussian"/key
        d.mkdir(parents=True)
        (d/"report.json").write_text("{}")
        (d/"scene.ply").write_bytes(b"ply")
        (d/"reference.jpg").write_bytes(b"jpg-ref")
        assert json.loads(call("status")[1])["history"]==[key]
        assert call(key+"/scene.ply")== (200,b"ply")
        assert call(key+"/reference.jpg")== (200,b"jpg-ref")
        assert call(key+"/input.video")[0]==404
        assert call("../report.json")[0]==404
    finally:
        server.shutdown()
        server.server_close()


def test_static_and_blank_frames():
    pytest.importorskip("cv2")
    from backend.gs_reconstruct import poses
    rng=np.random.default_rng(14)
    for im in [np.zeros((240,320,3),np.uint8),rng.integers(0,255,(240,320,3),dtype=np.uint8)]:
        with pytest.raises(ValueError,match="视差不足|清晰纹理"):
            poses(np.stack([im]*12))


def test_compositing_and_export(tmp_path):
    torch=pytest.importorskip("torch")
    pytest.importorskip("cv2")
    from backend.gs_reconstruct import render,write_cloud
    xyz=torch.tensor([[0.,0.,2.],[0.,0.,1.]],requires_grad=True)
    color=torch.tensor([[1.,0.,0.],[0.,1.,0.]])
    offsets=torch.cartesian_prod(torch.arange(-2,3),torch.arange(-2,3))
    image=render(torch,xyz,torch.zeros(2),torch.zeros(2),color,torch.eye(3,4),1,8,8,offsets)
    assert torch.allclose(image[4,4],torch.tensor([.25,.5,0.]))
    image.sum().backward()
    assert torch.isfinite(xyz.grad).all()
    write_cloud(tmp_path,xyz.detach().numpy(),np.zeros(2),np.zeros(2),color.numpy())
    assert (tmp_path/"scene.splat").stat().st_size==64
    assert len((tmp_path/"scene.ply").read_bytes().split(b"end_header\n")[1])==136


def test_reference_view_is_wired():
    """The untouched reference frame is saved/exported and can be compared in UI."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    html = (root / "ui/perform/gaussian.html").read_text(encoding="utf-8")
    js = (root / "ui/perform/gaussian.js").read_text(encoding="utf-8")
    rec = (root / "backend/gs_reconstruct.py").read_text(encoding="utf-8")
    jobs = (root / "backend/gs_jobs.py").read_text(encoding="utf-8")
    for token in ('id="reference"', 'id="compare"', 'data-export="reference.jpg"', "原图对照"):
        assert token in html, token
    assert "reference.jpg" in js and "comparing" in js
    assert 'folder/"reference.jpg"' in rec and "reference_image=True" in rec
    assert '"reference.jpg"' in jobs


def test_model_to_gaussian_and_agent_entry_are_wired():
    """GLB -> turntable WebM -> Gaussian, Agent tools, and gallery deep link."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    html = (root / "ui/perform/gaussian.html").read_text(encoding="utf-8")
    js = (root / "ui/perform/gaussian.js").read_text(encoding="utf-8")
    studio = (root / "ui/studio.js").read_text(encoding="utf-8")
    gs = (root / "backend/gs_tools.py").read_text(encoding="utf-8")
    assert 'id="model-file"' in html and 'id="model-build"' in html
    assert "importmap" in html and "three.module.js" in html
    assert "renderOrbit" in js and "MediaRecorder" in js and "GLTFLoader" in js
    assert "wanted" in js and "location.search" in js
    assert "sceneResult" in js and "applyMode" in js and "qChanged" in js
    assert "gaussian.html" in studio and "split('?')" in studio
    assert "gaussian_rebuild" in gs and "gaussian_list" in gs
    # MediaRecorder WebM reports fps=1000; extract must fall back to whole-clip sampling.
    rec = (root / "backend/gs_reconstruct.py").read_text(encoding="utf-8")
    assert "not (1 <= fps <= 500)" in rec
