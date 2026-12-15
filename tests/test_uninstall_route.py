"""回归：POST /api/uninstall 必须真的把请求体交给 uninstall_full（2026-12-08）。

笔记本 #118 现场：点「一键卸载」→ Studio 回 500，一个文件都没删。
根因在 `make_server.do_POST`：解析完请求体后变量名叫 `data`，而
`/api/uninstall` 分支写的是 `post_data` → NameError。

为什么以前的测试抓不到：
  1. `lambda: studio.uninstall_full(post_data)` 是**延迟求值**，NameError 不在
     路由分发时抛，而在 start_job 的工作线程里抛 —— 只断言源码字符串、
     或只测 uninstall_plan/purge，都看不见；
  2. test_uninstall.py 测的是 `uninstall_full` 本身，**根本没经过 HTTP 路由**。

所以这里直接起一个真的 Studio HTTP 服务，用真 socket 打这个路由。
"""
import json
import shutil
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend import studio as studio_mod  # noqa: E402


def _fake_install(base: Path) -> Path:
    root = base / "FakeForgeForm"
    root.mkdir(parents=True)
    (root / "app.py").write_text("# fake", encoding="utf-8")
    (root / "VERSION").write_text("9.9.9", encoding="utf-8")
    for d in ("runtime", "models", "outputs", "logs", "temp", "projects"):
        p = root / d
        p.mkdir()
        (p / "junk.bin").write_bytes(b"x" * 16)
    return root


def test_post_uninstall_passes_request_body_not_undefined_name():
    """真打一次路由：请求体里的开关必须传到 uninstall_full。"""
    base = Path(tempfile.mkdtemp(prefix="ff-uninst-route-"))
    called = {}
    server = None
    try:
        root = _fake_install(base)
        st = studio_mod.Studio(root=str(root))

        # 只观察「路由传进来的 data 是什么」，不真删目录（_die_soon 会 os._exit）
        def fake_uninstall(data=None):
            called["data"] = data
            return {"ok": True, "report": [], "leftovers": [], "message": "ok"}

        st.uninstall_full = fake_uninstall
        server = studio_mod.make_server(st, 0)          # 0 = 让系统挑空闲端口
        port = server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()

        body = json.dumps({"remove_ollama_models": True}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/uninstall", data=body, method="POST",
            headers={"Content-Type": "application/json", "X-Studio-Token": st.token,
                     "Host": f"127.0.0.1:{port}"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            assert resp.status == 200
            payload = json.loads(resp.read() or b"{}")
        assert "error" not in payload, payload

        # start_job 是异步的，等一下工作线程
        for _ in range(100):
            if "data" in called:
                break
            threading.Event().wait(0.05)
        assert "data" in called, "uninstall_full 根本没被调用（路由抛异常了）"
        assert called["data"] == {"remove_ollama_models": True}, called["data"]
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        shutil.rmtree(base, ignore_errors=True)


def test_no_undefined_name_in_do_post():
    """名字级护栏：do_POST 里引用到的局部名必须真被绑定过。

    不做字符串匹配（注释里提到 `post_data` 也会误报）—— 直接看 AST：
    在 `do_POST` 作用域里，任何「加载」但从未被赋值的名字都是 NameError 候选。
    """
    import ast
    import builtins

    tree = ast.parse((ROOT / "backend" / "studio.py").read_text(encoding="utf-8"))
    targets = [n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == "do_POST"]
    assert targets, "studio.py 里找不到 do_POST"
    fn = targets[0]

    loaded, bound = set(), set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Name):
            (loaded if isinstance(node.ctx, ast.Load) else bound).add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.Lambda)):
            for a in node.args.args + node.args.kwonlyargs:
                bound.add(a.arg)
            if isinstance(node, ast.FunctionDef):
                bound.add(node.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
    # 模块级/内建/self/导入的名字不算
    # `__builtins__` is a dict when accessed as a module attribute (not a module),
    # so dir(__builtins__) misses dict/isinstance/... under some runners.
    module_names = set(dir(builtins)) | {"self"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                module_names.add((a.asname or a.name).split(".")[0])
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for t in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                if isinstance(t, ast.Name):
                    module_names.add(t.id)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            module_names.add(node.name)

    unknown = sorted(loaded - bound - module_names)
    # 闭包变量（`studio` 来自外层 make_server）与嵌套函数里的内建不算
    closure = {"studio", "Exception", "RuntimeError", "ValueError", "bool", "int", "str"}
    unknown = [n for n in unknown if n not in closure]
    assert not unknown, f"do_POST 里引用了未定义的名字：{unknown}"
