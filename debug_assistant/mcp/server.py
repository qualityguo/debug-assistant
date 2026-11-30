# -*- coding: utf-8 -*-
"""调试助手 MCP 服务:纯 GUI 模式,13 个工具,stdio transport

所有操作都路由到调试助手界面(gui: 页面),人和 AI 共享同一份屏幕,不存在无头连接:
- send 把内容填进界面发送框(收发页)或等同键盘输入(终端页),界面上看得见;
- recv/wait_for 只消费页面字节 Tap 游标之后的新数据,历史输出绝不重复匹配;
- GUI 未运行时工具直接报错:服务入口会自动拉起,运行期 watchdog 见掉线自动重拉,
  也可用 gui_restart 手动拉起,稍候重试即可。
"""

import functools
import re
import shutil
import time

import serial.tools.list_ports

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import gui_client
from .board_info import BoardInfoError, find_board_file, load_boards

# ---------- OSC 3008 命令帧(shell integration) ----------
# 带此集成的 shell(常见于配置过 OSC 3008 钩子的 bash/zsh)每条命令会输出:
#   ESC]3008;start=<uuid>;...;type=command;cwd=... ESC\   ← 命令开始
#   <命令回显与输出>
#   ESC]3008;end=<uuid>;exit=success|<code> ESC\          ← 命令结束(带退出码)
# send_and_wait/wait_for 以帧边界为准:不再依赖 pattern 猜测命令是否结束,
# 天然免疫「pattern 误匹配命令回显」「残留数据污染下一轮」两类竞态;
# 无此集成的设备(串口板子等)自动回退到 pattern/idle 老路径。
_OSC3008_RE = re.compile(r"\x1b\]3008;([^\x07\x1b\\]*?)(?:\x07|\x1b\\)")
_OSC_GRACE = 1.5  # 秒:发送后这么多秒内没见到命令帧起始,判定设备无 OSC 集成,回退老逻辑
_FRAME_SEEN: dict[str, set] = {}  # conn_id -> 已见过的帧 uuid(防旧帧/残留帧被误认领)

_CLEAN_RE = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"   # OSC 序列(含 3008 帧标记)
    r"|\x1b\[[0-9;:?]*[A-Za-z]"            # CSI(颜色/光标/清屏等)
    r"|\x1b[()][@-~]"                      # 字符集选择(ESC ( B 等)
    r"|[\x00-\x08\x0b-\x1f\x7f]"           # 其余 C0 控制符(\t\x0a 保留,\r 直接去除)与 DEL
)


def _clean_text(s: str) -> str:
    """展示用文本清洗:去 ANSI/OSC/控制符,保留可读文字、换行与制表符"""
    return _CLEAN_RE.sub("", s)


def _osc_params(s: str) -> dict:
    out = {}
    for part in s.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = v
    return out


def _memorize_osc(text: str, seen: set):
    """把文本里出现的帧 uuid 记入记忆(只防未来误认领,不影响本次判断)"""
    for m in _OSC3008_RE.finditer(text):
        params = _osc_params(m.group(1))
        uid = params.get("start") or params.get("end")
        if uid:
            seen.add(uid)


def _frame_result(conn_id: str, text: str, start: int, end: int,
                  params: dict, rx, frame_success_on_end: bool) -> dict:
    """命令帧结束的结构化返回。matched 语义随调用意图而变:
    - wait_for:pattern 出现在帧输出里才算命中,否则 false + reason(带退出码);
    - send_and_wait(pattern=None):帧结束即命令完成,视为命中"""
    frame_text = text[start:end]
    exit_code = params.get("exit", "?")
    rx_hit = rx is not None and rx.search(frame_text) is not None
    matched = bool(frame_success_on_end or rx_hit)
    out = {"matched": matched, "frame": True, "exit": exit_code, "conn_id": conn_id,
           "text": _clean_text(frame_text), "bytes": len(frame_text.encode())}
    if rx_hit:
        out["match"] = rx.search(frame_text).group(0)
    if not matched:
        out["reason"] = f"命令已结束(exit={exit_code})但 pattern 未出现"
    return out

mcp = MCPServer(
    "debug-assistant",
    instructions=(
        "调试助手 MCP(纯 GUI 模式):所有操作都反映到调试助手界面上,人和 AI 共享同一份屏幕,"
        "不存在无头连接。典型流程: transport_list 查 gui_pages(缺页面用 gui_new_page 新建) → "
        "transport_open(kind='gui', page=...) 确保页面已连接 → send_and_wait 发命令等输出 → "
        "recv/screen 看数据 → transport_close 断开页面(连标签页一起删用 gui_close_page)。"
        "GUI 未运行时操作会报错(服务入口已自动拉起 GUI,稍等片刻重试即可)。"
        "凭据优先从 board_info.json 读取,不要在对话里明文传密码。"
    ),
)


