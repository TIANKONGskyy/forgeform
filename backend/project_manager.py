"""项目管理器：创建/读取/存档对话组文件夹"""
import filecmp, json, os, shutil, tempfile, time
from pathlib import Path
from datetime import datetime

PROJECTS_DIR = Path(__file__).parent.parent / "projects"


def now_folder_name() -> str:
    return datetime.now().strftime("%Y-%m-%d_%H%M%S")


def create_project() -> dict:
    """创建新对话组文件夹，返回完整 state"""
    folder_name = now_folder_name()
    folder = PROJECTS_DIR / folder_name
    # 目录名只到「秒」：同一秒内连建两个组会撞名，mkdir(exist_ok=True) 会**静默合并成一个组**
    # （表现为"新建了对话组但内容还在老组里"，轮转也跟着失效）。撞了就加序号，保证是新组。
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    n = 2
    while True:
        try:
            folder.mkdir()
            break
        except FileExistsError:
            folder = PROJECTS_DIR / f"{folder_name}_{n}"
            n += 1
    folder_name = folder.name
    (folder / "candidates").mkdir(exist_ok=True)

    state = {
        "folder": folder_name,
        "path": str(folder),
        "phase": "empty",
        "user_prompt": "",
        "understood": "",
        "auto_params": {},
        "conversation": [],
        "candidates": [],
        "selected": "",
        "selected_idx": -1,
        "glb_path": "",
        "stl_path": "",
        "stl_size": 120,
        "meta": {"created": time.time()},
    }
    _write_meta(folder, state)
    _save_conversation(folder, [])
    return state


def _atomic_json(path: Path, data):
    """Replace a complete JSON file only after the new content is written."""
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp", delete=False) as f:
            name = f.name
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def _write_meta(folder: Path, data: dict):
    _atomic_json(folder / "meta.json", data)


