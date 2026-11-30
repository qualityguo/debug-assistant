# -*- coding: utf-8 -*-
"""主题:启动时跟随系统深浅色模式,浅色 Tabby / 暗色两套配色

- 检测:QApplication 就绪后取 styleHints().colorScheme();
  环境变量 DEBUG_ASSISTANT_THEME=dark / light 可强制指定(测试与调试用)。
- 全部 QSS 由颜色变量生成,浅色取值与历史版本一致;壳与各页面构造时各自取用。
- 深色时额外设置应用级 QPalette:QSS 没覆盖到的部分(消息框、文件对话框、
  工具提示、右键菜单兜底)同为深色,不再出现"暗色系统调色板从卡片缝隙里
  透出黑底"的问题(QStackedWidget 等结构容器也显式给了主题底色)。
- 模式在首次取用时定格,应用生命周期内不热切换,保证界面各处同一套颜色。
"""

import os

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPalette, QColor
from PyQt6.QtWidgets import QApplication

_SCHEME = None  # "light" | "dark",首次取用后定格


def scheme() -> str:
    """当前主题名:环境变量强制优先,否则跟随系统深浅色(无应用时回退浅色)"""
    global _SCHEME
    if _SCHEME is None:
        forced = os.environ.get("DEBUG_ASSISTANT_THEME", "").strip().lower()
        if forced in ("dark", "light"):
            _SCHEME = forced
        else:
            app = QApplication.instance()
            try:
                dark = app is not None and \
                    app.styleHints().colorScheme() == Qt.ColorScheme.Dark
            except Exception:  # 平台不支持 colorScheme 时按浅色
                dark = False
            _SCHEME = "dark" if dark else "light"
    return _SCHEME


# ---------- 配色变量(浅色为历史取值,深色为同色相的暗色版) ----------

_COLORS = {
    "light": dict(
        window="#f2f4f8",        # 窗口/空隙底色
        card="#ffffff",          # 卡片底
        border="#e6eaf0",        # 卡片描边
        input_bg="#ffffff",      # 输入控件底
        input_border="#d5dae2",  # 输入控件描边
        focus="#1a73e8",         # 聚焦描边(主蓝)
        text="#333333",          # 正文
        muted="#8a93a3",         # 弱化文字
        title="#98a2b3",         # 分组标题
        pane="#5b6472",          # 窗格标题/计数文字
        pill_bg="#f1f3f7",       # 状态药丸(关闭态)底
        hover_bg="#f5f9ff",      # 悬停底
        hover_text="#1a73e8",    # 悬停文字
        pressed="#eaf2fe",       # 按下底
        check_border="#c6cedb",  # 复选/单选框描边
        disabled_bg="#eef1f6",   # 禁用底
        scroll="#ccd4e0",        # 滚动条
        scroll_hover="#a8b3c5",
        splitter="#dfe6f0",      # 分隔条悬停
        sel_bg="#bcd7fb",        # 文本选区
        sel_text="#1a3c74",
        tab_bg="#e4e8f0",        # 非激活标签
        tab_text="#3c4452",
        tab_hover="#d8deea",
        menu_bg="#ffffff",       # 菜单
        menu_border="#d5dae2",
        menu_sel_bg="#f5f9ff",
        menu_sel_text="#1a73e8",
        status_text="#8a93a3",   # 状态栏文字
        icon_off="#8a93a3",      # 标签关闭 ×(非激活)
        icon_on="#ffffff",       # 标签关闭 ×(激活)
        primary_dis_bg="#a9c8f5",  # 主按钮禁用
        primary_dis_tx="#eef4ff",
        hint="#6e7780",          # 终端空态提示
        tree_bg="#fafbfd",       # 只读树/结构视图底
        pill_ok_bg="#e6f6ec",    # 状态药丸(打开态)
        pill_ok_tx="#0f8a3d",
    ),
    "dark": dict(
        window="#1b1f28",
        card="#242a36",
        border="#323a4a",
        input_bg="#1e242f",
        input_border="#3c4557",
        focus="#4d8df5",
        text="#d3d9e3",
        muted="#8a93a3",
        title="#7e8899",
        pane="#9aa3b4",
        pill_bg="#2b3242",
        hover_bg="#26324d",
        hover_text="#6aa6f8",
        pressed="#1f2942",
        check_border="#4d576c",
        disabled_bg="#2a3140",
        scroll="#3d4759",
        scroll_hover="#5a6579",
        splitter="#3d4759",
        sel_bg="#2f5288",
        sel_text="#dbe7ff",
        tab_bg="#2a3140",
        tab_text="#b9c2d0",
        tab_hover="#343d50",
        menu_bg="#242a36",
        menu_border="#3c4557",
        menu_sel_bg="#26324d",
        menu_sel_text="#6aa6f8",
        status_text="#707a8c",
        icon_off="#97a1b3",
        icon_on="#ffffff",
        primary_dis_bg="#2c4370",
        primary_dis_tx="#8fa9d6",
        hint="#7e8899",
        tree_bg="#1e242f",
        pill_ok_bg="#1d3b29",
        pill_ok_tx="#45d483",
    ),
}


