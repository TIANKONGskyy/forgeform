# -*- coding: utf-8 -*-
"""五项能力路由（绑骨骼/贴图/精修/动画）—— 从 app.py 搬出，2026-11-29。

外部依赖（conv、UI 更新）由调用方通过 D 传入；本模块内部互相调用。
"""
from __future__ import annotations

import time
from pathlib import Path

from backend import assets as asset_store, project_manager as pm
from .pure import ring_html

_CAP_LABEL = {"rig": "骨骼绑定", "paint": "贴图", "refine": "精修", "motion": "动画",
              "split": "拆件", "print_check": "打印检查", "model_edit": "改模"}


_CAP_ETA = {"rig": "约 40 秒～1 分钟", "paint": "约 8～20 分钟",
            "refine": "约 1 分钟", "motion": "约 15 秒",
            "split": "约 5～15 秒（纯 CPU）", "print_check": "约 1～3 秒（纯 CPU）",
            "model_edit": "约 2～10 秒（纯 CPU）"}


def _cap_reply_impl(state: dict, text: str, D, *, ring: str = "") -> tuple:
    """往对话里追加一条助手回复并返回 on_submit 需要的输出元组。"""
    try:
        D.conv._append_conversation(state, "assistant", "", ai_reply=text)
        pm.save_project(state)
    except Exception:
        pass
    return ("", state, *D._update_ui(state, ring=ring or None))


