"""Agent Pro capabilities integrated into ForgeForm's built-in Agent.

These are native, local tools: PC files, visible apps, screenshots, web,
office/PDF reading, memory, skills and an explicitly opt-in shell.  They are
deliberately allow-listed (no arbitrary path traversal) and write operations
are limited to user folders / ForgeForm outputs with automatic backups.
"""
from __future__ import annotations

import html
import base64
import ipaddress
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _home() -> Path:
    return Path.home()


# Read: user home and known project/model folders.  Write: only user folders
# and ForgeForm's own output areas.  Narrower than Agent Pro's old D:\ allowlist.
READ_ROOTS = [
    _home(), _home() / "Desktop", _home() / "Documents", _home() / "Downloads",
    ROOT, Path("D:/myagent"), Path("D:/ZYKT-studio"),
    Path("D:/ComfyUI-New"), Path("D:/AI-Workshop"), Path("D:/models"),
]
WRITE_ROOTS = [
    _home() / "Desktop", _home() / "Documents", _home() / "Downloads",
    ROOT / "outputs", ROOT / "projects", ROOT / "workspace",
]

_DENY_PARTS = {".secrets", ".runs", ".git", "node_modules", ".venv", "__pycache__"}
_DENY_NAMES = {"config.json", ".env", "agent-token.txt", "tokens.json",
               "issued.dat", "keys.dat", "accounts.json", "settings.json"}

_MAX_READ = 2 * 1024 * 1024
_MAX_WRITE = 1024 * 1024
_MAX_TEXT = 50_000


def _under(path: Path, roots: list[Path]) -> bool:
    for root in roots:
        try:
            if path == root or root in path.parents:
                return True
        except OSError:
            continue
    return False


def _resolve(path: str, *, write: bool = False) -> Path:
    raw = str(path or "").strip().strip('"')
    if not raw:
        raise ValueError("路径不能为空")
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not p.is_absolute():
        p = ROOT / p
    p = p.resolve()
    if any(part in _DENY_PARTS for part in p.parts):
        raise PermissionError("该目录不允许访问")
    if p.name.lower() in _DENY_NAMES:
        raise PermissionError("密钥/配置文件不允许读取或写入")
    roots = WRITE_ROOTS if write else READ_ROOTS
    if not _under(p, roots):
        raise PermissionError("路径不在安全白名单内")
    if write and _under(p, [ROOT]) and not _under(p, [ROOT / "outputs", ROOT / "projects", ROOT / "workspace"]):
        raise PermissionError("只能写入 outputs / projects / workspace")
    return p


def _result(ok: bool, summary: str, **data) -> dict:
    return {"ok": bool(ok), "summary": summary, **data}


def _clip(text, n: int = 12000) -> str:
    s = str(text or "")
    return s if len(s) <= n else s[:n] + "\n…（已截断）"


def _backup(p: Path) -> str:
    if not p.exists():
        return ""
    bak = p.with_name(p.name + ".bak-" + time.strftime("%Y%m%d-%H%M%S"))
    i = 1
    while bak.exists():
        bak = p.with_name(p.name + f".bak-{time.strftime('%Y%m%d-%H%M%S')}-{i}")
        i += 1
    bak.write_bytes(p.read_bytes())
    return str(bak)


def _atomic_write(p: Path, data: bytes) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp-" + str(os.getpid()))
    tmp.write_bytes(data)
    os.replace(tmp, p)


def shell_enabled() -> bool:
    try:
        data = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
        return bool((data.get("agent") or {}).get("allow_shell") is True)
    except (OSError, ValueError):
        return False


def set_shell_enabled(enabled: bool) -> dict:
    from tools import forgeform_agent as cli
    return cli.config_set("agent.allow_shell", "true" if enabled else "false")


# ── PC files / apps / screen ──────────────────────────────────────────────


def pc_list(path: str = "", limit: int = 100) -> dict:
    p = _resolve(path or str(_home()))
    if p.is_file():
        st = p.stat()
        return _result(True, f"文件：{p}（{st.st_size} B）", path=str(p), entries=[
            {"name": p.name, "kind": "file", "size": st.st_size, "mtime": int(st.st_mtime)}])
    entries = []
    for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:max(1, min(int(limit or 100), 300))]:
        try:
            st = child.stat()
            entries.append({"name": child.name, "kind": "dir" if child.is_dir() else "file",
                            "size": 0 if child.is_dir() else st.st_size,
                            "mtime": int(st.st_mtime)})
        except OSError:
            continue
    return _result(True, f"{p}：{len(entries)} 项", path=str(p), entries=entries)


