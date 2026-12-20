"""Optional single-window handoff. Only a bounded list of local paths is accepted."""
from __future__ import annotations

import ctypes
import getpass
import hashlib
import json
import os
import sys
import time
from pathlib import Path, PureWindowsPath

from PySide6.QtCore import QEventLoop, QLockFile, QObject, QStandardPaths, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from images import DESIGN_TYPES, FORMATS

MAX_PATHS = 64
MAX_BYTES = 64 * 1024
MAX_PENDING = 8
TYPES = FORMATS | DESIGN_TYPES | {"pdf", "ai", "ofd"}


def _identity():
    executable = os.path.normcase(os.path.realpath(sys.executable))
    entry = "" if getattr(sys, "frozen", False) else os.path.normcase(os.path.realpath(__file__))
    scope = (executable, entry, getpass.getuser(), str(Path.home()), os.getenv("SESSIONNAME", ""))
    if os.name == "nt":
        scope += (str(int(ctypes.windll.shell32.IsUserAnAdmin())),)
    return "千千看图-" + hashlib.sha256("\n".join(scope).encode("utf8")).hexdigest()[:36]


def _lockdir():
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))


def _local(path, *, absolute):
    if (not isinstance(path, str) or not path or len(path) > 4096 or path.startswith(("-", "\\", "//"))
            or any(ord(c) < 32 for c in path) or "://" in path):
        return None
    source = Path(path)
    if absolute and not source.is_absolute():
        return None
    if os.name == "nt" and (path.startswith("/") or (source.drive and not source.is_absolute())):
        return None
    item = Path(os.path.abspath(path))
    if os.name == "nt":
        if (len(item.drive) != 2 or not item.drive[0].isalpha() or ":" in str(item)[2:]
                or any(PureWindowsPath(part).is_reserved() or part.endswith((" ", "."))
                       for part in item.parts[1:])):
            return None
        # Check the drive before accessing files. Exclude mapped remote shares.
        if ctypes.windll.kernel32.GetDriveTypeW(item.anchor) not in (2, 3, 5, 6):
            return None
    for part in (*reversed(item.parents), item):
        if part.is_symlink() or (os.name == "nt" and part.is_junction()):
            return None
    if item.is_dir() or (item.suffix[1:].lower() in TYPES and item.is_file()):
        return str(item)
    return None


def _paths(values, *, absolute=False):
    if not isinstance(values, list) or len(values) > MAX_PATHS:
        raise ValueError("每次最多接收 64 个文件。")
    result = {}
    for value in values:
        try:
            path = _local(value, absolute=absolute)
        except (OSError, ValueError):
            continue
        if absolute and not path:
            raise ValueError("文件不存在，或路径不属于受支持的本地格式。")
        if path:
            result.setdefault(os.path.normcase(path), path)
    paths = list(result.values())
    if values and not paths:
        raise ValueError("仅支持本地文件夹、图片与文档。")
    return paths


def _encode(args):
    packet = json.dumps(args, ensure_ascii=False).encode("utf8") + b"\n"
    if len(packet) > MAX_BYTES:
        raise ValueError("文件路径总长度超限，请减少选中的文件。")
    return packet


def _forward(name, packet):
    # Retry only before sending, while a concurrently started process finishes listen().
    deadline = time.monotonic() + 1.5
    peer = QLocalSocket()
    peer.setReadBufferSize(8)
    try:
        while time.monotonic() < deadline:
            peer.connectToServer(name)
            if peer.waitForConnected(120):
                break
            peer.abort()
            time.sleep(0.03)
        else:
            return False, "无法连接现有窗口，已打开独立窗口。", True
        if peer.write(packet) != len(packet):
            return False, "文件路径交接失败，已打开独立窗口。", True
        peer.flush()
        # Acknowledge queue insertion, not completion of a potentially modal save prompt.
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        peer.readyRead.connect(loop.quit)
        peer.disconnected.connect(loop.quit)
        if not peer.bytesAvailable():
            timer.start(1800)
            loop.exec()
        timer.stop()
        ack = bytes(peer.readAll())
        if ack == b"+":
            return True, "", False
        if ack == b"-":
            return False, "现有窗口未接收请求，请在原窗口检查打开状态。", False
        return False, "现有窗口未在限时内应答。为避免重复打开，未重发文件。", False
    finally:
        peer.abort()


