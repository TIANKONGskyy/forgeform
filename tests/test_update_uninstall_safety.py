import pytest
from pathlib import Path

from tools import uninstall, updater


def test_uninstall_previews_by_default_and_deletes_nothing(tmp_path, monkeypatch):
    """默认（不加 --yes）只预览，一个文件都不能动。

    2026-12-08：`tools/uninstall.py` 从"只能预览"改成"默认预览、--yes 才真删"，
    这里改为通过 CLI 入口验证同样的安全契约：**不加 --yes 时绝不删除**。
    """
    root = tmp_path / "app"
    root.mkdir()
    for name in ("app.py", "VERSION", "config.json"):
        (root / name).write_text(name, encoding="utf-8")
    (root / "projects").mkdir()
    (root / "projects" / "art.glb").write_bytes(b"art")
    before = {str(p.relative_to(root)) for p in root.rglob("*")}

    # 截获真卸载：预览路径绝不应该调用到它
    from backend import studio as studio_mod
    called = []
    monkeypatch.setattr(studio_mod.Studio, "uninstall_full",
                        lambda self, data=None: called.append(data) or {"ok": True})

    rc = uninstall.main(["--root", str(root)])
    assert rc == 0
    assert called == [], "没有 --yes 时不允许调用卸载"
    assert {str(p.relative_to(root)) for p in root.rglob("*")} == before
    assert (root / "projects" / "art.glb").read_bytes() == b"art"


def test_uninstall_refuses_unrecognized_directory(tmp_path):
    """不是铸想安装目录时直接拒绝（退出码 2），不能瞎删。"""
    assert uninstall.main(["--root", str(tmp_path)]) == 2


