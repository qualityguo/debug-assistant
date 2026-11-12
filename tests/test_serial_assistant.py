#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""串口助手自动化测试:
1. hex 解析/显示单元测试
2. 用伪终端(pty)做真实打开-收-发回环测试(offscreen 模式)

运行: ~/qt/.venv/bin/python tests/test_serial_assistant.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtWidgets import QApplication

from serial_assistant.hex_utils import parse_hex_text, to_hex_display
from serial_assistant.main_window import SerialAssistant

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

# ---------- 2. pty 回环 ----------
import pty

master_fd, slave_fd = pty.openpty()
os.set_blocking(master_fd, False)
slave_path = os.ttyname(slave_fd)
print("伪终端:", slave_path)

win = SerialAssistant()
idx = win.port_combo.count()
win.port_combo.addItem(slave_path, slave_path)
win.port_combo.setCurrentIndex(idx)
check("打开串口", (win.open_port() or True) and win.ser is not None)
app.processEvents()

# RX:主端写入 -> 助手收到
payload = "hello-串口-123"
os.write(master_fd, payload.encode("utf-8"))
deadline = time.time() + 3
while time.time() < deadline and win.rx_count < len(payload.encode("utf-8")):
    app.processEvents()
    time.sleep(0.02)
check(f"接收 RX 计数 = {win.rx_count}", win.rx_count == len(payload.encode("utf-8")))
# 串口数据分片到达,每片独立成行且各带时间戳,逐行剥掉时间戳后拼接再匹配
contents = "".join(line.split("] ", 1)[1] for line in win.receive_edit.toPlainText().splitlines() if "] " in line)
check("接收区包含内容(忽略分片与时间戳)", "hello" in contents and "-123" in contents)
check("时间戳已加", "[" in win.receive_edit.toPlainText())

# HEX 显示开关
win.hex_display_check.setChecked(True)
win.receive_edit_clear()
os.write(master_fd, b"\xde\xad")
deadline = time.time() + 2
while time.time() < deadline and "DE" not in win.receive_edit.toPlainText():
    app.processEvents()
    time.sleep(0.02)
display = win.receive_edit.toPlainText()
check("HEX 显示 DE/AD(分片独立成行)", "DE" in display and "AD" in display)
win.hex_display_check.setChecked(False)

# TX:助手发送 -> 主端回读(pty 默认带回显,只断言包含)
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
check("TX 计数 = 3", win.tx_count == 3)

# 空发送与未开串口提示不崩溃
win.send_edit.setPlainText("")
win.do_send()
check("空发送不崩溃", True)

win.close_port()
check("关闭后 ser 为 None", win.ser is None)
win.close()

print()
if failures:
    print(f"失败 {len(failures)} 项:", failures)
    sys.exit(1)
print("全部测试通过 🎉")
