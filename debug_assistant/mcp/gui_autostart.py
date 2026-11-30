# -*- coding: utf-8 -*-
"""GUI 自动拉起:OpenCode 启动 → 拉起 MCP 服务进程 → 此处发现 GUI 没跑就后台拉起

护栏(全部静默降级,绝不影响 MCP 服务本身):
- 套接字已可连(GUI 已在跑)→ 不重复拉起
- 独占锁文件防多 MCP 客户端并发拉起;陈旧锁(超时未释放)自动接管
- 无 DISPLAY/WAYLAND_DISPLAY(SSH 远程等无显示环境)→ 跳过
- 子进程 start_new_session 脱离会话组(MCP 进程退出 GUI 不跟着死),
  stdout/stderr 重定向进日志文件,绝不污染 MCP 的 stdio 协议通道

控制开关(环境变量,配在 opencode.jsonc 的 mcp.environment 里):
- DBGMCP_AUTOSTART_GUI=0   关闭自动拉起(默认开启)
- DBGMCP_GUI_CMD="..."     自定义 GUI 启动命令(shlex 解析,默认当前解释器 -m debug_assistant)
"""

import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

import debug_assistant

from . import gui_client

LOCK_PATH = f"/tmp/dbg-assistant-gui-autostart-{os.getuid()}.lock"
LOCK_STALE_SECONDS = 20.0   # 锁超过这么久没释放视为陈旧(拉起方崩溃残留)
READY_TIMEOUT = 15.0        # 等待 GUI 套接字就绪的上限
PROJECT_ROOT = Path(debug_assistant.__file__).resolve().parent.parent


def _enabled() -> bool:
    return os.environ.get("DBGMCP_AUTOSTART_GUI", "1").strip().lower() not in ("0", "false", "no", "off")


def _display_ok() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _gui_command() -> list[str]:
    custom = os.environ.get("DBGMCP_GUI_CMD", "").strip()
    if custom:
        return shlex.split(custom)
    return [sys.executable, "-m", "debug_assistant"]


def _log_path() -> Path:
    return Path(os.environ.get("DBGMCP_LOG_DIR") or "/tmp/dbg-mcp") / "gui-autostart.log"


def _log(msg: str) -> None:
    try:
        p = _log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except OSError:
        pass


def _acquire_lock() -> bool:
    """O_EXCL 独占锁;已存在且超龄视为陈旧,删掉重抢"""
    try:
        fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        os.close(fd)
        return True
    except FileExistsError:
        try:
            if time.time() - os.stat(LOCK_PATH).st_mtime > LOCK_STALE_SECONDS:
                os.unlink(LOCK_PATH)
                return _acquire_lock()
        except OSError:
            pass
        return False


def _release_lock() -> None:
    try:
        os.unlink(LOCK_PATH)
    except OSError:
        pass


def _watch_spawn(proc: subprocess.Popen) -> None:
    """后台线程:等 GUI 套接字就绪并记录结果,不阻塞 MCP 握手;结束必释放锁"""
    deadline = time.time() + READY_TIMEOUT
    while time.time() < deadline:
        if gui_client.find_live_socket():
            _log(f"GUI 已就绪 (pid {proc.pid})")
            break
        if proc.poll() is not None:
            _log(f"GUI 进程退出, code={proc.returncode}, cmd={_gui_command()}")
            break
        time.sleep(0.5)
    else:
        _log(f"{READY_TIMEOUT:.0f}s 内未见 GUI 套接字,停止等待(进程可能仍在启动)")
    _release_lock()


def maybe_autostart_gui() -> None:
    """OpenCode 启动 MCP 服务时调用:GUI 未运行则后台拉起,任何异常只记日志"""
    try:
        if not _enabled():
            return
        if gui_client.find_live_socket():
            return  # GUI 已在跑(任一实例存活即算,含另一 MCP 实例刚拉起的情况)
        if not _display_ok():
            _log("无 DISPLAY/WAYLAND_DISPLAY,跳过 GUI 自动拉起")
            return
        if not _acquire_lock():
            return  # 另一个 MCP 客户端正在拉起
        cmd = _gui_command()
        env = dict(os.environ)
        parts = [str(PROJECT_ROOT)]
        if env.get("PYTHONPATH"):
            parts.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(parts)
        p = _log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("ab") as lf:  # GUI 的输出进日志文件,不占 MCP 的 stdio
            proc = subprocess.Popen(
                cmd, cwd=str(PROJECT_ROOT), env=env,
                stdin=subprocess.DEVNULL, stdout=lf, stderr=lf,
                start_new_session=True)
        _log(f"拉起 GUI: {' '.join(cmd)} (pid {proc.pid})")
        threading.Thread(target=_watch_spawn, args=(proc,), daemon=True).start()
    except Exception as e:  # 拉起失败绝不能影响 MCP 服务
        _log(f"自动拉起失败: {e!r}")
        _release_lock()
