# -*- coding: utf-8 -*-
"""TCP/UDP 网络连接管理(事件驱动,运行在主线程,无需后台读线程)"""

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtNetwork import (
    QAbstractSocket,
    QHostAddress,
    QNetworkInterface,
    QTcpServer,
    QTcpSocket,
    QUdpSocket,
)


def local_addresses() -> list:
    """枚举本机 IPv4 地址,127.0.0.1 排最后(优先真实网卡)"""
    addrs = []
    for a in QNetworkInterface.allAddresses():
        if a.protocol() != QAbstractSocket.NetworkLayerProtocol.IPv4Protocol:
            continue
        s = a.toString()
        if s in addrs:
            continue
        addrs.append(s)
    addrs.sort(key=lambda s: s.startswith("127."))
    return addrs


class NetManager(QObject):
    """统一封装 TCP Server / TCP Client / UDP 三种网络模式

    data_received: 收到数据(bytes, 对端 "ip:port",UDP/TCP Server 才有)
    clients_changed: TCP Server 的客户端列表变化,参数为 ["ip:port", ...]
    error_occurred: 致命网络错误,主窗口收到后应关闭连接
    established: TCP Client 成功连上远端 / Server 监听成功 / UDP 绑定成功
    """

    data_received = pyqtSignal(bytes, str)
    clients_changed = pyqtSignal(list)
    error_occurred = pyqtSignal(str)
    established = pyqtSignal()

    MODE_TCP_SERVER = "tcp-server"
    MODE_TCP_CLIENT = "tcp-client"
    MODE_UDP = "udp"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = None
        self.server: QTcpServer | None = None
        self.socket: QTcpSocket | None = None
        self.udp: QUdpSocket | None = None
        self.clients: dict[str, QTcpSocket] = {}  # "ip:port" -> socket
        self._stopping = False

    # ---------- 启动 / 停止 ----------

    def start(self, mode: str, host: str, port: int) -> bool:
        """启动指定模式;失败返回 False 并自带错误信息"""
        self.mode = mode
        self._stopping = False
        if mode == self.MODE_TCP_SERVER:
            return self._start_server(host, port)
        if mode == self.MODE_TCP_CLIENT:
            return self._start_client(host, port)
        return self._start_udp(host, port)

    def _start_server(self, host: str, port: int) -> bool:
        self.server = QTcpServer(self)
        addr = QHostAddress(QHostAddress.SpecialAddress.AnyIPv4) if host in ("0.0.0.0", "") else QHostAddress(host)
        if not self.server.listen(addr, port):
            msg = self.server.errorString() or "监听失败"
            self.stop()
            self.error_occurred.emit(msg)
            return False
        self.server.newConnection.connect(self._accept_clients)
        self.established.emit()
        return True

    def _start_client(self, host: str, port: int) -> bool:
        self.socket = QTcpSocket(self)
        self.socket.connected.connect(self.established.emit)
        self.socket.readyRead.connect(self._read_tcp)
        self.socket.errorOccurred.connect(self._on_socket_error)
        self.socket.disconnected.connect(self._on_client_disconnected)
        self.socket.connectToHost(host, port)
        return True

    def _start_udp(self, host: str, port: int) -> bool:
        self.udp = QUdpSocket(self)
        addr = QHostAddress(QHostAddress.SpecialAddress.AnyIPv4) if host in ("0.0.0.0", "") else QHostAddress(host)
        if not self.udp.bind(addr, port):
            msg = self.udp.errorString() or "绑定失败"
            self.stop()
            self.error_occurred.emit(msg)
            return False
        self.udp.readyRead.connect(self._read_udp)
        self.established.emit()
        return True

    def stop(self):
        self._stopping = True
        if self.server is not None:
            for sock in list(self.clients.values()):  # 断开会同步移除字典项,需拷贝
                sock.disconnectFromHost()
            self.server.close()
            self.server = None
        if self.socket is not None:
            self.socket.abort()
            self.socket.deleteLater()
            self.socket = None
        if self.udp is not None:
            self.udp.close()
            self.udp.deleteLater()
            self.udp = None
        self.clients.clear()

    # ---------- TCP Server ----------

    def _accept_clients(self):
        while self.server is not None and self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            peer = self._peer_str(sock)
            sock.setParent(self)
            sock.readyRead.connect(self._read_tcp)
            sock.disconnected.connect(self._on_client_disconnected)
            sock.errorOccurred.connect(self._on_socket_error)
            self.clients[peer] = sock
            self.clients_changed.emit(list(self.clients))

    def _on_client_disconnected(self):
        sock = self.sender()
        if isinstance(sock, QTcpSocket):
            peer = self._peer_str(sock)
            if self.clients.pop(peer, None) is not None:
                self.clients_changed.emit(list(self.clients))
        if self.mode == self.MODE_TCP_CLIENT and not self._stopping:
            # 主动连出的远端断开,视为致命错误
            self.error_occurred.emit("远程主机关闭了连接")
        sock.deleteLater()

    def _on_socket_error(self, err):
        if self._stopping:
            return
        name = {QAbstractSocket.SocketError.RemoteHostClosedError: ""}.get(err)
        if name == "":  # 远端正常关闭由 disconnected 分支处理
            return
        sock = self.sender()
        if isinstance(sock, QTcpSocket) and sock.errorString():
            self.error_occurred.emit(sock.errorString())

    def _read_tcp(self):
        sock = self.sender()
        if not isinstance(sock, QTcpSocket):
            return
        while sock.bytesAvailable() > 0:
            data = bytes(sock.read(4096))
            peer = self._peer_str(sock) if self.mode == self.MODE_TCP_SERVER else ""
            self.data_received.emit(data, peer)

    def disconnect_client(self, peer: str):
        """断开指定客户端;peer 为空串表示断开全部"""
        targets = list(self.clients) if not peer else [peer] if peer in self.clients else []
        for p in targets:
            sock = self.clients.pop(p, None)
            if sock is not None:
                sock.disconnectFromHost()
        if targets:
            self.clients_changed.emit(list(self.clients))

    @staticmethod
    def _peer_str(sock: QTcpSocket) -> str:
        return f"{sock.peerAddress().toString()}:{sock.peerPort()}"

    # ---------- UDP ----------

    def _read_udp(self):
        while self.udp is not None and self.udp.hasPendingDatagrams():
            dg = self.udp.receiveDatagram(65536)
            if dg.data():
                peer = f"{dg.senderAddress().toString()}:{dg.senderPort()}"
                self.data_received.emit(bytes(dg.data()), peer)

    # ---------- 发送 ----------

    def write(self, data: bytes, peer: str | None = None) -> int:
        """发送数据;Server 模式 peer=None 发给全部客户端,UDP 的 peer 为 "ip:port" """
        try:
            if self.mode == self.MODE_TCP_SERVER:
                socks = [self.clients[peer]] if peer in self.clients else list(self.clients.values())
                for sock in socks:
                    sock.write(data)
                return len(data) if socks else 0
            if self.mode == self.MODE_TCP_CLIENT:
                if self.socket is not None and self.socket.state() == QAbstractSocket.SocketState.ConnectedState:
                    self.socket.write(data)
                    return len(data)
                return 0
            if self.mode == self.MODE_UDP and peer:
                host, _, port = peer.rpartition(":")
                if not host or not port.isdigit():
                    return 0
                n = self.udp.writeDatagram(data, QHostAddress(host), int(port))
                return len(data) if n >= 0 else 0
        except Exception as e:
            self.error_occurred.emit(str(e))
        return 0
