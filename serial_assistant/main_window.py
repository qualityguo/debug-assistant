# -*- coding: utf-8 -*-
"""主窗口 UI"""

from datetime import datetime
import os

import codecs
import serial
import serial.tools.list_ports

from PyQt6.QtCore import QPoint, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QCloseEvent, QFontDatabase, QKeySequence, QPainter, QPixmap, QShortcut, QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QLineEdit,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QDialog,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .hex_utils import checksum_bytes, parse_escapes, parse_hex_text, to_hex_display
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

# 状态药丸 / 串口开关按钮的视觉状态(纯外观,不影响逻辑)
STATUS_CLOSED_STYLE = ("color:#8a93a3; background:#f1f3f7; "
                       "border-radius:10px; padding:2px 10px; font-weight:bold;")
STATUS_OPEN_STYLE = ("color:#0f8a3d; background:#e6f6ec; "
                     "border-radius:10px; padding:2px 10px; font-weight:bold;")
BTN_DANGER_STYLE = ("QPushButton#primary { background:#e5484d; }"
                    "QPushButton#primary:hover { background:#d63b40; color:#ffffff; }"
                    "QPushButton#primary:pressed { background:#c23438; color:#ffffff; }")

# 参考 Tabby 风格:浅灰背景 + 白色圆角卡片 + 蓝色主按钮,设置集中在左侧栏
STYLE = """
/* ---------- 全局 ---------- */
QMainWindow, QStatusBar { background: #f2f4f8; }
QStatusBar {
    color: #8a93a3;
    font-size: 12px;
    min-height: 20px;
    max-height: 22px;
}
QLabel { color: #333333; }

/* ---------- 卡片 ---------- */
QGroupBox, QFrame#card {
    background: #ffffff;
    border: 1px solid #e6eaf0;
    border-radius: 10px;
}
QGroupBox {
    margin-top: 4px;
    padding: 15px 0px 4px 0px;  /* 左右留默认边距,避免叠加撑破窄栏 */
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
    path = os.path.join(tempfile.gettempdir(), "serial_assistant_check.png")
    pm.save(path, "PNG")
    return path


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


class SerialAssistant(QMainWindow):
    def __init__(self):
        super().__init__()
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

        self.setWindowTitle("串口助手")
        self.resize(940, 660)
        self.setMinimumSize(660, 440)  # 低于此尺寸时侧栏滚动、收发区收缩,控件不变形
        self.settings = QSettings("serial-assistant", "serial-assistant")  # 记忆窗口大小

        self._build_ui()
        self._restore_window_state()
        self.refresh_ports()

        self.autosend_timer = QTimer(self)
        self.autosend_timer.timeout.connect(self.do_send)

        # 自动换行:接收停止 N ms 后补一个换行,把连续收到的数据分成一帧一行
        self.wrap_timer = QTimer(self)
        self.wrap_timer.setSingleShot(True)
        self.wrap_timer.timeout.connect(self._wrap_newline)

        send_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        send_shortcut.activated.connect(self.do_send)

    # ---------- UI ----------

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        self.setStyleSheet(STYLE.replace("__CHECK_URL__", _make_check_png()))
        body = QHBoxLayout(root)
        body.setContentsMargins(12, 12, 12, 12)
        body.setSpacing(12)
        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_panes(), stretch=1)

    def _build_sidebar(self):
        """左侧设置栏:连接 / 接收设置 / 发送设置;窗口过矮时滚动,不挤压控件"""
        side = QWidget()
        side.setFixedWidth(220)  # 固定宽度:窗口变窄时压缩的是右侧收发区
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner_lay = QVBoxLayout(inner)
        inner_lay.setContentsMargins(0, 0, 0, 0)
        inner_lay.setSpacing(6)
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

        self.open_btn = QPushButton("打开")
        self.open_btn.setObjectName("primary")
        self.open_btn.clicked.connect(self.toggle_port)

        self.status_label = QLabel("● 已关闭")
        self.status_label.setStyleSheet(STATUS_CLOSED_STYLE)

        grid.addWidget(QLabel("串口"), 0, 0)
        grid.addWidget(self.port_combo, 0, 1)
        for row, (title, widget) in enumerate([
            ("波特率", self.baud_combo),
            ("数据位", self.databit_combo),
            ("停止位", self.stopbit_combo),
            ("校验位", self.parity_combo),
            ("流控", self.flow_combo),
        ], start=1):
            grid.addWidget(QLabel(title), row, 0)
            grid.addWidget(widget, row, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self.status_label, 6, 0, 1, 2)
        grid.addWidget(self.open_btn, 7, 0, 1, 2)
        return box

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

        title = QLabel("数据发送")
        title.setObjectName("pane_title")
        lay.addWidget(title)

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
        if self.ser is None:
            self.open_port()
        else:
            self.close_port()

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
            QMessageBox.critical(self, "打开串口失败", str(e))
            return

        self.worker = SerialWorker(self.ser)
        self.worker.data_received.connect(self.on_rx)
        self.worker.error_occurred.connect(self.on_serial_error)
        self.worker.start()

        self.rx_count = self.tx_count = 0
        self._update_counters()
        for w in (self.port_combo, self.baud_combo, self.databit_combo,
                  self.stopbit_combo, self.parity_combo, self.flow_combo):
            w.setEnabled(False)
        self.open_btn.setText("关闭")
        self.status_label.setText("● 已打开")
        self.status_label.setStyleSheet(STATUS_OPEN_STYLE)
        self.open_btn.setStyleSheet(BTN_DANGER_STYLE)  # 打开后按钮变红色(关闭操作)
        self.send_btn.setEnabled(True)
        self.statusBar().showMessage(f"已打开 {self.ser.port} @ {self.ser.baudrate}", 3000)

    def close_port(self):
        if self.autosend_check.isChecked():
            self.autosend_check.setChecked(False)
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
        for w in (self.port_combo, self.baud_combo, self.databit_combo,
                  self.stopbit_combo, self.parity_combo, self.flow_combo):
            w.setEnabled(True)
        self.open_btn.setText("打开")
        self.status_label.setText("● 已关闭")
        self.status_label.setStyleSheet(STATUS_CLOSED_STYLE)
        self.open_btn.setStyleSheet("")  # 恢复蓝色主按钮样式
        self.send_btn.setEnabled(False)

    def on_serial_error(self, msg: str):
        self.close_port()
        QMessageBox.critical(self, "串口错误", msg)

    def refresh_ports(self):
        """重新扫描串口设备;保留当前选中,数量变化时才在状态栏提示"""
        current = self.current_device()
        self.port_combo.clear()
        for p in serial.tools.list_ports.comports():
            self.port_combo.addItem(f"{p.device}  {p.description}", p.device)
        if self.port_combo.count() == 0:
            self.port_combo.addItem("(未检测到串口设备)", None)
            self._last_port_count = 0
            self.statusBar().showMessage("未检测到串口设备,可插入 USB 转串口后重新点开串口下拉框", 5000)
            return
        idx = self.port_combo.findData(current)
        if idx >= 0:
            self.port_combo.setCurrentIndex(idx)
        if self._last_port_count != self.port_combo.count():
            self._last_port_count = self.port_combo.count()
            self.statusBar().showMessage(f"检测到 {self.port_combo.count()} 个串口设备", 3000)

    # ---------- 收发 ----------

    def on_rx(self, data: bytes):
        if self.pause_check.isChecked():
            return  # 暂停:不再接收数据
        self.rx_count += len(data)
        self._update_counters()
        if self.rx_hex_radio.isChecked():
            raw = to_hex_display(data)
        else:
            raw = self._rx_decoder.decode(data)  # 增量解码,半字符留到下包
        text = self._log_prefix("RX", self.rx_encoding) + raw if self.timestamp_check.isChecked() else raw
        self._write_log(raw, text)  # 记录文件按所选类型存纯数据或带前缀行
        self._append_receive(text)

    def _log_prefix(self, direction: str, enc: str) -> str:
        name = "GBK" if enc == "gbk" else "UTF8"
        return f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] [{direction}][{name}] "

    def _write_log(self, raw: str, prefixed: str):
        f = self._log_file
        if f is not None:
            f.write((prefixed if self._log_kind == "log" else raw) + "\n")
            f.flush()

    def _log_prefix(self, direction: str, enc: str) -> str:
        name = "GBK" if enc == "gbk" else "UTF8"
        return f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] [{direction}][{name}] "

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
            self.rx_encoding = enc
            self._rx_decoder = codecs.getincrementaldecoder(enc)(errors="replace")
        else:
            self.tx_encoding = enc
        name = "ASCII(GBK)" if enc == "gbk" else "UTF8"
        side = "接收" if which == "rx" else "发送"
        self.statusBar().showMessage(f"{side}字符集:{name}", 3000)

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
            self.statusBar().showMessage(f"记录中({kind}):{path}", 3000)
        else:
            if self._log_file is not None:
                self._log_file.close()
                self._log_file = None
            self.statusBar().showMessage("已停止记录", 3000)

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
        if self.ser is None:
            self.statusBar().showMessage("请先打开串口", 3000)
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
                self.statusBar().showMessage(f"读取文件失败:{e}", 4000)
                return
            if not data:
                self.statusBar().showMessage("文件内容为空", 3000)
                return
            sent = to_hex_display(data)
        else:
            text = self.send_edit.toPlainText()
            if not text:
                self.statusBar().showMessage("发送内容为空", 3000)
                return
            if self.tx_hex_radio.isChecked():
                try:
                    data = parse_hex_text(text)
                except ValueError as e:
                    self.statusBar().showMessage(f"十六进制格式错误:{e}", 4000)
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
        n = self.worker.write(data)
        if n > 0:
            self.tx_count += n
            self._update_counters()
            if self.timestamp_check.isChecked():  # 日志模式:发送也回显一行
                line = self._log_prefix("TX", self.tx_encoding) + sent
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
            self.statusBar().showMessage(f"文件数据源:{path}", 3000)
        else:
            self._send_file_path = None

    def on_autosend_toggled(self, on: bool):
        if on:
            if self.ser is None:
                self.autosend_check.setChecked(False)
                self.statusBar().showMessage("请先打开串口再启用循环发送", 4000)
                return
            self.autosend_timer.start(self._loop_interval_ms())
        else:
            self.autosend_timer.stop()

    # ---------- 接收区操作 ----------

    def receive_edit_clear(self):
        self.receive_edit.clear()

    def save_receive(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存接收数据", "received.txt",
                                              "文本文件 (*.txt);;所有文件 (*)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.receive_edit.toPlainText())
            self.statusBar().showMessage(f"已保存到 {path}", 4000)
        except OSError as e:
            QMessageBox.critical(self, "保存失败", str(e))

    def _update_counters(self):
        self.rx_label.setText(f"RX: {self.rx_count}")
        self.tx_label.setText(f"TX: {self.tx_count}")

    def reset_counters(self):
        self.rx_count = self.tx_count = 0
        self._update_counters()

    def _restore_window_state(self):
        """恢复上次记住的窗口大小与收发区分隔位置"""
        size = self.settings.value("window/size", QSize(940, 660))
        if isinstance(size, QSize):
            self.resize(size)
        sizes = self.settings.value("window/splitter")
        if sizes:
            self.splitter.setSizes([int(v) for v in sizes])

    def closeEvent(self, event: QCloseEvent):
        self.close_port()
        if self._log_file is not None:  # 关窗时收尾记录文件
            self._log_file.close()
            self._log_file = None
        self.settings.setValue("window/size", self.size())  # 记住窗口大小
        self.settings.setValue("window/splitter", self.splitter.sizes())
        super().closeEvent(event)
