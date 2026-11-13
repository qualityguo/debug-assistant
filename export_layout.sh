#!/usr/bin/env bash
# 一键导出布局透视:运行 layout_dump 生成 check/layout.json,并尝试打开查看器
# 用法: ./export_layout.sh
set -e
cd "$(dirname "$0")"

PY="${PYTHON:-../.venv/bin/python}"
[ -x "$PY" ] || PY="$(command -v python3)"

mkdir -p check
echo "导出全部界面状态 -> check/layout.json ..."
"$PY" tools/layout_dump.py . -o check/layout.json --offscreen

echo "完成: check/layout.json"
# 有桌面环境时自动打开查看器;无则提示手动打开
if command -v xdg-open >/dev/null 2>&1 && [ -n "$DISPLAY" ]; then
    xdg-open tools/layout_view.html >/dev/null 2>&1 || true
    echo "已在浏览器打开 tools/layout_view.html,请载入 check/layout.json"
else
    echo "浏览器打开 tools/layout_view.html 后载入 check/layout.json 查看"
fi
