"""回归：c10.dll / WinError 1114 的**真根因**是驱动带不动这个 CUDA 轮子（2026-12-08）。

现场（另一台 Windows）：
    装完 PyTorch，验证 `import torch` 报
      OSError: [WinError 1114] 动态链接库(DLL)初始化例程失败
      Error loading "...\\torch\\lib\\c10.dll" or one of its dependencies.
    然后安装器走"重新安装 PyTorch"分支 → 又装回同一个 cu126 → 再失败。
    用户看到的就是"重装也装不好"。

根因不是装坏了：cu126 轮子的 c10.dll 要 CUDA 12.6 运行时，
老驱动的 nvcuda.dll 给不了，加载器在初始化阶段就失败。
重装同一个版本只会得到同一个错误 —— 必须**换一个 ≤ 驱动能力的轮子**。

这几条测试锁住：
  1. tag 选择要尊重本机驱动（驱动 12.1 不许选 cu126）；
  2. 诊断能把"版本不匹配"和"装坏了"区分开；
  3. 判定函数给出的说明是人话，且指出该换到哪一档。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend import torch_install as T  # noqa: E402
from backend import torch_doctor as D  # noqa: E402


@pytest.mark.parametrize("text,want", [
    ("cu126", (12, 6)),
    ("cu124", (12, 4)),
    ("cu121", (12, 1)),
    ("cu118", (11, 8)),
    ("12.1", (12, 1)),
    ("11.8", (11, 8)),
    ("garbage", (0, 0)),
    ("", (0, 0)),
])
def test_cuda_num_parses_both_spellings(text, want):
    """'cu126' 和 '12.6' 是两种写法，必须解析成同一个 (主, 次)。

    第一版写成惰性正则，把 'cu126' 拆成 (126, 0)，结果**所有 tag 都被过滤掉**，
    装不上任何轮子。这条测试就是为了钉死这个坑。
    """
    assert T._cuda_num(text) == want


@pytest.mark.parametrize("driver,expect_head", [
    ((12, 6), "cu126"),
    ((12, 4), "cu124"),
    ((12, 1), "cu121"),
    ((11, 8), "cu118"),
])
def test_tags_for_driver_never_exceeds_driver(monkeypatch, driver, expect_head):
    """选出的最高档不能超过驱动能力；其余档必须全部可用。"""
    monkeypatch.setattr(T, "driver_cuda", lambda: driver)
    tags = T.tags_for_driver()
    assert tags, "至少要给一档"
    assert tags[0] == expect_head
    for tag in tags:
        assert T._cuda_num(tag) <= driver, f"{tag} 超出驱动 {driver}"


def test_tags_for_driver_keeps_order_when_driver_unknown(monkeypatch):
    """读不到驱动时不改行为（宁可照旧，也不要误判成"驱动很老"）。"""
    monkeypatch.setattr(T, "driver_cuda", lambda: (0, 0))
    assert T.tags_for_driver() == list(T.CANDIDATE_TAGS)


def test_candidate_tags_honours_driver(monkeypatch):
    monkeypatch.delenv("FORGEFORM_TORCH_TAG", raising=False)
    monkeypatch.setattr(T, "driver_cuda", lambda: (12, 1))
    assert T.candidate_tags() == ["cu121", "cu118"]


def test_candidate_tags_honours_env_override(monkeypatch):
    """显式指定 tag 时以用户为准（排查用）。"""
    monkeypatch.setenv("FORGEFORM_TORCH_TAG", "cu118")
    monkeypatch.setattr(T, "driver_cuda", lambda: (13, 0))
    assert T.candidate_tags() == ["cu118"]


class TestMismatchReason:
    def test_flags_too_new_wheel(self):
        msg = D.cuda_mismatch_reason({"torch_cuda": "cu126", "driver_cuda": (12, 1)})
        assert msg, "cu126 + 驱动 12.1 必须判成不匹配"
        assert "cu121" in msg, "要指出该换到哪一档"
        assert "装坏了" in msg, "要说明这不是装坏了（避免用户无限重装）"

    def test_accepts_compatible_wheel(self):
        assert not D.cuda_mismatch_reason({"torch_cuda": "cu126", "driver_cuda": (12, 6)})
        assert not D.cuda_mismatch_reason({"torch_cuda": "cu118", "driver_cuda": (13, 0)})

    def test_cpu_build_is_not_a_cuda_mismatch(self):
        """CPU 版 torch 是另一类问题（没装 CUDA 轮子），不该报成版本不匹配。"""
        assert not D.cuda_mismatch_reason({"torch_cuda": "cpu", "driver_cuda": (12, 6)})

    def test_unknown_driver_says_nothing(self):
        assert not D.cuda_mismatch_reason({"torch_cuda": "cu126", "driver_cuda": (0, 0)})


def test_studio_repairs_by_switching_tag_not_reinstalling_same(monkeypatch):
    """自愈流程必须"换档重装"，而不是把同一个 cu126 再装一遍。"""
    import inspect
    from backend import studio
    src = inspect.getsource(studio.Studio._verify_torch_runtime)
    assert "cuda_mismatch_reason" in src, "必须先判驱动兼容性"
    assert "tags_for_driver" in src, "必须按驱动挑 tag"
    # 驱动不匹配的那一支必须在"force-reinstall"那支之前
    assert src.index("cuda_mismatch_reason") < src.index("--force-reinstall"), \
        "驱动不匹配要在无脑重装之前拦下"
