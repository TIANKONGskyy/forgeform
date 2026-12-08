"""回归：整条 UI 契约不能被"更新值组件"悄悄打断（2026-12-08，P0）。

══════════════════════════════════════════════════════════════════
现象（真实事故）
══════════════════════════════════════════════════════════════════
用户点任何按钮都"没反应"：发送、生成图片、生成 3D、换模型、导出 STL、新建、上传参考图。
服务端**没有任何异常**，日志干净；客户端只收到半截数据（实测 16 个输出只到第 8 个就断）。

根因：gradio 5.50 的 `Model3D` 和 `File` **没有实现 gr.update 分支** ——
postprocess 直接 `FileData(path=str(value))`，收到 dict 就抛
    TypeError: expected str, bytes or os.PathLike object, not dict
而 `_update_ui()` 恒返回 `gr.update(visible=...)`，于是**每个**走 ui_outputs 的事件
都在序列化阶段整包失败。

为什么以前没被发现：单测只断言"函数返回值元数对"，元数确实是对的（16/16）；
错在**值的类型**，而类型错误只在 gradio 的 postprocess 里才暴露。
所以这个测试不再数元数，而是**真调 postprocess**。

规则：这类"更新值组件"的输出只能是 None / 路径 / 文本，绝不能是 gr.update()。
新增 ui_outputs 成员时，如果它属于这个集合，必须同时改 _update_ui 的产出口径。
"""
import sys
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

warnings.filterwarnings("ignore")

# gradio 里 postprocess 不接受 property-update(dict) 的组件。
# 加新组件到 ui_outputs 前先确认它在不在这个名单里（实测方式：给它塞 gr.update() 看是否抛）。
_UPDATE_UNSAFE = ("Model3D", "File", "Gallery", "Image", "Audio", "Video")


def _blocks():
    import app as A
    return A, A.build()


def _all_deps(blocks):
    return list(blocks.fns.values())


def test_ui_outputs_have_no_update_unsafe_stateful_component():
    """ui_outputs 里出现 update-unsafe 组件是允许的，但 _update_ui 必须给它裸值。

    这里只做"有出现就登记"的提示；真正的把关在下面逐个事件 postprocess。
    """
    A, blocks = _blocks()
    names = [type(b).__name__ for b in blocks.blocks.values()]
    # 至少要能构建出来（4.4.1 那次缺组件直接打不开）
    assert "Model3D" in names and "File" in names


def _postprocess_all(dep, values, where: str) -> list[tuple]:
    fails = []
    assert len(values) == len(dep.outputs), (
        f"{where}: 返回 {len(values)} 个值，但事件声明了 {len(dep.outputs)} 个输出 —— 元数漂移")
    for i, (blk, val) in enumerate(zip(dep.outputs, values)):
        try:
            blk.postprocess(val)
        except Exception as e:  # noqa: BLE001 - 就是要抓所有类型
            fails.append((i, type(blk).__name__, type(val).__name__, str(e)[:160]))
    return fails


def test_on_submit_outputs_serialize():
    """发送消息是用户第一个点的按钮 —— 它必须能把 16 个输出全部序列化。"""
    A, blocks = _blocks()
    from backend import project_manager as pm
    dep = next(d for d in _all_deps(blocks) if getattr(d.fn, "__name__", "") == "on_submit")
    last = list(A.on_submit("做一个圆形杯垫", pm.create_project()))[-1]
    fails = _postprocess_all(dep, last, "on_submit")
    assert not fails, f"这些输出序列化不了（用户会看到'点了没反应'）：{fails}"


def test_reference_upload_outputs_serialize():
    """上传参考图同理；它历史上就是这条 bug 的触发点之一。"""
    A, blocks = _blocks()
    from backend import project_manager as pm
    dep = next(d for d in _all_deps(blocks)
               if getattr(d.fn, "__name__", "") == "on_reference_uploaded")
    img = sorted((ROOT / "outputs" / "images").glob("*.png"))
    if not img:
        pytest.skip("没有可用测试图")
    last = list(A.on_reference_uploaded(str(img[0]), pm.create_project()))[-1]
    fails = _postprocess_all(dep, last, "on_reference_uploaded")
    assert not fails, f"参考图上传输出序列化失败：{fails}"


def test_update_ui_never_emits_gr_update_for_model3d_or_file():
    """直接钉死口径：_update_ui 第 3 个（viewer）与第 13 个（STL 卡片）只能是路径/None。"""
    import app as A
    vals = A._update_ui({})
    viewer, stl = vals[2], vals[13]
    for name, v in (("viewer", viewer), ("stl_file", stl)):
        assert not (isinstance(v, dict) and v.get("__type__") == "update"), (
            f"{name} 收到了 gr.update() —— gradio 5.50 的 Model3D/File 会因此抛 TypeError，"
            f"导致所有按钮静默失效")
        assert v is None or isinstance(v, (str, Path)), f"{name} 只能是路径或 None，实际 {type(v)}"
