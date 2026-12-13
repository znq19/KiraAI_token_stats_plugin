#!/bin/sh
# 自检（背景图源 / R18 权限 / 渲染路径 / 页面前端契约）
#
# 用法：
#   KIRA_FW=/path/to/KiraAI sh run_tests.sh
#
# 插件依赖 core（插件基类/配置字段），没有框架源码无法导入，因此必须给 KIRA_FW。
set -e
cd "$(dirname "$0")"
if [ -z "$KIRA_FW" ] || [ ! -d "$KIRA_FW/core" ]; then
  echo "需要 KIRA_FW 指向 KiraAI 源码目录（例如 KIRA_FW=~/KiraAI）"
  exit 2
fi
exec python3 tests/test_bg_sources.py
