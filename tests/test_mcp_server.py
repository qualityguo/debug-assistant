#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MCP 协议层端到端测试:内存 Client 直连 MCPServer,验证工具注册、schema 与纯 GUI 路由护栏

GUI 相关页面的真实收发在 test_gui_ipc.py(需 offscreen Qt);本测试把控制套接字指向
不存在的路径,专验「GUI 未运行」与「无头操作被拒绝」两条护栏。

运行: ~/qt/.venv/bin/python tests/test_mcp_server.py
"""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEBUG_ASSISTANT_GUI_SOCK"] = os.path.join(
    tempfile.mkdtemp(prefix="dbgmcp-e2e-"), "no-gui.sock")  # 指向不存在的套接字,复现 GUI 未运行

from mcp import Client

from debug_assistant.mcp.server import mcp

failures = []


def check(name, cond):
    print(("✅" if cond else "❌"), name)
    if not cond:
        failures.append(name)


def text_of(result) -> dict:
    """工具结果:取 text content 解析 JSON"""
    return json.loads(result.content[0].text)


async def main():
    async with Client(mcp) as c:
        # 工具注册:13 个纯 GUI 工具,ssh_exec 等无头工具已移除
        tools = {t.name: t for t in (await c.list_tools()).tools}
        expected = {"transport_list", "transport_open", "transport_close", "transport_status",
                    "send", "recv", "wait_for", "send_and_wait", "screen", "log_export",
                    "gui_new_page", "gui_close_page", "gui_restart"}
        check(f"注册 {len(tools)} 个纯 GUI 工具齐全", set(tools) == expected)
        check("ssh_exec 无头工具已移除", "ssh_exec" not in tools)
        check("send 有 hex 参数", "hex" in tools["send"].input_schema.get("properties", {}))
        check("recv 有 clean 参数", "clean" in tools["recv"].input_schema.get("properties", {}))
        schema = tools["transport_open"].input_schema.get("properties", {})
        check("transport_open 支持 gui/ssh 参数",
              set(schema) == {"kind", "page", "device", "conn_type", "host", "port", "user", "password"})
        check("send 不再有 peer 参数", "peer" not in tools["send"].input_schema.get("properties", {}))
        check("screen 不再有 resize 参数", "resize" not in tools["screen"].input_schema.get("properties", {}))

        # transport_list 结构(GUI 未运行:gui_pages 为空,仍列出串口/板子)
        r = text_of(await c.call_tool("transport_list", {}))
        check("transport_list 返回 gui_pages/串口/板子",
              "gui_pages" in r and "serial_ports" in r and "boards" in r)
        check("GUI 未运行时 gui_pages 为空", r["gui_pages"] == [])
        check("GUI 未运行时 gui_note 给出提示", "未运行" in r.get("gui_note", ""))

        # 纯 GUI 护栏:非 gui: 的 conn_id 一律拒绝
        for tool, args in [
            ("send", {"conn_id": "s1", "text": "x"}),
            ("recv", {"conn_id": "c1"}),
            ("wait_for", {"conn_id": "h1", "pattern": "x", "timeout": 0.2}),
            ("screen", {"conn_id": "u1"}),
            ("log_export", {"conn_id": "s1", "path": "/tmp/x.log"}),
            ("transport_status", {"conn_id": "s1"}),
            ("transport_close", {"conn_id": "s1"}),
            ("gui_close_page", {"page": "s1"}),
        ]:
            r = await c.call_tool(tool, args)
            check(f"{tool} 拒绝非 gui: id", r.is_error and "纯 GUI 模式" in r.content[0].text)

        # 无头 kind 全部拒绝
        for kind, args in [
            ("serial", {"device": "/dev/ttyUSB0"}),
            ("ssh", {"host": "1.2.3.4"}),
            ("tcp-client", {"host": "127.0.0.1", "port": 1}),
            ("tcp-server", {"port": 9000}),
            ("udp", {"port": 9000}),
        ]:
            r = await c.call_tool("transport_open", {"kind": kind, **args})
            check(f"无头 {kind} 被拒绝", r.is_error and "纯 GUI 模式" in r.content[0].text)

        # 参数约束与 GUI 未运行路径
        r = await c.call_tool("transport_open", {})
        check("缺 page 报错且带消息", r.is_error and "page" in r.content[0].text)
        r = await c.call_tool("send", {"conn_id": "gui:0", "text": "x"})
        check("GUI 未运行时报错且带消息", r.is_error and "GUI 未运行" in r.content[0].text)

    # 模块层也不存在无头入口
    import debug_assistant.mcp.server as S
    check("模块层无 ssh_exec/REG", not hasattr(S, "ssh_exec") and not hasattr(S, "REG"))


asyncio.run(main())
print()
if failures:
    print(f"共 {len(failures)} 项失败: {failures}")
    sys.exit(1)
print("全部通过 ✅")
