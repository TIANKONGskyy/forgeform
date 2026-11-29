# -*- coding: utf-8 -*-
"""真浏览器冒烟：输入需求 → 发送 → 点生成图片 → 确认聊天里出现图片（2026-11-29）。

用法（先让 app 跑在 7860）：
    python tools/ui_smoke_cdp.py
退出码 0 = 出图并在界面里显示了；非 0 = 失败（截图留在当前目录）。

为什么要有它：Gradio 的"按钮 → 事件 → 更新组件"链路，纯单元测试测不出来；
之前"生成完成但没有预览"就是这条链路断的。
"""
import json
import subprocess
import time
import urllib.request

import websocket

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PORT = 9333
URL = "http://127.0.0.1:7860/"


def cdp_targets():
    for _ in range(30):
        try:
            data = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=2))
            pages = [t for t in data if t.get("type") == "page"
                     and "127.0.0.1:7860" in (t.get("url") or "")]
            if pages:
                return pages
        except Exception:
            pass
        time.sleep(1)
    raise SystemExit("CDP 没起来")


class C:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=30)
        self.i = 0

    def cmd(self, method, **params):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.i:
                return msg.get("result", {})

    def js(self, expr):
        r = self.cmd("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")

    def shot(self, path):
        r = self.cmd("Page.captureScreenshot", format="png")
        import base64
        with open(path, "wb") as f:
            f.write(base64.b64decode(r["data"]))


def main():
    subprocess.Popen([EDGE, "--headless=new", "--disable-gpu", f"--remote-debugging-port={PORT}",
                      "--user-data-dir=D:\\tmp\\edge_cdp_prof", "--window-size=1440,1000",
                      "--no-first-run", "--no-default-browser-check", "--disable-sync",
                      "--disable-features=msEdgeSyncPromo,msImplicitSignin", URL])
    page = cdp_targets()[0]
    c = C(page["webSocketDebuggerUrl"])
    c.cmd("Page.enable")
    c.cmd("Runtime.enable")
    time.sleep(8)
    print("  页面标题:", c.js("document.title"))
    print("  输入框数量:", c.js("document.querySelectorAll('textarea').length"))
    # 输入需求（Gradio 的 textarea 需要 input 事件）
    c.js("""(() => {
      const ta = document.querySelector('#chat_input textarea') || document.querySelector('textarea');
      if (!ta) return 'no textarea';
      ta.focus();
      ta.value = '一个白色陶瓷马克杯';
      ta.dispatchEvent(new Event('input', {bubbles: true}));
      return 'ok';
    })()""")
    time.sleep(1)
    print("  点发送:", c.js("""(() => {
      const b = [...document.querySelectorAll('button')].find(x => x.innerText.trim() === '发送');
      if (!b) return 'no send';
      b.click(); return 'clicked';
    })()"""))
    time.sleep(20)
    c.shot(r"cdp_step1.png")
    print("  截图1 完成")
    # 生成图片
    print("  点生成图片:", c.js("""(() => {
      const b = [...document.querySelectorAll('button')].find(x => x.innerText.includes('生成图片'));
      if (!b) return 'no gen button';
      b.click(); return 'clicked';
    })()"""))
    for i in range(12):
        time.sleep(10)
        n_img = c.js("document.querySelectorAll('#chatbox img').length")
        print(f"   {i*10+10}s 图片数={n_img}")
        if n_img and int(n_img) > 0:
            break
    c.shot(r"cdp_step2.png")
    n = int(c.js("document.querySelectorAll('#chatbox img').length") or 0)
    print("  截图2 完成 | chat 图片数:", n)
    return n


if __name__ == "__main__":
    import sys as _sys
    _n = main()
    _sys.exit(0 if (_n or 0) > 0 else 2)
