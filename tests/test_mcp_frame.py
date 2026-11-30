#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OSC 3008 命令帧解析与文本去噪的纯函数测试(无需 GUI)

序列样本取自真实 shell 集成的输出(ST 终止),覆盖 BEL 终止变体。
运行: ~/qt/.venv/bin/python tests/test_mcp_frame.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from debug_assistant.mcp.server import (
    _OSC3008_RE,
    _clean_text,
    _memorize_osc,
    _osc_params,
)

failures = []


def check(name, cond):
    print(("✅" if cond else "❌"), name)
    if not cond:
        failures.append(name)


START = "\x1b]3008;start=abc-123;machineid=m1;user=ghq;type=command;cwd=/home/ghq\x1b\\"
END = "\x1b]3008;end=abc-123;exit=success\x1b\\"
frame = f"{START}uname -a\r\nLinux board 6.0\r\n{END}"

ms = list(_OSC3008_RE.finditer(frame))
check("帧起始/结束各解析出一条", len(ms) == 2)
p1, p2 = _osc_params(ms[0].group(1)), _osc_params(ms[1].group(1))
check("起始标记 type=command 且带 uuid", p1.get("type") == "command" and p1.get("start") == "abc-123")
check("结束标记带 uuid 与退出码", p2.get("end") == "abc-123" and p2.get("exit") == "success")
check("无 type 的标记不误判为命令起始",
      all(_osc_params(m.group(1)).get("type") != "command"
          for m in _OSC3008_RE.finditer(END)))
check("BEL 终止符同样可解析",
      len(list(_OSC3008_RE.finditer(START.replace("\x1b\\", "\x07")))) == 1)

seen = set()
_memorize_osc(frame, seen)
check("记忆收走起始与结束 uuid(防旧帧误认领)", "abc-123" in seen)
empty_seen = set()
_memorize_osc("no osc here", empty_seen)
check("无 OSC 的文本不影响记忆", empty_seen == set())

clean = _clean_text(frame)
check("去噪保留正文与换行", "uname -a" in clean and "Linux board 6.0" in clean
      and "\n" in clean)
check("去噪移除 OSC/CR/ESC", "\x1b" not in clean and "\r" not in clean and "3008" not in clean)
check("去噪保留制表符", _clean_text("a\tb\x1b[0m") == "a\tb")
check("普通文本原样通过", _clean_text("hello, 世界!") == "hello, 世界!")
check("纯控制序列清洗后为空", _clean_text("\x1b[2J\x1b[H\x1b]0;title\x07\r\x07") == "")

print()
if failures:
    print(f"共 {len(failures)} 项失败: {failures}")
    sys.exit(1)
print("全部通过 ✅")
