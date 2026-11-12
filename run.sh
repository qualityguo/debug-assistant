#!/usr/bin/env bash
# 串口助手一键启动脚本
cd "$(dirname "$0")"
exec ../.venv/bin/python -m serial_assistant "$@"
