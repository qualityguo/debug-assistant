# -*- coding: utf-8 -*-
"""收发页面:可装载插件,支持多实例(每个标签页一个独立实例)"""

from datetime import datetime
import os

import codecs
import serial
import serial.tools.list_ports

from PyQt6.QtCore import QPoint, QSettings, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFontDatabase, QIntValidator, QKeySequence, QPainter, QPixmap, QShortcut, QTextCursor
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QLineEdit,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .hex_utils import checksum_bytes, parse_escapes, parse_hex_text, to_hex_display
from .net import NetManager, local_addresses
from .worker import SerialWorker

BAUD_RATES = ["1200", "2400", "4800", "9600", "19200", "38400", "57600",
              "115200", "230400", "460800", "921600"]  # 按波特率数值升序

DATA_BITS = [("8", serial.EIGHTBITS), ("7", serial.SEVENBITS),
             ("6", serial.SIXBITS), ("5", serial.FIVEBITS)]

STOP_BITS = [("1", serial.STOPBITS_ONE), ("1.5", serial.STOPBITS_ONE_POINT_FIVE),
             ("2", serial.STOPBITS_TWO)]

PARITY = [("None", serial.PARITY_NONE), ("Even", serial.PARITY_EVEN), ("Odd", serial.PARITY_ODD)]

FLOW_CONTROL = [("无", False, False), ("硬件 RTS/CTS", True, False), ("软件 XON/XOFF", False, True)]

MAX_TEXT_LEN = 2_000_000  # 接收区字符上限,防止长时间运行内存膨胀
RX_BURST_MS = 50  # 接收分包合并窗口:字节流空闲该时长才认定一帧结束(串口/网络按到达时刻分片,需聚帧)

# 状态药丸 / 串口开关按钮的视觉状态(纯外观,不影响逻辑)
STATUS_CLOSED_STYLE = ("color:#8a93a3; background:#f1f3f7; "
                       "border-radius:10px; padding:2px 10px; font-weight:bold;")
STATUS_OPEN_STYLE = ("color:#0f8a3d; background:#e6f6ec; "
                     "border-radius:10px; padding:2px 10px; font-weight:bold;")
BTN_DANGER_STYLE = ("QPushButton#primary { background:#e5484d; }"
                    "QPushButton#primary:hover { background:#d63b40; color:#ffffff; }"
                    "QPushButton#primary:pressed { background:#c23438; color:#ffffff; }")

# 参考 Tabby 风格:白色圆角卡片 + 蓝色主按钮,设置集中在左侧栏(窗口底色由标签壳提供)
STYLE = """
/* ---------- 全局 ---------- */
QLabel { color: #333333; }

/* ---------- 卡片 ---------- */
QGroupBox, QFrame#card {
    background: #ffffff;
    border: 1px solid #e6eaf0;
    border-radius: 10px;
}
QGroupBox {
    margin-top: 2px;
    padding: 20px 0px 4px 0px;  /* 顶部留白加大:组标题与首行控件(ASCII 等)拉开间距 */
}
QGroupBox::title {
    subcontrol-origin: border;
    subcontrol-position: top left;
    left: 12px;
    top: 4px;
    color: #98a2b3;
    font-weight: 600;
}
QScrollArea { background: transparent; border: none; }
QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: #dfe6f0; border-radius: 3px; }

/* ---------- 输入控件 ---------- */
QPlainTextEdit, QSpinBox {
    background: #ffffff;
    border: 1px solid #d5dae2;
    border-radius: 6px;
    padding: 3px 6px;
    selection-background-color: #bcd7fb;
    selection-color: #1a3c74;
}
QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus { border: 1px solid #1a73e8; }
/* 下拉框必须完整指定外观:只写 background/padding 时,部分平台主题下
   选中项会以白色文字画在白色高亮条上,看起来"选中项变空白" */
QComboBox {
    background: #ffffff;
    color: #333333;
    border: 1px solid #d5dae2;
    border-radius: 6px;
    padding: 2px 24px 2px 6px;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 20px;
    border: none;
    background: transparent;
}
QComboBox::down-arrow {
    image: none;
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid #8a93a3;
    margin-right: 7px;
}
QComboBox QAbstractItemView {
    background: #ffffff;
    color: #333333;
    border: 1px solid #d5dae2;
    border-radius: 4px;
    selection-background-color: #1a73e8;
    selection-color: #ffffff;
    outline: none;
}

/* ---------- 复选框 ---------- */
QCheckBox { color: #333333; spacing: 4px; }
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #c6cedb;
    background: #ffffff;
}
QCheckBox::indicator:hover { border-color: #1a73e8; }
/* 复选框:方形,选中铺满绿色并显示白色对钩(对钩为运行时生成的 PNG) */
QCheckBox::indicator:checked {
    background: #34a853;
    border-color: #34a853;
    image: url("__CHECK_URL__");
}
QCheckBox::indicator:disabled { background: #eef1f6; border-color: #d5dae2; }
QRadioButton { color: #333333; spacing: 4px; }
QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #c6cedb;
    border-radius: 8px;
    background: #ffffff;
}
QRadioButton::indicator:hover { border-color: #1a73e8; }
QRadioButton::indicator:checked {
    border: 1px solid #1a73e8;
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
                stop:0 #1a73e8, stop:0.5 #1a73e8, stop:0.6 #ffffff, stop:1 #ffffff);
}
QRadioButton::indicator:disabled { background: #eef1f6; border-color: #d5dae2; }

/* ---------- 按钮 ---------- */
QPushButton {
    background: #ffffff;
    border: 1px solid #d5dae2;
    border-radius: 6px;
    padding: 5px 12px;
    color: #333333;
}
QPushButton:hover { border-color: #1a73e8; color: #1a73e8; background: #f5f9ff; }
QPushButton:pressed { background: #eaf2fe; }
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #2e80f2, stop:1 #1a6ae0);
    color: #ffffff;
    border: none;
    border-radius: 8px;
    padding: 9px;
    font-size: 15px;
    font-weight: bold;
}
QPushButton#primary:hover { background: #1a6ae0; color: #ffffff; }
QPushButton#primary:pressed { background: #1557b0; color: #ffffff; }
QPushButton#primary:disabled { background: #a9c8f5; color: #eef4ff; }

/* ---------- 计数标签 ---------- */
QLabel#pane_title { color: #5b6472; font-size: 12px; font-weight: 600; }
QLabel#counter {
    color: #5a6472;
    background: #f2f4f8;
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 11px;
    font-family: "DejaVu Sans Mono", "Courier New", monospace;
}
QPushButton#small_btn {
    font-size: 11px;
    padding: 1px 8px;
    min-height: 16px;
}

/* ---------- 滚动条 ---------- */
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px 3px; }
QScrollBar::handle:vertical { background: #ccd4e0; border-radius: 3px; min-height: 40px; }
QScrollBar::handle:vertical:hover { background: #a8b3c5; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 3px 2px; }
QScrollBar::handle:horizontal { background: #ccd4e0; border-radius: 3px; min-width: 40px; }
QScrollBar::handle:horizontal:hover { background: #a8b3c5; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
"""


