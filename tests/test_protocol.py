# -*- coding: utf-8 -*-
"""protocol_def/framer 单测:模板加载、组帧、流式解帧(粘包/断包/重同步/校验错)"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from debug_assistant.framer import FrameError, StreamParser, build_frame
from debug_assistant.protocol_def import ProtocolError, load_protocol

DEMO = os.path.join(os.path.dirname(__file__), "..", "examples", "demo_protocol.json")


@pytest.fixture(scope="module")
def proto():
    return load_protocol(DEMO)


def crc16(data: bytes) -> bytes:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return bytes([crc & 0xFF, crc >> 8])


# ---------- 模板加载 ----------

def test_load_demo(proto):
    assert proto.name == "示例遥测遥控协议"
    assert proto.header == b"\xAA\x55"
    assert proto.tail == b"\x0D\x0A"
    assert len(proto.commands) == 4


def test_load_bad_json(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{oops", encoding="utf-8")
    with pytest.raises(ProtocolError, match="合法 JSON"):
        load_protocol(str(p))


def test_load_bad_field_type(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"name": "x", "header": "AA",
                             "commands": [{"name": "c", "code": "01",
                                           "fields": [{"name": "f", "type": "magic", "size": 1}]}]}),
                  encoding="utf-8")
    with pytest.raises(ProtocolError, match="类型非法"):
        load_protocol(str(p))


# ---------- 组帧 ----------

def test_build_set_gain(proto):
    cmd = proto.by_code[b"\x01"]
    # 字段: 帧头AA55 指令码01 长度(1B, 不含帧头=增益+模式+状态+CRC2=5) 增益10 模式0 状态0x11 CRC
    body_before_crc = bytes([0x01, 0x05, 10, 0, 0x11])
    frame = build_frame(cmd, {"增益": "10", "模式": "0", "状态字": "0x11"})
    assert frame[:2] == b"\xAA\x55"
    assert frame[2:7] == body_before_crc
    assert frame[7:9] == crc16(frame[2:7])  # skip_head=2
    assert frame[9:11] == b"\x0D\x0A"
    assert len(frame) == 11


def test_build_range_check(proto):
    cmd = proto.by_code[b"\x01"]
    with pytest.raises(FrameError, match="超出上限"):
        build_frame(cmd, {"增益": "31", "模式": "0", "状态字": "0"})
    with pytest.raises(FrameError, match="超出下限"):
        build_frame(cmd, {"增益": "-1", "模式": "0", "状态字": "0"})


def test_build_missing_param(proto):
    cmd = proto.by_code[b"\x03"]
    with pytest.raises(FrameError, match="缺少参数:电压"):
        build_frame(cmd, {})


def test_build_reset_defaults(proto):
    cmd = proto.by_code[b"\x02"]  # 无参数字段,保留位默认 0,sum 校验
    frame = build_frame(cmd, {})
    # sum 校验 skip_head=2:跳过帧头 AA 55,覆盖 02 02 00
    assert frame == bytes([0xAA, 0x55, 0x02, 0x02, 0x00,
                           (0x02 + 0x02 + 0x00) & 0xFF, 0x0D, 0x0A])


def test_build_param_block(proto):
    cmd = proto.by_code[b"\x04"]
    frame = build_frame(cmd, {})
    # 设备名 DEV01 补 0 到 8 字节 + 掩码 FF00FF00 + 系数 1.5 f32 小端 + BCD 1234
    assert frame[4:12] == b"DEV01\x00\x00\x00"
    assert frame[12:16] == bytes.fromhex("FF00FF00")
    import struct
    # 布局: AA55 04 len 设备名(8) 掩码(4) 系数(4) BCD(2) CRC(2) 帧尾(2)
    assert frame[4:12] == b"DEV01\x00\x00\x00"
    assert frame[12:16] == bytes.fromhex("FF00FF00")
    assert frame[16:20] == struct.pack("<f", 1.5)
    assert frame[20:22] == bytes.fromhex("1234")  # BCD
    assert frame[-2:] == b"\x0D\x0A"
    # 回代:能被自己解析
    parser = StreamParser(proto)
    frames = parser.feed(frame)
    assert len(frames) == 0  # direction=tx 的指令不参与解帧


def test_build_str_too_long(proto):
    cmd = proto.by_code[b"\x04"]
    with pytest.raises(FrameError, match="超长"):
        build_frame(cmd, {"设备名": "ABCDEFGHIJ", "掩码": "FF FF FF FF",
                          "系数": "1", "序号": "1"})


# ---------- 流式解帧 ----------

def feed_all(parser, data):
    """模拟逐字节到达,合并解帧结果"""
    out = []
    for i in range(len(data)):
        out += parser.feed(data[i:i + 1])
    return out


def test_parse_single(proto):
    cmd = proto.by_code[b"\x01"]
    frame = build_frame(cmd, {"增益": "10", "模式": "0", "状态字": "0x11"})
    parser = StreamParser(proto)
    frames = parser.feed(frame)
    assert len(frames) == 1
    f = frames[0]
    assert f.ok and f.cmd is cmd
    names = [v[0] for v in f.values]
    assert "增益" in names and "模式" in names
    mode = next(v for v in f.values if v[0] == "模式")
    assert mode[1] == "0" and mode[2] == "工作"
    status = next(v for v in f.values if v[0] == "状态字")
    assert "7-4=1(通道)" in status[2] and "bit0=1(使能)" in status[2]


def test_parse_byte_by_byte(proto):
    cmd = proto.by_code[b"\x01"]
    frame = build_frame(cmd, {"增益": "10", "模式": "0", "状态字": "0x11"})
    frames = feed_all(StreamParser(proto), frame)
    assert len(frames) == 1 and frames[0].cmd is cmd


def test_parse_sticky(proto):
    """两帧粘包一次喂入"""
    cmd = proto.by_code[b"\x01"]
    f1 = build_frame(cmd, {"增益": "10", "模式": "0", "状态字": "0"})
    f2 = build_frame(cmd, {"增益": "20", "模式": "1", "状态字": "0"})
    frames = StreamParser(proto).feed(f1 + f2)
    assert len(frames) == 2
    assert next(v for v in frames[0].values if v[0] == "增益")[1] == "10"
    assert next(v for v in frames[1].values if v[0] == "增益")[1] == "20"


def test_parse_split_with_noise(proto):
    """杂散字节 + 断包 + 断在帧头中间"""
    cmd = proto.by_code[b"\x03"]
    frame = build_frame(cmd, {"电压": "0x0100", "温度": "25"})
    parser = StreamParser(proto)
    assert parser.feed(b"\x77\xAA") == []           # 噪声 + 半个帧头
    assert parser.feed(b")") == []                  # 非帧头字节,继续等
    frames = parser.feed(frame[:4])                 # 前半帧
    assert frames == []
    frames += parser.feed(frame[4:])                # 后半帧
    assert len(frames) == 1
    f = frames[0]
    assert f.ok and f.cmd is cmd
    voltage = next(v for v in f.values if v[0] == "电压")
    assert voltage[1] == "256"


def test_parse_checksum_error_resync(proto):
    """坏帧(校验错)→ 丢弃重新同步 → 后续好帧正常解出"""
    cmd = proto.by_code[b"\x01"]
    good = build_frame(cmd, {"增益": "10", "模式": "0", "状态字": "0"})
    bad = bytearray(good)
    bad[3] ^= 0xFF  # 破坏长度字段使校验失败(改长度会改变帧长,改增益即可)
    bad = bytearray(good)
    bad[4] ^= 0x01  # 破坏增益字节
    parser = StreamParser(proto)
    frames = parser.feed(bytes(bad) + good)
    assert len(frames) == 2
    assert not frames[0].ok
    assert frames[0].error == "校验错误"
    assert frames[1].ok and frames[1].cmd is cmd


def test_parse_unknown_code_skipped(proto):
    """合法帧头+未知指令码:跳过并继续同步到后面的好帧"""
    cmd = proto.by_code[b"\x03"]
    good = build_frame(cmd, {"电压": "100", "温度": "25"})
    junk = b"\xAA\x55\xEE\x01\x02"  # 未知指令码 EE
    frames = StreamParser(proto).feed(junk + good)
    assert len(frames) == 1 and frames[0].cmd is cmd


def test_parse_unknown_code_with_length_skips_whole(proto):
    """未知指令码但帧内带长度字段:按长度字段整帧吞掉,不误同步"""
    cmd = proto.by_code[b"\x01"]
    good = build_frame(cmd, {"增益": "10", "模式": "0", "状态字": "0"})
    unknown = b"\xAA\x55\xEE\x03\x11\x22\x33"  # 长度=3
    frames = StreamParser(proto).feed(unknown + good)
    assert len(frames) == 1 and frames[0].cmd is cmd


def test_raw_protocol_without_header(tmp_path):
    """无帧头协议按定长帧解析"""
    p = tmp_path / "p.json"
    p.write_text(json.dumps({
        "name": "裸协议", "header": "", "commands": [{
            "name": "心跳", "code": "01", "direction": "rx",
            "fields": [{"name": "指令码", "type": "const", "value": "01"},
                       {"name": "心跳计数", "type": "int", "size": 1, "min": 0, "max": 255},
                       {"name": "校验", "type": "checksum", "method": "xor", "skip_head": 0}]}]}),
                  encoding="utf-8")
    proto = load_protocol(str(p))
    cmd = proto.commands[0]
    body = bytes([0x01, 5])
    frame = body + bytes([0x01 ^ 5])
    frames = StreamParser(proto).feed(b"\x00" + frame + frame)
    assert len(frames) == 2
    assert all(f.ok for f in frames)
    assert frames[0].values[1] == ("心跳计数", "5", "")
