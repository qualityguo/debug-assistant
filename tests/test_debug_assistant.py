#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""调试助手自动化测试:
1. hex 解析/显示单元测试
2. 用伪终端(pty)做真实打开-收-发回环测试(offscreen 模式)

运行: ~/qt/.venv/bin/python tests/test_debug_assistant.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtWidgets import QApplication

from debug_assistant.hex_utils import checksum_bytes, parse_escapes, parse_hex_text, to_hex_display
from debug_assistant.send_receive import SendReceivePage

app = QApplication([])
failures = []


def check(name, cond):
    print(("✅" if cond else "❌"), name)
    if not cond:
        failures.append(name)


# ---------- 1. 十六进制解析 ----------
check("hex: 'AA BB'", parse_hex_text("AA BB") == b"\xaa\xbb")
check("hex: '0xAA,0x0B'", parse_hex_text("0xAA,0x0B") == b"\xaa\x0b")
check("hex: 'A B'(单字符补零)", parse_hex_text("A B") == b"\x0a\x0b")
check("hex: 小写 aabb", parse_hex_text("aabb") == b"\xaa\xbb")
try:
    parse_hex_text("GG")
    check("hex: 非法字符应报错", False)
except ValueError:
    check("hex: 非法字符应报错", True)
check("hex 显示", to_hex_display(b"\xde\xad\x01") == "DE AD 01")

# ---------- 1b. 转义解析与校验 ----------
check("转义: \\n", parse_escapes("A\\nB") == "A\nB")
check("转义: \\x41", parse_escapes("\\x41BC") == "ABC")
check("转义: \\t\\\\原样保留未识别", parse_escapes("a\\tb\\\\c\\q") == "a\tb\\c\\q")
check("校验: 累加和 SUM8", checksum_bytes(b"AB", "累加和(SUM8)") == b"AB\x83")
check("校验: 异或 XOR", checksum_bytes(b"AB", "异或(XOR)") == b"AB\x03")
check("校验: CRC16(Modbus)", checksum_bytes(b"\x01\x03\x00\x00\x00\x02", "CRC16(Modbus)")
      == b"\x01\x03\x00\x00\x00\x02\xc4\x0b")
check("校验: 自定义未实现不追加", checksum_bytes(b"AB", "自定义") == b"AB")

# ---------- 2. pty 回环 ----------
import pty

master_fd, slave_fd = pty.openpty()
os.set_blocking(master_fd, False)
slave_path = os.ttyname(slave_fd)
print("伪终端:", slave_path)

win = SendReceivePage()
idx = win.port_combo.count()
win.port_combo.addItem(slave_path, slave_path)
win.port_combo.setCurrentIndex(idx)
check("打开串口", (win.open_port() or True) and win.ser is not None)
app.processEvents()

# RX:主端写入 -> 助手收到(时间戳默认关,测试先打开)
win.timestamp_check.setChecked(True)
payload = "hello-串口-123"
os.write(master_fd, payload.encode("utf-8"))
deadline = time.time() + 3
while time.time() < deadline and win.rx_count < len(payload.encode("utf-8")):
    app.processEvents()
    time.sleep(0.02)
check(f"接收 RX 计数 = {win.rx_count}", win.rx_count == len(payload.encode("utf-8")))
# 串口数据分片到达,空闲后合并成一帧写入,带日志前缀(时间戳+方向+字符集);剥掉前缀拼接再匹配
import re

deadline = time.time() + 2
while time.time() < deadline and not win.receive_edit.toPlainText():
    app.processEvents(); time.sleep(0.02)
contents = "".join(
    re.sub(r"^\[[^\]]*\](\s*\[[^\]]*\])* ?", "", line)
    for line in win.receive_edit.toPlainText().splitlines()
)
check("接收区包含内容(忽略分片与前缀)", "hello" in contents and "-123" in contents)
check("时间戳已加", "[" in win.receive_edit.toPlainText())

