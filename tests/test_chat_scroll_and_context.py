"""回归：对话区能滚、上下文不被流程噪音挤掉（2026-12-08）。

用户报的两条：
  · "对话区域无法滑动，整个区域的滑动设计混乱"
  · "单一对话的上下文能力几乎没有"

第一条的实测证据（1440×1000，7 轮对话）：
    #chatbox clientH=354  scrollH=2031  overflowY=visible  → 滚不动
    页面被撑到 2915px，输入框被推到屏幕外
  根因：creative.css 与 desktop_workspace.css 里**十几处** #chatbox 高度规则
  互相 !important 覆盖，最后一条又把 overflow 设回 visible。

第二条的实测证据：
    recent_turns() 只取最后 6 条、每条截 120 字，而且把"图片生成完毕 / 正在建模 /
    已选中图 B"这些流程气泡当成对话 —— 真正的交流被挤没了。
"""
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import agent as A  # noqa: E402


def _css(*names):
    return "\n".join((ROOT / "ui" / n).read_text(encoding="utf-8") for n in names)


class TestChatboxScrolls:
    def _authoritative_block(self) -> str:
        """取 desktop_workspace.css 里那段"唯一权威"的对话区规则。"""
        css = _css("desktop_workspace.css")
        marker = "2026-12-08 对话区高度/滚动"
        idx = css.find(marker)
        assert idx > 0, "desktop_workspace.css 末尾应有 2026-12-08 的权威规则段"
        return css[idx:]

    def test_chatbox_has_own_scroll(self):
        """桌面端对话区必须有确定高度 + overflow-y:auto（否则内容溢出不可滚）。"""
        block = self._authoritative_block()
        assert "overflow-y: auto !important" in block, "对话区必须自己滚"
        assert "height: clamp(" in block, "对话区必须是固定高度（否则被内容撑破）"

    def test_no_smooth_scroll_on_chatbox(self):
        """scroll-behavior:smooth 会让脚本读 scrollTop 拿到 0，自动贴底失效。"""
        block = self._authoritative_block()
        assert "scroll-behavior: auto" in block, "对话区不能用 smooth"
        assert "scroll-behavior: smooth" not in block

    def test_app_binds_autoscroll(self):
        src = (ROOT / "app.py").read_text(encoding="utf-8")
        layout = (ROOT / "ui" / "layout.py").read_text(encoding="utf-8")
        assert "__forgeChatScrollBound" in src
        assert "chat_bottom_btn" in src
        assert "autoscroll=False" in layout
        # 用户要求取消自动贴底，只保留一键回到底部。
        assert "stickToBottom" not in src
        assert "__forgeChatUserScrolledAt" not in src


class TestConversationContext:
    def test_workflow_noise_is_filtered(self):
        """出图回执/建模进度/选图回执不该占用上下文配额。"""
        st = {"conversation": [
            {"role": "user", "content": "做一个马克杯，白色陶瓷",
             "ai_reply": "收到，做一个白色陶瓷马克杯。"},
            {"role": "assistant", "ai_reply": "🎨 图片生成完毕！风格：写实"},
            {"role": "user", "content": "把手加粗一点", "ai_reply": "好，把手加粗。"},
            {"role": "assistant", "ai_reply": "🧊 正在 3D 建模…本机历史中位 160s"},
            {"role": "assistant", "ai_reply": "你选择了图 B（写实风格）。"},
        ], "base_prompt": "一个白色陶瓷马克杯"}
        out = A.recent_turns(st)
        assert "把手加粗" in out, "真实对话必须保留"
        assert "做一个马克杯" in out
        assert "图片生成完毕" not in out, "出图回执不该进上下文"
        assert "正在 3D 建模" not in out
        assert "你选择了图 B" not in out

    def test_falls_back_to_requirement_when_all_noise(self):
        """对话全是流程气泡时，至少把"这一组在做什么"告诉模型。"""
        st = {"conversation": [{"role": "assistant", "ai_reply": "正在生成图片…"}],
              "base_prompt": "一个齿轮"}
        out = A.recent_turns(st)
        assert "一个齿轮" in out

    def test_context_window_is_wider_than_three_turns(self):
        """原来只看最后 6 条（≈3 轮），用户说"再加个把手"时已经看不到前面。"""
        conv = []
        for i in range(8):
            conv.append({"role": "user", "content": f"第{i}轮补充", "ai_reply": f"好，第{i}轮"})
        out = A.recent_turns({"conversation": conv})
        # 至少要能看到若干轮之前的内容，而不是只剩最后一轮
        assert "第7轮" in out
        assert "第3轮" in out or "第2轮" in out, "窗口太窄，早几轮的内容要能看到"

    def test_empty_conversation_is_safe(self):
        assert A.recent_turns({}) == "(无历史)"
        assert A.recent_turns({"conversation": None}) == "(无历史)"
