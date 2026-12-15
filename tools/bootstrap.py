# -*- coding: utf-8 -*-
"""启动前的自检：检查更新、桌面快捷方式、网络加速。

    python tools/bootstrap.py            # 交互（启动器调用）
    python tools/bootstrap.py --quiet    # 只检查不改动（CI / 测试）
    python tools/bootstrap.py --no-update

## 流程

1. **查最新版**（3 秒超时，失败就当没有网络）
   - 没网络 / 已经最新 → 直接返回，进应用
   - 有新版本 → 询问用户要不要装（不自动装）
2. **桌面快捷方式**：没有就建一个（只建一次，不覆盖已有的）
3. **网络加速**：使用内置下载源与自动回退

## 为什么更新不自动装

自动更新会替换正在运行的程序，用户正在用的东西突然变了很怪。
所以只**提示**，用户点了才下。而且回滚成本高 —— 更新器虽然保留用户数据，
但版本不兼容时退不回去。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
try:
    from network_route import urlopen as _route_open
except ImportError:
    from tools.network_route import urlopen as _route_open

ROOT = Path(__file__).resolve().parent.parent
REPO = "TIANKONGskyy/forgeform"
# 2026-11-28：GitHub 访问统一走内置镜像（用户不用再装 Steam++）
try:
    from backend.mirrors import gh_url as _gh_url
except Exception:  # 独立运行时的兜底
    def _gh_url(u, m=None):
        return u
API = f"https://api.github.com/repos/{REPO}/releases/latest"
API_CN = f"https://gh-proxy.com/https://api.github.com/repos/{REPO}/releases/latest"
# 2026-12-07 实测：gh-proxy 对 api 返回 403、直连偶发 DNS 失败
#   → 多点并存，哪个先回用哪个
API_CANDIDATES = [
    f"https://api.github.com/repos/{REPO}/releases/latest",
    f"https://codeload.github.com/{REPO}/zip/refs/tags/",
    f"https://gh-proxy.com/https://api.github.com/repos/{REPO}/releases/latest",
    f"https://ghfast.top/https://api.github.com/repos/{REPO}/releases/latest",
]


def _log(msg: str) -> None:
    print(msg, flush=True)


def local_version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except Exception:
        return "0.0.0"


def _version_tuple(v: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in v.strip().lstrip("v").split("."))
    except Exception:
        return (0,)



def _release_url_via_redirect(timeout: int = 6) -> str:
    """github.com/<repo>/releases/latest 会 302 到带 tag 的地址（不需要 api 域名）。"""
    url = f"https://github.com/{REPO}/releases/latest"
    try:
        req = urllib.request.Request(url, method="GET", headers={
            "User-Agent": "ForgeForm-launcher"})
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(req, timeout=timeout) as r:
            loc = r.headers.get("Location") or ""
            if not loc:
                return ""
            tag = loc.rstrip("/").rsplit("/", 1)[-1]
            return tag.lstrip("v") if tag else ""
    except _RedirectSeen as exc:
        loc = getattr(exc, "location", "") or ""
        tag = loc.rstrip("/").rsplit("/", 1)[-1]
        return tag.lstrip("v") if tag else ""
    except Exception:                            # noqa: BLE001
        return ""


def _release_tag_scrape(timeout: int = 8) -> str:
    """最后兜底：直接抓 releases 页面里的 /releases/tag/vX.Y.Z。"""
    import re
    for base in (f"https://github.com/{REPO}/releases", f"https://codeload.github.com/{REPO}/zip/refs/heads/main"):
        try:
            req = urllib.request.Request(base, headers={"User-Agent": "ForgeForm-launcher"})
            with _route_open(req, timeout=timeout) as r:
                html = r.read(200000).decode("utf-8", "ignore")
            tags = re.findall(r"/releases/tag/(v?\d+(?:\.\d+)+)", html)
            if tags:
                return max(tags, key=_version_tuple).lstrip("v")
        except Exception:                        # noqa: BLE001
            continue
    return ""


class _RedirectSeen(Exception):
    def __init__(self, location: str):
        super().__init__(location)
        self.location = location


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _RedirectSeen(newurl)


# ── 资产下载的多通道回退（2026-12-07）─────────────────────────────
ASSET_MIRRORS = ["", "https://gh-proxy.com/", "https://ghfast.top/", "https://ghproxy.net/"]


def _asset_urls(tag: str, name: str) -> list[str]:
    base = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    out = [m + base if m else base for m in ASSET_MIRRORS]
    # codeload 源码包：不含预编译资产，但更新只需要源码树，可作最后兜底
    out.append(f"https://codeload.github.com/{REPO}/zip/refs/tags/{tag}")
    return out


def _download_first(urls: list[str], dest: Path, log=print, timeout: int = 30) -> tuple[bool, str]:
    """按顺序尝试每个 URL，成功写 dest 返回 (True, url)。"""
    for url in urls:
        try:
            log(f"  下载 {url[:90]}")
            req = urllib.request.Request(url, headers={"User-Agent": "ForgeForm-launcher"})
            tmp = dest.with_suffix(dest.suffix + ".part")
            total = 0
            with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
                while True:
                    buf = r.read(262144)
                    if not buf:
                        break
                    f.write(buf)
                    total += len(buf)
            if total < 1024:
                tmp.unlink(missing_ok=True)
                log("    内容过小，换下一个通道")
                continue
            tmp.replace(dest)
            return True, url
        except Exception as exc:                  # noqa: BLE001
            log(f"    失败：{type(exc).__name__}")
            continue
    return False, ""

SITE_MANIFEST = "https://zykt.space/downloads/forgeform-latest.json"
GITEE_API = "https://gitee.com/api/v5/repos/zyktspace/forgeform/releases/latest"


def _gitee_latest(cur: str, timeout: int = 5) -> dict | None:
    """Gitee 是默认下载源；API 免登录，Release 附件可直接下。"""
    try:
        req = urllib.request.Request(GITEE_API, headers={"User-Agent": "ForgeForm-launcher"})
        with _route_open(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        latest = str(d.get("tag_name") or "").lstrip("v")
        if not latest:
            return None
        zip_url = ""
        for a in d.get("assets") or []:
            name = str(a.get("name") or "")
            if name in (f"forgeform-v{latest}.zip", f"forgeform-{latest}.zip"):
                zip_url = str(a.get("browser_download_url") or "")
                break
        if not zip_url:
            zip_url = (f"https://gitee.com/zyktspace/forgeform/releases/download/"
                       f"v{latest}/forgeform-v{latest}.zip")
        return {
            "ok": True, "has_network": True, "current": cur, "latest": latest,
            "newer": _version_tuple(latest) > _version_tuple(cur),
            "url": zip_url, "zip_url": zip_url, "tar_url": "",
            "size_mb": 0.0, "source": "gitee",
        }
    except Exception:
        return None


def _site_latest(cur: str, timeout: int = 5) -> dict | None:
    """zykt.space 的发布清单。GitHub 发不出去时，站点是唯一可信的最新版来源。"""
    try:
        req = urllib.request.Request(SITE_MANIFEST, headers={"User-Agent": "ForgeForm-launcher"})
        with _route_open(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        latest = str(d.get("version") or "").lstrip("v")
        if not latest:
            return None
        assets = d.get("assets") or {}
        tar = ""
        zip_url = ""
        for key in (f"forgeform-v{latest}.tar", f"forgeform-{latest}.tar"):
            tar = (assets.get(key) or {}).get("url") or tar
            if tar:
                break
        for key in (f"forgeform-v{latest}.zip", f"forgeform-{latest}.zip"):
            zip_url = (assets.get(key) or {}).get("url") or zip_url
            if zip_url:
                break
        if tar.startswith("/"):
            tar = "https://zykt.space" + tar
        if zip_url.startswith("/"):
            zip_url = "https://zykt.space" + zip_url
        return {
            "ok": True, "has_network": True, "current": cur, "latest": latest,
            "newer": _version_tuple(latest) > _version_tuple(cur),
            "url": zip_url or tar,
            "tar_url": tar, "zip_url": zip_url, "size_mb": 0.0, "source": "site",
        }
    except Exception:
        return None


def check_update(timeout: int = 3) -> dict:
    """查最新版。返回 {ok, has_network, latest, current, newer, url}。

    超时短（4 秒）—— 启动时不能让用户干等。失败就当作没有网络。
    """
    cur = local_version()
    # 站点清单是发布事实来源（本地发版/无 Gitee 令牌时也能让用户看到新版）。
    # 站点已经更新就直接返回；站点还没更新时再问 Gitee，避免漏掉 Gitee 上的新版。
    site = _site_latest(cur, timeout=max(3, timeout))
    if site and site.get("newer"):
        return site
    gitee = _gitee_latest(cur, timeout=max(3, timeout))
    if gitee and (not site or _version_tuple(gitee["latest"]) > _version_tuple(site["latest"])):
        return gitee
    if site:
        return site
    # ★ 2026-11-14：改成 gh-proxy 优先 + 并行查。
    #   实测：国内直连 api.github.com 必超时（4 秒白等），再走 gh-proxy 又花几秒，
    #   加起来 12.7 秒 —— 双击启动时用户会以为程序卡死了。
    #   现在两个 URL 同时发，谁先回用谁；整体上限 4 秒。
    import threading
    result = {"done": False, "payload": None, "err": ""}
    lock = threading.Lock()

    def _probe(url):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "ForgeForm-launcher", "Accept": "application/vnd.github+json"})
            with _route_open(req, timeout=timeout) as r:
                d = json.loads(r.read().decode())
            with lock:
                if not result["done"]:
                    result["done"] = True
                    result["payload"] = d
        except Exception as exc:
            with lock:
                result["err"] = f"{type(exc).__name__}: {str(exc)[:80]}"

    # 只发 gh-proxy。国内直连 api.github.com 基本必超时，先发它纯粹是浪费。
    # 如果 gh-proxy 3 秒没回，再补发直连（海外用户 / 代理可用的情况）。
    t1 = threading.Thread(target=_probe, args=(API_CN,), daemon=True)
    t1.start()
    ts = [t1]
    t1.join(timeout=timeout)
    if not result["done"]:
        t2 = threading.Thread(target=_probe, args=(API,), daemon=True)
        t2.start()
        ts.append(t2)
    for th in ts:
        # 只等 timeout，不再多等 1 秒 —— 之前 4+1=5 秒，加上连接时间实测 8.2 秒
        th.join(timeout=timeout)

    if result["payload"]:
        d = result["payload"]
        latest = (d.get("tag_name") or "").lstrip("v")
        site = _site_latest(cur)
        if site and _version_tuple(site["latest"]) > _version_tuple(latest):
            return site
        return {
            "ok": True, "has_network": True,
            "current": cur, "latest": latest,
            "newer": _version_tuple(latest) > _version_tuple(cur),
            "url": d.get("html_url") or "",
            "size_mb": round(sum(a.get("size", 0) for a in d.get("assets", [])) / 1024 / 1024, 2),
        }
    # api.github.com 不可用（DNS 失败/403）时的非-API 回退
    tag = _release_url_via_redirect() or _release_tag_scrape()
    if tag:
        latest = tag.lstrip("v")
        site = _site_latest(cur)
        if site and _version_tuple(site["latest"]) > _version_tuple(latest):
            return site
        return {"ok": True, "has_network": True, "current": cur, "latest": latest,
                "newer": _version_tuple(latest) > _version_tuple(cur),
                "url": f"https://github.com/{REPO}/releases/tag/v{latest}",
                "size_mb": 0.0, "via": "redirect"}
    site = _site_latest(cur)
    if site:
        return site
    last = result["err"] or "timeout"
    return {"ok": False, "has_network": False, "current": cur,
            "latest": cur, "newer": False, "error": last}


# ── 桌面快捷方式 ────────────────────────────────────────────
SHORTCUT_NAME = "铸想 ForgeForm.lnk"


def desktop_dir() -> Path | None:
    """拿真实桌面路径（可能被 OneDrive 重定向）。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            v, _ = winreg.QueryValueEx(k, "Desktop")
        return Path(os.path.expandvars(v))
    except Exception:
        p = Path.home() / "Desktop"
        return p if p.exists() else None