# 记录:接收帧写入文件,数据文件存纯数据 / 日志文件存时间戳+方向+字符集+数据
import tempfile

log_path = os.path.join(tempfile.gettempdir(), "sa_test_record.log")
win._log_file = open(log_path, "w", encoding="utf-8")
win._log_kind = "log"  # 日志文件类型
win.timestamp_check.setChecked(True)
os.write(master_fd, b"LOG1")
deadline = time.time() + 2
while time.time() < deadline and "LOG1" not in open(log_path, encoding="utf-8").read():
    app.processEvents(); time.sleep(0.02)
win._log_kind = "data"  # 数据文件类型
win.timestamp_check.setChecked(False)
os.write(master_fd, b"LOG2")
deadline = time.time() + 2
while time.time() < deadline and "LOG2" not in open(log_path, encoding="utf-8").read():
    app.processEvents(); time.sleep(0.02)
win._log_file.close()
win._log_file = None
lines = open(log_path, encoding="utf-8").read().splitlines()
# 分片到达,逐行剥掉日志前缀(时间戳/方向/字符集)后拼接再匹配
joined = "".join(re.sub(r"^\[[^\]]*\](\s*\[[^\]]*\])* ?", "", ln) for ln in lines)
check("记录:带日志前缀帧", any(ln.startswith("[") and "[RX]" in ln for ln in lines) and "LOG1" in joined)
check("记录:纯数据帧", "LOG2" in joined and not any("[RX]" in ln for ln in lines if "LOG2" in ln))

# 暂停显示:勾选后不再接收数据
win.pause_check.setChecked(True)
paused_before = win.rx_count
os.write(master_fd, b"PAUSED")
t = time.time() + 0.5
while time.time() < t:
    app.processEvents(); time.sleep(0.02)
check("暂停后不接收数据", win.rx_count == paused_before and "PAUSED" not in win.receive_edit.toPlainText())
win.pause_check.setChecked(False)
os.write(master_fd, b"RESUME")
t = time.time() + 2
while time.time() < t and win.rx_count == paused_before:
    app.processEvents(); time.sleep(0.02)
deadline = time.time() + 2
while time.time() < deadline and ("RESUME" not in win.receive_edit.toPlainText().replace("\n", "")):
    app.processEvents(); time.sleep(0.02)
check("取消暂停恢复接收", win.rx_count > paused_before and "RESUME" in win.receive_edit.toPlainText().replace("\n", ""))

# HEX 显示开关(ASCII/HEX 单选)
win.rx_hex_radio.setChecked(True)
check("接收 HEX/ASCII 二选一", win.rx_hex_radio.isChecked() and not win.rx_ascii_radio.isChecked())
win.receive_edit_clear()
os.write(master_fd, b"\xde\xad")
deadline = time.time() + 2
while time.time() < deadline and "DE" not in win.receive_edit.toPlainText():
    app.processEvents()
    time.sleep(0.02)
display = win.receive_edit.toPlainText()
check("HEX 显示 DE/AD(分片独立成行)", "DE" in display and "AD" in display)
win.rx_ascii_radio.setChecked(True)

# HEX 发送(单选到 HEX 后按十六进制解析)
tx_before = win.tx_count
win.tx_hex_radio.setChecked(True)
win.send_edit.setPlainText("DE AD")
win.do_send()
app.processEvents()
time.sleep(0.3)
for _ in range(50):
    app.processEvents()
    time.sleep(0.02)
hex_back = b""
deadline = time.time() + 1.0
while time.time() < deadline:
    app.processEvents()
    try:
        hex_back += os.read(master_fd, 4096)
    except BlockingIOError:
        pass
    time.sleep(0.01)
check("HEX 发送收到字节 \\xde\\xad", b"\xde\xad" in hex_back)
check("HEX 发送 TX 计数 +2", win.tx_count == tx_before + 2)
win.tx_ascii_radio.setChecked(True)