def pc_read(path: str, max_chars: int = 12000) -> dict:
    p = _resolve(path)
    if not p.is_file():
        raise ValueError("文件不存在")
    size = p.stat().st_size
    if size > _MAX_READ:
        raise ValueError(f"文件过大（{size} B，上限 2 MB）")
    raw = p.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ValueError("这是二进制文件；文档请用 read_docx/read_pptx/read_xlsx/read_pdf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("gbk")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", errors="replace")
    n = max(1000, min(int(max_chars or 12000), _MAX_TEXT))
    return _result(True, f"已读取 {p.name}（{len(text)} 字符）", path=str(p),
                   text=_clip(text, n), chars=len(text))


def pc_write(path: str, content: str, overwrite: bool = False) -> dict:
    p = _resolve(path, write=True)
    if p.is_dir():
        raise ValueError("目标是目录")
    data = str(content or "").encode("utf-8")
    if len(data) > _MAX_WRITE:
        raise ValueError("内容超过 1 MB 上限")
    if p.exists() and not overwrite:
        raise ValueError("文件已存在；需要覆盖请传 overwrite=true")
    bak = _backup(p)
    _atomic_write(p, data)
    return _result(True, f"已写入 {p}（{len(data)} B）" + (f"，备份 {Path(bak).name}" if bak else ""),
                   path=str(p), bytes=len(data), backup=bak)


def pc_patch(path: str, old: str, new: str, count: int = 1) -> dict:
    p = _resolve(path, write=True)
    if not p.is_file():
        raise ValueError("文件不存在")
    if not old:
        raise ValueError("old 不能为空")
    text = p.read_text(encoding="utf-8", errors="replace")
    if old not in text:
        raise ValueError("未找到要替换的 old 文本")
    n = max(1, min(int(count or 1), 100))
    out = text.replace(old, str(new or ""), n)
    bak = _backup(p)
    _atomic_write(p, out.encode("utf-8"))
    return _result(True, f"已替换 {p.name}（最多 {n} 处）" + (f"，备份 {Path(bak).name}" if bak else ""),
                   path=str(p), backup=bak)


def pc_mkdir(path: str) -> dict:
    p = _resolve(path, write=True)
    p.mkdir(parents=True, exist_ok=True)
    return _result(True, f"目录已创建：{p}", path=str(p))


def pc_apps(limit: int = 80) -> dict:
    import psutil
    names = []
    for proc in psutil.process_iter(["name"]):
        try:
            name = (proc.info.get("name") or "").strip()
            if name and name.lower() not in {x.lower() for x in names}:
                names.append(name)
        except (psutil.Error, OSError):
            continue
    names = sorted(names, key=str.lower)[:max(1, min(int(limit or 80), 200))]
    return _result(True, f"运行中的应用/进程：{len(names)} 个", apps=names)


def pc_screenshot(path: str = "") -> dict:
    from PIL import ImageGrab
    if path:
        p = _resolve(path, write=True)
    else:
        p = _resolve(str(ROOT / "outputs" / "agentpro" / ("screenshot-" + time.strftime("%Y%m%d-%H%M%S") + ".png")), write=True)
    p.parent.mkdir(parents=True, exist_ok=True)
    img = ImageGrab.grab()
    img.save(p)
    return _result(True, f"截图已保存：{p}（{img.width}×{img.height}）", path=str(p),
                   width=img.width, height=img.height, artifacts=[{"kind": "image", "path": str(p)}])


# ── Shell (explicitly opt-in) ─────────────────────────────────────────────


def run_shell(command: str, timeout: int = 30, confirm: bool = False) -> dict:
    if not shell_enabled():
        return _result(False, "终端能力未开启：请在「本地工具与诊断」勾选“允许 Agent 运行 PowerShell”")
    if confirm is not True:
        return _result(False, "运行终端命令需要显式 confirm=true")
    cmd = str(command or "").strip()
    if not cmd or len(cmd) > 2000:
        raise ValueError("命令为空或过长")
    sec = max(1, min(int(timeout or 30), 60))
    exe = ["powershell", "-NoProfile", "-Command", cmd] if os.name == "nt" else ["bash", "-lc", cmd]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run(exe, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=sec, env=env)
    out = _clip(r.stdout, 8000)
    err = _clip(r.stderr, 4000)
    return _result(r.returncode == 0,
                   f"命令结束（退出码 {r.returncode}）" + (f"：{out[:500]}" if out else ""),
                   returncode=r.returncode, stdout=out, stderr=err)