def _make_check_png() -> str:
    """生成白色对钩 PNG(QSS 的 image 不能内联绘图,需落盘文件),返回路径"""
    import tempfile

    pm = QPixmap(16, 16)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = p.pen()
    pen.setColor(Qt.GlobalColor.white)
    pen.setWidth(2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.drawPolyline(*[QPoint(x, y) for x, y in ((4, 9), (7, 12), (13, 5))])
    p.end()
    path = os.path.join(tempfile.gettempdir(), "debug_assistant_check.png")
    pm.save(path, "PNG")
    return path


def report_page_error(page, where: str, msg: str):
    """页面连接类错误的非模态上报:状态栏长消息 + 状态标签置红。

    连接/收发错误绝不弹模态框:模态会阻塞 GUI 主线程,令 AI 的 IPC 通道
    (5s 超时)整体卡死,无人值守调试直接瘫痪;状态栏对人也足够醒目。"""
    page.status_message.emit(f"{where}: {msg}", 8000)
    label = getattr(page, "status_label", None)
    if label is not None:
        label.setText("● 错误")
        label.setStyleSheet(STATUS_CLOSED_STYLE)


class PortCombo(QComboBox):
    """串口下拉框:每次点开时自动重新扫描设备列表;弹出列表可加宽"""

    def __init__(self, refresh=None, popup_width=0, parent=None):
        super().__init__(parent)
        self._refresh = refresh  # 刷新回调,展开前调用
        self._popup_width = popup_width

    def showPopup(self):
        if self._refresh:
            self._refresh()
        if self._popup_width:
            self.view().setFixedWidth(self._popup_width)  # 按钮窄,列表宽
        super().showPopup()


class SendReceivePage(QWidget):
    """收发页面:一个可多次实例化的插件页面,每个实例拥有独立的连接/计数/设置"""

    status_message = pyqtSignal(str, int)  # 临时提示(消息, 毫秒),由标签壳转发到状态栏

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ser = None
        self.worker = None
        self.rx_count = 0
        self.tx_count = 0
        self._last_port_count = None  # 上次扫描到的串口数量,用于去重提示
        self._log_file = None  # "记录"勾选时打开的接收帧日志文件
        self._log_kind = "data"  # 记录文件类型:data=纯数据 / log=时间戳+方向+字符集
        self._send_file_path = None  # 文件数据源勾选时选择的目标文件
        self.rx_encoding = "gbk"   # 接收框右键可切的字符集,默认 ASCII(GBK)
        self.tx_encoding = "gbk"   # 发送框独立设置,默认 ASCII(GBK)
        self._rx_decoder = codecs.getincrementaldecoder("gbk")(errors="replace")  # 跨包解码
        self._rx_pending = bytearray()  # 分包合并缓冲:一次性写入日志的原始字节
        self._rx_pending_ts = None  # 首字节到达时刻,日志时间戳用它
        self._rx_pending_peer = ""  # 首字节来源对端
        self.net = None  # 网络模式下的 NetManager,None 表示未连接
        self._net_peer_rx = ""  # 当前帧来源对端(TCP Server / UDP),供日志模式使用
        self.settings = QSettings("debug-assistant", "debug-assistant")
        from .ipc import TapBuffer
        self.tap = TapBuffer()  # AI 远程读取的原始 RX 字节流(人机共享屏幕)

        self._build_ui()
        self._restore_splitter()
        self.refresh_ports()
        self._restore_net_settings()

        self.autosend_timer = QTimer(self)
        self.autosend_timer.timeout.connect(self.do_send)

        # 自动换行:接收停止 N ms 后补一个换行,把连续收到的数据分成一帧一行
        self.wrap_timer = QTimer(self)
        self.wrap_timer.setSingleShot(True)
        self.wrap_timer.timeout.connect(self._wrap_newline)

        # 分包合并:每次读到的字节先攒着,空闲 RX_BURST_MS 才落一条日志
        self.rx_burst_timer = QTimer(self)
        self.rx_burst_timer.setSingleShot(True)
        self.rx_burst_timer.timeout.connect(self._flush_rx_burst)

        # 页面级快捷键:多实例并存时只有聚焦页触发
        send_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        send_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        send_shortcut.activated.connect(self.do_send)

    @property
    def is_connected(self) -> bool:
        """串口或网络连接是否打开(标签壳关闭标签前据此弹确认)"""
        return self.ser is not None or self.net is not None

    # ---------- UI ----------

    def _build_ui(self):
        self.setStyleSheet(STYLE.replace("__CHECK_URL__", _make_check_png()))
        body = QHBoxLayout(self)
        body.setContentsMargins(12, 2, 12, 12)  # 顶部紧贴标签栏,故上边距小于其余三边
        body.setSpacing(12)
        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_panes(), stretch=1)
        self._apply_conn_mode()  # 构建完成后统一刷新一次模式相关可见性(含发送区目标栏)

    def _build_sidebar(self):
        """左侧设置栏:连接 / 接收设置 / 发送设置;窗口过矮时滚动,不挤压控件"""
        side = QWidget()
        side.setFixedWidth(230)  # 固定宽度:窗口变窄时压缩的是右侧收发区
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
        inner_lay.addWidget(self._build_receive_options_group())
        inner_lay.addWidget(self._build_send_options_group())
        inner_lay.addStretch()
        scroll.setWidget(inner)
        lay.addWidget(scroll)
        return side

    def _build_panes(self):
        """右侧收发面板:垂直分隔条隔开,窗口变高变低时两窗格按比例伸缩,也可拖动调整"""
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)  # 任一窗格不允许被拖没
        splitter.setHandleWidth(8)
        splitter.addWidget(self._build_receive_pane())
        splitter.addWidget(self._build_send_pane())
        splitter.setStretchFactor(0, 7)  # 默认约 3.5:1,窗口尺寸变化时按此比例伸缩
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([460, 135])
        self.splitter = splitter
        return splitter

    def _build_connection_group(self):
        box = QGroupBox("连接")
        grid = QGridLayout(box)
        grid.setVerticalSpacing(2)

        # ---- 第一行:连接类型下拉框(与串口选择同一行) ----
        self.conn_type_combo = QComboBox()
        self.conn_type_combo.addItems(["串口", "TCP Client", "TCP Server", "UDP"])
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

        # 允许下拉框收窄:串口描述很长,默认"按最长选项适配"的策略会把整栏撑破,
        # 显式压低最小宽度,超长文字在框内截断显示(串口弹出列表已单独加宽保证可读)
        for combo in (self.port_combo, self.baud_combo, self.databit_combo,
                      self.stopbit_combo, self.parity_combo, self.flow_combo):
            combo.setMinimumWidth(104)  # 保证"115200"等值完整显示

        # ---- 串口参数子面板(行 1~5) ----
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

        # ---- 网络参数子面板 ----
        self.host_combo = PortCombo(refresh=self._refresh_local_addrs, popup_width=260)
        self.host_combo.setEditable(True)  # TCP Client 时可手输远程主机
        self.host_title = QLabel("本机地址")
        self.port_edit = QLineEdit()
        self.port_edit.setPlaceholderText("端口")
        self.port_edit.setValidator(QIntValidator(1, 65535, self))

        self.net_widget = QWidget()
        net_grid = QGridLayout(self.net_widget)
        net_grid.setContentsMargins(0, 0, 0, 0)
        net_grid.setVerticalSpacing(2)
        net_grid.addWidget(self.host_title, 0, 0)
        net_grid.addWidget(self.host_combo, 0, 1)
        net_grid.addWidget(QLabel("端口"), 1, 0)
        net_grid.addWidget(self.port_edit, 1, 1)
        net_grid.setColumnStretch(1, 1)
        net_grid.setRowStretch(2, 1)  # 面板被撑高时多余空间留白在底部,行间距与串口模式一致

        self.open_btn = QPushButton("打开")
        self.open_btn.setObjectName("primary")
        self.open_btn.clicked.connect(self.toggle_port)

        self.status_label = QLabel("● 已关闭")
        self.status_label.setStyleSheet(STATUS_CLOSED_STYLE)

        grid.addWidget(QLabel("连接"), 0, 0)
        grid.addWidget(self.conn_type_combo, 0, 1)
        grid.addWidget(self.port_combo, 1, 0, 1, 2)
        grid.addWidget(self.serial_widget, 2, 0, 1, 2)
        grid.addWidget(self.net_widget, 2, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        # 弹性空行:网络模式行数少,由它吃掉多余高度,把状态/打开按钮推到最底部
        self.net_filler = QWidget()
        policy = self.net_filler.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Policy.Expanding)
        self.net_filler.setSizePolicy(policy)
        self.net_filler.setVisible(False)
        grid.addWidget(self.net_filler, 3, 0, 1, 2)
        grid.addWidget(self.status_label, 4, 0, 1, 2)
        grid.addWidget(self.open_btn, 5, 0, 1, 2)

        self.net_widget.setVisible(False)
        self._apply_conn_mode()
        # 以串口模式(行数最多)的推荐高度锁定连接栏最小高度,
        # 切到 TCP/UDP 模式时高度不变,避免左栏抖动
        box.setMinimumHeight(box.sizeHint().height())
        return box

    # ---------- 连接方式 / 网络模式切换 ----------

    def _is_serial_mode(self) -> bool:
        return self.conn_type_combo.currentIndex() == 0

    def _net_mode(self) -> str:
        """当前网络模式:tcp-server / tcp-client / udp"""
        return {
            1: NetManager.MODE_TCP_CLIENT,
            2: NetManager.MODE_TCP_SERVER,
            3: NetManager.MODE_UDP,
        }[self.conn_type_combo.currentIndex()]

    def _apply_conn_mode(self):
        """连接类型切换:显示对应参数面板并更新地址行"""
        if not hasattr(self, "serial_widget"):  # 首个选项加入时信号早于界面构建完成
            return
        serial = self._is_serial_mode()
        self.port_combo.setVisible(serial)
        self.serial_widget.setVisible(serial)
        self.net_widget.setVisible(not serial)
        self.net_filler.setVisible(not serial)  # 弹性空行把状态/按钮推到底部
        if not serial:
            self._apply_net_fields()

    def _apply_net_fields(self):
        """按连接类型更新地址行:Server/UDP 选本地地址,Client 填远程地址(带历史)"""
        if not hasattr(self, "host_combo"):
            return
        mode = self._net_mode()
        client = mode == NetManager.MODE_TCP_CLIENT
        self.host_title.setText("远程" if client else "本地")
        self.host_combo.setEditable(client)
        cur = self.host_combo.currentText()
        self.host_combo.blockSignals(True)
        self.host_combo.clear()
        if client:
            hosts = self.settings.value("net/remote_hosts", [], type=list)
            self.host_combo.addItems(hosts or ["127.0.0.1"])
            self.host_combo.lineEdit().setPlaceholderText("如 192.168.1.100")
        else:
            self.host_combo.addItems(local_addresses())
        idx = self.host_combo.findText(cur)
        self.host_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.host_combo.blockSignals(False)
        self._update_target_bars()

    def _refresh_local_addrs(self):
        """点开地址下拉框时重新枚举本机地址,保留当前选中(TCP Client 为手输历史,不刷新)"""
        if self.host_combo.isEditable():
            return
        current = self.host_combo.currentText()
        self.host_combo.blockSignals(True)
        self.host_combo.clear()
        for addr in local_addresses():
            self.host_combo.addItem(addr)
        idx = self.host_combo.findText(current)
        self.host_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.host_combo.blockSignals(False)

    def _restore_net_settings(self):
        """恢复上次使用的端口 / 远程主机 / UDP 远程主机 / 周期类输入"""
        port = self.settings.value("net/port", "")
        if port:
            self.port_edit.setText(str(port))
        self.remote_edit.addItems(self.settings.value("net/udp_remotes", [], type=list))
        for key, edit in (("input/wrap_interval", self.wrap_interval_edit),
                          ("input/loop_interval", self.interval_edit)):
            val = self.settings.value(key, "")
            if val:
                edit.setText(str(val))

    def _remember_net_settings(self):
        """记录端口与远程主机(最多 8 条,去重)及周期类输入"""
        for key, edit in (("input/wrap_interval", self.wrap_interval_edit),
                          ("input/loop_interval", self.interval_edit)):
            if edit.text().strip():
                self.settings.setValue(key, edit.text().strip())
        port = self.port_edit.text().strip()
        if port:
            self.settings.setValue("net/port", port)
        host = self.host_combo.currentText().strip()
        if self.host_combo.isEditable() and host:
            hosts = [h for h in self.settings.value("net/remote_hosts", [], type=list) if h != host]
            hosts.insert(0, host)
            self.settings.setValue("net/remote_hosts", hosts[:8])
        remote = self.remote_edit.currentText().strip()
        if remote:
            remotes = [r for r in self.settings.value("net/udp_remotes", [], type=list) if r != remote]
            remotes.insert(0, remote)
            self.settings.setValue("net/udp_remotes", remotes[:8])
            idx = self.remote_edit.findText(remote)
            if idx < 0:
                self.remote_edit.insertItem(0, remote)
                idx = 0
            self.remote_edit.setCurrentIndex(idx)

    def _build_receive_options_group(self):
        box = QGroupBox("接收设置")
        grid = QGridLayout(box)
        grid.setVerticalSpacing(2)

        self.rx_ascii_radio = QRadioButton("ASCII")
        self.rx_hex_radio = QRadioButton("HEX")
        self.rx_ascii_radio.setChecked(True)
        self.wrap_check = QCheckBox("自动换行")
        self.wrap_check.setObjectName("wrap_check")  # QSS 单独染绿
        self.wrap_interval_edit = QLineEdit("200")
        self.wrap_interval_edit.setFixedWidth(56)
        self.wrap_interval_edit.setToolTip("换行等待时间(毫秒)")
        self.wrap_interval_edit.setEnabled(False)
        self.wrap_check.toggled.connect(self.wrap_interval_edit.setEnabled)
        self.timestamp_check = QCheckBox("日志模式")  # 前缀:时间戳+收发方向+字符集
        self.timestamp_check.setChecked(True)  # 日志功能默认打开:收发日志带时间戳前缀
        self.record_check = QCheckBox("记录")  # 勾选后选数据文件或日志文件落盘
        self.record_check.toggled.connect(self.on_record_toggled)
        self.pause_check = QCheckBox("暂停显示")  # 勾选后不再接收数据
        self.lock_check = QCheckBox("锁定")  # 勾选后数据日志不自动滚动到底部
        grid.addWidget(self.rx_ascii_radio, 0, 0)
        grid.addWidget(self.rx_hex_radio, 0, 1)
        grid.addWidget(self.wrap_check, 1, 0)
        grid.addWidget(self.wrap_interval_edit, 1, 1, Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(self.timestamp_check, 2, 0)
        grid.addWidget(self.record_check, 2, 1, Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(self.pause_check, 3, 0)
        grid.addWidget(self.lock_check, 3, 1, Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(0, 1)
        grid.setColumnMinimumWidth(1, 110)  # 与发送设置的第二列对齐
        return box

    def _build_send_options_group(self):
        box = QGroupBox("发送设置")
        grid = QGridLayout(box)
        grid.setVerticalSpacing(2)

        self.tx_ascii_radio = QRadioButton("ASCII")
        self.tx_hex_radio = QRadioButton("HEX")
        self.tx_ascii_radio.setChecked(True)
        self.escape_check = QCheckBox("解析转义")  # \\n 等转义符解析成对应字节发送
        self.file_check = QCheckBox("文件数据源")  # 勾选后选文件,发送文件内容
        self.file_check.toggled.connect(self.on_send_file_toggled)
        self.newline_check = QCheckBox("自动回车")
        self.checksum_check = QCheckBox("自动校验")
        self.checksum_combo = QComboBox()
        self.checksum_combo.addItems(["累加和(SUM8)", "异或(XOR)", "CRC16(Modbus)", "自定义"])
        self.checksum_combo.setEnabled(False)
        self.checksum_check.toggled.connect(self.checksum_combo.setEnabled)
        self.autosend_check = QCheckBox("循环发送")
        self.autosend_check.toggled.connect(self.on_autosend_toggled)
        self.interval_edit = QLineEdit("3000")  # 循环周期 ms,不带单位显示
        self.interval_edit.setFixedWidth(56)
        self.interval_edit.setToolTip("循环发送周期(毫秒)")
        self.interval_edit.setEnabled(False)
        self.autosend_check.toggled.connect(self.interval_edit.setEnabled)
        grid.addWidget(self.tx_ascii_radio, 0, 0)
        grid.addWidget(self.tx_hex_radio, 0, 1)
        grid.addWidget(self.escape_check, 1, 0)
        grid.addWidget(self.file_check, 1, 1, Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(self.newline_check, 2, 0)
        grid.addWidget(self.checksum_check, 2, 1, Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(self.autosend_check, 3, 0)
        grid.addWidget(self.interval_edit, 3, 1, Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(0, 1)
        grid.setColumnMinimumWidth(1, 110)  # 与接收设置的第二列对齐
        return box

    def _build_receive_pane(self):
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        title = QLabel("数据日志")
        title.setObjectName("pane_title")
        lay.addWidget(title)

        self.receive_edit = QPlainTextEdit()
        self.receive_edit.setReadOnly(True)
        self.receive_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)  # 长日志不折行,避免时间戳相同的单条日志在空格处被视觉拆成多行
        self.receive_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.receive_edit.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.receive_edit.customContextMenuRequested.connect(self._show_rx_menu)
        self.receive_edit.setMinimumHeight(60)
        lay.addWidget(self.receive_edit, stretch=1)
        return card

    def _build_send_pane(self):
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # 标题行:UDP 模式下远程主机栏与「数据发送」标签同一行,靠最右对齐
        header = QHBoxLayout()
        title = QLabel("数据发送")
        title.setObjectName("pane_title")
        header.addWidget(title)
        header.addStretch()

        # UDP 远程主机 IP:端口(可输入,记住上次选项)
        self.udp_target_bar = QWidget()
        ut_lay = QHBoxLayout(self.udp_target_bar)
        ut_lay.setContentsMargins(0, 0, 0, 0)
        ut_lay.setSpacing(6)
        remote_lbl = QLabel("远程主机")
        remote_lbl.setObjectName("pane_title")
        ut_lay.addWidget(remote_lbl)
        self.remote_edit = QComboBox()
        self.remote_edit.setEditable(True)
        self.remote_edit.lineEdit().setPlaceholderText("如 192.168.1.100:8080")
        self.remote_edit.setMinimumWidth(200)
        ut_lay.addWidget(self.remote_edit)
        self.udp_target_bar.setVisible(False)
        header.addWidget(self.udp_target_bar)

        # TCP Server 模式:选择发送目标客户端并可断开(与标题同一行,靠右)
        self.server_target_bar = QWidget()
        st_lay = QHBoxLayout(self.server_target_bar)
        st_lay.setContentsMargins(0, 0, 0, 0)
        st_lay.setSpacing(6)
        client_lbl = QLabel("客户端")
        client_lbl.setObjectName("pane_title")
        st_lay.addWidget(client_lbl)
        self.client_combo = QComboBox()
        self.client_combo.setMinimumWidth(200)
        st_lay.addWidget(self.client_combo)
        self.disconnect_btn = QPushButton("断开")
        self.disconnect_btn.setObjectName("small_btn")
        self.disconnect_btn.clicked.connect(self.on_disconnect_client)
        st_lay.addWidget(self.disconnect_btn)
        self.server_target_bar.setVisible(False)
        header.addWidget(self.server_target_bar)
        lay.addLayout(header)

        row = QHBoxLayout()
        self.send_edit = QPlainTextEdit()
        self.send_edit.setPlaceholderText("输入要发送的内容,Ctrl+Enter 发送")
        self.send_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.send_edit.setMinimumHeight(76)  # 拖动分隔条时可继续增高
        self.send_edit.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.send_edit.customContextMenuRequested.connect(self._show_tx_menu)
        self.send_btn = QPushButton("发送")
        self.send_btn.setObjectName("primary")
        self.send_btn.setFixedWidth(96)
        self.send_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        self.send_btn.setMinimumHeight(0)  # 高度跟随发送栏,与发送框同高
        self.send_btn.setEnabled(False)  # 打开串口后才可点击
        self.send_btn.clicked.connect(self.do_send)
        row.addWidget(self.send_edit, stretch=1)
        row.addWidget(self.send_btn)
        lay.addLayout(row)

        strip = QHBoxLayout()  # 数据发送区右下角:收发计数 + 清零
        self.rx_label = QLabel("RX: 0")
        self.rx_label.setObjectName("counter")
        self.tx_label = QLabel("TX: 0")
        self.tx_label.setObjectName("counter")
        clear_cnt_btn = QPushButton("清零")
        clear_cnt_btn.setObjectName("small_btn")
        clear_cnt_btn.clicked.connect(self.reset_counters)
        strip.addStretch()
        strip.addWidget(self.rx_label)
        strip.addWidget(self.tx_label)
        strip.addWidget(clear_cnt_btn)
        lay.addLayout(strip)
        return card

    # ---------- 串口开关 ----------

    def current_device(self):
        data = self.port_combo.currentData()
        if data:
            return data
        text = self.port_combo.currentText().split()
        return text[0] if text else None

    def toggle_port(self):
        if self.ser is None and self.net is None:
            if self._is_serial_mode():
                self.open_port()
            else:
                self.open_net()
        else:
            self.close_port()
            self.close_net()

    def _set_conn_ui_open(self, opened: bool):
        """打开/关闭时统一切换左侧栏可编辑控件与按钮外观"""
        for w in (self.conn_type_combo, self.port_combo, self.baud_combo,
                  self.databit_combo, self.stopbit_combo, self.parity_combo, self.flow_combo,
                  self.host_combo, self.port_edit):
            w.setEnabled(not opened)
        self.open_btn.setText("关闭" if opened else "打开")
        self.status_label.setText("● 已打开" if opened else "● 已关闭")
        self.status_label.setStyleSheet(STATUS_OPEN_STYLE if opened else STATUS_CLOSED_STYLE)
        self.open_btn.setStyleSheet(BTN_DANGER_STYLE if opened else "")

    def open_net(self):
        mode = self._net_mode()
        host = self.host_combo.currentText().strip()
        try:
            port = int(self.port_edit.text().strip())
        except ValueError:
            report_page_error(self, "打开失败", "请输入有效端口号(1~65535)")
            return
        if mode == NetManager.MODE_TCP_CLIENT and not host:
            report_page_error(self, "打开失败", "请输入远程主机")
            return
        self._remember_net_settings()
        net = NetManager(self)
        net.data_received.connect(self.on_net_rx)
        net.clients_changed.connect(self.on_clients_changed)
        net.error_occurred.connect(self.on_net_error)
        net.established.connect(self.on_net_established)
        if not net.start(mode, host, port):
            net.deleteLater()
            return
        self.net = net
        if mode == NetManager.MODE_TCP_CLIENT:
            # 连接建立前暂不能发送
            self.send_btn.setEnabled(False)
            self.status_label.setText("● 连接中…")
            self.status_label.setStyleSheet(STATUS_CLOSED_STYLE)
            self.open_btn.setText("关闭")
            self.open_btn.setStyleSheet(BTN_DANGER_STYLE)
        else:
            self._set_conn_ui_open(True)
            self.send_btn.setEnabled(True)
        self._update_target_bars()
        verb = {"tcp-server": f"监听 {host or '0.0.0.0'}:{port}",
                "tcp-client": f"连接 {host}:{port}",
                "udp": f"绑定 {host or '0.0.0.0'}:{port}"}[mode]
        self.status_message.emit(verb, 3000)

    def close_net(self):
        if self.net is None:
            return
        self._flush_rx_burst()  # 把合并中的尾包落日志再断开
        self.net.stop()
        self.net.deleteLater()
        self.net = None
        self._set_conn_ui_open(False)
        self.send_btn.setEnabled(False)
        self.client_combo.clear()
        self._update_target_bars()

    def on_net_established(self):
        if self.net is None:
            return
        self._set_conn_ui_open(True)
        self.send_btn.setEnabled(True)

    def on_net_error(self, msg: str):
        self.close_net()
        report_page_error(self, "网络错误", msg)

    def on_clients_changed(self, peers: list):
        """TCP Server 客户端列表变化:首项为全部连接计数"""
        self.client_combo.blockSignals(True)
        self.client_combo.clear()
        self.client_combo.addItem(f"全部({len(peers)}个连接)", None)
        for p in peers:
            self.client_combo.addItem(p, p)
        self.client_combo.blockSignals(False)

    def on_disconnect_client(self):
        if self.net is None or self.net.mode != NetManager.MODE_TCP_SERVER:
            return
        peer = self.client_combo.currentData()
        self.net.disconnect_client(peer)  # None/空串表示断开全部

    def _update_target_bars(self):
        """按当前连接模式显示数据发送区的目标栏"""
        if not hasattr(self, "server_target_bar"):
            return
        net_mode = self.net.mode if self.net is not None else self._net_mode()
        net = not self._is_serial_mode()
        self.server_target_bar.setVisible(net and net_mode == NetManager.MODE_TCP_SERVER)
        self.udp_target_bar.setVisible(net and net_mode == NetManager.MODE_UDP)
        if net and net_mode == NetManager.MODE_TCP_SERVER and self.client_combo.count() == 0:
            self.on_clients_changed([])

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

        self.rx_count = self.tx_count = 0
        self._update_counters()
        self._set_conn_ui_open(True)  # 打开后按钮变红色(关闭操作)
        self.send_btn.setEnabled(True)
        self.status_message.emit(f"已打开 {self.ser.port} @ {self.ser.baudrate}", 3000)

    def close_port(self):
        if self.autosend_check.isChecked():
            self.autosend_check.setChecked(False)
        self._flush_rx_burst()  # 把合并中的尾包落日志再关串口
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
        self._set_conn_ui_open(False)
        self.send_btn.setEnabled(False)

    def on_serial_error(self, msg: str):
        self.close_port()
        report_page_error(self, "串口错误", msg)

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

    def on_rx(self, data: bytes):
        self._handle_rx(data, "")

    def on_net_rx(self, data: bytes, peer: str):
        self._handle_rx(data, peer)

    def _handle_rx(self, data: bytes, peer: str):
        self.tap.feed(data)  # AI 远程读取(与界面显示并行,不受暂停影响)
        if self.pause_check.isChecked():
            return  # 暂停:不再接收数据
        self.rx_count += len(data)
        self._update_counters()
        if self._rx_pending and peer != self._rx_pending_peer:
            self._flush_rx_burst()  # 来源对端变了:旧包先落日志,不和别的对端混成一行
        if not self._rx_pending:
            self._rx_pending_ts = datetime.now()
            self._rx_pending_peer = peer
        self._rx_pending += data
        self.rx_burst_timer.start(RX_BURST_MS)  # 字节持续到达则不断顺延,空闲才算一帧结束

    def _flush_rx_burst(self):
        """把合并缓冲里的字节解码并写入日志/记录文件(空闲 RX_BURST_MS 后触发)"""
        self.rx_burst_timer.stop()
        data = bytes(self._rx_pending)
        self._rx_pending.clear()
        peer, ts = self._rx_pending_peer, self._rx_pending_ts
        self._rx_pending_ts = None
        if not data:
            return
        if self.pause_check.isChecked():
            return  # 暂停期间到点的帧直接丢弃,保持显示冻结
        if self.rx_hex_radio.isChecked():
            raw = to_hex_display(data)
        else:
            raw = self._rx_decoder.decode(data)  # 增量解码,半字符留到下包
        text = raw
        if self.timestamp_check.isChecked():
            text = self._log_prefix("RX", self.rx_encoding, peer, ts) + raw
        self._write_log(raw, text)  # 记录文件按所选类型存纯数据或带前缀行
        self._append_receive(text)

    def _log_prefix(self, direction: str, enc: str, peer: str = "", ts: datetime | None = None) -> str:
        name = "GBK" if enc == "gbk" else "UTF8"
        suffix = f"[{peer}] " if peer else ""  # 网络模式带上对端 IP:端口
        now = ts or datetime.now()
        return (f"[{now.strftime('%H:%M:%S.%f')[:-3]}] "
                f"[{direction}][{name}]{suffix}")

    def _write_log(self, raw: str, prefixed: str):
        f = self._log_file
        if f is not None:
            f.write((prefixed if self._log_kind == "log" else raw) + "\n")
            f.flush()

    # ---------- 字符集右键菜单(接收框/发送框各自独立) ----------

    def _encoding_submenu(self, parent, getter, setter) -> QMenu:
        sub = QMenu("字符集编码", parent)
        for label, enc in (("ASCII(GBK)", "gbk"), ("UTF8", "utf-8")):
            act = sub.addAction(label)
            act.setCheckable(True)
            act.setChecked(getter() == enc)
            act.triggered.connect(lambda _, e=enc: setter(e))
        return sub

    def _show_rx_menu(self, pos):
        menu = QMenu(self.receive_edit)
        menu.addAction("清空", self.receive_edit_clear)
        menu.addAction("全选", self.receive_edit.selectAll)
        menu.addSeparator()
        menu.addMenu(self._encoding_submenu(
            menu, lambda: self.rx_encoding, lambda e: self._set_encoding("rx", e)))
        menu.exec(self.receive_edit.mapToGlobal(pos))

    def _show_tx_menu(self, pos):
        menu = QMenu(self.send_edit)
        menu.addAction("清空", lambda: self.send_edit.setPlainText(""))
        menu.addAction("全选", self.send_edit.selectAll)
        menu.addSeparator()
        menu.addMenu(self._encoding_submenu(
            menu, lambda: self.tx_encoding, lambda e: self._set_encoding("tx", e)))
        menu.exec(self.send_edit.mapToGlobal(pos))

    def _set_encoding(self, which: str, enc: str):
        if which == "rx":
            self._flush_rx_burst()  # 旧编码攒下的字节按旧编码落盘,再换解码器
            self.rx_encoding = enc
            self._rx_decoder = codecs.getincrementaldecoder(enc)(errors="replace")
        else:
            self.tx_encoding = enc
        name = "ASCII(GBK)" if enc == "gbk" else "UTF8"
        side = "接收" if which == "rx" else "发送"
        self.status_message.emit(f"{side}字符集:{name}", 3000)

    def on_record_toggled(self, checked: bool):
        if checked:
            # 先选文件类型:数据文件只存数据,日志文件存时间戳+方向+字符集+数据
            box = QMessageBox(self)
            box.setWindowTitle("记录")
            box.setText("选择要保存的文件类型:")
            data_btn = box.addButton("数据文件", QMessageBox.ButtonRole.YesRole)
            log_btn = box.addButton("日志文件", QMessageBox.ButtonRole.NoRole)
            box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked is data_btn:
                self._log_kind = "data"
                default = "recv_data.log"
            elif clicked is log_btn:
                self._log_kind = "log"
                default = "recv.log"
            else:
                self.record_check.setChecked(False)  # 取消则不勾选
                return
            path, _ = QFileDialog.getSaveFileName(
                self, "保存位置", default, "日志文件 (*.log *.txt);;所有文件 (*)")
            if not path:
                self.record_check.setChecked(False)  # 取消选文件则不勾选
                return
            self._log_file = open(path, "a", encoding="utf-8", errors="replace")
            kind = "数据文件" if self._log_kind == "data" else "日志文件"
            self.status_message.emit(f"记录中({kind}):{path}", 3000)
        else:
            if self._log_file is not None:
                self._log_file.close()
                self._log_file = None
            self.status_message.emit("已停止记录", 3000)

    def _append_receive(self, text: str):
        edit = self.receive_edit
        locked = self.lock_check.isChecked()
        sb = edit.verticalScrollBar()
        scroll_pos = sb.value()  # 锁定时插入后恢复滚动位置,不自动跟随底部
        edit.moveCursor(QTextCursor.MoveOperation.End)
        if self.timestamp_check.isChecked():
            edit.insertPlainText(text + "\n")  # 日志模式:带头的帧必是完整一行
        elif self.wrap_check.isChecked():
            edit.insertPlainText(text)  # 不立即换行,超时由 _wrap_newline 补
            try:
                ms = int(self.wrap_interval_edit.text().strip())
                ms = max(10, min(ms, 3_600_000))
            except ValueError:
                ms = 200  # 文本框内容非法时用默认值
            self.wrap_timer.start(ms)
        else:
            edit.insertPlainText(text + "\n")
        doc = edit.document()
        if doc.characterCount() > MAX_TEXT_LEN:  # 超限时裁掉前一半
            cursor = QTextCursor(doc)
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            cursor.setPosition(doc.characterCount() // 2, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        if locked:
            sb.setValue(scroll_pos)
        else:
            edit.moveCursor(QTextCursor.MoveOperation.End)  # 未锁定:一直滚到底部刷新

    def _wrap_newline(self):
        if self.pause_check.isChecked() or not self.wrap_check.isChecked():
            return
        if self.timestamp_check.isChecked():
            return  # 日志模式每帧独立成行,不需要超时补换行
        edit = self.receive_edit
        edit.moveCursor(QTextCursor.MoveOperation.End)
        edit.insertPlainText("\n")

    def do_send(self):
        if self.ser is None and self.net is None:
            self.status_message.emit("请先打开连接", 3000)
            return
        if self.file_check.isChecked():  # 文件数据源:直接发送文件内容
            if not self._send_file_path:
                self.on_send_file_toggled(True)
                if not self._send_file_path:
                    return
            try:
                with open(self._send_file_path, "rb") as f:
                    data = f.read()
            except OSError as e:
                self.status_message.emit(f"读取文件失败:{e}", 4000)
                return
            if not data:
                self.status_message.emit("文件内容为空", 3000)
                return
            sent = to_hex_display(data)
        else:
            text = self.send_edit.toPlainText()
            if not text:
                self.status_message.emit("发送内容为空", 3000)
                return
            if self.tx_hex_radio.isChecked():
                try:
                    data = parse_hex_text(text)
                except ValueError as e:
                    self.status_message.emit(f"十六进制格式错误:{e}", 4000)
                    return
                sent = to_hex_display(data)
            else:
                if self.escape_check.isChecked():
                    text = parse_escapes(text)  # 转义符解析成对应字符再编码
                data = text.encode(self.tx_encoding, errors="replace")
                sent = text
        if self.newline_check.isChecked():
            data += b"\r\n"
        if self.checksum_check.isChecked():  # 自动校验:尾部追加校验字节
            data = checksum_bytes(data, self.checksum_combo.currentText())
        peer = ""
        if self.net is not None:  # 网络模式:确定发送目标
            if self.net.mode == NetManager.MODE_TCP_SERVER:
                peer = self.client_combo.currentData() or ""  # 空=发给全部客户端
            elif self.net.mode == NetManager.MODE_UDP:
                peer = self.remote_edit.currentText().strip()
                if not peer:
                    self.status_message.emit("请先填写远程主机 IP:端口", 4000)
                    return
            n = self.net.write(data, peer or None)
        else:
            n = self.worker.write(data)
        if n > 0:
            self.tx_count += n
            self._update_counters()
            if self.timestamp_check.isChecked():  # 日志模式:发送也回显一行
                line = self._log_prefix("TX", self.tx_encoding, peer) + sent
                self._append_receive(line)
                self._write_log(sent, line)
            else:
                self._write_log(sent, sent)

    def _loop_interval_ms(self) -> int:
        try:
            return max(10, min(int(self.interval_edit.text().strip()), 3_600_000))
        except ValueError:
            return 200  # 文本框内容非法时用默认值

    def on_send_file_toggled(self, checked: bool):
        if checked:
            path, _ = QFileDialog.getOpenFileName(
                self, "选择数据源文件", "", "所有文件 (*);;二进制 (*.bin);;文本 (*.txt)")
            if not path:
                self.file_check.setChecked(False)  # 取消选文件则不勾选
                return
            self._send_file_path = path
            self.status_message.emit(f"文件数据源:{path}", 3000)
        else:
            self._send_file_path = None

    def on_autosend_toggled(self, on: bool):
        if on:
            if self.ser is None and self.net is None:
                self.autosend_check.setChecked(False)
                self.status_message.emit("请先打开连接再启用循环发送", 4000)
                return
            self.autosend_timer.start(self._loop_interval_ms())
        else:
            self.autosend_timer.stop()

    # ---------- 接收区操作 ----------

    def receive_edit_clear(self):
        self._rx_pending.clear()  # 清屏连带丢弃还没落日志的合并字节,避免清完又冒出来
        self.rx_burst_timer.stop()
        self.receive_edit.clear()

    def save_receive(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存接收数据", "received.txt",
                                              "文本文件 (*.txt);;所有文件 (*)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.receive_edit.toPlainText())
            self.status_message.emit(f"已保存到 {path}", 4000)
        except OSError as e:
            QMessageBox.critical(self, "保存失败", str(e))

    def _update_counters(self):
        self.rx_label.setText(f"RX: {self.rx_count}")
        self.tx_label.setText(f"TX: {self.tx_count}")

    def reset_counters(self):
        self.rx_count = self.tx_count = 0
        self._update_counters()

    def _restore_splitter(self):
        """恢复上次记住的收发区分隔位置(多实例共享同一记忆)"""
        sizes = self.settings.value("window/splitter")
        if sizes:
            self.splitter.setSizes([int(v) for v in sizes])

    def shutdown(self):
        """关闭实例:停连接、收尾记录文件、保存记忆(由标签壳在关标签/关窗时调用)"""
        self.close_port()
        self.close_net()
        if self._log_file is not None:  # 收尾记录文件
            self._log_file.close()
            self._log_file = None
        self._remember_net_settings()  # 记住端口/地址/周期类输入
        self.settings.setValue("window/splitter", self.splitter.sizes())
