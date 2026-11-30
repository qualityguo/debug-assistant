# -*- coding: utf-8 -*-
"""GUI IPC 客户端(MCP server 进程侧):连接调试助手 GUI 的控制套接字

GUI 运行时,AI 经此把操作路由到真实界面,实现人机共享一份屏幕;
GUI 未运行时抛 GuiUnavailable,调用方回落到无头模式。
"""

import json
import os
import socket

SOCKET_PATH = os.environ.get("DEBUG_ASSISTANT_GUI_SOCK") or f"/tmp/dbg-assistant-gui-{os.getuid()}.sock"


class GuiUnavailable(RuntimeError):
    """调试助手 GUI 未运行或无法通信"""


def request(method: str, params: dict | None = None, timeout: float = 6.0,
            path: str | None = None) -> dict:
    """发一条 JSON 行请求并等响应;GUI 不在线/通信失败抛 GuiUnavailable,业务错误抛 ValueError"""
    p = path or SOCKET_PATH
    if not os.path.exists(p):
        raise GuiUnavailable(f"调试助手 GUI 未运行(未发现控制套接字 {p})")
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(p)
    except OSError as e:
        raise GuiUnavailable(f"GUI 控制套接字连接失败: {e}") from e
    try:
        s.sendall(json.dumps({"id": 1, "method": method, "params": params or {}}).encode() + b"\n")
        buf = b""
        while b"\n" not in buf:
            data = s.recv(65536)
            if not data:
                break
            buf += data
    except (OSError, socket.timeout) as e:
        raise GuiUnavailable(f"GUI 通信失败: {e}") from e
    finally:
        s.close()
    if not buf.strip():
        raise GuiUnavailable("GUI 连接中断,无响应")
    resp = json.loads(buf.split(b"\n", 1)[0])
    if not resp.get("ok"):
        raise ValueError(resp.get("error", "GUI 返回未知错误"))
    return resp["result"]


def gui_alive(path: str | None = None) -> bool:
    """GUI 控制套接字是否可连(即 GUI 是否在运行),供自动拉起判断用"""
    p = path or SOCKET_PATH
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(1.0)
        s.connect(p)
        s.close()
        return True
    except OSError:
        return False


def gui_pages() -> list[dict]:
    """枚举 GUI 当前页面;GUI 未运行返回空列表"""
    try:
        return request("pages", timeout=3.0).get("pages", [])
    except GuiUnavailable:
        return []
