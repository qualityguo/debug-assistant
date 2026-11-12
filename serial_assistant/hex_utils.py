# -*- coding: utf-8 -*-
"""十六进制收发相关的纯函数工具"""


def parse_hex_text(text: str) -> bytes:
    """把 'AA BB'、'0xAA,0x0B'、'A B' 之类的文本解析为字节,非法时抛 ValueError"""
    tokens = text.replace(",", " ").split()
    parts = []
    for t in tokens:
        if t.lower().startswith("0x"):
            t = t[2:]
        if not t:
            continue
        if any(c not in "0123456789abcdefABCDEF" for c in t):
            raise ValueError(f"非法十六进制字符:{t}")
        if len(t) % 2:
            t = "0" + t  # 容错:单个字符按低位字节处理,A -> 0A
        parts.append(t)
    if not parts:
        raise ValueError("发送内容为空")
    return bytes.fromhex("".join(parts))


def to_hex_display(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)