def tool_errors(fn):
    """把常见异常翻译成带消息的 ToolError:普通 ValueError 只会变成
    'Error executing tool xxx' 的笼统错误,agent 看不到原因"""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except (ValueError, KeyError, TimeoutError, OSError) as e:
            raise ToolError(str(e)) from e
    return wrapper


def _page(conn_id: str) -> str:
    """校验并返回 gui: 页面 id;纯 GUI 模式不存在其他连接 id"""
    if not (isinstance(conn_id, str) and conn_id.startswith("gui:")):
        raise ToolError(
            f"MCP 已是纯 GUI 模式:连接 id 必须是界面页面(如 'gui:0',见 transport_list 的 gui_pages),"
            f"收到: {conn_id!r}")
    return conn_id


def _gui_request(method: str, params: dict, timeout: float = 6.0) -> dict:
    """调 GUI 控制服务;GUI 未运行给出明确提示"""
    try:
        return gui_client.request(method, params, timeout)
    except gui_client.GuiUnavailable as e:
        raise ToolError(str(e)) from e


def _list_serial_ports() -> list[dict]:
    """枚举串口设备,供选择界面页面要打开的目标"""
    out = []
    for p in serial.tools.list_ports.comports():
        out.append({"device": p.device, "description": p.description or "", "hwid": p.hwid or ""})
    return out


# ---------- 发现 ----------

@mcp.tool()
@tool_errors
def transport_list() -> dict:
    """枚举调试助手界面页面(gui: 前缀 id)、可用串口设备和 board_info.json 里的板子。

    所有操作都以界面页面为单位:对 gui: 页面用 send/recv/wait_for/screen 即可像人一样操作界面,
    人和 AI 共享同一份屏幕。串口/板子列表用于选择页面里要打开的设备。"""
    path = find_board_file()
    boards = []
    if path:
        try:
            boards = load_boards(path)
        except BoardInfoError:
            boards = []
    board_summaries = []
    for b in boards:
        board_summaries.append({
            "name": b.get("name", "?"),
            "desc": b.get("desc", ""),
            "serial": [s.get("device") for s in (b.get("serial") or [])],
            "ssh": [f"{s.get('user', 'root')}@{s.get('host')}:{s.get('port', 22)}"
                    for s in (b.get("ssh") or [])],
            "build_on_board": (b.get("build") or {}).get("on_board"),
        })
    gui_pages = gui_client.gui_pages()
    return {
        "gui_pages": gui_pages,
        "gui_note": ("GUI 运行中,操作 gui: 页面(人和 AI 共享屏幕)" if gui_pages else
                     "调试助手 GUI 未运行:连接类操作会报错;服务入口已自动拉起 GUI,稍等重试"),
        "serial_ports": _list_serial_ports(),
        "board_info_file": path,
        "boards": board_summaries,
    }


# ---------- 打开/关闭 ----------

@mcp.tool()
@tool_errors
def transport_open(kind: str = "gui", page: str | None = None, device: str | None = None,
                   conn_type: str | None = None, host: str | None = None,
                   port: int | None = None, user: str | None = None,
                   password: str | None = None) -> dict:
    """选中并打开界面页面的连接(等同人按"打开连接"按钮),返回页面信息。

    - kind: 仅支持 'gui'——纯 GUI 模式,不存在无头连接
    - page: 'gui:0' 这类页面 id(transport_list 里查)
    - device: 可选,把该页切到指定串口设备(如 /dev/ttyUSB0;不在下拉列表里会补进去)。
      已连接且设备不同时先断旧再换新。
    - conn_type: 可选,终端页切换连接模式 'serial'/'ssh'(等同人在界面下拉选择)
    - host/port/user/password: conn_type='ssh' 时填入界面 SSH 栏(等同人在界面输入);
      host/user 省略时用界面记住的上次值,密码密文显示、不落盘
    之后 send/recv/wait_for/screen/log_export 都用这个 gui: id,AI 输入在界面上可见。"""
    if kind != "gui":
        raise ToolError(f"仅支持 kind='gui'(纯 GUI 模式,没有无头连接),收到: {kind!r}")
    if not page:
        raise ValueError("需要 page 参数(如 'gui:0',见 transport_list 的 gui_pages)")
    info = _gui_request("connect", {"page": page, "open": True, "device": device,
                                    "conn_type": conn_type, "host": host, "port": port,
                                    "user": user, "password": password})
    info["hint"] = "send/recv/wait_for/screen/log_export 都用这个 gui: id;用户在界面上能看到你的每一步操作"
    return info