def run(cap: dict, state: dict, D):
    """执行一次能力调用（generator，形状与 on_submit 一致：("", state, *D._update_ui)）。"""
    from backend import capability_ui as cui

    action = cap["action"]
    label = _CAP_LABEL.get(action, action)
    src = cap.get("input") or ""
    params = cap.get("params") or {}

    yield _cap_reply_impl(state, f"🔧 开始{label}（{cap.get('note') or ''}）—— 预计{_CAP_ETA.get(action, '一会儿')}，"
                            f"跑完我把产物放进「我的资产」并在这里给你路径。",
                     D, ring=ring_html("model"))

    # ── 拆件 / 打印检查（2026-12-18，P0-2 接入「一键处理当前模型」与对话）──
    if action in ("split", "print_check"):
        t0 = time.time()
        from backend import part_split as _ps
        try:
            proj = Path(state["path"]) if state.get("path") else None
            out_root = (proj / "parts") if proj else None
            if action == "split":
                rep = _ps.split_mesh(
                    src, out_root=out_root, parts=int(params.get("parts", 2)),
                    axis=str(params.get("axis", "z")), pins=bool(params.get("pins", True)),
                    clearance=float(params.get("clearance", 0.4)),
                    title=(proj.name if proj else Path(src).stem))
                zip_ = rep["files"]["zip"]
                entry = {}
                try:
                    entry = asset_store.register(
                        zip_, "parts",
                        title=f"{Path(src).stem}-拆件{len(rep['parts'])}件",
                        params=params, source="对话 · 拆件",
                        metrics={"parts": len(rep["parts"]), "printable": bool(rep["printable"]),
                                 "pins": sum(int(c.get("pins", 0)) for c in rep["connectors"])})
                except Exception:
                    pass
                ok = sum(1 for c in rep["checks"] if c["ok"])
                lines = [
                    f"✅ 拆件完成（{rep['elapsed_s']}s）",
                    f"· {len(rep['parts'])} 件 · 切面 {rep['cut_positions_mm']} mm · 方向 {str(rep['axis']).upper()}",
                    "· 连接件：" + "；".join(
                        f"{c['between']} {c.get('pins', 0)} 销" + ("（防转）" if c.get("anti_rotation") else "（单销）")
                        for c in rep["connectors"]),
                    f"· 检查 {ok}/{len(rep['checks'])} 通过 · 可打印闸门：{'PASS' if rep['printable'] else '有警告/未通过'}",
                ]
                for c in rep["checks"]:
                    if not c["ok"]:
                        lines.append(f"  ⚠ {c['name']}：{c['detail']}")
                lines += [
                    f"· 逐件 STL：`{rep['files']['dir']}`",
                    f"· 3MF：`{rep['files']['assembly_3mf']}`",
                    f"· ZIP：`{zip_}`",
                    (f"· 资产编号：`{entry.get('id')}`（已放进「我的资产」）" if entry.get("id") else ""),
                ]
                yield _cap_reply_impl(state, "\n".join(x for x in lines if x), D,
                                      ring=ring_html("model", time.time() - t0, done=True))
                return
            # 打印检查
            m = _ps.load_mesh(src)
            chk = _ps.print_check(m, min_wall=float(params.get("min_wall", 1.0)),
                                  printer_limit=float(params.get("printer_limit", 220.0)))
            out_dir = (proj / "parts") if proj else (Path(__file__).resolve().parent.parent / "outputs" / "split")
            out_dir.mkdir(parents=True, exist_ok=True)
            jp = out_dir / f"print_check_{time.strftime('%Y%m%d-%H%M%S')}.json"
            import json as _json
            jp.write_text(_json.dumps(chk, ensure_ascii=False, indent=2), encoding="utf-8")
            st = chk["stats"]
            th = chk["thickness"]
            lines = [
                f"✅ 打印检查完成（{time.time() - t0:.1f}s）",
                f"· {st['faces']:,} 面 · 水密 {'✓' if st['watertight'] else '✗'} · 连通体 {st['components']} · 尺寸 {st['extents_mm']} mm",
                (f"· 壁厚抽样 min {th.get('min_mm')} / 中位 {th.get('median_mm')} mm（阈值 {th.get('min_wall_mm')}）"
                 if th.get("min_mm") is not None else "· 壁厚抽样：未命中（非阻塞）"),
                f"· 结论：{'PASS 可打印' if chk['ok'] else '有阻塞项'}" + (f"，{len(chk['issues'])} 条提示" if chk["issues"] else ""),
            ]
            for it in chk["issues"]:
                lines.append(f"  ⚠ {it}")
            lines += [f"· 报告：`{jp}`", "· 需要拆件 + 双销 + 3MF 就说「拆成两件并做打印检查」。"]
            yield _cap_reply_impl(state, "\n".join(lines), D,
                                  ring=ring_html("model", time.time() - t0, done=True))
            return
        except Exception as exc:
            _register_report(action, state, exc)
            yield _cap_reply_impl(state, f"✗ {label}失败：{type(exc).__name__}: {str(exc)[:220]}\n"
                                    f"模型需为水密网格；可先点「生成 3D」或换一个 STL 再试。", D)
            return

    # ── 改模（2026-12-18，P0-4：尺寸/切底/减面/材质/改名，复用 P0-A suite.agent 解析与 ops）──
    if action == "model_edit":
        t0 = time.time()
        try:
            from backend import model_edit as _me
            ops = list((params or {}).get("ops") or [])
            if not ops:
                yield _cap_reply_impl(state, "没有识别到可执行的改模动作（试试「把高度改成 60 毫米」「切掉底座」「减面到 2 万」「改成红色」）。", D)
                return
            st = state
            done = []
            for item in ops:
                op = str(item.get("op") or "")
                op_params = item.get("params") or {}
                r = _me.apply(st, op, params=op_params)
                st = r["state"]
                done.append(r)
                try:
                    m = (r.get("version") or {}).get("metrics") or {}
                    asset_store.register(
                        r.get("glb") or r.get("stl") or st.get("glb_path") or "", "refined",
                        title=f"{(st or {}).get('folder', '作品')} · {op}", params={"op": op, "version": r.get("active")},
                        source="对话 · 改模", metrics={"faces": m.get("faces"), "watertight": m.get("watertight")})
                except Exception:
                    pass
            pm.save_project(st)
            last = done[-1]
            vm = (last.get("version") or {}).get("metrics") or {}
            choices, active = _me.version_choices(st, ensure=False)
            lines = [
                f"✅ 改模完成（{time.time() - t0:.1f}s，{len(done)} 个操作）",
                "· " + "；".join(str(x.get("message") or x.get("op")) for x in done),
                f"· 当前 {active or '?'} · {int(vm.get('faces') or 0):,} 面 · 尺寸 {vm.get('extents_mm')} mm · 水密 {'✓' if vm.get('watertight') else '✗'}",
                f"· 查看器 / STL 下载 / 拆件 / 打印检查已用新模型；版本 {len(choices)} 个",
                "· 回退到旧版：右侧「改模 · 版本」→ 回退上一版 / 选版本回退；也可继续在对话里说「切掉底座」「减面到 2 万」「改成红色」等。",
            ]
            yield _cap_reply_impl(st, "\n".join(lines), D, ring=ring_html("model", time.time() - t0, done=True))
            return
        except Exception as exc:
            _register_report(action, state, exc)
            yield _cap_reply_impl(state, f"✗ 改模失败：{type(exc).__name__}: {str(exc)[:220]}\n"
                                    f"模型需为水密网格；可先在「改模 · 版本」查看版本或换一个模型。", D)
            return

    t0 = time.time()
    path, msg = (None, "未执行")
    try:
        if action == "rig":
            path, msg = cui.do_rig(src, params.get("tier", "template"), "auto")
        elif action == "paint":
            image = params.get("image") or ""
            if not image:
                yield _cap_reply_impl(state, "上色需要一张参考图。先上传参考图（或先生成一张图）再说「上色」。", D)
                return
            path, msg = cui.do_paint(src, image, "快速档（预览，约 8 分钟）" if params.get("fast")
                                     else "完整档（6 视角 · 约 20 分钟）")
        elif action == "refine":
            image = params.get("image") or ""
            if not image:
                yield _cap_reply_impl(state, "精修需要一张参考图（用来对细节）。先上传或生成一张图再说「精修」。", D)
                return
            path, msg = cui.do_refine(image, src, int(params.get("steps", 4)))
        elif action == "motion":
            path, msg = cui.do_model_motion(src, params.get("bvh") or "")
        else:
            yield _cap_reply_impl(state, f"不认识的能力：{action}", D)
            return
    except Exception as exc:
        _register_report(action, state, exc)
        yield _cap_reply_impl(state, f"✗ {label}失败：{type(exc).__name__}: {str(exc)[:200]}\n"
                                f"请检查模型和运行环境后重试。", D)
        return

    ok = bool(path) and Path(str(path)).is_file()
    el = time.time() - t0
    if not ok:
        _register_report(action, state, msg)
        yield _cap_reply_impl(state, f"✗ {label}没成功（{el:.0f}s）：{str(msg)[:240]}", D)
        return

    # ── 登记资产 + 更新作品状态 ──
    kind = {"rig": "rigged", "paint": "painted", "refine": "refined", "motion": "motion"}[action]
    metrics = _mesh_metrics(path)
    entry = {}
    try:
        entry = asset_store.register(
            path, kind, title=f"{Path(path).stem}", params=params,
            source=f"对话 · {label}", metrics=metrics)
    except Exception:
        pass

    try:
        if action in ("rig", "paint", "refine"):
            state["glb_path"] = str(path)
            state["phase"] = "3d"
        if action == "rig":
            state["rigged_path"] = str(path)
        if action == "motion":
            state["motion_path"] = str(path)
            state["glb_path"] = str(path)
            state["phase"] = "3d"
        if action == "paint":
            state["painted_path"] = str(path)
    except Exception:
        pass

    detail = " · ".join(x for x in (
        f"{metrics.get('faces'):,} 面" if metrics.get("faces") else "",
        "水密" if metrics.get("watertight") else "",
        f"{metrics.get('textures')} 贴图" if metrics.get("textures") else "",
        f"{metrics.get('joints')} 关节" if metrics.get("joints") else "",
        f"{metrics.get('animations')} 段动画" if metrics.get("animations") else "",
    ) if x)

    reply = (f"✅ {label}完成（{el:.0f}s）\n"
             f"· 产物：`{path}`\n"
             + (f"· 指标：{detail}\n" if detail else "")
             + (f"· 资产编号：`{entry.get('id')}`（已放进「我的资产」）" if entry.get("id") else "")
             + f"\n· {str(msg)[:160]}")
    yield _cap_reply_impl(state, reply, D, ring=ring_html("model", el, done=True))


