"""回归：兜底提示词模板（_safe_english_template）的两个"静默失效"。

这一层是**扩写失败时的最后一道**，而扩写失败是线上常态
（GPU 被占时对话模型 31~39 s 超时后就是失败）。所以这里错了不会报错，
只会让图和需求对不上，用户体感是"准确性不行"。

══════════════════════════════════════════════════════════════════
2026-12-08 实测抓到的两条
══════════════════════════════════════════════════════════════════
① 词表形近字：「拱桥」被写成「早桥」、「橱柜」被写成「橱枱」。
   错字永远匹配不到用户输入 —— 这两条等于不存在。
   实测 _safe_english_template("多孔拱桥") 走的是单字「桥」→ "bridge"，
   拱桥的几何特征（rch）整个没了。

② IP 分支丢属性：_safe_english_template 命中 IP 时只拼 base_en + 姿态，
   **没有拼 _ip_specific_attrs**（主路径 enhance_image_prompt 拼了）。
   实测「红色马甲的小黄人」→ 属性 "wearing a vest, red" 被算了出来，
   又在这里被丢掉，最终提示词里一个 red / vest 都没有。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import backend.describer as de  # noqa: E402


class TestVocabHasNoLookalikeTypos(unittest.TestCase):
    """词表键必须是用户真的会打的字；形近字等于白写一条。"""

    def test_拱桥命中拱桥而不是单字桥(self):
        """错字「早桥」在时，"多孔拱桥" 只能命中单字「桥」→ 丢了拱形。"""
        self.assertEqual(de._OBJECT_EN.get("拱桥"), "arch bridge")
        self.assertNotIn("早桥", de._OBJECT_EN, "形近字「早桥」不该留在词表里")
        out = de._safe_english_template("多孔拱桥")
        self.assertIn("arch bridge", out)

    def test_橱柜命中橱柜(self):
        self.assertEqual(de._OBJECT_EN.get("橱柜"), "cabinet")
        self.assertNotIn("橱枱", de._OBJECT_EN, "形近字「橱枱」不该留在词表里")

    def test_词表键不含生僻形近字(self):
        """防止再手滑：键里出现这些字基本都不是用户输入会用的写法。"""
        bad_chars = "早枱"
        offenders = [k for k in de._OBJECT_EN if any(c in k for c in bad_chars)]
        self.assertEqual(offenders, [], f"词表里还有形近字键：{offenders}")


class TestIpFallbackKeepsAttributes(unittest.TestCase):
    """IP 角色的用户属性（衣物/配色/配件）必须进兜底提示词。

    为什么只在这里测：主路径 enhance_image_prompt 早就拼了 attrs，
    漏的就是兜底这条 —— 而兜底正是超时/失败时走的路径。
    """

    def test_红色马甲不能丢(self):
        out = de._safe_english_template("红色马甲的小黄人")
        self.assertIn("red", out, f"配色被丢：{out}")
        self.assertIn("vest", out, f"马甲（几何差异）被丢：{out}")

    def test_眼镜不能丢(self):
        out = de._safe_english_template("一个小黄人，戴眼镜")
        self.assertIn("glasses", out, f"配件被丢：{out}")

    def test_没写属性时不该凭空加(self):
        """没属性就别拼空串/多余逗号。"""
        out = de._safe_english_template("钢铁侠")
        self.assertIn("Iron Man", out)
        self.assertNotIn(", ,", out)
        self.assertFalse(out.startswith(","))

    def test_兜底输出仍然不含中文(self):
        for zh in ("红色马甲的小黄人", "多孔拱桥", "橱柜"):
            out = de._safe_english_template(zh)
            self.assertFalse(de._has_cn(out), f"{zh} → 兜底里还留着中文：{out}")


if __name__ == "__main__":
    unittest.main()