def shortcut_exists() -> bool:
    d = desktop_dir()
    return bool(d and (d / SHORTCUT_NAME).exists())


def create_shortcut(force: bool = False) -> dict:
    """在桌面建一个指向 启动.bat 的快捷方式。已存在就不动。"""
    if os.name != "nt":
        return {"ok": False, "error": "只支持 Windows"}
    d = desktop_dir()
    if not d:
        return {"ok": False, "error": "找不到桌面目录"}
    target = d / SHORTCUT_NAME
    if target.exists() and not force:
        return {"ok": True, "already": True, "path": str(target)}

    bat = ROOT / "启动.bat"
    if not bat.exists():
        bat = ROOT / "start.ps1"
    if not bat.exists():
        return {"ok": False, "error": "仓库里没有 启动.bat"}

    ps = f'''
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut("{target}")
$sc.TargetPath = "{bat}"
$sc.WorkingDirectory = "{ROOT}"
$sc.IconLocation = "{ROOT}\\docs\\assets\\icon.ico,0"
$sc.Description = "铸想 ForgeForm — 从想法到可打印的 3D 实物"
$sc.Save()
'''
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, text=True, errors="replace", timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if target.exists():
            return {"ok": True, "created": True, "path": str(target)}
        return {"ok": False, "error": (r.stderr or r.stdout or "未知")[:160]}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ── 自动更新 ────────────────────────────────────────────────