def test_update_preserves_secrets_and_commits_version_last(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir(); dst.mkdir()
    (src / "VERSION").write_text("2", encoding="utf-8")
    (dst / "VERSION").write_text("1", encoding="utf-8")
    (src / "app.py").write_text("new", encoding="utf-8")
    (dst / "app.py").write_text("old", encoding="utf-8")
    (src / ".secrets").mkdir(); (dst / ".secrets").mkdir()
    (src / ".secrets" / "keys.json").write_text("new", encoding="utf-8")
    (dst / ".secrets" / "keys.json").write_text("old", encoding="utf-8")
    real_replace = updater.os.replace
    def fail_app(source, target):
        if target.name == "app.py":
            raise OSError("simulated disk error")
        return real_replace(source, target)
    monkeypatch.setattr(updater.os, "replace", fail_app)
    with pytest.raises(OSError):
        updater.merge(src, dst)
    assert (dst / "VERSION").read_text(encoding="utf-8") == "1"
    assert (dst / "app.py").read_text(encoding="utf-8") == "old"
    assert (dst / ".secrets" / "keys.json").read_text(encoding="utf-8") == "old"


def test_update_rolls_back_prior_changes_and_new_files(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir(); dst.mkdir()
    (src / "a.py").write_text("new", encoding="utf-8")
    (dst / "a.py").write_text("old", encoding="utf-8")
    (src / "b.py").write_text("added", encoding="utf-8")
    (src / "VERSION").write_text("2", encoding="utf-8")
    (dst / "VERSION").write_text("1", encoding="utf-8")
    real_replace = updater.os.replace

    def fail_version(source, target):
        if target.name == "VERSION":
            raise OSError("simulated disk failure")
        return real_replace(source, target)

    monkeypatch.setattr(updater.os, "replace", fail_version)
    with pytest.raises(OSError, match="simulated"):
        updater.merge(src, dst)
    assert (dst / "a.py").read_text(encoding="utf-8") == "old"
    assert not (dst / "b.py").exists()
    assert (dst / "VERSION").read_text(encoding="utf-8") == "1"
    assert not (dst / updater.TRANSACTION).exists()


def test_interrupted_update_can_recover_and_refuses_external_changes(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir(); dst.mkdir()
    (src / "a.py").write_text("new", encoding="utf-8")
    (dst / "a.py").write_text("old", encoding="utf-8")
    (src / "b.py").write_text("next", encoding="utf-8")
    real_replace = updater.os.replace

    def interrupt(source, target):
        if target.name == "b.py":
            raise KeyboardInterrupt()
        return real_replace(source, target)

    monkeypatch.setattr(updater.os, "replace", interrupt)
    with pytest.raises(KeyboardInterrupt):
        updater.merge(src, dst)
    monkeypatch.setattr(updater.os, "replace", real_replace)
    (dst / "a.py").write_text("user edit", encoding="utf-8")
    with pytest.raises(RuntimeError, match="仍在运行"):
        updater.recover(dst)
    with pytest.raises(RuntimeError, match="被修改"):
        updater.recover(dst, _internal=True)
    assert (dst / "a.py").read_text(encoding="utf-8") == "user edit"
    assert (dst / updater.TRANSACTION / "backup" / "0").is_file()
    (dst / "a.py").write_text("new", encoding="utf-8")
    assert "恢复" in updater.recover(dst, _internal=True)
    assert (dst / "a.py").read_text(encoding="utf-8") == "old"


def test_update_preflight_rejects_link_before_writes(tmp_path):
    src, dst, outside = tmp_path / "src", tmp_path / "dst", tmp_path / "outside"
    src.mkdir(); dst.mkdir(); outside.mkdir()
    (src / "a.py").write_text("new", encoding="utf-8")
    (dst / "a.py").write_text("old", encoding="utf-8")
    (src / "linked").mkdir()
    (src / "linked" / "file.py").write_text("new", encoding="utf-8")
    try:
        (dst / "linked").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks unavailable")
    with pytest.raises(ValueError):
        updater.merge(src, dst)
    assert (dst / "a.py").read_text(encoding="utf-8") == "old"
    assert not (outside / "file.py").exists()


def test_update_protects_user_data_names_case_insensitively(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir(); dst.mkdir()
    (src / "CONFIG.JSON").write_text("untrusted", encoding="utf-8")
    (src / ".SECRETS").mkdir()
    (src / ".SECRETS" / "keys.json").write_text("untrusted", encoding="utf-8")
    (src / "app.py").write_text("new", encoding="utf-8")
    result = updater.merge(src, dst)
    assert set(result["kept"]) == {"CONFIG.JSON", str(Path(".SECRETS") / "keys.json")}
    assert not (dst / "CONFIG.JSON").exists()


def test_process_termination_can_recover_with_saved_tool(tmp_path):
    import subprocess
    import sys

    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir(); dst.mkdir()
    (src / "app.py").write_text("new", encoding="utf-8")
    (dst / "app.py").write_text("old", encoding="utf-8")
    (src / "z.py").write_text("new z", encoding="utf-8")
    script = '''import os, sys
from pathlib import Path
from tools import updater
original = updater._atomic_copy
def interrupt(source, target):
    if target.name == 'z.py': os._exit(37)
    return original(source, target)
updater._atomic_copy = interrupt
updater.merge(Path(sys.argv[1]), Path(sys.argv[2]))
'''
    run = subprocess.run([sys.executable, "-c", script, str(src), str(dst)], capture_output=True, timeout=30)
    assert run.returncode == 37
    tool = dst / updater.TRANSACTION / "recover.py"
    assert tool.is_file() and (dst / "app.py").read_text(encoding="utf-8") == "new"
    env = __import__("os").environ.copy()
    env["PYTHONUTF8"] = "1"
    recovered = subprocess.run([sys.executable, str(tool), "--recover", "--to", str(dst)],
                               capture_output=True, timeout=30, env=env)
    assert recovered.returncode == 0, recovered.stderr
    assert (dst / "app.py").read_text(encoding="utf-8") == "old"
    assert not (dst / updater.TRANSACTION).exists()


def test_interrupted_preparation_recovers_without_touching_install(tmp_path):
    import subprocess
    import sys

    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir(); dst.mkdir()
    (src / "app.py").write_text("new", encoding="utf-8")
    (dst / "app.py").write_text("old", encoding="utf-8")
    script = '''import os, sys
from pathlib import Path
from tools import updater
original = updater.shutil.copy2
def interrupt(source, target):
    if Path(target).name == '0': os._exit(38)
    return original(source, target)
updater.shutil.copy2 = interrupt
updater.merge(Path(sys.argv[1]), Path(sys.argv[2]))
'''
    run = subprocess.run([sys.executable, "-c", script, str(src), str(dst)], capture_output=True, timeout=30)
    assert run.returncode == 38
    assert not (dst / updater.TRANSACTION / "journal.json").exists()
    assert "准备阶段" in updater.recover(dst)
    assert (dst / "app.py").read_text(encoding="utf-8") == "old"
    assert not (dst / updater.TRANSACTION).exists()


def test_preparation_recovery_preserves_unknown_files(tmp_path):
    import json
    import os

    root = tmp_path / "install"
    root.mkdir()
    tx = root / updater.TRANSACTION
    tx.mkdir()
    (tx / "prepare.json").write_text(json.dumps({"format": 1, "pid": os.getpid()}), encoding="utf-8")
    (tx / "personal.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="未知文件"):
        updater.recover(root, _internal=True)
    assert (tx / "personal.txt").read_text(encoding="utf-8") == "keep"
