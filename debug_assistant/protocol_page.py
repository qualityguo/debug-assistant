# -*- coding: utf-8 -*-
"""遥测遥控指令页面:可装载插件,协议 JSON 模板组帧/解帧

布局:左栏(连接 + 协议模板加载与只读结构视图) | 中指令树 | 右参数表单+hex预览,
下方独立日志窗格(每帧:时间戳/方向/指令名 + 字段含义 + 原始 hex)。
连接收发复用收发页的 SerialWorker / NetManager 与日志风格。
"""

from datetime import datetime

import serial
import serial.tools.list_ports

from PyQt6.QtCore import QSettings, Qt, pyqtSignal
from PyQt6.QtGui import QFontDatabase, QIntValidator, QTextCursor
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .framer import FrameError, StreamParser, build_frame, build_frame_segments
from .hex_utils import parse_hex_text, to_hex_display
from .net import NetManager, local_addresses
from .protocol_def import ProtocolError, load_protocol, save_protocol
from . import theme
from .worker import SerialWorker
from .send_receive import (
    BAUD_RATES, DATA_BITS, FLOW_CONTROL, PARITY, PortCombo,
    STOP_BITS, _make_check_png,
    report_page_error,
)

# hex 预览按字段着色(循环取色)
SEG_COLORS = ["#1a73e8", "#e5484d", "#0f8a3d", "#b54708", "#7c3aed",
              "#0e7490", "#c026d3", "#4d7c0f"]

GAIN_HINTS = {
    "int": "整数,支持 0x 前缀",
    "bytes": "十六进制,如 AA 55",
}


