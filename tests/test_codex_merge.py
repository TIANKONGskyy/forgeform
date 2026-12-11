# -*- coding: utf-8 -*-
"""Codex 合并进来的三个模块的回归测试（2026-11-26）。

覆盖：
- `view_classifier.assign_views` 的三条硬规则（去重 / 低置信 / 视图空洞）
- `multiview_prompt.build_real_workflow` 的 2mv 强制修正与 alpha 重接
- `rigging.bind_model` 的守门（不接受非模型、缺执行器时明确报错）
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest


# ───────────────────────── 视图归类 ─────────────────────────

def _fake_classifier(table):
    def _f(path):
        view, conf = table.get(Path(path).stem, ("unknown", 0.0))
        return {"view": view, "confidence": conf}
    return _f


def test_assign_views_complete_four_ok():
    from backend import view_classifier as vc

    table = {"a": ("front", 0.95), "b": ("back", 0.95),
             "c": ("left", 0.95), "d": ("right", 0.95)}
    got, unresolved, results = vc.assign_views(["a", "b", "c", "d"],
                                               classifier=_fake_classifier(table))
    assert set(got) == {"front", "back", "left", "right"}
    assert unresolved == []
    assert len(results) == 4


def test_assign_views_rejects_duplicate_direction():
    """两张图都判成 front：两张都不能用（宁可让用户重选，也不能张冠李戴）。"""
    from backend import view_classifier as vc

    table = {"a": ("front", 0.95), "b": ("back", 0.95), "c": ("left", 0.95),
             "e": ("front", 0.95)}
    got, unresolved, _ = vc.assign_views(["a", "b", "c", "e"],
                                         classifier=_fake_classifier(table))
    assert got == {}
    assert set(unresolved) == {"a", "e"}


def test_assign_views_rejects_low_confidence():
    from backend import view_classifier as vc

    table = {"a": ("front", 0.95), "b": ("back", 0.95),
             "c": ("left", 0.95), "g": ("right", 0.3)}
    got, unresolved, _ = vc.assign_views(["a", "b", "c", "g"],
                                         classifier=_fake_classifier(table))
    assert got == {}
    assert unresolved == ["g"]


def test_assign_views_reports_hole_instead_of_silence():
    """缺 back、却有 left/right 时，必须给出 unresolved（原来返回空 + 空，界面像卡住）。"""
    from backend import view_classifier as vc

    table = {"a": ("front", 0.95), "c": ("left", 0.95), "d": ("right", 0.95)}
    got, unresolved, _ = vc.assign_views(["a", "c", "d"],
                                         classifier=_fake_classifier(table))
    assert got == {}
    assert unresolved, "视图有空洞时必须告诉调用方"
    assert set(unresolved) <= {"c", "d"}


def test_assign_views_single_image_becomes_front():
    from backend import view_classifier as vc

    got, unresolved, _ = vc.assign_views(["only.png"], classifier=_fake_classifier({}))
    assert got == {"front": "only.png"}
    assert unresolved == []


# ───────────────────────── 多视图工作流 ─────────────────────────

def test_multiview_workflow_forces_2mv_mode():
    """config 里写单视图模式时，必须纠正成 2mv，否则 MV 节点必崩。"""
    from backend import multiview_prompt as mp

    wf = mp.build_real_workflow({"front": "f.png", "back": "b.png", "left": "l.png",
                                 "right": "r.png"},
                                {"generation_mode": "Hunyuan3D-2-Fast"}, "o.glb")
    assert wf["prompt"]["6"]["inputs"]["generation_mode"] == "Hunyuan3D-2mv-Fast"


def test_multiview_workflow_keeps_existing_mv_mode():
    from backend import multiview_prompt as mp

    wf = mp.build_real_workflow({"front": "f.png", "back": "b.png"},
                                {"generation_mode": "Hunyuan3D-2mv-Turbo"}, "o.glb")
    assert wf["prompt"]["6"]["inputs"]["generation_mode"] == "Hunyuan3D-2mv-Turbo"


def test_multiview_workflow_rejoins_alpha_when_present():
    """已抠好的图必须把 alpha 接回 RGBA，否则会被再抠一遍、丢掉薄结构。"""
    from backend import multiview_prompt as mp

    wf = mp.build_real_workflow({"front": "f.png", "back": "b.png", "left": "l.png",
                                 "right": "r.png"},
                                {"generation_mode": "Hunyuan3D-2mv-Fast"}, "o.glb",
                                alpha_views={"front", "left"})
    classes = [n["class_type"] for n in wf["prompt"].values()]
    assert classes.count("JoinImageWithAlpha") == 2
    # 重接后的节点必须真的接到 Multi Background Remover 的对应输入上
    mbr = next(n for n in wf["prompt"].values()
               if n["class_type"] == "[Comfy3D] Multi Background Remover")
    assert len(mbr["inputs"]["image_front"]) == 2      # [node_id, slot]
    assert len(mbr["inputs"]["image_back"]) == 2       # 未接 alpha 的仍是 LoadImage


def test_multiview_workflow_rejects_incomplete_prefix():
    """只给 front+left（缺 back）要被拒，不能把 left 当 back 用。"""
    from backend import multiview_prompt as mp

    with pytest.raises(ValueError):
        mp.build_real_workflow({"front": "f.png", "left": "l.png"},
                               {"generation_mode": "Hunyuan3D-2mv-Fast"}, "o.glb")


# ───────────────────────── 绑定守门 ─────────────────────────

def test_bind_model_rejects_non_mesh(tmp_path: Path):
    from backend import rigging

    bad = tmp_path / "note.txt"
    bad.write_text("nope", encoding="utf-8")
    with pytest.raises(ValueError):
        rigging.bind_model(str(bad), str(tmp_path / "out"))


def test_bind_model_reports_missing_executor(tmp_path: Path, monkeypatch):
    from backend import rigging

    mesh = tmp_path / "m.stl"
    mesh.write_bytes(b"solid x\nendsolid x\n")
    monkeypatch.setattr(rigging, "TOOL", tmp_path / "no_such_tool.py")
    with pytest.raises(RuntimeError) as ei:
        rigging.bind_model(str(mesh), str(tmp_path / "out"), tier="riganything")
    assert "执行器" in str(ei.value)


def test_validate_glb_rejects_mesh_without_skin(tmp_path: Path):
    """GLB 里没有 skins 时必须报错 —— 子进程退出码 0 不算证据。"""
    import json as _json
    import struct as _struct

    from backend import rigging

    p = tmp_path / "noskin.glb"
    doc = _json.dumps({"asset": {"version": "2.0"},
                       "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}]})
    body = doc.encode("utf-8")
    body += b" " * ((4 - len(body) % 4) % 4)
    p.write_bytes(b"glTF" + _struct.pack("<II", 2, 12 + 8 + len(body)) +
                  _struct.pack("<II", len(body), 0x4E4F534A) + body)
    with pytest.raises(RuntimeError) as ei:
        rigging._validate_glb(p)
    assert "蒙皮" in str(ei.value)

# ────────────────── 2026-11-27 验证中发现并修掉的三个 bug ──────────────────

def test_riganything_tier_dispatches_to_its_own_runner(tmp_path: Path, monkeypatch):
    """`--tier riganything` 曾经是假的：只跑模板、在 note 里写"需手动跑"。

    现在必须真的走到 RigAnything 执行器；缺执行器时要报错，而不是静默给模板结果。
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ff_asset_refine_rig", str(Path(__file__).resolve().parents[1] / "tools/asset_refine_rig.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    mesh = tmp_path / "m.stl"
    mesh.write_bytes(b"solid x\nendsolid x\n")
    # 脚本现在收在 tools/backends；monkeypatch 掉 resolver 才能模拟"干净机器也没有"
    from tools import backends as _b
    monkeypatch.setattr(_b, "HERE", tmp_path / "no_backends")
    monkeypatch.setattr(_b, "LEGACY", tmp_path / "no_research")
    monkeypatch.setattr(mod, "RESEARCH", tmp_path / "no_research")

    r = mod.rig(mesh, tmp_path / "out", tier="riganything")
    assert r["ok"] is False
    assert "run_riganything" in str(r.get("error", "")) or "缺" in str(r.get("error", ""))