# ── Web ───────────────────────────────────────────────────────────────────


def _public_url(url: str) -> str:
    u = urllib.parse.urlsplit(str(url or "").strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("只支持 http/https URL")
    host = u.hostname.lower()
    if host in ("localhost",) or host.endswith(".local"):
        raise PermissionError("不允许访问本机/内网地址")
    try:
        infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise ValueError(f"域名解析失败：{exc}") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise PermissionError("不允许访问本机/内网地址")
    return urllib.parse.urlunsplit(u)


def _http_get(url: str, timeout: int = 12) -> tuple[str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 ForgeForm-AgentPro/1.0"})
    # The embedded Python in a venv does not always inherit the Windows cert
    # store; use certifi's bundle when available so HTTPS tools work out of box.
    context = None
    if url.lower().startswith("https://"):
        try:
            import certifi
            context = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            context = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=max(1, min(int(timeout), 30)), context=context) as r:
        raw = r.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raw = raw[:1024 * 1024]
        ctype = r.headers.get("Content-Type", "")
        charset = "utf-8"
        m = re.search(r"charset=([\w-]+)", ctype, re.I)
        if m:
            charset = m.group(1)
        try:
            return raw.decode(charset, errors="replace"), ctype
        except LookupError:
            return raw.decode("utf-8", errors="replace"), ctype


def _html_text(raw: str) -> tuple[str, str]:
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
    if m:
        title = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))).strip()
    s = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw, flags=re.I | re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return title, re.sub(r"\s+", " ", html.unescape(s)).strip()


def web_fetch(url: str, max_chars: int = 12000) -> dict:
    target = _public_url(url)
    raw, ctype = _http_get(target)
    title, text = _html_text(raw) if "html" in ctype.lower() or raw.lstrip().lower().startswith(("<!doctype", "<html")) else ("", raw)
    n = max(500, min(int(max_chars or 12000), 30000))
    return _result(True, f"已抓取 {url}（{len(text)} 字符）", url=target, title=title,
                   text=_clip(text, n), content_type=ctype)


def web_search(query: str, limit: int = 5) -> dict:
    q = str(query or "").strip()
    if not q:
        raise ValueError("query 不能为空")
    n = max(1, min(int(limit or 5), 10))
    items = []
    sources = [
        ("bing", "https://www.bing.com/search?q=" + urllib.parse.quote(q) + "&setlang=zh-CN"),
        ("ddg", "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q)),
    ]
    for source, url in sources:
        try:
            raw, _ = _http_get(url, timeout=15)
        except Exception:
            continue
        if source == "bing":
            for block in re.findall(r'<li[^>]+class="[^"]*\bb_algo\b[^"]*"[^>]*>(.*?)</li>', raw, re.I | re.S):
                m = re.search(r'<h2[^>]*>.*?<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.I | re.S)
                if not m:
                    continue
                href = html.unescape(m.group(1))
                if "bing.com/ck/a" in href:
                    try:
                        u = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get("u", [""])[0]
                        if u.startswith("a1"):
                            href = base64.urlsafe_b64decode(u[2:] + "=" * (-len(u[2:]) % 4)).decode("utf-8", "replace")
                    except Exception:
                        pass
                title = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
                if not title or not href.startswith("http"):
                    continue
                sn = re.search(r'<p[^>]*>(.*?)</p>', block, re.I | re.S)
                snippet = html.unescape(re.sub(r"<[^>]+>", "", sn.group(1))).strip() if sn else ""
                items.append({"title": title, "url": href, "snippet": snippet[:300]})
                if len(items) >= n:
                    break
        else:
            for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', raw, re.I | re.S):
                href = html.unescape(m.group(1))
                if "uddg=" in href:
                    try:
                        href = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)["uddg"][0])
                    except Exception:
                        pass
                title = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
                if title and href.startswith("http"):
                    items.append({"title": title, "url": href, "snippet": ""})
                if len(items) >= n:
                    break
        if items:
            break
    return _result(bool(items), f"搜索 {q}：{len(items)} 条结果" if items else "没有拿到搜索结果（网络/搜索源不可用）",
                   query=q, results=items, source=source if items else "")