class Instance(QObject):
    def __init__(self, app, args):
        super().__init__(app)
        self.app = app
        self.args = list(args)
        self.forwarded = False
        self.error = ""
        self.server = None
        self.lock = None
        self.sockets = set()
        self.queue = []
        self.viewer = None
        self.busy = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._dispatch)

    def attach(self, viewer):
        if self.error:
            viewer.statusBar().showMessage(self.error, 9000)
        if self.server is None:
            return
        self.viewer = viewer
        viewer.destroyed.connect(self.close)
        if self.queue:
            self.timer.start(0)

    def close(self):
        self.timer.stop()
        self.viewer = None
        self.queue.clear()
        if self.server is not None:
            self.server.close()
            self.server = None
        for peer in list(self.sockets):
            peer.abort()
        self.sockets.clear()
        if self.lock is not None:
            self.lock.unlock()
            self.lock = None

    def _accept(self):
        while self.server and self.server.hasPendingConnections():
            peer = self.server.nextPendingConnection()
            if len(self.sockets) >= MAX_PENDING:
                peer.abort()
                peer.deleteLater()
                continue
            self.sockets.add(peer)
            peer.setReadBufferSize(MAX_BYTES + 1)
            idle = QTimer(peer, singleShot=True)
            idle.timeout.connect(peer.abort)
            idle.start(1500)
            peer.disconnected.connect(lambda p=peer: self.sockets.discard(p))
            peer.disconnected.connect(peer.deleteLater)
            peer.readyRead.connect(lambda p=peer: self._read(p))
            self._read(peer)

    def _read(self, peer):
        if peer not in self.sockets:
            return
        if not peer.canReadLine() and peer.bytesAvailable() <= MAX_BYTES:
            return
        self.sockets.discard(peer)
        accepted = False
        if peer.canReadLine() and peer.bytesAvailable() <= MAX_BYTES:
            try:
                packet = bytes(peer.readAll())
                if packet.count(b"\n") == 1 and packet.endswith(b"\n"):
                    args = _paths(json.loads(packet.decode("utf8")), absolute=True)
                    if args in self.queue:
                        accepted = True
                    elif len(self.queue) < MAX_PENDING:
                        self.queue.append(args)
                        accepted = True
                        if self.viewer and not self.busy:
                            self.timer.start(0)
            except (ValueError, RecursionError, OSError):
                pass
        peer.write(b"+" if accepted else b"-")
        peer.flush()
        peer.disconnectFromServer()

    def _dispatch(self):
        if not self.viewer or not self.queue or self.busy:
            return
        if self.app.activeModalWidget() or self.app.activePopupWidget():
            self.timer.start(200)
            return
        viewer = self.viewer
        self.busy = True
        try:
            args = _paths(self.queue.pop(0), absolute=True)
            if viewer.isMinimized():
                viewer.showNormal()
            viewer.raise_()
            viewer.activateWindow()
            if len(args) == 1 and os.path.normcase(viewer.path) == os.path.normcase(args[0]):
                viewer.display(viewer.idx)
            elif args:
                # Viewer.set_paths owns the existing unsaved-edit prompt.
                viewer.open_paths(args)
        except (OSError, ValueError) as exc:
            viewer.statusBar().showMessage(str(exc), 6000)
        finally:
            self.busy = False
            if self.queue:
                self.timer.start(0)


def connect_instance(app, args, allow_multiple):
    link = Instance(app, args)
    if allow_multiple:
        return link
    try:
        if any(isinstance(s, str) and s.startswith("-") for s in args):
            raise ValueError("单窗口模式不接收指令。")
        link.args = _paths(link.args)
        packet = _encode(link.args)
    except ValueError as exc:
        link.args = []
        link.error = str(exc)
        return link
    try:
        name, root = _identity(), _lockdir()
        root.mkdir(exist_ok=True, parents=True)
        mutex = QLockFile(str(root / f"{name}.lock"))
        mutex.setStaleLockTime(0)
        if not mutex.tryLock(0):
            if mutex.error() != QLockFile.LockError.LockFailedError:
                link.error = "无法创建窗口锁，已打开独立窗口。"
                return link
            link.forwarded, link.error, local_open = _forward(name, packet)
            if not local_open:
                link.args = []
            return link
        link.lock = mutex
        server = QLocalServer(link)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        server.setMaxPendingConnections(MAX_PENDING)
        link.server = server
        server.newConnection.connect(link._accept)
        if not server.listen(name):
            link.close()
            link.error = "单窗口服务不可用，已打开独立窗口。"
            return link
        app.aboutToQuit.connect(link.close)
    except (OSError, RuntimeError) as exc:
        link.close()
        link.error = f"单窗口启动失败，已打开独立窗口。{exc}"
    return link

