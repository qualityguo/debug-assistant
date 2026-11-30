# -*- coding: utf-8 -*-
"""遥测遥控协议模板:数据模型 + JSON 加载/保存

协议 JSON 结构示例见 examples/demo_protocol.json,要点:
- protocol.header / protocol.tail:整条协议统一的帧头/帧尾(hex 文本,可省略 tail)
- protocol.byteorder: int/float 多字节默认端序,little / big
- commands[]: 每条指令一个条目,code 为指令码 hex,fields 描述帧内字段序列
- 字段类型:const/int/enum/str/bytes/float/bcd/reserved/length/checksum
- 含义映射写在字段上:map={值:文案} 整字节映射, bits="7-4"/"bit:0" 位域映射列表
"""

import json

CHECKSUM_SIZES = {"sum": 1, "xor": 1, "crc16": 2}
CHECKSUM_LABELS = {"sum": "累加和SUM8", "xor": "异或XOR", "crc16": "CRC16(Modbus)"}
FIELD_TYPES = ("const", "int", "enum", "str", "bytes", "float", "bcd",
               "reserved", "length", "checksum")


class ProtocolError(ValueError):
    """协议模板格式错误,信息里带上出错位置"""


def _hex_bytes(value, what):
    """把 'AA 55' / 'AA55' / '0xAA,0x55' 之类文本转 bytes,空串允许为空帧头"""
    tokens = str(value).replace(",", " ").split()
    out = []
    for t in tokens:
        if t.lower().startswith("0x"):
            t = t[2:]
        if not t or any(c not in "0123456789abcdefABCDEF" for c in t):
            raise ProtocolError(f"{what} 含非法十六进制:{t!r}")
        if len(t) % 2:
            t = "0" + t
        out.append(t)
    return bytes.fromhex("".join(out))


def _need(cond, msg):
    if not cond:
        raise ProtocolError(msg)


class FieldDef:
    """帧内一个字段的定义"""

    def __init__(self, raw, cmd_name, index):
        self.index = index
        self.name = str(raw.get("name", f"字段{index + 1}"))
        self.type = str(raw.get("type", ""))
        self.size = int(raw.get("size", 0))
        self.endian = str(raw.get("endian", ""))  # 空=跟随协议默认
        self.min = self.max = None
        self.default = raw.get("default")
        self.options = {}
        self.encoding = "gbk"
        self.fill = 0
        self.method = ""
        self.skip_head = 0
        self.include_header = True
        self.offset = 0
        self.map = {}
        self.bits = None
        self.rx_hide = False
        _need(self.type in FIELD_TYPES,
              f"{cmd_name} 字段[{self.name}] 类型非法:{self.type!r},可选 {FIELD_TYPES}")
        self.size = int(raw.get("size", 0))
        if self.type == "const":
            self.value = _hex_bytes(raw.get("value", ""), f"{cmd_name}.{self.name}")
            self.size = len(self.value)
        elif self.type in ("int", "enum", "float", "bcd", "reserved", "length", "str", "bytes"):
            _need(self.size >= 1, f"{cmd_name}.{self.name} 缺少 size(字节数)")
        if self.type in ("int", "float", "bcd"):
            self.endian = str(raw.get("endian", ""))  # 空=跟随协议默认
        if self.type == "int":
            self.min = raw.get("min")
            self.max = raw.get("max")
            self.default = raw.get("default")
        if self.type == "enum":
            # options: {值: 文案},键允许 "0x1A"/"26"/数字
            self.options = {self._opt_key(k): str(v) for k, v in
                            raw.get("options", {}).items()}
            self.default = raw.get("default")
        if self.type == "str":
            self.encoding = str(raw.get("encoding", "gbk"))
            self.default = raw.get("default", "")
        if self.type == "bytes":
            self.default = raw.get("default", "")
        if self.type == "reserved":
            self.fill = int(raw.get("fill", 0))
        if self.type == "length":
            self.endian = str(raw.get("endian", ""))
            self.include_header = bool(raw.get("include_header", True))
        if self.type == "checksum":
            self.method = str(raw.get("method", "crc16"))
            _need(self.method in CHECKSUM_SIZES,
                  f"{cmd_name}.{self.name} 校验方式非法:{self.method},可选 sum/xor/crc16")
            self.skip_head = int(raw.get("skip_head", 0))  # 校验起点跳过帧头字节数
        # 解帧含义映射
        self.map = {self._opt_key(k): str(v) for k, v in raw.get("map", {}).items()}
        self.bits = raw.get("bits")  # {位域: 文案},键形如 "7-4" / "bit:0"
        self.rx_hide = bool(raw.get("rx_hide", False))  # 解帧日志里不显示

    @staticmethod
    def _opt_key(k):
        """枚举/映射键统一成 int:支持 '0x1A'、'26'、26"""
        return int(str(k), 0)

    @property
    def checksum_size(self):
        return CHECKSUM_SIZES.get(self.method, 0) if self.type == "checksum" else 0

    def describe(self):
        """只读结构视图用的一行描述"""
        if self.type == "const":
            return f"{self.name}: 常量 {' '.join(f'{b:02X}' for b in self.value)}"
        d = f"{self.name}: {self.type} × {self.size}B"
        if self.type == "checksum":
            d += f" ({CHECKSUM_LABELS[self.method]})"
        if self.type == "enum" and self.options:
            d += " [" + " / ".join(f"{v}={t}" for v, t in self.options.items()) + "]"
        if self.type == "int" and self.min is not None:
            d += f" 范围 {self.min}~{self.max if self.max is not None else '?'}"
        return d