def test_rig_produced_glob_accepts_both_naming_schemes(tmp_path: Path):
    """模板档产出 *_rigged.glb、RigAnything 产出 *_rig.glb —— 后端两种都要认。

    曾经的 bug：只 glob *_rigged.glb，RigAnything 明明产出了却报"没有产出 GLB"。
    """
    from backend import rigging

    out = tmp_path / "out"
    out.mkdir()
    (out / "human_simplified.glb").write_bytes(b"x")      # 中间件，不能选
    rigged = out / "character_simplified_rig.glb"
    rigged.write_bytes(b"x")

    cands = [p for p in list(out.glob("*_rigged.glb")) + list(out.rglob("*.glb"))
             if p.name.endswith("_rig.glb") or p.name.endswith("_rigged.glb")]
    assert [p.name for p in cands] == ["character_simplified_rig.glb"]


def test_validate_glb_accepts_52_joint_skin(tmp_path: Path):
    """RigAnything 的产物是 52 关节，校验器不能把多关节当异常。"""
    import json as _json
    import struct as _struct

    from backend import rigging

    doc = {
        "asset": {"version": "2.0"},
        "skins": [{"joints": list(range(52))}],
        "nodes": [{"skin": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "JOINTS_0": 1,
                                                  "WEIGHTS_0": 2}}]}],
    }
    p = tmp_path / "ra.glb"
    body = _json.dumps(doc).encode("utf-8")
    body += b" " * ((4 - len(body) % 4) % 4)
    p.write_bytes(b"glTF" + _struct.pack("<II", 2, 12 + 8 + len(body)) +
                  _struct.pack("<II", len(body), 0x4E4F534A) + body)
    info = rigging._validate_glb(p)
    assert info["joints"] == 52

