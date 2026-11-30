# -*- coding: utf-8 -*-
"""GUI 内嵌本地控制服务:让 AI(经 MCP)像人一样操作已打开的界面

人机共享一份屏幕:
- AI 的发送走页面原有发送路径(收发页填进发送框再点发送,终端页等同键盘输入),界面上看得见;
- 接收数据通过每页的字节 Tap 缓冲按游标喂给 AI,人看到的界面不变;
- MCP 已是纯 GUI 模式:GUI 未运行时 AI 的操作直接报错(入口会自动拉起 GUI)。

协议:Unix 流式套接字,主路径 /tmp/dbg-assistant-gui-<uid>.sock,多实例按候选
路径依次占用(主路径 / -2 / -3 …,见 gui_client.socket_candidates),JSON 行请求/响应:
  {"id":1,"method":"pages"}            → {"id":1,"ok":true,"result":{...}}
  {"method":"send","params":{...}}     → {"ok":false,"error":"..."}
方法:pages / send / recv / screen / connect / new_page / close_page / log / ping
"""

import json
import os
import socket
import threading
import time

from PyQt6.QtCore import QObject, QThread, Qt, pyqtSignal, pyqtSlot

from .mcp.gui_client import gui_alive, socket_candidates

SOCKET_PATH = (os.environ.get("DEBUG_ASSISTANT_GUI_SOCK")
               or f"/tmp/dbg-assistant-gui-{os.getuid()}.sock")


class TapBuffer:
    """页面原始 RX 字节缓冲 + 游标(线程安全;主线程喂,控制线程读)

    游标语义与 MCP 无头连接一致:take 只返回上次没读过的字节。
    """

    CAP = 2 * 1024 * 1024
    TRIM = 512 * 1024

    def __init__(self):
        self._lock = threading.Lock()
        self._buf = bytearray()
        self._base = 0
        self._cursor = 0

    def feed(self, data: bytes):
        with self._lock:
            self._buf += data
            if len(self._buf) > self.CAP:
                cut = self.TRIM
                del self._buf[:cut]
                self._base += cut
                if self._cursor < self._base:
                    self._cursor = self._base

    def pending(self) -> int:
        with self._lock:
            return len(self._buf) - (self._cursor - self._base)

    def take(self, max_bytes: int) -> bytes:
        with self._lock:
            idx = self._cursor - self._base
            data = bytes(self._buf[idx:idx + max_bytes])
            self._cursor += len(data)
            return data

    def peek(self, max_bytes: int) -> bytes:
        with self._lock:
            idx = self._cursor - self._base
            return bytes(self._buf[idx:idx + max_bytes])


class _Marshaler(QObject):
    """把控制线程的调用排队到主线程执行(读屏/改 UI 必须在主线程)"""

    jobs = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.jobs.connect(self._run, Qt.ConnectionType.QueuedConnection)

    @pyqtSlot(object)
    def _run(self, job):
        fn, box, done = job
        try:
            box["result"] = fn()
        except Exception as e:  # noqa: BLE001 - 错误原样回传给 AI
            box["error"] = f"{type(e).__name__}: {e}"
        finally:
            done.set()


