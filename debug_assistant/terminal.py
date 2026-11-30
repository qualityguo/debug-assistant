# -*- coding: utf-8 -*-
"""终端页面:可装载插件,串口 / SSH 两种连接的交互终端(完整 ANSI 终端仿真)

- 左侧连接栏:串口模式与收发页连接组完全一致;SSH 模式为主机/端口/用户/密码四行
- 右侧黑色终端:pyte 全功能终端仿真(颜色/光标/清屏/光标定位),
  键入逐键即时发送(Ctrl+C 中断、Tab 补全、方向键调历史),支持多实例
- 右上角「记录」:勾选后把收到的输出整理成可读文本写入所选文件
  (自动洗掉 ANSI 转义/OSC 等控制序列,颜色/光标移动等不落盘),串口 / SSH 均可用
"""

import codecs
import html as _html
import socket

import paramiko
import pyte
import serial
import serial.tools.list_ports

from PyQt6.QtCore import QEvent, QSettings, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QFontDatabase, QIntValidator
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .send_receive import (
    BAUD_RATES,
    DATA_BITS,
    FLOW_CONTROL,
    PARITY,
    STOP_BITS,
    PortCombo,
    _make_check_png,
    report_page_error,
)
from .worker import SerialWorker

# xterm 经典 16 色:pyte 命名色 -> CSS(256 色在 pyte 里已是 rrggbb 十六进制串)
DEFAULT_FG = "#e5e5e5"   # 终端默认前景:浅灰
DEFAULT_BG = "#000000"   # 终端默认背景:黑
CURSOR_BG = "#d8dee9"    # 光标块:浅灰底黑字
CURSOR_FG = "#101418"
CURSOR_BLINK_MS = 530    # 光标闪烁周期(xterm 经典值)
PALETTE = {
    "black": "#000000", "red": "#cd0000", "green": "#00cd00", "brown": "#cdcd00",
    "blue": "#0000ee", "magenta": "#cd00cd", "cyan": "#00cdcd", "white": "#e5e5e5",
    "brightblack": "#7f7f7f", "brightred": "#ff0000", "brightgreen": "#00ff00",
    "brightbrown": "#ffff00", "brightblue": "#5c5cff", "brightmagenta": "#ff00ff",
    "brightcyan": "#00ffff", "brightwhite": "#ffffff",
}


class _LogScrubber:
    """终端字节流 -> 可读文本:洗掉 ANSI 转义/OSC 等控制序列,供「记录」落盘

    只保留可见文字、换行与制表符;颜色码、光标移动、清屏、OSC(shell 集成长串)、
    响铃、\r 等显示专用字符全部去除。序列可能被任意分片(如 OSC 长串跨包),
    所以用状态机跨包跟踪,不依赖正则一次匹配。
    """

    _GROUND, _ESC, _CSI, _ESC_INT, _OSC, _OSC_ESC = range(6)

    def __init__(self, encoding: str = "utf-8"):
        self._decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
        self._state = self._GROUND

    def feed(self, data: bytes) -> str:
        text = self._decoder.decode(data)
        if self._state == self._GROUND and "\x1b" not in text:
            # 快路径:纯文本块,直接滤控制符
            return "".join(c for c in text
                           if c in "\n\t" or (c >= " " and c != "\x7f"))
        out = []
        for ch in text:
            self._step(ch, out)
        return "".join(out)

    def _step(self, ch: str, out: list):
        state = self._state
        if state == self._GROUND:
            if ch == "\x1b":
                self._state = self._ESC
            elif ch in "\n\t":
                out.append(ch)
            elif ch >= " " and ch != "\x7f":
                out.append(ch)
            # \r 及其余 C0 丢弃:日志按行读,\r 只会造成行尾杂符/回写覆盖
        elif state == self._ESC:
            if ch == "[":
                self._state = self._CSI
            elif ch == "]":
                self._state = self._OSC
            elif "\x20" <= ch <= "\x2f":
                self._state = self._ESC_INT  # ESC ( B 等带中间字节的序列
            elif "\x30" <= ch <= "\x7e":
                self._state = self._GROUND   # ESC M / ESC 7 等单字节序列
            elif ch == "\x1b":
                pass                         # 连续 ESC,继续等待
            else:                            # 其他控制符打断了序列:重新处理该字符
                self._state = self._GROUND
                self._step(ch, out)
        elif state == self._CSI:
            if ch == "\x1b":
                self._state = self._ESC
            elif "\x40" <= ch <= "\x7e":
                self._state = self._GROUND   # 终止字节,序列结束
            elif ch < " ":
                self._state = self._GROUND   # 控制符打断畸形序列:重新处理
                self._step(ch, out)
            # 参数/中间字节(0x20~0x3f)继续吞
        elif state == self._ESC_INT:
            if "\x30" <= ch <= "\x7e":
                self._state = self._GROUND
            elif ch == "\x1b":
                self._state = self._ESC
        elif state == self._OSC:
            if ch == "\x07":
                self._state = self._GROUND   # BEL 终止
            elif ch == "\x1b":
                self._state = self._OSC_ESC  # 可能是 ST(ESC \)
        elif state == self._OSC_ESC:
            if ch == "\\":
                self._state = self._GROUND   # ST,OSC 结束
            elif ch == "\x1b":
                pass                         # 仍是 ESC,继续等
            elif ch == "[":
                self._state = self._CSI      # OSC 被 CSI 打断
            else:
                self._state = self._OSC      # 不是 ST,回到 OSC 继续


