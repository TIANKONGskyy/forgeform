"""回归：一键卸载必须真的删干净，而且**只删铸想的**（2026-12-08）。

用户报："一键卸载能力也重做一下确保一键卸载无残留"。

实测发现的真实缺陷（都已修）：
  1. `.desktop-venv`（桌面窗口那套 pywebview 依赖）**从来没被删** —— 清单里没有
  2. `config.json.bak` / `.bak_xxx` / `.bak-strata` 都留在目录里，只删了 config.json
  3. `.secrets` / `.env`（API 密钥）没删 —— 卸载后凭据还在是安全问题
  4. 注册表「应用和功能」条目没清 → 卸载后列表里还留一条点不动的铸想
  5. `uninstall_full` 无论结果如何都回"已完全卸载"，实测有残留也这么说
  6. 让 Studio 自己退出的代码写在 `return` **之后**，永远执行不到
  7. 按**名字**匹配快捷方式 → 把别人的 `ZYKT Agent Pro.lnk` 也算成铸想的
  8. 清单里 `models` 和 `models_dir` 是同一目录，大小被算了两遍
  9. `tools/uninstall.py` 只打印预览、一个文件都不删（和界面行为完全不一致）

这组测试在**临时沙箱**里造一个假安装来验证，不碰真实安装目录。
"""
import shutil
import sys
import tempfile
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
    for d in ("runtime", ".venv", ".desktop-venv", "models", "outputs",
              "logs", "temp", "projects"):
        p = root / d
        p.mkdir()
        (p / "junk.bin").write_bytes(b"x" * 256)
    (root / "config.json").write_text("{}", encoding="utf-8")
    (root / "config.json.bak").write_text("{}", encoding="utf-8")
    (root / "config.json.bak-strata").write_text("{}", encoding="utf-8")
    (root / ".secrets").mkdir()
    (root / ".secrets" / "key.txt").write_text("SECRET", encoding="utf-8")
    (root / ".env").write_text("TOKEN=1", encoding="utf-8")
    return root


@pytest.fixture()
def sandbox():
    base = Path(tempfile.mkdtemp(prefix="ff-uninst-test-"))
    root = _fake_install(base)
    outside = base / "external_models"
    outside.mkdir()
    (outside / "keep.safetensors").write_bytes(b"k")
    try:
        yield root, outside
    finally:
        shutil.rmtree(base, ignore_errors=True)


class TestPlanIsComplete:
    def test_plan_lists_everything_that_would_be_left_behind(self, sandbox):
        root, _ = sandbox
        st = studio_mod.Studio(root=str(root))
        names = {Path(i["path"]).name for i in st.uninstall_plan()["items"]}
        for must in (".desktop-venv", ".venv", "runtime", "models", "outputs",
                     "projects", "config.json", "config.json.bak",
                     "config.json.bak-strata", ".secrets", ".env"):
            assert must in names, f"清单漏了 {must}（卸载后会残留）"

    def test_plan_has_no_duplicate_paths(self, sandbox):
        """models 与 models_dir 曾指向同一目录，大小被算两遍。"""
        root, _ = sandbox
        st = studio_mod.Studio(root=str(root))
        paths = [str(Path(i["path"]).resolve()) for i in st.uninstall_plan()["items"]]
        assert len(paths) == len(set(paths)), "清单里有重复路径"


