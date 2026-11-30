# -*- coding: utf-8 -*-
"""GUI IPC 客户端(MCP server 进程侧):连接调试助手 GUI 的控制套接字

GUI 运行时,AI 经此把操作路由到真实界面,实现人机共享一份屏幕;
GUI 未运行时抛 GuiUnavailable,调用方回落到无头模式。

多实例:GUI 每个实例按候选路径依次占用(主路径 / -2 / -3 …),
find_live_socket 按序探测,任一实例存活即可连上——关闭持有主路径的
实例后,MCP 仍能自动找到其余存活实例。
"""

import json
import os
import socket

SOCKET_PATH = os.environ.get("DEBUG_ASSISTANT_GUI_SOCK") or f"/tmp/dbg-assistant-gui-{os.getuid()}.sock"

_MAX_INSTANCES = 8  # 候选路径总数(主路径 + 7 个后缀),足够容纳日常多开


class GuiUnavailable(RuntimeError):
    """调试助手 GUI 未运行或无法通信"""


def socket_candidates() -> list[str]:
    """控制套接字候选路径:主路径 / -2 / -3 …

    环境变量 DEBUG_ASSISTANT_GUI_SOCK 显式指定时只返回该路径(不扩展)。
    """
    if os.environ.get("DEBUG_ASSISTANT_GUI_SOCK"):
        return [SOCKET_PATH]
    base = SOCKET_PATH[:-len(".sock")]
    return [SOCKET_PATH] + [f"{base}-{n}.sock" for n in range(2, _MAX_INSTANCES + 1)]


def find_live_socket(timeout: float = 0.3) -> str | None:
    """按候选顺序探测,返回首个可连的套接字路径;全部不可连返回 None"""
    for p in socket_candidates():
        if gui_alive(p, timeout):
            return p
    return None


def request(method: str, params: dict | None = None, timeout: float = 6.0,
            path: str | None = None) -> dict:
    """发一条 JSON 行请求并等响应;GUI 不在线/通信失败抛 GuiUnavailable,业务错误抛 ValueError

    不显式指定 path 时按候选顺序探测存活实例(多开时自动落到还活着的那个)。
    """
    p = path or find_live_socket()
    if p is None:
        raise GuiUnavailable(
            f"调试助手 GUI 未运行(候选套接字均不可连,主路径 {SOCKET_PATH})。"
            "MCP 会自动重拉 GUI,请稍候重试;也可调用 gui_restart 工具,或手动运行"
            " python -m debug_assistant(拉起日志见 DBGMCP_LOG_DIR 或 /tmp/dbg-mcp 下的 gui-autostart.log)")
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


def gui_alive(path: str | None = None, timeout: float = 1.0) -> bool:
    """GUI 控制套接字是否可连(即 GUI 是否在运行),供自动拉起判断用

    不显式指定 path 时按候选顺序探测:任一存活实例都算 GUI 在运行。
    """
    if path is None:
        return find_live_socket(timeout) is not None
    p = path
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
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
