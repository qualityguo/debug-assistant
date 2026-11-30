# -*- coding: utf-8 -*-
"""组帧器 + 流式解帧状态机(纯逻辑,不依赖 Qt,便于单测)

- build_frame:按指令字段序列组帧,length/checksum 自动填充,参数非法抛 FrameError
- StreamParser:字节流喂入,帧头同步→按长度/帧尾/定长收集→校验→按指令码解码含义;
  校验错丢弃 1 字节重新同步,天然处理粘包/断包
"""

import struct

from .hex_utils import parse_hex_text


class FrameError(ValueError):
    """组帧参数非法"""


def _endian(f, proto):
    return "<" if (f.endian or proto.byteorder) == "little" else ">"


# ---------- 组帧 ----------

def _pack_int(value: int, size: int, endian: str) -> bytes:
    lo = "little" if endian == "<" else "big"
    try:
        return int(value).to_bytes(size, lo)
    except (OverflowError, ValueError):
        raise FrameError(f"整数 {value} 放不进 {size} 字节({lo}-endian)")


def _checksum(data: bytes, method: str) -> bytes:
    if method == "sum":
        return bytes([sum(data) & 0xFF])
    if method == "xor":
        x = 0
        for b in data:
            x ^= b
        return bytes([x])
    if method == "crc16":
        crc = 0xFFFF  # Modbus
        for b in data:
            crc ^= b
            for _ in range(8):
                crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        return bytes([crc & 0xFF, crc >> 8])
    raise FrameError(f"未知校验方式:{method}")


def _enc_str(text: str, size: int, encoding: str) -> bytes:
    data = str(text).encode(encoding, errors="replace")
    if len(data) > size:
        raise FrameError(f"文本超长:最多 {size} 字节(编码 {encoding})")
    return data.ljust(size, b"\x00")  # 定长补齐


def build_frame(cmd, params: dict, segments=None) -> bytes:
    """按指令字段序列组帧。params: {字段名: 值},返回完整帧字节。

    传入 segments 列表时,把 (字段名, 字节) 依序追加进去(供预览按字段着色)。
    校验规则:int 有 min/max 时越界报错;str 超长报错;bytes 用 parse_hex_text 解析。
    """
    p = params or {}
    proto = cmd.protocol
    out = bytearray(proto.header)
    if segments is not None:
        segments.append(("帧头", proto.header))
    # 校验覆盖区从帧头起累计(skip_head 相对整帧起点,如 skip_head=2 跳过 AA 55)
    checksum_data = bytearray(proto.header)
    checksum_field = cmd.checksum_field
    for f in cmd.fields:
        if f.type == "const":
            out += f.value
            checksum_data += f.value
            if segments is not None:
                segments.append((f.name, f.value))
            continue
        if f.type == "checksum":
            region = bytes(checksum_data[f.skip_head:])
            out += _checksum(region, f.method)
            if segments is not None:
                segments.append((f.name, out[-f.checksum_size:]))
            continue
        if f.type == "length":
            # 长度 = 长度字段之后的字段总长(含校验,不含帧尾);include_header 再加上帧头
            later = sum(x.size for x in cmd.fields
                        if x.offset > f.offset and x.type != "length")
            value = later + (len(proto.header) if f.include_header else 0)
            out += _pack_int(value, f.size, _endian(f, proto))
            if segments is not None:
                segments.append((f.name, out[-f.size:]))
            checksum_data += out[-f.size:]
            continue
        if f.type == "reserved":
            out += bytes([f.fill]) * f.size
            if segments is not None:
                segments.append((f.name, out[-f.size:]))
            checksum_data += out[-f.size:]
            continue
        # ---- 需要用户参数的字段 ----
        raw = p.get(f.name, None)
        if raw is None or raw == "":
            if f.default is not None:
                raw = f.default
            else:
                raise FrameError(f"缺少参数:{f.name}")
        if f.type == "int":
            value = int(str(raw), 0)  # 支持十进制/0x 前缀
            if f.min is not None and value < int(f.min):
                raise FrameError(f"{f.name} 超出下限:{value} < {f.min}")
            if f.max is not None and value > int(f.max):
                raise FrameError(f"{f.name} 超出上限:{value} > {f.max}")
            out += _pack_int(value, f.size, _endian(f, proto))
        elif f.type == "enum":
            value = int(str(raw), 0)
            if f.options and value not in f.options:
                raise FrameError(f"{f.name} 不在可选值内:{value}")
            out += _pack_int(value, f.size, _endian(f, proto))
        elif f.type == "float":
            fmt = "f" if f.size == 4 else "d" if f.size == 8 else None
            if fmt is None:
                raise FrameError(f"{f.name} float 仅支持 4/8 字节")
            out += struct.pack(_endian(f, proto) + fmt, float(raw))
        elif f.type == "bcd":
            value = int(str(raw), 0)
            text = str(value)
            if len(text) > f.size * 2:
                raise FrameError(f"{f.name} BCD 放不下:{value} 最多 {f.size * 2} 位")
            text = text.zfill(f.size * 2)
            packed = bytes.fromhex(text)  # 每两位十进制一个字节
            out += packed
        elif f.type == "str":
            out += _enc_str(str(raw), f.size, f.encoding)
        elif f.type == "bytes":
            try:
                data = parse_hex_text(str(raw))
            except ValueError as e:
                raise FrameError(f"{f.name} {e}") from e
            if len(data) > f.size:
                raise FrameError(f"{f.name} 超长:最多 {f.size} 字节")
            out += data.ljust(f.size, b"\x00")
        if segments is not None:
            segments.append((f.name, out[-f.size:]))
        checksum_data += out[-f.size:]
    out += proto.tail
    if segments is not None:
        segments.append(("帧尾", proto.tail))
    return bytes(out)


