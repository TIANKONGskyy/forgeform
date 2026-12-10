@echo off
chcp 65001 >nul
rem 星枢（XingShu）· 铸想本地对话服务 —— 内核 llama.cpp（代码代号 ff-llm）2026-12-10
rem 平时不需要手动开：config.agent.provider=openai 时铸想会自己拉起。
rem 手动开的用处：看实时日志、改端口/空闲时间、或排查"为什么没说话"。
title 星枢 XingShu · 铸想本地对话服务（:8090）
set "ROOT=%~dp0"
cd /d "%ROOT%"
set "PY=%ROOT%.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
echo.
echo   星枢 XingShu - 本地对话服务
echo   引擎：llama.cpp（GPU 优先，自动挑独显）
echo   地址：http://127.0.0.1:8090/v1   指标：/metrics   装载：/load /unload
echo   模型仓库：models\llm\*.gguf（丢一个 gguf 进去就等于装了一个模型）
echo.
"%PY%" "%ROOT%tools\ff_llm.py" %*
pause
