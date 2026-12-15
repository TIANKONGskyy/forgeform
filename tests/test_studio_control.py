"""Regression checks use a temporary loopback server, temp files and no model inference."""
import hashlib
import http.client
import io
import json
import secrets
import threading
import time
from http.server import ThreadingHTTPServer
import pytest
from tools import agent_api as api, forgeform_agent as cli
from backend import forgeform_ops as ops


@pytest.fixture
def control(monkeypatch):
    token = secrets.token_hex(32)
    monkeypatch.setattr(api, "_TOKEN", token)
    monkeypatch.setattr(api, "_JOBS", {})
    with ThreadingHTTPServer(("127.0.0.1", 0), api.Handler) as server:
        t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval":.02}, daemon=True)
        t.start()
        def send(path, method="GET", body=None, auth=True, headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                h = {"X-Agent-Token": token} if auth else {}
                h.update(headers or {})
                conn.request(method, path, json.dumps(body) if body is not None else None, headers=h)
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()
        yield send
        server.shutdown()
        t.join(1)


def test_authentication_origin_and_body(control,monkeypatch):
    for route in ("/agent/schema","/agent/jobs/not-found","/agent/cloud","/agent/capabilities"):
        assert control(route, auth=False)[0] == 401
    assert control("/agent/cloud","POST",{},auth=False)[0] == 401
    assert control("/agent/health",auth=False)[1]["auth_required"] is True
    assert control("/__forgeform_id",auth=False)[1]["kind"]=="agent"
    assert control("/agent/schema")[0] == 200
    assert control("/agent/cloud","POST",{},headers={"Origin":"https://invalid.example"})[0] == 403
    for data in ([], {}, {"goal":True}, {"goal":"x"*16001}, {"goal":"x","mode":0},
                 {"goal":"x","project":".."}, {"goal":"x","artifact":{"slides":2}}):
        assert control("/agent/run","POST",data)[0] == 400
        assert control("/agent/jobs","POST",data)[0] == 400
    assert control("/agent/jobs","POST",{},headers={"Content-Length":str(api._MAX_BODY+1)})[0] == 413
    assert control("/agent/cloud","POST",{"model":"m","base_url":"https://example.org","activate":"false"})[0]==400
    monkeypatch.setattr(api, "_TOKEN", "")
    assert control("/agent/schema")[0] == 401
    assert control("/agent/cloud","POST",{},auth=False)[0] == 401


def test_jobs_are_bounded(control,monkeypatch):
    monkeypatch.setattr(api, "_MAX_JOBS", 3)
    monkeypatch.setattr(api, "execute", lambda b: {"ok": True,"status":"done"})
    for _ in range(6):
        code,r=control("/agent/jobs","POST",{"goal":"x"})
        assert code==202
        for _ in range(30):
            if control("/agent/jobs/"+r["job_id"])[1]["status"]=="done":break
            time.sleep(.01)
        assert len(api._JOBS)<=3
    monkeypatch.setattr(api, "_JOB_TTL", -1)
    assert control("/agent/jobs/"+r["job_id"])[0] == 404


@pytest.mark.parametrize("kind",["pptx","docx","xlsx","website"])
def test_capability_goal_drives_real_artifacts(kind, tmp_path,monkeypatch):
    from backend import agent, agent_artifacts
    from zipfile import ZipFile
    from pathlib import Path
    monkeypatch.setattr(agent_artifacts,"OUT",tmp_path)
    monkeypatch.setattr(agent,"_artifact_outline",lambda *a:{})
    goal="植物园春日开放计划"
    result=api.execute({"goal":goal,"capability":kind})
    path=Path(result["output"]["artifacts"][0]["path"])
    assert path.is_file()
    if kind=="website":
        assert goal in path.read_text("utf-8")
    else:
        with ZipFile(path) as doc:
            assert any(goal.encode() in doc.read(n) for n in doc.namelist() if n.endswith(".xml"))


def test_ops_read_only_and_recursive_redaction(tmp_path,monkeypatch):
    monkeypatch.setattr(cli,"ROOT",tmp_path)
    monkeypatch.setattr(ops,"ROOT",tmp_path)
    monkeypatch.setattr(ops,"AGENT_OUT",tmp_path/"agent")
    conf={"agent":{"api_key":"not-for-output","headers":{"x":"not-for-output"},
                   "nested":[{"token":"not-for-output"}],"url":"https://local/?key=not-for-output"}}
    (tmp_path/"config.json").write_text(json.dumps(conf))
    assert "not-for-output" not in json.dumps(cli.config_get("agent"))
    assert cli.config_get("agent.headers.x")["value"]=="***"
    assert "not-for-output" not in json.dumps(cli.config_get("?key=not-for-output"))
    (tmp_path/"projects"/"demo").mkdir(parents=True)
    (tmp_path/"projects"/"demo"/"model.glb").write_bytes(b"fixture")
    assert ops.outputs("all")["count"]==1
    assert not ops.outputs(limit="abc")["ok"]
    assert not ops.outputs(kind=123)["ok"]
    monkeypatch.setattr(cli,"run",lambda *a,**k: pytest.fail("unexpected bootstrap"))
    assert ops.update()["read_only"]
    for confirm in (True,"false","0",1):
        assert not ops.dispatch("forgeform_update",{"action":"update","confirm":confirm})["ok"]
        assert not cli.update(False,True,confirm)["ok"]


def test_service_identity_not_port(monkeypatch):
    monkeypatch.setattr(cli,"_port_open",lambda *a,**k:True)
    monkeypatch.setattr(cli,"_probe",lambda *a:{"kind":"app","root":str(cli.ROOT)})
    report=cli.status()
    assert report["app_7860"] and not report["agent_api_7862"] and not report["studio_7861"]


def test_download_rejects_invalid_and_preserves_good_copy(tmp_path,monkeypatch):
    monkeypatch.setattr(ops,"ROOT",tmp_path)
    raw=b"@echo off\r\nrem ForgeForm\r\n"+b"rem fixture\r\n"*100
    class Response(io.BytesIO):
        status=200
        headers={"Content-Type":"application/octet-stream"}
        def geturl(self):return "https://zykt.space/downloads/forgeform-setup.bat"
    monkeypatch.setattr(ops.urllib.request,"urlopen",lambda *a,**k: Response(raw))
    target=tmp_path/"outputs"/"downloads"/"forgeform-setup.bat"
    assert not ops.download(sha256="0"*64)["ok"] and not target.exists()
    assert ops.download(sha256=hashlib.sha256(raw).hexdigest())["verified"]
    original=target.read_bytes()
    Response.status=403
    assert not ops.download()["ok"]
    Response.status=200
    raw=b"<html>"+b"."*1960+b"</html>"
    assert not ops.download()["ok"]
    Response.headers={"Content-Type":"text/html"}
    assert not ops.download()["ok"]
    assert target.read_bytes()==original and not list(target.parent.glob("*.part"))


def test_ops_reject_writes_when_gpu_busy(monkeypatch):
    from backend import gpu_state
    monkeypatch.setattr(gpu_state,"state",lambda:"generating")
    for name,args in [("forgeform_config",{"action":"set"}),("forgeform_download",{}),("forgeform_verify",{})]:
        assert "GPU" in ops.dispatch(name,args)["error"]