@mcp.tool()
@tool_errors
def gui_new_page(plugin: str = "terminal") -> dict:
    """在调试助手界面新建一个标签页(等同人点加号选插件),返回新页面信息。

    plugin: 插件 key——'terminal' 终端 / 'send_receive' 收发 / 'protocol' 指令;
    省略时新建第一个插件(收发)。新标签追加到末尾,具体 gui: 序号以返回值为准。
    之后用 transport_open(page=新 id, ...) 打开连接再收发。"""
    return _gui_request("new_page", {"plugin": plugin})


@mcp.tool()
@tool_errors
def transport_close(conn_id: str) -> dict:
    """断开界面页面的连接(等同用户按关闭按钮),页面本身保留;要连标签页一起删除用 gui_close_page。"""
    info = _gui_request("connect", {"page": _page(conn_id), "open": False})
    return {"closed": conn_id, "connected": info.get("connected")}


@mcp.tool()
@tool_errors
def gui_close_page(page: str) -> dict:
    """删除调试助手界面的一个标签页(等同人点标签上的 ×),页面实例连同其连接一并销毁。

    - page: 'gui:0' 这类页面 id(transport_list 里查);连接未断开时自动先断开,不弹确认框
    - 与 transport_close(只断开连接、保留页面)不同,本工具直接删掉标签页;
      关闭后其余页面的 gui: 序号会前移,请重新 transport_list 刷新映射"""
    info = _gui_request("close_page", {"page": _page(page)})
    info["note"] = "其余页面的 gui: 序号已前移,请重新 transport_list 获取最新页面映射"
    return info


@mcp.tool()
@tool_errors
def gui_restart() -> dict:
    """拉起/重启调试助手 GUI(GUI 掉线、自动重拉已放弃时的手动手段)。

    GUI 已在跑则直接返回现状不重复拉起;否则后台拉起并等套接字就绪(至多 10s)。
    拉起过程细节见返回的 log 路径(gui-autostart.log)。"""
    from . import gui_autostart as GA
    if gui_client.find_live_socket():
        return {"gui": True, "note": "GUI 已在运行,无需重启"}
    GA.reset_watchdog()  # 手动介入:恢复自动自愈
    GA.maybe_autostart_gui()
    deadline = time.time() + 10.0
    while time.time() < deadline:
        if gui_client.find_live_socket():
            return {"gui": True, "log": str(GA._log_path())}
        time.sleep(0.5)
    return {"gui": False, "log": str(GA._log_path()),
            "note": "10s 内未见 GUI 套接字,详情查看 log;无显示环境(SSH 远程)无法拉起"}


@mcp.tool()
@tool_errors
def transport_status(conn_id: str) -> dict:
    """查看界面页面状态:插件类型、连接类型(conn_type: serial/ssh/tcp-*/udp)、
    连接状态、目标设备(target,终端页 SSH 模式为 ssh://user@host:port)、字符集、支持的操作"""
    page = _page(conn_id)
    pages = _gui_request("pages", {}).get("pages", [])
    for p in pages:
        if p["id"] == page:
            return p
    raise ToolError(f"GUI 页面不存在: {page}(现有 {len(pages)} 个)")


# ---------- 收发 ----------

@mcp.tool()
@tool_errors
def send(conn_id: str, text: str | None = None, hex: str | None = None,
         append_newline: bool = False) -> dict:
    """发送数据,内容会反映到界面:收发页填进发送框再点发送(输入框与 TX 日志都可见),
    终端页等同键盘逐字输入。

    text 支持 \\r\\n\\t\\x41 转义(与界面发送框一致);hex 接受 'AA BB'/'0xAA' 格式,
    发送控制字符(如 Ctrl+C)用 hex='03'。append_newline=True 时末尾补一个回车:
    终端页发 \\r(等同按一次 Enter,pty 行 discipline 转成单个换行;不会产生多余空行,
    交互式密码/read 提示场景安全),收发页仍补 \\r\\n(串口协议惯例)。"""
    return _gui_request("send", {
        "page": _page(conn_id), "text": text, "hex": hex, "append_newline": append_newline,
    })


