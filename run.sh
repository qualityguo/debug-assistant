#!/usr/bin/env bash
# 调试助手一键启动脚本
cd "$(dirname "$0")"
exec ../.venv/bin/python -m debug_assistant "$@"