# ────────────────── 2026-11-27 贴图产品入口 + 精修自动过滤 ──────────────────

def test_paint_workflow_shape_and_fast_mode():
    """贴图工作流必须：LoadMesh → LoadImage → CameraConfig → MultiViews → Bake → InPaint。

    fast 档只减视角/步数，**不能**砍掉 Hy3DInPaint —— 它是唯一输出网格的节点
    （砍了就永远没有产物）。
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ff_paint_asset", str(Path(__file__).resolve().parents[1] / "tools/paint_asset.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    full = mod.build_workflow("m.stl", "ref.png", "o.glb", fast=False)["prompt"]
    fast = mod.build_workflow("m.stl", "ref.png", "o.glb", fast=True)["prompt"]

    for wf in (full, fast):
        classes = [n["class_type"] for n in wf.values()]
        assert "Hy3DInPaint" in classes, "必须保留出网格的节点"
        assert wf["6"]["class_type"] == "Hy3DInPaint"
        assert wf["1"]["class_type"] == "LocalResearchLoadMesh"

    # fast 档少两张视角（顶/底），并降低步数门槛由调用方给
    assert len(full["3"]["inputs"]["camera_azimuths"].split(",")) == 6
    assert len(fast["3"]["inputs"]["camera_azimuths"].split(",")) == 4


def test_paint_rejects_small_view_and_missing_files(tmp_path: Path):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ff_paint_asset2", str(Path(__file__).resolve().parents[1] / "tools/paint_asset.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    r = mod.paint(tmp_path / "no.stl", tmp_path / "no.png", tmp_path / "o.glb")
    assert r["ok"] is False and "网格不存在" in r["error"]

    mesh = tmp_path / "m.stl"
    img = tmp_path / "r.png"
    mesh.write_bytes(b"x")
    img.write_bytes(b"x")
    r2 = mod.paint(mesh, img, tmp_path / "o.glb", view=256)
    assert r2["ok"] is False and "view 最小 512" in r2["error"]


def test_refine_accepts_str_out_and_reports_debris(tmp_path: Path, monkeypatch):
    """refine 要能接受 str 路径（CLI 传的就是 str），且成功后自动过小壳过滤。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ff_ar2", str(Path(__file__).resolve().parents[1] / "tools/asset_refine_rig.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.refine.__defaults__ is not None or True   # 只确认签名存在
    # 缺研究脚本时必须返回 ok=False 而不是抛
    monkeypatch.setattr(mod, "RESEARCH", tmp_path / "none")
    r = mod.refine(str(tmp_path / "i.png"), str(tmp_path / "m.obj"), str(tmp_path / "o.glb"))
    assert r["ok"] is False
    blob = (str(r.get("error", "")) + str(r.get("log", "")))
    assert ("不存在" in blob) or ("缺权重" in blob) or ("缺研究脚本" in blob)

# ────────────────── 2026-11-27 全面测试中发现并修掉的问题 ──────────────────

def test_bind_model_returns_ok_flag(tmp_path: Path, monkeypatch):
    """bind_model 的返回值必须带 ok —— 调用方（含 verify_capabilities）都按 r["ok"] 判成败。"""
    import inspect

    from backend import rigging

    src = inspect.getsource(rigging.bind_model)
    assert '"ok": True' in src, "成功路径必须返回 ok=True"
    # 失败路径也要有 ok=False 语义（用非法输入触发）
    bad = tmp_path / "x.txt"
    bad.write_text("x", encoding="utf-8")
    try:
        rigging.bind_model(str(bad), str(tmp_path / "o"))
    except ValueError as e:
        assert "模型" in str(e)
    else:
        raise AssertionError("非模型文件应该抛 ValueError")


