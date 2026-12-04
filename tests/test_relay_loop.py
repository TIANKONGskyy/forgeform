# -*- coding: utf-8 -*-
"""`tools/relay.py` 的容错（2026-12-04 现场：长轮询超时把 loop 打死）。

笔记本上的循环每轮长轮询 20 秒；服务端隧道抖动时 `urlopen` 抛 TimeoutError，
以前没被捕获 → 整个 loop exit 1，机器人"自己死了"。
"""
from __future__ import annotations

import pytest

from tools import relay


def test_inbox_swallows_timeout(monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(relay, "_request", boom)
    res = relay.inbox(7, wait=20)
    assert res["messages"] == [] and res["cursor"] == 7
    assert "没读到消息" in capsys.readouterr().out


def test_inbox_swallows_connection_error(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("connection reset")

    monkeypatch.setattr(relay, "_request", boom)
    assert relay.inbox(3, wait=5)["messages"] == []


def test_inbox_passes_messages_through(monkeypatch):
    monkeypatch.setattr(relay, "_request",
                        lambda path: {"messages": [{"id": 9, "kind": "release"}], "cursor": 9})
    res = relay.inbox(0, wait=1)
    assert res["cursor"] == 9 and res["messages"][0]["kind"] == "release"


def test_version_tuple_orders_correctly():
    assert relay._vtuple("3.47.2") > relay._vtuple("3.47.1")
    assert relay._vtuple("3.47.1") > relay._vtuple("3.9.9")
    assert relay._vtuple("") == (0,)
