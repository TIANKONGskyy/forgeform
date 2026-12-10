# -*- coding: utf-8 -*-
"""一条命令把铸想装到"能出图、能建模"——自动挑方案，不问问题。

为什么要有这个
--------------
以前"装齐"要人按顺序跑四件事，还得自己判断该装哪套：
    tools/doctor.py --fix
    tools/bootstrap_models.py --only direct | image | core
    ollama pull <模型>
    改 config.json
而且每套只覆盖一种硬件：`direct` 装的是 hy3dgen 2mini（不含出图），
`image` 装的是 ComfyUI 的 Z-Image（6 GB 卡跑不动）。
6 GB 笔记本照文档做完仍然没有能用的出图路径 —— 现场日志里
`[bootstrap] ❌ ComfyUI: 启动异常 [WinError 267]` + 出图 connection refused
就是这么来的。

这里把 `backend/studio.py` 那套**已经带断点续传、镜像回退、装完验证**的
安装流程搬到命令行，并且：
  1. 自动探测硬件 → 自动选一个**适配这台机器**的方案（6 GB 走 direct：SD1.5 + 2mini，不装 ComfyUI）；
  2. 自动选对话模型（按显存/内存，不用人去挑 QUANT）；
  3. 上次装到一半有 `runtime/install-session.json` → 自动续装，不从头下 14 GB；
  4. 全部成功才写 config.json（失败不留半套配置）；
  5. 装完跑一次部署体检，把"还差什么"直接打出来。

用法
----
    python tools/auto_setup.py                 # 全自动
    python tools/auto_setup.py --dry-run       # 只看计划，不下载
    python tools/auto_setup.py --plan starter  # 指定方案
    python tools/auto_setup.py --llm qwen3.5:2b-q4_K_M
    python tools/auto_setup.py --restart       # 丢掉上次的续装记录，重新开始
    python tools/auto_setup.py --verify        # 装完再真出一张图（慢，默认不做）

退出码：0 = 装好可用；2 = 失败/暂停（可再跑一次续）；3 = 这台机器没有可装方案。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.fetch_xingshu import ensure_engine, ensure_model, write_config, verify

EXIT_OK, EXIT_NEEDS_ACTION, EXIT_NO_PLAN = 0, 2, 3


def say(msg: str = "") -> None:
    print(msg, flush=True)


def _gb(value) -> str:
    try:
        return f"{float(value):.1f} GB"
    except (TypeError, ValueError):
        return "-"


# ── 方案选择 ────────────────────────────────────────────────────────
def describe_hardware(snap: dict) -> str:
    hw = snap.get("hardware") or {}
    bits = [
        f"显卡 {hw.get('gpu_name') or '未识别'}",
        f"显存 {hw.get('vram_gb', 0):.1f} GB",
        f"内存 {hw.get('ram_gb', 0):.1f} GB",
        f"磁盘 {hw.get('disk_free_gb', 0):.1f} GB 可用",
    ]
    return " · ".join(bits)


def choose_plan(studio, requested: str = "") -> tuple[str, str]:
    """返回 (方案 key, 说明)。挑不到返回 ("", 原因)。

    ★ 规则与 Studio 界面一致：默认方案（pick_default）优先；它不可用再挑
      第一个 fits 的。这样命令行装的和界面里点"安装"装的是同一套，
      不会出现"界面说能用、命令行装出另一套"。
    """
    snap = studio.snapshot or {}
    plans = studio.plans or {}
    if requested:
        hit = plans.get(requested)
        if hit is None:
            return "", f"没有这个方案：{requested}（可选：{', '.join(sorted(plans))}）"
        if not hit.fits:
            return "", f"方案 {requested} 不适合这台机器：{hit.reason}"
        return requested, hit.desc
    default = (snap.get("default") or "").strip()
    if default and default in plans and plans[default].fits:
        return default, plans[default].desc
    for key, plan in plans.items():
        if plan.fits:
            return key, plan.desc
    reasons = "；".join(f"{k}: {p.reason}" for k, p in plans.items() if p.reason)
    return "", ("这台机器没有能装齐的方案（通常是没有 NVIDIA 显卡或磁盘不够）"
                + (f"：{reasons}" if reasons else ""))


def planned_llm(studio, key: str) -> str:
    """方案自己带的对话模型（`recommend` 已按这台机器的显存/内存算过）。"""
    plan = studio.plans[key]
    return next((getattr(d, "repo", "") for d in plan.downloads
                 if getattr(d, "kind", "") == "llm"), "")


def choose_llm(studio, key: str, snap: dict, requested: str = "") -> str:
    """只有用户显式指定时才覆盖方案自带的对话模型。

    ★ 不自己按 "最大能装" 挑：`recommend` 给每个方案算的 LLM 已经考虑了
      "显存要和 ComfyUI/建模轮换"（见 recommend.py 里 `vram_cap` 的注释）。
      按整机显存挑会在 32 GB 卡上选 27B（16 GB），装完反而跑不动 —— 实测踩过。
    """
    from backend.backends.recommend import list_llm_choices
    if not requested:
        return ""
    hw = snap.get("hardware") or {}
    choices = list_llm_choices(hw.get("vram_gb", 0), hw.get("ram_gb", 0))
    hit = next((c for c in choices if c["model"] == requested), None)
    if hit and hit.get("fits"):
        say(f"  对话模型改为指定值：{requested}")
        return requested
    say(f"  ! 指定的对话模型 {requested} 不适合这台机器（显存/内存不够），按方案推荐走")
    return ""


def print_plan(studio, key: str, llm: str, resume: bool) -> float:
    """把"会下什么、多大、放哪"打出来，返回预计下载 GB。"""
    plan = studio.plans[key]
    total = sum(float(d.size_gb or 0) for d in plan.downloads)
    say(f"方案：{key} — {plan.name}")
    say(f"  {plan.desc}")
    if plan.downloads:
        say(f"  要下载 {len(plan.downloads)} 项，约 {_gb(total)}：")
        for d in plan.downloads:
            label = getattr(d, "plugin_id", "") or getattr(d, "repo", "") or "?"
            where = getattr(d, "dest", "") or getattr(d, "note", "") or ""
            say(f"    · {label:<30}{_gb(d.size_gb):>9}  → {where}")
    else:
        say("  不用下载（复用现有环境）")
    if llm:
        say(f"  对话模型：{llm}")
    say(f"  模式：{plan.backend_mode}" + ("（续装上次未完成的下载）" if resume else ""))
    return total


# ── 执行 ────────────────────────────────────────────────────────────
def already_ready() -> tuple[bool, dict]:
    """出图 + 建模都已经能用？—— 已经装好的机器不该被"自动装齐"再下一遍。

    ★ 为什么必须有这道闸：`plan` 是按"有没有可复用的 ComfyUI"算的。一台
      本来跑得好、只是 ComfyUI 没开（或节点版本不同）的机器会落到 `standard`，
      自动装齐就会再下 27 GB 并把 config 改成另一套模型 —— 属于帮倒忙。
    """
    try:
        from backend import setup_hint
        st = setup_hint.status()
        return bool(st.get("mesh") and st.get("image")), st
    except Exception:
        return False, {}


def make_studio():
    """单独的工厂：测试要替换它，不要在生产代码里 import 两次。"""
    from backend.studio import Studio
    return Studio(ROOT)


def _ensure_config() -> None:
    from backend import env
    env.ensure_dirs()
    env.ensure_config()


def _run_doctor() -> int:
    import subprocess
    say("\n[复检] tools/doctor.py")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONPATH="")
    try:
        return subprocess.run([sys.executable, str(ROOT / "tools" / "doctor.py")],
                              cwd=str(ROOT), env=env).returncode
    except Exception as exc:                      # 体检失败不该让"装好了"变成失败
        say(f"  体检没跑起来（{type(exc).__name__}），不影响本次安装结果")
        return 0


def _verify_image() -> bool:
    """真出一张 512 图，证明"装完能用"不是猜的（约 1–3 分钟）。"""
    say("\n[验证] 用装好的模型真出一张 512×512 图 …")
    try:
        from backend.pipeline import Pipeline
        pipe = Pipeline(str(ROOT / "config.json"))
        cfg = pipe.config
        model = (((cfg.get("stages") or {}).get("image") or {}).get("default_model") or "")
        res = pipe.generate_images("a single red mug on a white background, product photo",
                                  count=1, quality_name="快速", resolution="512×512",
                                  model_key=model, skip_cache=True)
        hit = [r for r in res if r.success and r.output_path and Path(r.output_path).is_file()]
        if hit:
            say(f"  出图成功：{hit[0].output_path}（{Path(hit[0].output_path).stat().st_size//1024} KB）")
            return True
        err = (res[0].error if res else "") or "没有返回图"
        say(f"  出图失败：{err}")
        return False
    except Exception as exc:
        say(f"  出图验证没跑完（{type(exc).__name__}: {exc}）")
        return False


def run_install(studio, key: str, llm: str, resume: bool, dry: bool,
                verify: bool) -> int:
    if not dry:
        _ensure_config()
    if resume and not dry:
        say("\n[续装] 发现上次未完成的安装，从断点继续：")
        studio.resume_install()
    elif not dry:
        say("\n[安装] 开始；可以随时 Ctrl+C 暂停，下次再跑本命令会接着装。")
        studio.install(key, llm)
    else:
        return EXIT_OK

    seen = 0
    last_pct = -1.0
    started_at = time.time()
    last_beat = time.time()
    try:
        while True:
            st = studio.status()
            job = st.get("job") or {}
            logs = job.get("logs") or []
            for line in logs[seen:]:
                say("  " + str(line))
            seen = len(logs)
            pct = float(job.get("percent") or 0.0)
            if pct >= last_pct + 5:
                last_pct = pct
                if pct > 0:
                    say(f"  … 下载进度 {pct:.0f}%")
            # 心跳：pip 下载、SD 管线加载、模型校验这些阶段是**静默**的（进度条用 \r，
            # 抓不到）。现场就有人因此以为卡死、发了误报。这里每 20 秒说一句还在动。
            if time.time() - last_beat >= 20:
                last_beat = time.time()
                mins = int((time.time() - started_at) // 60)
                label = job.get("label") or "进行中"
                say(f"  … 仍在进行（已 {mins} 分）：{label}")
            status = job.get("status")
            if status in ("done", "failed", "paused", "cancelled", "idle"):
                if status == "idle":
                    time.sleep(0.5)
                    if (studio.status().get("job") or {}).get("status") == "idle":
                        say("  安装任务没有启动起来，请重试一次")
                        return EXIT_NEEDS_ACTION
                    continue
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        say("\n[暂停] 正在暂停；已下好的部分会保留，下次运行本命令继续。")
        try:
            studio.pause()
        except Exception:
            studio.cancel()
        return EXIT_NEEDS_ACTION

    st = studio.status()
    job = st.get("job") or {}
    status = job.get("status")
    for line in (job.get("logs") or [])[seen:]:
        say("  " + str(line))

    if status == "done" and st.get("install_session") is None:
        say("\n✅ 装好了。")
        _run_doctor()
        ok = True
        if verify:
            ok = _verify_image()
        say("\n启动：双击「启动.bat」，或在仓库目录跑  python app.py")
        say("      （Studio 安装界面：python tools/studio.py）")
        return EXIT_OK if ok else EXIT_NEEDS_ACTION

    tail = (job.get("logs") or [])[-6:]
    say(f"\n❌ 这次没装完（{status}）。")
    if tail:
        say("  最后几行：")
        for line in tail:
            say("    " + str(line))
    say("  → 直接再跑一次本命令即可续装：python tools/auto_setup.py")
    return EXIT_NEEDS_ACTION


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="自动装齐铸想（选方案 → 依赖 → Ollama → 模型 → 配置）")
    ap.add_argument("--plan", default="", help="指定方案 key（默认按硬件自动选）")
    ap.add_argument("--llm", default="", help="指定对话模型（默认按显存/内存自动选）")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不下载、不改配置")
    ap.add_argument("--restart", action="store_true", help="丢掉上次的续装记录，从头装")
    ap.add_argument("--verify", action="store_true", help="装完再真出一张图验证")
    ap.add_argument("--force", action="store_true",
                    help="即使已经能出图/建模也重新装（默认跳过，避免重复下载）")
    ap.add_argument("--model-root", default="", help="模型存放目录（默认 <仓库>/models）")
    ns = ap.parse_args(argv)

    say("铸想 ForgeForm · 自动装齐\n")
    if not ns.force:
        ready, hint = already_ready()
        if ready:
            say("这台机器上出图和建模都已经能用了，不需要再装。")
            say("  想强制重装（换模型/修环境）加 --force；只看方案用 --dry-run。")
            return EXIT_OK
    studio = make_studio()
    say("[1/3] 探测硬件与已装资产（约 10–60 秒）")
    studio.scan(ns.model_root)

    snap = studio.snapshot or {}
    say("  " + describe_hardware(snap))

    # ── 默认对话后端：星枢，不装 Ollama ──────────────────────────
    # 只有机器上完全没有聊天端点时才装；已有 8090/11434/云端就不重复下载。
    _chat_ready = any(
        f.get("alive") and "text" in f.get("caps", []) and f.get("models")
        for f in (snap.get("frameworks") or [])
    )
    if (not _chat_ready) and not ns.llm:
        if ns.dry_run:
            say("\n  [dry-run] 对话后端：星枢（llama.cpp + 2B GGUF，不装 Ollama）")
        else:
            say("\n[1.5/3] 安装星枢（llama.cpp 引擎 + 2B GGUF，不装 Ollama）")
            ensure_engine()
            ensure_model()
            write_config()
            verify()
            studio.scan(ns.model_root)
            snap = studio.snapshot or {}
            say("  " + describe_hardware(snap))

    say("\n[2/3] 选方案")
    key, why = choose_plan(studio, ns.plan)
    if not key:
        say("  ✗ " + why)
        say("  → 至少需要一块能用的 NVIDIA 显卡和 ~20 GB 磁盘；"
            "纯 CPU 机器只能看界面（见 docs/WINDOWS-NVIDIA-6GB.md）")
        return EXIT_NO_PLAN
    llm = choose_llm(studio, key, snap, ns.llm)
    shown_llm = llm or planned_llm(studio, key)

    session = (studio.status() or {}).get("install_session") or {}
    resume = bool(session.get("key")) and not ns.restart
    if ns.restart and session:
        try:
            (ROOT / "runtime" / "install-session.json").unlink(missing_ok=True)
        except OSError:
            pass
        say("  （已丢弃上次的续装记录）")

    total = print_plan(studio, key, shown_llm, resume)
    free = float((snap.get("hardware") or {}).get("disk_free_gb") or 0)
    if free and total and free < total * 1.15 + 5:
        say(f"  ! 磁盘余量偏紧：要下 {_gb(total)}，只剩 {_gb(free)}；"
            "装不下时下载会在中途失败（会保留断点）")
    if ns.dry_run:
        say("\n（--dry-run：没有下载、没有改配置）")
        return EXIT_OK

    say("\n[3/3] 安装（依赖 + Ollama 运行时 + 对话模型 + 出图/建模权重）")
    return run_install(studio, key, llm, resume, ns.dry_run, ns.verify)


if __name__ == "__main__":
    sys.exit(main())
