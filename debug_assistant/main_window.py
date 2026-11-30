# -*- coding: utf-8 -*-
"""主窗口:标签壳,装载页面插件实例(每个标签页一个独立实例,加号新建)"""

import sys

from PyQt6.QtCore import QPoint, QSettings, QSize, Qt
from PyQt6.QtGui import QCloseEvent, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import plugins

# 参考 Tabby 风格:浅灰底 + 胶囊标签(激活蓝底白字)+ 圆形蓝色加号,加号紧跟最后一个标签
STYLE = """
QMainWindow, QStatusBar { background: #f2f4f8; }
QStatusBar {
    color: #8a93a3;
    font-size: 8px;
    min-height: 8px;
    max-height: 9px;
}

/* ---------- 标签栏 ---------- */
QTabBar {
    background: transparent;
    font-size: 15px;
}
QTabBar::tab {
    background: #e4e8f0;
    color: #3c4452;
    border-radius: 8px;
    padding: 4px 10px 4px 14px;
    margin: 2px 0 2px 0;
    min-width: 64px;
}
QTabBar::tab:selected {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #2e80f2, stop:1 #1a6ae0);
    color: #ffffff;
}
QTabBar::tab:hover:!selected { background: #d8deea; }

/* 标签关闭按钮:自建 QToolButton 替换 Qt 自动创建的(见 _attach_close_button),
   图标按选中态由代码切换白/灰 */
QToolButton#close_btn {
    background: transparent;
    border: none;
    border-radius: 7px;
    padding: 0;
}
QToolButton#close_btn:hover { background: rgba(128, 140, 160, 0.25); }

/* ---------- 加号按钮 ---------- */
QPushButton#plus_btn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #2e80f2, stop:1 #1a6ae0);
    color: #ffffff;
    border: none;
    border-radius: 13px;
    font-size: 17px;
    font-weight: bold;
    padding: 0;
}
QPushButton#plus_btn:hover { background: #1a6ae0; }
QPushButton#plus_btn:pressed { background: #1557b0; }

/* ---------- 加号插件选择菜单 ---------- */
QMenu {
    background: #ffffff;
    color: #333333;
    border: 1px solid #d5dae2;
    border-radius: 8px;
    padding: 4px;
}
QMenu::item {
    padding: 6px 24px 6px 12px;
    border-radius: 5px;
}
QMenu::item:selected {
    background: #f5f9ff;
    color: #1a73e8;
}
"""