class GuiIpcServer:
    """监听本地套接字,把 MCP 的请求分发到 GUI 页面"""

    def __init__(self, window, path: str = None):
        self.window = window
        self.path = path or SOCKET_PATH  # start() 成功后更新为实际绑定路径
        self._candidates = [path] if path else socket_candidates()
        self._marshaler = _Marshaler()   # 必须在主线程创建
        self._sock: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._stop = threading.Event()

    # ---------- 生命周期 ----------

    def start(self):
        """绑定控制套接字并接受连接;多开时依次占用候选路径

        候选路径上已有存活实例(可连)则跳过;陈旧残留(文件在但连不上)接管;
        并发抢占导致 bind 失败同样换下一个。全部候选被占才抛 OSError
        (main_window 兜底静默跳过 IPC)。
        """
        last_err = None
        self._stop.clear()  # 支持停止后再次启动
        for p in self._candidates:
            if os.path.exists(p):
                try:
                    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    probe.settimeout(0.3)
                    probe.connect(p)
                    probe.close()
                    continue  # 活实例占用:试下一个候选
                except OSError:
                    pass
                try:
                    os.unlink(p)  # 陈旧残留:接管该路径
                except OSError:
                    pass
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.bind(p)
            except OSError as e:
                last_err = e
                sock.close()
                continue
            self._sock = sock
            self.path = p
            os.chmod(self.path, 0o600)
            self._sock.listen(4)
            self._sock.settimeout(0.5)
            self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True, name="gui-ipc")
            self._accept_thread.start()
            return
        raise OSError(f"控制套接字候选路径全部被占用: {', '.join(self._candidates)}"
                      f"(最后错误: {last_err})")

    def stop(self):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
            try:
                os.unlink(self.path)  # 只清理自己绑定的路径,不动其他实例的
            except OSError:
                pass

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket):
        conn.settimeout(30)
        buf = b""
        while not self._stop.is_set():
            try:
                data = conn.recv(65536)
            except socket.timeout:
                break
            except OSError:
                break
            if not data:
                break
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line.strip():
                    continue
                resp = self._dispatch_line(line)
                try:
                    conn.sendall(json.dumps(resp, ensure_ascii=False).encode() + b"\n")
                except OSError:
                    return

    def _dispatch_line(self, line: bytes) -> dict:
        rid = None
        try:
            req = json.loads(line)
            rid = req.get("id")
            result = self.dispatch(req.get("method", ""), req.get("params") or {})
            return {"id": rid, "ok": True, "result": result}
        except Exception as e:  # noqa: BLE001
            return {"id": rid, "ok": False, "error": str(e)}

    # ---------- 方法分发 ----------

    def dispatch(self, method: str, params: dict):
        handlers = {
            "ping": lambda _: {"pong": True, "gui": True},
            "pages": self._pages,
            "send": self._send,
            "recv": self._recv,
            "screen": self._screen,
            "connect": self._connect,
            "new_page": self._new_page,
            "close_page": self._close_page,
            "log": self._log,
        }
        fn = handlers.get(method)
        if fn is None:
            raise ValueError(
                f"未知方法: {method!r}(pages/send/recv/screen/connect/new_page/close_page/log/ping)")
        return fn(params)

    # ---- 页面枚举(主线程) ----

    def _entries(self):
        """(page, title) 列表;window 需实现 ipc_entries()"""
        return self.window.ipc_entries()

    def _pages(self, params: dict) -> dict:
        def read():
            out = []
            for i, (page, title) in enumerate(self._entries()):
                info = self._page_info(page)
                info["id"] = f"gui:{i}"
                info["title"] = title
                out.append(info)
            return {"pages": out}

        return self._on_main(read)

    def _page_info(self, page) -> dict:
        key = getattr(page, "plugin_key", "?")
        info = {"id": "", "title": "", "plugin": key, "connected": False,
                "conn_type": "", "target": "", "charset": "utf-8", "supported": []}
        conn_attr = getattr(page, "is_connected", None)
        if conn_attr is not None:  # 页面上是 property
            info["connected"] = bool(conn_attr() if callable(conn_attr) else conn_attr)
        info["target"] = page.current_device() if hasattr(page, "current_device") else ""
        if hasattr(page, "do_send"):  # 收发页
            info.update(charset=getattr(page, "rx_encoding", "utf-8"),
                        conn_type="serial" if page._is_serial_mode() else page._net_mode(),
                        supported=["send", "recv", "screen"])
        elif hasattr(page, "send_bytes"):  # 终端页
            combo = getattr(page, "conn_type_combo", None)
            info.update(charset="utf-8",
                        conn_type="ssh" if combo is not None and combo.currentIndex() == 1 else "serial",
                        supported=["send", "recv", "screen"])
        return info

    # ---- 发送(主线程,走页面原有发送路径 → 界面可见) ----

    def _send(self, params: dict) -> dict:
        page = self._find_page(params.get("page"))
        text, hex_ = params.get("text"), params.get("hex")
        append_newline = bool(params.get("append_newline", False))
        if (text is None) == (hex_ is None):
            raise ValueError("text 和 hex 必须二选一")

        def do():
            from .hex_utils import parse_hex_text, to_hex_display
            if hasattr(page, "send_bytes"):  # 终端页:等同键盘输入
                if not page.is_connected:
                    raise ValueError("终端页未连接")
                data = parse_hex_text(hex_) if hex_ is not None else text.encode("utf-8")
                if append_newline:
                    # 键盘 Enter 语义:只发 \r(人手按键同款)。不能发 \r\n——SSH pty 的
                    # icrnl 会把 \r 转成 \n,\r\n 即两个换行,残留的那个会被下一次交互式
                    # read -rs/sudo 密码提示立刻吃掉(空密码),报错还指向别处,极难排查
                    data += b"\r"
                page.send_bytes(data)
                return {"sent": len(data), "note": "字节已按键盘输入写入连接"}
            if hasattr(page, "do_send"):  # 收发页:填发送框再点发送,输入框与 TX 日志都可见
                if not page.is_connected:
                    raise ValueError("收发页未连接")
                before = page.tx_count
                if hex_ is not None:
                    page.tx_hex_radio.setChecked(True)
                    page.send_edit.setPlainText(to_hex_display(parse_hex_text(hex_)))
                else:
                    page.tx_hex_radio.setChecked(False)
                    page.send_edit.setPlainText(text)
                page.newline_check.setChecked(append_newline)
                page.escape_check.setChecked(hex_ is None)  # AI 文本走界面同一套转义解析
                page.do_send()
                sent = page.tx_count - before
                if sent > 0 and not page.timestamp_check.isChecked():
                    # 界面默认不回显 TX 行;AI 的指令必须留在界面日志里供人查看,
                    # 补一行与界面格式一致的 TX 记录(勾了时间戳模式时 do_send 已回显,不重复)
                    line = page._log_prefix("TX", page.tx_encoding, "") + page.send_edit.toPlainText()
                    page._append_receive(line)
                return {"sent": sent,
                        "note": "内容已填入发送框并按界面当前设置发送"}
            raise ValueError("该页面类型暂不支持远程发送(仅收发/终端页)")

        return self._on_main(do)

    # ---- 连接开关(主线程,等同按"打开/关闭连接"按钮) ----

    def _connect(self, params: dict) -> dict:
        page = self._find_page(params.get("page"))
        target_open = bool(params.get("open", True))
        device = params.get("device")
        conn_type = params.get("conn_type")  # "serial" | "ssh"(仅终端页有连接类型)
        ssh = {k: params.get(k) for k in ("host", "port", "user", "password")}

        def do():
            toggle = getattr(page, "toggle_port", None) or getattr(page, "toggle_conn", None)
            if toggle is None:
                raise ValueError("该页面类型不支持连接开关")
            # 终端页:远程切换串口/SSH 模式并填 SSH 凭据(等同人在界面上选择与输入)
            combo = getattr(page, "conn_type_combo", None)
            if combo is not None and conn_type is not None:
                want = 1 if str(conn_type).lower() == "ssh" else 0
                if combo.currentIndex() != want:
                    if bool(page.is_connected):
                        toggle()  # 换模式先断开旧连接
                    combo.setCurrentIndex(want)
            if combo is not None and combo.currentIndex() == 1:
                for key, attr in (("host", "ssh_host_edit"), ("port", "ssh_port_edit"),
                                  ("user", "ssh_user_edit"), ("password", "ssh_pass_edit")):
                    widget = getattr(page, attr, None)
                    if widget is not None and ssh.get(key) is not None:
                        widget.setText(str(ssh[key]))
            connected = bool(page.is_connected)
            current = page.current_device() if hasattr(page, "current_device") else None
            need_switch = device is not None and hasattr(page, "port_combo") and device != current
            if connected and need_switch:
                toggle()  # 换设备先断开旧连接
                connected = False
            if need_switch:
                idx = page.port_combo.findData(device)
                if idx < 0:
                    page.port_combo.addItem(device, device)  # 不在列表里(如新插入/伪终端)则补进去
                    idx = page.port_combo.count() - 1
                page.port_combo.setCurrentIndex(idx)
            if connected != target_open:
                toggle()
            info = self._page_info(page)
            info["id"] = params.get("page")
            return info

        return self._on_main(do)

    # ---- 新建标签页(主线程,等同人点加号选插件) ----

    def _new_page(self, params: dict) -> dict:
        key = params.get("plugin")

        def do():
            from . import plugins
            plist = plugins.all_plugins()
            if key:
                plugin = next((p for p in plist if p.key == key), None)
                if plugin is None:
                    raise ValueError(f"未知插件: {key!r}(可选: {sorted(p.key for p in plist)})")
            else:
                plugin = plist[0]
            page = self.window.add_page(plugin)
            info = self._page_info(page)
            for i, (pg, title) in enumerate(self._entries()):
                if pg is page:
                    info["id"] = f"gui:{i}"
                    info["title"] = title
            info["hint"] = "send/recv/wait_for/screen/log_export 都用这个 gui: id"
            return info

        return self._on_main(do)

    # ---- 删除标签页(主线程,等同人点标签上的 ×;AI 远程关闭免确认弹窗) ----

    def _close_page(self, params: dict) -> dict:
        page = self._find_page(params.get("page"))
        pid = params.get("page")

        def do():
            entries = self._entries()
            index = next((i for i, (pg, _) in enumerate(entries) if pg is page), None)
            if index is None:
                raise ValueError(f"页面不存在: {pid}")
            title = entries[index][1]
            connected = bool(getattr(page, "is_connected", False))
            self.window.close_tab(index, confirm=False)  # 连接随 shutdown 自动断开
            return {"closed": pid, "title": title, "had_connection": connected,
                    "remaining": len(self._entries())}

        return self._on_main(do)

    # ---- 接收(控制线程轮询 Tap,不占主线程) ----

    def _scrub_bytes(self, page, data: bytes, fresh: bool = False) -> str:
        """clean 模式:字节流 -> 可读文本(洗掉 ANSI/OSC 控制序列)。
        take 路径用页面级持久 scrubber(跨包序列状态连续);
        peek 不消费游标,不能推进共享状态机,每次用全新 scrubber 近似处理。"""
        from .terminal import _LogScrubber
        enc = getattr(page, "rx_encoding", None) or "utf-8"
        if fresh:
            return _LogScrubber(enc).feed(data)
        sc = getattr(page, "_mcp_scrubber", None)
        if sc is None:
            sc = _LogScrubber(enc)
            page._mcp_scrubber = sc
        return sc.feed(data)

    def _recv(self, params: dict) -> dict:
        page = self._find_page(params.get("page"))
        tap = getattr(page, "tap", None)
        if tap is None:
            raise ValueError("该页面不支持数据读取(仅收发/终端页)")
        max_bytes = int(params.get("max_bytes", 8192))
        timeout = float(params.get("timeout", 1.0))
        peek = bool(params.get("peek", False))
        clean = bool(params.get("clean", False))
        deadline = time.time() + max(0.0, timeout)
        while tap.pending() == 0 and time.time() < deadline:
            time.sleep(0.03)
        data = tap.peek(max_bytes) if peek else tap.take(max_bytes)
        charset = getattr(page, "rx_encoding", None) or "utf-8"
        text = self._scrub_bytes(page, data, fresh=peek) if clean \
            else data.decode(charset, errors="replace")
        return {
            "text": text,
            "hex": data.hex(" ").upper(),
            "bytes": len(data),
            "pending": tap.pending(),
        }

    # ---- 屏幕(主线程读 pyte/日志框) ----

    def _screen(self, params: dict) -> dict:
        page = self._find_page(params.get("page"))

        def read():
            if hasattr(page, "screen"):  # 终端页:pyte 仿真屏幕,人眼所见
                lines = [line.rstrip() for line in page.screen.display]
                while lines and not lines[-1]:
                    lines.pop()
                return {"text": "\n".join(lines),
                        "size": f"{page.screen.columns}x{page.screen.lines}"}
            if hasattr(page, "receive_edit"):  # 收发页:接收日志尾部
                text = page.receive_edit.toPlainText()
                tail = "\n".join(text.splitlines()[-40:])
                return {"text": tail, "size": "rx_tail"}
            raise ValueError("该页面类型暂不支持读屏(仅收发/终端页)")

        return self._on_main(read)

    # ---- 日志导出(主线程读完整日志框;MCP 侧落盘) ----

    def _log(self, params: dict) -> dict:
        page = self._find_page(params.get("page"))

        def read():
            if hasattr(page, "receive_edit"):  # 收发页:完整收发日志(含 TX 回显行)
                return {"text": page.receive_edit.toPlainText()}
            if hasattr(page, "screen"):  # 终端页:没有滚动历史,给当前屏幕
                lines = [line.rstrip() for line in page.screen.display]
                while lines and not lines[-1]:
                    lines.pop()
                return {"text": "\n".join(lines),
                        "note": "终端页没有滚动历史日志,以上为当前屏幕;持续留档请在界面勾选「记录」"}
            raise ValueError("该页面类型暂不支持导出日志(仅收发/终端页)")

        return self._on_main(read)

    # ---- 辅助 ----

    def _find_page(self, pid: str):
        if not pid or not pid.startswith("gui:"):
            raise ValueError(f"GUI 页面 id 应为 'gui:<序号>',收到: {pid!r}(用 transport_list 查询)")
        try:
            index = int(pid.split(":", 1)[1])
        except ValueError as e:
            raise ValueError(f"页面序号非法: {pid!r}") from e
        entries = self._on_main(self._entries)
        if index >= len(entries):
            raise ValueError(f"页面不存在: {pid}(共 {len(entries)} 个页面)")
        return entries[index][0]

    def _on_main(self, fn, timeout: float = 5.0):
        """控制线程 → 主线程执行 fn;GUI 事件循环停转时超时报错"""
        if QThread.currentThread() is self.window.thread():
            return fn()  # 已在主线程(测试直调)
        box, done = {}, threading.Event()
        self._marshaler.jobs.emit((fn, box, done))
        if not done.wait(timeout):
            raise TimeoutError("GUI 主线程 5s 内未响应(界面可能被模态对话框阻塞)")
        if "error" in box:
            raise RuntimeError(box["error"])
        return box.get("result")


def gui_socket_available(path: str = None) -> bool:
    """GUI 是否在运行(套接字可连;不指定路径时任一存活实例即可)"""
    return gui_alive(path)