def colors() -> dict:
    """当前主题配色变量表"""
    return _COLORS[scheme()]


def _fill(qss: str) -> str:
    """把 QSS 模板里的 __KEY__ 占位替换为当前配色(沿用 __CHECK_URL__ 的约定)"""
    for key, value in colors().items():
        qss = qss.replace(f"__{key.upper()}__", value)
    return qss


# ---------- 页面样式(收发/终端/指令共用,QMenu 供页面内右键菜单) ----------

_PAGE_QSS = """
/* ---------- 全局 ---------- */
QLabel { color: __TEXT__; }

/* ---------- 卡片 ---------- */
QGroupBox, QFrame#card {
    background: __CARD__;
    border: 1px solid __BORDER__;
    border-radius: 10px;
}
QGroupBox {
    margin-top: 2px;
    padding: 20px 0px 4px 0px;  /* 顶部留白加大:组标题与首行控件(ASCII 等)拉开间距 */
}
QGroupBox::title {
    subcontrol-origin: border;
    subcontrol-position: top left;
    left: 12px;
    top: 4px;
    color: __TITLE__;
    font-weight: 600;
}
QScrollArea { background: transparent; border: none; }
QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: __SPLITTER__; border-radius: 3px; }

/* ---------- 输入控件 ---------- */
QPlainTextEdit, QSpinBox {
    background: __INPUT_BG__;
    border: 1px solid __INPUT_BORDER__;
    border-radius: 6px;
    padding: 3px 6px;
    selection-background-color: __SEL_BG__;
    selection-color: __SEL_TEXT__;
}
QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus { border: 1px solid __FOCUS__; }
/* 下拉框必须完整指定外观:只写 background/padding 时,部分平台主题下
   选中项会以白色文字画在白色高亮条上,看起来"选中项变空白" */
QComboBox {
    background: __INPUT_BG__;
    color: __TEXT__;
    border: 1px solid __INPUT_BORDER__;
    border-radius: 6px;
    padding: 2px 24px 2px 6px;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 20px;
    border: none;
    background: transparent;
}
QComboBox::down-arrow {
    image: none;
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid __MUTED__;
    margin-right: 7px;
}
QComboBox QAbstractItemView {
    background: __MENU_BG__;
    color: __TEXT__;
    border: 1px solid __INPUT_BORDER__;
    border-radius: 4px;
    selection-background-color: #1a73e8;
    selection-color: #ffffff;
    outline: none;
}

/* ---------- 复选框 ---------- */
QCheckBox { color: __TEXT__; spacing: 4px; }
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid __CHECK_BORDER__;
    background: __INPUT_BG__;
}
QCheckBox::indicator:hover { border-color: __FOCUS__; }
/* 复选框:方形,选中铺满绿色并显示白色对钩(对钩为运行时生成的 PNG) */
QCheckBox::indicator:checked {
    background: #34a853;
    border-color: #34a853;
    image: url("__CHECK_URL__");
}
QCheckBox::indicator:disabled { background: __DISABLED_BG__; border-color: __INPUT_BORDER__; }
QRadioButton { color: __TEXT__; spacing: 4px; }
QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid __CHECK_BORDER__;
    border-radius: 8px;
    background: __INPUT_BG__;
}
QRadioButton::indicator:hover { border-color: __FOCUS__; }
QRadioButton::indicator:checked {
    border: 1px solid __FOCUS__;
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
                stop:0 #1a73e8, stop:0.5 #1a73e8, stop:0.6 __INPUT_BG__, stop:1 __INPUT_BG__);
}
QRadioButton::indicator:disabled { background: __DISABLED_BG__; border-color: __INPUT_BORDER__; }

/* ---------- 按钮 ---------- */
QPushButton {
    background: __INPUT_BG__;
    border: 1px solid __INPUT_BORDER__;
    border-radius: 6px;
    padding: 5px 12px;
    color: __TEXT__;
}
QPushButton:hover { border-color: __FOCUS__; color: __HOVER_TEXT__; background: __HOVER_BG__; }
QPushButton:pressed { background: __PRESSED__; }
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #2e80f2, stop:1 #1a6ae0);
    color: #ffffff;
    border: none;
    border-radius: 8px;
    padding: 9px;
    font-size: 15px;
    font-weight: bold;
}
QPushButton#primary:hover { background: #1a6ae0; color: #ffffff; }
QPushButton#primary:pressed { background: #1557b0; color: #ffffff; }
QPushButton#primary:disabled { background: __PRIMARY_DIS_BG__; color: __PRIMARY_DIS_TX__; }

/* ---------- 计数标签 ---------- */
QLabel#pane_title { color: __PANE__; font-size: 12px; font-weight: 600; }
QLabel#counter {
    color: __PANE__;
    background: __WINDOW__;
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 11px;
    font-family: "DejaVu Sans Mono", "Courier New", monospace;
}
QPushButton#small_btn {
    font-size: 11px;
    padding: 1px 8px;
    min-height: 16px;
}

/* ---------- 滚动条 ---------- */
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px 3px; }
QScrollBar::handle:vertical { background: __SCROLL__; border-radius: 3px; min-height: 40px; }
QScrollBar::handle:vertical:hover { background: __SCROLL_HOVER__; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 3px 2px; }
QScrollBar::handle:horizontal { background: __SCROLL__; border-radius: 3px; min-width: 40px; }
QScrollBar::handle:horizontal:hover { background: __SCROLL_HOVER__; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }

/* ---------- 右键菜单(页面内) ---------- */
QMenu {
    background: __MENU_BG__;
    color: __TEXT__;
    border: 1px solid __MENU_BORDER__;
    border-radius: 8px;
    padding: 4px;
}
QMenu::item { padding: 6px 24px 6px 12px; border-radius: 5px; }
QMenu::item:selected { background: __MENU_SEL_BG__; color: __MENU_SEL_TEXT__; }
QMenu::separator { height: 1px; background: __BORDER__; margin: 4px 8px; }
"""