class TestPurgeRemovesEverything:
    def test_purge_clears_all_app_data(self, sandbox):
        root, outside = sandbox
        st = studio_mod.Studio(root=str(root))
        st.purge("all")
        for gone in (".venue", ".venv", ".desktop-venv", "runtime", "models",
                     "outputs", "logs", "temp", "projects", ".secrets", ".env",
                     "config.json", "config.json.bak", "config.json.bak-strata"):
            name = ".venv" if gone == ".venue" else gone
            assert not (root / name).exists(), f"{name} 没被删掉"

    def test_temp_leftover_does_not_abort_the_whole_purge(self, sandbox, monkeypatch):
        """%TEMP% 里残留 uninstall 脚本时，purge 不能一行都不删就报错。

        实测（2026-12-08）：上一次卸载/更新留下的 `forgeform-uninstall-<pid>.py`
        还在 %TEMP%，purge 开头那句统一的 `_check_delete()` 会因为它"在安装目录之外"
        抛 ValueError → 整个 purge 在删任何东西之前就失败 → 用户看到"卸载完成"，
        而 .venv / models / 输出全都在。
        """
        root, outside = sandbox
        tmp = root.parent / "FakeTemp"
        tmp.mkdir()
        leftover = tmp / "forgeform-uninstall-1234.py"
        leftover.write_text("# leftover", encoding="utf-8")
        monkeypatch.setattr(studio_mod.tempfile, "gettempdir", lambda: str(tmp))
        st = studio_mod.Studio(root=str(root))
        st.purge("all")
        assert not (root / ".venv").exists(), "purge 被临时脚本中断了"
        assert not (root / "models").exists()
        assert not leftover.exists(), "白名单内的临时脚本应当被清掉"
        assert outside.is_dir()

    def test_external_dir_untouched(self, sandbox):
        """用户指定的外部模型目录绝不能被碰。"""
        root, outside = sandbox
        st = studio_mod.Studio(root=str(root))
        st.purge("all")
        assert outside.is_dir()
        assert (outside / "keep.safetensors").is_file()


class TestShortcutMatching:
    def test_only_shortcuts_pointing_into_this_install(self, tmp_path, monkeypatch):
        """按名字匹配会把别人的 ZYKT 图标也删掉 —— 必须看快捷方式指向哪。

        实测踩到：开发机桌面上有
            ZYKT Agent Pro.lnk    -> ...\\ZYKT v2\\zykt-desktop.exe
            ZYKT Local Server.lnk -> msedge.exe
            ZYKT Server.lnk       -> msedge.exe
        这些都不是铸想，不该被卸载带走。
        """
        install = tmp_path / "Install"
        install.mkdir()
        (install / "app.py").write_text("", encoding="utf-8")
        (install / "VERSION").write_text("1", encoding="utf-8")
        desk = tmp_path / "Desktop"
        desk.mkdir()
        mine = desk / "铸想 ForgeForm.lnk"
        theirs = desk / "ZYKT Agent Pro.lnk"
        mine.write_bytes(str(install / "启动.bat").encode("mbcs", "ignore"))
        theirs.write_bytes(b"C:\\Programs\\ZYKT v2\\zykt-desktop.exe")
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.delenv("APPDATA", raising=False)
        monkeypatch.delenv("OneDrive", raising=False)
        st = studio_mod.Studio(root=str(install))
        found = [Path(p).name for p in st._shortcut_paths()]
        assert "铸想 ForgeForm.lnk" in found
        assert "ZYKT Agent Pro.lnk" not in found, "指向别处的图标不能删"


class TestHonestResult:
    def test_no_unconditional_success_message(self):
        """不能再无条件回'已完全卸载' —— 要复查并报 leftovers。"""
        src = (ROOT / "backend" / "studio.py").read_text(encoding="utf-8")
        assert "_uninstall_leftovers" in src
        assert "'leftovers': leftovers" in src
        # 旧的无条件成功返回必须消失
        assert "'ok': True, 'report': report," not in src

    def test_studio_actually_exits_after_uninstall(self):
        """让 Studio 退出的代码原来写在 return 之后，永远执行不到。"""
        src = (ROOT / "backend" / "studio.py").read_text(encoding="utf-8")
        assert "_die_soon" in src
        # _die_soon 必须在返回值之前被调用
        idx_call = src.find("self._die_soon()")
        idx_ret = src.find("return {'ok': not leftovers", 0)
        assert idx_call > 0 and idx_ret > 0
        assert idx_call < idx_ret, "_die_soon 要在 return 之前调用"


class TestCliUninstall:
    def test_cli_is_not_preview_only(self):
        """命令行卸载以前只预览、一个文件都不删，和界面行为不一致。"""
        src = (ROOT / "tools" / "uninstall.py").read_text(encoding="utf-8")
        assert "uninstall_full" in src, "必须真的调用卸载"
        assert "--yes" in src, "默认应只预览，加 --yes 才真删"