class CommandDef:
    """一条指令:组帧字段序列 + 指令码"""

    def __init__(self, raw, proto):
        self.protocol = proto
        self.name = str(raw.get("name", "未命名指令"))
        self.direction = str(raw.get("direction", "both"))
        _need(self.direction in ("tx", "rx", "both"),
              f"指令[{self.name}] direction 非法:{self.direction},可选 tx/rx/both")
        self.note = str(raw.get("note", ""))
        fields_raw = raw.get("fields", [])
        _need(isinstance(fields_raw, list) and fields_raw,
              f"指令[{self.name}] 缺少 fields 字段序列")
        # 指令码:显式 code,或自动取首个 const 字段
        if "code" in raw:
            self.code = _hex_bytes(raw["code"], f"{self.name}.code")
        else:
            first_const = next((f for f in fields_raw
                                if str(f.get("type")) == "const"), None)
            _need(first_const is not None,
                  f"指令[{self.name}] 缺少 code 且 fields 中无 const 字段可当指令码")
            self.code = first_const["value"]
            first_const["value"] = raw["code"]  # 保证与 code 一致
        self.fields = [FieldDef(f, self.name, i) for i, f in enumerate(fields_raw)]
        # 帧内偏移预计算(header 之后从 0 计)
        off = 0
        for f in self.fields:
            if f.type == "checksum":
                f.offset, f.size = off, f.checksum_size
            else:
                f.offset = off
            off += f.size
        self.frame_body_len = off  # 不含协议帧头/帧尾

        # 长度字段定位(解帧需要):最多一个 length 字段
        self.length_field = next((f for f in self.fields if f.type == "length"), None)
        # 校验字段(skip_head 为校验起点相对帧头跳过的字节数)
        self.checksum_field = next((f for f in self.fields if f.type == "checksum"), None)

    def code_offset(self):
        """指令码在帧内(帧头后)的偏移:找与 code 等长的 const 字段位置"""
        for f in self.fields:
            if f.type == "const" and f.value == self.code:
                return f.offset
        return 0

    def fixed_total(self):
        """无长度字段时整帧总长(含协议帧头/帧尾)"""
        return len(self.protocol.header) + self.frame_body_len + len(self.protocol.tail)

    def param_fields(self):
        """组帧需要用户填的字段(非 const/checksum/length/reserved)"""
        return [f for f in self.fields
                if f.type in ("int", "enum", "str", "bytes", "float", "bcd")]

    def describe_rows(self):
        """只读结构视图:每字段一行 (名称, 描述)"""
        rows = []
        for f in self.fields:
            rows.append((f.name, f.describe()))
            if f.map:
                rows.append((f"└ {f.name} 含义",
                             "; ".join(f"{k}={v}" for k, v in f.map.items())))
            if f.bits:
                rows.append((f"└ {f.name} 位域",
                             "; ".join(f"{k}={v}" for k, v in f.bits.items())))
        return rows