def auto_update(quiet: bool = False, *, ignore_pin: bool = False) -> dict:
    """发现新版就下载并合并。用户数据（config/outputs/models/.venv）保留。

    2026-11-13：用户要求"双击就自动更新到最新版"。所以这里不再只是提示，
    而是真的装 —— 但**保留用户数据**（updater.py 的白名单控制），
    并且失败不阻断启动（更新失败照样用旧版跑）。
    """
    # 2026-12-06 本机：锁定版本时不做自动更新。
    # 原因：启动即更新会把本机修复全部覆盖（实测 4.4.1→4.6.0→4.6.1 各覆盖一次）。
    _pin = ROOT / "runtime" / "pin-version"
    if _pin.is_file() and not ignore_pin:
        return {"ok": True, "skipped": "pinned",
                "version": _pin.read_text(encoding="utf-8").strip()}
    upd = check_update()
    if not upd.get("ok"):
        return {"ok": False, "skipped": "no-network"}
    if not upd.get("newer"):
        return {"ok": True, "skipped": "up-to-date", "version": upd.get("current")}

    tag = "v" + upd["latest"]
    if not quiet:
        _log(f"发现新版本 {upd['latest']}（当前 {upd['current']}），正在更新…")

    import tempfile
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from tools.fetch_update import fetch, safe_extract
        if upd.get("source") in ("site", "gitee") and (upd.get("zip_url") or upd.get("tar_url")):
            # 站点 / Gitee 都是 zip；safe_extract 只支持 zip。
            dl_url = upd.get("zip_url") or upd.get("tar_url")
            suffix = ".zip" if str(dl_url).endswith(".zip") else ".tar"
            dest = ROOT / 'runtime' / 'update-downloads' / f"forgeform-{upd['latest']}{suffix}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(dl_url, headers={"User-Agent": "ForgeForm-updater"})
            with _route_open(req, timeout=120) as r, open(dest, "wb") as f:
                shutil.copyfileobj(r, f)
            tmp = dest
        else:
            tmp = fetch(REPO, tag, ROOT / 'runtime' / 'update-downloads')
    except (OSError, ValueError, RuntimeError, ImportError, KeyError, TypeError) as exc:
        return {"ok": False, "error": f"下载或官方校验失败: {exc}"}

    # 解压 + 合并（updater.py 里已实现"保留用户数据"）
    extract = Path(tempfile.mkdtemp(prefix='forgeform-update-')) / 'pkg'
    try:
        safe_extract(tmp, extract)
    except Exception as exc:
        return {"ok": False, "error": f"解压失败: {exc}"}

    root = next((d for d in extract.iterdir() if (d / "app.py").exists()), None)
    if not root:
        return {"ok": False, "error": "包结构异常（没有 app.py）"}

    cmd = [sys.executable, str(ROOT / "tools" / "updater.py"),
           "--from", str(root), "--to", str(ROOT)]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=600,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    ok = r.returncode == 0
    if not quiet:
        tail = [l for l in (r.stdout or "").splitlines() if l.strip()][-3:]
        for l in tail:
            _log("  " + l)
    return {"ok": ok, "from": upd["current"], "to": upd["latest"],
            "output": (r.stdout or "")[-500:] if ok else (r.stderr or "")[-500:]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--no-update", action="store_true")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--auto-update", action="store_true",
                    help="发现新版就下载并合并（保留 config/outputs/models）")
    args = ap.parse_args()

    if not args.quiet:
        _log(f"当前版本 {local_version()}")

    # 1. 桌面快捷方式（不联网，先做）
    sc = create_shortcut()
    if not args.quiet:
        _log(f"桌面快捷方式: {'已有' if sc.get('already') else ('已创建' if sc.get('created') else '跳过')}")

    # 2. 检查更新（--auto-update 时直接装）
    upd = {"ok": False, "newer": False}
    if args.auto_update:
        res = auto_update(quiet=args.quiet)
        upd = {"ok": res.get("ok", False), "auto": True, **res}
        if not args.quiet:
            if res.get("skipped") == "up-to-date":
                _log(f"已是最新 {res.get('version')}")
            elif res.get("skipped") == "no-network":
                _log("无网络，跳过更新，直接启动")
            elif res.get("ok"):
                _log(f"已更新 {res.get('from')} → {res.get('to')}")
            else:
                _log(f"更新失败（{res.get('error')}），继续用当前版本启动")
    elif not args.no_update:
        t0 = time.time()
        upd = check_update()
        dt = time.time() - t0
        if not args.quiet:
            if not upd.get("ok"):
                _log(f"检查更新: 无网络（{dt:.1f}s），直接启动")
            elif upd.get("newer"):
                _log(f"检查更新: 发现 {upd['latest']}（当前 {upd['current']}）")
            else:
                _log(f"检查更新: 已是最新 {upd['current']}（{dt:.1f}s）")

    result = {"version": local_version(), "update": upd, "shortcut": sc}
    out = ROOT / "logs" / "bootstrap.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.quiet or args.check_only:
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
