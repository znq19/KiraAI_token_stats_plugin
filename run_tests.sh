#!/bin/sh
# 自检：背景图源 / R18 权限 / 方向自适应 / 首页组件 / 清理策略 / 价格目录
#
# 用法：KIRA_FW=/path/to/KiraAI sh run_tests.sh
set -e
cd "$(dirname "$0")"
if [ -z "$KIRA_FW" ] || [ ! -d "$KIRA_FW/core" ]; then
  echo "需要 KIRA_FW 指向 KiraAI 源码目录（例如 KIRA_FW=~/KiraAI）"
  exit 2
fi
[ -d data ] || mkdir -p data
fail=0
echo "── 背景与图源 ──"
python3 tests/test_bg_sources.py || fail=1
echo "── v1.6 新能力 ──"
python3 tests/test_v16_features.py || fail=1
[ "$fail" -eq 0 ] && echo "ALL PASSED" || echo "SOME FAILED"
exit $fail