# ── Office / PDF reading ──────────────────────────────────────────────────


def read_docx(path: str, max_chars: int = 16000) -> dict:
    p = _resolve(path)
    from docx import Document
    doc = Document(str(p))
    out = [x.text.strip() for x in doc.paragraphs if x.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            out.append(" | ".join(c.text.strip() for c in row.cells))
    text = "\n".join(out)
    return _result(True, f"已读取 Word：{p.name}（{len(out)} 段）", path=str(p), text=_clip(text, max_chars))


def read_pptx(path: str, max_chars: int = 16000) -> dict:
    p = _resolve(path)
    from pptx import Presentation
    prs = Presentation(str(p))
    out = []
    for i, slide in enumerate(prs.slides, 1):
        lines = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                t = shape.text.strip()
                if t:
                    lines.append(t)
        if lines:
            out.append(f"--- 第 {i} 页 ---\n" + "\n".join(lines))
    text = "\n".join(out)
    return _result(True, f"已读取 PPT：{p.name}（{len(prs.slides)} 页）", path=str(p), text=_clip(text, max_chars))


def read_xlsx(path: str, max_chars: int = 16000) -> dict:
    p = _resolve(path)
    from openpyxl import load_workbook
    wb = load_workbook(str(p), read_only=True, data_only=True)
    out = []
    try:
        for ws in wb.worksheets:
            out.append(f"--- {ws.title} ---")
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v) for v in row]
                if any(vals):
                    out.append(" | ".join(vals))
    finally:
        wb.close()
    text = "\n".join(out)
    return _result(True, f"已读取 Excel：{p.name}（{len(wb.sheetnames)} 表）", path=str(p), text=_clip(text, max_chars))


def read_pdf(path: str, max_chars: int = 16000) -> dict:
    p = _resolve(path)
    from pypdf import PdfReader
    reader = PdfReader(str(p))
    pages = []
    for i, page in enumerate(reader.pages):
        try:
            pages.append(f"--- 第 {i + 1} 页 ---\n{page.extract_text() or ''}")
        except Exception:
            pages.append(f"--- 第 {i + 1} 页 ---\n（读取失败）")
    text = "\n".join(pages)
    return _result(True, f"已读取 PDF：{p.name}（{len(reader.pages)} 页）", path=str(p), text=_clip(text, max_chars))


# ── Memory / skills ───────────────────────────────────────────────────────


def memory_add(key: str, value: str, scope: str = "global", tags: str = "") -> dict:
    from . import agent_memory
    k = str(key or "").strip()
    v = str(value or "").strip()
    if not k or not v:
        raise ValueError("key/value 不能为空")
    agent_memory.remember(k[:100], v[:2000], str(scope or "global")[:40], str(tags or "")[:200])
    return _result(True, f"已记住：{k}")


def memory_search(query: str, max_chars: int = 2000) -> dict:
    from . import agent_memory
    text = agent_memory.context_block(str(query or ""), max_chars=max(200, min(int(max_chars or 2000), 6000)))
    return _result(True, "已检索长期记忆" if text else "没有相关记忆", text=text)


def skill_list() -> dict:
    from . import skills
    rows = [{"name": x.get("name", ""), "description": x.get("description", ""),
             "version": x.get("version", "")} for x in skills.list_skills()]
    return _result(True, f"可用技能：{len(rows)} 个", skills=rows)


def skill_read(name: str, max_chars: int = 12000) -> dict:
    from . import skills
    want = str(name or "").strip().lower()
    for x in skills.list_skills():
        if str(x.get("name", "")).lower() == want or Path(x.get("path", "")).parent.name.lower() == want:
            p = Path(x["path"])
            text = p.read_text(encoding="utf-8", errors="replace")
            return _result(True, f"技能 {x.get('name')}：{p}", name=x.get("name"), text=_clip(text, max_chars))
    raise ValueError("未找到技能：" + str(name))


def agentpro_status() -> dict:
    from . import agent_pro
    st = agent_pro.installed()
    return _result(True,
                   f"Agent Pro 本机：{'已安装 ' + str(st.get('version') or '') if st.get('installed') else '未安装'}；"
                   f"原生能力 {len(TOOL_NAMES)} 个；终端 {'已开启' if shell_enabled() else '未开启'}",
                   installed=st, tools=list(TOOL_NAMES), shell_enabled=shell_enabled())