# 解析转义发送:文本里的 \x41 转成字节 A,\n 转成换行
tx_prev = win.tx_count
win.escape_check.setChecked(True)
win.send_edit.setPlainText("A\\x41\\n")
win.do_send()
app.processEvents(); time.sleep(0.3)
esc_back = b""
deadline = time.time() + 1.0
while time.time() < deadline:
    app.processEvents()
    try:
        esc_back += os.read(master_fd, 4096)
    except BlockingIOError:
        pass
    time.sleep(0.01)
check("解析转义发送 AA\\n", esc_back == b"AA\n")
check("解析转义 TX 计数", win.tx_count == tx_prev + 3)
win.escape_check.setChecked(False)

# 自动校验发送:累加和,AB 后追加 0x83
tx_prev = win.tx_count
win.checksum_check.setChecked(True)
win.send_edit.setPlainText("AB")
win.do_send()
app.processEvents(); time.sleep(0.3)
sum_back = b""
deadline = time.time() + 1.0
while time.time() < deadline:
    app.processEvents()
    try:
        sum_back += os.read(master_fd, 4096)
    except BlockingIOError:
        pass
    time.sleep(0.01)
check("自动校验发送 AB+SUM8", sum_back == b"AB\x83")
win.checksum_check.setChecked(False)

# TX:助手发送 -> 主端回读(pty 默认带回显,只断言包含)
tx_prev = win.tx_count
win.send_edit.setPlainText("ATZ")
win.do_send()
app.processEvents()
time.sleep(0.3)
for _ in range(50):
    app.processEvents()
    time.sleep(0.02)
try:
    back = os.read(master_fd, 4096)
except BlockingIOError:
    back = b""
check(f"发送回读包含 ATZ (得到 {back!r})", b"ATZ" in back)
check("TX 计数 +3", win.tx_count == tx_prev + 3)

# 空发送与未开串口提示不崩溃
win.send_edit.setPlainText("")
win.do_send()
check("空发送不崩溃", True)

win.close_port()
check("关闭后 ser 为 None", win.ser is None)
win.shutdown()

# ---------- 3. 多实例标签壳 ----------
from PyQt6.QtNetwork import QTcpServer
from PyQt6.QtCore import QSettings
from debug_assistant.main_window import MainWindow

# 先清掉历史标签记忆再建壳,避免上次运行/真实使用留下的标签数污染本段断言
for k in ("tabs/keys", "tabs/titles", "tabs/current"):
    QSettings("debug-assistant", "debug-assistant").remove(k)

shell = MainWindow()
check("首启默认双标签(收发+终端)", shell.tabs.count() == 2
      and shell.tabs.tabText(0) == "收发" and shell.tabs.tabText(1) == "终端")
shell.tabs.setCurrentIndex(0)  # 恢复后当前标签在最后,先回到首个收发实例
p1 = shell.current_page()
p2 = shell.add_page()
check("加号新建收发实例", shell.tabs.count() == 3 and shell.tabs.tabText(2) == "收发 2")
check("实例互不共享控件", p1 is not p2 and p1.receive_edit is not p2.receive_edit)

# 关闭未连接的标签:直接关
shell.close_tab(2)
check("未连接标签直接关闭", shell.tabs.count() == 2)

# 关闭已连接的标签:弹确认,选"否"保留,选"是"关闭并断开
from PyQt6.QtWidgets import QMessageBox

p2 = shell.add_page()
p2.conn_type_combo.setCurrentIndex(3)  # UDP
p2.open_net()
check("实例2 已打开 UDP", p2.is_connected)
orig_question = QMessageBox.question
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.No)
shell.close_tab(2)
check("确认选否则标签保留", shell.tabs.count() == 3 and p2.is_connected)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
shell.close_tab(2)
check("确认选是则关闭并断开", shell.tabs.count() == 2 and not p2.is_connected)
QMessageBox.question = orig_question

# 两个实例经 TCP 回环互发:实例1 作 Server,实例2 作 Client,验证实例完全独立
probe = QTcpServer()
probe.listen()  # 先探测一个空闲端口再让给业务
port = probe.serverPort()
probe.close()

