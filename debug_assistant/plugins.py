# -*- coding: utf-8 -*-
"""页面插件注册表:一种插件可装载任意多个实例,每个实例占一个标签页

新增页面插件:编写 QWidget 页面(含 title 属性、status_message 信号、
shutdown()/is_connected 成员),然后在文件末尾 register 一行即可。
"""

from .protocol_page import ProtocolPage
from .send_receive import SendReceivePage
from .terminal import TerminalPage


class PagePlugin:
    """可装载页面插件:key 唯一标识,title 为默认标签名,factory 创建页面实例"""

    def __init__(self, key: str, title: str, factory):
        self.key = key
        self.title = title
        self.factory = factory

    def create(self, parent=None):
        return self.factory(parent)


_REGISTRY = {}  # key -> PagePlugin


def register(plugin: PagePlugin):
    _REGISTRY[plugin.key] = plugin


def get(key: str) -> PagePlugin:
    return _REGISTRY[key]


def all_plugins() -> list:
    return list(_REGISTRY.values())


register(PagePlugin("send_receive", "收发", SendReceivePage))
register(PagePlugin("terminal", "终端", TerminalPage))
register(PagePlugin("protocol", "指令", ProtocolPage))