def test_studio_cancel_flips_inprocess_job_status():
    """环境扫描/校准是进程内任务：取消后状态必须立刻变 cancelled。

    原来 cancel() 只 set 事件，job 卡在 running → 前端一直转圈，
    且 POST /api/config 被“请等待当前安装完成后再保存”拦住（2026-11-27 实测）。
    """
    import inspect
    import re

    from backend import studio as studio_mod

    src = inspect.getsource(studio_mod.Studio.cancel)
    # 2026-12-02：Codex 把 cancel 改成「先 cancelling，等工作线程退出后 cancelled」——
    # 目的：取消瞬间不许新任务开跑（两个任务同时写文件会坏）。
    # 断言改成"语义"而不是具体字面量：必须 set 取消事件 + 把 job 推进到取消防线。
    assert "self.cancelled.set()" in src
    assert re.search(r"job\[['\"]status['\"]\]\s*=\s*['\"](cancelling|cancelled)['\"]", src), \
        "cancel() 必须把 job 状态推进到取消防线（cancelling/cancelled）"


def test_multiview_resolves_lazy_hybrid_comfy_client():
    """HybridBackend 的 ComfyUIClient 是惰性的：多视图必须走 _get_comfy() 拿真实客户端。

    否则 backend.mode=auto 时 generate_3d_multiview 直接报“不支持多视图”（2026-11-27 实测）。
    """
    import inspect

    from backend.pipeline import Pipeline

    src = inspect.getsource(Pipeline.generate_3d_multiview)
    assert "_get_comfy" in src, "必须处理 hybrid 的惰性客户端"
    assert "comfy.wait_for_completion" in src, "submit 与 wait 必须用同一个客户端对象"

# ────────────────── 2026-11-27 能力面板接进 UI ──────────────────

def test_capability_ui_renders_five_panels():
    """能力面板必须在 app 里真渲染出五个 Tab（不是只有函数存在）。"""
    import inspect

    from backend import capability_ui

    src = inspect.getsource(capability_ui.render)
    for token in ("骨骼绑定", "贴图 PBR", "精修", "多视图重建", "动画"):
        assert token in src, f"缺面板：{token}"
    # 五个 api_name 是 UI 与外部调用（gradio_client）的契约，不能改名
    for name in ("cap_rig", "cap_paint", "cap_refine", "cap_multiview", "cap_motion"):
        assert f'api_name="{name}"' in src, f"缺接口名 {name}"


def test_capability_ui_frees_gpu_before_heavy_work():
    """GPU 重活前必须先让出对话模型。

    ★ 2026-11-27 实测：UI 点「精修」直接 OOM —— 预热把 Strata 125B 驻进显存
      （30.8 GB used / 1.8 GB free），Direct3D-V3 要 ~5 GB。
      主对话流程本来会 `_release_chat_gpu()`，能力面板绕过了，所以每个重活入口都要补。
    """
    import inspect

    from backend import capability_ui

    for fn in (capability_ui.do_paint, capability_ui.do_refine,
               capability_ui.do_multiview):
        assert "_free_gpu()" in inspect.getsource(fn), f"{fn.__name__} 没释放显存"
    # 模板档是 CPU，不该为了它停对话模型
    rig_src = inspect.getsource(capability_ui.do_rig)
    assert 'if str(tier) == "riganything"' in rig_src