shell.tabs.setCurrentIndex(0)  # 回到首个收发实例做 TCP 服务端
pa = shell.current_page()
pa.conn_type_combo.setCurrentIndex(2)  # TCP Server
pa.host_combo.setCurrentText("127.0.0.1")
pa.port_edit.setText(str(port))
pa.open_net()
pb = shell.add_page()
pb.conn_type_combo.setCurrentIndex(1)  # TCP Client
pb.host_combo.setCurrentText("127.0.0.1")
pb.port_edit.setText(str(port))
pb.open_net()
deadline = time.time() + 3
while time.time() < deadline and not pb.send_btn.isEnabled():
    app.processEvents(); time.sleep(0.02)
check("实例2 连上实例1 的服务端", pb.is_connected and pb.send_btn.isEnabled())
pb.send_edit.setPlainText("PING")
pb.do_send()
deadline = time.time() + 3
while time.time() < deadline and "PING" not in pa.receive_edit.toPlainText():
    app.processEvents(); time.sleep(0.02)
check("跨实例收到数据", "PING" in pa.receive_edit.toPlainText())
check("实例1 收计数独增", pa.rx_count == 4 and pa.tx_count == 0)
check("实例2 发计数独增", pb.tx_count == 4 and pb.rx_count == 0)
# 日志模式默认开:实例2 日志框只有自己发送的 TX 回显行,没有从网络收到的 RX 行
check("实例2 自身未收到回显(仅 TX 回显,无 RX)",
      "TX" in pb.receive_edit.toPlainText() and "RX" not in pb.receive_edit.toPlainText())

# 关窗记忆:保存标签列表,新壳恢复;随后清掉测试写入的记忆,不污染真实配置
shell.close()
check("关窗后逐页断开", not pa.is_connected and not pb.is_connected)
shell2 = MainWindow()
check("重启恢复上次标签", shell2.tabs.count() == 3
      and shell2.tabs.tabText(0) == "收发" and shell2.tabs.tabText(1) == "终端")

# 加号菜单:列出全部插件,点选新建对应实例
menu = shell2._plus_menu()
check("加号菜单列出 收发/终端/指令", [a.text() for a in menu.actions()] == ["收发", "终端", "指令"])
n = shell2.tabs.count()
menu.actions()[0].trigger()
check("加号选收发新建", shell2.tabs.count() == n + 1
      and shell2.tabs.tabText(n).startswith("收发"))
menu.actions()[1].trigger()
check("加号选终端新建", shell2.tabs.count() == n + 2
      and shell2.tabs.tabText(n + 1).startswith("终端"))
shell2.close()
for k in ("tabs/keys", "tabs/titles", "tabs/current"):
    shell2.settings.remove(k)

# ---------- 4. 终端页面(串口 pty 回环 + ANSI 渲染 + 记录 + SSH 参数) ----------
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QFileDialog, QLineEdit
from debug_assistant.terminal import TerminalPage

# 清掉历史 SSH 连接记忆,避免真实使用留下的主机/端口污染默认值断言
for k in ("terminal/ssh_host", "terminal/ssh_port", "terminal/ssh_user"):
    QSettings("debug-assistant", "debug-assistant").remove(k)

tp = TerminalPage()
check("终端默认串口模式", tp.conn_type_combo.currentIndex() == 0
      and not tp.serial_widget.isHidden() and tp.ssh_widget.isHidden())

# SSH 面板:默认参数 + 密码密文
tp.conn_type_combo.setCurrentIndex(1)
check("SSH 默认参数 127.0.0.1/22/root/空", tp.ssh_host_edit.text() == "127.0.0.1"
      and tp.ssh_port_edit.text() == "22" and tp.ssh_user_edit.text() == "root"
      and tp.ssh_pass_edit.text() == "")
