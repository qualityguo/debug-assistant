# -*- coding: utf-8 -*-
"""应用入口"""

import sys

from PyQt6.QtWidgets import QApplication

from .main_window import MainWindow


def main():
    app = QApplication(sys.argv)
    from . import theme
    theme.apply(app)  # 跟随系统深浅色(启动时定格):统一切 Fusion,深色铺深调色板
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