class ProtocolDef:
    """整份协议模板"""

    def __init__(self, raw, source=""):
        self.source = source
        self.name = str(raw.get("name", "未命名协议"))
        self.header = _hex_bytes(raw.get("header", ""), f"协议[{self.name}].header")
        self.tail = _hex_bytes(raw.get("tail", ""), f"协议[{self.name}].tail")
        self.byteorder = str(raw.get("byteorder", "little"))
        _need(self.byteorder in ("little", "big"),
              f"协议[{self.name}] byteorder 非法:{self.byteorder}")
        cmds = raw.get("commands", [])
        _need(isinstance(cmds, list) and cmds, f"协议[{self.name}] 缺少 commands")
        self.commands = [CommandDef(c, self) for c in cmds]
        self.by_code = {}
        for c in self.commands:
            self.by_code.setdefault(c.code, c)  # 同指令码取先定义者

    def min_header_len(self):
        return len(self.header)


def load_protocol(path) -> ProtocolDef:
    """从 JSON 文件加载协议模板,格式错误抛 ProtocolError(带文件名)"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except OSError as e:
        raise ProtocolError(f"读取 {path} 失败:{e}") from e
    except json.JSONDecodeError as e:
        raise ProtocolError(f"{path} 不是合法 JSON:第 {e.lineno} 行 {e.msg}") from e
    _need(isinstance(raw, dict), f"{path} 顶层应为 JSON 对象")
    try:
        return ProtocolDef(raw, source=str(path))
    except ProtocolError as e:
        raise ProtocolError(f"{path}:{e}") from e


def save_protocol(proto: ProtocolDef, path):
    """导出当前协议为 JSON(导出的是加载时的原始结构快照)"""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(raw_of(proto), f, ensure_ascii=False, indent=2)


def raw_of(proto: ProtocolDef) -> dict:
    """反向序列化(供导出);含义映射等加载时未保留原始字典,按字段重建"""
    cmds = []
    for c in proto.commands:
        fields = []
        for f in c.fields:
            d = {"name": f.name, "type": f.type}
            if f.type == "const":
                d["value"] = " ".join(f"{b:02X}" for b in f.value)
            if f.size:
                d["size"] = f.size
            if f.type == "int":
                for k in ("min", "max", "default"):
                    if getattr(f, k, None) is not None:
                        d[k] = getattr(f, k)
            if f.type == "enum":
                d["options"] = {str(k): v for k, v in f.options.items()}
                if f.default is not None:
                    d["default"] = f.default
            if f.type == "str":
                d["encoding"] = f.encoding
            if f.type == "checksum":
                d["method"] = f.method
                if f.skip_head:
                    d["skip_head"] = f.skip_head
            if f.type == "length":
                d["include_header"] = f.include_header
            if f.map:
                d["map"] = {str(k): v for k, v in f.map.items()}
            if f.bits:
                d["bits"] = f.bits
            fields.append(d)
        cmd = {"name": c.name, "direction": c.direction,
               "code": " ".join(f"{b:02X}" for b in c.code), "fields": fields}
        if c.note:
            cmd["note"] = c.note
        cmds.append(cmd)
    return {"name": proto.name,
            "header": " ".join(f"{b:02X}" for b in proto.header),
            "tail": " ".join(f"{b:02X}" for b in proto.tail),
            "byteorder": proto.byteorder, "commands": cmds}
