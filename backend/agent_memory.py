# -*- coding: utf-8 -*-
"""Agent 的长期记忆/技能索引：放 SQLite，不占显存。

模型本体和 KV 留在 GPU；事实、历史、技能说明按需检索后拼进 prompt。
"""
from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "runtime" / "agent-memory.sqlite"


def _db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS facts(
      id INTEGER PRIMARY KEY, scope TEXT, key TEXT, value TEXT, tags TEXT, updated REAL);
    CREATE TABLE IF NOT EXISTS turns(
      id INTEGER PRIMARY KEY, project TEXT, role TEXT, content TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS skills(
      name TEXT PRIMARY KEY, description TEXT, body TEXT, path TEXT);
    """)
    return conn


def remember(key: str, value: str, scope: str = "global", tags: str = "") -> None:
    now = time.time()
    with _db() as c:
        c.execute("INSERT INTO facts(scope,key,value,tags,updated) VALUES(?,?,?,?,?)",
                  (scope, key, value, tags, now))


def record_turn(project: str, role: str, content: str) -> None:
    if not content:
        return
    with _db() as c:
        c.execute("INSERT INTO turns(project,role,content,ts) VALUES(?,?,?,?)",
                  (project or "", role, content[:4000], time.time()))


def _terms(query: str) -> list[str]:
    q = str(query or "").strip()
    terms = [q] if q else []
    terms += [t for t in re.split(r"[\s,，。；;:：/\\]+", q) if len(t) >= 2]
    return list(dict.fromkeys(terms))[:8]


def index_skills(root: Path | None = None) -> int:
    """把 SKILL.md 的 name/description 收进 SQLite；不加载进显存。"""
    roots = [root] if root else [Path.home() / ".dsh" / "skills",
                                 ROOT / "skills"]
    n = 0
    with _db() as c:
        for base in roots:
            if not base.is_dir():
                continue
            for p in base.glob("*/SKILL.md"):
                try:
                    text = p.read_text(encoding="utf-8", errors="replace")[:12000]
                except OSError:
                    continue
                name = p.parent.name
                desc = ""
                m = re.search(r"^---\s*(.*?)\s*---", text, re.S)
                if m:
                    fm = m.group(1)
                    nm = re.search(r"^name:\s*(.+)$", fm, re.M)
                    dm = re.search(r"^description:\s*(.+)$", fm, re.M)
                    if nm:
                        name = nm.group(1).strip().strip('"\'')
                    if dm:
                        desc = dm.group(1).strip().strip('"\'')
                if not desc:
                    desc = next((ln.strip() for ln in text.splitlines()
                                 if ln.strip() and not ln.startswith("#")), "")
                c.execute("INSERT OR REPLACE INTO skills(name,description,body,path) VALUES(?,?,?,?)",
                          (name, desc[:500], text[:4000], str(p)))
                n += 1
    return n


def context_block(query: str, project: str = "", max_chars: int = 3200) -> str:
    """按关键词取事实/技能，再补最近历史；总长受控。"""
    parts: list[str] = []
    terms = _terms(query)
    try:
        with _db() as c:
            empty = not c.execute("SELECT 1 FROM skills LIMIT 1").fetchone()
        if empty:
            index_skills()
    except Exception:
        pass
    seen = set()
    with _db() as c:
        for t in terms[:4]:
            rows = c.execute(
                "SELECT key,value FROM facts WHERE value LIKE ? OR key LIKE ? "
                "ORDER BY updated DESC LIMIT 3", (f"%{t}%", f"%{t}%")).fetchall()
            for k, v in rows:
                if (k, v) in seen:
                    continue
                seen.add((k, v))
                parts.append(f"事实[{k}]：{v[:300]}")
        # 用户问"我之前喜欢什么"时，问题里不会出现事实关键词；补最近事实。
        for k, v in c.execute(
                "SELECT key,value FROM facts ORDER BY updated DESC LIMIT 5").fetchall():
            if (k, v) in seen:
                continue
            seen.add((k, v))
            parts.append(f"事实[{k}]：{v[:300]}")
        for t in terms[:4]:
            rows = c.execute(
                "SELECT name,description FROM skills WHERE name LIKE ? OR description LIKE ? "
                "LIMIT 3", (f"%{t}%", f"%{t}%")).fetchall()
            for name, desc in rows:
                parts.append(f"技能[{name}]：{desc[:240]}")
        rows = c.execute(
            "SELECT role,content FROM turns WHERE project=? ORDER BY id DESC LIMIT 8",
            (project or "",)).fetchall()
    for role, content in reversed(rows):
        parts.append(f"{'用户' if role == 'user' else '助手'}：{str(content)[:220]}")
    text = "\n".join(parts)
    return text[:max_chars]
