# -*- coding: utf-8 -*-
"""board_info.json 板级描述解析:向上查找、多板/单板两种格式、凭据解析

沿用 scon 的约定:板级文件为当前工作目录(或其上级)的 board_info.json;
SSH/sudo 停在密码提示时若配置里没有密码,回退读 ~/.config/scon/pass/<名字>(一行密码,0600)。
"""

import json
import os

BOARD_FILE_NAME = "board_info.json"
PASS_DIR = os.path.expanduser("~/.config/scon/pass")


class BoardInfoError(ValueError):
    """板级配置缺失或格式错误"""


def find_board_file(start: str | None = None) -> str | None:
    """从 start(默认 cwd)逐级向上查找 board_info.json,找不到返回 None"""
    d = os.path.abspath(start or os.getcwd())
    while True:
        candidate = os.path.join(d, BOARD_FILE_NAME)
        if os.path.isfile(candidate):
            return candidate
        parent = os.path.dirname(d)
        if parent == d:  # 到根目录了
            return None
        d = parent


def load_boards(path: str) -> list[dict]:
    """加载板级文件,统一返回板子列表;兼容 {'boards': [...]} 与单板对象两种写法"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except ValueError as e:
        raise BoardInfoError(f"{path} 解析失败: {e}") from e
    boards = data.get("boards") if isinstance(data, dict) else None
    if boards is None and isinstance(data, dict) and any(k in data for k in ("name", "serial", "ssh")):
        boards = [data]
    if not isinstance(boards, list) or not all(isinstance(b, dict) for b in boards):
        raise BoardInfoError(f"{path} 格式错误: 顶层需为 {{'boards': [...]}} 或单板对象")
    return boards


def load_or_raise(start: str | None = None) -> tuple[str, list[dict]]:
    """返回 (文件路径, 板子列表);找不到文件抛 BoardInfoError"""
    path = find_board_file(start)
    if not path:
        raise BoardInfoError(
            "未找到 board_info.json(从当前目录逐级向上查找)。"
            "请先在工程根目录创建板级描述文件,或用参数直接指定 device/host 等连接信息"
        )
    return path, load_boards(path)


def fallback_password(name: str) -> str | None:
    """回退密码文件 ~/.config/scon/pass/<name>:一行密码"""
    path = os.path.join(PASS_DIR, name)
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                pwd = f.readline().strip()
            return pwd or None
        except OSError:
            return None
    return None


def _pick(entries: list | None, iface: str | None, what: str) -> dict | None:
    """从 ssh/serial/sftp 数组里挑一项:iface 匹配 name 字段,否则取第一项"""
    entries = entries or []
    if iface:
        for e in entries:
            if isinstance(e, dict) and e.get("name") == iface:
                return e
        raise BoardInfoError(f"板子没有名为 {iface!r} 的{what}条目")
    return entries[0] if entries else None


def resolve(board: str | None = None, iface: str | None = None,
            kind: str = "ssh", start: str | None = None) -> dict:
    """解析出一条连接参数;kind: 'ssh' | 'serial'

    返回 dict 含 host/port/user/password(ssh)或 device/baud/password(serial),
    密码优先取配置,缺省回退 ~/.config/scon/pass/<板名或主机名>。
    """
    _, boards = load_or_raise(start)
    if board is None:
        if len(boards) == 1:
            entry = boards[0]
        else:
            names = [b.get("name", f"#{i}") for i, b in enumerate(boards)]
            raise BoardInfoError(f"存在多块板子,请用 board 参数指定: {', '.join(names)}")
    else:
        entry = next((b for b in boards if b.get("name") == board), None)
        if entry is None:
            names = [b.get("name", f"#{i}") for i, b in enumerate(boards)]
            raise BoardInfoError(f"board_info.json 里没有板子 {board!r};现有: {', '.join(names)}")

    name = entry.get("name", "")
    if kind == "serial":
        picked = _pick(entry.get("serial"), iface, "串口")
        if not picked:
            raise BoardInfoError(f"板子 {name!r} 没有配置 serial 条目")
        if not picked.get("device"):
            raise BoardInfoError(f"板子 {name!r} 的串口条目缺少 device")
        return {
            "device": picked["device"],
            "baud": int(picked.get("baud", 115200)),
            "password": picked.get("password") or fallback_password(name) or fallback_password(picked["device"]),
        }
    # ssh
    picked = _pick(entry.get("ssh"), iface, "SSH")
    if not picked:
        raise BoardInfoError(f"板子 {name!r} 没有配置 ssh 条目")
    if not picked.get("host"):
        raise BoardInfoError(f"板子 {name!r} 的 SSH 条目缺少 host")
    tag = picked.get("name") or iface or "ssh"
    return {
        "host": str(picked["host"]),
        "port": int(picked.get("port", 22)),
        "user": picked.get("user", "root"),
        "password": picked.get("password") or fallback_password(name) or fallback_password(tag),
    }
