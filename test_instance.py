"""Single-window tests. All endpoint names, lock files and preferences are test-local."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

import instance


class SingleWindow(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.name = "千千看图Test-" + uuid.uuid4().hex
        self.identify = instance._identity
        self.enterContext(patch.object(instance, "_identity", return_value=self.name))
        self.enterContext(patch.object(instance, "_lockdir", return_value=self.root))
        self.settings = QSettings(str(self.root / "prefs.ini"), QSettings.IniFormat)
        self.images = [self.root / f"示例 {i}.png" for i in range(2)]
        for n, path in enumerate(self.images):
            Image.new("RGB", (20 + n, 12), "blue").save(path)
        self.servers = []

    def tearDown(self):
        for link in self.servers:
            link.close()
            link.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(list(self.root.glob("*.lock")))

    def connect(self, args=(), multiple=False):
        link = instance.connect_instance(self.app, list(map(str, args)), multiple)
        self.servers.append(link)
        return link

    def test_default_multiple_does_not_start_listener(self):
        self.assertTrue(self.settings.value("options/multiple", True, type=bool))
        link = self.connect([self.images[0]], True)
        self.assertFalse(link.forwarded)
        self.assertIsNone(link.server)
        self.assertFalse(list(self.root.glob("*.lock")))
        base = self.identify()
        self.assertTrue(base.startswith("千千看图-"))
        with patch.object(instance.sys, "executable", str(self.root / "千千看图.exe")):
            self.assertNotEqual(base, self.identify())
        with patch.object(instance.getpass, "getuser", return_value="test-different-user"):
            self.assertNotEqual(base, self.identify())

    def test_local_only_and_deduplication(self):
        ignored = [r"\\server\share\photo.png", "http://example.test/photos.jpg", "file:///C:/test.png",
                   "C:relative.pdf", "\\root\\photo.png", "pipe\x00name", "missing.png"]
        other = self.root / "script.exe"
        other.touch()
        docs = [self.root / ("book." + ext) for ext in ("pdf", "ofd", "ai")]
        for p in docs:
            p.touch()
        args = ignored + list(map(str, [*self.images, *self.images, other, self.root, *docs]))
        self.assertEqual(instance._paths(args), list(map(str, [*self.images, self.root, *docs])))
        with self.assertRaises(ValueError):
            instance._paths(ignored)
        with self.assertRaises(ValueError):
            instance._paths(["--from-shell", str(self.images[0])], absolute=True)
        with self.assertRaises(ValueError):
            instance._paths(["relative.png"], absolute=True)
        if os.name == "nt":
            with patch.object(instance.ctypes.windll.kernel32, "GetDriveTypeW", return_value=4):
                with self.assertRaises(ValueError):
                    instance._paths([str(self.images[0])])

    def test_empty_activation_content_limits_and_single_leader(self):
        primary = self.connect()
        self.assertTrue(primary.server.isListening())
        self.assertEqual(primary.server.socketOptions(), instance.QLocalServer.UserAccessOption)
        self.assertTrue(self.connect().forwarded)
        self.assertTrue(self.connect().forwarded)
        self.assertEqual(primary.queue, [[]])
        self.assertNotEqual(self.connect(["--from-shell", "open", self.images[0]]).error, "")
        self.assertNotEqual(self.connect(["--self-test"]).error, "")
        self.assertTrue(self.connect([self.images[0]] * (instance.MAX_PATHS + 1)).error)
        with self.assertRaises(ValueError):
            instance._encode(["a" * instance.MAX_BYTES])
        primary.close()
        self.assertTrue(self.connect().server.isListening())

    def test_reject_untrusted_or_oversized_frames(self):
        primary = self.connect()
        for packet in (b'{"operation":"print"}\n', b'["--self-test"]\n', b'[]\n[]\n',
                       b'\xff\n', b'["relative.png"]\n',
                       json.dumps([str(self.images[0])] * 65).encode() + b"\n",
                       b" " * (instance.MAX_BYTES + 1)):
            delivered, error, _ = instance._forward(self.name, packet)
            self.assertFalse(delivered)
            self.assertTrue(error)
            self.assertFalse(primary.queue)
        self.assertTrue(self.connect(self.images).forwarded)
        self.assertEqual(primary.queue, [list(map(str, self.images))])

    def test_dispatch_keeps_edits_and_rechecks_file(self):
        from main import Viewer
        primary = self.connect()
        viewer = Viewer(self.settings)
        viewer.setAttribute(Qt.WA_DontShowOnScreen, True)
        viewer.show()
        primary.attach(viewer)
        viewer.open_paths([str(self.images[0])])
        viewer.rotate(1)
        try:
            self.assertTrue(viewer.dirty)
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel) as confirm:
                self.assertTrue(self.connect([self.images[0]]).forwarded)
                QTest.qWait(20)
                confirm.assert_not_called()
                self.assertTrue(self.connect([self.images[1]]).forwarded)
                QTest.qWait(20)
                confirm.assert_called_once()
            self.assertEqual(viewer.path, str(self.images[0]))
            self.assertEqual(viewer.image.size, (12, 20))
            self.assertTrue(viewer.dirty)
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
                self.assertTrue(self.connect([self.images[1]]).forwarded)
                QTest.qWait(20)
            self.assertEqual(viewer.path, str(self.images[1]))
            self.assertFalse(viewer.dirty)
            primary.queue.append([str(self.root / "moved.png")])
            primary._dispatch()
            self.assertEqual(viewer.path, str(self.images[1]))
        finally:
            viewer.dirty = False
            viewer.close()
            viewer.deleteLater()

    def test_forward_between_real_processes(self):
        primary = self.connect()
        script = (
            "import sys,instance\n"
            "from pathlib import Path\n"
            "from PySide6.QtCore import QCoreApplication\n"
            "app=QCoreApplication([])\n"
            "instance._lockdir=lambda: Path(sys.argv[1])\n"
            "instance._identity=lambda: sys.argv[2]\n"
            "r=instance.connect_instance(app,sys.argv[3:],False)\n"
            "sys.exit(0 if r.forwarded else 3)\n"
        )
        proc = subprocess.Popen([sys.executable, "-B", "-c", script, str(self.root), self.name,
                                 str(self.images[1])], cwd=Path(__file__).resolve().parent,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 8
            while proc.poll() is None and time.monotonic() < deadline:
                QTest.qWait(20)
            self.assertEqual(proc.poll(), 0)
            self.assertEqual(primary.queue, [[str(self.images[1])]])
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(3)

