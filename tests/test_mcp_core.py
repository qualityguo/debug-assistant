#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MCP 核心层测试(不经过 MCP 协议,直接调工具函数):
1. 纯 GUI 护栏:无头 kind 拒绝、非 gui: id 拒绝、无头模块已删除
2. board_info.json 解析与密码回退(transport_list 列板子供界面选择设备)

运行: ~/qt/.venv/bin/python tests/test_mcp_core.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEBUG_ASSISTANT_GUI_SOCK"] = os.path.join(
    tempfile.mkdtemp(prefix="dbgmcp-test-"), "no-gui.sock")  # 指向不存在的套接字,复现 GUI 未运行

from debug_assistant.mcp import board_info as BI
from debug_assistant.mcp import server as S

failures = []


def check(name, cond):
    print(("✅" if cond else "❌"), name)
    if not cond:
        failures.append(name)


def expect_tool_error(fn, needle, name):
    try:
        fn()
        check(name, False)
    except Exception as e:  # noqa: BLE001
        check(name, needle in str(e))


# ---------- 1. 纯 GUI 护栏 ----------
expect_tool_error(lambda: S.transport_open(kind="serial", device="/dev/ttyUSB0"),
                  "纯 GUI 模式", "无头 serial kind 被拒绝")
expect_tool_error(lambda: S.transport_open(kind="tcp-client"),
                  "纯 GUI 模式", "无头 tcp-client kind 被拒绝")
expect_tool_error(lambda: S.send(conn_id="s1", text="x"),
                  "纯 GUI 模式", "非 gui: id 被拒绝(send)")
expect_tool_error(lambda: S.recv(conn_id="c1"),
                  "纯 GUI 模式", "非 gui: id 被拒绝(recv)")
expect_tool_error(lambda: S.screen(conn_id="u1"),
                  "纯 GUI 模式", "非 gui: id 被拒绝(screen)")
expect_tool_error(lambda: S.transport_close(conn_id="s1"),
                  "纯 GUI 模式", "非 gui: id 被拒绝(close)")
check("无头入口已移除(ssh_exec/REG)", not hasattr(S, "ssh_exec") and not hasattr(S, "REG"))
mcp_dir = os.path.dirname(S.__file__)
check("session/transports 无头模块已删除",
      not os.path.exists(os.path.join(mcp_dir, "session.py"))
      and not os.path.exists(os.path.join(mcp_dir, "transports.py")))

# ---------- 2. board_info ----------
tmp = tempfile.mkdtemp()
sub = os.path.join(tmp, "a", "b")  # 子目录也要能向上找到
os.makedirs(sub, exist_ok=True)
bpath = os.path.join(tmp, "board_info.json")
with open(bpath, "w", encoding="utf-8") as f:
    json.dump({
        "boards": [{
            "name": "peer",
            "serial": [{"device": "/dev/ttyUSB9", "baud": 9600}],
            "ssh": [{"name": "eth0", "host": "192.168.1.50", "port": 2222, "user": "ol"}],
        }],
    }, f, ensure_ascii=False)
check("向上查找 board_info", BI.find_board_file(sub) == bpath)
# 密码回退文件
pass_dir = os.path.join(os.path.expanduser("~"), ".config/scon/pass")
os.makedirs(pass_dir, exist_ok=True)
pass_file = os.path.join(pass_dir, "peer")
with open(pass_file, "w") as f:
    f.write("secret123\n")
p = BI.resolve(board="peer", iface="eth0", kind="ssh", start=sub)
check("ssh 解析 host/port/user", (p["host"], p["port"], p["user"]) == ("192.168.1.50", 2222, "ol"))
check("回退密码文件生效", p["password"] == "secret123")
p = BI.resolve(board="peer", kind="serial", start=sub)
check("serial 解析 device/baud", (p["device"], p["baud"]) == ("/dev/ttyUSB9", 9600))
try:
    BI.resolve(board="nope", kind="ssh", start=sub)
    check("未知板名应报错", False)
except BI.BoardInfoError:
    check("未知板名应报错", True)
os.remove(pass_file)  # 清理回退密码

# transport_list 在无 GUI 时也能列出板子与串口(供选择界面要打开的设备)
old_cwd = os.getcwd()
os.chdir(sub)
try:
    lst = S.transport_list()
    check("transport_list 列出板子", any(b["name"] == "peer" for b in lst["boards"]))
    b0 = next(b for b in lst["boards"] if b["name"] == "peer")
    check("板子带串口与 SSH 摘要",
          b0["serial"] == ["/dev/ttyUSB9"] and b0["ssh"] == ["ol@192.168.1.50:2222"])
    check("无 GUI 时 gui_pages 为空", lst["gui_pages"] == [])
finally:
    os.chdir(old_cwd)

print()
if failures:
    print(f"共 {len(failures)} 项失败: {failures}")
    sys.exit(1)
print("全部通过 ✅")
