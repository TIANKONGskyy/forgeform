"""回归测试：卸载收尾不能杀掉自己（2026-12-07 / v4.6.9）。

背景：uninstall_finisher.py 靠一段 PowerShell 匹配「命令行里含安装路径」的进程来
结束铸想的所有窗口，然后再删目录。但收尾进程本身就是
    python <root>\\backend\\uninstall_finisher.py <root> <studio_pid>
它自己的命令行就带着 <root>，于是把自己也杀了 —— 实测 rc=-1、目录原封不动。
这里用一个仿安装目录复现并锁住「目录必须被删掉」这个结果。
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

FINISHER = Path(__file__).resolve().parent.parent / "backend" / "uninstall_finisher.py"


def test_finisher_removes_install_dir_without_killing_itself():
    """收尾脚本跑完必须 rc=0 且目录真的消失。

    这条如果挂了，用户点「一键卸载」会看到“删除失败”，而目录其实一个字节没少。
    """
    if os.name != "nt":
        pytest.skip("收尾脚本的进程匹配是 Windows 专用的")
    if not FINISHER.is_file():
        pytest.skip("uninstall_finisher.py 不在")

    root = Path(tempfile.mkdtemp(prefix="ff-uninstall-test-"))
    try:
        # 照着真实安装目录的形状摆：收尾脚本就住在 <root>\backend\ 下，
        # 因此它自己的命令行里一定包含 <root> —— 这正是自噬的触发条件。
        (root / "backend").mkdir(parents=True)
        target = root / "backend" / "uninstall_finisher.py"
        target.write_text(FINISHER.read_text(encoding="utf-8"), encoding="utf-8")
        (root / "logs").mkdir()
        (root / "logs" / "app.log").write_text("x" * 256, encoding="utf-8")
        (root / "config.json").write_text("{}", encoding="utf-8")

        proc = subprocess.run(
            [sys.executable, str(target), str(root), "0"],
            capture_output=True, text=True, errors="replace", timeout=240)

        assert not root.exists(), (
            "安装目录没有被删掉 —— 收尾进程大概又把自己杀了。"
            f" rc={proc.returncode} stdout={proc.stdout[-300:]!r} stderr={proc.stderr[-300:]!r}")
        assert proc.returncode == 0, f"收尾脚本应返回 0，实际 {proc.returncode}"
    finally:
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)


def test_finisher_ps_kill_excludes_self_and_parent():
    """静态锁住排除条件：少了 FF_PARENT，父进程（收尾脚本自己）又会被误杀。"""
    src = FINISHER.read_text(encoding="utf-8")
    assert "FF_PARENT" in src, "kill 脚本必须知道父进程 PID，否则会自杀"
    assert "uninstall_finisher" in src, "必须排除收尾脚本自身这条命令"
    assert "llama-server.exe" in src, "必须结束星枢内核，否则 runtime 目录被占用、卸载删不净"
