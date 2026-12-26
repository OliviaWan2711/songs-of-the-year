#!/bin/bash
# 年度歌单视频 · 本地版：双击运行（第一次如果提示"无法验证开发者"，请右键 → 打开）
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "没有找到 Python 3。macOS 可能会弹窗提示安装"命令行开发者工具"，安装后再双击一次。"
  echo "也可以从 https://www.python.org/downloads/ 下载安装。"
  read -n 1 -s -r -p "按任意键关闭…"
  exit 1
fi
python3 server.py