check("密码密文回显", tp.ssh_pass_edit.echoMode() == QLineEdit.EchoMode.Password)
check("切到 SSH 面板", not tp.ssh_widget.isHidden() and tp.serial_widget.isHidden()
      and tp.port_combo.isHidden())

# 串口 pty 回环:打开 -> 逐键发送 -> 回读
master2_fd, slave2_fd = pty.openpty()
os.set_blocking(master2_fd, False)
slave2_path = os.ttyname(slave2_fd)
tp.conn_type_combo.setCurrentIndex(0)
tp.port_combo.addItem(slave2_path, slave2_path)
tp.port_combo.setCurrentIndex(tp.port_combo.count() - 1)
tp.open_port()
check("终端页打开串口", tp.ser is not None and tp.is_connected)
app.processEvents()


def term_press(key, text="", mods=Qt.KeyboardModifier.NoModifier):
    app.sendEvent(tp.terminal, QKeyEvent(QEvent.Type.KeyPress, key, mods, text))


term_press(Qt.Key.Key_C, "", Qt.KeyboardModifier.ControlModifier)  # Ctrl+C -> 0x03
term_press(Qt.Key.Key_A, "a")
term_press(Qt.Key.Key_Return)  # 回车 -> \r
keys_back = b""
deadline = time.time() + 2
while time.time() < deadline and b"\x03a\r" not in keys_back:
    app.processEvents()
    try:
        keys_back += os.read(master2_fd, 4096)
    except BlockingIOError:
        pass
    time.sleep(0.01)
check(f"逐键即时发送 Ctrl+C/a/回车 (得到 {keys_back!r})", b"\x03a\r" in keys_back)

# Tab 补全按键:黑框外有其他可聚焦控件,QWidget::event 会把 Tab 转成焦点跳转,
# 必须在 event() 层拦截让 Tab 永远作为终端输入(焦点在别处按也一样)
tab_got = []
tp.terminal.key_input.connect(tab_got.append)
tp.record_check.setFocus(); app.processEvents()
term_press(Qt.Key.Key_Tab, "\t")
term_press(Qt.Key.Key_Backtab, "\t", Qt.KeyboardModifier.ShiftModifier)
app.processEvents()
check("Tab/Shift+Tab 补全按键不被焦点导航吞掉", tab_got[:2] == [b"\t", b"\x1b[Z"])
tp.terminal.key_input.disconnect(tab_got.append)

# 设备输出 -> ANSI 终端渲染(颜色/中文/无残留转义符)
os.write(master2_fd, "\x1b[32mOK-TERM\x1b[0m 中文".encode())
deadline = time.time() + 2
while time.time() < deadline and "OK-TERM" not in tp.terminal.toPlainText():
    app.processEvents(); time.sleep(0.02)
plain = tp.terminal.toPlainText()
check("终端渲染文本(含中文)", "OK-TERM" in plain and "中文" in plain and "\x1b" not in plain)
check("ANSI 颜色进入 HTML", "#00cd00" in tp.terminal.toHtml()
      or "#00ff00" in tp.terminal.toHtml())

# 闪烁光标:打开后定时器运行,明/暗切换(块颜色出现/消失)
check("打开后光标闪烁定时器启动", tp._cursor_timer.isActive())
tp._cursor_visible = False  # 闪烁定时器可能在等待循环中翻过相位,先归到暗相再验证
tp.render_screen()
check("光标暗相不画块", "#d8dee9" not in tp.terminal.toHtml())
tp._blink_cursor()  # offscreen 页面不可见不自动重绘,手动渲染一次
tp.render_screen()
check("光标亮相画块", "#d8dee9" in tp.terminal.toHtml())
tp._cursor_visible = True
tp.render_screen()  # 归位到可见相位,不影响后续检查

# 记录:勾选后保存可读文本(ANSI/OSC 控制序列已去除,含跨包分片与 CRLF)
rec2_path = os.path.join(tempfile.gettempdir(), "term_test_record.log")
if os.path.exists(rec2_path):  # 追加模式,先清掉上次运行留下的旧内容
    os.remove(rec2_path)