# ── Tool metadata / dispatch ──────────────────────────────────────────────


TOOLS: dict[str, dict] = {
    "agentpro_status": {"desc": "查看 Agent Pro 本机安装与已集成的原生能力（PC/文件/网页/文档/记忆/技能/终端）", "args": {}},
    "pc_list": {"desc": "列出白名单目录下的文件（桌面/文档/下载/铸想目录等）", "args": {"path": "str（可选）", "limit": "int（可选）"}},
    "pc_read": {"desc": "读取白名单内的文本文件（UTF-8/GBK）", "args": {"path": "str", "max_chars": "int（可选）"}},
    "pc_write": {"desc": "写入文本文件到白名单写目录（自动备份；覆盖需 overwrite=true）", "args": {"path": "str", "content": "str", "overwrite": "bool（可选）"}},
    "pc_patch": {"desc": "对白名单写目录里的文本文件做精确替换（自动备份）", "args": {"path": "str", "old": "str", "new": "str", "count": "int（可选）"}},
    "pc_mkdir": {"desc": "在白名单写目录创建文件夹", "args": {"path": "str"}},
    "pc_apps": {"desc": "查看当前运行的应用/进程名", "args": {"limit": "int（可选）"}},
    "pc_screenshot": {"desc": "截取当前屏幕保存为 PNG（默认 outputs/agentpro）", "args": {"path": "str（可选）"}},
    "run_shell": {"desc": "运行 PowerShell（需在设置里开启，并传 confirm=true；高风险）", "args": {"command": "str", "timeout": "int（可选）", "confirm": "bool"}},
    "web_fetch": {"desc": "抓取公开 http/https 网页并返回纯文本（禁止本机/内网地址）", "args": {"url": "str", "max_chars": "int（可选）"}},
    "web_search": {"desc": "搜索公开网页，返回标题和 URL", "args": {"query": "str", "limit": "int（可选）"}},
    "read_docx": {"desc": "读取 Word .docx 内容", "args": {"path": "str", "max_chars": "int（可选）"}},
    "read_pptx": {"desc": "读取 PowerPoint .pptx 内容", "args": {"path": "str", "max_chars": "int（可选）"}},
    "read_xlsx": {"desc": "读取 Excel .xlsx 内容", "args": {"path": "str", "max_chars": "int（可选）"}},
    "read_pdf": {"desc": "读取 PDF 文字内容", "args": {"path": "str", "max_chars": "int（可选）"}},
    "memory_add": {"desc": "记住一条长期事实/偏好", "args": {"key": "str", "value": "str", "scope": "str（可选）", "tags": "str（可选）"}},
    "memory_search": {"desc": "检索长期记忆/历史", "args": {"query": "str", "max_chars": "int（可选）"}},
    "skill_list": {"desc": "列出已安装技能", "args": {}},
    "skill_read": {"desc": "读取指定技能的 SKILL.md", "args": {"name": "str"}},
}

TOOL_NAMES = tuple(TOOLS)
_ALIASES = {"list_files": "pc_list", "read_text": "pc_read", "write_text": "pc_write"}


def dispatch(name: str, args: dict | None = None) -> dict:
    if args is not None and not isinstance(args, dict):
        return _result(False, "参数必须是对象")
    a = dict(args or {})
    fn_name = _ALIASES.get(name, name)
    fn = globals().get(fn_name)
    if fn_name not in TOOL_NAMES and name not in _ALIASES:
        return _result(False, f"未知 Agent Pro 工具：{name}")
    try:
        fn = globals()[fn_name]
        if fn_name in ("pc_list", "pc_read", "pc_write", "pc_patch", "pc_mkdir", "pc_apps",
                       "pc_screenshot", "run_shell", "web_fetch", "web_search", "read_docx",
                       "read_pptx", "read_xlsx", "read_pdf", "memory_add", "memory_search",
                       "skill_read"):
            return fn(**a)
        return fn()
    except (PermissionError, ValueError, OSError, subprocess.SubprocessError) as exc:
        return _result(False, f"执行失败：{exc}")
    except Exception as exc:  # optional deps / parsing
        return _result(False, f"执行失败：{type(exc).__name__}: {exc}")