def _read_meta(folder: Path) -> dict:
    try:
        with open(folder / "meta.json", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("项目元数据不是对象")
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ValueError(f"项目元数据无法读取：{folder.name}；原文件已保留") from exc


def list_projects() -> list[dict]:
    """返回所有对话组，按时间倒序"""
    if not PROJECTS_DIR.exists():
        return []
    projects = []
    for folder in sorted(PROJECTS_DIR.iterdir(), reverse=True):
        if folder.is_dir():
            try:
                meta = _read_meta(folder)
            except ValueError:
                meta = {"phase": "error", "user_prompt": "项目元数据损坏，原文件已保留"}
            if meta.get("conversation_deleted"):
                continue
            # 从 meta 或文件夹名推断状态
            phase = meta.get("phase", "unknown")
            created = meta.get("created", folder.stat().st_mtime)
            # 取第一条用户消息做摘要
            user_prompt = meta.get("user_prompt", "")
            projects.append({
                "folder": folder.name,
                "path": str(folder),
                "phase": phase,
                "created": created,
                "user_prompt": user_prompt[:40] if user_prompt else "新对话",
            })
    projects.sort(key=lambda project: float(project['created']), reverse=True)
    return projects


def load_project(folder_name: str) -> dict:
    """加载整个项目的完整状态

    `folder_name` 为空时**不能往下拼路径** —— `PROJECTS_DIR / None` 会抛
    `TypeError: unsupported operand type(s) for /: 'WindowsPath' and 'NoneType'`
    （2026-09-23 app 日志里现场抓到：Gradio 下拉框刷新后传 None）。空值一律当"没有指定"，
    返回新建项目，与"文件夹不存在"同一条路。
    """
    if not folder_name or not str(folder_name).strip():
        print("[pm] load_project 收到空 folder_name → 按新建项目处理")
        return create_project()
    folder = _project_folder(folder_name)
    if not folder.exists():
        # 文件夹不存在时创建一个新的（返回完整 state）
        return create_project()
    meta = _read_meta(folder)
    conversation = _load_conversation(folder)
    candidates = _restore_candidates(folder, meta)
    selected_idx = meta.get("selected_idx", -1)
    selected_path = ""
    saved_selected = meta.get("selected")
    if saved_selected:
        selected_name = Path(str(saved_selected).replace("\\", "/")).name
        selected_path = next((p for p in candidates if Path(p).name == selected_name), "")
    if not selected_path and (saved_selected or "selected" not in meta):
        selected_path = _get_selected(folder)
    if selected_path in candidates:
        selected_idx = candidates.index(selected_path)
    elif not selected_path or not isinstance(selected_idx, int) or not 0 <= selected_idx < len(candidates):
        selected_idx = -1
    return {
        "folder": folder_name,
        "path": str(folder),
        "phase": meta.get("phase", "confirm"),
        "user_prompt": meta.get("user_prompt", ""),
        "understood": meta.get("understood", ""),
        "conversation": conversation,
        "candidates": candidates,
        "selected": selected_path,
        "selected_idx": selected_idx,
        "img_stage": meta.get("img_stage", ""),
        "auto_params": meta.get("auto_params") or {},   # 2026-09-22：原先不返回此键
        "dimension_spec": meta.get("dimension_spec") if isinstance(meta.get("dimension_spec"), dict) else None,
        "quality": meta.get("quality", "高质量"),
        "preview_candidates": meta.get("preview_candidates"),
        "image_model": meta.get("image_model", ""),
        "model_3d": meta.get("model_3d", ""),
        "req_notes": meta.get("req_notes") or [],       # 需求聊天多轮上下文
        "base_prompt": meta.get("base_prompt", meta.get("user_prompt", "")),
        "refinements": meta.get("refinements") or [],
        "glb_path": _get_file(folder, "glb") if meta.get("has_glb", True) else "",
        "stl_path": _get_file(folder, "stl") if meta.get("has_stl", True) else "",
        "stl_size": meta.get("stl_size", 120),
        "stl_add_base": meta.get("stl_add_base") if isinstance(meta.get("stl_add_base"), bool) else None,
        "pending_rotate": bool(meta.get("pending_rotate")),
        "ref_upload_pending": bool(meta.get("ref_upload_pending")),   # 建模完待轮转（见 rotate_if_finished）
        "ref_upload": meta.get("ref_upload") or "",           # 用户上传的参考图（→ 生图走 Qwen-Image-2.1 分支）
        # 自动继续（用户 2026-09-23）：布防到期时刻/用哪个 3D 模型/布防原因。
        # 必须落盘 —— 否则刷新页面或重启后布防丢失（pending_rotate 当初就是这么漏的）。
        "auto_deadline": float(meta.get("auto_deadline") or 0),
        "auto_model": meta.get("auto_model", ""),
        "auto_reason": meta.get("auto_reason", ""),
        "auto_fired": meta.get("auto_fired", ""),
        "meta": meta,
    }


def save_project(state: dict):
    """保存项目状态到文件夹"""
    folder = _project_folder(state["folder"])
    if folder.exists() and _read_meta(folder).get("conversation_deleted"):
        raise ValueError("此对话已删除，请新建对话")
    folder.mkdir(parents=True, exist_ok=True)

    meta = state.get("meta", {})
    # 2026-11-29：phase 非法值在这里收敛（拼错不再静默导致按钮全隐藏）
    from . import phase_machine as _pm
    _ph = state.get("phase", "confirm")
    if not _pm.is_valid(_ph):
        print(f"[DSH] ⚠ 非法 phase {_ph!r} → empty（调用处需修正）")
    meta["phase"] = _pm.normalize(_ph)
    meta["user_prompt"] = state.get("user_prompt", "")
    meta["understood"] = state.get("understood", "")
    meta["stl_size"] = state.get("stl_size", 120)
    if isinstance(state.get("stl_add_base"), bool):
        meta["stl_add_base"] = state["stl_add_base"]
    else:
        meta.pop("stl_add_base", None)
    for key in ("quality", "image_model", "model_3d", "img_stage", "preview_candidates"):
        if key in state:
            meta[key] = state[key]
    # 2026-09-22：auto_params（颜色/尺寸/风格/模型）原先不落盘，
    # 重启后丢失 → 细化/生图回退默认值。一并持久化。
    if "auto_params" in state:
        meta["auto_params"] = state["auto_params"] or {}
    if isinstance(state.get("dimension_spec"), dict):
        meta["dimension_spec"] = state["dimension_spec"]
    else:
        meta.pop("dimension_spec", None)
    # 需求聊天记录（多轮上下文）：重启后仍能接着聊、总结不丢
    for key in ("req_notes", "base_prompt", "refinements"):
        if key in state:
            meta[key] = state[key]
    # 建模完成待轮转标记：漏了它，重启后这一组就永远不会轮转（模型会一直挂在同组）
    meta["pending_rotate"] = bool(state.get("pending_rotate"))
    meta["ref_upload_pending"] = bool(state.get("ref_upload_pending"))
    meta["ref_upload"] = state.get("ref_upload") or ""      # 参考图路径（否则重启后"照图生成"失效）
    # 自动继续：布防到期时刻/模型/原因（同上，不落盘就会"刷新后布防消失"）
    meta["auto_deadline"] = float(state.get("auto_deadline") or 0)
    meta["auto_model"] = state.get("auto_model", "")
    meta["auto_reason"] = state.get("auto_reason", "")
    meta["auto_fired"] = state.get("auto_fired", "")
    # ★★ 2026-10-18 补：候选图与选中图必须落盘 ★★
    #
    # 这是 AGENTS.md 里记过的同一个坑：「新建的文件状态必须同时加进
    # save_project 与 load_project 的白名单，否则重启后消失」。
    # 当时漏了 candidates / selected 这两个，后果是：
    #   出图成功、文件确实在 candidates/ 下，但 meta.json 里没有记录
    #   → autopilot_due() 判 "没有可用图片" → 5 秒后自动建模被跳过 ✗
    #   → 用户看到图了，但模型永远不自动出来（用户报的"对话之后没有生成建模"）
    if state.get("candidates") is not None:
        meta["candidates"] = state.get("candidates") or []
    if "selected" in state:
        meta["selected"] = state.get("selected") or ""
    if state.get("selected_idx") is not None:
        meta["selected_idx"] = state.get("selected_idx")

    # ★★ 2026-11-15：产物归拢到项目目录 ★★
    #
    # 问题：模型原来只落在全局 outputs/3d/（44 个文件混在一起），
    # 项目目录 projects/<ts>/ 里只有 candidates/ 图片。
    # load_project 读的是 `folder/model.glb`，所以**切换作品后模型永远是空的** ——
    # 用户看到的是"图片在、3D 不见了"，也没法从项目里下载。
    #
    # 修法：save_project 时把 state 里的 glb/stl **复制**进项目目录（不移动，
    # 全局 outputs 留着做兜底）。rename 成 model.glb / model.stl，正好对上
    # _get_file() 的约定。用 mtime 比对，避免每次保存都重写几 MB。
    for key, ext in (("glb_path", "glb"), ("stl_path", "stl")):
        src = str(state.get(key) or "")
        if key in state:
            meta[f"has_{ext}"] = bool(src)
        if not src:
            continue
        sp = Path(src)
        if not sp.is_file() or sp.stat().st_size <= 0:
            meta[f"has_{ext}"] = False
            continue
        dst = folder / f"model.{ext}"
        try:
            if sp.resolve() != dst.resolve() and (not dst.exists() or not filecmp.cmp(sp, dst, shallow=False)):
                # Do not truncate a prior model if the copy is interrupted.
                fd, temp_name = tempfile.mkstemp(prefix=f".model-{ext}-", suffix=".tmp", dir=folder)
                os.close(fd)
                try:
                    shutil.copy2(sp, temp_name)
                    os.replace(temp_name, dst)
                finally:
                    if os.path.exists(temp_name):
                        os.unlink(temp_name)
        except Exception as exc:
            meta[f"has_{ext}"] = False
            print(f"[pm] 复制 {ext} 到项目目录失败: {type(exc).__name__}: {exc}")

    _write_meta(folder, meta)

    # 保存对话历史
    _save_conversation(folder, state.get("conversation", []))


def _load_conversation(folder: Path) -> list:
    try:
        with open(folder / "conversation.json", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError("对话历史不是列表")
        return data
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise ValueError(f"对话历史无法读取：{folder.name}；原文件已保留") from exc


def _save_conversation(folder: Path, convos: list):
    _atomic_json(folder / "conversation.json", convos)


def _list_candidates(folder: Path) -> list[str]:
    """返回候选图路径列表"""
    cand_dir = folder / "candidates"
    if not cand_dir.exists():
        return []
    return sorted([str(p) for p in cand_dir.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")])


def _restore_candidates(folder: Path, meta: dict) -> list[str]:
    """Restore the saved order, without resurrecting discarded candidates."""
    if not isinstance(meta.get("candidates"), list):
        return _list_candidates(folder)
    candidate_dir = folder / "candidates"
    paths = []
    for saved in meta["candidates"]:
        if not isinstance(saved, str) or not saved:
            continue
        name = Path(saved.replace("\\", "/")).name
        candidate = candidate_dir / name
        if candidate.is_file() and candidate.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            paths.append(str(candidate))
    return paths


def _get_selected(folder: Path) -> str:
    sel = folder / "selected.jpg"
    return str(sel) if sel.exists() and sel.stat().st_size > 0 else ""


def _get_file(folder: Path, ext: str) -> str:
    f = folder / f"model.{ext}"
    return str(f) if f.exists() and f.stat().st_size > 0 else ""


def save_candidate_image(folder: Path, image_data: bytes, idx: int) -> str:
    """保存候选图，返回路径"""
    cand_dir = folder / "candidates"
    cand_dir.mkdir(exist_ok=True)
    ext = "png" if image_data.startswith(bytes.fromhex("89504e470d0a1a0a")) else (
        "webp" if image_data[:4] == b"RIFF" and image_data[8:12] == b"WEBP" else "jpg")
    path = cand_dir / f"cand_{idx}.{ext}"
    path.write_bytes(image_data)
    return str(path)


def save_selected_image(folder: Path, image_data: bytes) -> str:
    path = folder / "selected.jpg"
    path.write_bytes(image_data)
    return str(path)


def save_glb(folder: Path, data: bytes) -> str:
    path = folder / "model.glb"
    path.write_bytes(data)
    return str(path)


def save_stl(folder: Path, data: bytes) -> str:
    path = folder / "model.stl"
    path.write_bytes(data)
    return str(path)


def archive_project(folder_name: str):
    """将项目标记为已完成（归档）"""
    folder = _project_folder(folder_name)
    meta = _read_meta(folder)
    meta["archived"] = True
    _write_meta(folder, meta)


def delete_project(folder_name: str, *, confirmed: bool = False) -> None:
    """删除对话记录并从历史隐藏，保留生成文件供资产库使用。

    此操作不可撤销，调用方必须取得用户明确确认。只处理项目自身的
    元数据与对话文件，不追踪或删除任何资产引用。
    """
    if confirmed is not True:
        raise ValueError("删除对话需要确认")
    folder = _project_folder(folder_name)
    if folder.is_symlink() or getattr(folder, "is_junction", lambda: False)():
        raise ValueError("不能删除链接指向的项目")
    if not folder.is_dir():
        raise FileNotFoundError("对话不存在")
    for name in ("meta.json", "conversation.json"):
        path = folder / name
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("对话文件不能是链接")
    meta = _read_meta(folder)
    for key in ("user_prompt", "understood", "base_prompt"):
        meta.pop(key, None)
    for key in ("req_notes", "refinements", "conversation"):
        meta.pop(key, None)
    meta["conversation_deleted"] = True
    _write_meta(folder, meta)
    _save_conversation(folder, [])


def _project_folder(folder_name: str) -> Path:
    name = str(folder_name or "")
    if not name or name in (".", "..") or Path(name).name != name or "/" in name or "\\" in name:
        raise ValueError("项目名称无效")
    root = PROJECTS_DIR.resolve()
    folder = PROJECTS_DIR / name
    if root not in folder.resolve().parents:
        raise ValueError("项目目录不在项目库中")
    return folder