orig_save = QFileDialog.getSaveFileName
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (rec2_path, ""))
tp.record_check.setChecked(True)
check("记录勾选并打开文件", tp.record_check.isChecked() and tp._log_file is not None)
os.write(master2_fd, b"\x1b[7mRAW<LOG>\x1b[0m\r\n")  # 颜色码 + CRLF
os.write(master2_fd, b"\x1b]3008;start=abc")         # OSC shell 集成长串切成两包
os.write(master2_fd, b";cwd=/home\x1b\\CLEAN\n")
deadline = time.time() + 2
while time.time() < deadline and "CLEAN" not in open(rec2_path, encoding="utf-8").read():
    app.processEvents(); time.sleep(0.02)
log_text = open(rec2_path, encoding="utf-8").read()
check("记录为可读文本(控制序列已去除)", "RAW<LOG>" in log_text and "CLEAN" in log_text
      and "\x1b" not in log_text and "\r" not in log_text)
check("记录:OSC 跨包长串不落盘", "3008" not in log_text and "cwd=" not in log_text)
tp.record_check.setChecked(False)
check("取消记录关闭文件", tp._log_file is None)
QFileDialog.getSaveFileName = orig_save

# ---------- 滚动回看:滚出屏幕顶部的行进入 history,渲染与滚动条可用 ----------
def _scroll_ready():
    return len(tp.screen.history.top) >= 40 and "SCROLL-BACK-059" in "".join(tp.screen.display)


for i in range(60):
    os.write(master2_fd, f"SCROLL-BACK-{i:03d}\n".encode())
deadline = time.time() + 5
while time.time() < deadline and not _scroll_ready():
    app.processEvents(); time.sleep(0.02)
check("终端滚动历史积累", len(tp.screen.history.top) >= 40)
html = tp._screen_html()
check("渲染包含最早的历史行", "SCROLL-BACK-000" in html)
check("渲染仍含当前屏末行", "SCROLL-BACK-059" in html)
tp.render_screen()  # 落地挂起的渲染定时器:下面断言查的是控件真实内容
check("文档行数超过一屏(可滚)", tp.terminal.toPlainText().count("\n") >= 55)
check("滚动条可上滚", tp.terminal.verticalScrollBar().maximum() > 0)
tp.render_screen()  # 用户上滚时新行到达:锚定补偿不拽走视口(不崩溃即可)
check("回看状态下重渲染不崩", True)

tp.close_conn()
check("终端页关闭连接", tp.ser is None and not tp.is_connected)
tp.shutdown()

# SSH 连接被拒 -> 非模态报错并自动关闭(模拟端点上无服务)
# (改造后连接类错误不再弹模态框:模态会阻塞主线程,卡死 AI 的 IPC 通道)
ssh_errors = []
tp2 = TerminalPage()
tp2.status_message.connect(lambda m, ms: ssh_errors.append(m))
tp2.conn_type_combo.setCurrentIndex(1)
tp2.ssh_port_edit.setText("1")  # 127.0.0.1:1 快速拒绝
tp2.open_ssh()
deadline = time.time() + 12
while time.time() < deadline and tp2.ssh is not None:
    app.processEvents(); time.sleep(0.05)
check("SSH 连接失败自动关闭", tp2.ssh is None and not tp2.is_connected)
check("SSH 失败非模态提示(状态栏)", any("SSH" in m for m in ssh_errors))
check("SSH 失败状态标签置错", "错误" in tp2.status_label.text())
tp2.shutdown()
# 清掉测试写入的 SSH 记忆,不污染真实配置
for k in ("terminal/ssh_host", "terminal/ssh_port", "terminal/ssh_user"):
    QSettings("debug-assistant", "debug-assistant").remove(k)

print()
if failures:
    print(f"失败 {len(failures)} 项:", failures)
    sys.exit(1)
print("全部测试通过 🎉")
