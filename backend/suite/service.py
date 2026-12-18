# -*- coding: utf-8 -*-
"""P0-A 业务层：把 Store / Ops / Agent 串成可测试服务（HTTP 层只做转发）。"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from . import ops as ops_mod
from .agent import describe_ops, parse_instruction
from .store import SuiteError, SuiteStore


class SuiteService:
    def __init__(self, root: str | Path | None = None, store: SuiteStore | None = None):
        self.store = store or SuiteStore(root)
        self._agent_lock = threading.RLock()

    # ── 查询 ──────────────────────────────────────────────────────
    def health(self) -> dict:
        from . import __version__ as ver
        return {"ok": True, "service": "suite", "version": ver,
                "projects": len(self.store.list_projects())}

    def ops_specs(self) -> dict:
        return {"ops": ops_mod.OP_SPECS}

    def sources(self) -> dict:
        return {"sources": self.store.list_sources()}

    def projects(self) -> dict:
        return {"projects": self.store.list_projects()}

    def project(self, pid: str) -> dict:
        return {"project": self.store.detail(pid)}

    def import_source(self, source_id: str, title: str = "") -> dict:
        pid, doc = self.store.import_source(source_id, title)
        return {"ok": True, "project": self.store.detail(pid), "message": f"已导入「{doc['title']}」"}

    # ── 内部：执行一个 op（调用方持锁）────────────────────────────
    def _apply_locked(self, pid: str, op: str, params: dict, *, author: str = "human",
                      note: str = "") -> tuple[dict, dict]:
        doc, active, vid, vdir = self.store.begin_version(pid)
        try:
            result = ops_mod.apply_op(vdir, op, params, self.store.suite_dir(pid))
            title = result.get("title") or ""
            version, _doc = self.store.finalize_version(
                pid, active, vid, author=author, op=op, params=params,
                note=note or result.get("message") or op,
                metrics=result["metrics"], title=title)
            return version, result
        except Exception:
            self.store.abort_version(pid, vid)
            raise

    def _prepare_texture_params(self, pid: str, params: dict) -> dict:
        """把 image_base64 / image_ref 统一成 suite 相对的 image_path。"""
        p = dict(params or {})
        if p.get("image_base64"):
            rel = self.store.save_upload(pid, p.pop("image_base64"), p.pop("filename", "upload.png"))
            p["image_path"] = rel
            p.pop("image_ref", None)
        elif p.get("image_ref"):
            name = str(p.pop("image_ref"))
            ref = self.store.ref_file(pid, name)
            p["image_path"] = f"refs/{ref.name}"
        return p

    # ── 直接编辑 ──────────────────────────────────────────────────
    def apply_op(self, pid: str, op: str, params: dict | None = None, *,
                 author: str = "human", note: str = "") -> dict:
        op = str(op or "").strip()
        if op not in ops_mod.op_names():
            raise SuiteError(f"未知编辑操作：{op}")
        params = dict(params or {})
        with self.store.lock:
            self.store.load_doc(pid)  # 校验存在
            if op == "mesh.set_texture":
                params = self._prepare_texture_params(pid, params)
                if not params.get("image_path"):
                    raise SuiteError("贴图需要 image_ref 或 image_base64")
            version, result = self._apply_locked(pid, op, params, author=author,
                                                 note=note or describe_ops([{"op": op, "params": params}]))
            detail = self.store.detail(pid)
        return {"ok": True, "message": result.get("message") or "完成", "version": version,
                "project": detail}

    # ── 对话修改 ──────────────────────────────────────────────────
    def agent_edit(self, pid: str, text: str, image_base64: str | None = None,
                   filename: str = "upload.png") -> dict:
        with self._agent_lock:
            doc = self.store.load_doc(pid)
            active = self.store._active_version(doc) or {}
            metrics = active.get("metrics") or {}
            refs = [r.get("name") for r in doc.get("refs") or [] if r.get("name")]
            has_upload = bool(image_base64)
            plan = parse_instruction(text, metrics=metrics, title=doc.get("title", ""),
                                     refs=refs, has_upload=has_upload)
            if not plan.get("ok"):
                return {"ok": False, "reply": plan.get("reply") or "没听懂", "plan": [],
                        "warnings": plan.get("warnings") or [],
                        "project": self.store.detail(pid)}
            upload_rel = ""
            if has_upload:
                upload_rel = self.store.save_upload(pid, image_base64, filename)
            versions = []
            errors = []
            with self.store.lock:
                for item in plan["ops"]:
                    op = item["op"]
                    params = dict(item.get("params") or {})
                    try:
                        if "_use_upload" in params:
                            params.pop("_use_upload", None)
                            if not upload_rel:
                                raise SuiteError("没有收到上传图片")
                            params["image_path"] = upload_rel
                        elif op == "mesh.set_texture":
                            params = self._prepare_texture_params(pid, params)
                            if not params.get("image_path"):
                                raise SuiteError("贴图需要参考图或上传图片")
                        version, _res = self._apply_locked(
                            pid, op, params, author="agent",
                            note=describe_ops([{"op": op, "params": params}]))
                        versions.append(version)
                    except Exception as exc:
                        msg = str(exc) or type(exc).__name__
                        errors.append(f"{describe_ops([{'op': op, 'params': params}])}：{msg}")
                        break
            detail = self.store.detail(pid)
            done = describe_ops(plan["ops"])
            if versions:
                vids = "、".join(v["id"] for v in versions)
                reply = f"已完成：{done}（新版本 {vids}）"
                if errors:
                    reply += "；但后续失败：" + "；".join(errors)
                return {"ok": True, "reply": reply, "plan": plan["ops"], "versions": versions,
                        "warnings": plan.get("warnings") or [], "project": detail}
            reply = "修改失败：" + ("；".join(errors) if errors else "没有可执行操作")
            return {"ok": False, "reply": reply, "plan": plan["ops"], "errors": errors,
                    "warnings": plan.get("warnings") or [], "project": detail}

    # ── 回退 ──────────────────────────────────────────────────────
    def restore(self, pid: str, version: str) -> dict:
        with self.store.lock:
            self.store.restore(pid, str(version or ""))
            detail = self.store.detail(pid)
        return {"ok": True, "project": detail, "message": f"已回退到 {version}"}


__all__ = ["SuiteService"]
