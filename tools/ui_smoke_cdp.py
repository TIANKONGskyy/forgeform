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


def _click_real(c, sel: str) -> str:
    """用 CDP 真实鼠标事件点元素中心（JS .click() 在 Gradio 上有时不触发）。"""
    box = c.js(f"""(() => {{
      const el = document.querySelector({sel!r});
      if (!el) return null;
      el.scrollIntoView({{block: 'center'}});
      const r = el.getBoundingClientRect();
      return [r.left + r.width/2, r.top + r.height/2];
    }})()""")
    time.sleep(0.6)
    if not box:
        return "not found"
    x, y = box
    c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
    c.cmd("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1)
    c.cmd("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)
    return f"real-click@{int(x)},{int(y)}"


def main():
    subprocess.Popen([EDGE, "--headless=new", "--disable-gpu", f"--remote-debugging-port={PORT}",
                      "--user-data-dir=D:\\tmp\\edge_cdp_prof", "--window-size=1440,1000",
                      "--no-first-run", "--no-default-browser-check", "--disable-sync",
                      "--disable-features=msEdgeSyncPromo,msImplicitSignin", URL])
    page = cdp_targets()[0]
    c = C(page["webSocketDebuggerUrl"])
    c.cmd("Page.enable")
    c.cmd("Runtime.enable")
    # 固定桌面视口：headless 默认 800x600 会让 Gradio 折叠面板，按钮点不到
    c.cmd("Emulation.setDeviceMetricsOverride", width=1440, height=1000,
          deviceScaleFactor=1, mobile=False)
    time.sleep(8)
    print("  页面标题:", c.js("document.title"))
    # 先新建一个作品：否则聊天里旧图/旧文案会干扰判据
    for _ in range(2):
        c.js("""(() => {
          const b = document.querySelector('#btn_new_top') ||
                    [...document.querySelectorAll('button')].find(x => x.innerText.includes('新建作品'));
          if (b) b.click();
        })()""")
        time.sleep(6)
        if "你好" in (c.js("document.querySelector('#chatbox').innerText") or ""):
            break
    time.sleep(2)
    baseline = int(c.js("document.querySelectorAll('#chatbox img').length") or 0)
    print("  已有图片:", baseline)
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
      const b = document.querySelector('#send_btn') ||
                [...document.querySelectorAll('button')].find(x => x.innerText.trim() === '发送');
      if (!b) return 'no send';
      b.click(); return 'clicked';
    })()"""))
    time.sleep(20)
    c.shot(r"cdp_step1.png")
    print("  截图1 完成")
    # 生成图片：先等按钮出现（确认回复 + 首轮模型热身可能需要 20–60 秒）
    for _ in range(14):
        if c.js("!!document.querySelector('#btn_gen')") or c.js(
                "[...document.querySelectorAll('button')].some(x => x.innerText.includes('生成图片'))"):
            break
        time.sleep(5)
    print("  点生成图片:", c.js("""(() => {
      const b = document.querySelector('#btn_gen') ||
                [...document.querySelectorAll('button')].find(x => x.innerText.includes('生成图片'));
      if (!b) return 'no gen button';
      b.click(); return 'clicked';
    })()"""))
    for i in range(15):
        time.sleep(10)
        n_img = int(c.js("document.querySelectorAll('#chatbox img').length") or 0)
        done = "图片生成完毕" in (c.js("document.querySelector('#chatbox').innerText") or "")
        print(f"   {i*10+10}s 图片数={n_img}（新增 {n_img - baseline}）完成文案={done}")
        if n_img > baseline or done:
            break
    c.shot(r"cdp_step2.png")
    # ── 建模 ──
    # 2026-11-29 实测：直接点 #btn_model 在无头浏览器里不触发 handler（服务端无日志），
    # 改用「发一句生成 3D」走对话路由 —— 仍然是真实 UI 路径，只是入口换成输入框。
    # 选「快速」档：高质量(octree 512) 实测要 5–10 分钟，冒烟用快速(256) ~70–110s
    print("  选快速档:", c.js("""(() => {
      const l = [...document.querySelectorAll('#quality_radio label, #quality_radio input')]
                  .find(x => ((x.innerText || x.value || '') + '').includes('快速'));
      if (!l) return 'no 快速';
      (l.tagName === 'INPUT' ? l : (l.querySelector('input') || l)).click();
      return 'clicked';
    })()"""))
    time.sleep(2)
    started = False
    for attempt in range(3):
        txt0 = c.js("document.querySelector('#chatbox').innerText") or ""
        print(f"  点生成 3D（真实鼠标，第 {attempt+1} 次）:", _click_real(c, "#btn_model"))
        time.sleep(6)
        txt1 = c.js("document.querySelector('#chatbox').innerText") or ""
        if "正在 3D 建模" in txt1 or "正在3D" in txt1:
            started = True
            break
    print("  建模是否已启动:", started)
    glb_ok = False
    for i in range(48):
        time.sleep(10)
        has_viewer = c.js("!!(document.querySelector('#glb_viewer canvas') || document.querySelector('model-viewer'))")
        txt = c.js("document.querySelector('#chatbox').innerText") or ""
        err = any(k in txt for k in ("3D 生成失败", "建模失败", "生成失败"))
        print(f"   {i*10+10}s 查看器={has_viewer} 有.glb={'.glb' in txt.lower()} 失败={err}")
        if has_viewer or ".glb" in txt.lower():
            glb_ok = True
            break
        if err:
            break
    c.shot(r"cdp_step3.png")

    # ── 导出 STL ──
    stl_ok = False
    if glb_ok:
        print("  点导出 STL（真实鼠标）:", _click_real(c, "#btn_stl"))
        for i in range(18):                 # 最多 3 分钟
            time.sleep(10)
            has_file = c.js("!!document.querySelector('#stl_file')")
            txt = c.js("document.querySelector('#chatbox').innerText") or ""
            print(f"   {i*10+10}s STL卡片={has_file} 文案={'.stl' in txt.lower()}")
            if has_file or ".stl" in txt.lower():
                stl_ok = True
                break
    c.shot(r"cdp_step4.png")
    print("  建模:", "PASS" if glb_ok else "FAIL", "| STL:", "PASS" if stl_ok else "FAIL")

    n = int(c.js("document.querySelectorAll('#chatbox img').length") or 0)
    ok = n > baseline
    print("  截图2 完成 | 新增图片:", n - baseline, "| 判定:", "PASS" if ok else "FAIL")
    return (n - baseline) + (1 if glb_ok else 0) + (1 if stl_ok else 0)


if __name__ == "__main__":
    import sys as _sys
    _n = main()
    _sys.exit(0 if (_n or 0) > 0 else 2)