def _mesh_metrics(path) -> dict:
    """给资产库用的体检：面数/水密/贴图/关节/动画（失败就空着，不影响主流程）。"""
    out = {}
    try:
        import json as _json
        import struct as _struct

        p = Path(path)
        if p.suffix.lower() == ".glb":
            raw = p.read_bytes()
            clen, ctype = _struct.unpack("<II", raw[12:20])
            doc = _json.loads(raw[20:20 + clen].decode("utf-8"))
            out["textures"] = len(doc.get("textures") or [])
            out["joints"] = sum(len(s.get("joints") or []) for s in (doc.get("skins") or []))
            out["animations"] = len(doc.get("animations") or [])
    except Exception:
        pass
    try:
        import trimesh
        m = trimesh.load(str(path), force="mesh")
        out["faces"] = int(len(m.faces))
        out["watertight"] = bool(m.is_watertight)
    except Exception:
        pass
    return out


def _register_report(action: str, state: dict, err) -> None:
    """把失败写进 logs/capability-failures.jsonl，诊断包会带上。

    为什么不留到"用户来报"：开源项目里 90% 的失败用户根本不会说，
    下次有人报同类问题时我们能直接看到历史。
    """
    try:
        import json as _json
        p = Path(__file__).resolve().parent.parent / "logs" / "capability-failures.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "action": action,
               "error": str(err)[:600], "version": (Path(__file__).resolve().parent.parent / "VERSION")
               .read_text(encoding="utf-8").strip() if (Path(__file__).resolve().parent.parent / "VERSION").is_file() else "",
               "project": (state or {}).get("folder", "")}
        with p.open("a", encoding="utf-8") as f:
            f.write(_json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass
