@echo off
chcp 65001 >nul
REM 年度歌单视频 · 本地版：双击运行
cd /d "%~dp0"
where py >nul 2>nul && (py -3 server.py & goto :end)
where python >nul 2>nul && (python server.py & goto :end)
echo 没有找到 Python 3。请从 https://www.python.org/downloads/ 下载安装（安装时勾选 Add Python to PATH），然后再双击一次。
start https://www.python.org/downloads/
:end
pause