@mcp.tool()
@tool_errors
def recv(conn_id: str, max_bytes: int = 8192, timeout: float = 1.0, peek: bool = False,
         clean: bool = False) -> dict:
    """读取界面页面的新数据(游标语义:只返回上次没读过的,不重复;与用户看到的界面同源)。

    timeout>0 时最多等这么久;peek=True 只看不动游标。
    clean=True 时把 ANSI/OSC 控制序列洗成可读文本(状态跨调用连续,请始终用同模式
    读取同一页面;peek+clean 为逐次近似)。hex 字段始终是原始字节。"""
    r = _gui_request("recv", {
        "page": _page(conn_id), "max_bytes": max_bytes, "timeout": timeout,
        "peek": peek, "clean": clean,
    }, timeout=timeout + 6.0)
    r["conn_id"] = conn_id
    return r


def _gui_wait(conn_id: str, pattern: str, timeout: float, is_regex: bool,
              idle: float | None = None, frame_success_on_end: bool = False) -> dict:
    """GUI 页面版 wait:轮询 gui recv,在累计的新文本里找 pattern;idle 为停稳判据。

    OSC 3008 帧支持(优先级高于 idle):认领本次命令帧后,以 end=uuid;exit=... 为
    权威结束边界,返回 exit 退出码;帧未结束前不做 idle 停稳判定。
    帧结束而 pattern 未出现时返回 matched=false + exit;
    frame_success_on_end=True(send_and_wait 的 pattern=None 路径)则帧结束即 matched=true。
    发送后 _OSC_GRACE 秒内未见帧起始 → 判定无 shell 集成,走 pattern/idle 老路径。"""
    rx = re.compile(pattern, re.M) if is_regex else None
    deadline = time.time() + timeout
    osc_deadline = time.time() + _OSC_GRACE
    acc = []
    last_change = time.time()
    last_len = 0
    seen = _FRAME_SEEN.setdefault(conn_id, set())
    if len(seen) > 1024:
        seen.clear()  # 只用于防旧帧误认领,大而化之定期清空
    adopted = None       # 本轮认领的命令帧 uuid
    frame_start = 0      # 帧起始(起始标记结束处)在累计文本中的偏移
    frame_open = False   # 已认领但尚未等到 end 标记
    while time.time() < deadline:
        r = _gui_request("recv", {"page": conn_id, "max_bytes": 65536, "timeout": 0.5},
                         timeout=6.0)
        if r["bytes"]:
            acc.append(r["text"])
        text = "".join(acc)

        # ---- OSC 帧扫描(整段重扫,幂等:认领过/见过的 uuid 不会再认领) ----
        if adopted is None and time.time() <= osc_deadline:
            for m in _OSC3008_RE.finditer(text):
                params = _osc_params(m.group(1))
                start_id, end_id = params.get("start"), params.get("end")
                if params.get("type") == "command" and start_id \
                        and adopted is None and start_id not in seen:
                    adopted = start_id
                    frame_start = m.end()
                    frame_open = True
                uid = start_id or end_id
                if uid and uid not in seen:
                    if adopted is not None and end_id == adopted:
                        return _frame_result(conn_id, text, frame_start, m.start(),
                                             params, rx, frame_success_on_end)
                    seen.add(uid)
        elif adopted is not None:
            # 帧运行中:重扫只找本轮的 end 标记
            for m in _OSC3008_RE.finditer(text):
                params = _osc_params(m.group(1))
                if params.get("end") == adopted:
                    return _frame_result(conn_id, text, frame_start, m.start(),
                                         params, rx, frame_success_on_end)

        # ---- pattern 匹配(pattern 存在时仍是首要结束条件) ----
        if rx is not None:
            m = rx.search(text)
            if m:
                out = {"matched": True, "match": m.group(0), "conn_id": conn_id,
                       "text": text, "bytes": len(text.encode())}
                if frame_open:
                    out["note"] = "pattern 命中提前返回;命令帧尚未结束,输出可能不完整"
                return out
        elif pattern in text:
            return {"matched": True, "match": pattern, "conn_id": conn_id,
                    "text": text, "bytes": len(text.encode())}

        # ---- idle 停稳(帧运行中不判定,帧边界优先) ----
        now = time.time()
        if idle is not None and not frame_open:
            if len(text) != last_len:
                last_len = len(text)
                last_change = now
            elif text and now - last_change >= idle:
                return {"matched": False, "reason": f"输出停稳 {idle}s,视为结束",
                        "conn_id": conn_id, "text": text, "bytes": len(text.encode())}
        time.sleep(0.05)
    tail = "".join(acc)[-1500:]
    out = {"matched": False, "conn_id": conn_id,
           "reason": f"{timeout}s 内未出现 {pattern!r}", "recent_tail": tail}
    if frame_open:
        out["note"] = "命令帧未结束,命令可能仍在运行(下次调用会跳过本帧)"
    return out


