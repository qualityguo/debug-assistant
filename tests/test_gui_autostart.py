#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GUI 自动拉起逻辑测试(不真启动 Qt 界面,用假命令/假套接字代替):
1. 开关与显示环境判断
2. GUI 已在跑(假套接字)不重复拉起
3. 未运行时拉起一次,并发(锁)不重复拉起,陈旧锁接管
4. 就绪等待线程:套接字出现记"就绪",进程退出记"退出"

运行: ~/qt/.venv/bin/python tests/test_gui_autostart.py
"""
import os
import socket
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DBGMCP_LOG_DIR", tempfile.mkdtemp(prefix="dbgmcp-test-"))
os.environ["DEBUG_ASSISTANT_GUI_SOCK"] = os.path.join(
    tempfile.mkdtemp(prefix="dbg-gui-sock-"), "fake-gui.sock")  # 必须在导入前设,SOCKET_PATH 导入时读

from debug_assistant.mcp import gui_autostart as G
from debug_assistant.mcp import gui_client

failures = []


def check(name, cond):
    print(("✅" if cond else "❌"), name)
    if not cond:
        failures.append(name)


class FakePopen:
    """记录调用参数的 Popen 替身"""
    calls = []

    def __init__(self, cmd, **kwargs):
        self.cmd, self.kwargs, self.pid, self.returncode = cmd, kwargs, 4321, None
        FakePopen.calls.append(self)

    def poll(self):
        return self.returncode


def spawn_count():
    return len(FakePopen.calls)


real_popen = G.subprocess.Popen
G.subprocess.Popen = FakePopen
G.LOCK_PATH = os.path.join(tempfile.mkdtemp(prefix="dbg-lock-"), "autostart.lock")
gui_client.SOCKET_PATH = os.environ["DEBUG_ASSISTANT_GUI_SOCK"]

# ---------- 1. 开关与显示环境 ----------
os.environ.pop("DBGMCP_AUTOSTART_GUI", None)
check("默认开启", G._enabled())
os.environ["DBGMCP_AUTOSTART_GUI"] = "0"
check("=0 关闭", not G._enabled())
os.environ["DBGMCP_AUTOSTART_GUI"] = "1"
os.environ["DBGMCP_GUI_CMD"] = "sleep 30"
check("自定义命令解析", G._gui_command() == ["sleep", "30"])
os.environ["DBGMCP_GUI_CMD"] = ""
os.environ["DISPLAY"] = ":0"
check("有 DISPLAY 可拉起", G._display_ok())
os.environ.pop("DISPLAY", None)
os.environ.pop("WAYLAND_DISPLAY", None)
check("无显示环境跳过", not G._display_ok())
os.environ["DISPLAY"] = ":0"

# ---------- 2. GUI 已在跑:假套接字 → 不拉起 ----------
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(gui_client.SOCKET_PATH)
srv.listen(1)
G.maybe_autostart_gui()
check("GUI 已在跑不拉起", spawn_count() == 0)
check("gui_alive 探测到假套接字", gui_client.gui_alive())
srv.close()
os.unlink(gui_client.SOCKET_PATH)

# ---------- 3. 未运行:拉起一次;锁防并发;陈旧锁接管 ----------
real_watch = G._watch_spawn
watch_calls = []
G._watch_spawn = lambda proc: watch_calls.append(proc)  # 不开等待线程,锁保持被占
G.maybe_autostart_gui()
check("未运行时拉起一次", spawn_count() == 1)
c1 = FakePopen.calls[0]
check("默认命令为当前解释器 -m debug_assistant",
      c1.cmd == [sys.executable, "-m", "debug_assistant"])
check("PYTHONPATH 注入工程根目录", str(G.PROJECT_ROOT) in c1.kwargs["env"]["PYTHONPATH"])
check("子进程脱离会话组", c1.kwargs["start_new_session"] is True)
check("stdout/stderr 重定向(不占 stdio)",
      c1.kwargs["stdin"] == G.subprocess.DEVNULL and hasattr(c1.kwargs["stdout"], "fileno"))
G.maybe_autostart_gui()
check("锁生效:立即重复调用不二次拉起", spawn_count() == 1)
os.utime(G.LOCK_PATH, (time.time() - G.LOCK_STALE_SECONDS - 1,) * 2)  # 伪造陈旧锁
G.maybe_autostart_gui()
check("陈旧锁被接管,二次拉起", spawn_count() == 2)
G._release_lock()
G.subprocess.Popen = real_popen
G._watch_spawn = real_watch

# ---------- 4. 就绪等待:不真启动 GUI,用假进程 + 手动建套接字 ----------
class FakeProc:
    pid, returncode = 999, None

    def poll(self):
        return self.returncode

    def wait(self):  # _watch_spawn 结束后起线程阻塞回收,替身给个空实现
        return 0

proc = FakeProc()
t = G.threading.Thread(target=G._watch_spawn, args=(proc,), daemon=True)
t.start()
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(gui_client.SOCKET_PATH)
srv.listen(1)
t.join(timeout=5)
check("套接字就绪后等待线程退出并释放锁", not t.is_alive() and not os.path.exists(G.LOCK_PATH))
check("日志记录 GUI 已就绪", "GUI 已就绪" in open(G._log_path(), encoding="utf-8").read())
srv.close()
log_before = open(G._log_path(), encoding="utf-8").read()
proc2 = FakeProc()
proc2.returncode = 3
G._watch_spawn(proc2)
check("进程直接退出被记录", "GUI 进程退出, code=3" in open(G._log_path(), encoding="utf-8").read()
      and log_before != open(G._log_path(), encoding="utf-8").read())

# ---------- 收尾 ----------
check("锁文件已清理", not os.path.exists(G.LOCK_PATH))

# ---------- 5. watchdog:幂等启动 + 复位(轻量,不做长时序测试) ----------
G.start_watchdog()
t1 = G._watchdog_thread
G.start_watchdog()
check("start_watchdog 幂等(两次调用单线程)",
      G._watchdog_thread is t1 and t1.is_alive() and t1.daemon)
G._gave_up = True  # 模拟连续失败放弃后的状态
G.reset_watchdog()
check("reset_watchdog 复位放弃标志", G._gave_up is False)

print()
if failures:
    print(f"共 {len(failures)} 项失败: {failures}")
    sys.exit(1)
print("全部通过 ✅")