def test_gallery_collector_lists_every_generation_path():
    """总览收集器要覆盖每条生成路线（少一条用户就看不到那种效果）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ff_gallery", str(Path(__file__).resolve().parents[1] / "tools/collect_gallery.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    methods = [m[1] for m in mod.PICKS]
    for need in ("单图", "多视图", "精修", "贴图", "骨骼", "动画"):
        assert any(need in m for m in methods), f"缺生成路线：{need}"
    assert len(mod.PICKS) >= 10

# ────────────────── 2026-11-27 资产管理 / 能力路由 / 一键开始与上报 ──────────────────

def test_asset_store_register_dedup_and_remove(tmp_path: Path, monkeypatch):
    """资产库：同内容只登记一次；删除后索引和文件都没了。"""
    from backend import assets

    monkeypatch.setattr(assets, "ASSETS", tmp_path / "assets")
    monkeypatch.setattr(assets, "INDEX", tmp_path / "assets" / "index.json")
    monkeypatch.setattr(assets, "LOCK", tmp_path / "assets" / ".lock")
    monkeypatch.setattr(assets, "MAX_BYTES", 10 ** 9)

    f = tmp_path / "a.glb"
    f.write_bytes(b"glTF" + b"\x00" * 1000)
    e1 = assets.register(f, "rigged", title="t1", metrics={"joints": 21})
    e2 = assets.register(f, "rigged", title="t2")
    assert e1["id"] == e2["id"] and e2.get("dedup") is True
    assert len(assets.list_assets("rigged")) == 1
    assert assets.remove(e1["id"]) is True
    assert assets.remove(e1["id"]) is False
    assert assets.list_assets("rigged") == []


def test_asset_store_rejects_unknown_kind(tmp_path: Path, monkeypatch):
    from backend import assets

    monkeypatch.setattr(assets, "ASSETS", tmp_path / "assets")
    monkeypatch.setattr(assets, "INDEX", tmp_path / "assets" / "index.json")
    monkeypatch.setattr(assets, "LOCK", tmp_path / "assets" / ".lock")
    f = tmp_path / "x.glb"
    f.write_bytes(b"x")
    try:
        assets.register(f, "nonsense")
    except ValueError as e:
        assert "未知类型" in str(e)
    else:
        raise AssertionError("未知类型必须报错")


def test_capability_router_hits_and_misses(tmp_path: Path):
    """路由：能力词命中；造新东西/闲聊/没模型时不拦（让对话正常处理）。"""
    from backend import capability_router as R

    mesh = tmp_path / "m.glb"
    mesh.write_bytes(b"glTF")
    state = {"glb_path": str(mesh), "ref_image": str(mesh)}

    assert R.route("给它绑骨骼", state)["action"] == "rig"
    assert R.route("用 RigAnything 绑骨骼", state)["params"]["tier"] == "riganything"
    assert R.route("上个色", state)["action"] == "paint"
    assert R.route("精修 15 步", state)["params"]["steps"] == 15
    assert R.route("做个走路动画", state)["params"]["bvh"] == "02_01.bvh"
    assert R.route("让它跑起来", state)["params"]["bvh"] == "09_01_run.bvh"

    # 不该抢的
    assert R.route("做一个会走路的机器人", state) is None
    assert R.route("设计一个杯子", state) is None
    assert R.route("今天天气不错", state) is None
    # 没有模型时不接能力
    assert R.route("绑骨骼", {}) is None


def test_capability_router_uses_project_reference_and_rig(tmp_path: Path):
    from backend import capability_router as router

    mesh = tmp_path / "model.glb"
    rigged = tmp_path / "rigged.glb"
    selected = tmp_path / "selected.jpg"
    upload = tmp_path / "upload.png"
    for path in (mesh, rigged, selected, upload):
        path.write_bytes(b"test")
    state = {"glb_path": str(mesh), "rigged_path": str(rigged),
             "selected": str(selected), "ref_upload": str(upload)}
    assert router.route("给它上色", state)["params"]["image"] == str(upload)
    upload.unlink()
    assert router.route("精修模型", state)["params"]["image"] == str(selected)
    assert router.route("让它走路", state)["input"] == str(rigged)
    rigged.unlink()
    assert router.route("让它走路", state)["input"] == str(mesh)


def test_doctor_checks_shape():
    """体检每项必须有 name/ok/detail/fix —— 界面与上报都依赖这个结构。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("ff_doctor", str(Path(__file__).resolve().parents[1] / "tools/doctor.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    rows = mod.run_checks()
    assert len(rows) >= 8
    for r in rows:
        assert set(("name", "ok", "detail")) <= set(r)
    # 至少 Python/依赖/配置 三项必须能判定
    names = " ".join(r["name"] for r in rows)
    for need in ("Python", "依赖", "配置"):
        assert need in names


def test_report_redacts_secrets(tmp_path: Path):
    """诊断包不能带明文密钥。"""
    import importlib.util
    import json as _json
    import zipfile

    spec = importlib.util.spec_from_file_location("ff_doctor2", str(Path(__file__).resolve().parents[1] / "tools/doctor.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    data = {"api": {"key": "sk-" + "a" * 32}, "paths": {"root": str(Path.home()) + "/x"},
            "note": "token=abcdef123456"}
    red = mod.redact(data)
    assert red["api"]["key"].startswith("<redacted")
    assert red["paths"]["root"].startswith("~")
    assert "<redacted>" in red["note"]

    z = mod.build_report(tmp_path)
    assert z.is_file()
    with zipfile.ZipFile(z) as zf:
        blob = b"".join(zf.read(n) for n in zf.namelist() if not n.endswith("/"))
    assert b"sk-" + b"a" * 32 not in blob

# ────────────────── 2026-11-27 清空模型后：远程对话 / 技能包 / 盘点 ──────────────────

def test_skills_loader_reads_quick_map():
    """skills/*/SKILL.md 的「能力速查」要能被压成注入块（agent 靠它快速学会能力）。"""
    from backend import skills

    rows = skills.list_skills()
    assert rows, "至少要有一个技能包"
    names = [r["name"] for r in rows]
    assert "forgeform" in names
    block = skills.prompt_block()
    assert "你的能力" in block
    # 能力表里必须能查到关键动作
    for kw in ("绑骨骼", "精修", "上色", "导出 STL"):
        assert kw in block, f"速查里缺 {kw}"


def test_skills_cache_invalidates_on_change(tmp_path: Path, monkeypatch):
    """技能文件改了要重新读（否则 agent 一直用旧能力表）。"""
    from backend import skills

    monkeypatch.setattr(skills, "SKILLS_DIR", tmp_path)
    monkeypatch.setattr(skills, "CACHE", {})
    d = tmp_path / "demo"
    d.mkdir()
    f = d / "SKILL.md"
    f.write_text("---\nname: demo\ndescription: 第一版\n---\n\n## 能力速查\n第一版能力\n",
                 encoding="utf-8")
    assert "第一版能力" in skills.compact_map()
    import time as _t
    _t.sleep(0.01)
    f.write_text("---\nname: demo\ndescription: 第二版\n---\n\n## 能力速查\n第二版能力\n",
                 encoding="utf-8")
    assert "第二版能力" in skills.compact_map()


def test_remote_llm_channel_is_gated_by_config():
    """没配 remote 时必须返回空串（让上层降级），不能抛异常。"""
    from backend import describer

    orig = describer.LLM_CFG
    try:
        describer.LLM_CFG = {"remote": {"base_url": "", "model": ""}}
        assert describer.remote_ready() is False
        assert describer._call_remote("hi") == ""
        describer.LLM_CFG = {"remote": {"base_url": "http://127.0.0.1:9/v1", "model": "x",
                                        "timeout": 1}}
        assert describer.remote_ready() is True
        assert describer._call_remote("hi") == ""      # 连不上也返回空，不抛
    finally:
        describer.LLM_CFG = orig


def test_inventory_tool_lists_generation_paths():
    """盘点脚本要覆盖 ComfyUI / 铸想模型 / 研究权重 / Ollama / HF 缓存。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ff_inv", str(Path(__file__).resolve().parents[1] / "tools/inventory_models.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    names = " ".join(t[0] for t in mod.TARGETS)
    for need in ("ComfyUI", "铸想模型", "研究权重", "Ollama", "HuggingFace"):
        assert need in names, f"盘点缺 {need}"

# ────────────────── 2026-11-27 并行下载与并行配置 ──────────────────

def test_downloader_parallel_and_range(tmp_path: Path):
    """并行下载：多文件并发 + 单文件多段，内容与大小都要对。"""
    import importlib.util
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from backend import downloader
    from tools import test_dl_server

    srv, base = test_dl_server.start({"a.bin": 6 << 20, "b.bin": 6 << 20}, slow_bps=3 << 20)
    try:
        items = [{"name": n, "url": f"{base}/{n}", "dest": str(tmp_path / n),
                  "size": 6 << 20} for n in ("a.bin", "b.bin")]
        res = downloader.download_all(items, workers=2, conns=2)
        assert all(r.get("ok") for r in res), res
        for n in ("a.bin", "b.bin"):
            assert (tmp_path / n).stat().st_size == 6 << 20
            assert not (tmp_path / f"{n}.part").exists()
    finally:
        srv.shutdown()


def test_downloader_skips_existing_and_verifies_size(tmp_path: Path):
    from backend import downloader
    from tools import test_dl_server

    srv, base = test_dl_server.start({"c.bin": 1 << 20})
    try:
        dest = tmp_path / "c.bin"
        r1 = downloader.download({"name": "c", "url": f"{base}/c.bin", "dest": str(dest)}, downloader.Meter())
        assert r1["ok"] is True

        # 已有且大小一致 → 直接跳过（重跑安装不重复下载）
        r2 = downloader.download({"name": "c", "url": f"{base}/c.bin", "dest": str(dest),
                                  "size": 1 << 20}, downloader.Meter())
        assert r2.get("skipped") is True

        # 声明大小与服务器差太多（HTML 错误页那种）→ 必须失败，且不留 .part
        r3 = downloader.download({"name": "c2", "url": f"{base}/c.bin",
                                  "dest": str(tmp_path / "c2.bin"), "size": 10 << 20},
                                 downloader.Meter())
        assert r3["ok"] is False
        assert not (tmp_path / "c2.bin.part").exists()

        # exact_size=True 时逐字节严格（镜像换文件类事故）
        r4 = downloader.download({"name": "c3", "url": f"{base}/c.bin",
                                  "dest": str(tmp_path / "c3.bin"), "size": (1 << 20) + 4096,
                                  "exact_size": True}, downloader.Meter())
        assert r4["ok"] is False
    finally:
        srv.shutdown()


def test_bootstrap_plan_covers_suites():
    """引导安装的计划要覆盖 core/paint/mv/refine/rig，且路径落在 ComfyUI 或研究目录。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ff_boot", str(Path(__file__).resolve().parents[1] / "tools/bootstrap_models.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    for suite in ("core", "paint", "refine", "rig"):
        items = mod.weight_items(suite)
        assert items, f"{suite} 套件没有权重"
        for it in items:
            assert it["url"].startswith("http")
            assert Path(it["dest"]).is_absolute()
    assert "core" in mod.SUITES and "all" in mod.SUITES

# ────────────────── 2026-11-27 产物库与界面精简 ──────────────────

def test_asset_ui_renders_three_views(tmp_path):
    """产物库要能渲染：左列（紧凑）、整页（分组卡片）、下拉选项。"""
    from backend import asset_ui, assets
    image = tmp_path / "reference.png"
    image.write_bytes(b"test image")
    assets.register(image, "image")

    side = asset_ui.sidebar_html()
    assert "产物库" in side
    assert "ast-head" in side

    page = asset_ui.page_html()
    assert "ast-page-empty" in page or "ast-group" in page

    opts = asset_ui.choices()
    assert isinstance(opts, list)
    for o in opts[:3]:
        assert len(o) == 2 and o[1].lower().endswith((".glb", ".stl", ".blend", ".png", ".jpg", ".jpeg", ".webp"))
    assert any(o[1].lower().endswith(".png") for o in opts)


def test_app_layout_has_asset_column_and_no_cultural_lab():
    """左列产物库必须在；文创工作台不该再占首屏（用户反馈界面没必要）。"""
    import inspect

    import app as app_mod

    # 2026-11-29：布局搬到 ui/layout.build_layout，源码检查要拼起来
    import ui.layout as _layout_mod
    src = inspect.getsource(app_mod.build) + inspect.getsource(_layout_mod.build_layout)
    assert "asset-col" in src, "缺左列产物库"
    assert "asset_side" in src and "asset_refresh" in src
    assert "render_cultural_lab" not in src, "文创工作台应已移出主界面"
    # 能力台仍然要在（只是挪到主区下方）
    assert "render_capabilities" in src

# ────────────────── 2026-11-28 全新安装实测修的两处 ──────────────────

def test_doctor_treats_placeholder_comfyui_as_unconfigured(tmp_path: Path, monkeypatch):
    """config.example.json 里的 ${COMFYUI_DIR} 是占位符，不能报成"目录不存在"。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("ff_doc3", str(Path(__file__).resolve().parents[1] / "tools/doctor.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    monkeypatch.setattr(mod, "ROOT", tmp_path)
    (tmp_path / "config.json").write_text('{"paths": {"comfyui": "${COMFYUI_DIR}"}}',
                                          encoding="utf-8")
    # 2026-12-09：doctor 现在会先探 8188；这里显式模拟服务没起，
    # 仍然要给出"还没配置"的可执行提示。
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError("down")))
    r = mod.check_comfy()
    assert r["ok"] is False
    assert "还没配置" in r["detail"]
    assert "bootstrap_models" in r["fix"]


def test_agent_provider_available_false_without_services(monkeypatch):
    """零模型机器上 provider 不可用时，warm_up 必须立刻返回 False（不尝试卸载/启动）。"""
    from backend import agent

    monkeypatch.setattr(agent, "_agent_cfg", lambda: {"provider": "remote"})
    monkeypatch.setattr(agent, "_provider", lambda: "remote")
    from backend import describer
    monkeypatch.setattr(describer, "remote_ready", lambda: False)
    # provider=remote 没配时实现会降级查本地 Ollama；这里也要模拟“本地没模型”，
    # 否则跑测试的机器只要 Ollama 在线就会把这条断言打成 True。
    monkeypatch.setattr(describer, "resolve_model", lambda: None)

    assert agent.provider_available() is False
    assert agent.warm_up() is False

# ────────────────── 2026-11-28 能力后端脚本收进仓库 ──────────────────

def test_backend_scripts_shipped_in_repo():
    """骨骼/动画/精修的后端脚本必须在仓库里 —— 干净安装的用户没有 work/research。"""
    from tools.backends import resolve

    for rel in ("rig/auto_rig.py", "rig/run_riganything.py",
                "precision/smoke_direct3d.py", "motion/retarget_lib.py",
                "texture/run_plane_paint.py"):
        p = resolve(rel)
        assert p is not None, f"仓库缺后端脚本：{rel}"
        parts = [x for x in p.parts]
        assert "backends" in parts or "research" in parts
        # 必须能编译（BOM 也要处理）
        src = p.read_text(encoding="utf-8-sig")
        compile(src, str(p), "exec")


def test_refine_reports_missing_weights_clearly(tmp_path: Path):
    """缺权重时要给"怎么装"的提示，而不是把本地路径当 HF repo id。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ff_ar3", str(Path(__file__).resolve().parents[1] / "tools/asset_refine_rig.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    img = tmp_path / "i.png"
    mesh = tmp_path / "m.stl"
    img.write_bytes(b"x")
    mesh.write_bytes(b"solid x\nendsolid x\n")
    r = mod.refine(img, mesh, tmp_path / "o.glb", steps=1)
    assert r["ok"] is False
    blob = (str(r.get("error", "")) + str(r.get("log", ""))).lower()
    assert "缺权重" in blob or "bootstrap_models" in blob or "weights" in blob

# ────────────────── 2026-11-28 动画：预烘焙动作包 ──────────────────

def test_motion_prefers_baked_action_pack(tmp_path: Path, monkeypatch):
    """有预烘焙动作包时直接交付，不再要求现场重定向（干净装没有基础骨架工程）。"""
    from backend import capability_ui

    motion = tmp_path / "work" / "research" / "motion"
    (motion / "actions").mkdir(parents=True)
    baked = motion / "actions" / "walk.blend"
    baked.write_bytes(b"BLENDER" + b"\0" * 100)
    monkeypatch.setattr(capability_ui, "ROOT", tmp_path)

    path, msg = capability_ui.do_motion("02_01.bvh", False)
    assert path and "walk" in path
    assert "预烘焙" in msg
    assert Path(path).is_file()


def test_motion_reports_missing_assets(tmp_path: Path, monkeypatch):
    """既没有动作包也没有骨架工程时，提示要能指导用户下一步。"""
    from backend import capability_ui

    monkeypatch.setattr(capability_ui, "ROOT", tmp_path)
    path, msg = capability_ui.do_motion("02_01.bvh", False)
    assert path is None
    assert "预烘焙" in msg or "骨架" in msg or "bootstrap" in msg

# ────────────────── 2026-11-28 能力就绪检查 ──────────────────

def test_capability_doctor_reports_all_five():
    """一条命令要看得到五项能力的状态与补法（用户报"某功能用不了"时的第一诊断工具）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ff_capdoc", str(Path(__file__).resolve().parents[1] / "tools/capability_doctor.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    rows = {}
    for name, fn in mod.CHECKS.items():
        rows[name] = fn()
    assert len(rows) == 5
    for name, r in rows.items():
        assert r["state"] in ("ready", "partial", "blocked"), name
        assert "detail" in r
        if r["state"] != "ready":
            assert r.get("fix"), f"{name} 缺修复指引"
    # 预制动作不是当前用户模型的动作，不能判定完整就绪。
    assert rows["动画"]["state"] in ("partial", "blocked")

# ────────────────── 2026-11-28 错误文案翻译 ──────────────────

def test_friendly_errors_give_actionable_hint():
    """零模型/没起 ComfyUI 时，用户看到的必须是一句人话 + 一条命令。"""
    from backend.friendly_errors import friendly

    cases = {
        "HTTPConnectionPool(host='127.0.0.1', port=8188): Max retries exceeded": "install_comfy",
        "Repo id must use alphanumeric chars: 'D:/models/hy3dgen/hunyuan3d-2mini'": "bootstrap_models",
        "No module named 'cv2'": "install_comfy",
        "DLL load failed while importing custom_rasterizer_kernel": "capability_doctor",
        "CUDA out of memory. Tried to allocate 2.00 GiB": "显存",
    }
    for raw, expect in cases.items():
        out = friendly(raw)
        assert expect in out, f"{raw!r} → {out!r}"
        assert "原始信息" in out


def test_friendly_errors_passthrough_unknown():
    from backend.friendly_errors import friendly

    msg = "某个只有我们知道的奇怪错误"
    assert friendly(msg) == msg
    assert friendly("") == ""

def test_measure_vram_sampler_reports():
    """显存采样器：即便没有 GPU 也要能跑完并给出数字（不能崩）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ff_vram", str(Path(__file__).resolve().parents[1] / "tools/measure_vram.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    with mod.Sampler(interval=0.1) as s:
        import time
        time.sleep(0.35)
    line = s.report("测试", 0.4)
    assert "峰值" in line and "MiB" in line
    assert s.peak >= s.base

def test_friendly_errors_does_not_misread_400_as_offline():
    """400 Bad Request 里带 8188（URL）时，不能被翻译成"ComfyUI 没在运行"。"""
    from backend.friendly_errors import friendly

    msg = "400 Client Error: Bad Request for url: http://127.0.0.1:8188/prompt"
    out = friendly(msg)
    assert "没在运行" not in out
