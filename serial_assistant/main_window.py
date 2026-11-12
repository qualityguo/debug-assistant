# -*- coding: utf-8 -*-
"""主窗口 UI"""

from datetime import datetime

import serial
import serial.tools.list_ports

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QCloseEvent, QFontDatabase, QKeySequence, QShortcut, QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .hex_utils import parse_hex_text, to_hex_display
from .worker import SerialWorker

BAUD_RATES = ["9600", "115200", "4800", "19200", "38400", "57600",
              "1200", "2400", "230400", "460800", "921600"]

DATA_BITS = [("8", serial.EIGHTBITS), ("7", serial.SEVENBITS),
             ("6", serial.SIXBITS), ("5", serial.FIVEBITS)]

STOP_BITS = [("1", serial.STOPBITS_ONE), ("1.5", serial.STOPBITS_ONE_POINT_FIVE),
             ("2", serial.STOPBITS_TWO)]

PARITY = [("None", serial.PARITY_NONE), ("Even", serial.PARITY_EVEN), ("Odd", serial.PARITY_ODD)]

FLOW_CONTROL = [("无", False, False), ("硬件 RTS/CTS", True, False), ("软件 XON/XOFF", False, True)]

MAX_TEXT_LEN = 2_000_000  # 接收区字符上限,防止长时间运行内存膨胀


class SerialAssistant(QMainWindow):
    def __init__(self):
        super().__init__()
        self.ser = None
        self.worker = None
        self.rx_count = 0
        self.tx_count = 0

        self.setWindowTitle("串口助手")
        self.resize(860, 640)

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
        layout = QVBoxLayout(root)
        layout.addWidget(self._build_port_group())
        layout.addWidget(self._build_receive_group(), stretch=1)
        layout.addWidget(self._build_send_group())

    def _build_port_group(self):
        box = QGroupBox("串口设置")
        grid = QGridLayout(box)

        self.port_combo = QComboBox()
        refresh_btn = QPushButton("刷新")
        refresh_btn.clicked.connect(self.refresh_ports)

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

        self.open_btn = QPushButton("打开串口")
        self.open_btn.setMinimumWidth(110)
        self.open_btn.clicked.connect(self.toggle_port)

        self.status_label = QLabel("● 已关闭")
        self.status_label.setStyleSheet("color: gray; font-weight: bold;")

        for col, (title, widget) in enumerate([
            ("串口", self.port_combo), ("波特率", self.baud_combo),
            ("数据位", self.databit_combo), ("停止位", self.stopbit_combo),
            ("校验位", self.parity_combo), ("流控", self.flow_combo),
        ]):
            grid.addWidget(QLabel(title), 0, col)
            grid.addWidget(widget, 1, col)
        grid.addWidget(refresh_btn, 1, 6)
        grid.addWidget(self.open_btn, 0, 7)
        grid.addWidget(self.status_label, 1, 7)
        grid.setColumnStretch(0, 2)
        return box

    def _build_receive_group(self):
        box = QGroupBox("接收区")
        layout = QVBoxLayout(box)

        bar = QHBoxLayout()
        self.hex_display_check = QCheckBox("十六进制显示")
        self.timestamp_check = QCheckBox("显示时间戳")
        self.timestamp_check.setChecked(True)
        self.pause_check = QCheckBox("暂停显示")
        clear_btn = QPushButton("清空接收")
        clear_btn.clicked.connect(self.receive_edit_clear)
        save_btn = QPushButton("保存数据")
        save_btn.clicked.connect(self.save_receive)
        self.rx_label = QLabel("RX: 0 字节")
        for w in (self.hex_display_check, self.timestamp_check, self.pause_check):
            bar.addWidget(w)
        bar.addStretch()
        bar.addWidget(clear_btn)
        bar.addWidget(save_btn)
        bar.addWidget(self.rx_label)
        layout.addLayout(bar)

        self.receive_edit = QPlainTextEdit()
        self.receive_edit.setReadOnly(True)
        self.receive_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        layout.addWidget(self.receive_edit)
        return box

    def _build_send_group(self):
        box = QGroupBox("发送区")
        layout = QVBoxLayout(box)

        bar = QHBoxLayout()
        self.hex_send_check = QCheckBox("十六进制发送")
        self.newline_check = QCheckBox("发送新行(\\r\\n)")
        self.autosend_check = QCheckBox("自动发送")
        self.autosend_check.toggled.connect(self.on_autosend_toggled)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(10, 3600_000)
        self.interval_spin.setValue(1000)
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.valueChanged.connect(self.on_interval_changed)
        self.tx_label = QLabel("TX: 0 字节")
        for w in (self.hex_send_check, self.newline_check, self.autosend_check, self.interval_spin):
            bar.addWidget(w)
        bar.addStretch()
        bar.addWidget(self.tx_label)
        layout.addLayout(bar)

        bottom = QHBoxLayout()
        self.send_edit = QPlainTextEdit()
        self.send_edit.setPlaceholderText("输入要发送的内容,Ctrl+Enter 发送")
        self.send_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.send_btn = QPushButton("发送")
        self.send_btn.setMinimumWidth(90)
        self.send_btn.clicked.connect(self.do_send)
        bottom.addWidget(self.send_edit, stretch=1)
        bottom.addWidget(self.send_btn)
        layout.addLayout(bottom)
        return box

    # ---------- 串口开关 ----------

    def current_device(self):
        return self.port_combo.currentData() or self.port_combo.currentText().split()[0]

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
        self.open_btn.setText("关闭串口")
        self.status_label.setText("● 已打开")
        self.status_label.setStyleSheet("color: green; font-weight: bold;")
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
        self.open_btn.setText("打开串口")
        self.status_label.setText("● 已关闭")
        self.status_label.setStyleSheet("color: gray; font-weight: bold;")

    def on_serial_error(self, msg: str):
        self.close_port()
        QMessageBox.critical(self, "串口错误", msg)

    def refresh_ports(self):
        self.port_combo.clear()
        for p in serial.tools.list_ports.comports():
            self.port_combo.addItem(f"{p.device}  {p.description}", p.device)
        if self.port_combo.count() == 0:
            self.port_combo.addItem("(未检测到串口设备)", None)
            self.statusBar().showMessage("未检测到串口设备,可插入 USB 转串口后点「刷新」", 5000)
        else:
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