def _color(value: str, fallback: str) -> str:
    """pyte 颜色值转 CSS:命名色查表,'rrggbb' 加 #,已是 '#rrggbb' 原样返回,default 用终端默认色"""
    if not value or value == "default":
        return fallback
    if value in PALETTE:
        return PALETTE[value]
    if value.startswith("#"):
        return value
    if len(value) == 6:
        try:
            int(value, 16)
            return "#" + value
        except ValueError:
            pass
    return fallback


class TerminalView(QTextEdit):
    """黑色终端显示框:显示由页面喂入的仿真画面,键盘逐键转成 bytes 发出

    终端约定:Ctrl+C 是中断信号不是复制——复制走 Ctrl+Shift+C / 右键菜单,
    粘贴走 Ctrl+V(内容里的换行统一转成回车再发出)。
    """

    key_input = pyqtSignal(bytes)  # 一段按键要发往设备的字节
    size_changed = pyqtSignal()    # 尺寸变化(页面据此重算行列并通知远端 pty)

    KEY_BYTES = {
        Qt.Key.Key_Return: b"\r", Qt.Key.Key_Enter: b"\r",
        Qt.Key.Key_Backspace: b"\x7f", Qt.Key.Key_Tab: b"\t",
        Qt.Key.Key_Backtab: b"\x1b[Z",  # Shift+Tab:readline 反向补全
        Qt.Key.Key_Escape: b"\x1b",
        Qt.Key.Key_Up: b"\x1b[A", Qt.Key.Key_Down: b"\x1b[B",
        Qt.Key.Key_Right: b"\x1b[C", Qt.Key.Key_Left: b"\x1b[D",
        Qt.Key.Key_Home: b"\x1b[H", Qt.Key.Key_End: b"\x1b[F",
        Qt.Key.Key_Delete: b"\x1b[3~", Qt.Key.Key_PageUp: b"\x1b[5~",
        Qt.Key.Key_PageDown: b"\x1b[6~",
        Qt.Key.Key_F1: b"\x1bOP", Qt.Key.Key_F2: b"\x1bOQ",
        Qt.Key.Key_F3: b"\x1bOR", Qt.Key.Key_F4: b"\x1bOS",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("terminal_view")
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setAcceptRichText(False)
        self.setAcceptDrops(False)
        self.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)  # 行宽由仿真器按窗宽决定,不再二次折行
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.setStyleSheet(
            "QTextEdit#terminal_view {background:#000000; color:#e5e5e5;"
            f"border:1px solid {theme.colors()['input_border']};"
            "border-radius:6px; padding:4px;}")

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.size_changed.emit()

    def event(self, ev):
        # QWidget::event 会把 Tab/Backtab 转成焦点跳转(黑框外有其他可聚焦控件时按 Tab
        # 会把焦点跳走,按键根本到不了 keyPressEvent)——这里拦在焦点导航之前,
        # 让 Tab 永远作为终端输入发给设备
        if ev.type() == QEvent.Type.KeyPress and ev.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(ev)
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        key, mods, text = ev.key(), ev.modifiers(), ev.text()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if ctrl and shift and key == Qt.Key.Key_C:  # 复制选中内容
            self.copy()
            return
        if ctrl and key == Qt.Key.Key_V:  # 粘贴(Ctrl+Shift+V 同)
            self.paste_to_device()
            return
        if ctrl and not shift and Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            self.key_input.emit(bytes([key - Qt.Key.Key_A + 1]))  # Ctrl+C->0x03 等控制字符
            return
        if key in self.KEY_BYTES:
            self.key_input.emit(self.KEY_BYTES[key])
            return
        if text and not ctrl and not (mods & Qt.KeyboardModifier.MetaModifier):
            self.key_input.emit(text.encode("utf-8"))
            return
        super().keyPressEvent(ev)  # 单独的修饰键等其余按键走默认处理

    def paste_to_device(self):
        text = QApplication.clipboard().text()
        if text:
            data = text.replace("\r\n", "\r").replace("\n", "\r").encode("utf-8")
            self.key_input.emit(data)

    def contextMenuEvent(self, ev):
        menu = QMenu(self)
        menu.addAction("复制", self.copy)
        menu.addAction("粘贴", self.paste_to_device)
        menu.addSeparator()
        menu.addAction("清屏", self.clear)
        menu.exec(ev.globalPos())