def page_qss(check_url: str = "") -> str:
    """页面公共样式,check_url 为白色对钩 PNG 路径(复选框选中态)"""
    return _fill(_PAGE_QSS).replace("__CHECK_URL__", check_url)


# ---------- 壳窗口样式(标签栏/加号/状态栏,含页面容器底色) ----------

_SHELL_QSS = """
QMainWindow, QStatusBar, QStackedWidget { background: __WINDOW__; }
QStatusBar {
    color: __STATUS_TEXT__;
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
    background: __TAB_BG__;
    color: __TAB_TEXT__;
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
QTabBar::tab:hover:!selected { background: __TAB_HOVER__; }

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
    background: __MENU_BG__;
    color: __TEXT__;
    border: 1px solid __MENU_BORDER__;
    border-radius: 8px;
    padding: 4px;
}
QMenu::item { padding: 6px 24px 6px 12px; border-radius: 5px; }
QMenu::item:selected { background: __MENU_SEL_BG__; color: __MENU_SEL_TEXT__; }
"""


def shell_qss() -> str:
    """壳窗口样式(QStackedWidget 显式铺主题底色,空隙不再透出系统调色板)"""
    return _fill(_SHELL_QSS)


# ---------- 运行时动态样式 ----------

def pill(connected: bool) -> str:
    """连接状态药丸(● 已关闭 / ● 已打开)"""
    c = colors()
    if connected:
        return (f"color:{c['pill_ok_tx']}; background:{c['pill_ok_bg']}; "
                "border-radius:10px; padding:2px 10px; font-weight:bold;")
    return (f"color:{c['muted']}; background:{c['pill_bg']}; "
            "border-radius:10px; padding:2px 10px; font-weight:bold;")


def pill_error() -> str:
    """错误状态药丸(● 错误,红色)"""
    c = colors()
    return (f"color:#e5484d; background:{c['pill_bg']}; "
            "border-radius:10px; padding:2px 10px; font-weight:bold;")


# 打开连接后的红色关闭按钮(红色在深浅两套底色上都成立)
DANGER_BTN = ("QPushButton#primary { background:#e5484d; }"
              "QPushButton#primary:hover { background:#d63b40; color:#ffffff; }"
              "QPushButton#primary:pressed { background:#c23438; color:#ffffff; }")


# ---------- 应用级应用 ----------

def apply(app) -> dict:
    """应用入口处调用:统一切 Fusion(跨平台 QSS 表现一致),深色时铺深调色板。
    返回当前配色变量表。浅色保持系统默认调色板不变(外观与历史版本一致)。"""
    app.setStyle("Fusion")
    if scheme() == "dark":
        c = colors()
        pal = QPalette()
        pal.setColor(QPalette.ColorRole.Window, QColor(c["window"]))
        pal.setColor(QPalette.ColorRole.WindowText, QColor(c["text"]))
        pal.setColor(QPalette.ColorRole.Base, QColor(c["input_bg"]))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor(c["card"]))
        pal.setColor(QPalette.ColorRole.Text, QColor(c["text"]))
        pal.setColor(QPalette.ColorRole.Button, QColor(c["card"]))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor(c["text"]))
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(c["title"]))
        pal.setColor(QPalette.ColorRole.Highlight, QColor(c["sel_bg"]))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor(c["sel_text"]))
        pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["card"]))
        pal.setColor(QPalette.ColorRole.ToolTipText, QColor(c["text"]))
        pal.setColor(QPalette.ColorRole.Link, QColor(c["hover_text"]))
        for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                     QPalette.ColorRole.ButtonText):
            pal.setBrush(QPalette.ColorGroup.Disabled, role, QColor(c["title"]))
        app.setPalette(pal)
    return colors()
