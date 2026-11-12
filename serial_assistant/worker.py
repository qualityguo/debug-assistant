# -*- coding: utf-8 -*-
"""后台串口读线程"""

import serial

from PyQt6.QtCore import QThread, pyqtSignal


class SerialWorker(QThread):
    """后台串口读线程,收到数据通过信号发回主线程"""

    data_received = pyqtSignal(bytes)
    error_occurred = pyqtSignal(str)

    def __init__(self, port: serial.Serial, parent=None):
        super().__init__(parent)
        self.port = port
        self._running = True

    def run(self):
        while self._running:
            try:
                n = self.port.in_waiting
                data = self.port.read(n if n > 0 else 1)
                if data:
                    self.data_received.emit(bytes(data))
            except serial.SerialException as e:
                if self._running:  # 主动关闭时端口会失效,不算错误
                    self.error_occurred.emit(str(e))
                break

    def write(self, data: bytes):
        try:
            self.port.write(data)
            return len(data)
        except serial.SerialException as e:
            self.error_occurred.emit(str(e))
            return 0

    def stop(self):
        self._running = False
