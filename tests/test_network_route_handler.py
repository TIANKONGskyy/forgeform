# -*- coding: utf-8 -*-
"""回归：DNS 兜底的 HTTPS handler 不能自己把自己炸掉（2026-12-08）。

现场：已安装的铸想 4.6.16 跑 `tools/bootstrap.py --auto-update` 必然失败：

    File "tools/network_route.py", line 87, in https_open
        context=self._context, check_hostname=self._check_hostname)
    AttributeError: '_FallbackHTTPSHandler' object has no attribute '_check_hostname'

`urllib.request.HTTPSHandler` 只有 `_context`，**没有** `_check_hostname`
（那是 `HTTPSConnection` 的属性）。这行在 `do_open` 的调用前求值，所以只要
`urlopen()` 走到「DNS 解析失败 → 换一个 IP 重试」这条兜底路径，就 100% 抛异常 ——
更新器、模型下载、安装器全部卡死在同一行。

注意：正常网络下 `urlopen()` 第一次就走通了，**根本不会构造这个 handler**，
所以平时跑测试看不出来。这里直接构造它来锁死这条路径。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import network_route  # noqa: E402


def test_fallback_handler_has_no_dangling_attribute_access():
    """直接构造兜底 handler，让它走一遍 https_open 的参数解析。

    不真发请求：do_open 第一个动作就是解析参数，我们要验证的正是
    「解析参数前会不会先去读一个本机没有的属性」。
    """
    handler = network_route._FallbackHTTPSHandler()
    # ★ 在构造 handler 时显式传 check_hostname，urllib 才不会 A) 自动补上这个属性、
    #   B) 在 do_open 里转手当作 HTTPSConnection 的 kwarg 传给连接（连接不认这个参数）。
    #   本机实测：默认构造（None）会走到 A，属性存在但偏偏是 None，照样解释不了那个 AttributeError。
    sent = {}

    def fake_do_open(http_class, req, **kwargs):
        sent.update(kwargs)
        sent["_cls"] = http_class
        return "opened"

    handler.do_open = fake_do_open
    assert handler.https_open("dummy-request") == "opened"
    assert sent["_cls"] is network_route._FallbackConnection
    assert sent["context"] is handler._context
    assert "check_hostname" not in sent, "不要传 HTTPSConnection 不认识的参数"


def test_fallback_connection_keeps_hostname_check():
    """兜底连接必须保留证书校验（SNI 用原主机名），不能为了绕过 DNS 就关掉 TLS 检查。"""
    src = (ROOT / "tools" / "network_route.py").read_text(encoding="utf-8")
    assert "server_hostname=self.host" in src
    assert "check_hostname=False" not in src
    assert "CERT_NONE" not in src
