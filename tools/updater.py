# -*- coding: utf-8 -*-
"""把新版解压出来的内容合并进现有安装，保留用户数据。

    python tools/updater.py --from <解压出来的新版本目录> [--dry-run]

合并规则（这里错了就是灾难，所以写死在白名单里）：
  覆盖：源码、插件、文档、前端、脚本、requirements
  保留：config.json / outputs / models / .venv / logs / projects / temp

也就是说：程序更新，你的数据和配置不动。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 这些目录**永远不覆盖**：用户数据、下载的模型、虚拟环境
KEEP_DIRS = {".venv", ".desktop-venv", "outputs", "models", "logs", "projects", "temp",
             ".git", "__pycache__", "node_modules", ".pytest_cache",
             ".secrets", "runtime", "work"}
# 这些文件**永远不覆盖**：配置与本地状态
KEEP_FILES = {"config.json", "config.json.bak", ".deps-ok", ".env"}

# 只认这些扩展名的文件做覆盖（其余一律跳过，避免误伤模型/图片等大文件）
COPY_SUFFIX = {".py", ".yaml", ".yml", ".md", ".txt", ".json", ".html", ".css",
               ".js", ".ps1", ".bat", ".toml", ".cfg", ".ini", ".gitignore",
               ".gitattributes", ".editorconfig"}
# 没有扩展名但必须跟着更新（VERSION 不在的话，更新完版本号还是旧的）
COPY_NAMES = {"VERSION", "LICENSE", "NOTICE", "CHANGELOG", "Makefile", "Dockerfile"}
TRANSACTION = ".forgeform-update-transaction"


def _is_link_or_reparse(path: Path) -> bool:
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        return True
    try:
        attrs = getattr(path.lstat(), "st_file_attributes", 0)
        return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except FileNotFoundError:
        return False


def _digest(path: Path) -> str | None:
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _preserved(rel: Path) -> bool:
    # Windows paths are case-insensitive; protect user data regardless of case.
    return (any(part.casefold() in {name.casefold() for name in KEEP_DIRS} for part in rel.parts[:-1])
            or rel.name.casefold() in {name.casefold() for name in KEEP_FILES})


def _safe_target(root: Path, rel: Path) -> Path:
    if rel.is_absolute() or not rel.parts or any(p in ("", ".", "..") for p in rel.parts):
        raise ValueError(f"更新路径无效：{rel}")
    current = root
    for part in rel.parts:
        current = current / part
        if _is_link_or_reparse(current):
            raise ValueError(f"更新路径包含链接：{rel}")
    if not current.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"更新路径超出安装目录：{rel}")
    return current


def _atomic_copy(src: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".ff-update-", delete=False) as handle:
            tmp = Path(handle.name)
        shutil.copy2(src, tmp)
        os.replace(tmp, target)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()


def _write_journal(tx: Path, entries: list[dict], state: str) -> None:
    temp = tx / "journal.tmp"
    temp.write_text(json.dumps({"state": state, "pid": os.getpid(), "entries": entries}, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, tx / "journal.json")


def _assert_owner_stopped(record: dict, *, allow_self: bool = False) -> None:
    owner = record.get("pid")
    if not isinstance(owner, int) or owner <= 0:
        raise ValueError("事务记录缺少有效的进程标识，请人工检查")
    if owner == os.getpid() and not allow_self:
        raise RuntimeError("更新进程仍在运行，暂不恢复")
    if owner != os.getpid():
        try:
            import psutil
        except ImportError as exc:
            raise RuntimeError("无法确认更新进程是否结束，暂不恢复") from exc
        if psutil.pid_exists(owner):
            raise RuntimeError("更新进程仍在运行或进程号已复用，暂不恢复")


def _recover_preparing(dst: Path, tx: Path, *, allow_self: bool = False) -> str:
    marker = tx / "prepare.json"
    if not marker.is_file() or _is_link_or_reparse(marker):
        raise RuntimeError("准备阶段缺少有效标记；确认更新进程已退出后，请人工检查并移走事务目录")
    record = json.loads(marker.read_text(encoding="utf-8"))
    if record.get("format") != 1:
        raise ValueError("准备阶段标记无效，请保留事务目录并人工检查")
    _assert_owner_stopped(record, allow_self=allow_self)
    allowed = {"prepare.json", "new", "backup", "recover.py", "journal.tmp"}
    for item in tx.iterdir():
        if item.name not in allowed or _is_link_or_reparse(item):
            raise ValueError("事务目录含未知文件或链接，请保留并人工检查")
        if item.name in ("new", "backup"):
            if not item.is_dir():
                raise ValueError("事务目录结构异常，请保留并人工检查")
            for child in item.iterdir():
                if not child.name.isdecimal() or not child.is_file() or _is_link_or_reparse(child):
                    raise ValueError("事务暂存目录含未知文件，请保留并人工检查")
        elif not item.is_file():
            raise ValueError("事务目录结构异常，请保留并人工检查")
    _remove_transaction(dst, tx)
    return "已清理中断的准备阶段；安装文件未被修改"


def _remove_transaction(dst: Path, tx: Path) -> None:
    # Only the reserved transaction directory directly under this installation
    # can be removed, and never through a link or Windows junction.
    if tx != dst / TRANSACTION or _is_link_or_reparse(tx):
        raise ValueError("事务目录不安全，拒绝清理")
    if tx.resolve().parent != dst.resolve():
        raise ValueError("事务目录不在安装目录内")
    shutil.rmtree(tx)


def recover(dst: Path, *, _internal: bool = False) -> str:
    """Recover an interrupted update; preserve backups if any target changed externally."""
    dst = Path(dst).resolve()
    tx = dst / TRANSACTION
    if not tx.is_dir() or _is_link_or_reparse(tx):
        raise ValueError("未找到安全的更新事务目录")
    if not (tx / "journal.json").exists():
        return _recover_preparing(dst, tx, allow_self=_internal)
    journal = json.loads((tx / "journal.json").read_text(encoding="utf-8"))
    _assert_owner_stopped(journal, allow_self=_internal)
    if journal.get("state") == "committed":
        _remove_transaction(dst, tx)
        return "已完成的更新事务已清理"
    if journal.get("state") != "prepared" or not isinstance(journal.get("entries"), list):
        raise ValueError("事务记录无效，请保留事务目录并人工检查")
    entries = journal["entries"]
    # Preflight the whole recovery before modifying any target.
    seen = set()
    for index, entry in enumerate(entries):
        rel = Path(entry["path"])
        identity = str(rel).casefold()
        if (identity in seen or _preserved(rel)
                or (rel.suffix.lower() not in COPY_SUFFIX and rel.name not in COPY_NAMES)):
            raise ValueError("事务记录包含重复或不允许恢复的路径")
        seen.add(identity)
        target = _safe_target(dst, rel)
        current = _digest(target)
        if current not in (entry["old"], entry["new"]):
            raise RuntimeError(f"{rel} 在更新中断后被修改；已保留备份，需人工处理")
        if entry["old"] is not None and _digest(tx / "backup" / str(index)) != entry["old"]:
            raise RuntimeError(f"{rel} 的备份缺失或损坏；已保留事务目录")
    for index in range(len(entries) - 1, -1, -1):
        entry = entries[index]
        target = _safe_target(dst, Path(entry["path"]))
        if entry["old"] is None:
            if target.exists():
                target.unlink()
        elif _digest(target) != entry["old"]:
            _atomic_copy(tx / "backup" / str(index), target)
    _remove_transaction(dst, tx)
    return "已恢复更新前的文件"


def _rel_files(root: Path):
    for p in root.rglob("*"):
        if p.is_file():
            yield p, p.relative_to(root)


def merge(src: Path, dst: Path, dry: bool = False) -> dict:
    src, dst = Path(src).resolve(), Path(dst).resolve()
    if src == dst or src.is_relative_to(dst) or dst.is_relative_to(src):
        raise ValueError("更新来源和安装目录不能相同或互相包含")
    copied, skipped_keep, skipped_type = [], [], []
    # The advertised version is committed last. A failed update remains
    # identifiable as incomplete instead of reporting the new version.
    files = sorted(_rel_files(src), key=lambda item: item[1].name == "VERSION")
    plan = []
    seen = set()
    for f, rel in files:
        if _preserved(rel):
            skipped_keep.append(str(rel))
            continue
        if f.suffix.lower() not in COPY_SUFFIX and f.name not in COPY_NAMES:
            skipped_type.append(str(rel))
            continue
        identity = str(rel).casefold()
        if identity in seen:
            raise ValueError(f"更新包包含大小写冲突路径：{rel}")
        seen.add(identity)
        target = _safe_target(dst, rel)
        if not f.resolve().is_relative_to(src):
            raise ValueError(f'更新路径超出安装目录：{rel}')
        if target.exists():
            try:
                if target.read_bytes() == f.read_bytes():
                    continue                      # 内容一样，不算改动
            except Exception:
                pass
        plan.append((f, rel, target))
        copied.append(str(rel))
    if dry or not plan:
        return {"copied": copied, "kept": skipped_keep, "skipped": skipped_type}

    tx = dst / TRANSACTION
    try:
        tx.mkdir()
    except FileExistsError as exc:
        recovery = tx / "recover.py" if (tx / "recover.py").is_file() else dst / "tools" / "updater.py"
        raise RuntimeError(f"发现未完成更新事务，请运行 python \"{recovery}\" --recover --to \"{dst}\"") from exc
    prepared = False
    try:
        (tx / "prepare.json").write_text(json.dumps({"format": 1, "pid": os.getpid()}), encoding="utf-8")
        (tx / "new").mkdir()
        (tx / "backup").mkdir()
        # An update may replace this updater itself. Keep this exact recovery
        # implementation with the journal so it remains usable after a crash.
        shutil.copy2(Path(__file__).resolve(), tx / "recover.py")
        entries = []
        for index, (f, rel, target) in enumerate(plan):
            staged = tx / "new" / str(index)
            shutil.copy2(f, staged)
            old = _digest(target)
            if old is not None:
                shutil.copy2(target, tx / "backup" / str(index))
            entries.append({"path": str(rel), "old": old, "new": _digest(staged)})
        _write_journal(tx, entries, "prepared")
        prepared = True
        for index, (_, rel, _) in enumerate(plan):
            target = _safe_target(dst, rel)
            # Refuse to overwrite changes made after the snapshot.
            if _digest(target) != entries[index]["old"]:
                raise RuntimeError(f"{rel} 在更新期间被修改")
            _atomic_copy(tx / "new" / str(index), target)
        _write_journal(tx, entries, "committed")
    except Exception as exc:
        if prepared:
            try:
                recover(dst, _internal=True)
            except Exception as rollback_error:
                raise RuntimeError(f"更新失败：{exc}；自动回滚未完成：{rollback_error}。"
                                   f"备份和恢复工具保留在 {tx}") from exc
        else:
            _remove_transaction(dst, tx)
        raise
    _remove_transaction(dst, tx)
    return {"copied": copied, "kept": skipped_keep, "skipped": skipped_type}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src", help="新版本解压出来的目录")
    ap.add_argument("--to", dest="dst", default=str(ROOT), help="要合并进去的安装目录")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--recover", action="store_true", help="恢复上次中断的更新")
    args = ap.parse_args()

    dst = Path(args.dst).expanduser().resolve()
    if args.recover:
        if args.dry_run:
            ap.error("--recover 会恢复文件，不能与 --dry-run 同时使用")
        if not (dst / "app.py").is_file():
            print(f"✗ {dst} 不是铸想安装目录（没有 app.py）")
            return 1
        try:
            print(recover(dst))
            return 0
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            print(f"✗ 恢复失败：{exc}")
            return 1
    if not args.src:
        ap.error("必须指定 --from，或使用 --recover")
    src = Path(args.src).expanduser().resolve()

    # 解压出来往往多套一层 forgeform-vX.Y.Z/
    if not (src / "app.py").exists():
        subs = [d for d in src.iterdir() if d.is_dir() and (d / "app.py").exists()]
        if subs:
            src = subs[0]
        else:
            print(f"✗ {src} 里找不到 app.py，不像是铸想的版本目录")
            return 1

    if not (dst / "app.py").exists():
        print(f"✗ {dst} 不是铸想安装目录（没有 app.py）")
        return 1

    print(f"从: {src}")
    print(f"到: {dst}")
    print(f"{'（试运行，不写盘）' if args.dry_run else ''}\n")

    r = merge(src, dst, dry=args.dry_run)
    print(f"覆盖/新增 {len(r['copied'])} 个文件")
    for f in r["copied"][:20]:
        print(f"  + {f}")
    if len(r["copied"]) > 20:
        print(f"  … 还有 {len(r['copied']) - 20} 个")
    print(f"\n保留未动 {len(r['kept'])} 个（用户数据/配置）")
    for f in r["kept"][:8]:
        print(f"  · {f}")
    if len(r["kept"]) > 8:
        print(f"  … 还有 {len(r['kept']) - 8} 个")
    if r["skipped"]:
        print(f"\n跳过 {len(r['skipped'])} 个非源码文件")
    print("\n✓ 合并完成。依赖如果变了，重新跑一次 启动.bat 会自动装。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
