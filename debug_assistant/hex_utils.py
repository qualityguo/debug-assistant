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


_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "0": "\x00", "\\": "\\", "a": "\a", "b": "\b", "v": "\v"}


def parse_escapes(text: str) -> str:
    """把文本中的转义符解析成对应字符,如 \\n -> 换行、\\x41 -> 'A'。

    未识别的转义按原样保留;其余字符(含中文)不受影响。
    """
    out = []
    i = 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            n = text[i + 1]
            if n == "x" and i + 3 < len(text) and _is_hex(text[i + 2]) and _is_hex(text[i + 3]):
                out.append(chr(int(text[i + 2:i + 4], 16)))
                i += 4
                continue
            if n in _ESCAPES:
                out.append(_ESCAPES[n])
                i += 2
                continue
        out.append(c)
        i += 1
    return "".join(out)


def _is_hex(c: str) -> bool:
    return c in "0123456789abcdefABCDEF"


def checksum_bytes(data: bytes, method: str) -> bytes:
    """按所选方式在数据尾部追加校验字节;自定义方式未实现时原样返回"""
    if method.startswith("累加和"):
        return data + bytes([sum(data) & 0xFF])
    if method.startswith("异或"):
        x = 0
        for b in data:
            x ^= b
        return data + bytes([x])
    if method.startswith("CRC16"):
        crc = 0xFFFF  # Modbus CRC16,小端追加
        for b in data:
            crc ^= b
            for _ in range(8):
                crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        return data + bytes([crc & 0xFF, crc >> 8])
    return data  # 自定义(未确认)与未知方式不追加