class SshWorker(QThread):
    """SSH 后台线程:连接、认证、打开 shell,读循环在线程内,写由主线程调用"""

    data_received = pyqtSignal(bytes)
    established = pyqtSignal()
    error_occurred = pyqtSignal(str)

    def __init__(self, host, port, user, password, cols, rows, parent=None):
        super().__init__(parent)
        self._host, self._port = host, port
        self._user, self._password = user, password
        self._cols, self._rows = cols, rows
        self._client = None
        self._channel = None
        self._running = True

    def run(self):
        try:
            client = paramiko.SSHClient()
            # 调试工具面对的是自己的设备:首次连接直接接受主机指纹
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(self._host, port=self._port, username=self._user,
                           password=self._password, timeout=10,
                           allow_agent=False, look_for_keys=False)
            self._channel = client.invoke_shell(term="xterm",
                                                width=self._cols, height=self._rows)
            self._channel.settimeout(0.1)  # 读循环短超时轮询,便于及时响应停止
            self._client = client
        except Exception as e:
            if self._running:
                self.error_occurred.emit(str(e) or e.__class__.__name__)
            self._cleanup()
            return
        self.established.emit()
        while self._running:
            try:
                data = self._channel.recv(4096)
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                break
            if not data:
                break  # 远端正常关闭
            self.data_received.emit(bytes(data))
        if self._running:
            self.error_occurred.emit("远程主机关闭了连接")
        self._cleanup()

    def write(self, data: bytes):
        ch = self._channel
        if ch is not None:
            try:
                ch.sendall(data)
            except OSError:
                pass

    def resize(self, cols: int, rows: int):
        ch = self._channel
        if ch is not None:
            try:
                ch.resize_pty(width=cols, height=rows)
            except (OSError, paramiko.SSHException):
                pass

    def stop(self):
        self._running = False
        cl = self._client  # 立即关连接,打断阻塞中的 connect/recv,线程尽快退出
        if cl is not None:
            try:
                cl.close()
            except Exception:
                pass

    def _cleanup(self):
        ch, self._channel = self._channel, None
        cl, self._client = self._client, None
        if ch is not None:
            try:
                ch.close()
            except OSError:
                pass
        if cl is not None:
            try:
                cl.close()
            except Exception:
                pass


