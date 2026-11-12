# -*- coding: utf-8 -*-
"""主窗口 UI"""

from datetime import datetime

import serial
import serial.tools.list_ports

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QCloseEvent, QFontDatabase, QKeySequence, QShortcut, QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .hex_utils import parse_hex_text, to_hex_display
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
QStatusBar { color: #8a93a3; }
QLabel { color: #333333; }

/* ---------- 卡片 ---------- */
QGroupBox, QFrame#card {
    background: #ffffff;
    border: 1px solid #e6eaf0;
    border-radius: 10px;
}
QGroupBox {
    margin-top: 4px;
    padding: 20px 0px 8px 0px;  /* 左右留默认边距,避免叠加撑破窄栏 */
}
QGroupBox::title {
    subcontrol-origin: border;
    subcontrol-position: top left;
    left: 12px;
    top: 6px;
    color: #98a2b3;
    font-weight: 600;
}
QScrollArea { background: transparent; border: none; }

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
QCheckBox { color: #333333; spacing: 6px; }
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #c6cedb;
    border-radius: 4px;
    background: #ffffff;
}
QCheckBox::indicator:hover { border-color: #1a73e8; }
QCheckBox::indicator:checked { background: #1a73e8; border-color: #1a73e8; }
QCheckBox::indicator:disabled { background: #eef1f6; border-color: #d5dae2; }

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
QLabel#counter {
    color: #5a6472;
    background: #f2f4f8;
    border-radius: 4px;
    padding: 2px 10px;
    font-family: "DejaVu Sans Mono", "Courier New", monospace;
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

        self.setWindowTitle("串口助手")
        self.resize(940, 660)
        self.setMinimumSize(660, 440)  # 低于此尺寸时侧栏滚动、收发区收缩,控件不变形

        self._build_ui()
        self.refresh_ports()

        self.autosend_timer = QTimer(self)
        self.autosend_timer.timeout.connect(self.do_send)

        send_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        send_shortcut.activated.connect(self.do_send)

    # ---------- UI ----------

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        self.setStyleSheet(STYLE)
        body = QHBoxLayout(root)
        body.setContentsMargins(12, 12, 12, 12)
        body.setSpacing(12)
        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_panes(), stretch=1)

    def _build_sidebar(self):
        """左侧设置栏:连接 / 接收设置 / 发送设置;窗口过矮时滚动,不挤压控件"""
        side = QWidget()
        side.setFixedWidth(170)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner_lay = QVBoxLayout(inner)
        inner_lay.setContentsMargins(0, 0, 0, 0)
        inner_lay.setSpacing(8)
        inner_lay.addWidget(self._build_connection_group())
        inner_lay.addWidget(self._build_receive_options_group())
        inner_lay.addWidget(self._build_send_options_group())
        inner_lay.addStretch()
        scroll.setWidget(inner)
        lay.addWidget(scroll)
        return side

    def _build_panes(self):
        """右侧收发面板:上方接收区(占主要空间),下方发送区"""
        panes = QWidget()
        lay = QVBoxLayout(panes)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(self._build_receive_pane(), stretch=1)
        lay.addWidget(self._build_send_pane())
        return panes

    def _build_connection_group(self):
        box = QGroupBox("连接")
        grid = QGridLayout(box)
        grid.setVerticalSpacing(4)

        self.port_combo = PortCombo(refresh=self.refresh_ports, popup_width=300)

        self.baud_combo = QComboBox()
        self.baud_combo.setEditable(True)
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
        grid.setVerticalSpacing(4)

        self.hex_display_check = QCheckBox("十六进制显示")
        self.timestamp_check = QCheckBox("显示时间戳")
        self.timestamp_check.setChecked(True)
        self.pause_check = QCheckBox("暂停显示")
        grid.addWidget(self.hex_display_check, 0, 0)
        grid.addWidget(self.timestamp_check, 1, 0)
        grid.addWidget(self.pause_check, 2, 0)
        grid.setColumnStretch(0, 1)
        return box

    def _build_send_options_group(self):
        box = QGroupBox("发送设置")
        grid = QGridLayout(box)
        grid.setVerticalSpacing(4)

        self.hex_send_check = QCheckBox("十六进制发送")
        self.newline_check = QCheckBox("发送新行(\\r\\n)")
        self.autosend_check = QCheckBox("自动发送")
        self.autosend_check.toggled.connect(self.on_autosend_toggled)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(10, 3600_000)
        self.interval_spin.setValue(1000)
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.valueChanged.connect(self.on_interval_changed)
        grid.addWidget(self.hex_send_check, 0, 0)
        grid.addWidget(self.newline_check, 1, 0)
        grid.addWidget(self.autosend_check, 2, 0)
        grid.addWidget(self.interval_spin, 3, 0)
        grid.setColumnStretch(0, 1)
        return box

    def _build_receive_pane(self):
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        strip = QHBoxLayout()
        clear_btn = QPushButton("清空接收")
        clear_btn.clicked.connect(self.receive_edit_clear)
        save_btn = QPushButton("保存数据")
        save_btn.clicked.connect(self.save_receive)
        self.rx_label = QLabel("RX: 0 字节")
        self.rx_label.setObjectName("counter")
        strip.addWidget(clear_btn)
        strip.addWidget(save_btn)
        strip.addStretch()
        strip.addWidget(self.rx_label)
        lay.addLayout(strip)

        self.receive_edit = QPlainTextEdit()
        self.receive_edit.setReadOnly(True)
        self.receive_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.receive_edit.setMinimumHeight(60)
        lay.addWidget(self.receive_edit, stretch=1)
        return card

    def _build_send_pane(self):
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        row = QHBoxLayout()
        self.send_edit = QPlainTextEdit()
        self.send_edit.setPlaceholderText("输入要发送的内容,Ctrl+Enter 发送")
        self.send_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.send_edit.setFixedHeight(76)
        self.send_btn = QPushButton("发送")
        self.send_btn.setObjectName("primary")
        self.send_btn.setFixedWidth(96)
        self.send_btn.clicked.connect(self.do_send)
        row.addWidget(self.send_edit, stretch=1)
        row.addWidget(self.send_btn)
        lay.addLayout(row)

        strip = QHBoxLayout()
        self.tx_label = QLabel("TX: 0 字节")
        self.tx_label.setObjectName("counter")
        strip.addStretch()
        strip.addWidget(self.tx_label)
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
        self.rx_count += len(data)
        self._update_counters()
        if self.pause_check.isChecked():
            return
        if self.hex_display_check.isChecked():
            text = to_hex_display(data)
        else:
            text = data.decode("utf-8", errors="replace")
        if self.timestamp_check.isChecked():
            text = f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] {text}"
        self._append_receive(text)

    def _append_receive(self, text: str):
        edit = self.receive_edit
        edit.moveCursor(QTextCursor.MoveOperation.End)
        edit.insertPlainText(text + "\n")
        doc = edit.document()
        if doc.characterCount() > MAX_TEXT_LEN:  # 超限时裁掉前一半
            cursor = QTextCursor(doc)
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            cursor.setPosition(doc.characterCount() // 2, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        edit.moveCursor(QTextCursor.MoveOperation.End)

    def do_send(self):
        if self.ser is None:
            self.statusBar().showMessage("请先打开串口", 3000)
            return
        text = self.send_edit.toPlainText()
        if not text:
            self.statusBar().showMessage("发送内容为空", 3000)
            return
        if self.hex_send_check.isChecked():
            try:
                data = parse_hex_text(text)
            except ValueError as e:
                self.statusBar().showMessage(f"十六进制格式错误:{e}", 4000)
                return
        else:
            data = text.encode("utf-8", errors="replace")
        if self.newline_check.isChecked():
            data += b"\r\n"
        n = self.worker.write(data)
        if n > 0:
            self.tx_count += n
            self._update_counters()

    def on_autosend_toggled(self, on: bool):
        if on:
            if self.ser is None:
                self.autosend_check.setChecked(False)
                self.statusBar().showMessage("请先打开串口再启用自动发送", 4000)
                return
            self.autosend_timer.start(self.interval_spin.value())
        else:
            self.autosend_timer.stop()

    def on_interval_changed(self, ms: int):
        if self.autosend_check.isChecked():
            self.autosend_timer.start(ms)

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
        self.rx_label.setText(f"RX: {self.rx_count} 字节")
        self.tx_label.setText(f"TX: {self.tx_count} 字节")

    def reset_counters(self):
        self.rx_count = self.tx_count = 0
        self._update_counters()

    def closeEvent(self, event: QCloseEvent):
        self.close_port()
        super().closeEvent(event)