def build_frame_segments(cmd, params: dict):
    """组帧并返回 (完整帧, [(字段名, 字节段)])"""
    segments = []
    frame = build_frame(cmd, params, segments)
    return frame, segments


# ---------- 流式解帧 ----------

class DecodedFrame:
    """一帧解析结果:cmd 为 None 表示未知指令码/无法识别"""

    def __init__(self, raw: bytes, cmd=None, values=None, ok=True, error=""):
        self.raw = raw
        self.cmd = cmd
        self.values = values or []  # [(字段名, 原始文本, 含义文本)]
        self.ok = ok
        self.error = error

    @property
    def title(self):
        return self.cmd.name if self.cmd else ("未知帧" if self.ok else "校验错误帧")


def _decode_field(f, data: bytes, proto) -> tuple:
    """解码单字段,返回 (原始文本, 含义文本)"""
    val = data
    if f.type == "const":
        return (" ".join(f"{b:02X}" for b in val), "")
    if f.type == "checksum":
        return (" ".join(f"{b:02X}" for b in val), "校验正确")
    if f.type == "length":
        return (str(int.from_bytes(val, "little")), f"长度 {val.hex()}")
    if f.type == "reserved":
        return (val.hex().upper(), "")
    if f.type == "int":
        value = int.from_bytes(val, "little" if (f.endian or proto.byteorder) == "little" else "big")
        return (str(value), f.map.get(value, ""))
    if f.type == "enum":
        value = int.from_bytes(val, "little" if (f.endian or proto.byteorder) == "little" else "big")
        return (str(value), f.options.get(value, "未知枚举值"))
    if f.type == "float":
        fmt = "f" if len(val) == 4 else "d"
        e = "<" if (f.endian or proto.byteorder) == "little" else ">"
        value = struct.unpack(e + fmt, val)[0]
        return (f"{value:g}", f.map.get(round(value, 6), ""))
    if f.type == "bcd":
        value = int(val.hex() or "0")
        return (str(value), f.map.get(value, ""))
    if f.type == "str":
        text = val.rstrip(b"\x00").decode(f.encoding, errors="replace")
        return (text, "")
    if f.type == "bytes":
        return (val.hex().upper(), "")
    return (val.hex().upper(), "")