def _make_close_icon(color: str) -> QIcon:
    """画 × 关闭图标(激活标签用白色,非激活用灰色)"""
    pm = QPixmap(14, 14)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = p.pen()
    pen.setColor(QColor(color))
    pen.setWidth(2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawLine(4, 4, 10, 10)
    p.drawLine(10, 4, 4, 10)
    p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    """标签壳:管理页面插件实例(新建 / 关闭 / 拖动排序 / 记忆恢复)"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("调试助手")
        self.resize(940, 660)
        self.setMinimumSize(660, 440)  # 低于此尺寸时侧栏滚动、收发区收缩,控件不变形
        self.settings = QSettings("debug-assistant", "debug-assistant")
        self._counters = {}  # 插件 key -> 本次会话已创建实例数,用于标签命名
        self._close_icons = {"on": _make_close_icon("#ffffff"), "off": _make_close_icon("#8a93a3")}

        self._build_ui()
        self._restore_tabs()

        # AI 远程操作服务(人机共享屏幕):套接字被占(多开)时静默跳过
        from .ipc import GuiIpcServer
        self._ipc = GuiIpcServer(self)
        try:
            self._ipc.start()
        except OSError as e:
            print(f"IPC 服务未启动: {e}", file=sys.stderr)

    def ipc_entries(self):
        """当前页面与标签标题(供 AI 经 IPC 枚举操作)"""
        return [(self.stack.widget(i), self.tabs.tabText(i)) for i in range(self.stack.count())]

    # ---------- UI ----------

    def _build_ui(self):
        self.setStyleSheet(STYLE)
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 标签栏:胶囊标签 + 紧随其后的加号,整体靠左排布
        strip = QWidget()
        strip_lay = QHBoxLayout(strip)
        strip_lay.setContentsMargins(10, 2, 10, 2)
        strip_lay.setSpacing(8)
        self.tabs = QTabBar()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)  # 每个标签带 ×(图标由 _refresh_close_icons 按选中态换色)
        self.tabs.setMovable(True)  # 标签可拖动排序,页面随之移动
        self.tabs.setExpanding(False)  # 标签按内容自适应宽度,不均分
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.tabMoved.connect(self._on_tab_moved)
        strip_lay.addWidget(self.tabs)

        self.plus_btn = QPushButton("+")
        self.plus_btn.setObjectName("plus_btn")
        self.plus_btn.setFixedSize(26, 26)
        self.plus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.plus_btn.setToolTip("新建页面(选择插件)")
        self.plus_btn.clicked.connect(self.on_plus_clicked)
        strip_lay.addWidget(self.plus_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        strip_lay.addStretch()
        root.addWidget(strip)

        # 页面容器:与标签一一对应
        self.stack = QStackedWidget()
        root.addWidget(self.stack, stretch=1)
        self.setCentralWidget(central)

    # ---------- 页面实例管理 ----------

    def on_plus_clicked(self):
        """加号:弹出插件选择菜单,点选新建对应实例;仅注册一个插件时直接新建"""
        all_plugins = plugins.all_plugins()
        if len(all_plugins) == 1:
            self.add_page(all_plugins[0])
            return
        menu = self._plus_menu()
        menu.exec(self.plus_btn.mapToGlobal(QPoint(0, self.plus_btn.height())))

    def _plus_menu(self):
        """加号菜单:按注册顺序列出全部页面插件"""
        menu = QMenu(self)
        for p in plugins.all_plugins():
            act = menu.addAction(p.title)
            act.triggered.connect(lambda _, plug=p: self.add_page(plug))
        return menu

    def add_page(self, plugin=None, title=None):
        """创建插件新实例并新增标签;返回页面实例"""
        plugin = plugin or plugins.all_plugins()[0]  # 默认装载第一个插件(收发)
        self._counters[plugin.key] = self._counters.get(plugin.key, 0) + 1
        page = plugin.create()
        page.plugin_key = plugin.key  # 关窗时按 key 保存标签列表
        page.status_message.connect(self.statusBar().showMessage)
        if title is None:  # 恢复标签时保留原命名,新建时按序命名
            n = self._counters[plugin.key]
            title = plugin.title if n == 1 else f"{plugin.title} {n}"
        self.stack.addWidget(page)
        idx = self.tabs.addTab(title)
        self._attach_close_button(idx)
        self.tabs.setCurrentIndex(idx)
        self._refresh_close_icons()
        return page

    def current_page(self):
        return self.stack.currentWidget()

    def close_tab(self, index: int, confirm: bool = True):
        """关闭标签;页面连接未断开时先弹确认
        (confirm=False 供 AI 经 IPC 远程关闭:跳过模态弹窗,连接随 shutdown 自动断开)"""
        page = self.stack.widget(index)
        if confirm and getattr(page, "is_connected", False):
            ret = QMessageBox.question(
                self, "关闭标签", "该标签的连接尚未断开,确认关闭?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if ret != QMessageBox.StandardButton.Yes:
                return
        if hasattr(page, "shutdown"):
            page.shutdown()
        self.tabs.removeTab(index)
        self.stack.removeWidget(page)
        page.deleteLater()
        self._refresh_close_icons()

    def _on_tab_changed(self, index: int):
        if index >= 0:
            self.stack.setCurrentIndex(index)
        self._refresh_close_icons()

    def _on_tab_moved(self, frm: int, to: int):
        """标签拖动排序后,页面容器同步移动保持一一对应"""
        page = self.stack.widget(frm)
        self.stack.removeWidget(page)
        self.stack.insertWidget(to, page)

    def _attach_close_button(self, index: int):
        """用自建 QToolButton 替换 Qt 自动创建的关闭按钮:
        自动按钮的图标在样式表介入后不可控,自建按钮按选中态换图标见 _refresh_close_icons"""
        btn = QToolButton(self.tabs)
        btn.setObjectName("close_btn")
        btn.setFixedSize(16, 16)
        btn.setIcon(self._close_icons["off"])
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _, b=btn: self._close_via_button(b))
        self.tabs.setTabButton(index, QTabBar.ButtonPosition.RightSide, btn)

    def _close_via_button(self, btn: QToolButton):
        """由关闭按钮点击找到所属标签再关闭(按钮随标签拖动移动,按下时定位)"""
        for i in range(self.tabs.count()):
            if self.tabs.tabButton(i, QTabBar.ButtonPosition.RightSide) is btn:
                self.close_tab(i)
                return

    def _refresh_close_icons(self):
        """× 图标按选中态换色:当前标签白色,其余灰色"""
        for i in range(self.tabs.count()):
            btn = self.tabs.tabButton(i, QTabBar.ButtonPosition.RightSide)
            if isinstance(btn, QToolButton):
                btn.setIcon(self._close_icons["on"] if i == self.tabs.currentIndex()
                            else self._close_icons["off"])

    # ---------- 记忆恢复 ----------

    def _restore_tabs(self):
        """恢复上次打开的标签;无记忆时默认开「收发 + 终端」两个标签"""
        size = self.settings.value("window/size", QSize(940, 660))
        if isinstance(size, QSize):
            self.resize(size)
        keys = self.settings.value("tabs/keys", [], type=list) or []
        titles = self.settings.value("tabs/titles", [], type=list) or []
        if not keys:
            for key in ("send_receive", "terminal"):
                try:
                    self.add_page(plugins.get(key))
                except KeyError:
                    continue  # 插件缺失时跳过,至少保证已有插件可用
            return
        for i, key in enumerate(keys):
            try:
                plugin = plugins.get(key)
            except KeyError:
                continue
            self.add_page(plugin, titles[i] if i < len(titles) else None)
        try:
            cur = int(self.settings.value("tabs/current", 0))
        except (TypeError, ValueError):
            cur = 0
        if 0 <= cur < self.tabs.count():
            self.tabs.setCurrentIndex(cur)

    def closeEvent(self, event: QCloseEvent):
        """关窗记忆:窗口大小 + 标签列表(插件 key 与标题)+ 当前索引,再逐页收尾"""
        self._ipc.stop()  # 停掉 AI 远程操作服务
        keys, titles = [], []
        for i in range(self.tabs.count()):
            keys.append(getattr(self.stack.widget(i), "plugin_key", ""))
            titles.append(self.tabs.tabText(i))
        self.settings.setValue("tabs/keys", keys)
        self.settings.setValue("tabs/titles", titles)
        self.settings.setValue("tabs/current", self.tabs.currentIndex())
        self.settings.setValue("window/size", self.size())
        for i in range(self.stack.count()):
            page = self.stack.widget(i)
            if hasattr(page, "shutdown"):
                page.shutdown()
        super().closeEvent(event)