@mcp.tool()
@tool_errors
def wait_for(conn_id: str, pattern: str, timeout: float = 30.0, is_regex: bool = True) -> dict:
    """等界面页面的输出里出现 pattern(只在游标之后的新数据里找,历史绝不重复匹配),
    命中后消费全部新数据并返回。

    常用 pattern: shell 提示符 r'[$#] $'、登录 r'login:'、关键词 'READY'。
    matched=false 时带 recent_tail 便于判断板子状态。
    OSC 3008 集成的命令若先于 pattern 结束,立即返回 matched=false 并带 exit 退出码,不再傻等超时。"""
    return _gui_wait(_page(conn_id), pattern, timeout, is_regex)


@mcp.tool()
@tool_errors
def send_and_wait(conn_id: str, pattern: str | None = None, text: str | None = None,
                  hex: str | None = None, append_newline: bool = True,
                  timeout: float = 30.0, idle: float | None = 2.0,
                  is_regex: bool = True) -> dict:
    """在界面页面上发一条命令并等它执行完(最常用):发送走界面(人看得见),再等命令结束。

    - 有 OSC 3008 shell 集成:以命令帧边界为权威结束,返回 exit 退出码与去噪后的
      完整输出(frame=true),pattern 可省略,天然免疫回显/残留误匹配;
    - 无集成(串口板子等)自动回退:pattern 匹配,或 idle 输出停稳判据
      (pattern 省略时输出停稳 idle 秒即认为结束,适合输出长度未知的命令)
    - 命令本身要发 \\\\n 时,传 append_newline=False 并把 \\n 写进 text
    - append_newline=True(默认)在末尾补一个回车:终端页发 \\r 等同按一次 Enter
      (不会像 \\r\\n 那样经 pty icrnl 变成两个换行),收发页补 \\r\\n"""
    page = _page(conn_id)
    # 发送前排空残留字节并把其中帧 uuid 记入记忆:否则上一条被 pattern 提前返回、
    # 帧还开着的命令,其残留起始标记会被本轮误认领,拿到的是旧命令的输出
    try:
        leftover = _gui_request("recv", {"page": page, "max_bytes": 65536, "timeout": 0},
                                timeout=6.0)
        _memorize_osc(leftover.get("text", ""), _FRAME_SEEN.setdefault(page, set()))
    except (ToolError, ValueError, KeyError, TimeoutError, OSError):
        pass
    _gui_request("send", {
        "page": page, "text": text, "hex": hex, "append_newline": append_newline,
    })
    if pattern is None:
        if idle is None:
            raise ValueError("pattern 与 idle 至少给一个")
        # 永不匹配:帧边界(frame_success_on_end)或 idle 停稳
        return _gui_wait(page, "(?!)x", timeout, True, idle, frame_success_on_end=True)
    return _gui_wait(page, pattern, timeout, is_regex, idle)


# ---------- 终端屏幕 ----------

@mcp.tool()
@tool_errors
def screen(conn_id: str) -> dict:
    """看界面页面的当前屏幕:终端页返回 pyte 仿真屏幕(人眼所见,已去 ANSI 颜色/控制序列),
    收发页返回接收日志尾部。

    适合全屏程序(vim/htop/menu)和查看"看不见光标在哪"的场景;滚动的命令输出优先用 recv/send_and_wait。"""
    r = _gui_request("screen", {"page": _page(conn_id)})
    r["conn_id"] = conn_id
    return r


# ---------- 日志 ----------

@mcp.tool()
@tool_errors
def log_export(conn_id: str, path: str) -> dict:
    """把界面页面的日志导出到指定路径留档,作为调试证据。

    收发页导出完整收发日志(含 AI 与人发送的 TX 记录);终端页没有滚动历史,
    导出当前屏幕内容。"""
    r = _gui_request("log", {"page": _page(conn_id)})
    text = r.get("text", "")
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        raise ValueError(f"写入失败: {e}") from e
    out = {"exported": path, "conn_id": conn_id, "chars": len(text)}
    if r.get("note"):
        out["note"] = r["note"]
    return out


# ---------- 入口 ----------

def main():
    from .gui_autostart import maybe_autostart_gui, start_watchdog
    maybe_autostart_gui()  # OpenCode 启动时顺带把 GUI 拉起来(已在跑/被关闭/无显示则跳过)
    start_watchdog()       # 运行期自愈:GUI 掉线自动重拉(连续失败放弃,gui_restart 可复位)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
