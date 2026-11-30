#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GUI IPC(人机共享屏幕)测试:
1. GuiIpcServer 在 offscreen GUI 上服务:pages/send/recv/screen
2. AI 发送走界面原路径(发送框可见、TX 日志可见),tap 只收 RX
3. MCP 层 gui: 路由(send/recv/wait_for/screen/send_and_wait/transport_status/log_export/close,无头 kind 拒绝)
4. GUI 未运行时 gui_pages 为空

注意:主线程必须持续 processEvents 泵事件,所有客户端断言在子线程执行。
运行: ~/qt/.venv/bin/python tests/test_gui_ipc.py
"""
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
_sock = os.path.join(tempfile.mkdtemp(prefix="dbgipc-"), "gui.sock")
os.environ["DEBUG_ASSISTANT_GUI_SOCK"] = _sock

import pty
from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QApplication

from debug_assistant.ipc import GuiIpcServer
from debug_assistant.send_receive import SendReceivePage
from debug_assistant.terminal import TerminalPage
from debug_assistant.mcp import server as S

app = QApplication([])
MAIN_THREAD = QThread.currentThread()  # 固定捕获主线程,供 FakeWindow.thread() 使用
failures = []


def check(name, cond):
    print(("✅" if cond else "❌"), name)
    if not cond:
        failures.append(name)


# ---------- GUI:两页,各自独立 pty(避免读端竞争) ----------
def make_pty():
    m, s = pty.openpty()
    os.set_blocking(m, False)
    return m, os.ttyname(s)


master_sr, slave_sr = make_pty()
master_term, slave_term = make_pty()
print("收发页伪终端:", slave_sr, "· 终端页伪终端:", slave_term)

sr = SendReceivePage()
idx = sr.port_combo.count()
sr.port_combo.addItem(slave_sr, slave_sr)
sr.port_combo.setCurrentIndex(idx)
sr.open_port()

term = TerminalPage()
idx = term.port_combo.count()
term.port_combo.addItem(slave_term, slave_term)
term.port_combo.setCurrentIndex(idx)
term.open_port()


class FakeWindow:
    """ipc_entries()/thread() 契约的最小实现(thread 固定主线程,同真实 MainWindow);
    add_page 支持远程新建标签(new_page 方法)"""

    def __init__(self):
        self._entries = [(sr, "收发 1"), (term, "终端 1")]

    def ipc_entries(self):
        return list(self._entries)

    def add_page(self, plugin):
        page = plugin.create()
        page.plugin_key = plugin.key
        self._entries.append((page, f"{plugin.title} {len(self._entries) + 1}"))
        return page

    def close_tab(self, index, confirm=True):
        """与 MainWindow.close_tab 契约一致:移除条目并收尾页面(confirm 参数供 IPC 透传)"""
        page, _title = self._entries.pop(index)
        if hasattr(page, "shutdown"):
            page.shutdown()

    def thread(self):
        return MAIN_THREAD


ipc = GuiIpcServer(FakeWindow(), path=_sock)
ipc.start()

# ---------- 客户端线程里跑全部断言(主线程泵事件) ----------
def _echo(fd):
    """设备回显 + OSC 3008 命令帧封装:模拟一块带 shell 集成的板子(供帧定界断言)"""
    import uuid as _uuid
    buf = b""
    while True:
        try:
            data = os.read(fd, 4096)
        except OSError:
            time.sleep(0.02)
            continue
        if not data:
            continue
        buf += data
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            uid = str(_uuid.uuid4())
            os.write(fd, f"\x1b]3008;start={uid};type=command;cwd=/x\x1b\\".encode())
            os.write(fd, line + b"\r\n")                    # 命令回显
            os.write(fd, b"echo-reply: " + line + b"\r\n")  # 板子回复
            os.write(fd, f"\x1b]3008;end={uid};exit=success\x1b\\".encode())


results = {}


def client():
    from debug_assistant.mcp import gui_client as G
    r = {}
    pages = G.request("pages")["pages"]
    r["pages"] = pages
    r["send"] = G.request("send", {"page": "gui:0", "text": "AT+TEST", "append_newline": True})
    r["send_box"] = sr.send_edit.toPlainText()  # 发送后立刻记录(后续 send_and_wait 会覆盖)
    r["tx_log_has_cmd"] = "AT+TEST" in sr.receive_edit.toPlainText()
    # RX:master → 收发页 tap
    time.sleep(0.1)
    os.write(master_sr, b"board ready\n")
    deadline = time.time() + 2
    while time.time() < deadline and sr.tap.pending() == 0:
        time.sleep(0.02)
    r["recv1"] = G.request("recv", {"page": "gui:0", "timeout": 0.5})
    r["recv2"] = G.request("recv", {"page": "gui:0", "timeout": 0.2})  # 游标消费完应为空
    # 终端页:AI 键入 → 屏幕可见
    r["tsend"] = G.request("send", {"page": "gui:1", "text": "uname\n"})
    time.sleep(0.1)
    os.write(master_term, b"\x1b[32mroot@board:~# \x1b[0m")
    deadline = time.time() + 2
    while time.time() < deadline and term.tap.pending() == 0:
        time.sleep(0.02)
    time.sleep(0.3)  # 等主线程渲染一帧
    r["screen"] = G.request("screen", {"page": "gui:1"})
    # MCP 层路由(客户端线程内跑 asyncio);回显线程在此之前启动,
    # 模拟设备回显(send_and_wait 的 "hi" 依赖它)
    threading.Thread(target=_echo, args=(master_sr,), daemon=True).start()
    import asyncio
    import json
    from mcp import Client

    async def mcp_checks():
        async with Client(S.mcp) as c:
            out = {}

            async def call(name, **args):
                res = await c.call_tool(name, args)
                return {"error": res.is_error, "raw": res.content[0].text if res.content else ""}

            lst = json.loads((await c.call_tool("transport_list", {})).content[0].text)
            out["list"] = lst
            out["status"] = json.loads((await c.call_tool("transport_status", {"conn_id": "gui:0"})).content[0].text)
            os.write(master_sr, b"pong\n")
            out["wait"] = json.loads((await c.call_tool("wait_for", {"conn_id": "gui:0", "pattern": "pong", "timeout": 2})).content[0].text)
            out["saw"] = json.loads((await c.call_tool("send_and_wait", {"conn_id": "gui:0", "text": "hi", "pattern": "hi", "timeout": 2})).content[0].text)
            out["scr"] = json.loads((await c.call_tool("screen", {"conn_id": "gui:1"})).content[0].text)
            # OSC 帧定界:pattern 省略,帧边界为权威结束,返回退出码与去噪输出
            out["frame"] = json.loads((await c.call_tool("send_and_wait", {
                "conn_id": "gui:0", "text": "frame-probe", "append_newline": True,
                "pattern": None, "timeout": 8})).content[0].text)
            # wait_for 帧早退:命令帧结束而 pattern 未出现 -> 快速返回 matched=false + exit
            await c.call_tool("send", {"conn_id": "gui:0", "text": "wait-frame-check",
                                       "append_newline": True})
            out["wait_frame"] = json.loads((await c.call_tool("wait_for", {
                "conn_id": "gui:0", "pattern": "NOPE-TAG", "timeout": 5})).content[0].text)
            # recv clean 模式:peek+clean 去噪不消费游标,raw 读取仍见原始序列
            os.write(master_sr, b"\x1b[31mRED\x1b[0m plain\n")
            time.sleep(0.1)
            out["recv_clean"] = G.request("recv", {"page": "gui:0", "timeout": 0.5,
                                                   "peek": True, "clean": True})
            out["recv_raw"] = G.request("recv", {"page": "gui:0", "timeout": 0.2})
            out["close"] = json.loads((await c.call_tool("transport_close", {"conn_id": "gui:0"})).content[0].text)
            out["close_state"] = bool(sr.is_connected)  # 断开后立刻记录(reopen 会改回)
            out["reopen"] = json.loads((await c.call_tool(
                "transport_open", {"kind": "gui", "page": "gui:0", "device": slave_sr})).content[0].text)
            out["unknown_page"] = (await c.call_tool("send", {"conn_id": "gui:9", "text": "x"})).is_error
            out["bad_kind"] = (await c.call_tool("transport_open", {"kind": "serial"})).is_error
            out["log_path"] = os.path.join(tempfile.gettempdir(), "dbgmcp-gui-log-export.txt")
            out["log"] = json.loads((await c.call_tool(
                "log_export", {"conn_id": "gui:0", "path": out["log_path"]})).content[0].text)
            out["new_page"] = json.loads((await c.call_tool(
                "gui_new_page", {"plugin": "terminal"})).content[0].text)
            out["pages_after"] = G.request("pages")["pages"]
            return out

    r["mcp"] = asyncio.run(mcp_checks())

    # 终端重连保历史(bug 修复):断开画面保留;重连同串口保留;换串口才清屏重来
    h = {}
    h["base"] = G.request("screen", {"page": "gui:1"})["text"]
    G.request("connect", {"page": "gui:1", "open": False})
    time.sleep(0.1)
    h["closed"] = G.request("screen", {"page": "gui:1"})["text"]
    G.request("connect", {"page": "gui:1", "open": True})
    time.sleep(0.2)
    h["reopened"] = G.request("screen", {"page": "gui:1"})["text"]
    _m2, _s2 = make_pty()
    G.request("connect", {"page": "gui:1", "open": True, "device": _s2})
    time.sleep(0.2)
    h["switched"] = G.request("screen", {"page": "gui:1"})["text"]
    r["hist"] = h

    # MCP 层 gui_close_page:远程删除标签页(连接中的页面自动断开再关,不弹确认框)
    async def mcp_close_checks():
        async with Client(S.mcp) as c:
            res = await c.call_tool("gui_close_page", {"page": "gui:1"})
            return {"closed": json.loads(res.content[0].text), "err": res.is_error}

    r["mcp_close"] = asyncio.run(mcp_close_checks())
    r["pages_after_close"] = G.request("pages")["pages"]
    results["r"] = r


worker = threading.Thread(target=client, daemon=True)
worker.start()
deadline = time.time() + 30
while worker.is_alive() and time.time() < deadline:
    app.processEvents()
    time.sleep(0.01)
worker.join(timeout=1)
check("客户端线程正常结束", not worker.is_alive())

r = results.get("r", {})

# ---------- 断言 ----------
pages = r.get("pages", [])
check("pages 列出两个页面", len(pages) == 2 and pages[0]["id"] == "gui:0" and pages[1]["id"] == "gui:1")
check("页面连接状态与目标正确", bool(pages) and pages[0]["connected"] and slave_sr in pages[0]["target"])
check("收发页字符集 gbk", bool(pages) and pages[0]["charset"] == "gbk")

send = r.get("send", {})
check("AI 发送成功", send.get("sent") == 9)  # AT+TEST(7 字节) + \r\n
check("AI 输入在界面发送框可见", r.get("send_box") == "AT+TEST")
check("TX 日志记录了 AI 的发送", r.get("tx_log_has_cmd") is True)

recv1 = r.get("recv1", {})
check("recv 收到板子输出", recv1.get("text") == "board ready\n")
recv2 = r.get("recv2", {})
check("游标消费后不重复", recv2.get("bytes") == 0)

check("终端页 AI 键入成功", r.get("tsend", {}).get("sent") == 6)
scr = r.get("screen", {})
check("终端屏幕含提示符(去 ANSI)", "root@board:~#" in scr.get("text", ""))

mcp = r.get("mcp", {})
lst = mcp.get("list", {})
check("transport_list 携带 gui_pages", len(lst.get("gui_pages", [])) == 2)
check("gui_note 提示共享模式", "共享" in lst.get("gui_note", ""))
check("MCP status 路由到 GUI 页面", mcp.get("status", {}).get("id") == "gui:0")
check("MCP wait_for 命中 GUI 数据", mcp.get("wait", {}).get("matched") is True)
saw = mcp.get("saw", {})
check("MCP send_and_wait 走界面并收到回显数据", saw.get("matched") is True and "hi" in saw.get("text", ""))
fr = mcp.get("frame", {})
check("OSC 帧定界:帧边界结束并带退出码", fr.get("frame") is True and fr.get("exit") == "success"
      and "echo-reply: frame-probe" in fr.get("text", ""))
check("帧返回文本已去噪(无 ESC/CR)", bool(fr.get("text")) and "\x1b" not in fr.get("text", "")
      and "\r" not in fr.get("text", ""))
rc = mcp.get("recv_clean", {})
check("recv clean 去噪保留正文", "RED plain" in rc.get("text", "") and "\x1b" not in rc.get("text", ""))
check("recv raw 仍含原始控制序列", "\x1b" in mcp.get("recv_raw", {}).get("text", ""))
wf = mcp.get("wait_frame", {})
check("wait_for 帧结束早退且不误报命中", wf.get("matched") is False and wf.get("frame") is True
      and wf.get("exit") == "success" and "pattern 未出现" in wf.get("reason", ""))
check("MCP screen 路由 GUI 终端页", "root@board" in mcp.get("scr", {}).get("text", ""))
close_r = mcp.get("close", {})
check("gui: 远程断开等同按关闭按钮",
      close_r.get("connected") is False and mcp.get("close_state") is False)
reopen = mcp.get("reopen", {})
check("gui: 远程重开(选中指定串口)", reopen.get("connected") is True and slave_sr in reopen.get("target", ""))
check("未知页面报错", mcp.get("unknown_page") is True)
check("无头 kind 在协议层被拒绝", mcp.get("bad_kind") is True)
log_text = ""
try:
    with open(mcp.get("log_path", "")) as f:
        log_text = f.read()
except OSError:
    pass
check("log_export 从界面导出收发日志(含 AI 的 TX)", "AT+TEST" in log_text)
check("log_export 返回统计", mcp.get("log", {}).get("chars", 0) >= len(log_text) and log_text)
check("gui_new_page 远程新建终端页", mcp.get("new_page", {}).get("plugin") == "terminal"
      and mcp.get("new_page", {}).get("id") == "gui:2")
check("新建后页面列表为 3 个", len(mcp.get("pages_after", [])) == 3)

# 终端重连保历史(bug 修复:此前每次 open 都无条件清屏,重连即丢历史画面)
hist = r.get("hist", {})
check("终端断开后画面保留", bool(hist.get("base")) and hist.get("closed") == hist.get("base"))
check("终端重连同串口保留历史", "root@board:~#" in hist.get("reopened", ""))
check("换串口重开才清屏重来", hist.get("switched") == "")

# gui_close_page:远程删除标签页
mc = r.get("mcp_close", {})
cp = mc.get("closed", {})
check("gui_close_page 删除连接中的标签页", not mc.get("err") and cp.get("closed") == "gui:1"
      and cp.get("had_connection") is True)
pac = r.get("pages_after_close", [])
check("删除后页面数量-1 且序号前移", len(pac) == 2 and pac and pac[1]["id"] == "gui:1"
      and pac[1]["plugin"] == "terminal")
check("被删页面连接已随 shutdown 断开", not term.is_connected)

# GUI 未运行时 gui_pages 为空
ipc.stop()
check("停止后 gui_pages 为空", S.gui_client.gui_pages() == [])

# ---------- 多实例:候选路径依次占用,关掉持有主路径的实例 MCP 仍能找到存活实例 ----------
C = S.gui_client
check("候选路径:环境变量显式指定时不扩展", C.socket_candidates() == [_sock])

os.environ.pop("DEBUG_ASSISTANT_GUI_SOCK", None)  # 解除单路径限定,启用候选扩展
base = os.path.join(tempfile.mkdtemp(prefix="dbgipc-multi-"), "gui.sock")
C.SOCKET_PATH = base
cand = C.socket_candidates()
check("候选路径:主路径 + -2 后缀", cand[0] == base and cand[1] == base[:-len(".sock")] + "-2.sock")

w1, w2 = FakeWindow(), FakeWindow()
w2._entries = []  # 页面数区分两个实例:w1 有 2 页,w2 有 0 页
g1 = GuiIpcServer(w1)  # 不传 path:按候选顺序自动选择
g1.start()
g2 = GuiIpcServer(w2)
g2.start()
check("第一实例绑主路径", g1.path == base)
check("第二实例自动落 -2 候选路径", g2.path == base[:-len(".sock")] + "-2.sock")

multi = {}


def multi_client():
    """多实例客户端断言(子线程;主线程泵事件让 marshaler 投递)"""
    try:
        multi["ping_g1"] = C.request("ping")
        multi["pages_g1"] = len(C.request("pages").get("pages", []))
    except Exception as e:  # noqa: BLE001
        multi["err_g1"] = str(e)
    g1.stop()  # 复现用户场景:关掉持有主路径的实例
    try:
        multi["ping_g2"] = C.request("ping")  # 应自动探测落到 -2 的存活实例
        multi["pages_g2"] = len(C.request("pages").get("pages", []))
    except Exception as e:  # noqa: BLE001
        multi["err_g2"] = str(e)


mt = threading.Thread(target=multi_client)
mt.start()
while mt.is_alive():
    app.processEvents()
    time.sleep(0.01)
check("主路径实例 ping/pages 正常", multi.get("ping_g1", {}).get("pong") is True
      and multi.get("pages_g1") == 2)
check("关掉主路径实例后 MCP 仍可连(用户场景)", multi.get("ping_g2", {}).get("pong") is True
      and multi.get("pages_g2") == 0)
check("MCP 自动落到存活实例(w2)", "err_g1" not in multi and "err_g2" not in multi)

# 陈旧残留接管:主路径留下"文件在但无监听"的死套接字,新实例应 unlink 并绑定成功
g2.stop()
import socket as _socket
dead = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
dead.bind(base)
dead.close()  # 文件残留但监听已关,即陈旧残留
g3 = GuiIpcServer(w1)
g3.start()
check("陈旧套接字残留被新实例接管", g3.path == base)
try:
    alive_after = C.request("ping").get("pong") is True
except Exception:  # noqa: BLE001
    alive_after = False
check("接管后正常服务", alive_after)
g3.stop()

os.environ["DEBUG_ASSISTANT_GUI_SOCK"] = _sock  # 还原环境
C.SOCKET_PATH = _sock

# ---------- P0 回归:终端页 append_newline 只发 \r + conn_type 状态字段 ----------
# 主测试里原终端页已被 gui_close_page 删除,new_page 新建的终端页(gui:1)尚未连接
ipc.start()  # 重启控制服务(start 已支持停止后再启动)
master_nl, slave_nl = make_pty()
new_term = ipc.window.ipc_entries()[1][0]
idx = new_term.port_combo.count()
new_term.port_combo.addItem(slave_nl, slave_nl)
new_term.port_combo.setCurrentIndex(idx)
new_term.open_port()

nl = {}


def nl_client():
    try:
        nl["r"] = C.request("send", {"page": "gui:1", "text": "pw-input",
                                     "append_newline": True}, timeout=4)
    except Exception as e:  # noqa: BLE001
        nl["err"] = str(e)


nt = threading.Thread(target=nl_client)
nt.start()
while nt.is_alive():
    app.processEvents()
    time.sleep(0.01)
got = b""
deadline = time.time() + 3
while time.time() < deadline and b"pw-input" not in got:
    try:
        got += os.read(master_nl, 4096)
    except BlockingIOError:
        time.sleep(0.02)
check("终端页 append_newline 实发 内容+\\r(键盘 Enter 语义)",
      nl.get("r", {}).get("sent") == len("pw-input") + 1
      and got.endswith(b"pw-input\r") and b"\n" not in got)

check("收发页 conn_type=serial", ipc._page_info(sr)["conn_type"] == "serial")
check("终端页 conn_type=serial(未切 SSH)", ipc._page_info(new_term)["conn_type"] == "serial")
new_term.conn_type_combo.setCurrentIndex(1)
_u = new_term.ssh_user_edit.text().strip()
_h = new_term.ssh_host_edit.text().strip() or "127.0.0.1"
_p = new_term.ssh_port_edit.text().strip() or "22"
check("终端页 SSH 模式 target 为 ssh://user@host:port",
      str(new_term.current_device()) == (f"ssh://{_u}@{_h}:{_p}" if _u else f"ssh://{_h}:{_p}")
      and ipc._page_info(new_term)["conn_type"] == "ssh")
new_term.conn_type_combo.setCurrentIndex(0)  # 还原串口模式

ipc.stop()
new_term.close_conn()
os.close(master_nl)

# 清理
sr.close_port()
term.close_conn()

print()
if failures:
    print(f"共 {len(failures)} 项失败: {failures}")
    sys.exit(1)
print("全部通过 ✅")
