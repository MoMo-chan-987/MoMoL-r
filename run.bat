@echo off
cd /d "%~dp0"
title MoMoLauncher Web
uv run python main.py serve --open-browser
pause