class ProtocolPage(QWidget):
    """遥测遥控指令页:一个可多次实例化的插件页面"""

    status_message = pyqtSignal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ser = None
        self.worker = None
        self.net = None
        self.rx_count = 0
        self.tx_count = 0
        self.protocol = None  # 当前加载的 ProtocolDef
        self.parser = None  # StreamParser,随协议重建
        self._cmd_widgets = {}  # 字段名 -> 输入控件
        self._param_rows = []  # (FieldDef, 控件)
        self.settings = QSettings("debug-assistant", "debug-assistant")
        self._build_ui()
        self._restore_settings()
        self.refresh_ports()

    @property
    def is_connected(self) -> bool:
        return self.ser is not None or self.net is not None

    # ---------- UI 构建 ----------

    def _build_ui(self):
        self.setStyleSheet(theme.page_qss(_make_check_png()))
        body = QHBoxLayout(self)
        body.setContentsMargins(12, 2, 12, 12)
        body.setSpacing(12)
        body.addWidget(self._build_sidebar())
        # 上:指令树 + 参数表单;下:日志
        vsplit = QSplitter(Qt.Orientation.Vertical)
        vsplit.setChildrenCollapsible(False)
        vsplit.setHandleWidth(8)
        top = QWidget()
        top_lay = QHBoxLayout(top)
        top_lay.setContentsMargins(0, 0, 0, 0)
        top_lay.setSpacing(12)
        hsplit = QSplitter(Qt.Orientation.Horizontal)
        hsplit.setChildrenCollapsible(False)
        hsplit.setHandleWidth(8)
        hsplit.addWidget(self._build_cmd_tree_card())
        hsplit.addWidget(self._build_form_card())
        hsplit.setStretchFactor(0, 2)
        hsplit.setStretchFactor(1, 3)
        top_lay.addWidget(hsplit)
        vsplit.addWidget(top)
        vsplit.addWidget(self._build_log_card())
        vsplit.setStretchFactor(0, 7)
        vsplit.setStretchFactor(1, 3)
        vsplit.setSizes([460, 180])
        body.addWidget(vsplit, stretch=1)
        self.vsplit = vsplit
        self.hsplit = hsplit

    def _build_sidebar(self):
        side = QWidget()
        side.setFixedWidth(250)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner_lay = QVBoxLayout(inner)
        inner_lay.setContentsMargins(0, 0, 0, 0)
        inner_lay.setSpacing(8)
        inner_lay.addWidget(self._build_connection_group())
        inner_lay.addWidget(self._build_protocol_group(), stretch=1)
        scroll.setWidget(inner)
        lay.addWidget(scroll)
        return side

    def _build_connection_group(self):
        """连接栏:与收发页相同的连接方式/参数(代码结构照搬 send_receive)"""
        box = QGroupBox("连接")
        grid = QGridLayout(box)
        grid.setVerticalSpacing(2)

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
        self.stopbit_combo = QComboBox()
        for text, _ in STOP_BITS:
            self.stopbit_combo.addItem(text)
        self.parity_combo = QComboBox()
        for text, _ in PARITY:
            self.parity_combo.addItem(text)
        self.flow_combo = QComboBox()
        for text, _, _ in FLOW_CONTROL:
            self.flow_combo.addItem(text)

        self.serial_widget = QWidget()
        sg = QGridLayout(self.serial_widget)
        sg.setContentsMargins(0, 0, 0, 0)
        sg.setVerticalSpacing(2)
        for row, (title, w) in enumerate([
            ("波特率", self.baud_combo), ("数据位", self.databit_combo),
            ("停止位", self.stopbit_combo), ("校验位", self.parity_combo),
            ("流控", self.flow_combo),
        ]):
            sg.addWidget(QLabel(title), row, 0)
            sg.addWidget(w, row, 1)
        sg.setColumnStretch(1, 1)

        self.host_combo = PortCombo(refresh=self._refresh_local_addrs, popup_width=260)
        self.host_combo.setEditable(True)
        self.host_title = QLabel("本机地址")
        self.port_edit = QLineEdit()
        self.port_edit.setPlaceholderText("端口")
        self.port_edit.setValidator(QIntValidator(1, 65535, self))
        self.net_widget = QWidget()
        ng = QGridLayout(self.net_widget)
        ng.setContentsMargins(0, 0, 0, 0)
        ng.setVerticalSpacing(2)
        ng.addWidget(self.host_title, 0, 0)
        ng.addWidget(self.host_combo, 0, 1)
        ng.addWidget(QLabel("端口"), 1, 0)
        ng.addWidget(self.port_edit, 1, 1)
        ng.setColumnStretch(1, 1)
        self.net_widget.setVisible(False)

        self.open_btn = QPushButton("打开")
        self.open_btn.setObjectName("primary")
        self.open_btn.clicked.connect(self.toggle_port)
        self.status_label = QLabel("● 已关闭")
        self.status_label.setStyleSheet(theme.pill(False))

        grid.addWidget(QLabel("连接"), 0, 0)
        grid.addWidget(self.conn_type_combo, 0, 1)
        grid.addWidget(self.port_combo, 1, 0, 1, 2)
        grid.addWidget(self.serial_widget, 2, 0, 1, 2)
        grid.addWidget(self.net_widget, 2, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self.status_label, 3, 0, 1, 2)
        grid.addWidget(self.open_btn, 4, 0, 1, 2)
        return box

    def _build_protocol_group(self):
        """协议模板:加载/重载/导出 + 只读结构视图"""
        box = QGroupBox("协议模板")
        lay = QVBoxLayout(box)
        lay.setSpacing(4)

        row = QHBoxLayout()
        self.load_btn = QPushButton("加载 JSON…")
        self.load_btn.clicked.connect(self.on_load_protocol)
        self.reload_btn = QPushButton("重载")
        self.reload_btn.setToolTip("从上次加载的文件重新加载")
        self.reload_btn.clicked.connect(self._reload_protocol)
        self.export_btn = QPushButton("导出")
        self.export_btn.setToolTip("把当前协议导出为 JSON 文件")
        self.export_btn.clicked.connect(self.on_export_protocol)
        for b in (self.load_btn, self.reload_btn, self.export_btn):
            b.setObjectName("small_btn")
            row.addWidget(b)
        lay.addLayout(row)

        self.proto_file_label = QLabel("未加载协议")
        self.proto_file_label.setWordWrap(True)
        self.proto_file_label.setStyleSheet("color:#8a93a3; font-size:11px;")
        lay.addWidget(self.proto_file_label)

        self.struct_tree = QTreeWidget()
        self.struct_tree.setColumnCount(2)
        self.struct_tree.setHeaderLabels(["名称", "定义"])
        self.struct_tree.header().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents)
        self.struct_tree.header().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch)
        self.struct_tree.setStyleSheet(f"QTreeWidget{{background:{theme.colors()['tree_bg']};}}")
        lay.addWidget(self.struct_tree, stretch=1)
        return box

    def _build_cmd_tree_card(self):
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(4)
        title = QLabel("指令列表")
        title.setObjectName("pane_title")
        lay.addWidget(title)
        self.cmd_tree = QTreeWidget()
        self.cmd_tree.setHeaderHidden(True)
        self.cmd_tree.currentItemChanged.connect(self.on_cmd_selected)
        lay.addWidget(self.cmd_tree, stretch=1)
        return card

    def _build_form_card(self):
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # 目标选择行(TCP Server / UDP 模式)
        self.target_bar = QWidget()
        tb = QHBoxLayout(self.target_bar)
        tb.setContentsMargins(0, 0, 0, 0)
        tb.setSpacing(6)
        self.target_title = QLabel("客户端")
        self.target_title.setObjectName("pane_title")
        tb.addWidget(self.target_title)
        self.target_combo = QComboBox()
        self.target_combo.setMinimumWidth(180)
        tb.addWidget(self.target_combo, stretch=1)
        self.disconnect_btn = QPushButton("断开")
        self.disconnect_btn.setObjectName("small_btn")
        self.disconnect_btn.clicked.connect(self.on_disconnect_client)
        tb.addWidget(self.disconnect_btn)
        self.target_bar.setVisible(False)
        lay.addWidget(self.target_bar)

        self.cmd_title = QLabel("未选择指令")
        self.cmd_title.setObjectName("pane_title")
        self.cmd_note = QLabel("")
        self.cmd_note.setWordWrap(True)
        self.cmd_note.setStyleSheet("color:#8a93a3; font-size:11px;")
        lay.addWidget(self.cmd_title)
        lay.addWidget(self.cmd_note)

        # 参数表单(可滚动)
        self.form_inner = QWidget()
        self.form_lay = QFormLayout(self.form_inner)
        self.form_lay.setContentsMargins(0, 0, 0, 0)
        self.form_lay.setVerticalSpacing(4)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(self.form_inner)
        lay.addWidget(scroll, stretch=1)

        # hex 预览
        prev_title = QLabel("组帧预览")
        prev_title.setObjectName("pane_title")
        lay.addWidget(prev_title)
        self.preview_label = QLabel("—")
        self.preview_label.setWordWrap(True)
        self.preview_label.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.preview_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.preview_label)

        row = QHBoxLayout()
        self.send_btn = QPushButton("发送")
        self.send_btn.setObjectName("primary")
        self.send_btn.setEnabled(False)
        self.send_btn.clicked.connect(self.do_send_cmd)
        self.copy_btn = QPushButton("复制 hex")
        self.copy_btn.setObjectName("small_btn")
        self.copy_btn.clicked.connect(self.copy_hex)
        row.addWidget(self.send_btn, stretch=1)
        row.addWidget(self.copy_btn)
        lay.addLayout(row)

        # 手动 hex 直发(调试兜底)
        manual = QHBoxLayout()
        self.manual_edit = QLineEdit()
        self.manual_edit.setPlaceholderText("手动发送原始 hex,如 AA 55 02 …")
        self.manual_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.manual_btn = QPushButton("直发")
        self.manual_btn.setObjectName("small_btn")
        self.manual_btn.clicked.connect(self.do_send_manual)
        manual.addWidget(self.manual_edit, stretch=1)
        manual.addWidget(self.manual_btn)
        lay.addLayout(manual)
        return card

    def _build_log_card(self):
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("指令日志")
        title.setObjectName("pane_title")
        header.addWidget(title)
        self.raw_log_check = QCheckBox("原始日志")
        self.raw_log_check.setToolTip("未识别出帧时也按原始 hex 记录收到的数据")
        header.addWidget(self.raw_log_check)
        self.pause_check = QCheckBox("暂停显示")
        header.addWidget(self.pause_check)
        header.addStretch()
        self.rx_label = QLabel("RX: 0")
        self.rx_label.setObjectName("counter")
        self.tx_label = QLabel("TX: 0")
        self.tx_label.setObjectName("counter")
        header.addWidget(self.rx_label)
        header.addWidget(self.tx_label)
        clear_btn = QPushButton("清空")
        clear_btn.setObjectName("small_btn")
        clear_btn.clicked.connect(lambda: self.log_edit.clear())
        export_btn = QPushButton("导出日志")
        export_btn.setObjectName("small_btn")
        export_btn.clicked.connect(self.on_export_log)
        header.addWidget(clear_btn)
        header.addWidget(export_btn)
        lay.addLayout(header)

        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)  # 与数据日志一致,不折行
        self.log_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        lay.addWidget(self.log_edit, stretch=1)
        return card

    # ---------- 协议加载 ----------

    def on_load_protocol(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择协议模板", "", "协议模板 (*.json);;所有文件 (*)")
        if not path:
            return
        self._load_protocol(path)

    def _reload_protocol(self):
        if self.protocol is None:
            self.status_message.emit("尚未加载过协议模板", 3000)
            return
        self._load_protocol(self.protocol.source)

    def _load_protocol(self, path):
        try:
            proto = load_protocol(path)
        except ProtocolError as e:
            QMessageBox.critical(self, "协议加载失败", str(e))
            return
        self.protocol = proto
        self.parser = StreamParser(proto)
        self.proto_file_label.setText(f"{proto.name}\n{path}")
        self.settings.setValue("protocol/last_file", path)
        self._fill_struct_tree()
        self._fill_cmd_tree()
        self.status_message.emit(f"已加载协议:{proto.name}({len(proto.commands)} 条指令)", 4000)

    def on_export_protocol(self):
        if self.protocol is None:
            self.status_message.emit("尚未加载协议模板", 3000)
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出协议模板", "protocol.json", "协议模板 (*.json);;所有文件 (*)")
        if not path:
            return
        try:
            save_protocol(self.protocol, path)
            self.status_message.emit(f"已导出到 {path}", 4000)
        except OSError as e:
            QMessageBox.critical(self, "导出失败", str(e))

    def _fill_struct_tree(self):
        self.struct_tree.clear()
        if self.protocol is None:
            return
        root = QTreeWidgetItem(self.struct_tree, [self.protocol.name, ""])
        head = " ".join(f"{b:02X}" for b in self.protocol.header) or "(无)"
        tail = " ".join(f"{b:02X}" for b in self.protocol.tail) or "(无)"
        QTreeWidgetItem(root, ["帧头", head])
        QTreeWidgetItem(root, ["帧尾", tail])
        QTreeWidgetItem(root, ["字节序", "小端" if self.protocol.byteorder == "little" else "大端"])
        for cmd in self.protocol.commands:
            dirs = {"tx": "发送", "rx": "接收", "both": "收发"}[cmd.direction]
            node = QTreeWidgetItem(root, [f"{cmd.name}({dirs})", cmd.note])
            for name, desc in cmd.describe_rows():
                QTreeWidgetItem(node, [name, desc])
        root.setExpanded(True)

    def _fill_cmd_tree(self):
        self.cmd_tree.clear()
        if self.protocol is None:
            return
        for cmd in self.protocol.commands:
            if cmd.direction == "rx":
                continue  # 纯接收指令不能手动组帧发送
            item = QTreeWidgetItem(self.cmd_tree, [cmd.name])
            item.setData(0, Qt.ItemDataRole.UserRole, cmd)
            self.cmd_tree.addTopLevelItem(item)
        if self.cmd_tree.topLevelItemCount():
            self.cmd_tree.setCurrentItem(self.cmd_tree.topLevelItem(0))

    # ---------- 指令参数表单 ----------

    def on_cmd_selected(self, cur, _prev):
        self._clear_form()
        self.preview_label.setText("—")
        if cur is None:
            self.cmd_title.setText("未选择指令")
            self.cmd_note.setText("")
            self.send_btn.setEnabled(False)
            return
        cmd = cur.data(0, Qt.ItemDataRole.UserRole)
        if cmd is None:
            return
        self.cmd_title.setText(cmd.name)
        self.cmd_note.setText(cmd.note)
        for f in cmd.param_fields():
            widget = self._make_param_widget(f)
            self.form_lay.addRow(f"{f.name}", widget)
            self._param_rows.append((f, widget))
        self.send_btn.setEnabled(self.is_connected)
        self.update_preview()

    def _make_param_widget(self, f):
        if f.type == "enum" and f.options:
            combo = QComboBox()
            for value, label in sorted(f.options.items()):
                combo.addItem(f"{value} = {label}", value)
            if f.default is not None:
                idx = combo.findData(int(str(f.default), 0))
                if idx >= 0:
                    combo.setCurrentIndex(idx)
            combo.currentIndexChanged.connect(self.update_preview)
            return combo
        edit = QLineEdit()
        if f.default is not None:
            edit.setText(str(f.default))
        hint = GAIN_HINTS.get(f.type, "")
        if f.type == "int" and f.min is not None:
            hint = f"范围 {f.min}~{f.max if f.max is not None else '?'}"
        elif f.type == "str":
            hint = f"文本,最多 {f.size} 字节({f.encoding})"
        elif f.type == "bytes":
            hint = f"hex,最多 {f.size} 字节"
        elif f.type == "bcd":
            hint = f"十进制,最多 {f.size * 2} 位"
        elif f.type == "float":
            hint = "浮点数"
        edit.setPlaceholderText(hint)
        edit.textChanged.connect(self.update_preview)
        return edit

    def _clear_form(self):
        self._param_rows.clear()
        self._cmd_widgets.clear()
        while self.form_lay.rowCount():
            self.form_lay.removeRow(0)

    def _collect_params(self):
        params = {}
        for f, widget in self._param_rows:
            if isinstance(widget, QComboBox):
                params[f.name] = widget.currentData()
            else:
                params[f.name] = widget.text().strip()
        return params

    def update_preview(self, *args):
        if self.protocol is None or not self._param_rows:
            # 无参数指令也预览(选中即有默认帧)
            pass
        cmd = self._current_cmd()
        if cmd is None:
            return
        try:
            frame, segs = build_frame_segments(cmd, self._collect_params())
        except FrameError as e:
            self.preview_label.setText(f'<span style="color:#e5484d">{e}</span>')
            return
        except (ValueError, TypeError):
            self.preview_label.setText('<span style="color:#e5484d">参数格式未完成</span>')
            return
        parts = []
        for i, (name, data) in enumerate(segs):
            color = SEG_COLORS[i % len(SEG_COLORS)]
            parts.append(f'<span style="color:{color}" title="{name}">{to_hex_display(data)}</span>')
        self.preview_label.setText(" ".join(parts))
        self._last_frame = frame

    def _current_cmd(self):
        item = self.cmd_tree.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def copy_hex(self):
        try:
            frame = build_frame(self._current_cmd(), self._collect_params())
        except (FrameError, ValueError):
            return
        from PyQt6.QtWidgets import QApplication
        QApplication.clipboard().setText(to_hex_display(frame))
        self.status_message.emit("已复制组帧 hex", 2000)

    # ---------- 发送 ----------

    def do_send_cmd(self):
        cmd = self._current_cmd()
        if cmd is None:
            return
        try:
            frame = build_frame(cmd, self._collect_params())
        except FrameError as e:
            self.status_message.emit(f"组帧失败:{e}", 4000)
            return
        except (ValueError, TypeError) as e:
            self.status_message.emit(f"参数格式错误:{e}", 4000)
            return
        if self._send_bytes(frame):
            self._log_frame("TX", cmd.name, self._decode_tx_values(cmd, frame),
                            frame, peer=self._send_peer())

    def do_send_manual(self):
        text = self.manual_edit.text().strip()
        if not text:
            return
        try:
            data = parse_hex_text(text)
        except ValueError as e:
            self.status_message.emit(f"hex 格式错误:{e}", 4000)
            return
        if self._send_bytes(data):
            self._log_line(f"[{self._now()}] [TX] 手动 hex")
            self._log_line(f"    {to_hex_display(data)}")

    def _send_bytes(self, data: bytes) -> bool:
        if self.ser is None and self.net is None:
            self.status_message.emit("请先打开连接", 3000)
            return False
        if self.net is not None:
            peer = self._send_target()
            n = self.net.write(data, peer or None)
        else:
            n = self.worker.write(data)
        if n <= 0:
            self.status_message.emit("发送失败", 3000)
            return False
        self.tx_count += len(data)
        self._update_counters()
        return True

    def _send_target(self):
        """TCP Server 指定客户端 / UDP 远程主机,其余为空"""
        if self.net.mode == NetManager.MODE_TCP_SERVER:
            return self.target_combo.currentData() or ""
        if self.net.mode == NetManager.MODE_UDP:
            return self.target_combo.currentText().strip()
        return ""

    def _send_peer(self):
        peer = self._send_target()
        return f"[{peer}] " if peer else ""

    @staticmethod
    def _decode_tx_values(cmd, frame):
        """发送日志的字段含义:用解帧器对自发帧做一次解码(含 length/checksum)"""
        parser = StreamParser(cmd.protocol)
        parser.buf = bytearray(frame)
        status, dec = parser._match_commands(len(cmd.protocol.header))
        if status == "ok" and dec.ok:
            return dec.values
        return []

    # ---------- 接收 ----------

    def on_rx(self, data: bytes):
        self._handle_rx(data, "")

    def on_net_rx(self, data: bytes, peer: str):
        self._handle_rx(data, peer)

    def _handle_rx(self, data: bytes, peer: str):
        if self.pause_check.isChecked():
            return
        self.rx_count += len(data)
        self._update_counters()
        suffix = f"[{peer}]" if peer else ""
        frames = self.parser.feed(data) if self.parser else []
        for f in frames:
            title = f"✗ {f.error}" if not f.ok else f.cmd.name
            self._log_line(f"[{self._now()}] [RX]{suffix} {title}")
            if f.ok and f.cmd is not None:
                for name, text, meaning in f.values:
                    line = f"    {name} = {text}"
                    if meaning:
                        line += f" ({meaning})"
                    self._log_line(line)
            self._log_line(f"    {to_hex_display(f.raw)}")
        if not frames and self.raw_log_check.isChecked():
            self._log_line(f"[{self._now()}] [RX]{suffix} 原始")
            self._log_line(f"    {to_hex_display(data)}")

    @staticmethod
    def _now():
        return datetime.now().strftime("%H:%M:%S.%f")[:-3]

    def _log_line(self, text):
        edit = self.log_edit
        edit.moveCursor(QTextCursor.MoveOperation.End)
        edit.insertPlainText(text + "\n")
        edit.moveCursor(QTextCursor.MoveOperation.End)

    def _log_frame(self, direction, title, values, raw, peer=""):
        suffix = f"[{peer}]" if peer else ""
        self._log_line(f"[{self._now()}] [{direction}]{suffix} {title}")
        for name, text, meaning in values:
            line = f"    {name} = {text}"
            if meaning:
                line += f" ({meaning})"
            self._log_line(line)
        self._log_line(f"    {to_hex_display(raw)}")

    def on_export_log(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "保存指令日志", "command.log", "日志文件 (*.log *.txt);;所有文件 (*)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log_edit.toPlainText())
            self.status_message.emit(f"日志已保存到 {path}", 4000)
        except OSError as e:
            QMessageBox.critical(self, "保存失败", str(e))

    def _update_counters(self):
        self.rx_label.setText(f"RX: {self.rx_count}")
        self.tx_label.setText(f"TX: {self.tx_count}")

    # ---------- 连接(照搬收发页逻辑) ----------

    def _apply_conn_mode(self):
        serial = self.conn_type_combo.currentIndex() == 0
        self.port_combo.setVisible(serial)
        self.serial_widget.setVisible(serial)
        self.net_widget.setVisible(not serial)
        if not serial:
            self._apply_net_fields()

    def _net_mode(self):
        return {1: NetManager.MODE_TCP_CLIENT, 2: NetManager.MODE_TCP_SERVER,
                3: NetManager.MODE_UDP}[self.conn_type_combo.currentIndex()]

    def _apply_net_fields(self):
        mode = self._net_mode()
        client = mode == NetManager.MODE_TCP_CLIENT
        self.host_title.setText("远程" if client else "本地")
        self.host_combo.setEditable(client)
        cur = self.host_combo.currentText()
        self.host_combo.blockSignals(True)
        self.host_combo.clear()
        if client:
            hosts = self.settings.value("protocol/remote_hosts", [], type=list)
            self.host_combo.addItems(hosts or ["127.0.0.1"])
            self.host_combo.lineEdit().setPlaceholderText("如 192.168.1.100")
        else:
            self.host_combo.addItems(local_addresses())
        idx = self.host_combo.findText(cur)
        self.host_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.host_combo.blockSignals(False)

    def _refresh_local_addrs(self):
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

    def current_device(self):
        data = self.port_combo.currentData()
        if data:
            return data
        text = self.port_combo.currentText().split()
        return text[0] if text else None

    def refresh_ports(self):
        current = self.current_device()
        self.port_combo.clear()
        for p in serial.tools.list_ports.comports():
            self.port_combo.addItem(f"{p.device}  {p.description}", p.device)
        if self.port_combo.count() == 0:
            self.port_combo.addItem("(未检测到串口设备)", None)
        idx = self.port_combo.findData(current)
        if idx >= 0:
            self.port_combo.setCurrentIndex(idx)

    def toggle_port(self):
        if self.ser is None and self.net is None:
            if self.conn_type_combo.currentIndex() == 0:
                self.open_port()
            else:
                self.open_net()
        else:
            self.close_port()
            self.close_net()

    def _set_conn_ui_open(self, opened: bool):
        for w in (self.conn_type_combo, self.port_combo, self.baud_combo,
                  self.databit_combo, self.stopbit_combo, self.parity_combo,
                  self.flow_combo, self.host_combo, self.port_edit):
            w.setEnabled(not opened)
        self.open_btn.setText("关闭" if opened else "打开")
        self.status_label.setText("● 已打开" if opened else "● 已关闭")
        self.status_label.setStyleSheet(theme.pill(opened))
        self.open_btn.setStyleSheet(theme.DANGER_BTN if opened else "")
        self.send_btn.setEnabled(opened and self._current_cmd() is not None)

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
        self._set_conn_ui_open(True)
        self.status_message.emit(f"已打开 {self.ser.port} @ {self.ser.baudrate}", 3000)

    def close_port(self):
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

    def on_serial_error(self, msg: str):
        self.close_port()
        report_page_error(self, "串口错误", msg)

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
            self.status_label.setText("● 连接中…")
            self.status_label.setStyleSheet(theme.pill(False))
            self.open_btn.setText("关闭")
            self.open_btn.setStyleSheet(theme.DANGER_BTN)
        else:
            self._set_conn_ui_open(True)
        self._update_target_bar()
        verb = {"tcp-server": f"监听 {host or '0.0.0.0'}:{port}",
                "tcp-client": f"连接 {host}:{port}",
                "udp": f"绑定 {host or '0.0.0.0'}:{port}"}[mode]
        self.status_message.emit(verb, 3000)

    def close_net(self):
        if self.net is None:
            return
        self.net.stop()
        self.net.deleteLater()
        self.net = None
        self._set_conn_ui_open(False)
        self.target_combo.clear()
        self._update_target_bar()

    def on_net_established(self):
        if self.net is None:
            return
        self._set_conn_ui_open(True)

    def on_net_error(self, msg: str):
        self.close_net()
        report_page_error(self, "网络错误", msg)

    def on_clients_changed(self, peers: list):
        self.target_combo.blockSignals(True)
        self.target_combo.clear()
        self.target_combo.addItem(f"全部({len(peers)}个连接)", None)
        for p in peers:
            self.target_combo.addItem(p, p)
        self.target_combo.blockSignals(False)

    def on_disconnect_client(self):
        if self.net is None or self.net.mode != NetManager.MODE_TCP_SERVER:
            return
        self.net.disconnect_client(self.target_combo.currentData())

    def _update_target_bar(self):
        if not hasattr(self, "target_bar"):
            return
        net_mode = self.net.mode if self.net is not None else self._net_mode()
        net = self.conn_type_combo.currentIndex() != 0
        server = net and net_mode == NetManager.MODE_TCP_SERVER
        udp = net and net_mode == NetManager.MODE_UDP
        self.target_bar.setVisible(server or udp)
        self.disconnect_btn.setVisible(server)
        self.target_combo.setEditable(udp)
        if udp:
            self.target_title.setText("远程主机")
            remotes = self.settings.value("protocol/udp_remotes", [], type=list)
            cur = self.target_combo.currentText()
            self.target_combo.blockSignals(True)
            self.target_combo.clear()
            self.target_combo.addItems(remotes or ["192.168.1.100:8080"])
            idx = self.target_combo.findText(cur)
            self.target_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.target_combo.blockSignals(False)
            self.target_combo.lineEdit().setPlaceholderText("如 192.168.1.100:8080")
        else:
            self.target_title.setText("客户端")
            if server and self.target_combo.count() == 0:
                self.on_clients_changed([])

    def _remember_net_settings(self):
        port = self.port_edit.text().strip()
        if port:
            self.settings.setValue("protocol/port", port)
        host = self.host_combo.currentText().strip()
        if self.host_combo.isEditable() and host:
            hosts = [h for h in self.settings.value("protocol/remote_hosts", [], type=list)
                     if h != host]
            hosts.insert(0, host)
            self.settings.setValue("protocol/remote_hosts", hosts[:8])
        remote = self.target_combo.currentText().strip()
        if self.net is not None and self.net.mode == NetManager.MODE_UDP and remote:
            remotes = [r for r in self.settings.value("protocol/udp_remotes", [], type=list)
                       if r != remote]
            remotes.insert(0, remote)
            self.settings.setValue("protocol/udp_remotes", remotes[:8])

    # ---------- 记忆恢复 / 收尾 ----------

    def _restore_settings(self):
        path = self.settings.value("protocol/last_file", "")
        if path:
            try:
                self._load_protocol(path)  # 上次模板自动重载
            except Exception:
                pass
        port = self.settings.value("protocol/port", "")
        if port:
            self.port_edit.setText(str(port))
        vs = self.settings.value("protocol/vsplit")
        if vs:
            self.vsplit.setSizes([int(v) for v in vs])
        hs = self.settings.value("protocol/hsplit")
        if hs:
            self.hsplit.setSizes([int(v) for v in hs])

    def shutdown(self):
        """关闭实例:停连接、记忆设置(由标签壳在关标签/关窗时调用)"""
        self.close_port()
        self.close_net()
        self._remember_net_settings()
        self.settings.setValue("protocol/vsplit", self.vsplit.sizes())
        self.settings.setValue("protocol/hsplit", self.hsplit.sizes())