class StreamParser:
    """流式协议解帧器:feed() 喂字节,返回本次完整解出的帧列表

    帧长确定策略(按指令定义自动选择):长度字段 → 定长 → 帧尾扫描。
    指令识别:帧头之后比对各指令码;校验失败丢弃帧头首字节重新同步。
    """

    def __init__(self, proto):
        self.proto = proto
        self.buf = bytearray()
        self.header = proto.header
        self._tail_scan_cap = 4096  # 帧尾扫描上限,防坏流撑爆
        # 判定"假帧头"所需的最短缓冲:所有指令码最远末端
        self._code_horizon = len(proto.header) + max(
            (c.code_offset() + len(c.code) for c in proto.commands), default=0)

    def feed(self, data: bytes) -> list:
        self.buf += data
        frames = []
        while True:
            before = len(self.buf)
            frame = self._try_one()
            if frame is not None:
                frames.append(frame)
                continue
            if len(self.buf) == before:
                break  # 无进展:等下一包数据
            # 重同步丢过字节:继续尝试下一个候选
        return frames

    # ---- 内部 ----

    def _resync(self):
        """丢弃到下一个帧头候选(帧头为空则丢 1 字节)"""
        if not self.header:
            self.buf.pop(0)
            return
        idx = self.buf.find(self.header, 1)  # 从当前候选后找下一个帧头
        del self.buf[:idx if idx >= 0 else len(self.buf)]

    def _try_one(self):
        if not self.header:  # 无帧头协议:从当前位置逐字节尝试指令码
            return self._try_headless()
        pos = self.buf.find(self.header)
        if pos < 0:
            # 保留可能构成部分帧头的尾巴
            keep = max(len(self.header) - 1, 0)
            if len(self.buf) > keep:
                del self.buf[:len(self.buf) - keep]
            return None
        if pos > 0:
            del self.buf[:pos]  # 丢弃帧头前的杂散字节
        status, frame = self._match_commands(len(self.header))
        if status == "ok":
            return frame
        if status == "need":
            return None  # 断包:等下一包,不动缓冲
        if len(self.buf) < self._code_horizon:
            return None  # 缓冲尚不足以判定假帧头,先等数据
        # 所有指令都不匹配:当前帧头是假的,跳到下一个候选
        self._resync()
        return None

    def _try_headless(self):
        while self.buf:
            status, frame = self._match_commands(0)
            if status == "ok":
                return frame
            if status == "need":
                return None
            self.buf.pop(0)  # 丢 1 字节继续找
        return None

    def _match_commands(self, header_len):
        """帧头已就位(buf[0:header_len]),逐指令尝试识别

        返回 (状态, 帧):ok=解出 / need=数据不足等待 / none=不匹配需重同步
        """
        candidates = []
        for cmd in self.proto.commands:
            if cmd.direction == "tx":
                continue  # 只解 rx/both
            code_off = header_len + cmd.code_offset()
            seg = self.buf[code_off:code_off + len(cmd.code)]
            if seg == cmd.code:
                candidates.append(cmd)
        if not candidates:
            return "none", None
        # 多个指令码相同:取第一个能确定帧长的
        for cmd in candidates:
            status, frame = self._collect(cmd, header_len)
            if status != "none":
                return status, frame
        return "none", None

    def _collect(self, cmd, header_len):
        """按指令确定帧长并收齐,校验+解码;返回 (状态, 帧)"""
        total = self._frame_len(cmd, header_len)
        if total is None:
            return "need", None  # 长度字段未收齐或帧尾未到
        if total <= header_len or total > self._tail_scan_cap + 65536:
            return "need", None  # 长度异常:按等待处理(上层等待会积累垃圾,由校验错重同步兜底)
        if len(self.buf) < total:
            return "need", None
        raw = bytes(self.buf[:total])
        del self.buf[:total]
        return "ok", self._verify_decode(cmd, raw, header_len)

    def _frame_len(self, cmd, header_len):
        """计算整帧总长;长度字段值尚未收齐时返回 None"""
        lf = cmd.length_field
        if lf is None:
            if self.proto.tail:  # 帧尾扫描:找到帧尾才算收齐
                idx = self.buf.find(self.proto.tail, header_len)
                if idx < 0:
                    return None
                return idx + len(self.proto.tail)
            return cmd.fixed_total()
        start = header_len + lf.offset
        end = start + lf.size
        if len(self.buf) < end:
            return None
        length_value = int.from_bytes(self.buf[start:end],
                                      "little" if (lf.endian or self.proto.byteorder) == "little" else "big")
        total_after = length_value - (len(self.header) if lf.include_header else 0)
        return end + total_after + len(self.proto.tail)

    def _verify_decode(self, cmd, raw, header_len):
        proto = self.proto
        # 帧尾检查
        if proto.tail and not raw.endswith(proto.tail):
            return DecodedFrame(raw, ok=False, error="帧尾不匹配")
        # 校验验证
        if cmd.checksum_field is not None:
            cf = cmd.checksum_field
            cs_start = cf.skip_head  # 相对整帧起点(header 在帧首)
            cs_end = header_len + cf.offset
            expect = _checksum(raw[cs_start:cs_end], cf.method)
            actual = raw[cs_end:cs_end + cf.size]
            if actual != expect:
                return DecodedFrame(raw, ok=False, error="校验错误")
        # 字段解码
        values = []
        base = header_len
        for f in cmd.fields:
            if f.rx_hide:
                continue
            seg = raw[base + f.offset: base + f.offset + f.size]
            if len(seg) < f.size:
                break
            text, meaning = _decode_field(f, seg, proto)
            # 位域映射:bits = {"7-4": 文案, "bit:0": 文案}
            if f.bits and f.type in ("int", "enum"):
                value = int.from_bytes(seg, "little" if (f.endian or proto.byteorder) == "little" else "big")
                parts = []
                for spec, label in f.bits.items():
                    s = spec.replace("bit:", "")
                    if "-" in s:
                        hi, lo = (int(x) for x in s.split("-"))
                        v = (value >> lo) & ((1 << (hi - lo + 1)) - 1)
                        parts.append(f"{s}={v}({label})")
                    else:
                        bit = int(s)
                        parts.append(f"bit{bit}={'1' if value >> bit & 1 else '0'}({label})")
                meaning = (meaning + " " if meaning else "") + "; ".join(parts)
            values.append((f.name, text, meaning))
        return DecodedFrame(raw, cmd=cmd, values=values, ok=True)