class TerminalPage(QWidget):
    """终端页面:左连接右终端,串口 / SSH 双模式,可多实例(每标签独立连接)"""

    status_message = pyqtSignal(str, int)  # 临时提示(消息, 毫秒),由标签壳转发到状态栏

    RENDER_DELAY_MS = 16   # 渲染合并:突发数据只画最后一帧
    RESIZE_DELAY_MS = 150  # 拖动窗口停止后再重算行列,避免连续重排

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ser = None
        self.worker = None        # 串口后台读线程(SerialWorker)
        self.ssh = None           # SshWorker,None 表示未连接
        self._log_file = None     # 「记录」勾选时打开的可读文本日志文件
        self._scrubber = _LogScrubber()  # 记录用:字节流 -> 可读文本
        self._last_port_count = None  # 上次扫描到的串口数量,用于去重提示
        self._ever_data = False   # 本次打开以来是否收到过数据(决定空态提示)
        self._last_target = None  # 上次连接目标(串口@波特率 / ssh://user@host:port);同目标重连保留画面
        self._cursor_visible = True  # 闪烁光标当前相位
        self._last_render_lines = None  # 上一帧渲染的行数(回看锚定用)
        self.settings = QSettings("debug-assistant", "debug-assistant")

        # HistoryScreen:滚出屏幕顶部的行进入 history.top(带样式),终端从此可上滚回看;
        # reset() 会连 history 一起清,与"换目标才清屏"的语义一致
        self.screen = pyte.HistoryScreen(80, 24, history=2000)
        self.stream = pyte.ByteStream()
        self.stream.attach(self.screen)
        from .ipc import TapBuffer
        self.tap = TapBuffer()  # AI 远程读取的原始 RX 字节流(人机共享屏幕)

        self._build_ui()
        self.refresh_ports()
        self._restore_ssh_settings()

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.timeout.connect(self.render_screen)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self.apply_term_size)
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(CURSOR_BLINK_MS)
        self._cursor_timer.timeout.connect(self._blink_cursor)

    @property
    def is_connected(self) -> bool:
        """串口或 SSH 连接是否打开(标签壳关闭标签前据此弹确认)"""
        return self.ser is not None or self.ssh is not None

    # ---------- UI ----------

    def _build_ui(self):
        self.setStyleSheet(theme.page_qss(_make_check_png()))
        body = QHBoxLayout(self)
        body.setContentsMargins(12, 2, 12, 12)  # 顶部紧贴标签栏,故上边距小于其余三边
        body.setSpacing(12)
        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_terminal_pane(), stretch=1)

    def _build_sidebar(self):
        """左侧设置栏:仅连接组;窗口过矮时滚动,不挤压控件"""
        side = QWidget()
        side.setFixedWidth(230)  # 固定宽度:窗口变窄时压缩的是右侧终端区
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner_lay = QVBoxLayout(inner)
        inner_lay.setContentsMargins(0, 0, 0, 0)
        inner_lay.setSpacing(4)
        inner_lay.addWidget(self._build_connection_group())
        inner_lay.addStretch()
        scroll.setWidget(inner)
        lay.addWidget(scroll)
        return side

    def _build_terminal_pane(self):
        """右侧终端区:顶部一条「记录」,下面是黑色终端框"""
        pane = QWidget()
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        bar = QHBoxLayout()
        self.record_check = QCheckBox("记录")
        self.record_check.setToolTip("把终端收到的输出整理成可读文本保存到文件"
                                     "(自动去除 ANSI 颜色/控制序列)")
        self.record_check.toggled.connect(self.on_record_toggled)
        bar.addStretch()
        bar.addWidget(self.record_check)
        lay.addLayout(bar)

        self.terminal = TerminalView()
        self.terminal.key_input.connect(self.send_bytes)
        self.terminal.size_changed.connect(lambda: self._resize_timer.start())
        lay.addWidget(self.terminal, stretch=1)
        return pane

    def _build_connection_group(self):
        box = QGroupBox("连接")
        grid = QGridLayout(box)
        grid.setVerticalSpacing(2)

        # ---- 第一行:连接类型下拉框 ----
        self.conn_type_combo = QComboBox()
        self.conn_type_combo.addItems(["串口", "SSH"])
        self.conn_type_combo.currentIndexChanged.connect(self._apply_conn_mode)

        self.port_combo = PortCombo(refresh=self.refresh_ports, popup_width=300)

        self.baud_combo = QComboBox()
        self.baud_combo.addItems(BAUD_RATES)
        self.baud_combo.setCurrentText("115200")

        self.databit_combo = QComboBox()
        for text, _ in DATA_BITS:
            self.databit_combo.addItem(text)
        self.databit_combo.setCurrentText("8")

        self.stopbit_combo = QComboBox()
        for text, _ in STOP_BITS:
            self.stopbit_combo.addItem(text)

        self.parity_combo = QComboBox()
        for text, _ in PARITY:
            self.parity_combo.addItem(text)

        self.flow_combo = QComboBox()
        for text, _, _ in FLOW_CONTROL:
            self.flow_combo.addItem(text)

        # 与收发页一致:显式压低最小宽度,超长串口描述在框内截断
        for combo in (self.port_combo, self.baud_combo, self.databit_combo,
                      self.stopbit_combo, self.parity_combo, self.flow_combo):
            combo.setMinimumWidth(104)

        # ---- 串口参数子面板(与收发页完全一致) ----
        self.serial_widget = QWidget()
        serial_grid = QGridLayout(self.serial_widget)
        serial_grid.setContentsMargins(0, 0, 0, 0)
        serial_grid.setVerticalSpacing(2)
        for row, (title, widget) in enumerate([
            ("波特率", self.baud_combo),
            ("数据位", self.databit_combo),
            ("停止位", self.stopbit_combo),
            ("校验位", self.parity_combo),
            ("流控", self.flow_combo),
        ], start=0):
            serial_grid.addWidget(QLabel(title), row, 0)
            serial_grid.addWidget(widget, row, 1)
        serial_grid.setColumnStretch(1, 1)

        # ---- SSH 参数子面板 ----
        self.ssh_host_edit = QLineEdit("127.0.0.1")
        self.ssh_port_edit = QLineEdit("22")
        self.ssh_port_edit.setValidator(QIntValidator(1, 65535, self))
        self.ssh_user_edit = QLineEdit("root")
        self.ssh_pass_edit = QLineEdit()
        self.ssh_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)  # 密文显示
        self.ssh_pass_edit.setPlaceholderText("密码")

        self.ssh_widget = QWidget()
        ssh_grid = QGridLayout(self.ssh_widget)
        ssh_grid.setContentsMargins(0, 0, 0, 0)
        ssh_grid.setVerticalSpacing(2)
        for row, (title, widget) in enumerate([
            ("主机", self.ssh_host_edit),
            ("端口", self.ssh_port_edit),
            ("用户", self.ssh_user_edit),
            ("密码", self.ssh_pass_edit),
        ], start=0):
            ssh_grid.addWidget(QLabel(title), row, 0)
            ssh_grid.addWidget(widget, row, 1)
        ssh_grid.setColumnStretch(1, 1)

        self.open_btn = QPushButton("打开")
        self.open_btn.setObjectName("primary")
        self.open_btn.clicked.connect(self.toggle_conn)

        self.status_label = QLabel("● 已关闭")
        self.status_label.setStyleSheet(theme.pill(False))

        grid.addWidget(QLabel("连接"), 0, 0)
        grid.addWidget(self.conn_type_combo, 0, 1)
        grid.addWidget(self.port_combo, 1, 0, 1, 2)
        grid.addWidget(self.serial_widget, 2, 0, 1, 2)
        grid.addWidget(self.ssh_widget, 2, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        # 弹性空行:SSH 行数少,由它吃掉多余高度,把状态/打开按钮推到最底部
        self.ssh_filler = QWidget()
        policy = self.ssh_filler.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Policy.Expanding)
        self.ssh_filler.setSizePolicy(policy)
        self.ssh_filler.setVisible(False)
        grid.addWidget(self.ssh_filler, 3, 0, 1, 2)
        grid.addWidget(self.status_label, 4, 0, 1, 2)
        grid.addWidget(self.open_btn, 5, 0, 1, 2)

        self.ssh_widget.setVisible(False)
        self._apply_conn_mode()
        # 以串口模式(行数最多)的推荐高度锁定连接栏最小高度,
        # 切到 SSH 模式时高度不变,避免左栏抖动
        box.setMinimumHeight(box.sizeHint().height())
        return box

    # ---------- 连接方式切换 ----------

    def _apply_conn_mode(self):
        """连接类型切换:显示对应参数面板"""
        if not hasattr(self, "serial_widget"):  # 首个选项加入时信号早于界面构建完成
            return
        serial = self.conn_type_combo.currentIndex() == 0
        self.port_combo.setVisible(serial)
        self.serial_widget.setVisible(serial)
        self.ssh_widget.setVisible(not serial)
        self.ssh_filler.setVisible(not serial)

    def _restore_ssh_settings(self):
        """恢复上次使用的 SSH 主机 / 端口 / 用户(密码不落盘,不恢复)"""
        self.ssh_host_edit.setText(self.settings.value("terminal/ssh_host", "127.0.0.1"))
        self.ssh_port_edit.setText(str(self.settings.value("terminal/ssh_port", "22")))
        self.ssh_user_edit.setText(self.settings.value("terminal/ssh_user", "root"))

    def _remember_ssh_settings(self, host: str, port: int, user: str):
        self.settings.setValue("terminal/ssh_host", host)
        self.settings.setValue("terminal/ssh_port", str(port))
        self.settings.setValue("terminal/ssh_user", user)

    # ---------- 连接开关 ----------

    def current_device(self):
        if self.conn_type_combo.currentIndex() == 1:  # SSH:返回 ssh:// 目标,
            # 不再回落到串口下拉的残留值(此前 SSH 连接后 target 仍显示 /dev/xxx)
            host = self.ssh_host_edit.text().strip() or "127.0.0.1"
            user = self.ssh_user_edit.text().strip()
            port = self.ssh_port_edit.text().strip() or "22"
            return f"ssh://{user}@{host}:{port}" if user else f"ssh://{host}:{port}"
        data = self.port_combo.currentData()
        if data:
            return data
        text = self.port_combo.currentText().split()
        return text[0] if text else None

    def toggle_conn(self):
        if self.ser is None and self.ssh is None:
            if self.conn_type_combo.currentIndex() == 0:
                self.open_port()
            else:
                self.open_ssh()
        else:
            self.close_conn()

    def open_port(self):
        try:
            self.ser = serial.Serial(
                port=self.current_device(),
                baudrate=int(self.baud_combo.currentText()),
                bytesize=DATA_BITS[self.databit_combo.currentIndex()][1],
                parity=PARITY[self.parity_combo.currentIndex()][1],
                stopbits=STOP_BITS[self.stopbit_combo.currentIndex()][1],
                rtscts=FLOW_CONTROL[self.flow_combo.currentIndex()][1],
                xonxoff=FLOW_CONTROL[self.flow_combo.currentIndex()][2],
                timeout=0.05,
            )
        except (serial.SerialException, ValueError, OSError) as e:
            report_page_error(self, "打开串口失败", str(e))
            return

        self.worker = SerialWorker(self.ser)
        self.worker.data_received.connect(self.on_rx)
        self.worker.error_occurred.connect(self.on_serial_error)
        self.worker.start()

        # 只在目标变化时清屏:关闭→重连同一串口保留原画面(bug 修复:
        # 此前每次 open 都无条件 _reset_terminal,重连即丢历史,与 close 保留画面相矛盾)
        target = f"serial:{self.ser.port}@{self.ser.baudrate}"
        if self._last_target != target:
            self._reset_terminal()
        self._last_target = target
        self._set_conn_ui_open(True)
        self._cursor_timer.start()
        self.status_message.emit(f"已打开 {self.ser.port} @ {self.ser.baudrate}", 3000)

    def open_ssh(self):
        host = self.ssh_host_edit.text().strip()
        user = self.ssh_user_edit.text().strip()
        try:
            port = int(self.ssh_port_edit.text().strip())
        except ValueError:
            report_page_error(self, "打开失败", "请输入有效端口号(1~65535)")
            return
        if not host:
            report_page_error(self, "打开失败", "请输入主机地址")
            return
        self._remember_ssh_settings(host, port, user)
        cols, rows = self._term_size()
        ssh = SshWorker(host, port, user, self.ssh_pass_edit.text(), cols, rows, parent=self)
        ssh.data_received.connect(self.on_ssh_rx)
        ssh.established.connect(lambda w=ssh: self.on_ssh_established(w))
        ssh.error_occurred.connect(lambda msg, w=ssh: self.on_ssh_error(msg, w))
        self.ssh = ssh
        # 只在目标变化时清屏:重连同一 SSH 会话保留原画面(同 open_port 的 bug 修复)
        target = f"ssh://{user}@{host}:{port}"
        if self._last_target != target:
            self._reset_terminal()
        self._last_target = target
        ssh.start()
        self._set_conn_ui_open(True, connecting=True)
        self._cursor_timer.start()
        self.status_message.emit(f"SSH 连接 {host}:{port} …", 3000)

    def on_ssh_established(self, w: SshWorker):
        if w is not self.ssh:
            return  # 已关闭的旧线程晚到的信号
        cols, rows = self._term_size()
        w.resize(cols, rows)  # 连接期间窗口可能已变,同步最终行列给远端
        self._set_conn_ui_open(True)

    def on_ssh_error(self, msg: str, w: SshWorker):
        if w is not self.ssh:
            return  # 已关闭的旧线程晚到的错误不再弹窗
        self.close_conn()
        report_page_error(self, "SSH 错误", msg)

    def close_conn(self):
        if self.worker:
            self.worker.stop()
            self.worker.wait(2000)
            self.worker = None
        if self.ser:
            try:
                self.ser.close()
            except serial.SerialException:
                pass
            self.ser = None
        ssh = self.ssh
        if ssh is not None:
            self.ssh = None  # 先摘引用,旧线程晚到的 established/error 不再生效
            ssh.stop()
            ssh.wait(3000)
        self._cursor_timer.stop()
        self._cursor_visible = True  # 关闭后光标定格为可见
        self._set_conn_ui_open(False)  # 保留终端最后画面,不清屏

    def on_serial_error(self, msg: str):
        self.close_conn()
        report_page_error(self, "串口错误", msg)

    def _set_conn_ui_open(self, opened: bool, connecting: bool = False):
        """打开/关闭时统一切换左侧栏可编辑控件与按钮外观"""
        for w in (self.conn_type_combo, self.port_combo, self.baud_combo,
                  self.databit_combo, self.stopbit_combo, self.parity_combo,
                  self.flow_combo, self.ssh_host_edit, self.ssh_port_edit,
                  self.ssh_user_edit, self.ssh_pass_edit):
            w.setEnabled(not opened)
        if opened and connecting:
            self.status_label.setText("● 连接中…")
            self.status_label.setStyleSheet(theme.pill(False))
        else:
            self.status_label.setText("● 已打开" if opened else "● 已关闭")
            self.status_label.setStyleSheet(theme.pill(opened))
        self.open_btn.setText("关闭" if opened else "打开")
        self.open_btn.setStyleSheet(theme.DANGER_BTN if opened else "")

    def refresh_ports(self):
        """重新扫描串口设备;保留当前选中,数量变化时才提示"""
        current = self.current_device()
        self.port_combo.clear()
        for p in serial.tools.list_ports.comports():
            self.port_combo.addItem(f"{p.device}  {p.description}", p.device)
        if self.port_combo.count() == 0:
            self.port_combo.addItem("(未检测到串口设备)", None)
            self._last_port_count = 0
            self.status_message.emit("未检测到串口设备,可插入 USB 转串口后重新点开串口下拉框", 5000)
            return
        idx = self.port_combo.findData(current)
        if idx >= 0:
            self.port_combo.setCurrentIndex(idx)
        if self._last_port_count != self.port_combo.count():
            self._last_port_count = self.port_combo.count()
            self.status_message.emit(f"检测到 {self.port_combo.count()} 个串口设备", 3000)

    # ---------- 收发 ----------

    def send_bytes(self, data: bytes):
        """终端按键发出的字节:未连接时忽略;按键后光标重归可见并重开闪烁周期"""
        if self.ssh is not None:
            self.ssh.write(data)
        elif self.worker is not None:
            self.worker.write(data)
        else:
            return
        self._cursor_visible = True
        self._cursor_timer.start()

    def on_rx(self, data: bytes):
        self._feed(data)

    def on_ssh_rx(self, data: bytes):
        self._feed(data)

    def _feed(self, data: bytes):
        self._ever_data = True
        self.tap.feed(data)  # AI 远程读取(与终端渲染并行)
        self.stream.feed(data)
        if self._log_file is not None:
            try:
                self._log_file.write(self._scrubber.feed(data))  # 洗掉控制序列的可读文本
                self._log_file.flush()
            except OSError:
                pass
        self._render_timer.start()

    def _reset_terminal(self):
        """打开新连接前清屏重来(仅在目标变化时被调用):
        HistoryScreen.reset() 连同滚动历史一起清空,新目标从零开始"""
        self._ever_data = False
        self.screen.reset()
        self.terminal.clear()
        self.render_screen()

    # ---------- 记录 ----------

    def on_record_toggled(self, checked: bool):
        if checked:
            path, _ = QFileDialog.getSaveFileName(
                self, "保存终端记录", "terminal.log", "日志文件 (*.log *.txt);;所有文件 (*)")
            if not path:
                self.record_check.setChecked(False)  # 取消选文件则不勾选
                return
            try:
                self._log_file = open(path, "a", encoding="utf-8", errors="replace")
            except OSError as e:
                self.record_check.setChecked(False)
                QMessageBox.critical(self, "记录失败", str(e))
                return
            self._scrubber = _LogScrubber()  # 从勾选时刻起干净起步
            self.status_message.emit(f"记录中:{path}", 3000)
        else:
            if self._log_file is not None:
                self._log_file.close()
                self._log_file = None
            self.status_message.emit("已停止记录", 3000)

    # ---------- 终端仿真渲染 ----------

    def _term_size(self):
        """按终端框视口与字体尺寸换算行列数"""
        fm = self.terminal.fontMetrics()
        vw = max(80, self.terminal.viewport().width())
        vh = max(40, self.terminal.viewport().height())
        cols = max(4, vw // max(1, fm.horizontalAdvance("W")))
        rows = max(2, vh // max(1, fm.lineSpacing()))
        return cols, rows

    def apply_term_size(self):
        """窗口尺寸变化:重排仿真屏幕行列,SSH 时同步远端 pty"""
        cols, rows = self._term_size()
        if (cols, rows) != (self.screen.columns, self.screen.lines):
            self.screen.resize(rows, cols)  # pyte 参数顺序 (lines, columns)
            self.render_screen()
        if self.ssh is not None:
            self.ssh.resize(cols, rows)

    def render_screen(self):
        edit = self.terminal
        sb = edit.verticalScrollBar()
        follow = sb.value() >= sb.maximum() - 4  # 用户没往上翻就跟随底部
        prev_lines = self._last_render_lines
        html = self._screen_html()
        edit.setHtml(html)
        lines = html.count("<br>") + 1
        if follow:
            sb.setValue(sb.maximum())
        elif prev_lines is not None and lines > prev_lines:
            # 回看锚定:新行插入在文档顶部(history 在上),按行高补偿滚动位置,
            # 用户正在看的行保持不动,不会被新输出拽走
            sb.setValue(sb.value() + (lines - prev_lines) * edit.fontMetrics().lineSpacing())
        self._last_render_lines = lines

    def _blink_cursor(self):
        """光标闪烁:明/暗切换;页面不在前台或用户正上滚回看时不重绘
        (带滚动历史后整页 HTML 重绘变重,回看时光标也不在视口内,跳过)"""
        self._cursor_visible = not self._cursor_visible
        sb = self.terminal.verticalScrollBar()
        if self.terminal.isVisible() and sb.value() >= sb.maximum() - 4:
            self.render_screen()

    def _screen_html(self) -> str:
        """把 pyte 屏幕缓冲转成带颜色的 HTML;空白符用 &nbsp; 保证等宽对齐。
        文档 = history.top(滚出屏幕的历史行,同样带样式) + 当前屏,行序自顶向下"""
        if not self._ever_data:
            return (f'<span style="color:{theme.colors()["hint"]};">'
                    '未连接 —— 在左侧选择「串口 / SSH」并点击「打开」。<br>'
                    '连接后直接在黑框内键入:Enter 发送,Ctrl+C 中断,Ctrl+V 粘贴。</span>')
        scr = self.screen
        cur = scr.cursor
        hist = list(scr.history.top)
        cursor_row = len(hist) + cur.y  # 光标在「历史+当前屏」文档中的行号
        rows = []
        for idx, row in enumerate(hist + [scr.buffer[y] for y in range(scr.lines)]):
            end = scr.columns
            while end > 0 and row[end - 1].data == " ":
                end -= 1  # 裁掉行尾空白
            at_cursor_row = idx == cursor_row and not cur.hidden and self._cursor_visible
            if at_cursor_row:
                end = max(end, min(cur.x + 1, scr.columns))  # 光标行至少画到光标处
            parts = []
            x = 0
            while x < end:
                cell = row[x]
                if cell.data == "":
                    x += 1  # 宽字符占位单元:不渲染,保持列对齐
                    continue
                fg, bg = cell.fg, cell.bg
                bold, italic = cell.bold, cell.italics
                underline, reverse = cell.underscore, cell.reverse
                cursor_cell = at_cursor_row and x == cur.x
                text = _html.escape(cell.data)
                x0 = x
                x += 1
                while x < end:  # 同样式连续单元合并成一个 span
                    nxt = row[x]
                    if nxt.data == "" or (at_cursor_row and x == cur.x):
                        break
                    if (nxt.fg, nxt.bg, nxt.bold, nxt.italics,
                            nxt.underscore, nxt.reverse) != (fg, bg, bold, italic,
                                                             underline, reverse):
                        break
                    text += _html.escape(nxt.data)
                    x += 1
                if cursor_cell:
                    fg, bg, bold, italic, underline, reverse = (
                        CURSOR_FG, CURSOR_BG, False, False, False, False)
                parts.append(_span(text, fg, bg, bold, italic, underline, reverse))
            rows.append("".join(parts))
        return "<br>".join(rows)

    # ---------- 收尾 ----------

    def shutdown(self):
        """关闭实例:断连接、收尾记录文件(由标签壳在关标签/关窗时调用)"""
        self.close_conn()
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None


def _span(text: str, fg: str, bg: str, bold: bool, italic: bool,
          underline: bool, reverse: bool) -> str:
    """一个同样式文本段的 HTML;reverse 交换前景背景,bold 换亮色变体"""
    eff_fg, eff_bg = (bg, fg) if reverse else (fg, bg)
    css_fg = _color(eff_fg, DEFAULT_BG if reverse else DEFAULT_FG)
    css_bg = _color(eff_bg, DEFAULT_FG if reverse else DEFAULT_BG)
    if bold and not reverse and eff_fg in PALETTE and not eff_fg.startswith("bright"):
        css_fg = PALETTE["bright" + eff_fg]  # 加粗在经典终端里同时提亮前景
    css = f"color:{css_fg}; background-color:{css_bg};"
    if bold:
        css += " font-weight:bold;"
    if italic:
        css += " font-style:italic;"
    if underline:
        css += " text-decoration:underline;"
    return f'<span style="{css}">{text.replace(" ", "&nbsp;")}</span>'
