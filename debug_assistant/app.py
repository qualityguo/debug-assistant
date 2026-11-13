# -*- coding: utf-8 -*-
"""应用入口"""

import sys

from PyQt6.QtWidgets import QApplication

from .main_window import MainWindow


def main():
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
